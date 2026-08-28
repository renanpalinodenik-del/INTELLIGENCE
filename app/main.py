from __future__ import annotations

import csv
import io
import json
import os
import secrets
import hashlib
from datetime import date, datetime
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import extract, func, or_, select, text
from sqlalchemy.orm import Session
from starlette.middleware.sessions import SessionMiddleware

from .db import DATABASE_CONFIGURED, DATABASE_ENV_KEY, SessionLocal, init_db, _env
from .models import (
    Attribution, AuditLog, Partner, PartnerAlias, PortfolioAssignment, RdDeal,
    RdWebhookEvent, Sale, SellerTarget, Staff, User, Visit
)
from .security import current_user, hash_password, role_allows, verify_password
from .services import (
    RDStationClient, audit, best_partner_matches, dashboard_metrics,
    get_setting, month_bounds, portfolio_rows, refresh_attributions,
    seller_scorecards, set_setting, upsert_rd_deal
)

BASE_DIR = Path(__file__).resolve().parent
IS_VERCEL = bool(os.getenv("VERCEL"))

def _session_secret() -> str:
    """Return a stable session secret without requiring manual Vercel setup.

    Priority:
    1) APP_SECRET when an operator explicitly provides one.
    2) On Vercel, derive a one-way secret from the managed Postgres credential
       that Supabase already injects into the project. The database password is
       never exposed or stored by the app. Rotating the DB password simply
       invalidates existing browser sessions, which is safe.
    3) Local development fallback.
    """
    configured = os.getenv("APP_SECRET")
    if configured:
        return configured
    if IS_VERCEL:
        material = (
            _env("POSTGRES_PASSWORD")
            or _env("POSTGRES_URL")
            or _env("POSTGRES_PRISMA_URL")
            or _env("DATABASE_URL")
        )
        if material:
            return hashlib.sha256(
                ("vitral-intelligence-session-v1:" + material).encode("utf-8")
            ).hexdigest()
    return "vitral-local-development-session-secret-change-for-shared-local-use"

APP_SECRET = _session_secret()
# Vercel is HTTPS by default; no manual COOKIE_SECURE variable is required.
COOKIE_SECURE = os.getenv("COOKIE_SECURE", "1" if IS_VERCEL else "0") == "1"

app = FastAPI(title="Vitral Intelligence", version="1.2.0-vercel-serverless")
app.add_middleware(
    SessionMiddleware,
    secret_key=APP_SECRET,
    same_site="lax",
    https_only=COOKIE_SECURE,
)
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")
templates = Jinja2Templates(directory=BASE_DIR / "templates")


@app.middleware("http")
async def configuration_guard(request: Request, call_next):
    if IS_VERCEL and not DATABASE_CONFIGURED:
        if request.url.path == "/health":
            return JSONResponse(
                {"ok": False, "configuration_required": ["Postgres environment variable"], "detected_key": DATABASE_ENV_KEY},
                status_code=503,
            )
        missing_html = ["O projeto ainda não recebeu uma variável de conexão PostgreSQL. Se o Supabase estiver conectado, gere um novo deployment a partir da branch main."]
        items = "".join(f"<li>{item}</li>" for item in missing_html)
        return HTMLResponse(
            "<!doctype html><html><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
            "<title>Vitral Intelligence — Configuração</title><style>body{font-family:Arial,sans-serif;background:#061d40;color:#fff;"
            "display:grid;place-items:center;min-height:100vh;margin:0}.box{max-width:680px;background:#fff;color:#10254a;padding:36px;"
            "border-radius:18px;box-shadow:0 20px 70px #0005}h1{margin-top:0;color:#173f96}li{margin:12px 0;line-height:1.5}"
            ".tag{color:#18aeea;font-weight:700;letter-spacing:.12em}</style></head><body><div class='box'>"
            "<div class='tag'>VITRAL INTELLIGENCE</div><h1>O aplicativo foi publicado.</h1>"
            "<p>Falta apenas concluir a configuração segura do ambiente:</p><ol>" + items + "</ol>"
            "<p>Depois salve as variáveis e faça um novo deploy.</p></div></body></html>",
            status_code=503,
        )
    return await call_next(request)


