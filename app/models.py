from datetime import datetime, timezone
from sqlalchemy import Column, Integer, String, Boolean, Date, DateTime, ForeignKey, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import relationship
from app.database import Base


class Doctor(Base):
    __tablename__ = "doctors"

    id = Column(Integer, primary_key=True, index=True)
    full_name = Column(String(120), nullable=False)
    specialty_note = Column(String(150), default="Cardiología Clínica")
    google_calendar_id = Column(String(200), nullable=False)
    slot_duration_minutes = Column(Integer, default=30)
    # Días de la semana: 0=Lunes ... 6=Domingo
    working_hours = Column(JSONB, nullable=False)
    is_active = Column(Boolean, default=True)

    appointments = relationship("Appointment", back_populates="doctor")


class Patient(Base):
    __tablename__ = "patients"

    id = Column(Integer, primary_key=True, index=True)
    phone_number = Column(String, unique=True, index=True, nullable=False)
    full_name = Column(String, nullable=False)
    document_id = Column(String, nullable=False)
    secondary_phone = Column(String, nullable=True)
    address = Column(String, nullable=True)

    appointments = relationship("Appointment", back_populates="patient")


class Appointment(Base):
    __tablename__ = "appointments"

    id = Column(Integer, primary_key=True, index=True)
    doctor_id = Column(Integer, ForeignKey("doctors.id"), nullable=False)
    patient_id = Column(Integer, ForeignKey("patients.id"), nullable=False)
    start_time = Column(DateTime(timezone=True), nullable=False)
    end_time = Column(DateTime(timezone=True), nullable=False)
    visit_type = Column(String(30), default="PRIMERA_VEZ")  # PRIMERA_VEZ | CONTROL
    symptoms_notes = Column(Text, nullable=True)
    status = Column(String(20), default="CONFIRMED")  # PENDING | CONFIRMED | CANCELLED
    google_event_id = Column(String(200), nullable=True)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

    # Seguimiento de recordatorios (10d / 5d / 1d) y cancelación automática
    patient_confirmed = Column(Boolean, default=False)
    reminder_10d_sent_at = Column(DateTime(timezone=True), nullable=True)
    reminder_5d_sent_at = Column(DateTime(timezone=True), nullable=True)
    reminder_1d_sent_at = Column(DateTime(timezone=True), nullable=True)
    reminder_1d_type = Column(String(20), nullable=True)  # SIMPLE | CONDITIONAL
    confirmed_10d_at = Column(DateTime(timezone=True), nullable=True)
    confirmed_5d_at = Column(DateTime(timezone=True), nullable=True)
    confirmed_1d_at = Column(DateTime(timezone=True), nullable=True)
    cancelled_at = Column(DateTime(timezone=True), nullable=True)
    cancellation_reason = Column(String(50), nullable=True)

    doctor = relationship("Doctor", back_populates="appointments")
    patient = relationship("Patient", back_populates="appointments")


class WaitlistEntry(Base):
    __tablename__ = "waitlist_entries"

    id = Column(Integer, primary_key=True, index=True)
    doctor_id = Column(Integer, ForeignKey("doctors.id"), nullable=False, index=True)
    phone_number = Column(String(30), nullable=False, index=True)
    patient_name = Column(String(120), nullable=False)
    service_label = Column(String(200), nullable=True)
    duration_minutes = Column(Integer, nullable=False, default=30)
    target_start_date = Column(Date, nullable=False)
    target_end_date = Column(Date, nullable=False)
    status = Column(String(20), nullable=False, default="ACTIVE", index=True)  # ACTIVE | BOOKED | CANCELLED | EXPIRED
    last_notified_at = Column(DateTime(timezone=True), nullable=True)
    last_notified_date = Column(Date, nullable=True)
    notifications_sent = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

    doctor = relationship("Doctor")


class ChatSession(Base):
    __tablename__ = "chat_sessions"

    phone_number = Column(String(30), primary_key=True, index=True)
    current_step = Column(String(50), default="MENU")
    context_data = Column(JSONB, default=dict)
    updated_at = Column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )