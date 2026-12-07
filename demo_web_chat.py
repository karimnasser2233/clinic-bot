"""End-to-end simulated WEBSITE chat booking conversation.

Same flow as demo_conversation.py, but through the website:
HTTP POST /api/chat (channel="website") with a browser session id,
then verifies the booking landed in the DB with source="website"
and the conversation row is stored with channel="website".

No Meta account needed. Requires GROQ_API_KEY in the environment
(real Groq free-tier call).

Run:  GROQ_API_KEY=... python demo_web_chat.py
"""
import os
import sys
import tempfile
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

DB_PATH = os.path.join(tempfile.mkdtemp(), "webchat.db")
os.environ["DATABASE_URL"] = f"sqlite:///{DB_PATH}"
os.environ["ADMIN_TOKEN"] = "test-admin-token"

from fastapi.testclient import TestClient  # noqa: E402

from app import seed  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Appointment, Conversation, Doctor, Service  # noqa: E402

AR_DAYS = {"sat": "السبت", "sun": "الأحد", "mon": "الاثنين", "tue": "الثلاثاء",
           "wed": "الأربعاء", "thu": "الخميس", "fri": "الجمعة"}


def next_working_day():
    d = datetime.now() + timedelta(days=1)
    while d.strftime("%a").lower() == "fri":
        d += timedelta(days=1)
    return d


def main():
    clinic_id = seed.seed()
    day = next_working_day()
    day_name = AR_DAYS[day.strftime("%a").lower()]
    date_str = day.strftime("%Y-%m-%d")
    session_id = "demo-web-session-001"

    turns = [
        "مساء الخير",
        "بكام التنظيف والتلميع؟",
        "غالي شوية، العيادة اللي جنبي أرخص",
        f"طيب احجز لي تنظيف وتلميع يوم {day_name} {day.day} ديسمبر الساعة 5 مساءً",
    ]
    print("=== محادثة موقع محاكاة (عيادة الأسنان التجريبية) ===")
    with TestClient(app) as client:
        for text in turns:
            print(f"\n🧑 المريض (موقع): {text}")
            r = client.post("/api/chat", json={
                "session_id": session_id, "message": text,
                "name": "مريض الموقع", "phone": "01055556666"})
            assert r.status_code == 200, r.text
            print(f"🤖 البوت: {r.json()['reply']}")

        s = SessionLocal()
        appts = s.query(Appointment).filter_by(
            clinic_id=clinic_id, status="booked").all()
        if not appts:
            print("\n🧑 المريض (موقع): أي دكتور متاح، احجز")
            r = client.post("/api/chat", json={
                "session_id": session_id, "message": "أي دكتور متاح، احجز",
                "name": "مريض الموقع", "phone": "01055556666"})
            print(f"🤖 البوت: {r.json()['reply']}")
            appts = s.query(Appointment).filter_by(
                clinic_id=clinic_id, status="booked").all()

        print("\n=== النتيجة في قاعدة البيانات ===")
        assert appts, "no appointment was booked via web chat!"
        for a in appts:
            doc = s.get(Doctor, a.doctor_id)
            svc = s.get(Service, a.service_id)
            print(f"حجز #{a.id}: {svc.name} مع {doc.name} — {a.starts_at:%Y-%m-%d %H:%M} "
                  f"({a.status}) — {svc.price_egp} جنيه — source={a.source}")
            assert a.source == "website", "booking must be source=website"
            assert a.starts_at.strftime("%Y-%m-%d") == date_str, "wrong day booked"
            assert a.starts_at.hour == 17, "wrong hour booked"
        convs = (s.query(Conversation)
                 .filter_by(clinic_id=clinic_id, channel="website").all())
        assert convs, "no website conversation stored!"
        print(f"محادثات موقع محفوظة: {len(convs)} (channel=website)")
        s.close()
    print("PASS: end-to-end website chat booking works through the agent tools.")


if __name__ == "__main__":
    main()
