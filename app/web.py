"""ClinicBot website — the SAME system on the web, not only WhatsApp.

* Pages (server-rendered Jinja2, Arabic RTL, mobile-first, no
  external assets): landing `/`, booking `/book`, owner dashboard
  `/dashboard` (token auth via ADMIN_TOKEN).
* JSON API: services, doctors, availability, book, reschedule,
  cancel, my-appointments, chat, dashboard data.
* Web chat widget: floating bubble on every page, talking to the
  SAME Groq agent in app/agent.py (channel="website") — same tools,
  same router, same human-handoff rules.

Every website booking goes through the exact same atomic
booking.book_atomic() as WhatsApp bookings, so a web patient and a
WhatsApp patient racing for one slot can never both win
(tests/test_website.py proves it).
"""
import re
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel

from . import agent, booking, config
from .db import SessionLocal
from .models import Appointment, Clinic, Conversation, Doctor, Message, Patient, Review, Service

router = APIRouter()
templates = Jinja2Templates(directory="app/templates")


# --- helpers ---------------------------------------------------------------

def _utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def normalize_phone(phone: str) -> str:
    """Egyptian mobile -> international digits, e.g. 01012345678 -> 201012345678.

    Website patients are keyed by phone, exactly like WhatsApp patients
    (whose wa_id IS the phone) — so one person is one Patient row
    across both channels.
    """
    digits = re.sub(r"\D", "", phone or "")
    if digits.startswith("00"):
        digits = digits[2:]
    if len(digits) == 11 and digits.startswith("01"):
        digits = "20" + digits[1:]
    return digits


def _clinic(session, clinic_id: int | None) -> Clinic:
    clinic = None
    if clinic_id:
        clinic = session.get(Clinic, clinic_id)
    if not clinic:
        clinic = session.query(Clinic).order_by(Clinic.id).first()
    if not clinic:
        raise HTTPException(503, "no clinic yet — POST /admin/seed first")
    return clinic


def _appt_dict(session, appt: Appointment) -> dict:
    doc = session.get(Doctor, appt.doctor_id)
    svc = session.get(Service, appt.service_id)
    pat = session.get(Patient, appt.patient_id)
    return {
        "id": appt.id,
        "starts_at": appt.starts_at.strftime("%Y-%m-%d %H:%M"),
        "ends_at": appt.ends_at.strftime("%Y-%m-%d %H:%M"),
        "status": appt.status,
        "doctor": doc.name if doc else "",
        "service": svc.name if svc else "",
        "price_egp": svc.price_egp if svc else 0,
        "patient_name": pat.name if pat else "",
        "phone": pat.phone if pat else "",
        "source": appt.source,
        "cancel_reason": appt.cancel_reason or "",
        "change_reason": appt.change_reason or "",
    }


def _get_or_create_web_patient(session, *, clinic_id: int, name: str,
                               phone: str) -> Patient:
    wa_id = normalize_phone(phone)
    patient = (session.query(Patient)
               .filter_by(clinic_id=clinic_id, wa_id=wa_id).first())
    if not patient:
        patient = Patient(clinic_id=clinic_id, wa_id=wa_id,
                          name=name, phone=wa_id)
        session.add(patient)
        session.commit()
    elif name and not patient.name:
        patient.name = name
        session.commit()
    return patient


def _check_ownership(session, appointment_id: int, phone: str) -> Appointment:
    """The website only lets a patient touch their own appointments:
    the phone they type must match the appointment's patient."""
    appt = session.get(Appointment, appointment_id)
    if not appt:
        raise HTTPException(404, "appointment not found")
    patient = session.get(Patient, appt.patient_id)
    want = normalize_phone(phone)
    if not patient or (patient.phone != want and patient.wa_id != want):
        raise HTTPException(403, "this appointment belongs to another phone number")
    return appt


def _check_admin(request: Request, token: str = ""):
    tok = token or request.headers.get("X-Admin-Token", "")
    if not config.ADMIN_TOKEN or tok != config.ADMIN_TOKEN:
        raise HTTPException(403, "dashboard is disabled or token is wrong — "
                                 "set ADMIN_TOKEN in .env")


