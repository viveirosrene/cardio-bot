import os
import json
from datetime import datetime, timedelta, time
from zoneinfo import ZoneInfo
from google.oauth2 import service_account
from googleapiclient.discovery import build
from dotenv import load_dotenv

load_dotenv()

SCOPES = ["https://www.googleapis.com/auth/calendar"]
CREDENTIALS_PATH = os.getenv("GOOGLE_CREDENTIALS_PATH", "credentials/service_account.json")
CREDENTIALS_JSON = os.getenv("GOOGLE_CREDENTIALS_JSON", "").strip()
TIMEZONE_STR = os.getenv("TIMEZONE", "America/Caracas")
TZ = ZoneInfo(TIMEZONE_STR)


def get_calendar_service():
    if CREDENTIALS_JSON:
        info = json.loads(CREDENTIALS_JSON)
        creds = service_account.Credentials.from_service_account_info(
            info, scopes=SCOPES
        )
    else:
        creds = service_account.Credentials.from_service_account_file(
            CREDENTIALS_PATH, scopes=SCOPES
        )
    return build("calendar", "v3", credentials=creds)


def get_available_slots(
    calendar_id: str,
    target_date: datetime.date,
    working_hours: dict,
    slot_minutes: int = 30,
    required_duration_minutes: int | None = None,
) -> list[str]:
    """
    Devuelve horas libres en formato 24h ['08:30', '15:00', ...] para una fecha.
    Si required_duration_minutes es 60 (ej. Consulta + Eco TT), verifica que toda la hora
    completa esté libre sin solaparse con eventos existentes ni salirse del bloque horario.
    """
    weekday_key = str(target_date.weekday())  # '0'=Lunes ... '6'=Domingo
    day_blocks = working_hours.get(weekday_key, [])
    if not day_blocks:
        return []

    needed_minutes = required_duration_minutes or slot_minutes

    block_ranges = []
    for block in day_blocks:
        sh, sm = map(int, block["start"].split(":"))
        eh, em = map(int, block["end"].split(":"))
        b_start = datetime.combine(target_date, time(sh, sm), tzinfo=TZ)
        b_end = datetime.combine(target_date, time(eh, em), tzinfo=TZ)
        block_ranges.append((b_start, b_end))

    day_min = min(b[0] for b in block_ranges)
    day_max = max(b[1] for b in block_ranges)
    now = datetime.now(TZ)

    service = get_calendar_service()
    body = {
        "timeMin": day_min.isoformat(),
        "timeMax": day_max.isoformat(),
        "timeZone": TIMEZONE_STR,
        "items": [{"id": calendar_id}],
    }
    freebusy = service.freebusy().query(body=body).execute()
    busy_periods = freebusy["calendars"][calendar_id].get("busy", [])

    busy_ranges = [
        (
            datetime.fromisoformat(b["start"]).astimezone(TZ),
            datetime.fromisoformat(b["end"]).astimezone(TZ),
        )
        for b in busy_periods
    ]

    available = []
    step_delta = timedelta(minutes=slot_minutes)
    needed_delta = timedelta(minutes=needed_minutes)

    for block_start, block_end in block_ranges:
        cursor = block_start
        while cursor + needed_delta <= block_end:
            slot_end = cursor + needed_delta
            if cursor > now + timedelta(minutes=15):
                is_busy = any(
                    cursor < b_end and slot_end > b_start
                    for b_start, b_end in busy_ranges
                )
                if not is_busy:
                    available.append(cursor.strftime("%H:%M"))
            cursor = cursor + step_delta

    return available


def create_calendar_event(
    calendar_id: str,
    doctor_name: str,
    patient_name: str,
    patient_doc: str,
    patient_phone: str,
    visit_type: str | None = None,
    symptoms: str = "",
    start_dt: datetime | None = None,
    end_dt: datetime | None = None,
    custom_summary: str | None = None,
) -> str:
    """Crea la cita en Google Calendar y devuelve el event_id."""
    service = get_calendar_service()

    include_visit_type = bool(visit_type) and visit_type.upper() != "GENERAL"
    visit_line = f"• Tipo de consulta: {visit_type}\n" if include_visit_type else ""
    default_summary = (
        f"Cita Cardiología - {patient_name} ({visit_type})"
        if include_visit_type
        else f"Cita Cardiología - {patient_name}"
    )

    description = (
        f"📋 FICHA DEL PACIENTE (Agendado vía WhatsApp)\n"
        f"• Paciente: {patient_name}\n"
        f"• Cédula / ID: {patient_doc}\n"
        f"• Teléfono: +{patient_phone}\n"
        f"{visit_line}"
        f"• Motivo / Estudio: {symptoms}\n"
        f"• Especialista: {doctor_name}"
    )

    event_body = {
        "summary": custom_summary or default_summary,
        "description": description,
        "start": {"dateTime": start_dt.isoformat(), "timeZone": TIMEZONE_STR},
        "end": {"dateTime": end_dt.isoformat(), "timeZone": TIMEZONE_STR},
    }

    created = service.events().insert(calendarId=calendar_id, body=event_body).execute()
    return created["id"]


def delete_calendar_event(calendar_id: str, event_id: str) -> bool:
    """Elimina un evento de Google Calendar al cancelar una cita."""
    if not event_id:
        return False
    service = get_calendar_service()
    try:
        service.events().delete(calendarId=calendar_id, eventId=event_id).execute()
        return True
    except Exception as e:
        print(f"⚠️ No se pudo borrar el evento {event_id} en Google Calendar: {e}")
        return False