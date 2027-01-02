import os
from datetime import datetime, timedelta, date, time, timezone
from zoneinfo import ZoneInfo
from sqlalchemy import text
from sqlalchemy.orm import Session, joinedload
from sqlalchemy.orm.attributes import flag_modified

from app.models import Doctor, Patient, Appointment, ChatSession, WaitlistEntry
from app.clinic_catalog import (
    CLINIC_LOCATION_TEXT,
    DOCTORS_CATALOG,
    PREPARATION_GUIDES_TEXT,
    SPECIAL_CONDITION_OPTIONS,
    DAMIANA_SERVICES,
    GABRIEL_SERVICES,
    DEVICE_STUDY_DAYS,
    DEVICE_STUDY_START,
    DEVICE_STUDY_MAX_PER_DAY,
    DEVICE_STUDY_SLOT_MINUTES,
    HOLTER_SHORT_RECOMMENDATIONS,
    MAPA_SHORT_RECOMMENDATIONS,
    get_payment_profile_for_booking,
    format_payment_method_text,
    get_device_study_type,
    is_device_study_text,
    get_doctor_card_by_name,
    get_doctor_catalog_cfg,
)
from app.calendar_service import (
    get_available_slots,
    create_calendar_event,
    delete_calendar_event,
)
from app.ai_service import ask_clinic_ai
from app.bcv_service import get_bcv_usd_rate, format_bs
from app.whatsapp_service import send_text, send_buttons, send_list, send_document
from app.report_service import (
    _split_appointment_notes,
    get_authorized_report_role,
    get_walk_in_doctors,
    get_upcoming_mondays,
    get_upcoming_device_days,
    get_walk_in_report_rows,
    get_mapa_holter_report_rows,
    build_combined_patients_pdf,
    build_combined_patients_excel,
    build_mapa_holter_daily_pdf,
)
from app.waitlist_service import (
    get_confirmed_device_appointments_for_date,
    get_waitlist_week_options,
    notify_waitlist_for_freed_date,
    mark_waitlist_booked_for_patient_doctor,
)

TZ = ZoneInfo(os.getenv("TIMEZONE", "America/Caracas"))
SECRETARY_PHONE = os.getenv("SECRETARY_PHONE", "")

EMERGENCY_KEYWORDS = [
    "dolor de pecho",
    "dolor en el pecho",
    "opresion en el pecho",
    "opresión en el pecho",
    "infarto",
    "falta de aire",
    "me cuesta respirar",
    "desmayo",
    "emergencia",
    "urgencia",
]

RESET_KEYWORDS = [
    "hola",
    "menu",
    "menú",
    "inicio",
    "salir",
    "buenas",
    "buen dia",
    "buen día",
    "buenos dias",
    "buenos días",
    "buenas tardes",
    "buenas noches",
]

REPORT_KEYWORDS = [
    "reporte",
    "reportes",
    "pacientes",
    "lista de pacientes",
    "listado",
]

DAYS_ES = ["Lun", "Mar", "Mié", "Jue", "Vie", "Sáb", "Dom"]
MONTHS_ES = ["Ene", "Feb", "Mar", "Abr", "May", "Jun", "Jul", "Ago", "Sep", "Oct", "Nov", "Dic"]


def format_date_es(d: date) -> str:
    return f"{DAYS_ES[d.weekday()]} {d.day:02d} {MONTHS_ES[d.month - 1]}"


def format_time_12h(time_24: str) -> str:
    return datetime.strptime(time_24, "%H:%M").strftime("%I:%M %p")


def is_walk_in_doctor(doc: Doctor) -> bool:
    cfg = get_doctor_catalog_cfg(doc.full_name)
    return cfg.get("booking_mode") == "WALK_IN"


def get_walk_in_max_per_day(doc: Doctor) -> int:
    cfg = get_doctor_catalog_cfg(doc.full_name)
    return int(cfg.get("max_patients_per_day") or 10)


def count_confirmed_appointments_for_date(db: Session, doctor_id: int, target_date: date) -> int:
    day_start = datetime.combine(target_date, time(0, 0), tzinfo=TZ)
    day_end = day_start + timedelta(days=1)
    return (
        db.query(Appointment)
        .filter(
            Appointment.doctor_id == doctor_id,
            Appointment.status == "CONFIRMED",
            Appointment.start_time >= day_start,
            Appointment.start_time < day_end,
        )
        .count()
    )


def get_walk_in_remaining_spots(db: Session, doc: Doctor, target_date: date) -> int:
    weekday_key = str(target_date.weekday())
    day_blocks = (doc.working_hours or {}).get(weekday_key, [])
    if not day_blocks:
        return 0

    now = datetime.now(TZ)
    if target_date == now.date():
        eh, em = map(int, day_blocks[-1]["end"].split(":"))
        close_dt = datetime.combine(target_date, time(eh, em), tzinfo=TZ)
        if now >= close_dt - timedelta(minutes=15):
            return 0

    booked = count_confirmed_appointments_for_date(db, doc.id, target_date)
    max_spots = get_walk_in_max_per_day(doc)
    return max(0, max_spots - booked)


def get_device_remaining_spots(db: Session, target_date: date) -> int:
    """Cupos restantes de las 3 grabadoras compartidas entre MAPA y Holter (Lun-Jue 7:00 AM)."""
    if target_date.weekday() not in DEVICE_STUDY_DAYS:
        return 0

    now = datetime.now(TZ)
    if target_date == now.date():
        close_dt = datetime.combine(target_date, DEVICE_STUDY_START, tzinfo=TZ)
        if now >= close_dt - timedelta(minutes=15):
            return 0

    booked = len(get_confirmed_device_appointments_for_date(db, target_date))
    return max(0, DEVICE_STUDY_MAX_PER_DAY - booked)


def get_valid_slots_for_date(
    doc: Doctor, target_date: date, required_duration_minutes: int | None = None
) -> list[str]:
    slots = get_available_slots(
        doc.google_calendar_id,
        target_date,
        doc.working_hours,
        doc.slot_duration_minutes,
        required_duration_minutes=required_duration_minutes,
    )
    now = datetime.now(TZ)
    if target_date == now.date():
        cutoff = now + timedelta(minutes=15)
        valid_slots = []
        for t in slots:
            h, m = map(int, t.split(":"))
            slot_dt = datetime.combine(
                target_date, datetime.min.time().replace(hour=h, minute=m), tzinfo=TZ
            )
            if slot_dt > cutoff:
                valid_slots.append(t)
        return valid_slots
    return slots


def ensure_patient_extra_columns(db: Session):
    """Asegura que las columnas secondary_phone y address existan en PostgreSQL."""
    db.execute(text("ALTER TABLE patients ADD COLUMN IF NOT EXISTS secondary_phone VARCHAR(60)"))
    db.execute(text("ALTER TABLE patients ADD COLUMN IF NOT EXISTS address TEXT"))
    db.commit()


def get_or_create_session(db: Session, phone: str) -> ChatSession:
    session = db.query(ChatSession).filter(ChatSession.phone_number == phone).first()
    if not session:
        session = ChatSession(phone_number=phone, current_step="MENU", context_data={})
        db.add(session)
        db.commit()
        db.refresh(session)
    return session


def update_session(db: Session, session: ChatSession, step: str, data: dict | None = None):
    session.current_step = step
    if data is not None:
        session.context_data = data
        flag_modified(session, "context_data")
    db.commit()


def _find_nearest_active_appointment(db: Session, sender: str, prefer_reminded: bool = True) -> Appointment | None:
    now = datetime.now(TZ)
    upcoming = (
        db.query(Appointment)
        .join(Patient)
        .filter(
            Patient.phone_number == sender,
            Appointment.status == "CONFIRMED",
            Appointment.start_time >= now,
        )
        .order_by(Appointment.start_time.asc())
        .all()
    )
    if not upcoming:
        return None
    if prefer_reminded:
        for appt in upcoming:
            if (
                appt.reminder_1d_sent_at is not None
                or appt.reminder_5d_sent_at is not None
                or appt.reminder_10d_sent_at is not None
            ):
                return appt
    return upcoming[0]


def _apply_confirmation_stage(appt: Appointment, stage_hint: str | None, now_utc: datetime) -> str:
    """Registra la confirmación según la etapa vigente y devuelve '10d', '5d' o '1d'."""
    appt.patient_confirmed = True
    if appt.reminder_1d_sent_at is not None or stage_hint == "1d":
        appt.confirmed_1d_at = now_utc
        return "1d"
    if appt.reminder_5d_sent_at is not None or stage_hint == "5d":
        appt.confirmed_5d_at = now_utc
        return "5d"
    appt.confirmed_10d_at = now_utc
    return "10d"


async def _send_confirmation_reply(sender: str, appt: Appointment, stage: str):
    local_start = appt.start_time.astimezone(TZ)
    is_device = is_device_study_text(appt.symptoms_notes)
    walk_in = is_walk_in_doctor(appt.doctor)
    if is_device:
        schedule_msg = "a las *7:00 AM (por orden de llegada — llegar 5 min antes)*"
    elif walk_in:
        schedule_msg = "de *8:30 AM a 12:00 PM (por orden de llegada)*"
    else:
        schedule_msg = f"a las *{local_start.strftime('%I:%M %p')}*"
    date_lbl = format_date_es(local_start.date())

    if stage == "10d":
        msg = (
            "✅ *¡Asistencia Pre-Confirmada!*\n\n"
            f"Muchas gracias *{appt.patient.full_name}*. Anotamos tu confirmación para el *{date_lbl}* "
            f"{schedule_msg} con *{appt.doctor.full_name}*.\n\n"
            "📌 Omitiremos el aviso de los 5 días y volveremos a escribirte *un día antes a las 8:00 a. m.* "
            "para reconfirmar tu asistencia."
        )
    elif stage == "5d":
        msg = (
            "✅ *¡Asistencia Confirmada!*\n\n"
            f"Muchas gracias *{appt.patient.full_name}*. Tu cupo del *{date_lbl}* "
            f"{schedule_msg} con *{appt.doctor.full_name}* queda asegurado.\n\n"
            "📌 El día anterior a las 8:00 a. m. solo recibirás un recordatorio de cortesía "
            "(no tendrás que volver a confirmar)."
        )
    else:
        msg = (
            "✅ *¡Asistencia Validada!*\n\n"
            f"Muchas gracias *{appt.patient.full_name}*. Tu turno del *{date_lbl}* "
            f"{schedule_msg} con *{appt.doctor.full_name}* está confirmado.\n\n"
            "📌 Te esperamos en la Policlínica San Felipe, Consultorio 5."
        )

    await send_buttons(
        sender,
        msg,
        [
            {"id": "info_preparacion", "title": "Ver Preparación"},
            {"id": "menu_home", "title": "Menú Principal"},
        ],
    )


