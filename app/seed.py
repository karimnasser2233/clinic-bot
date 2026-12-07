"""Seed demo data: one dental clinic, 2 doctors, 5 services.
Run:  python -m app.seed   (or POST /admin/seed)
Safe to re-run — it skips if the demo clinic already exists."""
import json
import os

from .db import SessionLocal, init_db
from .models import Clinic, Doctor, Service

WORKING_HOURS = {  # Sat-Thu 10:00-22:00, Fri closed
    "sat": ["10:00", "22:00"], "sun": ["10:00", "22:00"],
    "mon": ["10:00", "22:00"], "tue": ["10:00", "22:00"],
    "wed": ["10:00", "22:00"], "thu": ["10:00", "22:00"],
    "fri": None,
}

SERVICES = [
    ("كشف وتشخيص", 30, 300),
    ("تنظيف وتلميع", 45, 800),
    ("حشو تجميلي", 60, 1200),
    ("تقويم — جلسة متابعة", 30, 500),
    ("زراعة — استشارة", 45, 0),
]


def seed():
    init_db()
    session = SessionLocal()
    try:
        existing = session.query(Clinic).filter_by(name="عيادة الأسنان التجريبية").first()
        if existing:
            print("demo clinic already exists, id =", existing.id)
            return existing.id
        clinic = Clinic(
            name="عيادة الأسنان التجريبية",
            whatsapp_number="+201000000000",
            wa_phone_number_id=os.environ.get("WHATSAPP_PHONE_NUMBER_ID", ""),
            working_hours_json=json.dumps(WORKING_HOURS, ensure_ascii=False),
            google_review_link="https://g.page/r/REPLACE_WITH_CLINIC_LINK/review",
            owner_email="owner@example.com",
            timezone="Africa/Cairo",
        )
        session.add(clinic)
        session.flush()
        for name, spec in (("د. أحمد سمير", "طب أسنان عام"),
                           ("د. منى حسن", "تقويم وزراعة")):
            session.add(Doctor(clinic_id=clinic.id, name=name, specialty=spec))
        for name, dur, price in SERVICES:
            session.add(Service(clinic_id=clinic.id, name=name,
                                duration_min=dur, price_egp=price))
        session.commit()
        print("seeded demo clinic id =", clinic.id)
        return clinic.id
    finally:
        session.close()


if __name__ == "__main__":
    seed()