@app.middleware("http")
async def security_headers_and_origin(request: Request, call_next):
    # Browser POSTs must originate from this host. RD webhook authenticates separately by custom header.
    if DB_INIT_ERROR and request.url.path not in {"/health", "/static"} and not request.url.path.startswith("/static/"):
        safe_error = DB_INIT_ERROR.split("\n", 1)[0][:500]
        return HTMLResponse(
            f"""<!doctype html><html><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>
            <title>Vitral Intelligence</title><style>body{{margin:0;background:#0e2448;font-family:Arial,sans-serif;color:#10244b;display:grid;place-items:center;min-height:100vh}}.card{{background:white;max-width:760px;margin:24px;padding:48px;border-radius:24px;box-shadow:0 30px 70px #0003}}.eyebrow{{color:#3ca9df;letter-spacing:.16em;font-weight:800}}h1{{font-size:34px;margin:10px 0 18px}}code{{display:block;background:#f3f7fb;padding:16px;border-radius:12px;overflow-wrap:anywhere}}p{{line-height:1.55}}</style></head><body><div class='card'><div class='eyebrow'>VITRAL INTELLIGENCE</div><h1>Banco conectado, inicialização pendente.</h1><p>O aplicativo está no ar, mas o banco devolveu um erro durante a preparação inicial. Esta tela substitui o erro 500 genérico e permite identificar o ponto exato sem derrubar o app.</p><code>{safe_error}</code></div></body></html>""",
            status_code=503,
        )

    if request.method in {"POST", "PUT", "PATCH", "DELETE"} and request.url.path != "/api/rd/webhook":
        origin = request.headers.get("origin")
        if origin:
            from urllib.parse import urlparse
            parsed = urlparse(origin)
            origin_host = parsed.netloc
            if origin_host and origin_host != request.headers.get("host"):
                return JSONResponse({"detail": "Origem não permitida"}, status_code=403)
    response = await call_next(request)
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    if COOKIE_SECURE:
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    response.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'",
    )
    return response


def brl(value):
    try:
        return "R$ " + f"{float(value):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    except Exception:
        return "R$ 0,00"


def pct(value):
    try:
        return f"{float(value):.1f}%".replace(".", ",")
    except Exception:
        return "0,0%"


def date_br(value):
    if not value:
        return "—"
    if isinstance(value, datetime):
        value = value.date()
    return value.strftime("%d/%m/%Y")


templates.env.filters["brl"] = brl
templates.env.filters["pct"] = pct
templates.env.filters["datebr"] = date_br


DB_INIT_ERROR: str | None = None


@app.on_event("startup")
def on_startup():
    global DB_INIT_ERROR
    if DATABASE_CONFIGURED:
        try:
            init_db()
            DB_INIT_ERROR = None
        except Exception as exc:
            # Never crash the Vercel function at cold start. The health endpoint
            # and branded configuration page remain reachable for diagnosis.
            DB_INIT_ERROR = f"{type(exc).__name__}: {exc}"


def db_session():
    if SessionLocal is None:
        raise RuntimeError("Banco de dados ainda não configurado.")
    return SessionLocal()


def user_or_redirect(request: Request, db: Session):
    u = current_user(request, db)
    if not u:
        return None, RedirectResponse("/login", status_code=303)
    return u, None


def render(request: Request, name: str, db: Session, **context):
    user = current_user(request, db)
    base = {
        "request": request,
        "user": user,
        "path": request.url.path,
        "now": datetime.now(),
        "app_env": os.getenv("APP_ENV", "homologation" if IS_VERCEL else "local"),
    }
    base.update(context)
    return templates.TemplateResponse(name, base)


def max_sales_year(db: Session) -> int:
    d = db.scalar(select(func.max(Sale.contract_date)))
    return d.year if d else datetime.now().year


@app.get("/health")
def health():
    if DB_INIT_ERROR:
        return JSONResponse({"ok": False, "service": "vitral-intelligence", "database": "init_error", "error_type": DB_INIT_ERROR.split(":", 1)[0]}, status_code=503)
    try:
        with db_session() as db:
            db.execute(text("SELECT 1"))
        return {"ok": True, "service": "vitral-intelligence", "database": "ok"}
    except Exception as exc:
        raise HTTPException(status_code=503, detail="database unavailable") from exc


@app.get("/", response_class=HTMLResponse)
def home(request: Request):
    with db_session() as db:
        if db.scalar(select(func.count(User.id))) == 0:
            return RedirectResponse("/setup", status_code=303)
        if not current_user(request, db):
            return RedirectResponse("/login", status_code=303)
        return RedirectResponse("/dashboard", status_code=303)


@app.get("/setup", response_class=HTMLResponse)
def setup_get(request: Request):
    with db_session() as db:
        if db.scalar(select(func.count(User.id))) > 0:
            return RedirectResponse("/login", status_code=303)
        return render(request, "setup.html", db)


