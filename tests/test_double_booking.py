"""Proof that two patients can NEVER double-book the same slot.

10 threads race to book the SAME doctor at the SAME time.
Expected: exactly 1 succeeds, 9 get SlotTaken, and the DB holds
exactly 1 booked appointment for that slot.

Run:  python -m tests.test_double_booking
"""
import os
import sys
import tempfile
import threading
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

DB_PATH = os.path.join(tempfile.mkdtemp(), "race.db")
os.environ["DATABASE_URL"] = f"sqlite:///{DB_PATH}"

from app import booking  # noqa: E402
from app.db import SessionLocal, init_db  # noqa: E402
from app.models import Appointment, Clinic, Doctor, Patient, Service  # noqa: E402


def setup():
    init_db()
    s = SessionLocal()
    clinic = Clinic(name="عيادة اختبار", working_hours_json=(
        '{"sat": ["10:00", "22:00"], "sun": ["10:00", "22:00"], '
        '"mon": ["10:00", "22:00"], "tue": ["10:00", "22:00"], '
        '"wed": ["10:00", "22:00"], "thu": ["10:00", "22:00"], "fri": null}'))
    s.add(clinic)
    s.flush()
    doctor = Doctor(clinic_id=clinic.id, name="د. اختبار")
    service = Service(clinic_id=clinic.id, name="تنظيف", duration_min=30, price_egp=800)
    s.add_all([doctor, service])
    s.flush()
    patients = []
    for i in range(10):
        p = Patient(clinic_id=clinic.id, wa_id=f"2010000000{i:02d}", name=f"مريض {i}")
        s.add(p)
        patients.append(p)
    s.commit()
    ids = (clinic.id, doctor.id, service.id, [p.id for p in patients])
    s.close()
    return ids


def main():
    clinic_id, doctor_id, service_id, patient_ids = setup()
    # Next Saturday 11:00 (a working day for the test clinic).
    day = datetime.now(timezone.utc).date()
    while day.strftime("%a").lower() != "sat":
        day += timedelta(days=1)
    starts_at = datetime(day.year, day.month, day.day, 11, 0)

    results = []

    def racer(i):
        try:
            appt = booking.book_atomic(
                clinic_id=clinic_id, doctor_id=doctor_id, service_id=service_id,
                patient_id=patient_ids[i], starts_at=starts_at)
            results.append(("booked", appt.id))
        except booking.SlotTaken:
            results.append(("taken", None))
        except Exception as exc:  # noqa: BLE001
            results.append((f"error:{type(exc).__name__}", None))

    threads = [threading.Thread(target=racer, args=(i,)) for i in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    won = [r for r in results if r[0] == "booked"]
    taken = [r for r in results if r[0] == "taken"]
    s = SessionLocal()
    count = s.query(Appointment).filter_by(
        doctor_id=doctor_id, status="booked").count()
    s.close()
    print(f"racers: 10 | booked: {len(won)} | rejected: {len(taken)} | "
          f"errors: {len(results) - len(won) - len(taken)} | rows in DB: {count}")
    assert len(won) == 1, f"expected exactly 1 winner, got {len(won)}"
    assert len(taken) == 9, f"expected 9 rejections, got {len(taken)}"
    assert count == 1, f"expected exactly 1 row in DB, got {count}"
    print("PASS: concurrent double-booking is impossible.")


if __name__ == "__main__":
    main()