def _hours_display(clinic: Clinic) -> list[tuple[str, str]]:
    import json
    ar_days = {"sat": "السبت", "sun": "الأحد", "mon": "الاثنين",
               "tue": "الثلاثاء", "wed": "الأربعاء", "thu": "الخميس",
               "fri": "الجمعة"}
    wh = json.loads(clinic.working_hours_json or "{}")
    out = []
    for key in ("sat", "sun", "mon", "tue", "wed", "thu", "fri"):
        v = wh.get(key)
        out.append((ar_days[key], f"{v[0]} – {v[1]}" if v else "مغلق"))
    return out


# --- pages -----------------------------------------------------------------

@router.get("/", response_class=HTMLResponse)
def landing(request: Request, clinic_id: int | None = None):
    session = SessionLocal()
    try:
        clinic = _clinic(session, clinic_id)
        doctors = session.query(Doctor).filter_by(clinic_id=clinic.id).all()
        services = session.query(Service).filter_by(clinic_id=clinic.id).all()
        return templates.TemplateResponse(request, "index.html", {
            "clinic": clinic, "doctors": doctors, "services": services,
            "hours": _hours_display(clinic)})
    finally:
        session.close()


@router.get("/book", response_class=HTMLResponse)
def book_page(request: Request, clinic_id: int | None = None):
    session = SessionLocal()
    try:
        clinic = _clinic(session, clinic_id)
        doctors = session.query(Doctor).filter_by(clinic_id=clinic.id).all()
        services = session.query(Service).filter_by(clinic_id=clinic.id).all()
        return templates.TemplateResponse(request, "book.html", {
            "clinic": clinic, "doctors": doctors, "services": services})
    finally:
        session.close()


@router.get("/dashboard", response_class=HTMLResponse)
def dashboard_page(request: Request, token: str = ""):
    _check_admin(request, token)
    return templates.TemplateResponse(request, "dashboard.html", {"token": token})


# --- public JSON API -------------------------------------------------------

@router.get("/api/services")
def api_services(clinic_id: int | None = None):
    session = SessionLocal()
    try:
        clinic = _clinic(session, clinic_id)
        return [{"id": s.id, "name": s.name, "duration_min": s.duration_min,
                 "price_egp": s.price_egp}
                for s in session.query(Service).filter_by(clinic_id=clinic.id).all()]
    finally:
        session.close()


@router.get("/api/doctors")
def api_doctors(clinic_id: int | None = None):
    session = SessionLocal()
    try:
        clinic = _clinic(session, clinic_id)
        return [{"id": d.id, "name": d.name, "specialty": d.specialty}
                for d in session.query(Doctor).filter_by(clinic_id=clinic.id).all()]
    finally:
        session.close()


@router.get("/api/availability")
def api_availability(clinic_id: int | None = None, service_id: int = 0,
                     doctor_id: int | None = None,
                     date: str | None = Query(None),
                     day: str | None = Query(None)):
    """Free start times for a service on a day.

    doctor_id optional: omit it and the reply merges every doctor —
    {"free": [...times any doctor has...], "by_doctor": {id: [...]}}.
    `day` is accepted as an alias of `date` (the old endpoint's name).
    """
    day_str = date or day
    if not day_str or not service_id:
        raise HTTPException(400, "service_id and date (YYYY-MM-DD) are required")
    try:
        day_dt = datetime.fromisoformat(day_str)
    except ValueError:
        raise HTTPException(400, "date must be YYYY-MM-DD")
    session = SessionLocal()
    try:
        clinic = _clinic(session, clinic_id)
        if doctor_id:
            slots = booking.free_slots(session, clinic.id, doctor_id,
                                       service_id, day_dt)
            return {"day": day_str,
                    "free": [s.strftime("%H:%M") for s in slots]}
        doctors = session.query(Doctor).filter_by(clinic_id=clinic.id).all()
        merged: set[str] = set()
        by_doctor = {}
        for doc in doctors:
            slots = booking.free_slots(session, clinic.id, doc.id,
                                       service_id, day_dt)
            times = [s.strftime("%H:%M") for s in slots]
            by_doctor[str(doc.id)] = times
            merged.update(times)
        return {"day": day_str, "free": sorted(merged), "by_doctor": by_doctor}
    except booking.NotFound:
        raise HTTPException(404, "clinic/service/doctor not found")
    finally:
        session.close()


class BookIn(BaseModel):
    clinic_id: int | None = None
    service_id: int
    doctor_id: int | None = None  # omit = any doctor
    date: str  # YYYY-MM-DD
    time: str  # HH:MM
    name: str
    phone: str


