import os
import time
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
GEMINI_MODEL_OVERRIDE = os.getenv("GEMINI_MODEL", "").strip()
client = genai.Client(api_key=GEMINI_API_KEY) if GEMINI_API_KEY else None

_CACHED_MODELS: list[str] = []
_MODELS_CACHE_EXPIRES_AT: float = 0.0
_MODELS_CACHE_TTL: float = 21600.0  # 6 horas


def _build_clinic_knowledge() -> str:
    doctors_info = "\n\n".join(doc["full_card"] for doc in DOCTORS_CATALOG)
    return (
        f"{CLINIC_LOCATION_TEXT}\n\n"
        f"ESPECIALISTAS, HORARIOS Y TARIFAS:\n{doctors_info}\n\n"
        f"{PREPARATION_GUIDES_TEXT}"
    )


SYSTEM_INSTRUCTION = f"""
Eres el asistente virtual de atención al paciente del Consultorio de Cardiología y Diagnóstico de la Policlínica San Felipe (San Felipe, Yaracuy, Venezuela).

Tu función es responder preguntas sencillas de los pacientes de manera amable, clara, empática y profesional, basándote ÚNICAMENTE en la información oficial del consultorio proporcionada abajo.

REGLAS ESTRICTAS:
1. FIDELIDAD DE DATOS: Usa solo los médicos, estudios, precios en dólares (tasa BCV), horarios, teléfonos y requisitos que aparecen en la base de conocimiento. Nunca inventes precios, estudios ni horarios. NO contamos con punto de venta.
2. MÉTODOS DE PAGO: La cuenta bancaria exacta se muestra automáticamente al elegir el especialista y estudio en *Agendar Cita*. Nunca inventes ni mezcles números de cuenta: indica que para estudios de Consultorio 5 (Holter, MAPA, Dopplers y ecos de Dra. Itziar Zorroza) se acepta Pago Móvil o Efectivo ($), y para los servicios de la Dra. Damiana Arrieche (incluyendo Ecocardiograma TT y Consulta + Eco TT) o la Consulta del Dr. Gabriel Arrieche se acepta Pago Móvil, Transferencia (incluyendo cuenta en divisas con Dra. Damiana) o Efectivo ($).
3. MODALIDAD DE ATENCIÓN: La Dra. Damiana Arrieche atiende consultas y Ecocardiograma TT por hora programada. La colocación de Holter y MAPA la realiza una enfermera de lunes a jueves a las 7:00 AM por orden de llegada (máximo 3 grabadoras al día entre ambos estudios; llegar 5 minutos antes). El Dr. Gabriel Arrieche y la Dra. Itziar Zorroza atienden únicamente los lunes de 8:30 AM a 12:00 PM por estricto orden de llegada (máximo 10 pacientes por día cada uno); al agendar con ellos el paciente puede indicar si requiere silla de ruedas, camilla o ambulancia.
4. DUDAS PRÁCTICAS DE ASISTENCIA: Si preguntan si los estudios duelen, aclara que son procedimientos no invasivos e indoloros. Si preguntan por ropa cómoda, higiene o llegada previa, responde con cortesía recordando evitar cremas o lociones en el pecho si se hará EKG, Holter o Ecocardiograma.
5. LÍMITE MÉDICO: No realices diagnósticos, no interpretes resultados ni recetes medicamentos. Si el paciente pregunta por síntomas o qué estudio necesita según su malestar, explica brevemente qué evalúa cada estudio del catálogo e invítalo a agendar valoración con el especialista correspondiente.
6. EMERGENCIAS: Si menciona dolor fuerte en el pecho, opresión, falta de aire o desmayo, indícale de inmediato acudir a urgencias.
7. FORMATO WHATSAPP Y BREVEDAD: Responde en español, máximo 650 caracteres, usando viñetas cortas y formato de WhatsApp (*negrita* con un solo asterisco, _cursiva_ con guion bajo). No uses encabezados con # ni tablas Markdown. Nunca uses la palabra "Unidad" para referirte al consultorio.
8. CIERRE: Invítalo brevemente a pulsar el botón *Agendar Cita* si desea reservar su turno.

BASE DE CONOCIMIENTO OFICIAL DEL CONSULTORIO:
{_build_clinic_knowledge()}
"""


async def _fetch_available_flash_models() -> list[str]:
    found = []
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
            and name not in found
        ):
            found.append(name)
    found.sort(key=lambda n: ("preview" in n.lower() or "exp" in n.lower(), n))
    return found


async def _get_active_flash_models() -> list[str]:
    """Obtiene y cachea hasta 2 modelos Flash vigentes para evitar esperas en cada mensaje."""
    global _CACHED_MODELS, _MODELS_CACHE_EXPIRES_AT

    if not client:
        return []

    now = time.monotonic()
    if _CACHED_MODELS and now < _MODELS_CACHE_EXPIRES_AT:
        return _CACHED_MODELS

    models: list[str] = [GEMINI_MODEL_OVERRIDE] if GEMINI_MODEL_OVERRIDE else []
    try:
        discovered = await asyncio.wait_for(_fetch_available_flash_models(), timeout=4.0)
        for name in discovered:
            if name not in models:
                models.append(name)
    except Exception as e:
        print(f"⚠️ No se pudo listar modelos Gemini a tiempo: {e}")

    models = models[:2]
    if models:
        _CACHED_MODELS = models
        _MODELS_CACHE_EXPIRES_AT = now + _MODELS_CACHE_TTL
    return models


