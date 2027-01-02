# Catálogo centralizado de especialistas, tarifas ($ BCV) y preparaciones
# Policlínica San Felipe — Av. 9 con calle 8, Consultorio 5
from datetime import time

# Configuración operativa compartida para Holter y MAPA (3 grabadoras en total)
DEVICE_STUDY_DAYS = (0, 1, 2, 3)  # Lunes a Jueves
DEVICE_STUDY_START = time(7, 0)   # 7:00 a. m.
DEVICE_STUDY_MAX_PER_DAY = 3      # 3 estudios al día entre ambos (12 por semana)
DEVICE_STUDY_SLOT_MINUTES = 15    # Bloques internos en Calendar: 7:00, 7:15, 7:30


def get_device_study_type(text: str | None) -> str | None:
    """Devuelve 'HOLTER', 'MAPA' o None (ignorando consultas de lectura/resultados)."""
    low = (text or "").split(" | ", 1)[0].lower()
    if any(w in low for w in ("resultado", "revision", "revisión", "lectura", "informe de")):
        return None
    if "holter" in low:
        return "HOLTER"
    if "mapa" in low:
        return "MAPA"
    return None


def is_device_study_text(text: str | None) -> bool:
    return get_device_study_type(text) is not None


SPECIAL_CONDITION_OPTIONS = [
    {
        "id": "cond_ninguna",
        "title": "Ninguna",
        "description": "No requiere asistencia especial",
        "label": "Ninguna",
    },
    {
        "id": "cond_silla",
        "title": "Silla de ruedas",
        "description": "Acceso o asistencia con silla de ruedas",
        "label": "Silla de ruedas",
    },
    {
        "id": "cond_camilla",
        "title": "Camilla",
        "description": "Traslado o atención en camilla",
        "label": "Camilla",
    },
    {
        "id": "cond_ambulancia",
        "title": "Ambulancia",
        "description": "Llegada en ambulancia",
        "label": "Ambulancia",
    },
    {
        "id": "cond_otra",
        "title": "Otra condición",
        "description": "Escribir la condición manualmente",
        "label": "Otra",
    },
]

