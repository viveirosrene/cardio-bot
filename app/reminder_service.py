import os
from datetime import datetime, timedelta, time, date, timezone
from zoneinfo import ZoneInfo
from sqlalchemy.orm import Session, joinedload

from app.models import Doctor, Patient, Appointment
from app.clinic_catalog import get_doctor_catalog_cfg
from app.calendar_service import delete_calendar_event
from app.whatsapp_service import send_template
from app.waitlist_service import notify_waitlist_for_freed_date

TZ = ZoneInfo(os.getenv("TIMEZONE", "America/Caracas"))
REMINDER_SEND_HOUR = int(os.getenv("REMINDER_SEND_HOUR", "8"))
AUTO_CANCEL_CUTOFF_HOUR = int(os.getenv("AUTO_CANCEL_CUTOFF_HOUR", "20"))
MIN_HOURS_BEFORE_AUTO_CANCEL = int(os.getenv("MIN_HOURS_BEFORE_AUTO_CANCEL", "2"))
TEMPLATE_LANG = os.getenv("WHATSAPP_TEMPLATE_LANG", "es")

TPL_10D = "recordatorio_cita_10d"
TPL_5D = "recordatorio_cita_5d"
TPL_1D_CONDITIONAL = "recordatorio_cita_1d"
TPL_1D_SIMPLE = "recordatorio_simple_1d"
TPL_AUTO_CANCEL = "cita_cancelada_automatica"

FULL_DAYS_ES = ["Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo"]


def _clean_param(val: str) -> str:
    return " ".join(str(val).split())


def _format_doctor_with_article(full_name: str) -> str:
    name = full_name.strip()
    low = name.lower()
    if low.startswith("dra.") or low.startswith("dra "):
        return f"la {name}"
    if low.startswith("dr.") or low.startswith("dr "):
        return f"el {name}"
    return name


def _format_full_date_es(d: date) -> str:
    return f"{FULL_DAYS_ES[d.weekday()]} {d.strftime('%d/%m/%Y')}"


def _format_schedule_label(doc: Doctor, local_start: datetime) -> str:
    cfg = get_doctor_catalog_cfg(doc.full_name)
    if cfg.get("booking_mode") == "WALK_IN":
        return "Orden de llegada 8:30 AM - 12:00 PM"
    return local_start.strftime("%I:%M %p")


def _build_template_params(appt: Appointment) -> list[str]:
    local_start = appt.start_time.astimezone(TZ)
    return [
        _clean_param(appt.patient.full_name),
        _clean_param(_format_doctor_with_article(appt.doctor.full_name)),
        _clean_param(_format_full_date_es(local_start.date())),
        _clean_param(_format_schedule_label(appt.doctor, local_start)),
    ]


def _response_ok(resp) -> bool:
    return resp is not None and resp.status_code < 400


