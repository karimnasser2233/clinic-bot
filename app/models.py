"""Multi-tenant schema. One deployment serves many clinics.

Design notes:
- Every row that belongs to a clinic carries clinic_id.
- Appointment double-booking is prevented at TWO levels:
  1. booking.py runs the overlap check + insert inside one
     serialized transaction (BEGIN IMMEDIATE on SQLite,
     SELECT ... FOR UPDATE on Postgres).
  2. A partial UNIQUE index on (doctor_id, starts_at) for booked
     appointments makes a double-book impossible even if the
     application code is bypassed.
"""
from datetime import datetime, timezone


def _utcnow():
    """Naive UTC now — the app-wide convention (SQLite has no tz)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)

from sqlalchemy import (
    Boolean, DateTime, ForeignKey, Index, Integer, String, Text,
    UniqueConstraint, create_engine,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class Clinic(Base):
    __tablename__ = "clinics"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    whatsapp_number: Mapped[str] = mapped_column(String(30), default="")
    # Meta Cloud API phone_number_id of this clinic's WhatsApp number.
    # The webhook routes each incoming message to the clinic whose
    # wa_phone_number_id matches the payload metadata.
    wa_phone_number_id: Mapped[str] = mapped_column(String(50), default="")
    # Working hours: {"sat": ["10:00", "22:00"], ... "fri": null} (null = closed)
    working_hours_json: Mapped[str] = mapped_column(Text, default="{}")
    google_review_link: Mapped[str] = mapped_column(String(500), default="")
    owner_email: Mapped[str] = mapped_column(String(200), default="")
    timezone: Mapped[str] = mapped_column(String(50), default="Africa/Cairo")

    doctors = relationship("Doctor", back_populates="clinic")
    services = relationship("Service", back_populates="clinic")
    patients = relationship("Patient", back_populates="clinic")


class Doctor(Base):
    __tablename__ = "doctors"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    clinic_id: Mapped[int] = mapped_column(ForeignKey("clinics.id"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    specialty: Mapped[str] = mapped_column(String(200), default="")

    clinic = relationship("Clinic", back_populates="doctors")


class Service(Base):
    __tablename__ = "services"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    clinic_id: Mapped[int] = mapped_column(ForeignKey("clinics.id"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    duration_min: Mapped[int] = mapped_column(Integer, default=30)
    price_egp: Mapped[int] = mapped_column(Integer, default=0)

    clinic = relationship("Clinic", back_populates="services")


class Patient(Base):
    __tablename__ = "patients"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    clinic_id: Mapped[int] = mapped_column(ForeignKey("clinics.id"), index=True)
    wa_id: Mapped[str] = mapped_column(String(30))  # WhatsApp sender id
    name: Mapped[str] = mapped_column(String(200), default="")
    phone: Mapped[str] = mapped_column(String(30), default="")
    notes: Mapped[str] = mapped_column(Text, default="")       # staff notes
    personality: Mapped[str] = mapped_column(Text, default="")  # e.g. "prefers mornings, anxious"
    memory: Mapped[str] = mapped_column(Text, default="")       # rolling summary of the patient

    clinic = relationship("Clinic", back_populates="patients")

    __table_args__ = (UniqueConstraint("clinic_id", "wa_id", name="uq_patient_clinic_wa"),)


class Appointment(Base):
    __tablename__ = "appointments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    clinic_id: Mapped[int] = mapped_column(ForeignKey("clinics.id"), index=True)
    doctor_id: Mapped[int] = mapped_column(ForeignKey("doctors.id"), index=True)
    service_id: Mapped[int] = mapped_column(ForeignKey("services.id"))
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id"), index=True)
    starts_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    ends_at: Mapped[datetime] = mapped_column(DateTime)
    # booked | completed | cancelled | no_show
    status: Mapped[str] = mapped_column(String(20), default="booked")
    cancel_reason: Mapped[str] = mapped_column(Text, default="")
    change_reason: Mapped[str] = mapped_column(Text, default="")
    source: Mapped[str] = mapped_column(String(30), default="whatsapp")
    reminder_24h_sent: Mapped[bool] = mapped_column(Boolean, default=False)
    reminder_2h_sent: Mapped[bool] = mapped_column(Boolean, default=False)
    review_asked: Mapped[bool] = mapped_column(Boolean, default=False)

    __table_args__ = (
        # Second line of defense: a doctor can never have two BOOKED
        # appointments starting at the same time, at the DB level.
        Index(
            "uq_doctor_start_booked",
            "doctor_id", "starts_at",
            unique=True,
            sqlite_where=(status == "booked"),
            postgresql_where=(status == "booked"),
        ),
    )


class Review(Base):
    __tablename__ = "reviews"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    appointment_id: Mapped[int] = mapped_column(ForeignKey("appointments.id"), index=True)
    rating: Mapped[int] = mapped_column(Integer)  # 1..5
    comment: Mapped[str] = mapped_column(Text, default="")
    google_review_sent: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)


class Conversation(Base):
    __tablename__ = "conversations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    clinic_id: Mapped[int] = mapped_column(ForeignKey("clinics.id"), index=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id"), nullable=True)
    wa_id: Mapped[str] = mapped_column(String(30), index=True)
    # Where the conversation happens: "whatsapp" | "website".
    # (Website patients are keyed by phone, or by a web session id
    # "web-<hex>" until they give a phone number.)
    channel: Mapped[str] = mapped_column(String(20), default="whatsapp")
    status: Mapped[str] = mapped_column(String(20), default="open")  # open | closed | human
    needs_human: Mapped[bool] = mapped_column(Boolean, default=False)
    summary: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)


class Message(Base):
    __tablename__ = "messages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    conversation_id: Mapped[int] = mapped_column(ForeignKey("conversations.id"), index=True)
    role: Mapped[str] = mapped_column(String(20))  # user | assistant | system
    text: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)


class Outbox(Base):
    """Queued outbound WhatsApp messages. A worker sends pending rows
    via the Cloud API and marks them sent/failed — so a crash never
    loses a reply, and sending never blocks the webhook."""
    __tablename__ = "outbox"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    clinic_id: Mapped[int] = mapped_column(ForeignKey("clinics.id"), index=True)
    wa_id: Mapped[str] = mapped_column(String(30))
    text: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="pending")  # pending|sent|failed
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)
