"""End-to-end simulated WhatsApp booking conversation.

No Meta account needed: we call the same agent.handle_message() the
webhook calls, with a fresh DB + demo seed. Requires GROQ_API_KEY in
the environment (real Groq free-tier call).

Run:  python demo_conversation.py
"""
import os
import sys
import tempfile
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

DB_PATH = os.path.join(tempfile.mkdtemp(), "demo.db")
os.environ["DATABASE_URL"] = f"sqlite:///{DB_PATH}"

from app import seed  # noqa: E402
from app.agent import handle_message  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.models import Appointment, Doctor, Service  # noqa: E402

AR_DAYS = {"sat": "السبت", "sun": "الأحد", "mon": "الاثنين", "tue": "الثلاثاء",
           "wed": "الأربعاء", "thu": "الخميس", "fri": "الجمعة"}


def next_working_day():
    """Next day that is not Friday (clinic closed)."""
    d = datetime.now() + timedelta(days=1)
    while d.strftime("%a").lower() == "fri":
        d += timedelta(days=1)
    return d


def main():
    clinic_id = seed.seed()
    day = next_working_day()
    day_name = AR_DAYS[day.strftime("%a").lower()]
    date_str = day.strftime("%Y-%m-%d")
    wa_id = "201111111111"

    turns = [
        "مساء الخير",
        "بكام التنظيف والتلميع؟",
        "غالي شوية، العيادة اللي جنبي أرخص",
        f"طيب احجز لي تنظيف وتلميع يوم {day_name} {day.day} ديسمبر الساعة 5 مساءً",
    ]
    print("=== محادثة واتساب محاكاة (عيادة الأسنان التجريبية) ===")
    for text in turns:
        print(f"\n🧑 المريض: {text}")
        reply = handle_message(clinic_id=clinic_id, wa_id=wa_id, text=text)
        print(f"🤖 البوت: {reply}")

    s = SessionLocal()
    appts = s.query(Appointment).filter_by(clinic_id=clinic_id, status="booked").all()
    if not appts:
        print("\n🧑 المريض: أي دكتور متاح، احجز")
        reply = handle_message(clinic_id=clinic_id, wa_id=wa_id,
                               text="أي دكتور متاح، احجز")
        print(f"🤖 البوت: {reply}")
        appts = s.query(Appointment).filter_by(clinic_id=clinic_id, status="booked").all()

    print("\n=== النتيجة في قاعدة البيانات ===")
    assert appts, "no appointment was booked!"
    for a in appts:
        doc = s.get(Doctor, a.doctor_id)
        svc = s.get(Service, a.service_id)
        print(f"حجز #{a.id}: {svc.name} مع {doc.name} — {a.starts_at:%Y-%m-%d %H:%M} "
              f"({a.status}) — {svc.price_egp} جنيه")
        assert a.starts_at.strftime("%Y-%m-%d") == date_str, "wrong day booked"
        assert a.starts_at.hour == 17, "wrong hour booked"
    print("PASS: end-to-end booking works through the agent tools.")
    s.close()


if __name__ == "__main__":
    main()