@app.post("/setup")
def setup_post(request: Request, name: str = Form(...), email: str = Form(...), password: str = Form(...)):
    if len(password) < 10:
        with db_session() as db:
            return render(request, "setup.html", db, error="Use uma senha com pelo menos 10 caracteres.")
    with db_session() as db:
        if db.scalar(select(func.count(User.id))) > 0:
            return RedirectResponse("/login", status_code=303)
        staff = db.scalar(select(Staff).where(func.lower(Staff.name) == name.strip().lower()))
        if not staff:
            staff = Staff(name=name.strip())
            db.add(staff)
            db.flush()
        user = User(staff_id=staff.id, name=name.strip(), email=email.strip().lower(),
                    password_hash=hash_password(password), role="admin")
        db.add(user)
        db.flush()
        audit(db, user.id, "bootstrap_admin", "user", user.id, after={"name": user.name, "email": user.email})
        db.commit()
        request.session["user_id"] = user.id
        return RedirectResponse("/dashboard", status_code=303)


@app.get("/login", response_class=HTMLResponse)
def login_get(request: Request):
    with db_session() as db:
        if db.scalar(select(func.count(User.id))) == 0:
            return RedirectResponse("/setup", status_code=303)
        return render(request, "login.html", db)


@app.post("/login")
def login_post(request: Request, email: str = Form(...), password: str = Form(...)):
    with db_session() as db:
        user = db.scalar(select(User).where(func.lower(User.email) == email.strip().lower()))
        if not user or not user.active or not verify_password(password, user.password_hash):
            return render(request, "login.html", db, error="E-mail ou senha inválidos.")
        request.session.clear()
        request.session["user_id"] = user.id
        return RedirectResponse("/dashboard", status_code=303)


@app.post("/logout")
def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/login", status_code=303)


@app.get("/dashboard", response_class=HTMLResponse)
def dashboard(request: Request, year: int | None = None, month: int | None = None, staff_id: int | None = None):
    with db_session() as db:
        user, redirect = user_or_redirect(request, db)
        if redirect: return redirect
        year = year or max_sales_year(db)
        month = month or datetime.now().month
        if user.role == "seller" and user.staff_id:
            staff_id = user.staff_id
        refresh_attributions(db)
        metrics = dashboard_metrics(db, year, month, staff_id)
        staff = db.scalars(select(Staff).where(Staff.active.is_(True)).order_by(Staff.name)).all()
        scorecards = seller_scorecards(db, year, month) if user.role in {"admin", "manager", "viewer"} else []
        year_expr = extract("year", Sale.contract_date)
        sales_by_year = db.execute(
            select(year_expr.label("year"), func.sum(Sale.value))
            .where(Sale.contract_date.is_not(None))
            .group_by(year_expr)
            .order_by(year_expr)
        ).all()
        top_partners = db.execute(
            select(Partner.canonical_name, func.sum(Sale.value).label("total"))
            .join(Sale, Sale.partner_id == Partner.id)
            .where(Sale.contract_date >= date(year, 1, 1), Sale.contract_date < date(year + 1, 1, 1))
            .group_by(Partner.id)
            .order_by(func.sum(Sale.value).desc())
            .limit(8)
        ).all()
        return render(request, "dashboard.html", db, year=year, month=month, staff_id=staff_id,
                      metrics=metrics, staff=staff, scorecards=scorecards,
                      sales_by_year=sales_by_year, top_partners=top_partners)


@app.get("/portfolio", response_class=HTMLResponse)
def portfolio(request: Request, year: int | None = None, month: int | None = None,
              staff_id: int | None = None, status: str = "all"):
    with db_session() as db:
        user, redirect = user_or_redirect(request, db)
        if redirect: return redirect
        year = year or max_sales_year(db)
        month = month or datetime.now().month
        if user.role == "seller" and user.staff_id:
            staff_id = user.staff_id
        rows = portfolio_rows(db, year, month, staff_id)
        if status == "visited": rows = [r for r in rows if r["visited_month"] > 0]
        elif status == "not_visited": rows = [r for r in rows if r["visited_month"] == 0]
        elif status == "overdue": rows = [r for r in rows if r["overdue"]]
        staff = db.scalars(select(Staff).where(Staff.active.is_(True)).order_by(Staff.name)).all()
        return render(request, "portfolio.html", db, rows=rows, year=year, month=month,
                      staff_id=staff_id, staff=staff, status=status)


@app.get("/visits", response_class=HTMLResponse)
def visits(request: Request, year: int | None = None, month: int | None = None, staff_id: int | None = None):
    with db_session() as db:
        user, redirect = user_or_redirect(request, db)
        if redirect: return redirect
        year = year or max_sales_year(db)
        month = month or datetime.now().month
        if user.role == "seller" and user.staff_id:
            staff_id = user.staff_id
        start, end = month_bounds(year, month)
        q = (select(Visit, Partner, Staff)
             .join(Partner, Partner.id == Visit.partner_id)
             .join(Staff, Staff.id == Visit.staff_id)
             .where(Visit.occurred_at >= start, Visit.occurred_at < end))
        if staff_id: q = q.where(Visit.staff_id == staff_id)
        items = db.execute(q.order_by(Visit.occurred_at.desc())).all()
        staff = db.scalars(select(Staff).where(Staff.active.is_(True)).order_by(Staff.name)).all()
        partners_q = (select(Partner).join(PortfolioAssignment, PortfolioAssignment.partner_id == Partner.id)
                      .where(PortfolioAssignment.effective_to.is_(None)))
        if user.role == "seller" and user.staff_id:
            partners_q = partners_q.where(PortfolioAssignment.staff_id == user.staff_id)
        partners = db.scalars(partners_q.distinct().order_by(Partner.canonical_name)).all()
        return render(request, "visits.html", db, items=items, staff=staff, partners=partners,
                      year=year, month=month, staff_id=staff_id)


