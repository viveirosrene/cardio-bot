import os
from datetime import datetime, timedelta, date
from zoneinfo import ZoneInfo
from sqlalchemy import text
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from app.models import Doctor, Patient, Appointment, ChatSession
from app.clinic_catalog import (
    CLINIC_LOCATION_TEXT,
    DOCTORS_CATALOG,
    PREPARATION_GUIDES_TEXT,
    get_doctor_card_by_name,
)
from app.calendar_service import (
    get_available_slots,
    create_calendar_event,
    delete_calendar_event,
)
from app.ai_service import ask_clinic_ai
from app.bcv_service import get_bcv_usd_rate, format_bs

from app.whatsapp_service import send_text, send_buttons, send_list
from app.ai_service import ask_clinic_ai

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
    "buenos dias",
    "buenos días",
    "buenas tardes",
    "buenas noches",
]

DAYS_ES = ["Lun", "Mar", "Mié", "Jue", "Vie", "Sáb", "Dom"]
MONTHS_ES = ["Ene", "Feb", "Mar", "Abr", "May", "Jun", "Jul", "Ago", "Sep", "Oct", "Nov", "Dic"]


def format_date_es(d: date) -> str:
    return f"{DAYS_ES[d.weekday()]} {d.day:02d} {MONTHS_ES[d.month - 1]}"


def format_time_12h(time_24: str) -> str:
    return datetime.strptime(time_24, "%H:%M").strftime("%I:%M %p")