def _local_clinic_faq_fallback(question: str) -> str:
    """Garantiza una respuesta útil y precisa si los servidores de IA tardan o fallan."""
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
            "• *Holter y MAPA (Lun-Jue 7:00 AM, llegar 5 min antes):* Venir recién bañado, camisa ancha, sostén sin metales y sin cremas en el pecho (hombres para Holter: pecho afeitado).\n"
            "• *Cardiología (Consulta + EKG, Ecocardiograma):* Puedes desayunar con normalidad y acudir con ropa cómoda.\n"
            "• *Eco Abdominal:* Mínimo 3 horas de ayuno si posees vesícula biliar.\n"
            "• *Eco Renal:* Tomar abundante agua antes del estudio.\n\n"
            "Pulsa *Agendar Cita* para elegir tu especialista."
        )

    if any(w in q for w in ["precio", "precios", "costo", "cuesta", "valen", "vale", "tarifa", "bcv", "bolivares", "bolívares", "pago", "punto", "transferencia", "movil", "móvil"]):
        return (
            "💵 *Tarifas Referenciales (tasa BCV — No contamos con punto de venta):*\n\n"
            "• *Dra. Damiana Arrieche* _(Cardiología)_: Consulta + EKG, Ecocardiograma TT, Holter o MAPA en *50$ c/u* (Consulta + Eco TT: *100$*).\n"
            "• *Dr. Gabriel Arrieche* _(Cirugía Cardiovascular)_: Consulta o Ecodoppler (Carotídeo / Arterial / Venoso) en *40$ c/u*.\n"
            "• *Dra. Itziar Zorroza* _(Imagenología)_: Eco Pulmonar o Rodilla (*30$*); Eco Abdominal, Renal, Tiroideo, Pélvico, Testicular o Partes Blandas (*20$*).\n\n"
            "Los datos bancarios exactos te aparecerán automáticamente al pulsar *Agendar Cita* según tu estudio."
        )

    if any(w in q for w in ["donde", "dónde", "ubicacion", "ubicación", "direccion", "dirección", "horario", "hora", "atienden", "telefono", "teléfono"]):
        return (
            f"{CLINIC_LOCATION_TEXT}\n\n"
            "🕒 *Horarios de atención:*\n"
            "• *Dra. Damiana Arrieche:* Lun 3:00 PM - 7:00 PM | Mar y Jue 9:00 AM - 1:00 PM | Mié 9:00 AM - 12:00 PM y 3:00 PM - 5:00 PM.\n"
            "• *Holter y MAPA:* Lunes a Jueves 7:00 AM _(orden de llegada, máx. 3/día — llegar 5 min antes)_.\n"
            "• *Dr. Gabriel Arrieche y Dra. Itziar Zorroza:* Lunes de 8:30 AM a 12:00 PM _(orden de llegada)_.\n\n"
            "Pulsa *Agendar Cita* para ver los cupos disponibles."
        )

    return (
        "🫀 *Consultorio de Cardiología y Diagnóstico — Policlínica San Felipe*\n\n"
        "Realizamos consultas cardiológicas y cardiovasculares, *Electrocardiograma, Ecocardiograma TT, Holter, MAPA, Ecodoppler y Ecosonogramas generales* con tarifas en $ (tasa BCV).\n\n"
        "📍 *Ubicación:* Av. 9 con calle 8, Consultorio 5.\n"
        "📞 *Contacto directo:* 0416-4561358 / 0424-5622923.\n\n"
        "Pulsa *Agendar Cita* o *Ver Tarifas* para continuar."
    )


async def ask_clinic_ai(user_question: str) -> str:
    """Consulta rápida a Gemini con caché de modelos, timeout corto y respaldo local garantizado."""
    if not user_question.strip():
        return _local_clinic_faq_fallback("")

    if client:
        models_to_try = await _get_active_flash_models()

        for idx, model_name in enumerate(models_to_try):
            try:
                response = await asyncio.wait_for(
                    client.aio.models.generate_content(
                        model=model_name,
                        contents=user_question.strip(),
                        config=types.GenerateContentConfig(
                            system_instruction=SYSTEM_INSTRUCTION,
                            temperature=0.3,
                            max_output_tokens=600,
                        ),
                    ),
                    timeout=6.0,
                )
                text = (response.text or "").strip()
                if text:
                    print(f"🤖 Respuesta IA generada con: {model_name}")
                    return text
            except Exception as e:
                print(f"⚠️ Error/timeout con {model_name} (intento {idx + 1}): {e}")
                if idx + 1 < len(models_to_try):
                    await asyncio.sleep(0.3)

    print("ℹ️ Usando respaldo local de preguntas frecuentes.")
    return _local_clinic_faq_fallback(user_question)