@router.post("/api/book", status_code=201)
def api_book(body: BookIn):
    if not body.name.strip() or not normalize_phone(body.phone):
        raise HTTPException(400, "name and a valid phone number are required")
    try:
        starts_at = datetime.fromisoformat(f"{body.date}T{body.time}")
    except ValueError:
        raise HTTPException(400, "date must be YYYY-MM-DD and time HH:MM")
    session = SessionLocal()
    try:
        clinic = _clinic(session, body.clinic_id)
        patient = _get_or_create_web_patient(
            session, clinic_id=clinic.id, name=body.name.strip(),
            phone=body.phone)
        patient_id = patient.id
        service = session.get(Service, body.service_id)
        if not service or service.clinic_id != clinic.id:
            raise HTTPException(404, "service not found")
    finally:
        session.close()

    # Doctor choice: explicit, or first doctor free at that time.
    # Each attempt goes through the SAME atomic book_atomic() as
    # WhatsApp bookings — a race with a WhatsApp booking for the
    # same slot has exactly one winner.
    session = SessionLocal()
    try:
        if body.doctor_id:
            doctor_ids = [body.doctor_id]
        else:
            doctor_ids = [d.id for d in session.query(Doctor)
                          .filter_by(clinic_id=clinic.id).all()]
    finally:
        session.close()
    last_error = None
    for doctor_id in doctor_ids:
        try:
            appt = booking.book_atomic(
                clinic_id=clinic.id, doctor_id=doctor_id,
                service_id=body.service_id, patient_id=patient_id,
                starts_at=starts_at, source="website")
            session = SessionLocal()
            try:
                return _appt_dict(session, appt)
            finally:
                session.close()
        except (booking.SlotTaken, booking.OutsideHours, booking.NotFound) as exc:
            last_error = exc
    if isinstance(last_error, booking.OutsideHours):
        raise HTTPException(400, "that time is outside working hours")
    if isinstance(last_error, booking.NotFound):
        raise HTTPException(404, "doctor/service not found")
    raise HTTPException(409, "that slot was just taken — pick another time")


class RescheduleIn(BaseModel):
    appointment_id: int
    phone: str
    date: str
    time: str
    reason: str = ""


@router.post("/api/reschedule")
def api_reschedule(body: RescheduleIn):
    try:
        new_start = datetime.fromisoformat(f"{body.date}T{body.time}")
    except ValueError:
        raise HTTPException(400, "date must be YYYY-MM-DD and time HH:MM")
    session = SessionLocal()
    try:
        _check_ownership(session, body.appointment_id, body.phone)
    finally:
        session.close()
    try:
        appt = booking.reschedule_atomic(
            appointment_id=body.appointment_id, new_start=new_start,
            reason=body.reason)
    except booking.SlotTaken:
        raise HTTPException(409, "the new slot was just taken — pick another time")
    except booking.OutsideHours:
        raise HTTPException(400, "that time is outside working hours")
    except booking.NotFound:
        raise HTTPException(404, "appointment not found")
    session = SessionLocal()
    try:
        return _appt_dict(session, appt)
    finally:
        session.close()


class CancelIn(BaseModel):
    appointment_id: int
    phone: str
    reason: str = ""


@router.post("/api/cancel")
def api_cancel(body: CancelIn):
    session = SessionLocal()
    try:
        _check_ownership(session, body.appointment_id, body.phone)
    finally:
        session.close()
    try:
        appt = booking.cancel_atomic(appointment_id=body.appointment_id,
                                     reason=body.reason)
    except booking.NotFound:
        raise HTTPException(404, "appointment not found")
    session = SessionLocal()
    try:
        return _appt_dict(session, appt)
    finally:
        session.close()


@router.get("/api/my-appointments")
def api_my_appointments(phone: str = "", clinic_id: int | None = None):
    want = normalize_phone(phone)
    if not want:
        raise HTTPException(400, "phone is required")
    session = SessionLocal()
    try:
        clinic = _clinic(session, clinic_id)
        patient = (session.query(Patient)
                   .filter_by(clinic_id=clinic.id, wa_id=want).first())
        if not patient:
            return []
        appts = (session.query(Appointment)
                 .filter_by(patient_id=patient.id, status="booked")
                 .order_by(Appointment.starts_at).all())
        return [_appt_dict(session, a) for a in appts]
    finally:
        session.close()


