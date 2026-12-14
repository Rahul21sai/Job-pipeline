"""Serve the same reviewed extension files used by the local Chromium helper."""

from io import BytesIO
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from fastapi import APIRouter, Depends
from fastapi.responses import Response

from .resume_workspace import _local

router = APIRouter(dependencies=[Depends(_local)])
_EXTENSION = Path(__file__).resolve().parents[1] / "tools" / "apply-assist" / "extension"
_FILES = ("manifest.json", "popup.html", "popup.css", "popup.mjs", "assist.mjs", "packet.mjs", "portal.mjs")


@router.get("/autofill/extension.zip", include_in_schema=False)
def extension_bundle():
    bundle = BytesIO()
    with ZipFile(bundle, "w", compression=ZIP_DEFLATED) as archive:
        for name in _FILES:
            archive.write(_EXTENSION / name, arcname=name)
    return Response(bundle.getvalue(), media_type="application/zip", headers={
        "Content-Disposition": 'attachment; filename="roletrail-autofill.zip"',
        "Cache-Control": "no-store",
    })
