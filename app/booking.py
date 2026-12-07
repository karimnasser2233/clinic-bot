"""Booking engine — the core. Stronger than the n8n version because
every write is a real DB transaction:

* Availability check + insert happen in ONE serialized transaction,
  so two patients racing for the same slot cannot both win.
  SQLite:  BEGIN IMMEDIATE (single writer). Postgres: the doctor row
  is locked with SELECT ... FOR UPDATE.
* A partial UNIQUE index (models.Appointment) is a second line of
  defense at the DB level.
* Reschedule = cancel old slot + book new slot in the same transaction.
"""
import json
import time
from datetime import datetime, time, timedelta, timezone

from sqlalchemy import and_, or_, select
from sqlalchemy.exc import IntegrityError, OperationalError

from .db import SessionLocal, engine
from .models import Appointment, Clinic, Doctor, Patient, Service

SLOT_STEP_MIN = 30
_LOCK_RETRIES = 3  # busy SQLite file: brief retry beats a hard failure


class SlotTaken(Exception):
    pass


class OutsideHours(Exception):
    pass


class NotFound(Exception):
    pass


def _working_hours(clinic: Clinic) -> dict:
    return json.loads(clinic.working_hours_json or "{}")


def _day_window(clinic: Clinic, day: datetime):
    """(open, close) datetimes for a day, or None if the clinic is closed."""
    key = day.strftime("%a").lower()  # mon..sun
    hours = _working_hours(clinic).get(key)
    if not hours:
        return None
    open_t = time.fromisoformat(hours[0])
    close_t = time.fromisoformat(hours[1])
    return (datetime.combine(day.date(), open_t),
            datetime.combine(day.date(), close_t))


def _overlaps(session, doctor_id: int, start: datetime, end: datetime) -> bool:
    q = select(Appointment).where(
        Appointment.doctor_id == doctor_id,
        Appointment.status == "booked",
        Appointment.starts_at < end,
        Appointment.ends_at > start,
    )
    return session.execute(q).first() is not None


def free_slots(session, clinic_id: int, doctor_id: int, service_id: int,
               day: datetime) -> list[datetime]:
    """All free start times for one doctor + service on one day."""
    clinic = session.get(Clinic, clinic_id)
    service = session.get(Service, service_id)
    if not clinic or not service:
        raise NotFound("clinic or service not found")
    window = _day_window(clinic, day)
    if not window:
        return []
    open_at, close_at = window
    dur = timedelta(minutes=service.duration_min)
    slots, cur = [], open_at
    while cur + dur <= close_at:
        if not _overlaps(session, doctor_id, cur, cur + dur):
            slots.append(cur)
        cur += timedelta(minutes=SLOT_STEP_MIN)
    return slots


def book(session, *, clinic_id: int, doctor_id: int, service_id: int,
         patient_id: int, starts_at: datetime, source: str = "whatsapp") -> Appointment:
    """Book one slot. Raises SlotTaken / OutsideHours. Atomic.

    NOTE: callers must run this inside a serialized transaction —
    use book_atomic() below, which opens its own session and transaction.
    """
    clinic = session.get(Clinic, clinic_id)
    service = session.get(Service, service_id)
    doctor = session.get(Doctor, doctor_id)
    patient = session.get(Patient, patient_id)
    if not clinic or not service or not doctor or not patient:
        raise NotFound("clinic/doctor/service/patient not found")
    if doctor.clinic_id != clinic_id or service.clinic_id != clinic_id:
        raise NotFound("doctor/service do not belong to this clinic")

    ends_at = starts_at + timedelta(minutes=service.duration_min)
    window = _day_window(clinic, starts_at)
    if not window or not (window[0] <= starts_at and ends_at <= window[1]):
        raise OutsideHours("requested time is outside working hours")
    if _overlaps(session, doctor_id, starts_at, ends_at):
        raise SlotTaken("slot is already booked")

    appt = Appointment(
        clinic_id=clinic_id, doctor_id=doctor_id, service_id=service_id,
        patient_id=patient_id, starts_at=starts_at, ends_at=ends_at,
        status="booked", source=source,
    )
    session.add(appt)
    return appt


