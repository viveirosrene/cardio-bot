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
    low = (text or "").lower()
    if any(w in low for w in ("resultado", "revision", "revisión", "lectura", "informe de")):
        return None
    if "holter" in low:
        return "HOLTER"
    if "mapa" in low:
        return "MAPA"
    return None


def is_device_study_text(text: str | None) -> bool:
    return get_device_study_type(text) is not None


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


PAYMENT_METHODS_INFO = {
    "PAGO_MOVIL": (
        "📲 *Datos para Pago Móvil (Tasa BCV del día):*\n"
        "• *Banco:* [Por definir — Ej. Banesco / Mercantil]\n"
        "• *Teléfono:* [04XX-XXXXXXX]\n"
        "• *Cédula / RIF:* [V-XXXXXXXX]\n"
        "• *Titular:* [Nombre del Titular]\n\n"
        "_(💡 Puedes realizar el pago el día de tu consulta o enviarnos el comprobante al llegar al consultorio)_."
    ),
    "TRANSFERENCIA": (
        "🏦 *Datos para Transferencia Bancaria (Tasa BCV del día):*\n"
        "• *Banco:* [Por definir — Ej. Banesco / Mercantil]\n"
        "• *Cuenta Corriente:* [01XX-XXXX-XX-XXXXXXXXXX]\n"
        "• *Titular:* [Nombre del Titular]\n"
        "• *Cédula / RIF:* [V-XXXXXXXX]\n\n"
        "_(💡 Puedes realizar la transferencia el día de tu consulta o mostrar el comprobante al llegar al consultorio)_."
    ),
    "EFECTIVO": (
        "💵 *Pago en Efectivo ($):*\n"
        "• Puedes cancelar directamente en divisas en efectivo al llegar al *Consultorio 5* (se recomienda traer monto exacto o billetes en buen estado)."
    ),
}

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
        "short_desc": "Imagenología | Lun 9:00 AM (Orden de llegada)",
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