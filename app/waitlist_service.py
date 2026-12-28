import os
from datetime import datetime, timedelta, date, time, timezone
from zoneinfo import ZoneInfo
from sqlalchemy.orm import Session, joinedload

from app.models import Doctor, Appointment, WaitlistEntry
from app.clinic_catalog import (
    DEVICE_STUDY_DAYS,
    DEVICE_STUDY_START,
    DEVICE_STUDY_MAX_PER_DAY,
    get_doctor_catalog_cfg,
    is_device_study_text,
)
from app.calendar_service import get_available_slots
from app.whatsapp_service import send_template

TZ = ZoneInfo(os.getenv("TIMEZONE", "America/Caracas"))
TEMPLATE_LANG = os.getenv("WHATSAPP_TEMPLATE_LANG", "es")
TPL_WAITLIST_ALERT = "alerta_cupo_disponible"

WAITLIST_NOTIFY_COOLDOWN_HOURS = int(os.getenv("WAITLIST_NOTIFY_COOLDOWN_HOURS", "6"))
WAITLIST_SCAN_START_HOUR = int(os.getenv("WAITLIST_SCAN_START_HOUR", "7"))
WAITLIST_SCAN_END_HOUR = int(os.getenv("WAITLIST_SCAN_END_HOUR", "21"))

FULL_DAYS_ES = ["Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo"]


def _is_walk_in(doc: Doctor) -> bool:
    cfg = get_doctor_catalog_cfg(doc.full_name)
    return cfg.get("booking_mode") == "WALK_IN"


def _get_walk_in_max(doc: Doctor) -> int:
    cfg = get_doctor_catalog_cfg(doc.full_name)
    return int(cfg.get("max_patients_per_day") or 10)


def get_confirmed_device_appointments_for_date(db: Session, target_date: date) -> list[Appointment]:
    """Devuelve las citas confirmadas de Holter/MAPA para una fecha (máx. 3 grabadoras compartidas)."""
    day_start = datetime.combine(target_date, time(0, 0), tzinfo=TZ)
    day_end = day_start + timedelta(days=1)
    appts = (
        db.query(Appointment)
        .options(joinedload(Appointment.patient), joinedload(Appointment.doctor))
        .filter(
            Appointment.status == "CONFIRMED",
            Appointment.start_time >= day_start,
            Appointment.start_time < day_end,
        )
        .order_by(Appointment.start_time.asc(), Appointment.id.asc())
        .all()
    )
    return [a for a in appts if is_device_study_text(a.symptoms_notes)]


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


def _format_time_12h(time_24: str) -> str:
    return datetime.strptime(time_24, "%H:%M").strftime("%I:%M %p")


def _get_working_dates_in_range(
    doc: Doctor, start_d: date, end_d: date, is_device: bool = False
) -> list[date]:
    now = datetime.now(TZ)
    today = now.date()
    eff_start = max(start_d, today)
    working_hours = doc.working_hours or {}
    result: list[date] = []

    cursor = eff_start
    while cursor <= end_d:
        if is_device:
            if cursor.weekday() in DEVICE_STUDY_DAYS:
                if cursor == today:
                    close_dt = datetime.combine(cursor, DEVICE_STUDY_START, tzinfo=TZ)
                    if now < close_dt - timedelta(minutes=15):
                        result.append(cursor)
                else:
                    result.append(cursor)
        else:
            day_blocks = working_hours.get(str(cursor.weekday()), [])
            if day_blocks:
                if cursor == today:
                    eh, em = map(int, day_blocks[-1]["end"].split(":"))
                    close_dt = datetime.combine(cursor, time(eh, em), tzinfo=TZ)
                    if now < close_dt - timedelta(minutes=15):
                        result.append(cursor)
                else:
                    result.append(cursor)
        cursor += timedelta(days=1)

    return result