# Cuentas bancarias diferenciadas según especialista y tipo de estudio
PAYMENT_ACCOUNTS = {
    "DAMIANA": {
        "has_transfer": True,
        "methods": {
            "PAGO_MOVIL": (
                "📲 *Datos para Pago Móvil — Dra. Damiana Arrieche (Tasa BCV):*\n"
                "• *Bancos:* Provincial / Venezuela\n"
                "• *Teléfono:* 0424-5622923\n"
                "• *Cédula:* 13.984.498\n"
                "• *Titular:* Damiana Arrieche\n\n"
                "_(💡 Envía el comprobante al 0424-5622923 o muéstralo al llegar al Consultorio 5)_."
            ),
            "TRANSFERENCIA": (
                "🏦 *Datos para Transferencia — Dra. Damiana Arrieche (Tasa BCV):*\n"
                "• *Venezuela (Ahorro):* `01020112820101018080`\n"
                "• *Provincial (Corriente):* `01082412500100104640`\n"
                "• *Bancaribe (Ahorro):* `01140300083001508694`\n"
                "• *Banesco (Corriente):* `01340405444051064228`\n"
                "• *Provincial en Divisas ($):* `0108-2412-53-0100272128`\n\n"
                "• *Titular:* Damiana Arrieche\n"
                "• *Cédula:* 13.984.498\n"
                "• *Correo:* Damiana_a@hotmail.com\n\n"
                "_(💡 Envía el comprobante al 0424-5622923 o muéstralo al llegar al Consultorio 5)_."
            ),
            "EFECTIVO": (
                "💵 *Pago en Efectivo ($):*\n"
                "• Puedes cancelar directamente en divisas en efectivo al llegar al *Consultorio 5* (se recomienda traer monto exacto o billetes en buen estado)."
            ),
        },
    },
    "ESTUDIOS_C5": {
        "has_transfer": False,
        "methods": {
            "PAGO_MOVIL": (
                "📲 *Datos para Pago Móvil — Estudios Consultorio 5 (Tasa BCV):*\n"
                "_(Aplica para Holter, MAPA, Dopplers y estudios de la Dra. Itziar Zorroza)_\n"
                "• *Banco:* Banco de Venezuela\n"
                "• *Teléfono:* 0424-5042696\n"
                "• *Cédula:* 7.916.666\n"
                "• *Enviar capture a:* 0416-4561358\n\n"
                "_(💡 Envía el capture al *0416-4561358* o muéstralo al llegar al Consultorio 5)_."
            ),
            "EFECTIVO": (
                "💵 *Pago en Efectivo ($):*\n"
                "• Puedes cancelar directamente en divisas en efectivo al llegar al *Consultorio 5* (se recomienda traer monto exacto o billetes en buen estado)."
            ),
        },
    },
    "GABRIEL_CONSULTA": {
        "has_transfer": True,
        "methods": {
            "PAGO_MOVIL": (
                "📲 *Datos para Pago Móvil — Consulta Dr. Gabriel Arrieche (Tasa BCV):*\n"
                "• *Banco:* Provincial (0108)\n"
                "• *Teléfono:* 0424-5566631\n"
                "• *Cédula:* 16.481.861\n\n"
                "_(💡 Envía el comprobante al llegar al Consultorio 5 o al 0416-4561358)_."
            ),
            "TRANSFERENCIA": (
                "🏦 *Datos — Consulta Dr. Gabriel Arrieche (Tasa BCV):*\n"
                "• *Banco:* Provincial (0108)\n"
                "• *Cédula:* 16.481.861\n"
                "• *Teléfono:* 0424-5566631\n\n"
                "_(💡 Si necesitas el número de cuenta completo para transferencia interbancaria, solicítalo al 0416-4561358 o cancela por Pago Móvil con los datos de arriba)_."
            ),
            "EFECTIVO": (
                "💵 *Pago en Efectivo ($):*\n"
                "• Puedes cancelar directamente en divisas en efectivo al llegar al *Consultorio 5* (se recomienda traer monto exacto o billetes en buen estado)."
            ),
        },
    },
}


def get_payment_profile_for_booking(doctor_name: str, study_text: str | None) -> dict:
    """
    Devuelve el perfil de pago exacto según especialista y estudio:
    - Holter, MAPA, TODOS los estudios de Dra. Itziar y TODOS los Dopplers de Dr. Gabriel -> ESTUDIOS_C5 (solo Pago Móvil / Efectivo)
    - Dra. Damiana (Consulta + EKG, Ecocardiograma TT, Consulta + Eco TT, Otro no Holter/MAPA) -> DAMIANA
    - Dr. Gabriel (Consulta y Otro no Doppler) -> GABRIEL_CONSULTA
    """
    doc_low = (doctor_name or "").lower()
    study_low = (study_text or "").split(" | ", 1)[0].lower()

    if is_device_study_text(study_low):
        return PAYMENT_ACCOUNTS["ESTUDIOS_C5"]

    if "itziar" in doc_low:
        return PAYMENT_ACCOUNTS["ESTUDIOS_C5"]

    if "gabriel" in doc_low:
        if any(kw in study_low for kw in ("doppler", "ecodoppler")):
            return PAYMENT_ACCOUNTS["ESTUDIOS_C5"]
        return PAYMENT_ACCOUNTS["GABRIEL_CONSULTA"]

    return PAYMENT_ACCOUNTS["DAMIANA"]


def format_payment_method_text(profile: dict, pay_key: str) -> str:
    methods = profile.get("methods") or {}
    return methods.get(pay_key) or methods.get("PAGO_MOVIL", "")