async def run_appointment_lifecycle_jobs(db: Session) -> dict:
    """
    Ejecuta el ciclo diario de recordatorios escalonados (10d, 5d, 1d)
    y la cancelación automática al llegar la hora de corte de la víspera.
    """
    now_utc = datetime.now(timezone.utc)
    now_local = now_utc.astimezone(TZ)
    today = now_local.date()

    stats = {
        "sent_10d": 0,
        "sent_5d": 0,
        "sent_1d_conditional": 0,
        "sent_1d_simple": 0,
        "auto_cancelled": 0,
        "waitlist_alerts_triggered": 0,
        "local_time": now_local.strftime("%Y-%m-%d %H:%M"),
        "send_hour": REMINDER_SEND_HOUR,
        "cutoff_hour": AUTO_CANCEL_CUTOFF_HOUR,
    }

    range_start = datetime.combine(today + timedelta(days=1), time(0, 0), tzinfo=TZ)
    range_end = datetime.combine(today + timedelta(days=11), time(0, 0), tzinfo=TZ)

    appointments = (
        db.query(Appointment)
        .options(joinedload(Appointment.patient), joinedload(Appointment.doctor))
        .join(Patient)
        .join(Doctor)
        .filter(
            Appointment.status == "CONFIRMED",
            Appointment.start_time >= range_start,
            Appointment.start_time < range_end,
        )
        .order_by(Appointment.start_time.asc())
        .all()
    )

    for appt in appointments:
        try:
            local_start = appt.start_time.astimezone(TZ)
            appt_date = local_start.date()
            days_until = (appt_date - today).days
            created_local_date = (
                appt.created_at.astimezone(TZ).date() if appt.created_at else None
            )

            # FASE A: Envío de recordatorios desde las 8:00 a.m. hasta antes del corte nocturno
            if REMINDER_SEND_HOUR <= now_local.hour < AUTO_CANCEL_CUTOFF_HOUR:
                # Nunca enviar recordatorio el mismo día que el paciente agendó
                if created_local_date == today:
                    continue

                params = _build_template_params(appt)
                phone = appt.patient.phone_number

                # 10 días antes
                if (
                    days_until == 10
                    and appt.reminder_10d_sent_at is None
                    and appt.confirmed_10d_at is None
                ):
                    resp = await send_template(
                        to=phone,
                        template_name=TPL_10D,
                        body_params=params,
                        button_payloads=[
                            f"tpl_confirm_{appt.id}_10d",
                            f"tpl_cancel_{appt.id}_10d",
                        ],
                        language_code=TEMPLATE_LANG,
                    )
                    if _response_ok(resp):
                        appt.reminder_10d_sent_at = now_utc
                        db.commit()
                        stats["sent_10d"] += 1
                        print(f"📨 Recordatorio 10d enviado -> cita #{appt.id} ({phone})")

                # 5 días antes (se omite si confirmó a los 10 días)
                elif (
                    days_until == 5
                    and appt.reminder_5d_sent_at is None
                    and appt.confirmed_10d_at is None
                    and appt.confirmed_5d_at is None
                ):
                    resp = await send_template(
                        to=phone,
                        template_name=TPL_5D,
                        body_params=params,
                        button_payloads=[
                            f"tpl_confirm_{appt.id}_5d",
                            f"tpl_cancel_{appt.id}_5d",
                        ],
                        language_code=TEMPLATE_LANG,
                    )
                    if _response_ok(resp):
                        appt.reminder_5d_sent_at = now_utc
                        db.commit()
                        stats["sent_5d"] += 1
                        print(f"📨 Recordatorio 5d enviado -> cita #{appt.id} ({phone})")

                # 1 día antes (todos los pacientes con cita mañana)
                elif days_until == 1 and appt.reminder_1d_sent_at is None:
                    if appt.confirmed_5d_at is not None:
                        # Confirmó a los 5 días -> solo recordatorio simple (sin cancelación)
                        resp = await send_template(
                            to=phone,
                            template_name=TPL_1D_SIMPLE,
                            body_params=params,
                            language_code=TEMPLATE_LANG,
                        )
                        if _response_ok(resp):
                            appt.reminder_1d_sent_at = now_utc
                            appt.reminder_1d_type = "SIMPLE"
                            db.commit()
                            stats["sent_1d_simple"] += 1
                            print(f"📨 Recordatorio simple 1d enviado -> cita #{appt.id} ({phone})")
                    else:
                        # Confirmó a los 10d, no confirmó antes, o agendó hace 2-4 días -> condicional
                        resp = await send_template(
                            to=phone,
                            template_name=TPL_1D_CONDITIONAL,
                            body_params=params,
                            button_payloads=[
                                f"tpl_confirm_{appt.id}_1d",
                                f"tpl_cancel_{appt.id}_1d",
                            ],
                            language_code=TEMPLATE_LANG,
                        )
                        if _response_ok(resp):
                            appt.reminder_1d_sent_at = now_utc
                            appt.reminder_1d_type = "CONDITIONAL"
                            db.commit()
                            stats["sent_1d_conditional"] += 1
                            print(f"📨 Recordatorio condicional 1d enviado -> cita #{appt.id} ({phone})")

            # FASE B: Cancelación automática al llegar la hora de corte de la víspera
            if (
                now_local.hour >= AUTO_CANCEL_CUTOFF_HOUR
                and days_until == 1
                and appt.reminder_1d_sent_at is not None
                and appt.reminder_1d_type == "CONDITIONAL"
                and appt.confirmed_1d_at is None
                and appt.confirmed_5d_at is None
                and now_utc >= appt.reminder_1d_sent_at + timedelta(hours=MIN_HOURS_BEFORE_AUTO_CANCEL)
            ):
                params = _build_template_params(appt)
                phone = appt.patient.phone_number
                doc_obj = appt.doctor

                delete_calendar_event(doc_obj.google_calendar_id, appt.google_event_id)
                appt.status = "CANCELLED"
                appt.cancelled_at = now_utc
                appt.cancellation_reason = "AUTO_NO_RESPONSE_1D"
                db.commit()
                stats["auto_cancelled"] += 1
                print(f"🗑️ Cita #{appt.id} cancelada automáticamente por falta de confirmación ({phone})")

                await send_template(
                    to=phone,
                    template_name=TPL_AUTO_CANCEL,
                    body_params=params,
                    language_code=TEMPLATE_LANG,
                )

                try:
                    alerted = await notify_waitlist_for_freed_date(db, doc_obj, appt_date)
                    stats["waitlist_alerts_triggered"] += alerted
                except Exception as wl_err:
                    print(f"⚠️ Error notificando lista de espera tras auto-cancelación #{appt.id}: {wl_err}")

        except Exception as e:
            db.rollback()
            print(f"⚠️ Error procesando recordatorio de cita #{appt.id}: {e}")

    return stats