def get_waitlist_week_options(
    doc: Doctor, first_available_date: date | None, is_device: bool = False
) -> list[dict]:
    """Devuelve hasta 4 rangos claros (antes de la primera fecha mostrada o próximas semanas)."""
    today = datetime.now(TZ).date()
    options: list[dict] = []
    seen_ranges: set[tuple[str, str]] = set()
    walk_in = _is_walk_in(doc)

    # 1. Cualquier día anterior a la primera fecha disponible que se mostró
    if first_available_date and first_available_date > today:
        before_end = first_available_date - timedelta(days=1)
        work_dates = _get_working_dates_in_range(doc, today, before_end, is_device=is_device)
        if work_dates:
            s_iso = work_dates[0].isoformat()
            e_iso = work_dates[-1].isoformat()
            seen_ranges.add((s_iso, e_iso))
            if is_device:
                desc = (
                    f"{_format_full_date_es(work_dates[0])} (7:00 AM)"
                    if len(work_dates) == 1
                    else f"Del {work_dates[0].strftime('%d/%m')} al {work_dates[-1].strftime('%d/%m/%Y')} (7:00 AM)"
                )
            elif walk_in and len(work_dates) == 1:
                desc = f"Lunes {work_dates[0].strftime('%d/%m/%Y')}"
            else:
                desc = f"Del {work_dates[0].strftime('%d/%m')} al {work_dates[-1].strftime('%d/%m/%Y')}"

            options.append(
                {
                    "id": f"wl_range_{s_iso}_{e_iso}",
                    "title": f"Antes del {first_available_date.strftime('%d/%m')}"[:24],
                    "description": desc[:72],
                }
            )

    # 2. Semanas próximas
    current_monday = today - timedelta(days=today.weekday())
    for w in range(0, 4):
        if len(options) >= 4:
            break
        wk_start = current_monday + timedelta(days=7 * w)
        wk_end = wk_start + timedelta(days=6)
        work_dates = _get_working_dates_in_range(doc, wk_start, wk_end, is_device=is_device)
        if not work_dates:
            continue

        s_iso = work_dates[0].isoformat()
        e_iso = work_dates[-1].isoformat()
        if (s_iso, e_iso) in seen_ranges:
            continue
        seen_ranges.add((s_iso, e_iso))

        if w == 0:
            title = "Esta semana"
        elif w == 1:
            title = "Próxima semana"
        else:
            title = f"Semana del {wk_start.strftime('%d/%m')}"

        if is_device:
            desc = (
                f"{_format_full_date_es(work_dates[0])} (7:00 AM)"
                if len(work_dates) == 1
                else f"Del {work_dates[0].strftime('%d/%m')} al {work_dates[-1].strftime('%d/%m/%Y')} (7:00 AM)"
            )
        elif walk_in and len(work_dates) == 1:
            desc = f"Lunes {work_dates[0].strftime('%d/%m/%Y')}"
        else:
            desc = f"Del {work_dates[0].strftime('%d/%m')} al {work_dates[-1].strftime('%d/%m/%Y')}"

        options.append(
            {
                "id": f"wl_range_{s_iso}_{e_iso}",
                "title": title[:24],
                "description": desc[:72],
            }
        )

    return options