@app.post("/visits")
def visits_create(request: Request, partner_id: int = Form(...), staff_id: int = Form(...),
                  occurred_at: str = Form(...), visit_type: str = Form("in_person"),
                  status: str = Form("completed"), notes: str = Form("")):
    with db_session() as db:
        user, redirect = user_or_redirect(request, db)
        if redirect: return redirect
        if user.role == "seller" and user.staff_id != staff_id:
            raise HTTPException(403, "Vendedor só pode registrar visitas próprias")
        if user.role not in {"admin", "manager", "seller"}:
            raise HTTPException(403)
        assignment = db.scalar(select(PortfolioAssignment).where(
            PortfolioAssignment.partner_id == partner_id,
            PortfolioAssignment.staff_id == staff_id,
            PortfolioAssignment.effective_to.is_(None),
        ))
        if not assignment and user.role == "seller":
            raise HTTPException(403, "Parceiro não pertence à sua carteira")
        dt = datetime.fromisoformat(occurred_at)
        if status not in {"completed", "planned"}:
            raise HTTPException(400, "Status de visita inválido")
        duplicate = db.scalar(select(Visit).where(
            Visit.partner_id == partner_id, Visit.staff_id == staff_id,
            Visit.occurred_at == dt, Visit.status != "cancelled"))
        if duplicate:
            raise HTTPException(409, "Essa visita já foi registrada")
        visit = Visit(partner_id=partner_id, staff_id=staff_id, occurred_at=dt, status=status,
                      visit_type=visit_type, notes=notes.strip() or None, created_by_user_id=user.id)
        db.add(visit); db.flush()
        audit(db, user.id, "create_visit", "visit", visit.id,
              after={"partner_id": partner_id, "staff_id": staff_id, "occurred_at": dt.isoformat()})
        db.commit()
        refresh_attributions(db)
        return RedirectResponse(f"/visits?year={dt.year}&month={dt.month}&staff_id={staff_id}", status_code=303)


@app.post("/visits/{visit_id}/complete")
def visits_complete(visit_id: int, request: Request):
    with db_session() as db:
        user, redirect = user_or_redirect(request, db)
        if redirect: return redirect
        visit = db.get(Visit, visit_id)
        if not visit: raise HTTPException(404)
        if user.role == "seller" and user.staff_id != visit.staff_id: raise HTTPException(403)
        if user.role not in {"admin", "manager", "seller"}: raise HTTPException(403)
        before = {"status": visit.status}
        visit.status = "completed"
        audit(db, user.id, "complete_visit", "visit", visit.id, before, {"status":"completed"})
        db.commit(); refresh_attributions(db)
        return RedirectResponse("/visits", status_code=303)


@app.post("/visits/{visit_id}/cancel")
def visits_cancel(visit_id: int, request: Request):
    with db_session() as db:
        user, redirect = user_or_redirect(request, db)
        if redirect: return redirect
        visit = db.get(Visit, visit_id)
        if not visit: raise HTTPException(404)
        if user.role == "seller" and user.staff_id != visit.staff_id: raise HTTPException(403)
        before = {"status": visit.status}
        visit.status = "cancelled"
        audit(db, user.id, "cancel_visit", "visit", visit.id, before, {"status": "cancelled"})
        db.commit(); refresh_attributions(db)
        return RedirectResponse("/visits", status_code=303)


@app.get("/partners", response_class=HTMLResponse)
def partners(request: Request, q: str = "", classification: int | None = None, staff_id: int | None = None):
    with db_session() as db:
        user, redirect = user_or_redirect(request, db)
        if redirect: return redirect
        stmt = select(Partner).where(Partner.active.is_(True))
        if q:
            stmt = stmt.where(func.upper(Partner.canonical_name).contains(q.upper()))
        if classification:
            stmt = stmt.where(Partner.classification == classification)
        if staff_id:
            stmt = stmt.join(PortfolioAssignment, PortfolioAssignment.partner_id == Partner.id).where(
                PortfolioAssignment.staff_id == staff_id,
                PortfolioAssignment.effective_to.is_(None),
            )
        items = db.scalars(stmt.order_by(Partner.canonical_name)).all()
        staff = db.scalars(select(Staff).where(Staff.active.is_(True)).order_by(Staff.name)).all()
        return render(request, "partners.html", db, items=items, q=q, classification=classification, staff=staff, staff_id=staff_id)


