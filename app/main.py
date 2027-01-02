import os
import asyncio
from collections import deque
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request, Query, HTTPException, BackgroundTasks
from fastapi.responses import PlainTextResponse, JSONResponse
from sqlalchemy import text
from dotenv import load_dotenv

from app.database import Base, engine, SessionLocal
from app.models import Doctor, WaitlistEntry  # noqa: F401
from app.clinic_catalog import DOCTORS_CATALOG
from app.whatsapp_service import mark_as_read
from app.bot_engine import handle_incoming_message
from app.reminder_service import run_appointment_lifecycle_jobs
from app.waitlist_service import scan_active_waitlist_and_notify
from app.bcv_service import get_bcv_usd_rate
from fastapi.responses import HTMLResponse



load_dotenv()

Base.metadata.create_all(bind=engine)

VERIFY_TOKEN = os.getenv("VERIFY_TOKEN")
TEST_CALENDAR_ID = os.getenv("TEST_CALENDAR_ID")
PROCESSED_MESSAGES = deque(maxlen=500)


def ensure_db_schema():
    """Asegura que todas las tablas y columnas nuevas existan en PostgreSQL sin borrar datos."""
    statements = [
        "ALTER TABLE public.patients ADD COLUMN IF NOT EXISTS secondary_phone VARCHAR(60)",
        "ALTER TABLE public.patients ADD COLUMN IF NOT EXISTS address TEXT",
        "ALTER TABLE public.appointments ADD COLUMN IF NOT EXISTS patient_confirmed BOOLEAN DEFAULT FALSE",
        "ALTER TABLE public.appointments ADD COLUMN IF NOT EXISTS reminder_10d_sent_at TIMESTAMPTZ",
        "ALTER TABLE public.appointments ADD COLUMN IF NOT EXISTS reminder_5d_sent_at TIMESTAMPTZ",
        "ALTER TABLE public.appointments ADD COLUMN IF NOT EXISTS reminder_1d_sent_at TIMESTAMPTZ",
        "ALTER TABLE public.appointments ADD COLUMN IF NOT EXISTS reminder_1d_type VARCHAR(20)",
        "ALTER TABLE public.appointments ADD COLUMN IF NOT EXISTS confirmed_10d_at TIMESTAMPTZ",
        "ALTER TABLE public.appointments ADD COLUMN IF NOT EXISTS confirmed_5d_at TIMESTAMPTZ",
        "ALTER TABLE public.appointments ADD COLUMN IF NOT EXISTS confirmed_1d_at TIMESTAMPTZ",
        "ALTER TABLE public.appointments ADD COLUMN IF NOT EXISTS cancelled_at TIMESTAMPTZ",
        "ALTER TABLE public.appointments ADD COLUMN IF NOT EXISTS cancellation_reason VARCHAR(50)",
        """
        CREATE TABLE IF NOT EXISTS public.waitlist_entries (
            id SERIAL PRIMARY KEY,
            doctor_id INTEGER NOT NULL REFERENCES public.doctors(id),
            phone_number VARCHAR(30) NOT NULL,
            patient_name VARCHAR(120) NOT NULL,
            service_label VARCHAR(200),
            duration_minutes INTEGER NOT NULL DEFAULT 30,
            target_start_date DATE NOT NULL,
            target_end_date DATE NOT NULL,
            status VARCHAR(20) NOT NULL DEFAULT 'ACTIVE',
            last_notified_at TIMESTAMPTZ,
            last_notified_date DATE,
            notifications_sent INTEGER NOT NULL DEFAULT 0,
            created_at TIMESTAMPTZ DEFAULT NOW()
        )
        """,
        "CREATE INDEX IF NOT EXISTS ix_waitlist_doctor_status ON public.waitlist_entries (doctor_id, status)",
        "CREATE INDEX IF NOT EXISTS ix_waitlist_phone ON public.waitlist_entries (phone_number)",
    ]
    db = SessionLocal()
    try:
        for stmt in statements:
            db.execute(text(stmt))
        db.commit()
        try:
            db.execute(text("ALTER TABLE public.waitlist_entries ENABLE ROW LEVEL SECURITY"))
            db.commit()
        except Exception:
            db.rollback()
        print("✅ Esquema de tablas verificado en PostgreSQL")
    except Exception as e:
        db.rollback()
        print(f"⚠️ Error verificando columnas en PostgreSQL: {e}")
    finally:
        db.close()


def sync_doctors_catalog():
    db = SessionLocal()
    try:
        existing = db.query(Doctor).order_by(Doctor.id).all()
        if not existing:
            doctors = [
                Doctor(
                    full_name=doc["full_name"],
                    specialty_note=doc["short_desc"],
                    google_calendar_id=TEST_CALENDAR_ID,
                    slot_duration_minutes=doc["slot_duration_minutes"],
                    working_hours=doc["working_hours"],
                )
                for doc in DOCTORS_CATALOG
            ]
            db.add_all(doctors)
            db.commit()
            print("✅ Catálogo de 3 especialistas creado en PostgreSQL")
        else:
            for idx, doc_cfg in enumerate(DOCTORS_CATALOG):
                if idx < len(existing):
                    existing[idx].full_name = doc_cfg["full_name"]
                    existing[idx].specialty_note = doc_cfg["short_desc"]
                    existing[idx].working_hours = doc_cfg["working_hours"]
                    existing[idx].slot_duration_minutes = doc_cfg["slot_duration_minutes"]
            db.commit()
            print("✅ Catálogo de especialistas sincronizado en PostgreSQL")
    finally:
        db.close()