def check_date_availability_label(
    db: Session,
    doc: Doctor,
    target_date: date,
    required_duration: int | None = None,
    is_device: bool = False,
) -> str | None:
    """
    Devuelve una descripción corta del cupo libre para la plantilla de WhatsApp,
    o None si la fecha ya pasó, está cerrada o no tiene cupos disponibles.
    """
    now = datetime.now(TZ)
    today = now.date()
    if target_date < today:
        return None

    if is_device:
        if target_date.weekday() not in DEVICE_STUDY_DAYS:
            return None
        if target_date == today:
            close_dt = datetime.combine(target_date, DEVICE_STUDY_START, tzinfo=TZ)
            if now >= close_dt - timedelta(minutes=15):
                return None

        booked = len(get_confirmed_device_appointments_for_date(db, target_date))
        remaining = DEVICE_STUDY_MAX_PER_DAY - booked
        if remaining <= 0:
            return None
        plural = "s" if remaining != 1 else ""
        return f"Orden de llegada 7:00 AM ({remaining} cupo{plural} libre{plural})"

    day_blocks = (doc.working_hours or {}).get(str(target_date.weekday()), [])
    if not day_blocks:
        return None

    if target_date == today:
        eh, em = map(int, day_blocks[-1]["end"].split(":"))
        close_dt = datetime.combine(target_date, time(eh, em), tzinfo=TZ)
        if now >= close_dt - timedelta(minutes=15):
            return None

    if _is_walk_in(doc):
        day_start = datetime.combine(target_date, time(0, 0), tzinfo=TZ)
        day_end = day_start + timedelta(days=1)
        booked = (
            db.query(Appointment)
            .filter(
                Appointment.doctor_id == doc.id,
                Appointment.status == "CONFIRMED",
                Appointment.start_time >= day_start,
                Appointment.start_time < day_end,
            )
            .count()
        )
        remaining = _get_walk_in_max(doc) - booked
        if remaining <= 0:
            return None
        plural = "s" if remaining != 1 else ""
        return f"Orden de llegada 8:30 AM - 12:00 PM ({remaining} cupo{plural} libre{plural})"

    needed = required_duration or doc.slot_duration_minutes
    slots = get_available_slots(
        doc.google_calendar_id,
        target_date,
        doc.working_hours,
        doc.slot_duration_minutes,
        required_duration_minutes=needed,
    )
    if target_date == today:
        cutoff = now + timedelta(minutes=15)
        valid_slots = []
        for t in slots:
            h, m = map(int, t.split(":"))
            if datetime.combine(target_date, time(h, m), tzinfo=TZ) > cutoff:
                valid_slots.append(t)
        slots = valid_slots

    if not slots:
        return None

    preview = ", ".join(_format_time_12h(t) for t in slots[:2])
    if len(slots) > 2:
        preview += " y otros horarios"
    return preview


def _is_on_cooldown(entry: WaitlistEntry, target_date: date, now_utc: datetime) -> bool:
    if entry.last_notified_date != target_date or entry.last_notified_at is None:
        return False
    return now_utc < entry.last_notified_at + timedelta(hours=WAITLIST_NOTIFY_COOLDOWN_HOURS)


async def _send_waitlist_alert(
    db: Session, entry: WaitlistEntry, doc: Doctor, target_date: date, avail_label: str, now_utc: datetime
) -> bool:
    # Mantiene las 4 variables de alerta_cupo_disponible (si la creaste con 3 variables sin {{1}}, quita la primera línea)
    params = [
        " ".join(entry.patient_name.split()),
        " ".join(_format_doctor_with_article(doc.full_name).split()),
        " ".join(_format_full_date_es(target_date).split()),
        " ".join(avail_label.split()),
    ]
    resp = await send_template(
        to=entry.phone_number,
        template_name=TPL_WAITLIST_ALERT,
        body_params=params,
        button_payloads=[f"wl_book_{entry.id}", f"wl_cancel_{entry.id}"],
        language_code=TEMPLATE_LANG,
    )
    if resp is not None and resp.status_code < 400:
        entry.last_notified_at = now_utc
        entry.last_notified_date = target_date
        entry.notifications_sent = (entry.notifications_sent or 0) + 1
        db.commit()
        print(f"🔔 Alerta de cupo ({target_date}) enviada a {entry.phone_number} [espera #{entry.id}]")
        return True
    return False


async def notify_waitlist_for_freed_date(
    db: Session, doc: Doctor, freed_date: date, freed_is_device: bool = False
) -> int:
    """
    Dispara alerta inmediata a TODOS los pacientes en lista de espera compatibles
    cuyo rango incluya la fecha liberada.
    """
    now_utc = datetime.now(timezone.utc)
    today = now_utc.astimezone(TZ).date()
    if freed_date < today:
        return 0

    entries = (
        db.query(WaitlistEntry)
        .filter(
            WaitlistEntry.doctor_id == doc.id,
            WaitlistEntry.status == "ACTIVE",
            WaitlistEntry.target_start_date <= freed_date,
            WaitlistEntry.target_end_date >= freed_date,
        )
        .order_by(WaitlistEntry.created_at.asc())
        .all()
    )
    compatible = [
        e for e in entries if is_device_study_text(e.service_label) == freed_is_device
    ]
    if not compatible:
        return 0

    avail_cache: dict[tuple[int, bool], str | None] = {}
    sent = 0

    for entry in compatible:
        if _is_on_cooldown(entry, freed_date, now_utc):
            continue
        dur = entry.duration_minutes or doc.slot_duration_minutes
        cache_key = (dur, freed_is_device)
        if cache_key not in avail_cache:
            try:
                avail_cache[cache_key] = check_date_availability_label(
                    db, doc, freed_date, dur, is_device=freed_is_device
                )
            except Exception as e:
                print(f"⚠️ Error verificando disponibilidad para lista de espera ({doc.full_name} {freed_date}): {e}")
                avail_cache[cache_key] = None

        avail_label = avail_cache[cache_key]
        if not avail_label:
            continue

        try:
            if await _send_waitlist_alert(db, entry, doc, freed_date, avail_label, now_utc):
                sent += 1
        except Exception as e:
            db.rollback()
            print(f"⚠️ Error enviando alerta de lista de espera #{entry.id}: {e}")

    return sent


