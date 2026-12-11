"""Vercel's Python entrypoint for the same complete application used locally."""
import os

if os.environ.get("VERCEL") == "1":
    os.environ["JF_HOSTED"] = "1"

from jobfinder.web import app  # noqa: E402 - choose hosting before importing configuration

__all__ = ["app"]
