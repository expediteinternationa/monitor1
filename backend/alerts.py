import asyncio
import logging
import os
import smtplib
import ssl
import uuid
from datetime import datetime, timezone, timedelta
from email.message import EmailMessage

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from database import db

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/alerts")

DEFAULTS = {"enabled": True, "recipients": [], "notify_stopped": True, "notify_cpu": True,
            "notify_recovery": True, "cpu_threshold": 80.0, "cpu_minutes": 5}


class AlertSettings(BaseModel):
    enabled: bool = True
    recipients: list[str] = Field(default_factory=list)
    notify_stopped: bool = True
    notify_cpu: bool = True
    notify_recovery: bool = True
    cpu_threshold: float = Field(80.0, ge=1, le=1000)
    cpu_minutes: int = Field(5, ge=1, le=120)


def smtp_configured() -> bool:
    return all(os.environ.get(k) for k in ("SMTP_HOST", "SMTP_PORT", "SMTP_USER", "SMTP_PASSWORD"))


async def get_settings() -> dict:
    doc = await db.settings.find_one({"id": "alerts"}, {"_id": 0, "id": 0}) or {}
    return {**DEFAULTS, **doc}


def _send(to: list[str], subject: str, body: str) -> None:
    host, port = os.environ["SMTP_HOST"], int(os.environ["SMTP_PORT"])
    user, pwd = os.environ["SMTP_USER"], os.environ["SMTP_PASSWORD"]
    msg = EmailMessage()
    msg["Subject"], msg["From"], msg["To"] = subject, os.environ.get("SMTP_FROM") or user, ", ".join(to)
    msg.set_content(body)
    ctx = ssl.create_default_context()
    if port == 465:
        with smtplib.SMTP_SSL(host, port, context=ctx, timeout=20) as s:
            s.login(user, pwd)
            s.send_message(msg)
    else:
        with smtplib.SMTP(host, port, timeout=20) as s:
            s.starttls(context=ctx)
            s.login(user, pwd)
            s.send_message(msg)


async def send_email(to: list[str], subject: str, body: str) -> str | None:
    if not smtp_configured():
        return "SMTP is not configured"
    if not to:
        return "No recipients set"
    try:
        await asyncio.to_thread(_send, to, subject, body)
        return None
    except Exception as e:
        logger.error("alert email failed: %s", e)
        return str(e)[:300]


_tasks: set = set()


async def fire(kind: str, c: dict, source_name: str, message: str, cfg: dict) -> None:
    t = asyncio.create_task(_fire(kind, c, source_name, message, cfg))
    _tasks.add(t)
    t.add_done_callback(_tasks.discard)


async def _fire(kind: str, c: dict, source_name: str, message: str, cfg: dict) -> None:
    subject = f"[Expedite International] {message}"
    body = (f"{message}\n\nContainer: {c.get('name')}\nImage: {c.get('image')}\nServer: {source_name}\n"
            f"State: {c.get('state')} ({c.get('status')})\nCPU: {c.get('cpu', 0)}%\n"
            f"Time: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')}\n")
    err = await send_email(cfg["recipients"], subject, body)
    await db.alerts.insert_one({"id": uuid.uuid4().hex, "ts": datetime.now(timezone.utc), "type": kind,
                                "container": c.get("name"), "key": c.get("key"), "source": source_name,
                                "message": message, "emailed": err is None, "error": err,
                                "recipients": cfg["recipients"]})


async def set_state(key: str, kind: str, active: bool) -> bool:
    sid = f"{key}:{kind}"
    doc = await db.alert_state.find_one({"id": sid}, {"_id": 0, "active": 1})
    if bool(doc and doc.get("active")) == active:
        return False
    await db.alert_state.update_one({"id": sid}, {"$set": {"active": active, "since": datetime.now(timezone.utc)}}, upsert=True)
    return True


async def evaluate(source: dict, prev: dict, docs: list[dict]) -> None:
    if source.get("kind") == "self":
        return
    cfg = await get_settings()
    if not cfg["enabled"]:
        return
    sname = source["name"]
    current = {d["key"]: d for d in docs}
    for key, p in prev.items():
        if p.get("state") == "running" and key not in current and cfg["notify_stopped"]:
            if await set_state(key, "stopped", True):
                await fire("stopped", {**p, "state": "removed"}, sname, f"{p['name']} was removed on {sname}", cfg)
    since = datetime.now(timezone.utc) - timedelta(minutes=cfg["cpu_minutes"])
    for key, d in current.items():
        running = d.get("state") == "running"
        if cfg["notify_stopped"]:
            was_running = (prev.get(key) or {}).get("state") == "running"
            if not running and was_running and await set_state(key, "stopped", True):
                await fire("stopped", d, sname, f"{d['name']} stopped on {sname} ({d.get('status')})", cfg)
            elif running and await set_state(key, "stopped", False) and cfg["notify_recovery"]:
                await fire("recovered", d, sname, f"{d['name']} is running again on {sname}", cfg)
        if cfg["notify_cpu"] and running:
            rows = await db.container_metrics.find({"key": key, "ts": {"$gte": since}}, {"_id": 0, "cpu": 1, "ts": 1}).sort("ts", 1).to_list(2000)
            span = (rows[-1]["ts"] - rows[0]["ts"]).total_seconds() if len(rows) > 1 else 0
            high = span >= cfg["cpu_minutes"] * 60 * 0.8 and all((r.get("cpu") or 0) > cfg["cpu_threshold"] for r in rows)
            low = (d.get("cpu") or 0) <= cfg["cpu_threshold"]
            if high and await set_state(key, "cpu", True):
                await fire("cpu", d, sname, f"{d['name']} CPU above {cfg['cpu_threshold']:g}% for {cfg['cpu_minutes']} min on {sname}", cfg)
            elif low and await set_state(key, "cpu", False) and cfg["notify_recovery"]:
                await fire("cpu_recovered", d, sname, f"{d['name']} CPU back to normal ({d.get('cpu')}%) on {sname}", cfg)


@router.get("/settings")
async def read_settings():
    return {**await get_settings(), "smtp_configured": smtp_configured()}


@router.put("/settings")
async def write_settings(body: AlertSettings):
    data = body.model_dump()
    data["recipients"] = [r.strip() for r in data["recipients"] if r.strip()]
    bad = [r for r in data["recipients"] if "@" not in r]
    if bad:
        raise HTTPException(400, f"Invalid email: {', '.join(bad)}")
    await db.settings.update_one({"id": "alerts"}, {"$set": data}, upsert=True)
    return {**data, "smtp_configured": smtp_configured()}


@router.post("/test")
async def test_email():
    cfg = await get_settings()
    err = await send_email(cfg["recipients"], "[Expedite International] Test alert",
                           "This is a test alert from your Expedite International dashboard. Email alerts are working.")
    if err:
        raise HTTPException(400, err)
    return {"ok": True, "sent_to": cfg["recipients"]}


@router.get("")
async def list_alerts(limit: int = 100):
    rows = await db.alerts.find({}, {"_id": 0}).sort("ts", -1).to_list(min(limit, 500))
    for r in rows:
        r["ts"] = r["ts"].replace(tzinfo=timezone.utc).isoformat()
    return rows
