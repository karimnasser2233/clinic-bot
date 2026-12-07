"""Reminder + follow-up scheduler (APScheduler).

Jobs, all free (no paid service):
- every 15 min: 24h and 2h reminders for booked appointments.
- every hour: after a visit, ask for a 1-5 rating; rating >= 4 gets
  the clinic's Google review link; rating <= 3 is just logged.
- daily: a patient who never replied to a question gets one
  follow-up the next day.
- every 5 min: flush the WhatsApp outbox queue.
"""
from datetime import datetime, timedelta, timezone


def _utcnow():
    """Naive UTC now — the app-wide convention (SQLite has no tz)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


from sqlalchemy import select

from . import whatsapp
from .db import SessionLocal
from .models import Appointment, Clinic, Conversation, Message, Patient


def _queue(session, clinic_id, wa_id, text):
    whatsapp.queue_message(session, clinic_id=clinic_id, wa_id=wa_id, text=text)


def send_reminders():
    """24h + 2h reminders. Flags on the appointment prevent duplicates."""
    session = SessionLocal()
    try:
        now = _utcnow()
        appts = session.execute(
            select(Appointment).where(Appointment.status == "booked")
        ).scalars().all()
        for appt in appts:
            patient = session.get(Patient, appt.patient_id)
            clinic = session.get(Clinic, appt.clinic_id)
            until = appt.starts_at - now
            if not appt.reminder_24h_sent and timedelta(hours=20) <= until <= timedelta(hours=28):
                _queue(session, appt.clinic_id, patient.wa_id,
                       f"تذكير: عندك ميعاد بكرة {appt.starts_at:%Y-%m-%d الساعة %H:%M} "
                       f"في {clinic.name}. لو محتاج تعدل أو تلغي، رد علينا هنا.")
                appt.reminder_24h_sent = True
            elif not appt.reminder_2h_sent and timedelta(0) <= until <= timedelta(hours=2, minutes=30):
                _queue(session, appt.clinic_id, patient.wa_id,
                       f"تذكير: ميعادك النهاردة {appt.starts_at:%H:%M} في {clinic.name} — "
                       "مستنيينك، ولو هتتأخر بلغنا.")
                appt.reminder_2h_sent = True
        session.commit()
    finally:
        session.close()


def ask_for_reviews():
    """After a visit (appointment time passed, still 'booked'), mark it
    completed and ask for a rating. The rating itself arrives as a
    WhatsApp reply and is handled in main.py; here we only ask."""
    session = SessionLocal()
    try:
        now = _utcnow()
        appts = session.execute(
            select(Appointment).where(
                Appointment.status == "booked", Appointment.ends_at <= now)
        ).scalars().all()
        for appt in appts:
            appt.status = "completed"
            patient = session.get(Patient, appt.patient_id)
            clinic = session.get(Clinic, appt.clinic_id)
            if not appt.review_asked:
                _queue(session, appt.clinic_id, patient.wa_id,
                       f"نتمنى تكون زيارتك لـ{clinic.name} كانت مريحة 🌿\n"
                       "ممكن تقيّم تجربتك من 1 لـ 5؟ رد برقم بس.")
                appt.review_asked = True
        session.commit()
    finally:
        session.close()


def follow_up_no_reply():
    """One follow-up, next day, for patients who never replied.
    (A conversation is 'unanswered' if the last message is ours and
    it is older than 20h but newer than 48h — so we ask exactly once.)"""
    session = SessionLocal()
    try:
        now = _utcnow()
        convs = session.execute(
            select(Conversation).where(Conversation.status == "open")
        ).scalars().all()
        for conv in convs:
            last = (session.query(Message)
                    .filter_by(conversation_id=conv.id)
                    .order_by(Message.id.desc()).first())
            if not last or last.role != "assistant":
                continue
            age = now - last.created_at
            if timedelta(hours=20) <= age <= timedelta(hours=48):
                patient = session.get(Patient, conv.patient_id) if conv.patient_id else None
                if not patient:
                    continue
                clinic = session.get(Clinic, conv.clinic_id)
                _queue(session, conv.clinic_id, patient.wa_id,
                       f"لسه مستنيين ردك يا {patient.name or 'صديقنا'} 🙂\n"
                       "لو تحب تحجز ميعاد أو عندك أي سؤال عن خدمات "
                       f"{clinic.name}، احنا هنا.")
                conv.status = "followed_up"
        session.commit()
    finally:
        session.close()


def start_scheduler():
    from apscheduler.schedulers.background import BackgroundScheduler
    sched = BackgroundScheduler(timezone="UTC")
    sched.add_job(send_reminders, "interval", minutes=15, id="reminders")
    sched.add_job(ask_for_reviews, "interval", minutes=60, id="reviews")
    sched.add_job(follow_up_no_reply, "interval", hours=6, id="followups")
    sched.add_job(whatsapp.flush_outbox, "interval", minutes=5, id="outbox")
    sched.start()
    return sched