async def reminder_scheduler_loop():
    """Revisa cada 10 minutos recordatorios (10d/5d/1d), cancelaciones automáticas y lista de espera."""
    await asyncio.sleep(10)
    while True:
        db = SessionLocal()
        try:
            await run_appointment_lifecycle_jobs(db)
            await scan_active_waitlist_and_notify(db)
        except Exception as e:
            print(f"⚠️ Error en ciclo de recordatorios/espera: {e}")
        finally:
            db.close()
        await asyncio.sleep(600)


@asynccontextmanager
async def lifespan(app: FastAPI):
    ensure_db_schema()
    sync_doctors_catalog()
    await get_bcv_usd_rate()
    task = asyncio.create_task(reminder_scheduler_loop())
    yield
    task.cancel()


app = FastAPI(title="CardioBot API", lifespan=lifespan)


async def process_whatsapp_event(message_id: str, sender: str, text_body: str, action_id: str | None):
    db = SessionLocal()
    try:
        await mark_as_read(message_id)
        await handle_incoming_message(db, sender, text_body, action_id)
    except Exception as e:
        print(f"❌ Error procesando mensaje de {sender}: {e}")
    finally:
        db.close()


@app.api_route("/", methods=["GET", "HEAD"])
async def root():
    return {"status": "ok", "service": "CardioBot"}


@app.api_route("/health", methods=["GET", "HEAD"])
async def health_check():
    """Endpoint ligero para cron-job.org: mantiene despiertos Render y Supabase."""
    db = SessionLocal()
    try:
        db.execute(text("SELECT 1"))
        return {"status": "ok", "db": "connected"}
    except Exception as e:
        return JSONResponse(status_code=500, content={"status": "error", "detail": str(e)})
    finally:
        db.close()


@app.get("/test-reminders")
async def trigger_reminders_now():
    """Endpoint manual para ejecutar al instante la revisión de 10d/5d/1d, auto-cancelación y lista de espera."""
    db = SessionLocal()
    try:
        stats = await run_appointment_lifecycle_jobs(db)
        waitlist_stats = await scan_active_waitlist_and_notify(db)
        return {"status": "ok", **stats, "waitlist": waitlist_stats}
    finally:
        db.close()


@app.get("/webhook")
async def verify_webhook(
    hub_mode: str = Query(None, alias="hub.mode"),
    hub_verify_token: str = Query(None, alias="hub.verify_token"),
    hub_challenge: str = Query(None, alias="hub.challenge"),
):
    if hub_mode == "subscribe" and hub_verify_token == VERIFY_TOKEN:
        return PlainTextResponse(content=hub_challenge, status_code=200)
    raise HTTPException(status_code=403, detail="Token de verificación inválido")


@app.post("/webhook")
async def receive_message(request: Request, background_tasks: BackgroundTasks):
    body = await request.json()
    try:
        value = body["entry"][0]["changes"][0]["value"]
        if "messages" in value:
            message = value["messages"][0]
            msg_id = message["id"]

            if msg_id in PROCESSED_MESSAGES:
                return {"status": "duplicate_ignored"}
            PROCESSED_MESSAGES.append(msg_id)

            sender = message["from"]
            msg_type = message["type"]
            text_body = ""
            action_id = None

            if msg_type == "text":
                text_body = message["text"]["body"]
            elif msg_type == "interactive":
                interactive = message["interactive"]
                inter_type = interactive["type"]
                if inter_type == "button_reply":
                    action_id = interactive["button_reply"]["id"]
                    text_body = interactive["button_reply"]["title"]
                elif inter_type == "list_reply":
                    action_id = interactive["list_reply"]["id"]
                    text_body = interactive["list_reply"]["title"]
            elif msg_type == "button":
                # Respuesta a botones rápidos de plantillas aprobadas en Meta
                btn = message.get("button", {})
                action_id = btn.get("payload") or btn.get("text")
                text_body = btn.get("text") or btn.get("payload") or ""
            else:
                text_body = f"[{msg_type}]"

            print(f"📩 {sender} -> text='{text_body}' | action_id='{action_id}'")
            background_tasks.add_task(process_whatsapp_event, msg_id, sender, text_body, action_id)

    except (KeyError, IndexError):
        pass


    return {"status": "ok"}

@app.get("/privacidad", response_class=HTMLResponse)
async def privacy_policy():
  return """
    <!DOCTYPE html>
    <html lang="es">
    <head>
        <meta charset="UTF-8">
        <meta name="viewport" content="width=device-width, initial-scale=1.0">
        <title>Política de Privacidad — Consultorio de Cardiología</title>
    </head>
    <body style="font-family: Arial, sans-serif; max-width: 720px; margin: 40px auto; padding: 0 20px; line-height: 1.6; color: #222;">
        <h1>Política de Privacidad</h1>
        <p><strong>Consultorio de Cardiología y Diagnóstico — Policlínica San Felipe (Consultorio 5)</strong></p>
        <p>Los datos personales suministrados a través de nuestro canal oficial de WhatsApp (nombre, cédula, teléfono, domicilio y motivo de consulta) se utilizan exclusivamente para gestionar el agendamiento, confirmación, recordatorios y listas de espera de citas médicas y estudios diagnósticos.</p>
        <p>No vendemos ni compartimos tu información con terceros ajenos a la atención médica del consultorio.</p>
        <p>Si deseas actualizar o solicitar la eliminación de tus datos, puedes escribir directamente a nuestro WhatsApp oficial o acudir al Consultorio 5 (Av. 9 con calle 8, San Felipe, Yaracuy).</p>
    </body>
    </html>
    """