@app.get("/partners/{partner_id}", response_class=HTMLResponse)
def partner_detail(partner_id: int, request: Request):
    with db_session() as db:
        user, redirect = user_or_redirect(request, db)
        if redirect: return redirect
        p = db.get(Partner, partner_id)
        if not p: raise HTTPException(404)
        aliases = db.scalars(select(PartnerAlias).where(PartnerAlias.partner_id == p.id).order_by(PartnerAlias.source, PartnerAlias.alias)).all()
        assignments = db.execute(select(PortfolioAssignment, Staff).join(Staff).where(
            PortfolioAssignment.partner_id == p.id).order_by(PortfolioAssignment.created_at.desc())).all()
        visits_ = db.execute(select(Visit, Staff).join(Staff).where(Visit.partner_id == p.id).order_by(Visit.occurred_at.desc()).limit(20)).all()
        sales_ = db.scalars(select(Sale).where(Sale.partner_id == p.id).order_by(Sale.contract_date.desc()).limit(30)).all()
        deals = db.scalars(select(RdDeal).where(RdDeal.partner_id == p.id).order_by(RdDeal.created_at_rd.desc()).limit(30)).all()
        total_sales = db.scalar(select(func.coalesce(func.sum(Sale.value), 0)).where(Sale.partner_id == p.id)) or 0
        return render(request, "partner_detail.html", db, p=p, aliases=aliases, assignments=assignments,
                      visits=visits_, sales=sales_, deals=deals, total_sales=total_sales)


@app.post("/partners/{partner_id}/edit")
def partner_edit(partner_id: int, request: Request, canonical_name: str = Form(...), city: str = Form(""),
                 segment: str = Form(""), classification: int = Form(...), cadence: int = Form(...)):
    with db_session() as db:
        user, redirect = user_or_redirect(request, db)
        if redirect: return redirect
        if not role_allows(user, {"admin", "manager"}): raise HTTPException(403)
        p = db.get(Partner, partner_id)
        if not p: raise HTTPException(404)
        before = {"name": p.canonical_name, "city": p.city, "segment": p.segment,
                  "classification": p.classification, "cadence": p.visit_cadence_days}
        p.canonical_name = canonical_name.strip(); p.city = city.strip() or None; p.segment = segment.strip() or None
        p.classification = classification; p.visit_cadence_days = cadence
        p.color = {4:"VERDE",3:"AMARELO",2:"AZUL",1:"VERMELHO"}.get(classification)
        after = {"name": p.canonical_name, "city": p.city, "segment": p.segment,
                 "classification": p.classification, "cadence": p.visit_cadence_days}
        audit(db, user.id, "edit_partner", "partner", p.id, before, after)
        db.commit()
        return RedirectResponse(f"/partners/{p.id}", status_code=303)


@app.get("/sales", response_class=HTMLResponse)
def sales(request: Request, year: int | None = None, month: int | None = None, q: str = "", partner_id: int | None = None):
    with db_session() as db:
        user, redirect = user_or_redirect(request, db)
        if redirect: return redirect
        year = year or max_sales_year(db)
        stmt = select(Sale).where(Sale.contract_date >= date(year,1,1), Sale.contract_date < date(year+1,1,1))
        if month:
            start, end = month_bounds(year, month)
            stmt = stmt.where(Sale.contract_date >= start.date(), Sale.contract_date < end.date())
        if q:
            stmt = stmt.where(or_(func.upper(Sale.client_name).contains(q.upper()), func.upper(Sale.city).contains(q.upper())))
        if partner_id: stmt = stmt.where(Sale.partner_id == partner_id)
        items = db.scalars(stmt.order_by(Sale.contract_date.desc(), Sale.id.desc()).limit(1000)).all()
        total = sum(x.value for x in items)
        partners = db.scalars(select(Partner).order_by(Partner.canonical_name)).all()
        return render(request, "sales.html", db, items=items, total=total, year=year, month=month, q=q,
                      partner_id=partner_id, partners=partners)


