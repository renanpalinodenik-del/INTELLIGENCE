from __future__ import annotations

import json
import os
from datetime import date
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from sqlalchemy import create_engine, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool

from .models import Base, Partner, PartnerAlias, PortfolioAssignment, Sale, Staff

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_DB = f"sqlite:///{(BASE_DIR / 'data' / 'vitral.db').as_posix()}"
IS_VERCEL = bool(os.getenv("VERCEL"))


def _env(name: str) -> str | None:
    """Resolve a Vercel env var with or without a Marketplace custom prefix.

    Example: POSTGRES_URL or STORAGE_POSTGRES_URL. Exact names win.
    Values are never logged or exposed.
    """
    direct = os.getenv(name)
    if direct:
        return direct
    suffix = "_" + name
    matches = [(k, v) for k, v in os.environ.items() if k.endswith(suffix) and v]
    if not matches:
        return None
    matches.sort(key=lambda kv: (len(kv[0]), kv[0]))
    return matches[0][1]


def _env_key(name: str) -> str | None:
    if os.getenv(name):
        return name
    suffix = "_" + name
    keys = sorted((k for k, v in os.environ.items() if k.endswith(suffix) and v), key=lambda k: (len(k), k))
    return keys[0] if keys else None

# Vercel/Supabase injects several Postgres URLs. Runtime traffic should use the
# transaction pooler (POSTGRES_URL), while schema/seed work can use the session
# pooler (POSTGRES_URL_NON_POOLING). Supabase/Vercel may append provider-specific
# query parameters (for example `supa`) which libpq/psycopg does not understand,
# so keep only PostgreSQL connection parameters.