async def scan_active_waitlist_and_notify(db: Session) -> dict:
    """
    Revisión periódica:
    1) Expira entradas vencidas.
    2) Detecta cupos liberados directamente desde Google Calendar y avisa a todos los que encajen.
    """
    now_utc = datetime.now(timezone.utc)
    now_local = now_utc.astimezone(TZ)
    today = now_local.date()

    stats = {"expired": 0, "alerts_sent": 0, "active_entries": 0}

    expired_entries = (
        db.query(WaitlistEntry)
        .filter(WaitlistEntry.status == "ACTIVE", WaitlistEntry.target_end_date < today)
        .all()
    )
    if expired_entries:
        for e in expired_entries:
            e.status = "EXPIRED"
        db.commit()
        stats["expired"] = len(expired_entries)

    active_entries = (
        db.query(WaitlistEntry)
        .options(joinedload(WaitlistEntry.doctor))
        .filter(WaitlistEntry.status == "ACTIVE")
        .order_by(WaitlistEntry.created_at.asc())
        .all()
    )
    stats["active_entries"] = len(active_entries)

    if not active_entries:
        return stats

    if not (WAITLIST_SCAN_START_HOUR <= now_local.hour < WAITLIST_SCAN_END_HOUR):
        return stats

    avail_cache: dict[tuple[int, date, int, bool], str | None] = {}
    grace_cutoff = now_utc - timedelta(minutes=15)

    for entry in active_entries:
        if entry.created_at and entry.created_at > grace_cutoff:
            continue

        doc = entry.doctor
        dur = entry.duration_minutes or doc.slot_duration_minutes
        entry_is_device = is_device_study_text(entry.service_label)
        work_dates = _get_working_dates_in_range(
            doc, entry.target_start_date, entry.target_end_date, is_device=entry_is_device
        )[:10]

        for candidate in work_dates:
            if _is_on_cooldown(entry, candidate, now_utc):
                continue

            cache_key = (doc.id, candidate, dur, entry_is_device)
            if cache_key not in avail_cache:
                try:
                    avail_cache[cache_key] = check_date_availability_label(
                        db, doc, candidate, dur, is_device=entry_is_device
                    )
                except Exception as e:
                    print(f"⚠️ Error consultando fecha {candidate} para espera ({doc.full_name}): {e}")
                    avail_cache[cache_key] = None

            avail_label = avail_cache[cache_key]
            if avail_label:
                try:
                    if await _send_waitlist_alert(db, entry, doc, candidate, avail_label, now_utc):
                        stats["alerts_sent"] += 1
                        break
                except Exception as e:
                    db.rollback()
                    print(f"⚠️ Error enviando alerta periódica espera #{entry.id}: {e}")

    return stats


def mark_waitlist_booked_for_patient_doctor(
    db: Session, phone_number: str, doctor_id: int, booked_is_device: bool = False
) -> int:
    entries = (
        db.query(WaitlistEntry)
        .filter(
            WaitlistEntry.phone_number == phone_number,
            WaitlistEntry.doctor_id == doctor_id,
            WaitlistEntry.status == "ACTIVE",
        )
        .all()
    )
    matched = [
        e for e in entries if is_device_study_text(e.service_label) == booked_is_device
    ]
    for e in matched:
        e.status = "BOOKED"
    if matched:
        db.commit()
    return len(matched)