HOLTER_SHORT_RECOMMENDATIONS = (
    "📋 *Recomendaciones para tu Holter de Ritmo:*\n"
    "• Venir recién bañado, *sin cremas ni lociones en el pecho*, con camisa o blusa ancha.\n"
    "• Mujeres: sostén sin metales. Hombres: *pecho afeitado*.\n"
    "• Traer orden médica _(no necesaria si es paciente de la Dra. Arrieche)_, RIF o constancia de residencia con dirección exacta y teléfono.\n"
    "• ⏰ *Llegar 5 minutos antes (6:55 AM)*."
)

MAPA_SHORT_RECOMMENDATIONS = (
    "📋 *Recomendaciones para tu MAPA de Tensión:*\n"
    "• Venir recién bañado, con camisa o blusa ancha de manga cómoda.\n"
    "• Mujeres: sostén sin metales.\n"
    "• Traer orden médica _(no necesaria si es paciente de la Dra. Arrieche)_, RIF o constancia de residencia con dirección exacta y teléfono.\n"
    "• ⏰ *Llegar 5 minutos antes (6:55 AM)*."
)

CLINIC_LOCATION_TEXT = (
    "🏥 *Policlínica San Felipe*\n"
    "📍 *Dirección:* Av. 9 con calle 8, Consultorio 5.\n"
    "📞 *Teléfonos:* 0416-4561358 / 0424-5622923\n"
    "🗺️ *Maps:* https://maps.google.com/?q=Policlinica+San+Felipe+Yaracuy"
)

# Opciones de estudio/motivo para la Dra. Damiana Arrieche
DAMIANA_SERVICES = [
    {
        "id": "dam_cons_ekg",
        "title": "Consulta + EKG (50$)",
        "description": "Incluye interrogatorio y electrocardiograma",
        "label": "Consulta Cardiológica + EKG (50$)",
        "duration_minutes": 30,
    },
    {
        "id": "dam_eco_tt",
        "title": "Ecocardiograma TT (50$)",
        "description": "Doppler color, entrega inmediata",
        "label": "Ecocardiograma Transtorácico (50$)",
        "duration_minutes": 30,
    },
    {
        "id": "dam_cons_eco",
        "title": "Consulta + Eco TT (100$)",
        "description": "Consulta, EKG y Ecocardiograma",
        "label": "Consulta + EKG + Ecocardiograma TT (100$)",
        "duration_minutes": 60,
    },
    {
        "id": "dam_holter",
        "title": "Holter de Ritmo (50$)",
        "description": "Lun-Jue 7:00 AM orden de llegada (máx. 3/día)",
        "label": "Holter de Ritmo (50$)",
        "duration_minutes": 15,
    },
    {
        "id": "dam_mapa",
        "title": "MAPA de Tensión (50$)",
        "description": "Lun-Jue 7:00 AM orden de llegada (máx. 3/día)",
        "label": "MAPA (50$)",
        "duration_minutes": 15,
    },
    {
        "id": "dam_otro",
        "title": "Otro estudio / motivo",
        "description": "Escribir motivo manualmente",
        "label": "Otro",
        "duration_minutes": 30,
    },
]

# Opciones exclusivas de estudio/motivo para el Dr. Gabriel Arrieche
# (Títulos <= 24 caracteres para cumplir el límite de listas de WhatsApp)
GABRIEL_SERVICES = [
    {
        "id": "gab_consulta",
        "title": "Consulta (40$)",
        "description": "Consulta de Cirugía Cardiovascular",
        "label": "Consulta Cirugía Cardiovascular (40$)",
    },
    {
        "id": "gab_carotideo",
        "title": "Doppler Carotídeo (40$)",
        "description": "Ecodoppler Carotídeo (arterias del cuello)",
        "label": "Ecodoppler Carotídeo (40$)",
    },
    {
        "id": "gab_ven_mmii",
        "title": "Doppler Ven. MMII (40$)",
        "description": "Ecodoppler Venoso Miembros Inferiores",
        "label": "Ecodoppler Venoso Miembros Inferiores (40$)",
    },
    {
        "id": "gab_art_mmii",
        "title": "Doppler Art. MMII (40$)",
        "description": "Ecodoppler Arterial Miembros Inferiores",
        "label": "Ecodoppler Arterial Miembros Inferiores (40$)",
    },
    {
        "id": "gab_ven_mmss",
        "title": "Doppler Ven. MMSS (40$)",
        "description": "Ecodoppler Venoso Miembros Superiores",
        "label": "Ecodoppler Venoso Miembros Superiores (40$)",
    },
    {
        "id": "gab_art_mmss",
        "title": "Doppler Art. MMSS (40$)",
        "description": "Ecodoppler Arterial Miembros Superiores",
        "label": "Ecodoppler Arterial Miembros Superiores (40$)",
    },
    {
        "id": "gab_comb_mmii",
        "title": "Art. y Ven. MMII (80$)",
        "description": "Ecodoppler Arterial y Venoso Miembros Inferiores",
        "label": "Ecodoppler Arterial y Venoso MMII (80$)",
    },
    {
        "id": "gab_otro",
        "title": "Otro estudio / motivo",
        "description": "Escribir motivo manualmente",
        "label": "Otro",
    },
]