def _clean_postgres_url(value: str | None) -> str | None:
    if not value:
        return None
    parts = urlsplit(value)
    if parts.scheme not in {"postgres", "postgresql", "postgresql+psycopg"}:
        return value
    allowed = {
        "sslmode", "sslcert", "sslkey", "sslrootcert", "sslcrl", "sslcrldir",
        "connect_timeout", "application_name", "options", "target_session_attrs",
        "keepalives", "keepalives_idle", "keepalives_interval", "keepalives_count",
        "tcp_user_timeout", "gssencmode", "channel_binding",
    }
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k in allowed]
    scheme = "postgresql+psycopg" if parts.scheme in {"postgres", "postgresql"} else parts.scheme
    return urlunsplit((scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


_raw_database_url = (
    _env("DATABASE_URL")
    or _env("POSTGRES_URL")
    or _env("POSTGRES_PRISMA_URL")
    or _env("SUPABASE_DB_URL")
)
_raw_init_url = (
    _env("POSTGRES_URL_NON_POOLING")
    or _env("DATABASE_URL")
    or _env("POSTGRES_URL")
    or _env("POSTGRES_PRISMA_URL")
    or _env("SUPABASE_DB_URL")
)
DATABASE_ENV_KEY = (
    _env_key("DATABASE_URL")
    or _env_key("POSTGRES_URL")
    or _env_key("POSTGRES_PRISMA_URL")
    or _env_key("SUPABASE_DB_URL")
)
DATABASE_CONFIGURED = bool(_raw_database_url) or not IS_VERCEL

DATABASE_URL = _clean_postgres_url(_raw_database_url) or DEFAULT_DB
INIT_DATABASE_URL = _clean_postgres_url(_raw_init_url) or DATABASE_URL

def _engine_for(url: str):
    engine_kwargs: dict = {"future": True, "pool_pre_ping": True}
    if url.startswith("sqlite"):
        engine_kwargs["connect_args"] = {"check_same_thread": False}
    else:
        # Supavisor transaction mode doesn't support prepared statements.
        engine_kwargs["connect_args"] = {"prepare_threshold": None}
        if IS_VERCEL or os.getenv("DB_NULL_POOL", "0") == "1":
            engine_kwargs["poolclass"] = NullPool
    return create_engine(url, **engine_kwargs)

engine = None
init_engine = None
SessionLocal = None
InitSessionLocal = None
if DATABASE_CONFIGURED:
    engine = _engine_for(DATABASE_URL)
    init_engine = engine if INIT_DATABASE_URL == DATABASE_URL else _engine_for(INIT_DATABASE_URL)
    SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
    InitSessionLocal = sessionmaker(bind=init_engine, autoflush=False, autocommit=False, expire_on_commit=False)


def init_db() -> None:
    """Create schema and import the historical Excel seed once.

    Important for Vercel/Supabase: do not use session-level advisory locks on
    the transaction pooler. Initialization uses the session/non-pooling URL when
    available and a normal PostgreSQL table lock to serialize the first seed.
    """
    if not DATABASE_CONFIGURED or init_engine is None or InitSessionLocal is None:
        return
    Base.metadata.create_all(init_engine)
    seed_if_empty(InitSessionLocal)


def seed_if_empty(session_factory=None) -> None:
    if not DATABASE_CONFIGURED:
        return
    factory = session_factory or SessionLocal
    if factory is None:
        return
    seed_path = BASE_DIR / "data" / "vitral_seed.json"
    if not seed_path.exists():
        return

    with factory() as db:
        # Standard transaction-scoped table lock. Unlike session advisory locks,
        # this is safe with managed Postgres poolers and prevents duplicate first seed.
        if not DATABASE_URL.startswith("sqlite"):
            db.execute(text("LOCK TABLE partners IN SHARE ROW EXCLUSIVE MODE"))
        if db.scalar(select(Partner.id).limit(1)) is not None:
            db.commit()
            return

        payload = json.loads(seed_path.read_text(encoding="utf-8"))
        try:
            staff_names = sorted({a["seller"] for a in payload.get("assignments", [])})
            staff_by_name: dict[str, Staff] = {}
            for name in staff_names:
                staff = Staff(name=name)
                db.add(staff)
                db.flush()
                staff_by_name[name] = staff

            partner_by_name: dict[str, Partner] = {}
            for item in payload.get("partners", []):
                cadence = 30 if (item.get("classification") or 0) >= 3 else 45
                if item.get("classification") == 1:
                    cadence = 90
                p = Partner(
                    canonical_name=item["name"],
                    segment=item.get("segment"),
                    city=item.get("city"),
                    classification=item.get("classification"),
                    color=item.get("color"),
                    visit_cadence_days=cadence,
                )
                db.add(p)
                db.flush()
                partner_by_name[p.canonical_name] = p
                for source in item.get("sources", []) or ["excel"]:
                    db.add(PartnerAlias(partner_id=p.id, alias=p.canonical_name, source=source))

            for item in payload.get("assignments", []):
                p = partner_by_name.get(item["partner_name"])
                s = staff_by_name.get(item["seller"])
                if p and s:
                    db.add(PortfolioAssignment(
                        partner_id=p.id,
                        staff_id=s.id,
                        effective_from=None,
                        effective_to=None,
                        source=item.get("source", "excel"),
                        notes="Carteira atual importada do Excel; início histórico não inferido.",
                    ))

            for item in payload.get("sales", []):
                p = partner_by_name.get(item.get("partner_name"))
                d = date.fromisoformat(item["contract_date"]) if item.get("contract_date") else None
                db.add(Sale(
                    client_name=item.get("client_name"),
                    city=item.get("city"),
                    contract_date=d,
                    value=float(item.get("value") or 0),
                    partner_id=p.id if p else None,
                    source="excel",
                    source_external_id=f"excel:{item.get('excel_row')}",
                    classification_snapshot=item.get("classification"),
                    color_snapshot=item.get("color"),
                    segment_snapshot=item.get("segment"),
                    imported_excel_row=item.get("excel_row"),
                ))

            db.commit()
        except IntegrityError:
            db.rollback()
            # A concurrent initializer may have completed first.
            if db.scalar(select(Partner.id).limit(1)) is None:
                raise