async def _cancel_appointment_and_notify(db: Session, sender: str, appt: Appointment, reason: str):
    doc_obj = appt.doctor
    local_start = appt.start_time.astimezone(TZ)
    freed_date = local_start.date()
    freed_is_device = is_device_study_text(appt.symptoms_notes)

    delete_calendar_event(doc_obj.google_calendar_id, appt.google_event_id)
    appt.status = "CANCELLED"
    appt.cancelled_at = datetime.now(timezone.utc)
    appt.cancellation_reason = reason
    db.commit()

    walk_in = is_walk_in_doctor(doc_obj)
    if freed_is_device:
        when_lbl = f"*{format_date_es(freed_date)}* a las *7:00 AM* (orden de llegada)"
    elif walk_in:
        when_lbl = f"*{format_date_es(freed_date)}* (orden de llegada)"
    else:
        when_lbl = f"*{format_date_es(freed_date)}* a las *{local_start.strftime('%I:%M %p')}*"

    await send_buttons(
        sender,
        "🗑️ *Cita Cancelada*\n\n"
        f"Se ha liberado tu cupo del {when_lbl} con *{doc_obj.full_name}*.\n\n"
        "¿Qué deseas hacer ahora?",
        [
            {"id": "menu_agendar", "title": "Agendar Nueva Cita"},
            {"id": "menu_home", "title": "Menú Principal"},
        ],
    )

    try:
        await notify_waitlist_for_freed_date(db, doc_obj, freed_date, freed_is_device=freed_is_device)
    except Exception as e:
        print(f"⚠️ Error notificando lista de espera tras cancelación #{appt.id}: {e}")


async def _upsert_waitlist_entry(
    db: Session,
    session: ChatSession,
    sender: str,
    doc: Doctor,
    patient_name: str,
    start_d: date,
    end_d: date,
    ctx: dict,
):
    duration = int(ctx.get("duration_minutes") or doc.slot_duration_minutes)
    service_label = ctx.get("preselected_symptoms")
    new_is_device = is_device_study_text(service_label)

    existing_list = (
        db.query(WaitlistEntry)
        .filter(
            WaitlistEntry.phone_number == sender,
            WaitlistEntry.doctor_id == doc.id,
            WaitlistEntry.status == "ACTIVE",
        )
        .order_by(WaitlistEntry.created_at.desc())
        .all()
    )
    existing = next(
        (e for e in existing_list if is_device_study_text(e.service_label) == new_is_device),
        None,
    )

    if existing:
        existing.patient_name = patient_name
        existing.service_label = service_label
        existing.duration_minutes = duration
        existing.target_start_date = start_d
        existing.target_end_date = end_d
        existing.last_notified_at = None
        existing.last_notified_date = None
        entry = existing
    else:
        entry = WaitlistEntry(
            doctor_id=doc.id,
            phone_number=sender,
            patient_name=patient_name,
            service_label=service_label,
            duration_minutes=duration,
            target_start_date=start_d,
            target_end_date=end_d,
            status="ACTIVE",
        )
        db.add(entry)

    db.commit()
    db.refresh(entry)
    update_session(db, session, "MENU", {})

    range_lbl = (
        f"*{format_date_es(start_d)} ({start_d.strftime('%d/%m/%Y')})*"
        if start_d == end_d
        else f"del *{format_date_es(start_d)}* al *{format_date_es(end_d)}*"
    )
    service_line = f"📋 *Estudio/Motivo:* {service_label}\n" if service_label else ""
    await send_buttons(
        sender,
        "🔔 *¡Ya estás en la Lista de Espera!*\n\n"
        f"👤 *Paciente:* {patient_name}\n"
        f"👨‍⚕️ *Especialista:* {doc.full_name}\n"
        f"{service_line}"
        f"📅 *Rango de alerta:* {range_lbl}\n\n"
        "En cuanto se libere un cupo en esas fechas te enviaremos una alerta por WhatsApp. "
        "_(La alerta llega a todos los pacientes en espera; el primero en agendar asegura el turno.)_",
        [
            {"id": f"wl_book_{entry.id}", "title": "Ver Fechas"},
            {"id": f"wl_cancel_{entry.id}", "title": "Salir de Lista"},
            {"id": "menu_home", "title": "Menú Principal"},
        ],
    )


async def send_report_category_buttons(sender: str):
    await send_buttons(
        sender,
        "📊 *Generador de Reportes*\n\n"
        "Selecciona el listado que deseas descargar:",
        [
            {"id": "rep_cat_gi", "title": "Gabriel e Itziar"},
            {"id": "rep_cat_mh", "title": "MAPA y Holter"},
            {"id": "menu_home", "title": "Menú Principal"},
        ],
    )


async def send_combined_report_date_buttons(sender: str):
    mondays = get_upcoming_mondays()
    today = datetime.now(TZ).date()
    buttons = []
    for m_date in mondays[:2]:
        prefix = "Hoy " if m_date == today else ""
        buttons.append(
            {
                "id": f"rep_all_date_{m_date.isoformat()}",
                "title": f"{prefix}{format_date_es(m_date)}"[:20],
            }
        )
    buttons.append({"id": "menu_home", "title": "Menú Principal"})
    await send_buttons(
        sender,
        "📊 *Reporte Conjunto de Pacientes (PDF y Excel)*\n"
        "👨‍⚕️ *Especialistas:* Dr. Gabriel Arrieche y Dra. Itziar Zorroza\n\n"
        "Selecciona el lunes que deseas descargar:",
        buttons,
    )


async def send_mapa_holter_report_day_selector(db: Session, sender: str):
    days = get_upcoming_device_days(limit=7)
    today = datetime.now(TZ).date()
    rows = []
    for d in days:
        booked = len(get_confirmed_device_appointments_for_date(db, d))
        title = f"Hoy ({format_date_es(d)})" if d == today else format_date_es(d)
        rows.append(
            {
                "id": f"rep_mh_date_{d.isoformat()}",
                "title": title[:24],
                "description": f"{booked}/{DEVICE_STUDY_MAX_PER_DAY} equipos agendados | 7:00 AM",
            }
        )
    rows.append(
        {
            "id": "rep_cat_back",
            "title": "⬅️ Otros Reportes",
            "description": "Volver a elegir el tipo de reporte",
        }
    )
    await send_list(
        sender,
        "🫀 *Reporte Diario — MAPA y Holter (Solo PDF)*\n\n"
        "Selecciona el día (Lunes a Jueves, 7:00 AM) que deseas descargar:",
        "Elegir Día",
        "Días MAPA y Holter",
        rows,
    )


async def send_main_menu(to: str):
    bcv_rate = await get_bcv_usd_rate()
    bcv_line = (
        f"💱 *Tasa BCV del día:* {format_bs(bcv_rate)} Bs./$\n\n"
        if bcv_rate
        else ""
    )
    welcome = (
        "🫀 *Consultorio de Cardiología y Diagnóstico*\n"
        "🏥 *Policlínica San Felipe*\n\n"
        f"{bcv_line}"
        "¡Hola! Bienvenido a nuestro asistente virtual. Puedes pulsar un botón o *escribirme directamente tu duda* sobre estudios, precios en $ (BCV), horarios o preparación.\n\n"
        "_(⚠️ Si presentas dolor en el pecho, opresión o falta de aire, escríbelo de inmediato)_"
    )
    buttons = [
        {"id": "menu_agendar", "title": "Agendar Cita"},
        {"id": "menu_mis_citas", "title": "Mis Citas"},
        {"id": "menu_info", "title": "Tarifas e Info"},
    ]
    await send_buttons(to, welcome, buttons)


async def send_doctor_selector(db: Session, session: ChatSession, sender: str):
    doctors = db.query(Doctor).filter(Doctor.is_active == True).order_by(Doctor.id).all()
    rows = [
        {
            "id": f"doc_{doc.id}",
            "title": doc.full_name,
            "description": doc.specialty_note or "Especialista",
        }
        for doc in doctors
    ]
    update_session(db, session, "SELECT_DOCTOR", {})
    await send_list(
        sender,
        "👨‍⚕️ *Paso 1 de 4: Especialista*\n\n"
        "Selecciona el doctor según el estudio o consulta que necesites _(al elegirlo te mostraré sus tarifas y detalles)_:",
        "Elegir Doctor",
        "Especialistas",
        rows,
    )