class ChatIn(BaseModel):
    session_id: str = ""
    clinic_id: int | None = None
    message: str
    name: str = ""
    phone: str = ""


@router.post("/api/chat")
def api_chat(body: ChatIn):
    text = (body.message or "").strip()
    if not text:
        raise HTTPException(400, "message is required")
    session_id = body.session_id.strip() or uuid.uuid4().hex
    session = SessionLocal()
    try:
        clinic = _clinic(session, body.clinic_id)
        clinic_id = clinic.id
    finally:
        session.close()
    # Identity: a phone unifies the patient across website + WhatsApp;
    # without one, the browser session id stands in.
    phone = normalize_phone(body.phone)
    wa_id = phone if phone else f"web-{session_id[:20]}"
    try:
        reply = agent.handle_message(
            clinic_id=clinic_id, wa_id=wa_id, text=text,
            patient_name=body.name.strip(), patient_phone=phone,
            channel="website")
    except Exception:  # noqa: BLE001 - chat must never 500
        reply = ("حصلت مشكلة مؤقتة — ممكن تعيد رسالتك؟ ولو مستعجل، "
                 "حد من العيادة هيرد عليك.")
        needs_human = True
    else:
        session = SessionLocal()
        try:
            conv = (session.query(Conversation)
                    .filter_by(clinic_id=clinic_id, wa_id=wa_id)
                    .order_by(Conversation.id.desc()).first())
            needs_human = bool(conv and conv.needs_human)
        finally:
            session.close()
    return {"reply": reply, "session_id": session_id,
            "needs_human": needs_human}


# --- owner dashboard (token auth, no login system) ---------------------------

@router.get("/api/dashboard")
def api_dashboard(request: Request, token: str = "",
                  clinic_id: int | None = None):
    _check_admin(request, token)
    session = SessionLocal()
    try:
        clinic = _clinic(session, clinic_id)
        today = _utcnow().date()
        start = datetime(today.year, today.month, today.day)
        end = start + timedelta(days=1)
        todays = (session.query(Appointment)
                  .filter_by(clinic_id=clinic.id)
                  .filter(Appointment.starts_at >= start,
                          Appointment.starts_at < end)
                  .order_by(Appointment.starts_at).all())
        upcoming = (session.query(Appointment)
                    .filter_by(clinic_id=clinic.id, status="booked")
                    .filter(Appointment.starts_at >= end)
                    .order_by(Appointment.starts_at).limit(50).all())
        cancelled = (session.query(Appointment)
                     .filter_by(clinic_id=clinic.id, status="cancelled")
                     .order_by(Appointment.id.desc()).limit(20).all())
        humans = (session.query(Conversation)
                  .filter_by(clinic_id=clinic.id, needs_human=True)
                  .order_by(Conversation.id.desc()).limit(20).all())
        human_rows = []
        for conv in humans:
            pat = session.get(Patient, conv.patient_id) if conv.patient_id else None
            last = (session.query(Message)
                    .filter_by(conversation_id=conv.id)
                    .order_by(Message.id.desc()).first())
            human_rows.append({
                "id": conv.id, "channel": conv.channel or "whatsapp",
                "status": conv.status,
                "patient": pat.name if pat and pat.name else (pat.phone if pat else ""),
                "last_message": last.text if last else "",
            })
        reviews = (session.query(Review).join(Appointment)
                   .filter(Appointment.clinic_id == clinic.id)
                   .order_by(Review.id.desc()).limit(20).all())
        review_rows = []
        for rev in reviews:
            appt = session.get(Appointment, rev.appointment_id)
            pat = session.get(Patient, appt.patient_id) if appt else None
            review_rows.append({
                "rating": rev.rating, "comment": rev.comment or "",
                "patient": pat.name if pat and pat.name else "",
                "date": rev.created_at.strftime("%Y-%m-%d") if rev.created_at else "",
            })
        return {
            "clinic": clinic.name,
            "today": [_appt_dict(session, a) for a in todays],
            "upcoming": [_appt_dict(session, a) for a in upcoming],
            "cancelled": [_appt_dict(session, a) for a in cancelled],
            "needs_human": human_rows,
            "reviews": review_rows,
        }
    finally:
        session.close()
