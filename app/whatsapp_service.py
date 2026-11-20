import os
import httpx
from dotenv import load_dotenv

load_dotenv()

WHATSAPP_TOKEN = os.getenv("WHATSAPP_TOKEN")
PHONE_NUMBER_ID = os.getenv("PHONE_NUMBER_ID")
GRAPH_URL = f"https://graph.facebook.com/v21.0/{PHONE_NUMBER_ID}/messages"


def _headers() -> dict:
    return {
        "Authorization": f"Bearer {WHATSAPP_TOKEN}",
        "Content-Type": "application/json",
    }


async def _post_whatsapp(payload: dict):
    async with httpx.AsyncClient(timeout=15.0) as client:
        response = await client.post(GRAPH_URL, headers=_headers(), json=payload)
        if response.status_code >= 400:
            print(f"❌ Error WhatsApp API ({response.status_code}): {response.text}")
        return response


async def mark_as_read(message_id: str):
    payload = {
        "messaging_product": "whatsapp",
        "status": "read",
        "message_id": message_id,
    }
    await _post_whatsapp(payload)


async def send_text(to: str, text: str):
    payload = {
        "messaging_product": "whatsapp",
        "to": to,
        "type": "text",
        "text": {"body": text},
    }
    await _post_whatsapp(payload)


async def send_buttons(to: str, body_text: str, buttons: list[dict]):
    """
    buttons: lista de hasta 3 dicts con formato [{"id": "btn_1", "title": "Texto"}]
    Nota: Meta exige título <= 20 caracteres.
    """
    formatted_buttons = [
        {
            "type": "reply",
            "reply": {
                "id": btn["id"],
                "title": btn["title"][:20],
            },
        }
        for btn in buttons[:3]
    ]

    payload = {
        "messaging_product": "whatsapp",
        "to": to,
        "type": "interactive",
        "interactive": {
            "type": "button",
            "body": {"text": body_text},
            "action": {"buttons": formatted_buttons},
        },
    }
    await _post_whatsapp(payload)


async def send_list(to: str, body_text: str, button_label: str, section_title: str, rows: list[dict]):
    """
    rows: lista de hasta 10 dicts [{"id": "opt_1", "title": "Título", "description": "Detalle"}]
    Nota: Meta exige title <= 24 chars y description <= 72 chars.
    """
    formatted_rows = []
    for r in rows[:10]:
        item = {
            "id": r["id"],
            "title": r["title"][:24],
        }
        if r.get("description"):
            item["description"] = r["description"][:72]
        formatted_rows.append(item)

    payload = {
        "messaging_product": "whatsapp",
        "to": to,
        "type": "interactive",
        "interactive": {
            "type": "list",
            "body": {"text": body_text},
            "action": {
                "button": button_label[:20],
                "sections": [
                    {
                        "title": section_title[:24],
                        "rows": formatted_rows,
                    }
                ],
            },
        },
    }
    await _post_whatsapp(payload)