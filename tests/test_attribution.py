from datetime import datetime
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.models import Base, Attribution, Partner, RdDeal, Staff, Visit
from app.services import refresh_attributions


def session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    return Session()


def seed(db):
    p = Partner(canonical_name="ARQUITETO TESTE", visit_cadence_days=30)
    s = Staff(name="VENDEDOR")
    db.add_all([p, s]); db.flush()
    return p, s


def test_same_month_after_visit_is_attributed():
    db = session(); p, s = seed(db)
    v = Visit(partner_id=p.id, staff_id=s.id, occurred_at=datetime(2026,8,10,10), status="completed")
    d = RdDeal(external_id="1", partner_id=p.id, created_at_rd=datetime(2026,8,20,9))
    db.add_all([v,d]); db.commit(); refresh_attributions(db)
    a = db.scalar(select(Attribution).where(Attribution.rd_deal_id==d.id))
    assert a and a.attribution_type == "same_month" and a.days_after_visit == 10


def test_next_month_is_attributed():
    db = session(); p, s = seed(db)
    v = Visit(partner_id=p.id, staff_id=s.id, occurred_at=datetime(2026,8,28,10), status="completed")
    d = RdDeal(external_id="2", partner_id=p.id, created_at_rd=datetime(2026,9,8,9))
    db.add_all([v,d]); db.commit(); refresh_attributions(db)
    a = db.scalar(select(Attribution).where(Attribution.rd_deal_id==d.id))
    assert a and a.attribution_type == "next_month"


def test_project_before_visit_is_not_attributed():
    db = session(); p, s = seed(db)
    v = Visit(partner_id=p.id, staff_id=s.id, occurred_at=datetime(2026,8,20,10), status="completed")
    d = RdDeal(external_id="3", partner_id=p.id, created_at_rd=datetime(2026,8,5,9))
    db.add_all([v,d]); db.commit(); refresh_attributions(db)
    assert db.scalar(select(Attribution).where(Attribution.rd_deal_id==d.id)) is None


def test_latest_prior_visit_wins():
    db = session(); p, s = seed(db)
    v1 = Visit(partner_id=p.id, staff_id=s.id, occurred_at=datetime(2026,8,2,10), status="completed")
    v2 = Visit(partner_id=p.id, staff_id=s.id, occurred_at=datetime(2026,8,18,10), status="completed")
    d = RdDeal(external_id="4", partner_id=p.id, created_at_rd=datetime(2026,8,22,9))
    db.add_all([v1,v2,d]); db.commit(); refresh_attributions(db)
    a = db.scalar(select(Attribution).where(Attribution.rd_deal_id==d.id))
    assert a and a.visit_id == v2.id and a.days_after_visit == 4
