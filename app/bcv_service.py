import re
from datetime import datetime
from zoneinfo import ZoneInfo
import httpx

TZ = ZoneInfo("America/Caracas")

_cached_date: str | None = None
_cached_rate: float | None = None


def format_bs(amount: float) -> str:
    """Formatea un número en estilo venezolano (ej. 45,82 Bs.)."""
    return f"{amount:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


async def get_bcv_usd_rate() -> float | None:
    """
    Obtiene y cachea diariamente la tasa oficial del dólar BCV.
    Renueva automáticamente cuando cambia la fecha en hora de Caracas.
    """
    global _cached_date, _cached_rate
    today_str = datetime.now(TZ).date().isoformat()

    if _cached_date == today_str and _cached_rate is not None:
        return _cached_rate

    rate = await _fetch_from_dolarapi()
    if rate is None:
        rate = await _fetch_from_bcv_web()

    if rate and rate > 0:
        _cached_date = today_str
        _cached_rate = round(rate, 2)
        print(f"💵 Tasa BCV actualizada ({today_str}): {format_bs(_cached_rate)} Bs./USD")
        return _cached_rate

    return _cached_rate


async def _fetch_from_dolarapi() -> float | None:
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            resp = await client.get("https://ve.dolarapi.com/v1/dolares/oficial")
            if resp.status_code == 200:
                data = resp.json()
                val = data.get("promedio") or data.get("venta")
                if val:
                    return float(val)
    except Exception as e:
        print(f"⚠️ Error consultando DolarAPI BCV: {e}")
    return None


async def _fetch_from_bcv_web() -> float | None:
    try:
        async with httpx.AsyncClient(timeout=10.0, verify=False) as client:
            resp = await client.get("https://www.bcv.org.ve/")
            if resp.status_code == 200:
                match = re.search(
                    r'id="dolar".*?<strong>\s*([0-9.,]+)\s*</strong>',
                    resp.text,
                    re.DOTALL | re.IGNORECASE,
                )
                if match:
                    raw = match.group(1).strip().replace(".", "").replace(",", ".")
                    return float(raw)
    except Exception as e:
        print(f"⚠️ Error consultando web oficial BCV: {e}")
    return None