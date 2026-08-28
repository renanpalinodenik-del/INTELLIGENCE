from __future__ import annotations

import json
import os
from calendar import monthrange
from datetime import date, datetime, timedelta
from difflib import SequenceMatcher
from typing import Any

import httpx
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from .models import (
    Attribution, AuditLog, Partner, PartnerAlias, PortfolioAssignment,
    RdDeal, RdWebhookEvent, Sale, SellerTarget, Setting, Staff, User, Visit
)


def audit(db: Session, actor_user_id: int | None, action: str, entity_type: str,
          entity_id: str | int | None = None, before: Any = None, after: Any = None) -> None:
    db.add(AuditLog(
        actor_user_id=actor_user_id,
        action=action,
        entity_type=entity_type,
        entity_id=str(entity_id) if entity_id is not None else None,
        before_json=json.dumps(before, ensure_ascii=False, default=str) if before is not None else None,
        after_json=json.dumps(after, ensure_ascii=False, default=str) if after is not None else None,
    ))


def month_bounds(year: int, month: int) -> tuple[datetime, datetime]:
    start = datetime(year, month, 1)
    if month == 12:
        end = datetime(year + 1, 1, 1)
    else:
        end = datetime(year, month + 1, 1)
    return start, end


def current_assignment_subquery(db: Session):
    return select(PortfolioAssignment).where(PortfolioAssignment.effective_to.is_(None))


def dashboard_metrics(db: Session, year: int, month: int, staff_id: int | None = None) -> dict:
    month_start_dt, month_end_dt = month_bounds(year, month)
    month_start = month_start_dt.date()
    month_end = month_end_dt.date()
    year_start = date(year, 1, 1)
    year_end = date(year + 1, 1, 1)

    def sale_query_for_period(start_date: date, end_date: date, count: bool = False):
        metric = func.count(func.distinct(Sale.id)) if count else func.coalesce(func.sum(Sale.value), 0)
        q = select(metric).where(Sale.contract_date >= start_date, Sale.contract_date < end_date)
        if staff_id:
            q = (q.join(PortfolioAssignment, PortfolioAssignment.partner_id == Sale.partner_id)
                 .where(
                    PortfolioAssignment.staff_id == staff_id,
                    or_(PortfolioAssignment.effective_from.is_(None), PortfolioAssignment.effective_from <= Sale.contract_date),
                    or_(PortfolioAssignment.effective_to.is_(None), Sale.contract_date < PortfolioAssignment.effective_to),
                 ))
        return q

    # Sales follow portfolio ownership valid on the contract date. A later transfer does not rewrite history.
    ytd_revenue = db.scalar(sale_query_for_period(year_start, year_end)) or 0
    month_revenue = db.scalar(sale_query_for_period(month_start, month_end)) or 0
    month_sales_count = db.scalar(sale_query_for_period(month_start, month_end, count=True)) or 0

    assignment_q = select(PortfolioAssignment).where(PortfolioAssignment.effective_to.is_(None))
    if staff_id:
        assignment_q = assignment_q.where(PortfolioAssignment.staff_id == staff_id)
    assignments = db.scalars(assignment_q).all()
    portfolio_partner_ids = {a.partner_id for a in assignments}
    portfolio_size = len(portfolio_partner_ids)

    visit_q = select(Visit).where(
        Visit.occurred_at >= month_start_dt,
        Visit.occurred_at < month_end_dt,
        Visit.status == "completed",
    )
    if staff_id:
        visit_q = visit_q.where(Visit.staff_id == staff_id)
    visits = db.scalars(visit_q).all()
    unique_visited = {v.partner_id for v in visits}
    visits_count = len(visits)
    coverage = (len(unique_visited) / portfolio_size * 100) if portfolio_size else 0

    attr_q = select(Attribution).join(Visit, Attribution.visit_id == Visit.id).where(
        Visit.occurred_at >= month_start_dt,
        Visit.occurred_at < month_end_dt,
        Visit.status == "completed",
    )
    if staff_id:
        attr_q = attr_q.where(Visit.staff_id == staff_id)
    attrs = db.scalars(attr_q).all()
    attributed_deals = len({a.rd_deal_id for a in attrs})
    same_month = sum(1 for a in attrs if a.attribution_type == "same_month")
    next_month = sum(1 for a in attrs if a.attribution_type == "next_month")
    effectiveness = (attributed_deals / len(unique_visited) * 100) if unique_visited else 0

    not_visited_ids = portfolio_partner_ids - unique_visited
    return {
        "ytd_revenue": float(ytd_revenue),
        "month_revenue": float(month_revenue),
        "month_sales_count": int(month_sales_count),
        "portfolio_size": portfolio_size,
        "visits_count": visits_count,
        "unique_visited": len(unique_visited),
        "not_visited": len(not_visited_ids),
        "coverage_pct": coverage,
        "attributed_deals": attributed_deals,
        "same_month_projects": same_month,
        "next_month_projects": next_month,
        "visit_effectiveness_pct": effectiveness,
    }


