# Catálogo centralizado de especialistas, tarifas ($ BCV) y preparaciones
# Policlínica San Felipe — Av. 9 con calle 8, Consultorio 5

CLINIC_LOCATION_TEXT = (
    "🏥 *Policlínica San Felipe*\n"
    "📍 *Dirección:* Av. 9 con calle 8, Consultorio 5.\n"
    "📞 *Teléfonos:* 0416-4561358 / 0424-5622923\n"
    "🗺️ *Maps:* https://maps.google.com/?q=Policlinica+San+Felipe+Yaracuy"
)

DOCTORS_CATALOG = [
    {
        "full_name": "Dra. Damiana Arrieche",
        "short_desc": "Cardiología Clínica | Consulta+EKG 50$, EcoTT, Holter, MAPA",
        "slot_duration_minutes": 30,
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
            "🕒 *Horario:* Lun 3:00 PM - 7:00 PM | Mar y Jue 9:00 AM - 1:00 PM | Mié 9:00 AM - 12:00 PM y 3:00 PM - 5:00 PM _(Viernes no labora)_\n\n"
            "💵 *Servicios y Tarifas (BCV):*\n"
            "• *Consulta Cardiológica:* *50$* _(incluye interrogatorio, examen físico, Electrocardiograma/EKG, revisión de estudios y plan terapéutico)_.\n"
            "• *Ecocardiograma Transtorácico y Doppler color:* *50$* _(evalúa anatomía del corazón, entrega inmediata, sin preparación)_.\n"
            "• *Combo Consulta + Ecocardiograma TT:* *100$* _(el mismo día, debe indicarlo al agendar)_.\n"
            "• *Holter de Ritmo:* *50$* _(evalúa arritmias, incluye pilas, informe impreso en 2 a 3 días hábiles)_.\n"
            "• *MAPA:* *50$* _(evalúa tensión arterial, incluye pilas, informe impreso en 2 a 3 días hábiles)_."
        ),
    },
    {
        "full_name": "Dr. Gabriel Arrieche",
        "short_desc": "Cirugía Cardiovascular | Consulta 40$, Ecodoppler Vascular",
        "slot_duration_minutes": 30,
        "working_hours": {
            "0": [{"start": "08:30", "end": "12:00"}],  # Lunes 8:30am - 12pm
        },
        "full_card": (
            "👨‍⚕️ *Dr. Gabriel Arrieche*\n"
            "🩺 _Cirujano Cardiovascular_ | Consultorio 5\n"
            "🕒 *Horario:* Lunes de 8:30 AM a 12:00 PM\n\n"
            "💵 *Servicios y Tarifas (BCV — Informe inmediato):*\n"
            "• *Consulta Cirugía Cardiovascular:* *40$*\n"
            "• *Ecodoppler Carotídeo:* *40$* _(evalúa arterias del cuello)_.\n"
            "• *Ecodoppler Arterial o Venoso:* *40$ c/u* _(miembros superiores o inferiores)_.\n"
            "• *Combo Consulta + Ecodoppler:* *80$*"
        ),
    },
    {
        "full_name": "Dra. Itziar Zorroza",
        "short_desc": "Imagenología | Ecos: Abdominal, Renal, Tiroideo, Rodilla...",
        "slot_duration_minutes": 30,
        "working_hours": {
            "0": [{"start": "08:30", "end": "12:00"}],  # Lunes 8:30am - 12pm
        },
        "full_card": (
            "👩‍⚕️ *Dra. Itziar Zorroza*\n"
            "🩺 _Imagenólogo / Ecografista_ | Consultorio 5\n"
            "🕒 *Horario:* Lunes de 8:30 AM a 12:00 PM\n\n"
            "💵 *Estudios Ecográficos y Tarifas (BCV):*\n"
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
    "1️⃣ *HOLTER y MAPA (Dra. Damiana Arrieche):*\n"
    "• Venir recién bañado, con blusa o camisa ancha.\n"
    "• Usar sostén sin metales (en hombres para Holter: pecho afeitado).\n"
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