async def send_date_selector_for_doctor(
    db: Session, session: ChatSession, sender: str, doc: Doctor, ctx: dict
):
    today = datetime.now(TZ).date()
    walk_in = is_walk_in_doctor(doc)
    is_device = bool(ctx.get("is_device_study")) or is_device_study_text(ctx.get("preselected_symptoms"))
    ctx["is_device_study"] = is_device
    req_duration = ctx.get("duration_minutes") or doc.slot_duration_minutes

    available_dates = []
    date_rows = []

    for offset in range(0, 35):
        candidate = today + timedelta(days=offset)
        if is_device:
            remaining = get_device_remaining_spots(db, candidate)
            if remaining > 0:
                available_dates.append(candidate)
                date_rows.append(
                    {
                        "id": f"date_{candidate.isoformat()}",
                        "title": f"Hoy ({format_date_es(candidate)})" if candidate == today else format_date_es(candidate),
                        "description": f"7:00 AM (Orden llegada) | {remaining}/{DEVICE_STUDY_MAX_PER_DAY} cupos",
                    }
                )
        elif walk_in:
            remaining = get_walk_in_remaining_spots(db, doc, candidate)
            if remaining > 0:
                max_spots = get_walk_in_max_per_day(doc)
                available_dates.append(candidate)
                date_rows.append(
                    {
                        "id": f"date_{candidate.isoformat()}",
                        "title": f"Hoy ({format_date_es(candidate)})" if candidate == today else format_date_es(candidate),
                        "description": f"Orden de llegada (8:30 AM - 12:00 PM) | {remaining}/{max_spots} cupos",
                    }
                )
        else:
            slots = get_valid_slots_for_date(doc, candidate, required_duration_minutes=req_duration)
            if slots:
                available_dates.append(candidate)
                date_rows.append(
                    {
                        "id": f"date_{candidate.isoformat()}",
                        "title": f"Hoy ({format_date_es(candidate)})" if candidate == today else format_date_es(candidate),
                        "description": f"Turnos disponibles ({candidate.strftime('%d/%m/%Y')})",
                    }
                )

        if len(available_dates) >= 7:
            break

    ctx["first_available_date"] = available_dates[0].isoformat() if available_dates else None

    if not available_dates:
        update_session(db, session, "SELECT_DATE", ctx)
        lbl = ctx.get("preselected_symptoms") or doc.full_name
        await send_buttons(
            sender,
            f"⚠️ No hay cupos disponibles en los próximos días para *{lbl}*.\n\n"
            "¿Deseas entrar en la *Lista de Espera* para recibir una alerta apenas se libere un cupo?",
            [
                {"id": "join_waitlist", "title": "Lista de Espera"},
                {"id": "back_to_doctors", "title": "Cambiar Doctor"},
                {"id": "menu_home", "title": "Menú Principal"},
            ],
        )
        return

    date_rows.append(
        {
            "id": "join_waitlist",
            "title": "🔔 Lista de Espera",
            "description": "Avísame si se libera un cupo antes o en otra semana",
        }
    )
    date_rows.append(
        {
            "id": "back_to_doctors",
            "title": "⬅️ Cambiar de Doctor",
            "description": "Ver los servicios y precios de otro especialista",
        }
    )

    update_session(db, session, "SELECT_DATE", ctx)
    if is_device:
        extra_note = (
            f"\n⚠️ _Colocación por enfermería: *Lunes a Jueves 7:00 AM* por orden de llegada "
            f"(máx. {DEVICE_STUDY_MAX_PER_DAY} grabadoras por día entre MAPA y Holter | llegar 5 min antes)._"
        )
        header_label = f"Estudio: *{ctx.get('preselected_symptoms')}*"
    elif walk_in:
        extra_note = "\n⚠️ _Atención por estricto orden de llegada (máx. 10 pacientes por lunes)._"
        header_label = f"Especialista: *{doc.full_name}*"
    else:
        extra_note = ""
        header_label = f"Especialista: *{doc.full_name}*"

    await send_list(
        sender,
        f"📅 *Paso 2 de 4: Fecha*\n{header_label}{extra_note}\n\n"
        "Elige el día disponible para tu cita _(o anótate en la *Lista de Espera* si ninguna fecha te sirve)_:",
        "Ver Fechas",
        "Fechas Disponibles",
        date_rows,
    )


async def show_patient_appointments(db: Session, sender: str):
    ensure_patient_extra_columns(db)
    patient = db.query(Patient).filter(Patient.phone_number == sender).first()
    now = datetime.now(TZ)
    today = now.date()

    upcoming = []
    if patient:
        upcoming = (
            db.query(Appointment)
            .filter(
                Appointment.patient_id == patient.id,
                Appointment.status == "CONFIRMED",
                Appointment.start_time >= now,
            )
            .order_by(Appointment.start_time.asc())
            .all()
        )

    active_waitlist = (
        db.query(WaitlistEntry)
        .options(joinedload(WaitlistEntry.doctor))
        .filter(
            WaitlistEntry.phone_number == sender,
            WaitlistEntry.status == "ACTIVE",
            WaitlistEntry.target_end_date >= today,
        )
        .order_by(WaitlistEntry.created_at.desc())
        .all()
    )

    if not upcoming:
        if active_waitlist:
            wl = active_waitlist[0]
            r_lbl = (
                f"{format_date_es(wl.target_start_date)}"
                if wl.target_start_date == wl.target_end_date
                else f"{format_date_es(wl.target_start_date)} - {format_date_es(wl.target_end_date)}"
            )
            wl_target = (
                f"{wl.service_label} (7:00 AM)"
                if is_device_study_text(wl.service_label)
                else wl.doctor.full_name
            )
            await send_buttons(
                sender,
                "📭 No tienes citas confirmadas aún.\n\n"
                f"🔔 *Estás en Lista de Espera:*\n"
                f"• {wl_target} ({r_lbl})",
                [
                    {"id": "menu_agendar", "title": "Agendar Cita"},
                    {"id": f"wl_cancel_{wl.id}", "title": "Salir de Lista"},
                    {"id": "menu_home", "title": "Menú Principal"},
                ],
            )
            return

        await send_buttons(
            sender,
            "📭 No tienes citas próximas agendadas con este número de teléfono.",
            [
                {"id": "menu_agendar", "title": "Agendar Cita"},
                {"id": "menu_home", "title": "Menú Principal"},
            ],
        )
        return

    wl_note = ""
    if active_waitlist:
        wl = active_waitlist[0]
        wl_lbl = wl.service_label if is_device_study_text(wl.service_label) else wl.doctor.full_name
        wl_note = f"\n\n🔔 _También estás en lista de espera: {wl_lbl}._"

    if len(upcoming) == 1:
        appt = upcoming[0]
        local_start = appt.start_time.astimezone(TZ)
        is_device = is_device_study_text(appt.symptoms_notes)
        walk_in = is_walk_in_doctor(appt.doctor)
        if is_device:
            time_display = "7:00 AM *(Por orden de llegada — llegar 5 min antes)*"
        elif walk_in:
            time_display = "8:30 AM - 12:00 PM *(Por orden de llegada)*"
        else:
            time_display = local_start.strftime("%I:%M %p")

        extra_info = ""
        if getattr(patient, "secondary_phone", None):
            extra_info += f"📞 *Tel. Alternativo:* {patient.secondary_phone}\n"
        if getattr(patient, "address", None):
            extra_info += f"🏠 *Domicilio:* {patient.address}\n"

        study_txt, cond_txt, pay_txt = _split_appointment_notes(appt.symptoms_notes)
        cond_line = f"♿ *Condición especial:* {cond_txt}\n" if cond_txt and cond_txt != "Ninguna" else ""
        pay_line = f"💳 *Forma de Pago:* {pay_txt}\n" if pay_txt and pay_txt != "No especificado" else ""

        details = (
            "🗓️ *Tu Próxima Cita*\n\n"
            f"👨‍⚕️ *Especialista:* {appt.doctor.full_name}\n"
            f"📅 *Fecha:* {format_date_es(local_start.date())} ({local_start.strftime('%d/%m/%Y')})\n"
            f"🕒 *Horario:* {time_display}\n"
            f"👤 *Paciente:* {patient.full_name} ({patient.document_id})\n"
            f"{extra_info}"
            f"📋 *Estudio/Motivo:* {study_txt}\n"
            f"{cond_line}"
            f"{pay_line}\n"
            f"¿Deseas mantener tu turno o cancelarlo?{wl_note}"
        )
        await send_buttons(
            sender,
            details,
            [
                {"id": f"cancel_appt_{appt.id}", "title": "Cancelar Cita"},
                {"id": "menu_home", "title": "Menú Principal"},
            ],
        )
    else:
        lines = ["🗓️ *Tus Citas Agendadas:*\n"]
        rows = []
        for appt in upcoming[:10]:
            local_start = appt.start_time.astimezone(TZ)
            date_lbl = format_date_es(local_start.date())
            is_device = is_device_study_text(appt.symptoms_notes)
            walk_in = is_walk_in_doctor(appt.doctor)
            if is_device:
                time_lbl = "7:00 AM"
                st_type = "Holter" if get_device_study_type(appt.symptoms_notes) == "HOLTER" else "MAPA"
                desc = f"Cancelar {st_type} (orden de llegada)"
            elif walk_in:
                time_lbl = "Orden llegada"
                desc = f"Cancelar con {appt.doctor.full_name}"
            else:
                time_lbl = local_start.strftime("%I:%M %p")
                desc = f"Cancelar con {appt.doctor.full_name}"

            lines.append(f"• {date_lbl} ({time_lbl}) — {appt.doctor.full_name}")
            rows.append(
                {
                    "id": f"cancel_appt_{appt.id}",
                    "title": f"❌ {date_lbl} ({time_lbl})"[:24],
                    "description": desc[:72],
                }
            )
        await send_list(
            sender,
            "\n".join(lines) + f"\n\nSi deseas cancelar alguna, selecciónala en la lista:{wl_note}",
            "Gestionar Citas",
            "Cancelar Turno",
            rows,
        )


async def _send_special_condition_step(db: Session, session: ChatSession, sender: str, ctx: dict):
    rows = [
        {
            "id": opt["id"],
            "title": opt["title"],
            "description": opt["description"],
        }
        for opt in SPECIAL_CONDITION_OPTIONS
    ]
    update_session(db, session, "ASK_SPECIAL_CONDITION", ctx)
    await send_list(
        sender,
        "♿ *Condición Especial de Traslado*\n\n"
        "¿El paciente presenta alguna condición especial para su ingreso o atención "
        "(silla de ruedas, camilla o ambulancia)?",
        "Seleccionar",
        "Condición Especial",
        rows,
    )