def seller_scorecards(db: Session, year: int, month: int) -> list[dict]:
    staff = db.scalars(select(Staff).where(Staff.active.is_(True)).order_by(Staff.name)).all()
    rows = []
    for s in staff:
        m = dashboard_metrics(db, year, month, s.id)
        target_month = date(year, month, 1)
        target = db.scalar(select(SellerTarget).where(SellerTarget.staff_id == s.id, SellerTarget.month == target_month))
        rows.append({"staff": s, "target": target, **m})
    return rows


def portfolio_rows(db: Session, year: int, month: int, staff_id: int | None = None) -> list[dict]:
    month_start, month_end = month_bounds(year, month)
    q = (select(PortfolioAssignment, Partner, Staff)
         .join(Partner, Partner.id == PortfolioAssignment.partner_id)
         .join(Staff, Staff.id == PortfolioAssignment.staff_id)
         .where(PortfolioAssignment.effective_to.is_(None)))
    if staff_id:
        q = q.where(PortfolioAssignment.staff_id == staff_id)
    data = []
    for assignment, partner, staff in db.execute(q.order_by(Staff.name, Partner.canonical_name)).all():
        last_visit = db.scalar(select(func.max(Visit.occurred_at)).where(
            Visit.partner_id == partner.id,
            Visit.status == "completed",
        ))
        visited_month = db.scalar(select(func.count(Visit.id)).where(
            Visit.partner_id == partner.id,
            Visit.occurred_at >= month_start,
            Visit.occurred_at < month_end,
            Visit.status == "completed",
        )) or 0
        ytd_sales = db.scalar(select(func.coalesce(func.sum(Sale.value), 0)).where(
            Sale.partner_id == partner.id,
            Sale.contract_date >= date(year, 1, 1),
            Sale.contract_date < date(year + 1, 1, 1),
        )) or 0
        last_sale = db.scalar(select(func.max(Sale.contract_date)).where(Sale.partner_id == partner.id))
        days_since = (datetime.now().date() - last_visit.date()).days if last_visit else None
        overdue = days_since is None or days_since > partner.visit_cadence_days
        # Priority: classification + overdue + inactivity. This is transparent, not an opaque AI score.
        priority = (partner.classification or 1) * 20
        priority += 35 if overdue else max(0, int((days_since or 0) / max(partner.visit_cadence_days, 1) * 15))
        if not last_sale or (datetime.now().date() - last_sale).days > 120:
            priority += 15
        data.append({
            "assignment": assignment,
            "partner": partner,
            "staff": staff,
            "last_visit": last_visit,
            "visited_month": int(visited_month),
            "ytd_sales": float(ytd_sales),
            "last_sale": last_sale,
            "days_since_visit": days_since,
            "overdue": overdue,
            "priority": min(priority, 100),
        })
    return data


def refresh_attributions(db: Session) -> int:
    deals = db.scalars(select(RdDeal).where(
        RdDeal.partner_id.is_not(None),
        RdDeal.created_at_rd.is_not(None),
    )).all()
    changed = 0
    for deal in deals:
        existing = db.scalar(select(Attribution).where(Attribution.rd_deal_id == deal.id))
        if existing:
            db.delete(existing)
            db.flush()
        visits = db.scalars(select(Visit).where(
            Visit.partner_id == deal.partner_id,
            Visit.status == "completed",
            Visit.occurred_at <= deal.created_at_rd,
        ).order_by(Visit.occurred_at.desc())).all()
        chosen = None
        kind = None
        for visit in visits:
            vy, vm = visit.occurred_at.year, visit.occurred_at.month
            dy, dm = deal.created_at_rd.year, deal.created_at_rd.month
            if (vy, vm) == (dy, dm):
                chosen, kind = visit, "same_month"
                break
            next_y, next_m = (vy + 1, 1) if vm == 12 else (vy, vm + 1)
            if (dy, dm) == (next_y, next_m):
                chosen, kind = visit, "next_month"
                break
            # visits are descending; if this is already older than one month, stop.
            if date(dy, dm, 1) > date(next_y, next_m, 1):
                break
        if chosen:
            days = (deal.created_at_rd.date() - chosen.occurred_at.date()).days
            db.add(Attribution(rd_deal_id=deal.id, visit_id=chosen.id,
                               attribution_type=kind, days_after_visit=days))
            changed += 1
    db.commit()
    return changed