DOCTORS_CATALOG = [
    {
        "full_name": "Dra. Damiana Arrieche",
        "short_desc": "Cardiología | Consulta+EKG 50$, EcoTT, Holter/MAPA 7AM",
        "slot_duration_minutes": 30,
        "booking_mode": "HOURLY",
        "max_patients_per_day": None,
        "working_hours": {
            "0": [{"start": "15:00", "end": "19:00"}],  # Lunes 3pm - 7pm
            "1": [{"start": "09:00", "end": "13:00"}],  # Martes 9am - 1pm
            "2": [                                      # Miércoles partido
                {"start": "09:00", "end": "12:00"},
                {"start": "15:00", "end": "17:00"},
            ],
            "3": [{"start": "09:00", "end": "13:00"}],  # Jueves 9am - 1pm
        },
        "full_card": (
            "👩‍⚕️ *Dra. Damiana Arrieche Ortega*\n"
            "🩺 _Cardiólogo Clínico_ | Consultorio 5\n"
            "🕒 *Consultas y Eco TT:* Lun 3:00 PM - 7:00 PM | Mar y Jue 9:00 AM - 1:00 PM | Mié 9:00 AM - 12:00 PM y 3:00 PM - 5:00 PM _(Viernes no labora)_\n"
            "🕖 *Colocación Holter y MAPA:* Lunes a Jueves *7:00 AM* _(por orden de llegada — máx. 3 grabadoras por día entre ambos estudios | llegar 5 min antes)_\n\n"
            "💵 *Servicios y Tarifas (BCV — No contamos con punto de venta):*\n"
            "• *Consulta Cardiológica:* *50$* _(incluye interrogatorio, examen físico, Electrocardiograma/EKG, revisión de estudios y plan terapéutico)_.\n"
            "• *Ecocardiograma Transtorácico y Doppler color:* *50$* _(evalúa anatomía del corazón, entrega inmediata, sin preparación)_.\n"
            "• *Consulta + Ecocardiograma TT:* *100$* _(el mismo día, debe indicarlo al agendar)_.\n"
            "• *Holter de Ritmo:* *50$* _(evalúa arritmias, incluye pilas, informe impreso en 2 a 3 días hábiles)_.\n"
            "• *MAPA:* *50$* _(evalúa tensión arterial, incluye pilas, informe impreso en 2 a 3 días hábiles)_."
        ),
    },
    {
        "full_name": "Dr. Gabriel Arrieche",
        "short_desc": "Cirugía Cardiovascular | Lun 8:30 AM (Orden de llegada)",
        "slot_duration_minutes": 20,
        "booking_mode": "WALK_IN",
        "max_patients_per_day": 10,
        "working_hours": {
            "0": [{"start": "09:00", "end": "12:00"}],  # Lunes 8:30am - 12pm
        },
        "full_card": (
            "👨‍⚕️ *Dr. Gabriel Arrieche*\n"
            "🩺 _Cirujano Cardiovascular_ | Consultorio 5\n"
            "🕒 *Horario:* Lunes de 8:30 AM a 12:00 PM _(Atención por orden de llegada — Máx. 10 pacientes por día)_\n\n"
            "💵 *Servicios y Tarifas (BCV — Informe inmediato | No contamos con punto de venta):*\n"
            "• *Consulta Cirugía Cardiovascular:* *40$*\n"
            "• *Ecodoppler Carotídeo:* *40$* _(evalúa arterias del cuello)_.\n"
            "• *Ecodoppler Venoso o Arterial (MMII / MMSS):* *40$ c/u* _(miembros inferiores o superiores)_.\n"
            "• *Ecodoppler Arterial y Venoso MMII:* *80$*"
        ),
    },
    {
        "full_name": "Dra. Itziar Zorroza",
        "short_desc": "Imagenología | Lun 8:30 AM (Orden de llegada)",
        "slot_duration_minutes": 20,
        "booking_mode": "WALK_IN",
        "max_patients_per_day": 10,
        "working_hours": {
            "0": [{"start": "09:00", "end": "12:00"}],  # Lunes 8:30am - 12pm
        },
        "full_card": (
            "👩‍⚕️ *Dra. Itziar Zorroza*\n"
            "🩺 _Imagenólogo / Ecografista_ | Consultorio 5\n"
            "🕒 *Horario:* Lunes de 8:30 AM a 12:00 PM _(Atención por orden de llegada — Máx. 10 pacientes por día)_\n\n"
            "💵 *Estudios Ecográficos y Tarifas (BCV — No contamos con punto de venta):*\n"
            "• *Eco Pulmonar:* *30$*\n"
            "• *Eco de Rodilla:* *30$*\n"
            "• *Eco Tiroideo:* *20$*\n"
            "• *Eco Abdominal:* *20$* _(⚠️ mínimo 3 horas de ayuno si posee vesícula biliar)_.\n"
            "• *Eco Renal:* *20$* _(⚠️ tomar abundante agua o líquido antes del estudio)_.\n"
            "• *Eco Testicular:* *20$*\n"
            "• *Eco de Partes Blandas:* *20$*\n"
            "• *Eco Pélvico:* *20$*"
        ),
    },
]

