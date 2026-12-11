"""Loopback-only controls for RoleTrail's optional collection worker."""

from __future__ import annotations

import sqlite3
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from . import collection, config
from .connector_setup import _origin
from .intake_web import _payload

router = APIRouter(prefix="/api/collection")


class Schedule(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    enabled: bool
    interval_minutes: int = Field(ge=collection.MIN_INTERVAL, le=collection.MAX_INTERVAL)
    value: str = Field(default="", max_length=512)


@router.get("")
def collection_status(request: Request):
    _origin(request)
    try:
        if config.hosted():
            from . import hosted_collection

            return {
                "mode": "hosted",
                "schedule": {"cron": "30 1 * * *", "timezone": "UTC", "managed_by": "deployment"},
                "boards": [{"source": board.source, "company": board.company}
                           for board in hosted_collection.BOARDS],
                "latest_run": hosted_collection.status(),
            }
        return collection.status()
    except (sqlite3.Error, OSError):
        raise HTTPException(503, "Could not read local collection history.") from None


@router.post("/{source}")
async def update_schedule(source: str, request: Request):
    _origin(request)
    if config.hosted():
        raise HTTPException(422, "The daily hosted schedule is managed by the deployment. Run an employer check now or use Sources for manual account intake.")
    if source not in collection.SOURCES:
        raise HTTPException(404, "Unknown collection source.")
    settings = await _payload(request, Schedule, 4096)
    try:
        await run_in_threadpool(collection.configure, source, **settings.model_dump())
        return await run_in_threadpool(collection.status)
    except ValueError as error:
        raise HTTPException(422, str(error)) from None
    except (sqlite3.Error, OSError):
        raise HTTPException(503, "Could not update this local schedule.") from None
