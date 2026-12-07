"""ClinicBot — FastAPI entrypoint.

Endpoints:
  GET  /                  clinic landing page (website)
  GET  /health            JSON health check
  GET  /book              website booking page
  GET  /dashboard         owner dashboard (?token=ADMIN_TOKEN)
  GET  /api/...           website JSON API (see app/web.py)
  GET  /webhook           Meta verification handshake (?hub.mode=subscribe)
  POST /webhook           inbound WhatsApp messages
  GET  /api/clinics       list clinics (demo admin)
  POST /admin/seed        create demo data
  POST /admin/flush       send queued WhatsApp messages now

Run:  uvicorn app.main:app --host 0.0.0.0 --port 8000
"""
from contextlib import asynccontextmanager

from fastapi import FastAPI, Query, Request
from fastapi.responses import PlainTextResponse
from fastapi.staticfiles import StaticFiles

from . import agent, config, scheduler, seed, web, whatsapp
from .db import SessionLocal, init_db
from .models import Appointment, Clinic, Conversation, Message, Patient, Review


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    sched = scheduler.start_scheduler()
    yield
    sched.shutdown()


app = FastAPI(title="ClinicBot", version="0.2.0-website", lifespan=lifespan)
app.mount("/static", StaticFiles(directory="app/static"), name="static")
app.include_router(web.router)


@app.get("/health")
def health():
    return {"ok": True, "service": "ClinicBot", "version": "0.2.0-website"}


@app.get("/webhook")
def verify(hub_mode: str = Query("", alias="hub.mode"),
           hub_verify_token: str = Query("", alias="hub.verify_token"),
           hub_challenge: str = Query("", alias="hub.challenge")):
    if hub_mode == "subscribe" and hub_verify_token == config.WHATSAPP_VERIFY_TOKEN:
        return PlainTextResponse(hub_challenge)
    return PlainTextResponse("forbidden", status_code=403)


@app.post("/webhook")
async def inbound(request: Request):
    payload = await request.json()
    # NOTE: sessions here are deliberately short-lived. This app's SQLite
    # engine begins every transaction IMMEDIATE (see db.py), so a session
    # that stays open across another session's work would hold the write
    # lock and deadlock it. Resolve the clinic, close, then handle, then
    # queue — never hold one session across the agent call.
    phone_number_id = ""
    try:
        phone_number_id = (payload["entry"][0]["changes"][0]["value"]
                           ["metadata"]["phone_number_id"])
    except (KeyError, IndexError, TypeError):
        pass
    session = SessionLocal()
    try:
        clinic = None
        if phone_number_id:
            clinic = session.query(Clinic).filter_by(
                wa_phone_number_id=phone_number_id).first()
        if not clinic:  # single-clinic install / demo fallback
            clinic = session.query(Clinic).order_by(Clinic.id).first()
        if not clinic:
            return {"ok": False, "error": "no clinic — POST /admin/seed first"}
        clinic_id = clinic.id
    finally:
        session.close()

    for msg in whatsapp.parse_incoming(payload):
        try:
            reply = agent.handle_message(
                clinic_id=clinic_id, wa_id=msg["wa_id"], text=msg["text"])
        except Exception:  # noqa: BLE001 - never 500 Meta; hand off instead
            reply = ("أهلًا بيك 🙂 حد من العيادة هيرد عليك بنفسه "
                     "في أقرب وقت.")
        session = SessionLocal()
        try:
            whatsapp.queue_message(session, clinic_id=clinic_id,
                                   wa_id=msg["wa_id"], text=reply)
            # Rating replies (a bare 1-5) after a visit:
            _maybe_record_rating(session, clinic_id, msg["wa_id"], msg["text"])
        finally:
            session.close()
    return {"ok": True}


def _maybe_record_rating(session, clinic_id: int, wa_id: str, text: str):
    """A bare '5' after ask_for_reviews() = a rating. >= 4 gets the
    Google review link; <= 3 is logged for the owner to follow up."""
    if text.strip() not in ("1", "2", "3", "4", "5"):
        return
    patient = session.query(Patient).filter_by(clinic_id=clinic_id, wa_id=wa_id).first()
    if not patient:
        return
    appt = (session.query(Appointment)
            .filter_by(patient_id=patient.id, status="completed")
            .order_by(Appointment.id.desc()).first())
    if not appt or session.query(Review).filter_by(appointment_id=appt.id).first():
        return
    rating = int(text.strip())
    clinic = session.get(Clinic, clinic_id)
    session.add(Review(appointment_id=appt.id, rating=rating))
    session.commit()
    if rating >= 4 and clinic.google_review_link:
        whatsapp.queue_message(
            session, clinic_id=clinic_id, wa_id=wa_id,
            text=(f"شكرًا على تقييمك ({rating}/5) 🌟\n"
                  f"لو تحب تساعد مرضى تانيين يلاقونا، قيّمنا على جوجل هنا:\n{clinic.google_review_link}"))
    elif rating <= 3:
        conv = (session.query(Conversation)
                .filter_by(clinic_id=clinic_id, wa_id=wa_id, status="open")
                .order_by(Conversation.id.desc()).first())
        if conv:
            conv.needs_human = True
            conv.status = "human"
            session.add(Message(conversation_id=conv.id, role="system",
                                text=f"تقييم منخفض ({rating}/5) — يحتاج متابعة بشرية."))
            session.commit()


@app.get("/api/clinics")
def list_clinics():
    session = SessionLocal()
    try:
        return [{"id": c.id, "name": c.name} for c in session.query(Clinic).all()]
    finally:
        session.close()


@app.post("/admin/seed")
def admin_seed():
    return {"clinic_id": seed.seed()}


@app.post("/admin/flush")
def admin_flush():
    return whatsapp.flush_outbox()
