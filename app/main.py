import os
import asyncio
from collections import deque
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request, Query, HTTPException, BackgroundTasks
from fastapi.responses import PlainTextResponse
from dotenv import load_dotenv

from app.database import Base, engine, SessionLocal
from app.models import Doctor
from app.clinic_catalog import DOCTORS_CATALOG
from app.whatsapp_service import mark_as_read
from app.bot_engine import handle_incoming_message
from app.reminder_service import send_48h_appointment_reminders
from app.bcv_service import get_bcv_usd_rate

load_dotenv()

Base.metadata.create_all(bind=engine)

VERIFY_TOKEN = os.getenv("VERIFY_TOKEN")
TEST_CALENDAR_ID = os.getenv("TEST_CALENDAR_ID")
PROCESSED_MESSAGES = deque(maxlen=500)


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
    """Revisa cada 30 minutos las citas a 48 horas para enviar recordatorios de validación."""
    await asyncio.sleep(10)
    while True:
        db = SessionLocal()
        try:
            await send_48h_appointment_reminders(db)
        except Exception as e:
            print(f"⚠️ Error en ciclo de recordatorios: {e}")
        finally:
            db.close()
        await asyncio.sleep(1800)


@asynccontextmanager
async def lifespan(app: FastAPI):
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


@app.get("/test-reminders")
async def trigger_reminders_now():
    """Endpoint manual para probar el envío de recordatorios 48h al instante."""
    db = SessionLocal()
    try:
        count = await send_48h_appointment_reminders(db)
        return {"status": "ok", "reminders_sent": count}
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
            else:
                text_body = f"[{msg_type}]"

            print(f"📩 {sender} -> text='{text_body}' | action_id='{action_id}'")
            background_tasks.add_task(process_whatsapp_event, msg_id, sender, text_body, action_id)

    except (KeyError, IndexError):
        pass

    return {"status": "ok"}