def best_partner_matches(db: Session, external_name: str, limit: int = 5) -> list[tuple[Partner, float]]:
    target = " ".join((external_name or "").upper().split())
    if not target:
        return []
    partners = db.scalars(select(Partner).where(Partner.active.is_(True))).all()
    scored = []
    for p in partners:
        candidate = " ".join(p.canonical_name.upper().split())
        score = SequenceMatcher(None, target, candidate).ratio()
        if target in candidate or candidate in target:
            score = max(score, 0.88)
        scored.append((p, score))
    return sorted(scored, key=lambda x: x[1], reverse=True)[:limit]


def set_setting(db: Session, key: str, value: str | None) -> None:
    item = db.get(Setting, key)
    if not item:
        item = Setting(key=key, value=value)
        db.add(item)
    else:
        item.value = value
    db.commit()


def get_setting(db: Session, key: str) -> str | None:
    item = db.get(Setting, key)
    return item.value if item else None


class RDStationClient:
    BASE = "https://api.rd.services/crm/v2"
    TOKEN_URL = "https://api.rd.services/oauth2/token"
    AUTHORIZE_URL = "https://accounts.rdstation.com/oauth/authorize"

    def __init__(self, db: Session):
        self.db = db
        self.client_id = os.getenv("RD_CLIENT_ID", "")
        self.client_secret = os.getenv("RD_CLIENT_SECRET", "")
        self.redirect_uri = os.getenv("RD_REDIRECT_URI", "")

    def configured(self) -> bool:
        return bool(self.client_id and self.client_secret and self.redirect_uri)

    def authorization_url(self, state: str) -> str:
        from urllib.parse import urlencode
        return self.AUTHORIZE_URL + "?" + urlencode({
            "response_type": "code",
            "client_id": self.client_id,
            "redirect_uri": self.redirect_uri,
            "state": state,
        })

    def exchange_code(self, code: str) -> dict:
        with httpx.Client(timeout=20) as client:
            r = client.post(self.TOKEN_URL, data={
                "client_id": self.client_id,
                "client_secret": self.client_secret,
                "code": code,
                "redirect_uri": self.redirect_uri,
                "grant_type": "authorization_code",
            })
            r.raise_for_status()
            data = r.json()
        self._store_tokens(data)
        return data

    def _store_tokens(self, data: dict) -> None:
        if data.get("access_token"):
            set_setting(self.db, "rd_access_token", data["access_token"])
        if data.get("refresh_token"):
            set_setting(self.db, "rd_refresh_token", data["refresh_token"])
        expires_in = int(data.get("expires_in") or 7200)
        set_setting(self.db, "rd_access_expires_at", (datetime.utcnow() + timedelta(seconds=expires_in)).isoformat())
        set_setting(self.db, "rd_connected_at", datetime.utcnow().isoformat())

    def access_token(self) -> str:
        token = get_setting(self.db, "rd_access_token")
        expires_raw = get_setting(self.db, "rd_access_expires_at")
        refresh = get_setting(self.db, "rd_refresh_token")
        should_refresh = not token
        if expires_raw:
            try:
                expires = datetime.fromisoformat(expires_raw)
                should_refresh = should_refresh or datetime.utcnow() >= expires - timedelta(minutes=5)
            except Exception:
                should_refresh = True
        if should_refresh and refresh:
            with httpx.Client(timeout=20) as client:
                r = client.post(self.TOKEN_URL, data={
                    "client_id": self.client_id,
                    "client_secret": self.client_secret,
                    "refresh_token": refresh,
                    "grant_type": "refresh_token",
                })
                r.raise_for_status()
                self._store_tokens(r.json())
                token = get_setting(self.db, "rd_access_token")
        if not token:
            raise RuntimeError("RD Station não conectado")
        return token

    def get_deal(self, deal_id: str) -> dict:
        token = self.access_token()
        with httpx.Client(timeout=20) as client:
            r = client.get(f"{self.BASE}/deals/{deal_id}", headers={"Authorization": f"Bearer {token}"})
            r.raise_for_status()
            return r.json()

    def list_all(self, endpoint: str, max_pages: int = 100) -> list[dict]:
        """Paginated API v2 list. Stops at 10k records or when links.next is empty."""
        token = self.access_token()
        url = f"{self.BASE}/{endpoint.lstrip('/')}"
        params = {"page[number]": 1, "page[size]": 100}
        out: list[dict] = []
        with httpx.Client(timeout=30) as client:
            for _ in range(max_pages):
                r = client.get(url, headers={"Authorization": f"Bearer {token}"}, params=params if '?' not in url else None)
                if r.status_code == 401:
                    # Force token refresh once and retry this page.
                    set_setting(self.db, "rd_access_expires_at", datetime.utcnow().isoformat())
                    token = self.access_token()
                    r = client.get(url, headers={"Authorization": f"Bearer {token}"}, params=params if '?' not in url else None)
                r.raise_for_status()
                payload = r.json()
                data = payload.get("data", []) if isinstance(payload, dict) else []
                if isinstance(data, list):
                    out.extend(x for x in data if isinstance(x, dict))
                links = payload.get("links", {}) if isinstance(payload, dict) else {}
                nxt = links.get("next") if isinstance(links, dict) else None
                if not nxt or not data:
                    break
                url = nxt
                params = None
        return out

    def sync_deals(self) -> int:
        orgs = self.list_all("organizations")
        contacts = self.list_all("contacts")
        org_map = {str(x.get("id")): x.get("name") for x in orgs if x.get("id") and x.get("name")}
        contact_map = {str(x.get("id")): x.get("name") for x in contacts if x.get("id") and x.get("name")}
        deals = self.list_all("deals")
        count = 0
        for item in deals:
            org_id = item.get("organization_id")
            contact_id = item.get("contact_id")
            if not item.get("organization_name") and org_id and str(org_id) in org_map:
                item["organization_name"] = org_map[str(org_id)]
            if not item.get("contact_name") and contact_id and str(contact_id) in contact_map:
                item["contact_name"] = contact_map[str(contact_id)]
            if upsert_rd_deal(self.db, {"document": item}):
                count += 1
        self.db.commit()
        refresh_attributions(self.db)
        set_setting(self.db, "rd_last_full_sync", datetime.utcnow().isoformat())
        return count