def book_atomic(*, clinic_id: int, doctor_id: int, service_id: int,
                patient_id: int, starts_at: datetime,
                source: str = "whatsapp") -> Appointment:
    """Serialized booking: exactly one of N concurrent racers wins.

    SQLite: every engine transaction is BEGIN IMMEDIATE (see db.py),
    so the overlap check + insert are atomic. Postgres: the doctor
    row is locked with SELECT ... FOR UPDATE inside the transaction.
    A briefly-busy SQLite file is retried instead of failing outright.
    """
    last_exc = None
    for attempt in range(_LOCK_RETRIES):
        session = SessionLocal()
        try:
            with session.begin():
                if engine.dialect.name != "sqlite":
                    session.execute(
                        select(Doctor).where(Doctor.id == doctor_id).with_for_update()
                    )
                appt = book(session, clinic_id=clinic_id, doctor_id=doctor_id,
                            service_id=service_id, patient_id=patient_id,
                            starts_at=starts_at, source=source)
                session.flush()
            # No refresh needed: expire_on_commit=False keeps attributes.
            return appt
        except IntegrityError:
            raise SlotTaken("slot is already booked (unique index)")
        except OperationalError as exc:
            last_exc = exc
            if "locked" not in str(exc).lower() or attempt == _LOCK_RETRIES - 1:
                raise SlotTaken("could not lock the booking — try again")
            time.sleep(0.2 * (attempt + 1))
        finally:
            session.close()
    raise SlotTaken(f"could not lock the booking ({last_exc})")


def reschedule_atomic(*, appointment_id: int, new_start: datetime,
                      reason: str = "") -> Appointment:
    """Move an appointment to a new slot, atomically: the old slot is
    freed and the new slot is taken in the same transaction."""
    session = SessionLocal()
    try:
        with session.begin():
            appt = session.get(Appointment, appointment_id)
            if not appt:
                raise NotFound("appointment not found")
            if engine.dialect.name != "sqlite":
                session.execute(
                    select(Doctor).where(Doctor.id == appt.doctor_id).with_for_update()
                )
            service = session.get(Service, appt.service_id)
            clinic = session.get(Clinic, appt.clinic_id)
            new_end = new_start + timedelta(minutes=service.duration_min)
            window = _day_window(clinic, new_start)
            if not window or not (window[0] <= new_start and new_end <= window[1]):
                raise OutsideHours("new time is outside working hours")
            # Overlap check must ignore the appointment being moved.
            q = select(Appointment).where(
                Appointment.doctor_id == appt.doctor_id,
                Appointment.status == "booked",
                Appointment.id != appt.id,
                Appointment.starts_at < new_end,
                Appointment.ends_at > new_start,
            )
            if session.execute(q).first() is not None:
                raise SlotTaken("new slot is already booked")
            appt.starts_at, appt.ends_at = new_start, new_end
            appt.change_reason = reason
        # No refresh needed: expire_on_commit=False keeps attributes.
        return appt
    finally:
        session.close()


def cancel_atomic(*, appointment_id: int, reason: str = "") -> Appointment:
    session = SessionLocal()
    try:
        appt = session.get(Appointment, appointment_id)
        if not appt:
            raise NotFound("appointment not found")
        appt.status = "cancelled"
        appt.cancel_reason = reason
        session.commit()
        # No refresh needed: expire_on_commit=False keeps attributes.
        return appt
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def upcoming_for_patient(session, patient_id: int):
    q = (select(Appointment)
         .where(Appointment.patient_id == patient_id,
                Appointment.status == "booked",
                Appointment.starts_at >= datetime.now(timezone.utc).replace(tzinfo=None))
         .order_by(Appointment.starts_at))
    return list(session.execute(q).scalars())
