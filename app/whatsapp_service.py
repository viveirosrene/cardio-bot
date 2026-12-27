import os
import httpx
from dotenv import load_dotenv

load_dotenv()

WHATSAPP_TOKEN = os.getenv("WHATSAPP_TOKEN")
PHONE_NUMBER_ID = os.getenv("PHONE_NUMBER_ID")
GRAPH_URL = f"https://graph.facebook.com/v21.0/{PHONE_NUMBER_ID}/messages"
MEDIA_URL = f"https://graph.facebook.com/v21.0/{PHONE_NUMBER_ID}/media"


def _headers() -> dict:
    return {
        "Authorization": f"Bearer {WHATSAPP_TOKEN}",
        "Content-Type": "application/json",
    }


async def _post_whatsapp(payload: dict):
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            response = await client.post(GRAPH_URL, headers=_headers(), json=payload)
            if response.status_code >= 400:
                print(f"❌ Error WhatsApp API ({response.status_code}): {response.text}")
            return response
    except httpx.HTTPError as e:
        print(f"❌ Error de red con WhatsApp API: {e}")
        return None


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
    return await _post_whatsapp(payload)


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
    return await _post_whatsapp(payload)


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
    return await _post_whatsapp(payload)


async def send_template(
    to: str,
    template_name: str,
    body_params: list[str],
    button_payloads: list[str] | None = None,
    language_code: str = "es",
):
    """
    Envía una plantilla de Utilidad aprobada en Meta (obligatoria fuera de la ventana de 24h).
    - body_params: valores para {{1}}, {{2}}, {{3}}, {{4}}, ...
    - button_payloads: payloads opcionales para botones QUICK_REPLY en orden (0, 1, ...)
    """
    components = []
    if body_params:
        components.append(
            {
                "type": "body",
                "parameters": [
                    {"type": "text", "text": " ".join(str(p).split())}
                    for p in body_params
                ],
            }
        )

    if button_payloads:
        for idx, payload_val in enumerate(button_payloads):
            components.append(
                {
                    "type": "button",
                    "sub_type": "quick_reply",
                    "index": str(idx),
                    "parameters": [
                        {"type": "payload", "payload": str(payload_val)}
                    ],
                }
            )

    payload = {
        "messaging_product": "whatsapp",
        "to": to,
        "type": "template",
        "template": {
            "name": template_name,
            "language": {"code": language_code},
            "components": components,
        },
    }
    return await _post_whatsapp(payload)


async def send_document(to: str, file_bytes: bytes, filename: str, mime_type: str, caption: str = ""):
    """Sube un archivo en memoria (PDF o XLSX) a Meta y lo envía como documento por WhatsApp."""
    auth_header = {"Authorization": f"Bearer {WHATSAPP_TOKEN}"}
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            upload_resp = await client.post(
                MEDIA_URL,
                headers=auth_header,
                data={"messaging_product": "whatsapp", "type": mime_type},
                files={"file": (filename, file_bytes, mime_type)},
            )
            if upload_resp.status_code >= 400:
                print(f"❌ Error subiendo archivo a Meta ({upload_resp.status_code}): {upload_resp.text}")
                return None

            media_id = upload_resp.json().get("id")
            if not media_id:
                return None

            payload = {
                "messaging_product": "whatsapp",
                "to": to,
                "type": "document",
                "document": {
                    "id": media_id,
                    "filename": filename,
                    "caption": caption,
                },
            }
            return await _post_whatsapp(payload)
    except httpx.HTTPError as e:
        print(f"❌ Error de red subiendo archivo a Meta: {e}")
        return None