def get_valid_slots_for_date(doc: Doctor, target_date: date) -> list[str]:
    slots = get_available_slots(
        doc.google_calendar_id, target_date, doc.working_hours, doc.slot_duration_minutes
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

async def send_main_menu(to: str):
    bcv_rate = await get_bcv_usd_rate()
    bcv_line = (
        f"💱 *Tasa BCV del día:* {format_bs(bcv_rate)} Bs./$\n\n"
        if bcv_rate
        else ""
    )
    welcome = (
        "🫀 *Unidad de Cardiología y Diagnóstico*\n"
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
        "👨‍⚕️ *Paso 1 de 5: Especialista*\n\n"
        "Selecciona el doctor según el estudio o consulta que necesites _(al elegirlo te mostraré sus tarifas y detalles)_:",
        "Elegir Doctor",
        "Especialistas",
        rows,
    )


async def show_patient_appointments(db: Session, sender: str):
    ensure_patient_extra_columns(db)
    patient = db.query(Patient).filter(Patient.phone_number == sender).first()
    now = datetime.now(TZ)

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

    if not upcoming:
        await send_buttons(
            sender,
            "📭 No tienes citas próximas agendadas con este número de teléfono.",
            [
                {"id": "menu_agendar", "title": "Agendar Cita"},
                {"id": "menu_home", "title": "Menú Principal"},
            ],
        )
        return

    if len(upcoming) == 1:
        appt = upcoming[0]
        local_start = appt.start_time.astimezone(TZ)
        extra_info = ""
        if getattr(patient, "secondary_phone", None):
            extra_info += f"📞 *Tel. Alternativo:* {patient.secondary_phone}\n"
        if getattr(patient, "address", None):
            extra_info += f"🏠 *Domicilio:* {patient.address}\n"

        details = (
            "🗓️ *Tu Próxima Cita*\n\n"
            f"👨‍⚕️ *Especialista:* {appt.doctor.full_name}\n"
            f"📅 *Fecha:* {format_date_es(local_start.date())} ({local_start.strftime('%d/%m/%Y')})\n"
            f"🕒 *Hora:* {local_start.strftime('%I:%M %p')}\n"
            f"👤 *Paciente:* {patient.full_name} ({patient.document_id})\n"
            f"{extra_info}"
            f"📋 *Estudio/Motivo:* {appt.symptoms_notes}\n\n"
            "¿Deseas mantener tu turno o cancelarlo?"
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
            time_lbl = local_start.strftime("%I:%M %p")
            lines.append(f"• {date_lbl} a las {time_lbl} — {appt.doctor.full_name}")
            rows.append(
                {
                    "id": f"cancel_appt_{appt.id}",
                    "title": f"❌ {date_lbl} {time_lbl}",
                    "description": f"Cancelar con {appt.doctor.full_name}",
                }
            )
        await send_list(
            sender,
            "\n".join(lines) + "\n\nSi deseas cancelar alguna, selecciónala en la lista:",
            "Gestionar Citas",
            "Cancelar Turno",
            rows,
        )


async def handle_incoming_message(db: Session, sender: str, user_input: str, action_id: str | None = None):
    clean_text = user_input.strip().lower()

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
        # 4A. INTERCEPTOR DE CONFIRMACIÓN DE ASISTENCIA (RECORDATORIO 48H)
    if action_id and action_id.startswith("confirm_appt_"):
        appt_id = int(action_id.replace("confirm_appt_", ""))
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

        db.execute(
            text("UPDATE appointments SET patient_confirmed = TRUE WHERE id = :id"),
            {"id": appt.id},
        )
        db.commit()

        local_start = appt.start_time.astimezone(TZ)
        await send_buttons(
            sender,
            "✅ *¡Asistencia Validada!*\n\n"
            f"Muchas gracias *{appt.patient.full_name}*. Tu turno del *{format_date_es(local_start.date())}* "
            f"a las *{local_start.strftime('%I:%M %p')}* con *{appt.doctor.full_name}* está confirmado.\n\n"
            "📌 Te esperamos 15 minutos antes en la Policlínica San Felipe, Consultorio 5.",
            [
                {"id": "info_preparacion", "title": "Ver Preparación"},
                {"id": "menu_home", "title": "Menú Principal"},
            ],
        )
        return
        if SECRETARY_PHONE:
            await send_text(
                SECRETARY_PHONE,
                f"🚨 *ALERTA DE URGENCIA EN BOT*\nEl número +{sender} reportó síntomas de alerta:\n\"{user_input}\"",
            )
        return

    session = get_or_create_session(db, sender)
    step = session.current_step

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
            f"{CLINIC_LOCATION_TEXT}\n\n¿Deseas agendar alguno de estos estudios o ver los requisitos de preparación?",
            [
                {"id": "menu_agendar", "title": "Agendar Cita"},
                {"id": "info_preparacion", "title": "Ver Preparación"},
                {"id": "menu_home", "title": "Menú Principal"},
            ],
        )
        return

    # 4. INTERCEPTOR DIRECTO DE CANCELACIÓN DE CITA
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

        delete_calendar_event(appt.doctor.google_calendar_id, appt.google_event_id)
        appt.status = "CANCELLED"
        db.commit()

        local_start = appt.start_time.astimezone(TZ)
        await send_buttons(
            sender,
            "🗑️ *Cita Cancelada*\n\n"
            f"Se ha liberado tu turno del *{format_date_es(local_start.date())}* a las *{local_start.strftime('%I:%M %p')}* "
            f"con *{appt.doctor.full_name}*.\n\n"
            "¿Qué deseas hacer ahora?",
            [
                {"id": "menu_agendar", "title": "Agendar Nueva Cita"},
                {"id": "menu_home", "title": "Menú Principal"},
            ],
        )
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
                "• *Dra. Damiana Arrieche* _(Cardiología Clínica)_: Consulta + EKG (50$), Ecocardiograma TT (50$), Holter (50$), MAPA (50$).\n"
                "• *Dr. Gabriel Arrieche* _(Cirugía Cardiovascular)_: Consulta (40$), Ecodoppler Carotídeo y Arterial/Venoso (40$ c/u).\n"
                "• *Dra. Itziar Zorroza* _(Imagenología)_: Eco Pulmonar y Rodilla (30$), Eco Abdominal, Renal, Tiroideo, Pélvico, Testicular y Partes Blandas (20$).\n\n"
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

        card_text = get_doctor_card_by_name(doc.full_name)
        if card_text:
            await send_text(sender, card_text)

        today = datetime.now(TZ).date()
        available_dates = []
        for offset in range(0, 22):
            candidate = today + timedelta(days=offset)
            slots = get_valid_slots_for_date(doc, candidate)
            if slots:
                available_dates.append(candidate)
            if len(available_dates) >= 7:
                break

        if not available_dates:
            update_session(db, session, "MENU", {})
            await send_text(sender, "Lo sentimos, no hay cupos disponibles en los próximos días. Escribe *Menu* para volver.")
            return

        date_rows = [
            {
                "id": f"date_{d.isoformat()}",
                "title": f"Hoy ({format_date_es(d)})" if d == today else format_date_es(d),
                "description": f"Turnos disponibles ({d.strftime('%d/%m/%Y')})",
            }
            for d in available_dates
        ]
        date_rows.append(
            {
                "id": "back_to_doctors",
                "title": "⬅️ Cambiar de Doctor",
                "description": "Ver los servicios y precios de otro especialista",
            }
        )
        update_session(db, session, "SELECT_DATE", ctx)
        await send_list(
            sender,
            f"📅 *Paso 2 de 5: Fecha*\nEspecialista: *{ctx['doctor_label']}*\n\nRevisa sus estudios y tarifas arriba ⬆️ y elige el día para tu cita:",
            "Ver Fechas",
            "Fechas Disponibles",
            date_rows,
        )

    elif step == "SELECT_DATE":
        if action_id == "back_to_doctors":
            await send_doctor_selector(db, session, sender)
            return

        if not action_id or not action_id.startswith("date_"):
            await send_text(sender, "Por favor selecciona una fecha de la lista o escribe *Menu* para reiniciar.")
            return

        chosen_date_str = action_id.replace("date_", "")
        chosen_date = date.fromisoformat(chosen_date_str)
        ctx["selected_date"] = chosen_date_str

        doc = db.query(Doctor).filter(Doctor.id == ctx["doctor_id"]).first()
        slots = get_valid_slots_for_date(doc, chosen_date) if doc else []

        if not slots:
            await send_text(sender, "Ese día ya no tiene horas disponibles. Escribe *Menu* para elegir otra fecha.")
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
            f"⏰ *Paso 3 de 5: Hora*\nFecha: *{format_date_es(chosen_date)}*\n\nSelecciona la hora de tu cita:",
            "Ver Horas",
            "Horarios Libres",
            time_rows,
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
            "📝 *Paso 4 de 5: Datos del Paciente*\n\nPor favor escribe tu *Nombre y Apellido* completo:",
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
        update_session(db, session, "ASK_VISIT_TYPE", ctx)
        await send_buttons(
            sender,
            "🩺 ¿Es tu primera vez con nosotros o es un control de seguimiento?",
            [
                {"id": "type_PRIMERA_VEZ", "title": "Primera Vez"},
                {"id": "type_CONTROL", "title": "Control / Seguimiento"},
            ],
        )

    elif step == "ASK_VISIT_TYPE":
        if action_id == "type_CONTROL" or "control" in clean_text:
            ctx["visit_type"] = "CONTROL"
        else:
            ctx["visit_type"] = "PRIMERA_VEZ"

        update_session(db, session, "ASK_SYMPTOMS", ctx)
        await send_text(
            sender,
            "📋 *Paso 5 de 5: Estudio o Motivo*\n\n"
            "Escribe qué estudio o consulta te vas a realizar (ej. *Consulta + EKG, Eco Doppler Carotídeo, Holter, Eco Abdominal, Chequeo preoperatorio*):",
        )

    elif step == "ASK_SYMPTOMS":
        ensure_patient_extra_columns(db)
        symptoms = user_input.strip()
        doctor = db.query(Doctor).filter(Doctor.id == ctx["resolved_doctor_id"]).first()
        chosen_date = date.fromisoformat(ctx["selected_date"])
        time_str = ctx["selected_time"]

        still_free = get_valid_slots_for_date(doctor, chosen_date)
        if time_str not in still_free:
            update_session(db, session, "MENU", {})
            await send_text(
                sender,
                "⚠️ Lo sentimos, ese turno acaba de ser ocupado hace unos segundos. Por favor escribe *Menu* para seleccionar otro horario.",
            )
            return

        hour, minute = map(int, time_str.split(":"))
        start_dt = datetime.combine(chosen_date, datetime.min.time().replace(hour=hour, minute=minute), tzinfo=TZ)
        end_dt = start_dt + timedelta(minutes=doctor.slot_duration_minutes)

        secondary_phone = ctx.get("secondary_phone", "No indicado")
        patient_address = ctx.get("patient_address", "No indicada")

        google_event_id = create_calendar_event(
            calendar_id=doctor.google_calendar_id,
            doctor_name=doctor.full_name,
            patient_name=ctx["patient_name"],
            patient_doc=ctx["patient_doc"],
            patient_phone=f"{sender} | Alt: {secondary_phone}",
            visit_type=ctx["visit_type"],
            symptoms=f"{symptoms} | Domicilio: {patient_address}",
            start_dt=start_dt,
            end_dt=end_dt,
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
            visit_type=ctx["visit_type"],
            symptoms_notes=symptoms,
            status="CONFIRMED",
            google_event_id=google_event_id,
        )
        db.add(appointment)
        db.commit()

        update_session(db, session, "MENU", {})

        confirmation = (
            "✅ *¡CITA CONFIRMADA!*\n\n"
            f"👨‍⚕️ *Especialista:* {doctor.full_name}\n"
            f"📅 *Fecha:* {format_date_es(chosen_date)} ({chosen_date.strftime('%d/%m/%Y')})\n"
            f"🕒 *Hora:* {format_time_12h(time_str)}\n"
            f"👤 *Paciente:* {ctx['patient_name']} ({ctx['patient_doc']})\n"
            f"📞 *Tel. Alternativo:* {secondary_phone}\n"
            f"🏠 *Domicilio:* {patient_address}\n"
            f"📋 *Estudio/Motivo:* {symptoms}\n"
            f"📍 *Lugar:* Policlínica San Felipe, Av. 9 con calle 8, Consultorio 5.\n\n"
            "📌 *Recordatorio:* Llega 15 minutos antes con tu cédula y estudios previos."
        )
        await send_buttons(
            sender,
            confirmation,
            [
                {"id": "info_preparacion", "title": "Ver Preparación"},
                {"id": "menu_mis_citas", "title": "Mis Citas"},
                {"id": "menu_home", "title": "Menú Principal"},
            ],
        )