async def _send_payment_step(db: Session, session: ChatSession, sender: str, ctx: dict):
    doc_id = ctx.get("resolved_doctor_id") or ctx.get("doctor_id")
    doc = db.query(Doctor).filter(Doctor.id == doc_id).first()
    symptoms = ctx.get("symptoms") or ctx.get("preselected_symptoms") or "Consulta"
    profile = get_payment_profile_for_booking(doc.full_name if doc else "", symptoms)

    update_session(db, session, "ASK_PAYMENT_METHOD", ctx)
    if profile["has_transfer"]:
        buttons = [
            {"id": "pay_PAGO_MOVIL", "title": "Pago Móvil"},
            {"id": "pay_TRANSFERENCIA", "title": "Transferencia"},
            {"id": "pay_EFECTIVO", "title": "Efectivo ($)"},
        ]
        prompt = (
            "💳 *Forma de Pago* _(no contamos con punto de venta)_\n\n"
            "Selecciona cómo deseas cancelar tu consulta o estudio para mostrarte los datos exactos:"
        )
    else:
        buttons = [
            {"id": "pay_PAGO_MOVIL", "title": "Pago Móvil"},
            {"id": "pay_EFECTIVO", "title": "Efectivo ($)"},
        ]
        prompt = (
            "💳 *Forma de Pago* _(no contamos con punto de venta)_\n\n"
            "Para este estudio recibimos únicamente *Pago Móvil* o *Efectivo ($)*. "
            "Selecciona tu opción para mostrarte los datos:"
        )

    await send_buttons(sender, prompt, buttons)


