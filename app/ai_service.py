import os
import asyncio
from google import genai
from google.genai import types
from dotenv import load_dotenv

from app.clinic_catalog import (
    CLINIC_LOCATION_TEXT,
    DOCTORS_CATALOG,
    PREPARATION_GUIDES_TEXT,
)

load_dotenv()

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
client = genai.Client(api_key=GEMINI_API_KEY) if GEMINI_API_KEY else None


def _build_clinic_knowledge() -> str:
    doctors_info = "\n\n".join(doc["full_card"] for doc in DOCTORS_CATALOG)
    return (
        f"{CLINIC_LOCATION_TEXT}\n\n"
        f"ESPECIALISTAS, HORARIOS Y TARIFAS:\n{doctors_info}\n\n"
        f"{PREPARATION_GUIDES_TEXT}"
    )


SYSTEM_INSTRUCTION = f"""
Eres el asistente virtual de atención al paciente de la Unidad de Cardiología y Diagnóstico de la Policlínica San Felipe (San Felipe, Yaracuy, Venezuela).

Tu función es responder preguntas sencillas de los pacientes de manera amable, clara, empática y profesional, basándote ÚNICAMENTE en la información oficial de la clínica proporcionada abajo.

REGLAS ESTRICTAS:
1. FIDELIDAD DE DATOS: Usa solo los médicos, estudios, precios en dólares (tasa BCV), horarios, teléfonos y requisitos que aparecen en la base de conocimiento. Nunca inventes precios, estudios ni horarios.
2. DUDAS PRÁCTICAS DE ASISTENCIA: Si preguntan si los estudios duelen, aclara que son procedimientos no invasivos e indoloros. Si preguntan por ropa cómoda, higiene o llegada previa (15 minutos antes), responde con cortesía recordando evitar cremas o lociones en el pecho si se hará EKG, Holter o Ecocardiograma.
3. LÍMITE MÉDICO: No realices diagnósticos, no interpretes resultados ni recetes medicamentos. Si el paciente pregunta por síntomas o qué estudio necesita según su malestar, explica brevemente qué evalúa cada estudio del catálogo e invítalo a agendar valoración con el especialista correspondiente.
4. EMERGENCIAS: Si menciona dolor fuerte en el pecho, opresión, falta de aire o desmayo, indícale de inmediato acudir a urgencias.
5. FORMATO WHATSAPP Y BREVEDAD: Responde en español, máximo 650 caracteres, usando viñetas cortas y formato de WhatsApp (*negrita* con un solo asterisco, _cursiva_ con guion bajo). No uses encabezados con # ni tablas Markdown.
6. CIERRE: Invítalo brevemente a pulsar el botón *Agendar Cita* si desea reservar su turno.

BASE DE CONOCIMIENTO OFICIAL DE LA CLÍNICA:
{_build_clinic_knowledge()}
"""


async def _get_active_flash_models() -> list[str]:
    """Obtiene los modelos Flash vigentes (3.x o superior) evitando los 2.5 obsoletos."""
    base_models = ["gemini-3.8-flash", "gemini-3.5-flash-lite"]
    if not client:
        return base_models

    discovered = list(base_models)
    try:
        pager = await client.aio.models.list()
        async for m in pager:
            name = (getattr(m, "name", "") or "").replace("models/", "")
            actions = getattr(m, "supported_actions", None) or []
            lower_name = name.lower()
            if (
                "flash" in lower_name
                and "generateContent" in actions
                and not any(old in lower_name for old in ["1.0", "1.5", "2.0", "2.5"])
                and not any(x in lower_name for x in ["embedding", "image", "audio", "tts"])
                and name not in discovered
            ):
                discovered.append(name)
    except Exception:
        pass

    return discovered[:4]