@app.post("/sales")
def sales_create(request: Request, contract_date: str = Form(...), client_name: str = Form(...),
                 city: str = Form(""), partner_id: int | None = Form(None), value: float = Form(...)):
    with db_session() as db:
        user, redirect = user_or_redirect(request, db)
        if redirect: return redirect
        if not role_allows(user, {"admin", "manager", "seller"}):
            raise HTTPException(403)
        try:
            d = date.fromisoformat(contract_date)
        except ValueError:
            raise HTTPException(400, "Data do contrato inválida")
        if value < 0:
            raise HTTPException(400, "Valor da venda não pode ser negativo")
        partner = db.get(Partner, partner_id) if partner_id else None
        if partner_id and not partner:
            raise HTTPException(404, "Parceiro não encontrado")
        sale = Sale(
            client_name=client_name.strip(),
            city=city.strip() or None,
            contract_date=d,
            value=float(value),
            partner_id=partner.id if partner else None,
            source="manual",
            classification_snapshot=partner.classification if partner else None,
            color_snapshot=partner.color if partner else None,
            segment_snapshot=partner.segment if partner else None,
        )
        db.add(sale); db.flush()
        audit(db, user.id, "create_sale", "sale", sale.id, after={
            "contract_date": d.isoformat(),
            "client_name": sale.client_name,
            "city": sale.city,
            "partner_id": sale.partner_id,
            "value": sale.value,
            "source": "manual",
        })
        db.commit()
        return RedirectResponse(f"/sales?year={d.year}&month={d.month}", status_code=303)


@app.get("/rd", response_class=HTMLResponse)
def rd_page(request: Request):
    with db_session() as db:
        user, redirect = user_or_redirect(request, db)
        if redirect: return redirect
        if not role_allows(user, {"admin", "manager"}): raise HTTPException(403)
        client = RDStationClient(db)
        total = db.scalar(select(func.count(RdDeal.id))) or 0
        linked = db.scalar(select(func.count(RdDeal.id)).where(RdDeal.partner_id.is_not(None))) or 0
        pending = db.scalars(select(RdDeal).where(RdDeal.partner_id.is_(None)).order_by(RdDeal.synced_at.desc()).limit(50)).all()
        suggestions = {d.id: best_partner_matches(db, d.external_partner_name or "", 3) for d in pending}
        return render(request, "rd.html", db, configured=client.configured(), connected=bool(get_setting(db,"rd_refresh_token")),
                      last_sync=get_setting(db,"rd_last_full_sync"), total=total, linked=linked, pending=pending, suggestions=suggestions)


@app.get("/rd/connect")
def rd_connect(request: Request):
    with db_session() as db:
        user, redirect = user_or_redirect(request, db)
        if redirect: return redirect
        if not role_allows(user, {"admin"}): raise HTTPException(403)
        client = RDStationClient(db)
        if not client.configured():
            return RedirectResponse("/rd?error=configure_env", status_code=303)
        state = secrets.token_urlsafe(24)
        request.session["rd_oauth_state"] = state
        return RedirectResponse(client.authorization_url(state), status_code=302)


@app.get("/rd/callback")
def rd_callback(request: Request, code: str, state: str = ""):
    with db_session() as db:
        user, redirect = user_or_redirect(request, db)
        if redirect: return redirect
        expected = request.session.pop("rd_oauth_state", None)
        if not expected or not secrets.compare_digest(expected, state):
            raise HTTPException(400, "OAuth state inválido")
        client = RDStationClient(db)
        client.exchange_code(code)
        audit(db, user.id, "rd_connect", "integration", "rd_station", after={"connected": True})
        db.commit()
        return RedirectResponse("/rd", status_code=303)


@app.post("/rd/sync")
def rd_sync(request: Request):
    with db_session() as db:
        user, redirect = user_or_redirect(request, db)
        if redirect: return redirect
        if not role_allows(user, {"admin", "manager"}): raise HTTPException(403)
        client = RDStationClient(db)
        if not client.configured() or not get_setting(db, "rd_refresh_token"):
            raise HTTPException(400, "RD Station ainda não conectado")
        count = client.sync_deals()
        audit(db, user.id, "rd_full_sync", "integration", "rd_station", after={"deals": count})
        db.commit()
        return RedirectResponse("/rd", status_code=303)


@app.post("/rd/deals/{deal_id}/link")
def rd_link(deal_id: int, request: Request, partner_id: int = Form(...)):
    with db_session() as db:
        user, redirect = user_or_redirect(request, db)
        if redirect: return redirect
        if not role_allows(user, {"admin", "manager"}): raise HTTPException(403)
        deal = db.get(RdDeal, deal_id); partner = db.get(Partner, partner_id)
        if not deal or not partner: raise HTTPException(404)
        before = {"partner_id": deal.partner_id}
        deal.partner_id = partner.id
        if deal.external_partner_name:
            exists = db.scalar(select(PartnerAlias).where(
                PartnerAlias.partner_id == partner.id,
                PartnerAlias.source == "rd_station",
                func.upper(PartnerAlias.alias) == deal.external_partner_name.upper(),
            ))
            if not exists:
                db.add(PartnerAlias(partner_id=partner.id, alias=deal.external_partner_name,
                                    source="rd_station", source_external_id=deal.organization_id or deal.contact_id))
        audit(db, user.id, "link_rd_partner", "rd_deal", deal.id, before, {"partner_id": partner.id})
        db.commit(); refresh_attributions(db)
        return RedirectResponse("/rd", status_code=303)


