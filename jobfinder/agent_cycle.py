"""Run a bounded review cycle over the manager's enabled tools."""

import json
from uuid import UUID, uuid5

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from . import agent_team, store, workflow_agent
from .intake_web import _payload

router = APIRouter(prefix="/api/agent/team")
_TABLE = """CREATE TABLE IF NOT EXISTS agent_review_cycles (
    id TEXT PRIMARY KEY, job TEXT, plan TEXT NOT NULL, result TEXT
)"""


class ReviewCycle(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    request_id: UUID
    job: str | None = Field(default=None, min_length=1, max_length=512)


def _existing(conn, payload):
    row = conn.execute("SELECT * FROM agent_review_cycles WHERE id=?", (str(payload.request_id),)).fetchone()
    if row and row["job"] != payload.job:
        raise HTTPException(409, "This review cycle belongs to another vacancy.")
    return row


def _plan(payload):
    with store.session() as conn:
        conn.execute(_TABLE)
        row = _existing(conn, payload)
    if row:
        return row
    cards, recommended, vacancy = agent_team._plan(payload.job)
    # A source check may change the catalog. Each specialist checks current
    # evidence again when dispatched. Preserve this plan for retries.
    selected = [card["id"] for card in cards if card["id"] in ("boards", "social") and card["status"] == "ready"]
    if vacancy and recommended in ("resume", "apply", "follow_up"):
        selected.append(recommended)
    with store.session() as conn:
        conn.execute("INSERT OR IGNORE INTO agent_review_cycles (id,job,plan) VALUES (?,?,?)",
                     (str(payload.request_id), payload.job, json.dumps(selected)))
        return _existing(conn, payload)


def run_cycle(payload):
    cycle = _plan(payload)
    if cycle["result"]:
        return json.loads(cycle["result"])
    steps = []
    next_href = "/collection"
    reason = "No source check is due. Review the collection schedule or choose a job."
    for specialist in json.loads(cycle["plan"]):
        receipt = agent_team.run(agent_team.Run(agent=specialist, job=payload.job,
                                                request_id=uuid5(payload.request_id, specialist)))
        steps.append(receipt)
        next_href = receipt["href"]
        if receipt["status"] == "running":
            return {"steps": steps, "stop_reason": "A specialist is running. Check this cycle again.",
                    "next_href": next_href, "finished": False}
        if specialist == "follow_up" or receipt["status"] in ("blocked", "failed", "review"):
            reason = receipt["summary"]
            break
        reason = "Enabled sources were checked. Open the catalog to choose a vacancy."
        next_href = "/jobs"
    result = {"steps": steps, "stop_reason": reason, "next_href": next_href, "finished": True}
    with store.session() as conn:
        conn.execute("UPDATE agent_review_cycles SET result=? WHERE id=? AND result IS NULL",
                     (json.dumps(result), str(payload.request_id)))
        return json.loads(_existing(conn, payload)["result"])


@router.post("/cycle")
async def review_cycle(request: Request):
    workflow_agent._request_origin(request, required=True)
    payload = await _payload(request, ReviewCycle, 2048)
    return await run_in_threadpool(run_cycle, payload)