def parse_dt(value: Any) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        return value.replace(tzinfo=None)
    text = str(value).replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(text)
        if dt.tzinfo:
            dt = dt.astimezone().replace(tzinfo=None)
        return dt
    except Exception:
        return None


def extract_rd_document(payload: dict) -> dict:
    doc = payload.get("document") or payload.get("data") or payload
    if isinstance(doc, dict) and "data" in doc and isinstance(doc["data"], dict):
        return doc["data"]
    return doc if isinstance(doc, dict) else {}


def upsert_rd_deal(db: Session, payload: dict) -> RdDeal | None:
    doc = extract_rd_document(payload)
    external_id = str(doc.get("id") or doc.get("_id") or doc.get("deal_id") or "")
    if not external_id:
        return None
    deal = db.scalar(select(RdDeal).where(RdDeal.external_id == external_id))
    if not deal:
        deal = RdDeal(external_id=external_id)
        db.add(deal)
    title = doc.get("name") or doc.get("title") or doc.get("deal_name")
    status = doc.get("status") or doc.get("deal_status")
    amount = doc.get("amount") or doc.get("value") or doc.get("deal_value")
    org = doc.get("organization") or {}
    contact = doc.get("contact") or {}
    partner_name = None
    organization_id = None
    contact_id = None
    if isinstance(org, dict):
        partner_name = org.get("name") or partner_name
        organization_id = org.get("id")
    elif isinstance(org, str):
        organization_id = org
    if isinstance(contact, dict):
        partner_name = partner_name or contact.get("name")
        contact_id = contact.get("id")
    elif isinstance(contact, str):
        contact_id = contact
    partner_name = partner_name or doc.get("organization_name") or doc.get("contact_name") or doc.get("partner_name")

    deal.title = str(title) if title is not None else deal.title
    deal.external_partner_name = str(partner_name) if partner_name else deal.external_partner_name
    deal.status = str(status) if status is not None else deal.status
    try:
        deal.amount = float(amount) if amount is not None else deal.amount
    except Exception:
        pass
    deal.created_at_rd = parse_dt(doc.get("created_at") or doc.get("created_at_rd")) or deal.created_at_rd
    deal.updated_at_rd = parse_dt(doc.get("updated_at") or doc.get("updated_at_rd")) or datetime.utcnow()
    deal.organization_id = str(organization_id) if organization_id else deal.organization_id
    deal.contact_id = str(contact_id) if contact_id else deal.contact_id
    deal.payload_json = json.dumps(payload, ensure_ascii=False, default=str)
    deal.synced_at = datetime.utcnow()

    # Exact alias mapping is deterministic; fuzzy matches are only suggestions and never auto-linked.
    if deal.partner_id is None and deal.external_partner_name:
        alias = db.scalar(select(PartnerAlias).where(
            func.upper(PartnerAlias.alias) == deal.external_partner_name.upper(),
            PartnerAlias.source == "rd_station",
        ))
        if alias:
            deal.partner_id = alias.partner_id
    db.flush()
    return deal