@app.post("/rd/import-csv")
async def rd_import_csv(request: Request, file: UploadFile = File(...)):
    with db_session() as db:
        user, redirect = user_or_redirect(request, db)
        if redirect: return redirect
        if not role_allows(user, {"admin", "manager"}): raise HTTPException(403)
        raw = await file.read()
        text = raw.decode("utf-8-sig", errors="replace")
        reader = csv.DictReader(io.StringIO(text))
        count = 0
        for row in reader:
            external_id = row.get("id") or row.get("deal_id") or row.get("ID") or f"csv-{secrets.token_hex(8)}"
            payload = {"document": {
                "id": external_id,
                "name": row.get("title") or row.get("negociacao") or row.get("name"),
                "organization_name": row.get("partner") or row.get("arquiteto") or row.get("organization"),
                "status": row.get("status"),
                "value": row.get("value") or row.get("valor"),
                "created_at": row.get("created_at") or row.get("data") or row.get("created"),
                "updated_at": row.get("updated_at") or row.get("created_at") or row.get("data"),
            }}
            if upsert_rd_deal(db, payload): count += 1
        audit(db, user.id, "import_rd_csv", "integration", "rd_station", after={"rows": count, "filename": file.filename})
        db.commit(); refresh_attributions(db)
        return RedirectResponse("/rd", status_code=303)


@app.post("/api/rd/webhook")
async def rd_webhook(request: Request):
    header_name = os.getenv("RD_WEBHOOK_HEADER", "X-Vitral-RD-Secret")
    secret = os.getenv("RD_WEBHOOK_SECRET", "")
    if secret and request.headers.get(header_name) != secret:
        raise HTTPException(401, "Webhook não autorizado")
    payload = await request.json()
    transaction_uuid = str(payload.get("transaction_uuid") or "")
    event_name = str(payload.get("event_name") or "unknown")
    if not transaction_uuid:
        raise HTTPException(400, "transaction_uuid ausente")
    with db_session() as db:
        exists = db.scalar(select(RdWebhookEvent).where(RdWebhookEvent.transaction_uuid == transaction_uuid))
        if exists:
            return JSONResponse({"ok": True, "duplicate": True})
        event = RdWebhookEvent(transaction_uuid=transaction_uuid, event_name=event_name,
                               payload_json=json.dumps(payload, ensure_ascii=False, default=str),
                               event_timestamp=datetime.fromisoformat(str(payload.get("event_timestamp")).replace("Z","+00:00")).replace(tzinfo=None)
                               if payload.get("event_timestamp") else None)
        db.add(event); db.flush()
        if event_name in {"crm_deal_created", "crm_deal_updated"}:
            deal = upsert_rd_deal(db, payload)
            # If webhook document is sparse, fetch canonical deal state when OAuth is configured.
            if deal and RDStationClient(db).configured() and get_setting(db, "rd_refresh_token"):
                try:
                    canonical = RDStationClient(db).get_deal(deal.external_id)
                    upsert_rd_deal(db, canonical)
                except Exception:
                    pass
        event.processed = True
        db.commit(); refresh_attributions(db)
    return {"ok": True}


@app.get("/admin", response_class=HTMLResponse)
def admin_page(request: Request):
    with db_session() as db:
        user, redirect = user_or_redirect(request, db)
        if redirect: return redirect
        if not role_allows(user, {"admin"}): raise HTTPException(403)
        staff = db.scalars(select(Staff).order_by(Staff.name)).all()
        users = db.scalars(select(User).order_by(User.name)).all()
        assignments = db.execute(select(PortfolioAssignment, Partner, Staff)
            .join(Partner, Partner.id == PortfolioAssignment.partner_id)
            .join(Staff, Staff.id == PortfolioAssignment.staff_id)
            .where(PortfolioAssignment.effective_to.is_(None))
            .order_by(Staff.name, Partner.canonical_name)).all()
        partners = db.scalars(select(Partner).where(Partner.active.is_(True)).order_by(Partner.canonical_name)).all()
        assigned_ids = select(PortfolioAssignment.partner_id).where(PortfolioAssignment.effective_to.is_(None))
        unassigned = db.scalars(select(Partner).where(Partner.active.is_(True), Partner.id.not_in(assigned_ids)).order_by(Partner.canonical_name)).all()
        targets = db.execute(select(SellerTarget, Staff).join(Staff).order_by(SellerTarget.month.desc(), Staff.name).limit(100)).all()
        return render(request, "admin.html", db, staff=staff, users=users, assignments=assignments, partners=partners, unassigned=unassigned, targets=targets)