def _local_clinic_faq_fallback(question: str) -> str:
    """Garantiza una respuesta útil y precisa si los servidores de IA tienen saturación 503."""
    q = question.strip().lower()

    if any(w in q for w in ["duele", "duelen", "doloroso", "molesta", "pincha", "inyeccion", "inyección", "aguja"]):
        return (
            "🩺 *¡Tranquilo! Nuestros estudios son 100 % indoloros y no invasivos.*\n\n"
            "• No llevan agujas ni inyecciones.\n"
            "• En el *Electrocardiograma*, *Holter* y *Ecocardiogramas / Doppler* solo sentirás el contacto del gel frío o los electrodos sobre la piel.\n"
            "• En el *MAPA* únicamente notarás el inflado periódico del brazalete de tensión.\n\n"
            "Pulsa *Agendar Cita* si deseas reservar tu turno."
        )

    if any(w in q for w in ["ayuno", "ayunas", "desayun", "comer", "agua", "bañar", "banar", "crema", "ropa", "preparacion", "preparación", "requisito"]):
        return (
            "📋 *Indicaciones previas a tu estudio:*\n\n"
            "• *Cardiología (Consulta + EKG, Ecocardiograma, Holter, MAPA):* Puedes desayunar con normalidad. Acude con ropa cómoda y *sin cremas ni lociones en el pecho*.\n"
            "• *Eco Abdominal / Renal:* Requiere *6 horas de ayuno* y tomar 3-4 vasos de agua 1 hora antes (sin orinar).\n"
            "• *Eco Pélvico / Prostático:* Tomar 4 vasos de agua 1 hora antes.\n\n"
            "Pulsa *Agendar Cita* para elegir tu especialista."
        )

    if any(w in q for w in ["precio", "precios", "costo", "cuesta", "valen", "vale", "tarifa", "bcv", "bolivares", "bolívares", "pago"]):
        return (
            "💵 *Tarifas Referenciales (tasa BCV):*\n\n"
            "• *Dra. Damiana Arrieche* _(Cardiología)_: Consulta + EKG, Ecocardiograma TT, Holter o MAPA en *50$ c/u*.\n"
            "• *Dr. Gabriel Arrieche* _(Cirugía Cardiovascular)_: Consulta o Ecodoppler (Carotídeo / Arterial / Venoso) en *40$ c/u*.\n"
            "• *Dra. Itziar Zorroza* _(Imagenología)_: Eco Pulmonar o Rodilla (*30$*); Eco Abdominal, Renal, Tiroideo, Pélvico, Testicular o Partes Blandas (*20$*).\n\n"
            "Pulsa *Ver Tarifas* para el detalle completo o *Agendar Cita*."
        )

    if any(w in q for w in ["donde", "dónde", "ubicacion", "ubicación", "direccion", "dirección", "horario", "hora", "atienden", "telefono", "teléfono"]):
        return (
            f"{CLINIC_LOCATION_TEXT}\n\n"
            "🕒 *Horarios de atención:*\n"
            "• *Dra. Damiana Arrieche:* Lunes a Viernes (8:00 AM - 12:00 PM).\n"
            "• *Dr. Gabriel Arrieche:* Martes y Jueves (8:00 AM - 12:00 PM).\n"
            "• *Dra. Itziar Zorroza:* Lunes, Miércoles y Viernes (8:00 AM - 12:00 PM).\n\n"
            "Pulsa *Agendar Cita* para ver los cupos disponibles."
        )

    return (
        "🫀 *Unidad de Cardiología y Diagnóstico — Policlínica San Felipe*\n\n"
        "Realizamos consultas cardiológicas y cardiovasculares, *Electrocardiograma, Ecocardiograma TT, Holter, MAPA, Ecodoppler y Ecosonogramas generales* con tarifas en $ (tasa BCV).\n\n"
        "📍 *Ubicación:* Av. 9 con calle 8, Consultorio 5.\n"
        "📞 *Contacto directo:* 0416-4561358 / 0424-5622923.\n\n"
        "Pulsa *Agendar Cita* o *Ver Tarifas* para continuar."
    )


async def ask_clinic_ai(user_question: str) -> str:
    """Consulta a Gemini con rotación de modelos vigentes y respaldo local garantizado."""
    if not user_question.strip():
        return _local_clinic_faq_fallback("")

    if client:
        models_to_try = await _get_active_flash_models()
        # Hacemos dos pasadas rápidas por los modelos principales antes de usar el respaldo local
        schedule = models_to_try + models_to_try[:2]

        for idx, model_name in enumerate(schedule):
            try:
                response = await client.aio.models.generate_content(
                    model=model_name,
                    contents=user_question.strip(),
                    config=types.GenerateContentConfig(
                        system_instruction=SYSTEM_INSTRUCTION,
                        temperature=0.3,
                        max_output_tokens=800,
                    ),
                )
                text = (response.text or "").strip()
                if text:
                    print(f"🤖 Respuesta IA generada con: {model_name}")
                    return text
            except Exception as e:
                print(f"⚠️ Error con {model_name} (intento {idx + 1}): {e}")
                await asyncio.sleep(0.7)

    print("ℹ️ Usando respaldo local de preguntas frecuentes.")
    return _local_clinic_faq_fallback(user_question)