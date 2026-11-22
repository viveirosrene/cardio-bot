import os
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.models import Appointment
from app.clinic_catalog import get_doctor_catalog_cfg
from app.whatsapp_service import send_buttons

TZ = ZoneInfo(os.getenv("TIMEZONE", "America/Caracas"))

DAYS_ES = ["Lun", "Mar", "Mié", "Jue", "Vie", "Sáb", "Dom"]
MONTHS_ES = ["Ene", "Feb", "Mar", "Abr", "May", "Jun", "Jul", "Ago", "Sep", "Oct", "Nov", "Dic"]


def ensure_appointment_reminder_columns(db: Session):
    """Agrega columnas de seguimiento de recordatorio y validación si no existen."""
    db.execute(text("ALTER TABLE appointments ADD COLUMN IF NOT EXISTS reminder_sent BOOLEAN DEFAULT FALSE"))
    db.execute(text("ALTER TABLE appointments ADD COLUMN IF NOT EXISTS patient_confirmed BOOLEAN DEFAULT FALSE"))
    db.commit()


async def send_48h_appointment_reminders(db: Session) -> int:
    """
    Busca citas agendadas para dentro de 2 días a las que aún no se les haya enviado
    recordatorio, y pide confirmación de asistencia.
    """
    ensure_appointment_reminder_columns(db)

    now = datetime.now(TZ)
    target_date = (now + timedelta(days=2)).date()

    # Solo envía recordatorios en horario diurno (8:00 AM a 7:30 PM) para no despertar pacientes
    if not (8 <= now.hour < 20):
        return 0

    appointments = (
        db.query(Appointment)
        .filter(Appointment.status == "CONFIRMED")
        .all()
    )

    sent_count = 0
    for appt in appointments:
        local_start = appt.start_time.astimezone(TZ)
        if local_start.date() != target_date:
            continue

        already_sent = db.execute(
            text("SELECT COALESCE(reminder_sent, FALSE) FROM appointments WHERE id = :id"),
            {"id": appt.id},
        ).scalar()

        if already_sent:
            continue

        date_lbl = f"{DAYS_ES[local_start.weekday()]} {local_start.day:02d} {MONTHS_ES[local_start.month - 1]}"
        doc_cfg = get_doctor_catalog_cfg(appt.doctor.full_name)
        is_walk_in = doc_cfg.get("booking_mode") == "WALK_IN"

        schedule_line = (
            "🕒 *Horario:* 8:30 AM a 12:00 PM *(Por orden de llegada)*\n"
            if is_walk_in
            else f"🕒 *Hora:* {local_start.strftime('%I:%M %p')}\n"
        )

        msg = (
            "⏰ *Recordatorio de Cita — Policlínica San Felipe*\n\n"
            f"Hola *{appt.patient.full_name}*, te recordamos que tienes una cita programada en *48 horas*:\n\n"
            f"👨‍⚕️ *Especialista:* {appt.doctor.full_name}\n"
            f"📅 *Fecha:* {date_lbl} ({local_start.strftime('%d/%m/%Y')})\n"
            f"{schedule_line}"
            f"📋 *Estudio/Motivo:* {appt.symptoms_notes}\n\n"
            "Por favor confírmanos si asistirás para mantener reservado tu turno:"
        )

        await send_buttons(
            appt.patient.phone_number,
            msg,
            [
                {"id": f"confirm_appt_{appt.id}", "title": "✅ Confirmar Cita"},
                {"id": f"cancel_appt_{appt.id}", "title": "❌ Cancelar Cita"},
            ],
        )

        db.execute(
            text("UPDATE appointments SET reminder_sent = TRUE WHERE id = :id"),
            {"id": appt.id},
        )
        db.commit()
        sent_count += 1
        print(f"🔔 Recordatorio 48h enviado a {appt.patient.full_name} (Cita #{appt.id})")

    return sent_count