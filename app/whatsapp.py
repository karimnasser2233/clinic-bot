"""WhatsApp Cloud API (official Meta API).

* Inbound: webhook verification handshake + message parsing.
* Outbound: messages are queued in the Outbox table first, then a
  worker sends them via the Graph API. A crash never loses a reply
  and sending never blocks the webhook.
* Only the official Cloud API is used — no unofficial libraries,
  so a clinic's number is never at ban risk.
"""
from . import config, http
from .db import SessionLocal
from .models import Outbox

GRAPH_URL = "https://graph.facebook.com/v21.0"


def queue_message(session, *, clinic_id: int, wa_id: str, text: str) -> Outbox:
    row = Outbox(clinic_id=clinic_id, wa_id=wa_id, text=text)
    session.add(row)
    session.commit()
    return row


def send_via_cloud_api(*, wa_id: str, text: str) -> dict:
    """One send attempt. Raises on failure (caller marks failed)."""
    if not config.WHATSAPP_ACCESS_TOKEN or not config.WHATSAPP_PHONE_NUMBER_ID:
        raise RuntimeError("WHATSAPP_ACCESS_TOKEN / WHATSAPP_PHONE_NUMBER_ID not set")
    url = f"{GRAPH_URL}/{config.WHATSAPP_PHONE_NUMBER_ID}/messages"
    headers = {
        "Authorization": f"Bearer {config.WHATSAPP_ACCESS_TOKEN}",
        "Content-Type": "application/json",
    }
    payload = {
        "messaging_product": "whatsapp",
        "to": wa_id,
        "type": "text",
        "text": {"body": text},
    }
    with http.client() as client:
        resp = client.post(url, json=payload, headers=headers, timeout=30)
    resp.raise_for_status()
    return resp.json()


def flush_outbox(limit: int = 20) -> dict:
    """Send pending queued messages. Returns counts. Safe to call often."""
    session = SessionLocal()
    sent, failed, skipped = 0, 0, 0
    try:
        pending = (session.query(Outbox)
                   .filter(Outbox.status == "pending")
                   .order_by(Outbox.id).limit(limit).all())
        for row in pending:
            row.attempts += 1
            try:
                send_via_cloud_api(wa_id=row.wa_id, text=row.text)
                row.status = "sent"
                sent += 1
            except Exception as exc:  # noqa: BLE001 - record and continue
                row.last_error = str(exc)[:500]
                row.status = "failed" if row.attempts >= 3 else "pending"
                failed += 1
            session.commit()
        return {"sent": sent, "failed": failed, "skipped": skipped}
    finally:
        session.close()


def parse_incoming(payload: dict) -> list[dict]:
    """Extract {wa_id, text, message_id} from a Cloud API webhook body."""
    out = []
    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            value = change.get("value", {})
            for msg in value.get("messages", []):
                if msg.get("type") != "text":
                    continue
                out.append({
                    "wa_id": msg.get("from", ""),
                    "text": msg.get("text", {}).get("body", ""),
                    "message_id": msg.get("id", ""),
                })
    return out
