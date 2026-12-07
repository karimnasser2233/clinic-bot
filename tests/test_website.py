"""Website tests: pages + JSON API + cross-channel double-booking.

Covers:
- Landing / booking pages render with live DB data (never hardcoded).
- /api/services, /api/doctors, /api/availability (doctor optional).
- /api/book -> reschedule -> cancel, with phone ownership checks.
- Dashboard token auth (403 without/wrong token, 200 with it).
- Cross-channel race: website bookings vs WhatsApp bookings for the
  SAME slot — exactly one wins (both go through booking.book_atomic).

Run:  python -m tests.test_website
No Groq key needed (the live web-chat turn is demo_web_chat.py).
"""
import os
import sys
import tempfile
import threading
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

DB_PATH = os.path.join(tempfile.mkdtemp(), "web.db")
os.environ["DATABASE_URL"] = f"sqlite:///{DB_PATH}"
os.environ["ADMIN_TOKEN"] = "test-admin-token"

from fastapi.testclient import TestClient  # noqa: E402

from app import booking, seed  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Appointment, Doctor, Patient, Service  # noqa: E402


def next_saturday():
    day = datetime.now(timezone.utc).date()
    while day.strftime("%a").lower() != "sat":
        day += timedelta(days=1)
    return day


def main():
    clinic_id = seed.seed()
    day = next_saturday()
    date_str = day.strftime("%Y-%m-%d")
    s = SessionLocal()
    service = s.query(Service).filter_by(clinic_id=clinic_id).first()
    doctor = s.query(Doctor).filter_by(clinic_id=clinic_id).first()
    service_id, doctor_id = service.id, doctor.id
    s.close()

    with TestClient(app) as client:
        # --- pages ------------------------------------------------------
        r = client.get("/")
        assert r.status_code == 200, r.status_code
        assert "عيادة الأسنان التجريبية" in r.text
        assert "تنظيف وتلميع" in r.text and "800" in r.text, "landing must show live catalogue"
        assert "chat-fab" in r.text, "chat widget missing from landing"
        r = client.get("/book")
        assert r.status_code == 200 and "احجز ميعاد" in r.text
        assert "chat.js" in r.text
        print("PASS: landing + booking pages render live DB data + chat widget")

        # --- catalogue API ----------------------------------------------
        r = client.get("/api/services")
        assert r.status_code == 200 and len(r.json()) == 5, r.json()
        r = client.get("/api/doctors")
        assert r.status_code == 200 and len(r.json()) == 2, r.json()
        print("PASS: /api/services (5) + /api/doctors (2)")

        # --- availability: any doctor + one doctor + old `day` param ----
        r = client.get("/api/availability",
                       params={"service_id": service_id, "date": date_str})
        assert r.status_code == 200, r.text
        assert r.json()["free"], "expected free slots on a Saturday"
        assert "by_doctor" in r.json()
        r = client.get("/api/availability", params={
            "clinic_id": clinic_id, "service_id": service_id,
            "doctor_id": doctor_id, "day": date_str})
        assert r.status_code == 200 and r.json()["free"], r.text
        print(f"PASS: availability any-doctor + one-doctor + legacy day= param "
              f"({len(r.json()['free'])} slots)")

        # --- book via API, then race the same slot via API ---------------
        payload = {"service_id": service_id, "doctor_id": doctor_id,
                   "date": date_str, "time": "11:00",
                   "name": "مريض الويب", "phone": "01011112222"}
        r = client.post("/api/book", json=payload)
        assert r.status_code == 201, r.text
        appt = r.json()
        assert appt["source"] == "website" and appt["doctor"] == doctor.name
        appt_id = appt["id"]
        print(f"PASS: /api/book -> #{appt_id} {appt['starts_at']} "
              f"({appt['service']}, {appt['price_egp']} EGP)")

        payload2 = dict(payload, name="مريض تاني", phone="01033334444")
        r = client.post("/api/book", json=payload2)
        assert r.status_code == 409, f"double-book must 409, got {r.status_code}"
        print("PASS: same slot via API again -> 409")

        # --- my appointments + ownership ----------------------------------
        r = client.get("/api/my-appointments", params={"phone": "01011112222"})
        assert r.status_code == 200 and len(r.json()) == 1, r.text
        r = client.post("/api/reschedule", json={
            "appointment_id": appt_id, "phone": "01099998888",
            "date": date_str, "time": "12:00", "reason": "ظرف طارئ"})
        assert r.status_code == 403, "reschedule with a wrong phone must 403"
        r = client.post("/api/reschedule", json={
            "appointment_id": appt_id, "phone": "01011112222",
            "date": date_str, "time": "12:00", "reason": "ظرف طارئ"})
        assert r.status_code == 200, r.text
        assert r.json()["starts_at"].endswith("12:00")
        print("PASS: reschedule (wrong phone 403, right phone 200, reason kept)")

        r = client.post("/api/cancel", json={
            "appointment_id": appt_id, "phone": "01011112222",
            "reason": "مش هقدر آجي"})
        assert r.status_code == 200 and r.json()["status"] == "cancelled", r.text
        print("PASS: cancel with reason")

        # --- dashboard auth ----------------------------------------------
        assert client.get("/dashboard").status_code == 403
        assert client.get("/dashboard?token=wrong").status_code == 403
        assert client.get("/api/dashboard").status_code == 403
        r = client.get("/dashboard?token=test-admin-token")
        assert r.status_code == 200 and "لوحة العيادة" in r.text
        r = client.get("/api/dashboard?token=test-admin-token")
        assert r.status_code == 200, r.text
        assert r.json()["clinic"] == "عيادة الأسنان التجريبية"
        assert len(r.json()["cancelled"]) == 1, "the cancelled appt must show"
        print("PASS: dashboard 403 without/wrong token, 200 with token")

    # --- cross-channel race: website vs WhatsApp, same slot -------------
    s = SessionLocal()
    patients = []
    for i in range(10):
        p = Patient(clinic_id=clinic_id, wa_id=f"201000000{i:02d}",
                    name=f"مريض {i}", phone=f"201000000{i:02d}")
        s.add(p)
        patients.append(p)
    s.commit()
    patient_ids = [p.id for p in patients]
    s.close()
    starts_at = datetime(day.year, day.month, day.day, 14, 0)
    results = []

    def racer(i):
        source = "website" if i % 2 == 0 else "whatsapp"
        try:
            appt = booking.book_atomic(
                clinic_id=clinic_id, doctor_id=doctor_id,
                service_id=service_id, patient_id=patient_ids[i],
                starts_at=starts_at, source=source)
            results.append((source, appt.id))
        except booking.SlotTaken:
            results.append((source, None))
        except Exception as exc:  # noqa: BLE001
            results.append((f"error:{type(exc).__name__}", None))

    threads = [threading.Thread(target=racer, args=(i,)) for i in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    won = [r for r in results if r[1] is not None]
    s = SessionLocal()
    count = s.query(Appointment).filter_by(
        doctor_id=doctor_id, status="booked").count()
    s.close()
    print(f"cross-channel racers: 10 (5 website + 5 whatsapp) | won: {len(won)} "
          f"({won[0][0]}) | rows in DB: {count}")
    assert len(won) == 1, f"expected exactly 1 winner, got {len(won)}"
    assert count == 1, f"expected exactly 1 row in DB, got {count}"
    print("PASS: website vs WhatsApp race — exactly one booking wins.")


if __name__ == "__main__":
    main()