PREPARATION_GUIDES_TEXT = (
    "📋 *Preparación y Requisitos para Estudios*\n\n"
    "1️⃣ *HOLTER y MAPA (Lun a Jue 7:00 AM — Llegar 5 min antes):*\n"
    "• Venir recién bañado, con blusa o camisa ancha.\n"
    "• Usar sostén sin metales (en hombres para Holter: pecho afeitado y sin cremas).\n"
    "• Traer orden médica _(no necesaria si ya es paciente de la Dra. Arrieche)_.\n"
    "• Traer RIF, constancia de residencia o una hoja con su dirección exacta y teléfono personal.\n\n"
    "2️⃣ *Valoración Cardiovascular Preoperatoria:*\n"
    "• Rx de Tórax PosteroAnterior y Lateral Izquierda.\n"
    "• Laboratorio: Hematología completa, glicemia, urea, creatinina, TP-TPT, NT-proBNP, HIV y VDRL.\n"
    "_(Laboratorio base consulta: hematología, glicemia, urea, creatinina, perfil lipídico, TGO, TGP, proBNP)_.\n\n"
    "3️⃣ *Ecografías (Dra. Itziar Zorroza / Dra. Damiana):*\n"
    "• *Eco Abdominal:* Mínimo 3 horas de ayuno (si tiene vesícula).\n"
    "• *Eco Renal:* Tomar abundante agua antes del estudio.\n"
    "• *Ecocardiograma Transtorácico:* No requiere preparación."
)


def get_doctor_card_by_name(full_name: str) -> str:
    for item in DOCTORS_CATALOG:
        if item["full_name"].lower() == full_name.lower():
            return item["full_card"]
    return ""


def get_doctor_catalog_cfg(full_name: str) -> dict:
    for item in DOCTORS_CATALOG:
        if item["full_name"].lower() == full_name.lower():
            return item
    return {}