async def handle_incoming_message(db: Session, sender: str, user_input: str, action_id: str | None = None):
    clean_text = user_input.strip().lower()
    clean_action = (action_id or "").strip().lower()

    # 1. INTERCEPTOR DE EMERGENCIA
    if any(kw in clean_text for kw in EMERGENCY_KEYWORDS):
        session = get_or_create_session(db, sender)
        update_session(db, session, "MENU", {})
        await send_text(
            sender,
            "🚨 *ATENCIÓN PRIORITARIA*\n\n"
            "Los síntomas que describes requieren valoración médica inmediata.\n"
            "Por favor, *acude de inmediato al servicio de urgencias* más cercano o comunícate con emergencias.\n\n"
            "Este canal automático es únicamente para consultas programadas.",
        )
        if SECRETARY_PHONE:
            await send_text(
                SECRETARY_PHONE,
                f"🚨 *ALERTA DE URGENCIA EN BOT*\nEl número +{sender} reportó síntomas de alerta:\n\"{user_input}\"",
            )
        return

    session = get_or_create_session(db, sender)
    step = session.current_step

    # 1B. INTERCEPTOR DE REPORTES (GABRIEL E ITZIAR CONJUNTO + MAPA Y HOLTER DIARIO PDF)
    if clean_text in REPORT_KEYWORDS and not action_id:
        role = get_authorized_report_role(sender)
        if role:
            update_session(db, session, "MENU", {})
            if role == "ADMIN":
                await send_report_category_buttons(sender)
            else:
                await send_combined_report_date_buttons(sender)
            return

    if action_id == "rep_cat_back":
        role = get_authorized_report_role(sender)
        if role == "ADMIN":
            await send_report_category_buttons(sender)
        elif role:
            await send_combined_report_date_buttons(sender)
        return

    if action_id == "rep_cat_gi":
        if not get_authorized_report_role(sender):
            return
        await send_combined_report_date_buttons(sender)
        return

    if action_id == "rep_cat_mh":
        if get_authorized_report_role(sender) != "ADMIN":
            return
        await send_mapa_holter_report_day_selector(db, sender)
        return

    if action_id and action_id.startswith("rep_mh_date_"):
        if get_authorized_report_role(sender) != "ADMIN":
            return
        date_str = action_id.replace("rep_mh_date_", "")
        target_date = date.fromisoformat(date_str)
        ensure_patient_extra_columns(db)
        rows = get_mapa_holter_report_rows(db, target_date)

        if not rows:
            await send_buttons(
                sender,
                f"📭 No hay pacientes agendados para *MAPA o Holter* el *{format_date_es(target_date)} ({target_date.strftime('%d/%m/%Y')})*.",
                [
                    {"id": "rep_cat_mh", "title": "Otro Día"},
                    {"id": "rep_cat_back", "title": "Otros Reportes"},
                    {"id": "menu_home", "title": "Menú Principal"},
                ],
            )
            return

        h_count = sum(1 for r in rows if r["study_type"] == "HOLTER")
        m_count = sum(1 for r in rows if r["study_type"] == "MAPA")
        await send_text(
            sender,
            f"⏳ Generando planilla *PDF* de *MAPA y Holter* ({len(rows)}/{DEVICE_STUDY_MAX_PER_DAY} equipos — Holter: {h_count} | MAPA: {m_count}) "
            f"para el *{format_date_es(target_date)} ({target_date.strftime('%d/%m/%Y')})*...",
        )

        pdf_bytes = build_mapa_holter_daily_pdf(target_date, rows)
        filename = f"MAPA_y_Holter_{target_date.strftime('%Y-%m-%d')}.pdf"
        await send_document(
            sender,
            pdf_bytes,
            filename,
            "application/pdf",
            caption=f"📄 Planilla diaria MAPA y Holter ({len(rows)}/{DEVICE_STUDY_MAX_PER_DAY} — Holter: {h_count} | MAPA: {m_count}) — {target_date.strftime('%d/%m/%Y')}",
        )
        return

    if action_id and (
        action_id.startswith("rep_all_date_")
        or action_id.startswith("rep_date_")
        or action_id.startswith("rep_doc_")
    ):
        role = get_authorized_report_role(sender)
        if not role:
            return

        if action_id.startswith("rep_doc_"):
            await send_combined_report_date_buttons(sender)
            return

        if action_id.startswith("rep_all_date_"):
            date_str = action_id.replace("rep_all_date_", "")
        else:
            date_str = action_id.split("_")[3]

        target_date = date.fromisoformat(date_str)
        walk_in_docs = get_walk_in_doctors(db)
        if not walk_in_docs:
            await send_text(sender, "⚠️ No se encontraron los especialistas de orden de llegada.")
            return

        ensure_patient_extra_columns(db)
        sections = [
            (doc.full_name, get_walk_in_report_rows(db, doc.id, target_date))
            for doc in walk_in_docs
        ]
        total_patients = sum(len(rows) for _, rows in sections)
        total_capacity = len(sections) * 10

        if total_patients == 0:
            await send_buttons(
                sender,
                f"📭 No hay pacientes agendados con el *Dr. Gabriel Arrieche* ni con la *Dra. Itziar Zorroza* "
                f"para el *Lunes {target_date.strftime('%d/%m/%Y')}*.",
                [
                    {"id": "rep_cat_gi", "title": "Otra Fecha"},
                    {"id": "menu_home", "title": "Menú Principal"},
                ],
            )
            return

        counts_summary = " | ".join(
            f"{'Dr. Gabriel' if 'gabriel' in name.lower() else 'Dra. Itziar'}: {len(rows)}/10"
            for name, rows in sections
        )
        await send_text(
            sender,
            f"⏳ Generando reporte conjunto en *PDF* y *Excel* ({total_patients} de {total_capacity} cupos — {counts_summary}) "
            f"para el *Lunes {target_date.strftime('%d/%m/%Y')}*...",
        )

        base_filename = f"Pacientes_Gabriel_e_Itziar_{target_date.strftime('%Y-%m-%d')}"
        pdf_bytes = build_combined_patients_pdf(target_date, sections)
        xlsx_bytes = build_combined_patients_excel(target_date, sections)

        await send_document(
            sender,
            pdf_bytes,
            f"{base_filename}.pdf",
            "application/pdf",
            caption=f"📄 Planilla PDF conjunta ({total_patients}/{total_capacity} cupos) — {counts_summary}",
        )
        await send_document(
            sender,
            xlsx_bytes,
            f"{base_filename}.xlsx",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            caption=f"📊 Excel conjunto ({total_patients}/{total_capacity} cupos) — {counts_summary}",
        )
        return

    # 1C. CONFIRMACIÓN / CANCELACIÓN DESDE PLANTILLAS (10d / 5d / 1d)
    if action_id and (action_id.startswith("tpl_confirm_") or action_id.startswith("confirm_appt_")):
        try:
            if action_id.startswith("tpl_confirm_"):
                parts = action_id.split("_")
                appt_id = int(parts[2])
                stage_hint = parts[3] if len(parts) >= 4 else None
            else:
                appt_id = int(action_id.replace("confirm_appt_", ""))
                stage_hint = None
        except (ValueError, IndexError):
            return

        appt = (
            db.query(Appointment)
            .join(Patient)
            .filter(
                Appointment.id == appt_id,
                Patient.phone_number == sender,
                Appointment.status == "CONFIRMED",
            )
            .first()
        )
        update_session(db, session, "MENU", {})

        if not appt:
            await send_buttons(
                sender,
                "⚠️ Esta cita ya no se encuentra activa.",
                [{"id": "menu_home", "title": "Menú Principal"}],
            )
            return

        applied_stage = _apply_confirmation_stage(appt, stage_hint, datetime.now(timezone.utc))
        db.commit()
        await _send_confirmation_reply(sender, appt, applied_stage)
        return

    if action_id and action_id.startswith("tpl_cancel_"):
        try:
            parts = action_id.split("_")
            appt_id = int(parts[2])
            stage_hint = parts[3].upper() if len(parts) >= 4 else "REMINDER"
        except (ValueError, IndexError):
            return

        appt = (
            db.query(Appointment)
            .join(Patient)
            .filter(
                Appointment.id == appt_id,
                Patient.phone_number == sender,
                Appointment.status == "CONFIRMED",
            )
            .first()
        )
        update_session(db, session, "MENU", {})

        if not appt:
            await send_buttons(
                sender,
                "⚠️ Esa cita ya fue cancelada anteriormente o no se encuentra disponible.",
                [{"id": "menu_home", "title": "Menú Principal"}],
            )
            return

        await _cancel_appointment_and_notify(db, sender, appt, f"PATIENT_{stage_hint}")
        return

    # 1D. ACCIONES DE LISTA DE ESPERA (BOTONES DE ALERTA O DEL CHAT)
    if action_id and action_id.startswith("wl_book_"):
        try:
            entry_id = int(action_id.split("_")[2])
        except (ValueError, IndexError):
            return

        entry = (
            db.query(WaitlistEntry)
            .options(joinedload(WaitlistEntry.doctor))
            .filter(
                WaitlistEntry.id == entry_id,
                WaitlistEntry.phone_number == sender,
            )
            .first()
        )
        if not entry or not entry.doctor:
            await send_doctor_selector(db, session, sender)
            return

        doc = entry.doctor
        wl_ctx = {
            "doctor_id": doc.id,
            "doctor_label": doc.full_name,
            "is_walk_in": is_walk_in_doctor(doc),
            "duration_minutes": entry.duration_minutes or doc.slot_duration_minutes,
            "is_device_study": is_device_study_text(entry.service_label),
            "device_study_type": get_device_study_type(entry.service_label),
        }
        if entry.service_label:
            wl_ctx["preselected_symptoms"] = entry.service_label

        await send_date_selector_for_doctor(db, session, sender, doc, wl_ctx)
        return

    if action_id and action_id.startswith("wl_cancel_"):
        try:
            entry_id = int(action_id.split("_")[2])
        except (ValueError, IndexError):
            return

        entry = (
            db.query(WaitlistEntry)
            .filter(
                WaitlistEntry.id == entry_id,
                WaitlistEntry.phone_number == sender,
                WaitlistEntry.status == "ACTIVE",
            )
            .first()
        )
        update_session(db, session, "MENU", {})

        if not entry:
            await send_buttons(
                sender,
                "ℹ️ Ya no estabas activo en esa lista de espera.",
                [{"id": "menu_home", "title": "Menú Principal"}],
            )
            return

        entry.status = "CANCELLED"
        db.commit()
        await send_buttons(
            sender,
            "✅ Te retiramos de la *Lista de Espera*. Ya no recibirás alertas de cupos liberados para ese estudio/especialista.",
            [
                {"id": "menu_agendar", "title": "Agendar Cita"},
                {"id": "menu_home", "title": "Menú Principal"},
            ],
        )
        return

    # Respaldo si Meta entrega el texto literal de botones de plantilla sin payload personalizado
    if action_id and clean_action == "confirmar cita":
        appt = _find_nearest_active_appointment(db, sender, prefer_reminded=True)
        update_session(db, session, "MENU", {})
        if not appt:
            await send_buttons(
                sender,
                "⚠️ No encontramos una cita activa pendiente de confirmación.",
                [{"id": "menu_home", "title": "Menú Principal"}],
            )
            return
        applied_stage = _apply_confirmation_stage(appt, None, datetime.now(timezone.utc))
        db.commit()
        await _send_confirmation_reply(sender, appt, applied_stage)
        return

    if action_id and clean_action == "cancelar cita":
        appt = _find_nearest_active_appointment(db, sender, prefer_reminded=True)
        update_session(db, session, "MENU", {})
        if not appt:
            await send_buttons(
                sender,
                "⚠️ Esa cita ya fue cancelada anteriormente o no se encuentra disponible.",
                [{"id": "menu_home", "title": "Menú Principal"}],
            )
            return
        await _cancel_appointment_and_notify(db, sender, appt, "PATIENT_REMINDER")
        return

    if action_id and clean_action == "ver fechas":
        entry = (
            db.query(WaitlistEntry)
            .options(joinedload(WaitlistEntry.doctor))
            .filter(WaitlistEntry.phone_number == sender, WaitlistEntry.status == "ACTIVE")
            .order_by(WaitlistEntry.created_at.desc())
            .first()
        )
        if not entry or not entry.doctor:
            await send_doctor_selector(db, session, sender)
            return
        doc = entry.doctor
        wl_ctx = {
            "doctor_id": doc.id,
            "doctor_label": doc.full_name,
            "is_walk_in": is_walk_in_doctor(doc),
            "duration_minutes": entry.duration_minutes or doc.slot_duration_minutes,
            "is_device_study": is_device_study_text(entry.service_label),
            "device_study_type": get_device_study_type(entry.service_label),
        }
        if entry.service_label:
            wl_ctx["preselected_symptoms"] = entry.service_label
        await send_date_selector_for_doctor(db, session, sender, doc, wl_ctx)
        return

    if action_id and clean_action == "salir de lista":
        entry = (
            db.query(WaitlistEntry)
            .filter(WaitlistEntry.phone_number == sender, WaitlistEntry.status == "ACTIVE")
            .order_by(WaitlistEntry.created_at.desc())
            .first()
        )
        update_session(db, session, "MENU", {})
        if entry:
            entry.status = "CANCELLED"
            db.commit()
        await send_buttons(
            sender,
            "✅ Te retiramos de la *Lista de Espera*.",
            [
                {"id": "menu_agendar", "title": "Agendar Cita"},
                {"id": "menu_home", "title": "Menú Principal"},
            ],
        )
        return

    # 2. INTERCEPTOR DE REINICIO / MENÚ PRINCIPAL
    if action_id == "menu_home" or (clean_text in RESET_KEYWORDS and not action_id):
        update_session(db, session, "MENU", {})
        await send_main_menu(sender)
        return

    # 3. INTERCEPTOR DE BOTONES DE PREPARACIÓN Y TARIFAS COMPLETAS
    if action_id == "info_preparacion" or (step == "MENU" and clean_text in ["preparacion", "preparación", "requisitos"]):
        update_session(db, session, "MENU", {})
        await send_buttons(
            sender,
            PREPARATION_GUIDES_TEXT,
            [
                {"id": "menu_agendar", "title": "Agendar Cita"},
                {"id": "info_tarifas", "title": "Ver Tarifas"},
                {"id": "menu_home", "title": "Menú Principal"},
            ],
        )
        return

    if action_id == "info_tarifas" or (step == "MENU" and clean_text in ["tarifas", "precios"]):
        update_session(db, session, "MENU", {})
        for doc_cfg in DOCTORS_CATALOG:
            await send_text(sender, doc_cfg["full_card"])
        await send_buttons(
            sender,
            f"{CLINIC_LOCATION_TEXT}\n\n💳 _Recuerda que no contamos con punto de venta (aceptamos Pago Móvil, Transferencia según el estudio y Efectivo)._\n\n¿Deseas agendar alguno de estos estudios o ver los requisitos de preparación?",
            [
                {"id": "menu_agendar", "title": "Agendar Cita"},
                {"id": "info_preparacion", "title": "Ver Preparación"},
                {"id": "menu_home", "title": "Menú Principal"},
            ],
        )
        return

    # 4. INTERCEPTOR DIRECTO DE CANCELACIÓN DE CITA (DESDE "MIS CITAS")
    if action_id and action_id.startswith("cancel_appt_"):
        ensure_patient_extra_columns(db)
        appt_id = int(action_id.replace("cancel_appt_", ""))
        appt = (
            db.query(Appointment)
            .join(Patient)
            .filter(
                Appointment.id == appt_id,
                Patient.phone_number == sender,
                Appointment.status == "CONFIRMED",
            )
            .first()
        )
        update_session(db, session, "MENU", {})

        if not appt:
            await send_buttons(
                sender,
                "⚠️ Esa cita ya fue cancelada anteriormente o no se encuentra disponible.",
                [{"id": "menu_home", "title": "Menú Principal"}],
            )
            return

        await _cancel_appointment_and_notify(db, sender, appt, "PATIENT_MANUAL")
        return

    ctx = dict(session.context_data or {})

    # 5. MÁQUINA DE ESTADOS
    if step == "MENU":
        if action_id == "menu_agendar" or clean_text in ["agendar", "agendar cita", "cita", "quiero agendar", "quiero una cita"]:
            await send_doctor_selector(db, session, sender)

        elif action_id == "menu_mis_citas" or clean_text in ["mis citas", "ver mis citas", "cancelar cita"]:
            await show_patient_appointments(db, sender)

        elif action_id == "menu_info" or clean_text in ["info", "informacion", "información", "ubicacion", "ubicación", "horarios"]:
            summary_text = (
                f"{CLINIC_LOCATION_TEXT}\n\n"
                "👨‍⚕️ *Nuestros Especialistas:*\n"
                "• *Dra. Damiana Arrieche* _(Cardiología Clínica)_: Consulta + EKG (50$), Ecocardiograma TT (50$), Consulta + Eco TT (100$). *Holter y MAPA (50$ c/u — Lun a Jue 7:00 AM orden de llegada, máx. 3/día)*.\n"
                "• *Dr. Gabriel Arrieche* _(Cirugía Cardiovascular — Lun 8:30 AM orden de llegada)_: Consulta (40$), Ecodoppler Carotídeo y Arterial/Venoso (40$ c/u), Arterial y Venoso MMII (80$).\n"
                "• *Dra. Itziar Zorroza* _(Imagenología — Lun 8:30 AM orden de llegada)_: Eco Pulmonar y Rodilla (30$), Eco Abdominal, Renal, Tiroideo, Pélvico, Testicular y Partes Blandas (20$).\n\n"
                "💳 _Nota: No contamos con punto de venta._\n"
                "Selecciona una opción para ver el detalle completo o agendar:"
            )
            await send_buttons(
                sender,
                summary_text,
                [
                    {"id": "info_tarifas", "title": "Detalle y Tarifas"},
                    {"id": "info_preparacion", "title": "Ver Preparación"},
                    {"id": "menu_agendar", "title": "Agendar Cita"},
                ],
            )
        else:
            ai_reply = await ask_clinic_ai(user_input)
            if ai_reply:
                action_buttons = [
                    {"id": "menu_agendar", "title": "Agendar Cita"},
                    {"id": "info_tarifas", "title": "Ver Tarifas"},
                    {"id": "menu_home", "title": "Menú Principal"},
                ]
                if len(ai_reply) <= 950:
                    await send_buttons(sender, ai_reply, action_buttons)
                else:
                    await send_text(sender, ai_reply)
                    await send_buttons(
                        sender,
                        "¿Deseas agendar tu turno o revisar nuestras tarifas?",
                        action_buttons,
                    )
            else:
                await send_buttons(
                    sender,
                    "Puedes revisar directamente los requisitos, tarifas o agendar tu cita aquí:",
                    [
                        {"id": "info_preparacion", "title": "Ver Preparación"},
                        {"id": "info_tarifas", "title": "Ver Tarifas"},
                        {"id": "menu_agendar", "title": "Agendar Cita"},
                    ],
                )

    elif step == "SELECT_DOCTOR":
        if not action_id or not action_id.startswith("doc_"):
            await send_text(sender, "Por favor selecciona un especialista de la lista o escribe *Menu* para volver.")
            return

        doc_id = int(action_id.replace("doc_", ""))
        doc = db.query(Doctor).filter(Doctor.id == doc_id).first()
        if not doc:
            await send_text(sender, "Especialista no encontrado. Escribe *Menu* para reiniciar.")
            return

        ctx["doctor_id"] = doc.id
        ctx["doctor_label"] = doc.full_name
        ctx["is_walk_in"] = is_walk_in_doctor(doc)
        ctx["is_device_study"] = False
        ctx["device_study_type"] = None

        card_text = get_doctor_card_by_name(doc.full_name)
        if card_text:
            await send_text(sender, card_text)

        if "damiana" in doc.full_name.lower():
            service_rows = [
                {
                    "id": srv["id"],
                    "title": srv["title"],
                    "description": srv["description"],
                }
                for srv in DAMIANA_SERVICES
            ]
            service_rows.append(
                {
                    "id": "back_to_doctors",
                    "title": "⬅️ Cambiar de Doctor",
                    "description": "Volver a la lista de especialistas",
                }
            )
            update_session(db, session, "SELECT_DOCTOR_SERVICE", ctx)
            await send_list(
                sender,
                "🩺 *Motivo de Consulta / Estudio*\n\n"
                "Selecciona el estudio o consulta que deseas realizarte con la *Dra. Damiana Arrieche*:",
                "Elegir Estudio",
                "Estudios Dra. Damiana",
                service_rows,
            )
            return

        if "gabriel" in doc.full_name.lower():
            service_rows = [
                {
                    "id": srv["id"],
                    "title": srv["title"],
                    "description": srv["description"],
                }
                for srv in GABRIEL_SERVICES
            ]
            service_rows.append(
                {
                    "id": "back_to_doctors",
                    "title": "⬅️ Cambiar de Doctor",
                    "description": "Volver a la lista de especialistas",
                }
            )
            update_session(db, session, "SELECT_DOCTOR_SERVICE", ctx)
            await send_list(
                sender,
                "🩺 *Motivo de Consulta / Estudio*\n\n"
                "Selecciona el estudio o consulta que deseas realizarte con el *Dr. Gabriel Arrieche*:",
                "Elegir Estudio",
                "Servicios Dr. Gabriel",
                service_rows,
            )
            return

        await send_date_selector_for_doctor(db, session, sender, doc, ctx)

    elif step == "SELECT_DOCTOR_SERVICE":
        if action_id == "back_to_doctors":
            await send_doctor_selector(db, session, sender)
            return

        all_services = DAMIANA_SERVICES + GABRIEL_SERVICES
        selected_srv = next((s for s in all_services if s["id"] == action_id), None)
        if not selected_srv:
            await send_text(sender, "Por favor selecciona una opción de la lista o escribe *Menu* para reiniciar.")
            return

        doc = db.query(Doctor).filter(Doctor.id == ctx["doctor_id"]).first()
        ctx["duration_minutes"] = selected_srv.get("duration_minutes", doc.slot_duration_minutes)

        if selected_srv["id"] in ("dam_otro", "gab_otro"):
            ctx["is_device_study"] = False
            ctx["device_study_type"] = None
            update_session(db, session, "ASK_OTHER_SERVICE_REASON", ctx)
            await send_text(
                sender,
                "✍️ Por favor escribe brevemente el *motivo de tu consulta o estudio*:",
            )
            return

        ctx["preselected_symptoms"] = selected_srv["label"]
        ctx["is_device_study"] = is_device_study_text(selected_srv["label"])
        ctx["device_study_type"] = get_device_study_type(selected_srv["label"])
        await send_date_selector_for_doctor(db, session, sender, doc, ctx)

    elif step == "ASK_OTHER_SERVICE_REASON":
        if len(user_input.strip()) < 3:
            await send_text(sender, "Por favor escribe un motivo válido:")
            return

        doc = db.query(Doctor).filter(Doctor.id == ctx["doctor_id"]).first()
        reason_txt = user_input.strip()
        ctx["preselected_symptoms"] = reason_txt
        is_dev = is_device_study_text(reason_txt) and "damiana" in doc.full_name.lower()
        ctx["is_device_study"] = is_dev
        ctx["device_study_type"] = get_device_study_type(reason_txt) if is_dev else None
        ctx["duration_minutes"] = DEVICE_STUDY_SLOT_MINUTES if is_dev else doc.slot_duration_minutes
        await send_date_selector_for_doctor(db, session, sender, doc, ctx)

    elif step == "SELECT_DATE":
        if action_id == "back_to_doctors":
            await send_doctor_selector(db, session, sender)
            return

        if action_id == "join_waitlist":
            doc = db.query(Doctor).filter(Doctor.id == ctx["doctor_id"]).first()
            if not doc:
                await send_doctor_selector(db, session, sender)
                return

            first_avail_str = ctx.get("first_available_date")
            first_avail = date.fromisoformat(first_avail_str) if first_avail_str else None
            is_device = bool(ctx.get("is_device_study")) or is_device_study_text(ctx.get("preselected_symptoms"))
            wl_rows = get_waitlist_week_options(doc, first_avail, is_device=is_device)
            if not wl_rows:
                update_session(db, session, "MENU", {})
                await send_text(sender, "No hay semanas próximas configuradas para este especialista. Escribe *Menu* para volver.")
                return

            wl_rows.append(
                {
                    "id": "back_to_doctors",
                    "title": "⬅️ Cambiar de Doctor",
                    "description": "Volver a la lista de especialistas",
                }
            )
            update_session(db, session, "ASK_WAITLIST_RANGE", ctx)
            title_lbl = ctx.get("preselected_symptoms") if is_device else doc.full_name
            await send_list(
                sender,
                f"🔔 *Lista de Espera — {title_lbl}*\n\n"
                "Elige el rango de fechas en el que deseas recibir una alerta si se libera un cupo:",
                "Elegir Semana",
                "Rango de Alerta",
                wl_rows,
            )
            return

        if not action_id or not action_id.startswith("date_"):
            await send_text(sender, "Por favor selecciona una fecha de la lista o escribe *Menu* para reiniciar.")
            return

        chosen_date_str = action_id.replace("date_", "")
        chosen_date = date.fromisoformat(chosen_date_str)
        ctx["selected_date"] = chosen_date_str

        doc = db.query(Doctor).filter(Doctor.id == ctx["doctor_id"]).first()
        if not doc:
            await send_text(sender, "Especialista no encontrado. Escribe *Menu* para reiniciar.")
            return

        is_device = bool(ctx.get("is_device_study")) or is_device_study_text(ctx.get("preselected_symptoms"))
        if is_device:
            remaining = get_device_remaining_spots(db, chosen_date)
            if remaining <= 0:
                update_session(db, session, "SELECT_DATE", ctx)
                await send_buttons(
                    sender,
                    "⚠️ Lo sentimos, ya se ocuparon las 3 grabadoras disponibles para ese día.\n\n"
                    "Puedes entrar en la *Lista de Espera* o elegir otro día:",
                    [
                        {"id": "join_waitlist", "title": "Lista de Espera"},
                        {"id": "back_to_doctors", "title": "Cambiar Doctor"},
                        {"id": "menu_home", "title": "Menú Principal"},
                    ],
                )
                return

            turn_number = (DEVICE_STUDY_MAX_PER_DAY - remaining) + 1
            ctx["resolved_doctor_id"] = doc.id
            ctx["selected_time"] = DEVICE_STUDY_START.strftime("%H:%M")
            ctx["walk_in_turn_number"] = turn_number
            ctx["is_device_study"] = True

            update_session(db, session, "ASK_NAME", ctx)
            await send_text(
                sender,
                f"✅ Cupo disponible para el *{format_date_es(chosen_date)}* _(Quedan {remaining} de {DEVICE_STUDY_MAX_PER_DAY} grabadoras)_.\n"
                "🕖 *Horario:* 7:00 AM *(por estricto orden de llegada — llegar 5 min antes)*.\n\n"
                "📝 *Paso 3 de 4: Datos del Paciente*\n"
                "Por favor escribe tu *Nombre y Apellido* completo:",
            )
            return

        if is_walk_in_doctor(doc):
            remaining = get_walk_in_remaining_spots(db, doc, chosen_date)
            if remaining <= 0:
                update_session(db, session, "MENU", {})
                await send_text(
                    sender,
                    "⚠️ Lo sentimos, ya se completaron los 10 cupos para ese lunes. Escribe *Menu* para elegir otro lunes.",
                )
                return

            max_spots = get_walk_in_max_per_day(doc)
            turn_number = (max_spots - remaining) + 1
            ctx["resolved_doctor_id"] = doc.id
            ctx["selected_time"] = "08:30"
            ctx["walk_in_turn_number"] = turn_number

            update_session(db, session, "ASK_NAME", ctx)
            await send_text(
                sender,
                f"✅ Cupo disponible para el *{format_date_es(chosen_date)}* _(Quedan {remaining} de {max_spots} cupos)_.\n"
                "🕒 *Horario:* 8:30 AM a 12:00 PM *(por estricto orden de llegada)*.\n\n"
                "📝 *Paso 3 de 4: Datos del Paciente*\n"
                "Por favor escribe tu *Nombre y Apellido* completo:",
            )
            return

        req_duration = ctx.get("duration_minutes") or doc.slot_duration_minutes
        slots = get_valid_slots_for_date(doc, chosen_date, required_duration_minutes=req_duration)

        if not slots:
            await send_text(sender, "Ese día ya no tiene horas disponibles para ese estudio. Escribe *Menu* para elegir otra fecha.")
            update_session(db, session, "MENU", {})
            return

        time_rows = [
            {
                "id": f"slot_{t}_{doc.id}",
                "title": f"🕒 {format_time_12h(t)}",
                "description": doc.full_name,
            }
            for t in slots[:10]
        ]
        update_session(db, session, "SELECT_TIME", ctx)
        await send_list(
            sender,
            f"⏰ *Hora de la Cita*\nFecha: *{format_date_es(chosen_date)}*\n\nSelecciona la hora de tu cita:",
            "Ver Horas",
            "Horarios Libres",
            time_rows,
        )

    elif step == "ASK_WAITLIST_RANGE":
        if action_id == "back_to_doctors":
            await send_doctor_selector(db, session, sender)
            return

        if not action_id or not action_id.startswith("wl_range_"):
            await send_text(sender, "Por favor elige una semana de la lista o escribe *Menu* para volver.")
            return

        parts = action_id.split("_")
        if len(parts) < 4:
            await send_doctor_selector(db, session, sender)
            return

        start_d = date.fromisoformat(parts[2])
        end_d = date.fromisoformat(parts[3])
        ctx["waitlist_start"] = start_d.isoformat()
        ctx["waitlist_end"] = end_d.isoformat()

        doc = db.query(Doctor).filter(Doctor.id == ctx["doctor_id"]).first()
        if not doc:
            await send_doctor_selector(db, session, sender)
            return

        patient = db.query(Patient).filter(Patient.phone_number == sender).first()
        if patient and patient.full_name:
            await _upsert_waitlist_entry(db, session, sender, doc, patient.full_name, start_d, end_d, ctx)
            return

        update_session(db, session, "ASK_WAITLIST_NAME", ctx)
        await send_text(
            sender,
            "📝 Para registrarte en la *Lista de Espera*, por favor escribe tu *Nombre y Apellido*:",
        )

    elif step == "ASK_WAITLIST_NAME":
        if len(user_input.strip()) < 3:
            await send_text(sender, "Por favor ingresa un nombre y apellido válido:")
            return

        doc = db.query(Doctor).filter(Doctor.id == ctx["doctor_id"]).first()
        if not doc or not ctx.get("waitlist_start") or not ctx.get("waitlist_end"):
            await send_doctor_selector(db, session, sender)
            return

        await _upsert_waitlist_entry(
            db,
            session,
            sender,
            doc,
            user_input.strip().title(),
            date.fromisoformat(ctx["waitlist_start"]),
            date.fromisoformat(ctx["waitlist_end"]),
            ctx,
        )

    elif step == "SELECT_TIME":
        if not action_id or not action_id.startswith("slot_"):
            await send_text(sender, "Por favor selecciona una hora de la lista o escribe *Menu* para reiniciar.")
            return

        _, time_str, resolved_doc_id = action_id.split("_")
        ctx["selected_time"] = time_str
        ctx["resolved_doctor_id"] = int(resolved_doc_id)

        update_session(db, session, "ASK_NAME", ctx)
        await send_text(
            sender,
            "📝 *Paso 3 de 4: Datos del Paciente*\n\nPor favor escribe tu *Nombre y Apellido* completo:",
        )

    elif step == "ASK_NAME":
        if len(user_input.strip()) < 3:
            await send_text(sender, "Por favor ingresa un nombre y apellido válido:")
            return
        ctx["patient_name"] = user_input.strip().title()
        update_session(db, session, "ASK_DOC", ctx)
        await send_text(sender, "🪪 Ingresa tu número de *Cédula de Identidad*:")

    elif step == "ASK_DOC":
        if len(user_input.strip()) < 5:
            await send_text(sender, "Por favor ingresa un número de cédula válido:")
            return
        ctx["patient_doc"] = user_input.strip().upper()
        update_session(db, session, "ASK_SECONDARY_PHONE", ctx)
        await send_text(
            sender,
            "📞 Ingresa un *segundo teléfono de contacto* (tuyo o de un familiar, ej. _0412-1234567_):",
        )

    elif step == "ASK_SECONDARY_PHONE":
        digits = "".join(ch for ch in user_input if ch.isdigit())
        if len(digits) < 7:
            await send_text(
                sender,
                "Por favor ingresa un número de teléfono válido (mínimo 7 dígitos, ej. *0414-1234567*):",
            )
            return
        ctx["secondary_phone"] = user_input.strip()
        update_session(db, session, "ASK_ADDRESS", ctx)
        await send_text(
            sender,
            "🏠 Ingresa tu *dirección de domicilio* (sector, urbanización o calle y ciudad):",
        )

    elif step == "ASK_ADDRESS":
        if len(user_input.strip()) < 5:
            await send_text(
                sender,
                "Por favor ingresa una dirección de domicilio más detallada (sector y ciudad):",
            )
            return
        ctx["patient_address"] = user_input.strip()
        ctx["visit_type"] = "GENERAL"

        doc = db.query(Doctor).filter(Doctor.id == ctx["doctor_id"]).first()
        if ctx.get("preselected_symptoms"):
            ctx["symptoms"] = ctx["preselected_symptoms"]
            if doc and is_walk_in_doctor(doc):
                await _send_special_condition_step(db, session, sender, ctx)
            else:
                await _send_payment_step(db, session, sender, ctx)
            return

        update_session(db, session, "ASK_SYMPTOMS", ctx)
        await send_text(
            sender,
            "📋 *Paso 4 de 4: Estudio o Motivo*\n\n"
            "Escribe qué estudio ecográfico te vas a realizar (ej. *Eco Abdominal, Eco Renal, Eco Tiroideo, Eco Pulmonar, Eco de Rodilla*):",
        )

    elif step == "ASK_VISIT_TYPE":
        # Compatibilidad si algún paciente quedó en este paso antes del despliegue
        ctx["visit_type"] = "GENERAL"
        doc = db.query(Doctor).filter(Doctor.id == ctx["doctor_id"]).first()
        if ctx.get("preselected_symptoms"):
            ctx["symptoms"] = ctx["preselected_symptoms"]
            if doc and is_walk_in_doctor(doc):
                await _send_special_condition_step(db, session, sender, ctx)
            else:
                await _send_payment_step(db, session, sender, ctx)
            return
        update_session(db, session, "ASK_SYMPTOMS", ctx)
        await send_text(
            sender,
            "📋 *Paso 4 de 4: Estudio o Motivo*\n\n"
            "Escribe qué estudio ecográfico te vas a realizar:",
        )

    elif step == "ASK_SYMPTOMS":
        if len(user_input.strip()) < 3:
            await send_text(sender, "Por favor escribe qué estudio o consulta deseas realizarte:")
            return

        ctx["symptoms"] = user_input.strip()
        doc = db.query(Doctor).filter(Doctor.id == ctx["doctor_id"]).first()
        if doc and is_walk_in_doctor(doc):
            await _send_special_condition_step(db, session, sender, ctx)
            return
        await _send_payment_step(db, session, sender, ctx)

    elif step == "ASK_SPECIAL_CONDITION":
        selected_opt = next((o for o in SPECIAL_CONDITION_OPTIONS if o["id"] == action_id), None)
        if selected_opt:
            if selected_opt["id"] == "cond_otra":
                update_session(db, session, "ASK_OTHER_SPECIAL_CONDITION", ctx)
                await send_text(
                    sender,
                    "✍️ Por favor escribe brevemente cuál es la *condición especial* del paciente:",
                )
                return
            ctx["special_condition"] = selected_opt["label"]
            await _send_payment_step(db, session, sender, ctx)
            return

        if clean_text in ("ninguna", "no", "no tengo", "normal", "ninguno"):
            ctx["special_condition"] = "Ninguna"
        elif "silla" in clean_text:
            ctx["special_condition"] = "Silla de ruedas"
        elif "camilla" in clean_text:
            ctx["special_condition"] = "Camilla"
        elif "ambulancia" in clean_text:
            ctx["special_condition"] = "Ambulancia"
        else:
            await _send_special_condition_step(db, session, sender, ctx)
            return

        await _send_payment_step(db, session, sender, ctx)

    elif step == "ASK_OTHER_SPECIAL_CONDITION":
        if len(user_input.strip()) < 3:
            await send_text(sender, "Por favor describe brevemente la condición especial (o escribe *Ninguna*):")
            return
        ctx["special_condition"] = user_input.strip()
        await _send_payment_step(db, session, sender, ctx)

    elif step == "ASK_PAYMENT_METHOD":
        symptoms = ctx.get("symptoms") or ctx.get("preselected_symptoms") or "Consulta"
        doctor = db.query(Doctor).filter(Doctor.id == ctx["resolved_doctor_id"]).first()
        profile = get_payment_profile_for_booking(doctor.full_name, symptoms)

        if action_id == "pay_PAGO_MOVIL" or "movil" in clean_text or "móvil" in clean_text:
            pay_key = "PAGO_MOVIL"
            pay_label = "Pago Móvil"
        elif action_id == "pay_TRANSFERENCIA" or "transferencia" in clean_text:
            if not profile["has_transfer"]:
                await send_buttons(
                    sender,
                    "Para este estudio recibimos únicamente *Pago Móvil* o *Efectivo ($)* (no disponemos de transferencia bancaria ni punto de venta).",
                    [
                        {"id": "pay_PAGO_MOVIL", "title": "Pago Móvil"},
                        {"id": "pay_EFECTIVO", "title": "Efectivo ($)"},
                    ],
                )
                return
            pay_key = "TRANSFERENCIA"
            pay_label = "Transferencia Bancaria"
        elif action_id == "pay_EFECTIVO" or "efectivo" in clean_text or "dolar" in clean_text or "dólar" in clean_text:
            pay_key = "EFECTIVO"
            pay_label = "Efectivo ($)"
        else:
            if profile["has_transfer"]:
                retry_buttons = [
                    {"id": "pay_PAGO_MOVIL", "title": "Pago Móvil"},
                    {"id": "pay_TRANSFERENCIA", "title": "Transferencia"},
                    {"id": "pay_EFECTIVO", "title": "Efectivo ($)"},
                ]
            else:
                retry_buttons = [
                    {"id": "pay_PAGO_MOVIL", "title": "Pago Móvil"},
                    {"id": "pay_EFECTIVO", "title": "Efectivo ($)"},
                ]
            await send_buttons(
                sender,
                "Por favor pulsa uno de los botones para seleccionar tu *Forma de Pago* _(no contamos con punto de venta)_:",
                retry_buttons,
            )
            return

        await send_text(sender, format_payment_method_text(profile, pay_key))

        ensure_patient_extra_columns(db)
        chosen_date = date.fromisoformat(ctx["selected_date"])
        is_device = bool(ctx.get("is_device_study")) or is_device_study_text(symptoms)
        walk_in = is_walk_in_doctor(doctor)

        secondary_phone = ctx.get("secondary_phone", "No indicado")
        patient_address = ctx.get("patient_address", "No indicada")
        visit_type_val = "GENERAL"

        if walk_in:
            special_condition = ctx.get("special_condition") or "Ninguna"
            symptoms_notes = f"{symptoms} | Condición: {special_condition} | Pago: {pay_label}"
            condition_confirm_line = f"♿ *Condición especial:* {special_condition}\n"
        else:
            symptoms_notes = f"{symptoms} | Pago: {pay_label}"
            condition_confirm_line = ""

        if is_device:
            booked_appts = get_confirmed_device_appointments_for_date(db, chosen_date)
            booked_now = len(booked_appts)
            remaining = DEVICE_STUDY_MAX_PER_DAY - booked_now
            if remaining <= 0:
                update_session(db, session, "SELECT_DATE", ctx)
                await send_buttons(
                    sender,
                    "⚠️ Lo sentimos, la última grabadora para ese día acaba de ocuparse.\n\n"
                    "¿Deseas entrar en la *Lista de Espera* o volver al menú?",
                    [
                        {"id": "join_waitlist", "title": "Lista de Espera"},
                        {"id": "menu_home", "title": "Menú Principal"},
                    ],
                )
                return

            turn_num = booked_now + 1
            used_hm = {
                (a.start_time.astimezone(TZ).hour, a.start_time.astimezone(TZ).minute)
                for a in booked_appts
            }
            base_start = datetime.combine(chosen_date, DEVICE_STUDY_START, tzinfo=TZ)
            start_dt = None
            for idx in range(DEVICE_STUDY_MAX_PER_DAY):
                cand_dt = base_start + timedelta(minutes=idx * DEVICE_STUDY_SLOT_MINUTES)
                if (cand_dt.hour, cand_dt.minute) not in used_hm:
                    start_dt = cand_dt
                    break
            if start_dt is None:
                start_dt = base_start + timedelta(minutes=booked_now * DEVICE_STUDY_SLOT_MINUTES)
            end_dt = start_dt + timedelta(minutes=DEVICE_STUDY_SLOT_MINUTES)

            study_type = get_device_study_type(symptoms)
            study_tag = "Holter" if study_type == "HOLTER" else "MAPA"
            cal_summary = f"{study_tag} - Orden de llegada (#{turn_num}/{DEVICE_STUDY_MAX_PER_DAY}) - {ctx['patient_name']}"
            schedule_confirm_line = (
                f"🕖 *Horario:* 7:00 AM *(Por orden de llegada — Cupo #{turn_num} de {DEVICE_STUDY_MAX_PER_DAY})*\n"
            )
            arrival_tip = (
                HOLTER_SHORT_RECOMMENDATIONS
                if study_type == "HOLTER"
                else MAPA_SHORT_RECOMMENDATIONS
            )
        elif walk_in:
            remaining = get_walk_in_remaining_spots(db, doctor, chosen_date)
            if remaining <= 0:
                update_session(db, session, "MENU", {})
                await send_text(
                    sender,
                    "⚠️ Lo sentimos, el último cupo para ese lunes acaba de ocuparse. Escribe *Menu* para elegir otra fecha.",
                )
                return

            max_spots = get_walk_in_max_per_day(doctor)
            booked_now = max_spots - remaining
            turn_num = booked_now + 1

            base_start = datetime.combine(chosen_date, time(8, 30), tzinfo=TZ)
            start_dt = base_start + timedelta(minutes=booked_now * 20)
            end_dt = start_dt + timedelta(minutes=20)

            cal_summary = f"Orden de llegada (#{turn_num}/{max_spots}) - {ctx['patient_name']}"
            schedule_confirm_line = (
                f"🕒 *Horario:* 8:30 AM a 12:00 PM *(Por orden de llegada — Cupo #{turn_num} de {max_spots})*\n"
            )
            arrival_tip = "📌 *Recordatorio:* Te atenderemos por orden de llegada entre 8:30 AM y 12:00 PM. Trae tu cédula y estudios previos."
        else:
            time_str = ctx["selected_time"]
            req_duration = ctx.get("duration_minutes") or doctor.slot_duration_minutes

            still_free = get_valid_slots_for_date(
                doctor, chosen_date, required_duration_minutes=req_duration
            )
            if time_str not in still_free:
                update_session(db, session, "MENU", {})
                await send_text(
                    sender,
                    "⚠️ Lo sentimos, ese horario acaba de ser ocupado hace unos segundos. Por favor escribe *Menu* para seleccionar otro turno.",
                )
                return

            hour, minute = map(int, time_str.split(":"))
            start_dt = datetime.combine(chosen_date, time(hour, minute), tzinfo=TZ)
            end_dt = start_dt + timedelta(minutes=req_duration)

            cal_summary = None
            schedule_confirm_line = f"🕒 *Hora:* {format_time_12h(time_str)}\n"
            arrival_tip = "📌 *Recordatorio:* Llega 15 minutos antes con tu cédula y estudios previos."

        google_event_id = create_calendar_event(
            calendar_id=doctor.google_calendar_id,
            doctor_name=doctor.full_name,
            patient_name=ctx["patient_name"],
            patient_doc=ctx["patient_doc"],
            patient_phone=f"{sender} | Alt: {secondary_phone}",
            visit_type=visit_type_val,
            symptoms=f"{symptoms_notes} | Domicilio: {patient_address}",
            start_dt=start_dt,
            end_dt=end_dt,
            custom_summary=cal_summary,
        )

        patient = db.query(Patient).filter(Patient.phone_number == sender).first()
        if not patient:
            patient = Patient(
                phone_number=sender,
                full_name=ctx["patient_name"],
                document_id=ctx["patient_doc"],
                secondary_phone=secondary_phone,
                address=patient_address,
            )
            db.add(patient)
            db.commit()
            db.refresh(patient)
        else:
            patient.full_name = ctx["patient_name"]
            patient.document_id = ctx["patient_doc"]
            patient.secondary_phone = secondary_phone
            patient.address = patient_address
            db.commit()

        appointment = Appointment(
            doctor_id=doctor.id,
            patient_id=patient.id,
            start_time=start_dt,
            end_time=end_dt,
            visit_type=visit_type_val,
            symptoms_notes=symptoms_notes,
            status="CONFIRMED",
            google_event_id=google_event_id,
        )
        db.add(appointment)
        db.commit()

        try:
            mark_waitlist_booked_for_patient_doctor(db, sender, doctor.id, booked_is_device=is_device)
        except Exception as e:
            print(f"⚠️ No se pudo cerrar entrada de lista de espera: {e}")

        update_session(db, session, "MENU", {})

        confirmation = (
            "✅ *¡CITA CONFIRMADA!*\n\n"
            f"👨‍⚕️ *Especialista:* {doctor.full_name}\n"
            f"📅 *Fecha:* {format_date_es(chosen_date)} ({chosen_date.strftime('%d/%m/%Y')})\n"
            f"{schedule_confirm_line}"
            f"👤 *Paciente:* {ctx['patient_name']} ({ctx['patient_doc']})\n"
            f"📞 *Tel. Alternativo:* {secondary_phone}\n"
            f"🏠 *Domicilio:* {patient_address}\n"
            f"📋 *Estudio/Motivo:* {symptoms}\n"
            f"{condition_confirm_line}"
            f"💳 *Forma de Pago:* {pay_label} _(sin punto de venta)_\n"
            f"📍 *Lugar:* Policlínica San Felipe, Av. 9 con calle 8, Consultorio 5.\n\n"
            f"{arrival_tip}"
        )
        confirm_buttons = [
            {"id": "info_preparacion", "title": "Ver Preparación"},
            {"id": "menu_mis_citas", "title": "Mis Citas"},
            {"id": "menu_home", "title": "Menú Principal"},
        ]
        if len(confirmation) <= 980:
            await send_buttons(sender, confirmation, confirm_buttons)
        else:
            await send_text(sender, confirmation)
            await send_buttons(sender, "¿Deseas revisar la preparación o tus citas?", confirm_buttons)