@app.post("/admin/staff")
def admin_staff(request: Request, name: str = Form(...)):
    with db_session() as db:
        user, redirect = user_or_redirect(request, db)
        if redirect: return redirect
        if not role_allows(user,{"admin"}): raise HTTPException(403)
        s = Staff(name=name.strip()); db.add(s); db.flush()
        audit(db,user.id,"create_staff","staff",s.id,after={"name":s.name}); db.commit()
        return RedirectResponse("/admin",status_code=303)


@app.post("/admin/users")
def admin_user(request: Request, name: str = Form(...), email: str = Form(...), password: str = Form(...),
               role: str = Form(...), staff_id: int | None = Form(None)):
    with db_session() as db:
        user, redirect = user_or_redirect(request, db)
        if redirect: return redirect
        if not role_allows(user,{"admin"}): raise HTTPException(403)
        if len(password)<10: raise HTTPException(400,"Senha deve ter ao menos 10 caracteres")
        u=User(name=name.strip(), email=email.strip().lower(), password_hash=hash_password(password),
               role=role, staff_id=staff_id)
        db.add(u); db.flush(); audit(db,user.id,"create_user","user",u.id,after={"name":u.name,"role":u.role}); db.commit()
        return RedirectResponse("/admin",status_code=303)


@app.post("/admin/transfer")
def admin_transfer(request: Request, partner_id: int = Form(...), new_staff_id: int = Form(...),
                   effective_from: str = Form(...), reason: str = Form("")):
    with db_session() as db:
        user, redirect = user_or_redirect(request, db)
        if redirect: return redirect
        if not role_allows(user,{"admin"}): raise HTTPException(403)
        eff = date.fromisoformat(effective_from)
        current = db.scalar(select(PortfolioAssignment).where(
            PortfolioAssignment.partner_id==partner_id,
            PortfolioAssignment.effective_to.is_(None),
        ))
        before = None
        if current:
            before={"staff_id":current.staff_id,"effective_from":current.effective_from}
            current.effective_to=eff
        new = PortfolioAssignment(partner_id=partner_id,staff_id=new_staff_id,effective_from=eff,effective_to=None,
                                  source="admin_transfer",notes=reason.strip() or None)
        db.add(new); db.flush()
        audit(db,user.id,"transfer_portfolio","portfolio_assignment",new.id,before,
              {"partner_id":partner_id,"staff_id":new_staff_id,"effective_from":eff.isoformat(),"reason":reason})
        db.commit(); return RedirectResponse("/admin",status_code=303)


@app.post("/admin/targets")
def admin_targets(request: Request, staff_id: int = Form(...), month: str = Form(...),
                  visit_target: int = Form(0), coverage_target_pct: float = Form(0),
                  project_target: int = Form(0), sales_target: float = Form(0)):
    with db_session() as db:
        user, redirect = user_or_redirect(request, db)
        if redirect: return redirect
        if not role_allows(user,{"admin"}): raise HTTPException(403)
        m = date.fromisoformat(month + "-01")
        t = db.scalar(select(SellerTarget).where(SellerTarget.staff_id == staff_id, SellerTarget.month == m))
        before = None
        if not t:
            t = SellerTarget(staff_id=staff_id, month=m)
            db.add(t)
        else:
            before={"visit_target":t.visit_target,"coverage_target_pct":t.coverage_target_pct,"project_target":t.project_target,"sales_target":t.sales_target}
        t.visit_target=visit_target; t.coverage_target_pct=coverage_target_pct; t.project_target=project_target; t.sales_target=sales_target
        db.flush(); audit(db,user.id,"set_seller_target","seller_target",t.id,before,{"staff_id":staff_id,"month":m.isoformat(),"visit_target":visit_target,"coverage_target_pct":coverage_target_pct,"project_target":project_target,"sales_target":sales_target})
        db.commit(); return RedirectResponse("/admin",status_code=303)


@app.get("/audit", response_class=HTMLResponse)
def audit_page(request: Request, entity_type: str = ""):
    with db_session() as db:
        user, redirect = user_or_redirect(request, db)
        if redirect: return redirect
        if not role_allows(user,{"admin","manager"}): raise HTTPException(403)
        stmt=select(AuditLog,User).outerjoin(User,User.id==AuditLog.actor_user_id)
        if entity_type: stmt=stmt.where(AuditLog.entity_type==entity_type)
        rows=db.execute(stmt.order_by(AuditLog.created_at.desc()).limit(500)).all()
        return render(request,"audit.html",db,rows=rows,entity_type=entity_type)
