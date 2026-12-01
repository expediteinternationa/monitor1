import asyncio
import os
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Header, Query
from pydantic import BaseModel

from database import db
from docker_utils import docker_action, docker_logs

router = APIRouter(prefix="/api")
AGENT_TOKEN = os.environ["AGENT_TOKEN"]
ACTIONS = {"start", "stop", "restart"}


class Action(BaseModel):
    action: str


async def resolve(key: str) -> tuple[dict, dict]:
    c = await db.containers.find_one({"key": key}, {"_id": 0})
    if not c:
        raise HTTPException(404, "Container not found")
    src = await db.sources.find_one({"id": c["source_id"]}, {"_id": 0})
    if not src:
        raise HTTPException(404, "Server not found")
    if src["kind"] == "self":
        raise HTTPException(400, "The dashboard cannot control its own container")
    return c, src


async def run_agent_command(src: dict, c: dict, action: str, tail: int = 0, wait: int = 45) -> dict:
    cmd = {"id": uuid.uuid4().hex, "source_id": src["id"], "container_id": c["id"], "container": c["name"],
           "action": action, "tail": tail, "status": "pending", "created_at": datetime.now(timezone.utc)}
    await db.commands.insert_one(cmd)
    for _ in range(wait * 2):
        await asyncio.sleep(0.5)
        d = await db.commands.find_one({"id": cmd["id"]}, {"_id": 0})
        if d["status"] in ("done", "error"):
            if d["status"] == "error":
                raise HTTPException(502, d.get("output") or "Agent reported an error")
            return d
    await db.commands.update_one({"id": cmd["id"], "status": "pending"}, {"$set": {"status": "expired"}})
    raise HTTPException(504, "The agent did not answer. Make sure the latest agent script is running on this server.")


async def log_action(c: dict, src: dict, action: str, ok: bool, error: str | None = None):
    await db.actions.insert_one({"id": uuid.uuid4().hex, "ts": datetime.now(timezone.utc), "key": c["key"],
                                 "container": c["name"], "source": src["name"], "action": action, "ok": ok, "error": error})


@router.post("/containers/{key}/action")
async def container_action(key: str, body: Action):
    if body.action not in ACTIONS:
        raise HTTPException(400, "Action must be start, stop or restart")
    c, src = await resolve(key)
    try:
        if src["kind"] == "direct":
            try:
                await docker_action(src["url"], c["id"], body.action)
            except Exception as e:
                raise HTTPException(502, f"Docker error: {e}")
        else:
            await run_agent_command(src, c, body.action)
    except HTTPException as e:
        await log_action(c, src, body.action, False, e.detail)
        raise
    await log_action(c, src, body.action, True)
    return {"ok": True}


@router.get("/containers/{key}/logs")
async def container_logs(key: str, tail: int = Query(200, ge=10, le=2000)):
    c, src = await resolve(key)
    if src["kind"] == "direct":
        try:
            text = await docker_logs(src["url"], c["id"], tail)
        except Exception as e:
            raise HTTPException(502, f"Docker error: {e}")
    else:
        text = (await run_agent_command(src, c, "logs", tail, wait=25)).get("output", "")
    return {"logs": text}


@router.get("/containers/{key}/actions")
async def container_actions(key: str):
    rows = await db.actions.find({"key": key}, {"_id": 0}).sort("ts", -1).to_list(20)
    return [{**r, "ts": r["ts"].replace(tzinfo=timezone.utc).isoformat()} for r in rows]


def check(token: str | None):
    if token != AGENT_TOKEN:
        raise HTTPException(401, "Invalid agent token")


@router.get("/agent/commands")
async def agent_commands(name: str, x_agent_token: str = Header(None)):
    check(x_agent_token)
    sid = "agent-" + name.lower().replace(" ", "-")
    out = []
    async for d in db.commands.find({"source_id": sid, "status": "pending"}, {"_id": 0}).sort("created_at", 1).limit(10):
        await db.commands.update_one({"id": d["id"]}, {"$set": {"status": "running"}})
        out.append({"id": d["id"], "container_id": d["container_id"], "action": d["action"], "tail": d.get("tail", 200)})
    return out


class CommandResult(BaseModel):
    ok: bool
    output: str = ""


@router.post("/agent/commands/{cid}/result")
async def agent_command_result(cid: str, body: CommandResult, x_agent_token: str = Header(None)):
    check(x_agent_token)
    await db.commands.update_one({"id": cid}, {"$set": {"status": "done" if body.ok else "error",
                                                         "output": body.output[-200000:],
                                                         "done_at": datetime.now(timezone.utc)}})
    return {"ok": True}
