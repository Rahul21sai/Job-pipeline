"""LaTeX compilation, with engine discovery and provisioning.

Two rules run through this module:

1. Never lose the tailoring. The expensive artifact is the tailored .tex, not
   the PDF. Every failure path still writes the source and the log.
2. Never execute an unverified binary silently. Provisioning requires explicit
   consent and checks a pinned checksum.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path

from . import config


class CompileError(RuntimeError):
    def __init__(self, message: str, log_tail: str = "", tex_path: str = ""):
        super().__init__(message)
        self.log_tail = log_tail
        self.tex_path = tex_path


@dataclass
class Engine:
    kind: str          # "tectonic" | "pdflatex"
    path: str
    first_run: bool    # tectonic downloads its package bundle on first use

    @property
    def label(self) -> str:
        return f"{self.kind} ({self.path})"


def _local_tectonic() -> Path:
    return config.BIN_DIR / "tectonic.exe"


def _bundle_marker() -> Path:
    return config.BIN_DIR / ".tectonic_bundle_ok"


def _bundle_cached() -> bool:
    """Whether tectonic has already fetched its TeX package bundle. The first
    run needs a far longer timeout than later ones.

    This checks a marker we write ourselves rather than probing for tectonic's
    cache directory. Probing %LOCALAPPDATA%\\TectonicProject does not work here:
    the venv descends from the Microsoft Store Python, which runs with AppData
    virtualisation, so Python cannot see a directory that plainly exists on
    disk. Tectonic itself is an ordinary exe and caches correctly — only the
    detection was wrong, and only the timeout depended on it.
    """
    return _bundle_marker().exists()


def _mark_bundle_cached() -> None:
    try:
        config.BIN_DIR.mkdir(parents=True, exist_ok=True)
        _bundle_marker().write_text(
            "tectonic fetched its TeX package bundle successfully; later "
            "compiles can use the short timeout.\n", encoding="utf-8")
    except OSError:
        pass  # purely an optimisation


def _find_pdflatex() -> str | None:
    """pdflatex on PATH, or in a known per-user TeX install.

    A per-user MiKTeX install does not add itself to the PATH of an
    already-running shell, so shutil.which alone misses it.
    """
    found = shutil.which("pdflatex")
    if found:
        return found
    for directory in config.PDFLATEX_SEARCH_DIRS:
        for name in ("pdflatex.exe", "pdflatex"):
            candidate = Path(directory) / name
            if candidate.exists():
                return str(candidate)
    return None


def find_engine() -> Engine | None:
    """First usable engine, or None. Order is config.ENGINE_ORDER, which
    prefers pdflatex for ATS text fidelity — see the note there."""
    for kind in config.ENGINE_ORDER:
        if kind == "pdflatex":
            found = _find_pdflatex()
            if found:
                return Engine("pdflatex", found, False)
        elif kind == "tectonic":
            found = shutil.which("tectonic")
            if found:
                return Engine("tectonic", found, not _bundle_cached())
        elif kind == "local_tectonic":
            local = _local_tectonic()
            if local.exists():
                return Engine("tectonic", str(local), not _bundle_cached())
    return None


# ── Provisioning ─────────────────────────────────────────────────────────────
def provision_tectonic(consent: bool = False, verbose: bool = True) -> Engine:
    """Download the tectonic binary into bin/.

    Requires consent=True. This installs third-party code; doing it silently
    would be wrong. The download must match config.TECTONIC_SHA256, which comes
    from GitHub's own release-asset metadata rather than from the bytes we
    happened to receive.
    """
    if not consent:
        raise CompileError(
            "No LaTeX engine found, and provisioning needs explicit consent.\n"
            f"  This downloads a third-party binary from:\n    {config.TECTONIC_URL}\n"
            "  Re-run with --install-engine to allow it, or use --skip-compile\n"
            "  to get the tailored .tex and compile it on Overleaf."
        )

    import requests

    config.BIN_DIR.mkdir(parents=True, exist_ok=True)
    if verbose:
        print(f"  downloading tectonic {config.TECTONIC_VERSION}...")

    response = requests.get(config.TECTONIC_URL, timeout=180,
                            headers={"User-Agent": config.USER_AGENT})
    response.raise_for_status()
    payload = response.content

    digest = hashlib.sha256(payload).hexdigest()
    if config.TECTONIC_SHA256:
        if digest != config.TECTONIC_SHA256:
            raise CompileError(
                "Checksum mismatch — refusing to install.\n"
                f"  expected {config.TECTONIC_SHA256}\n  got      {digest}\n"
                f"  Compare against {config.TECTONIC_RELEASE_PAGE}"
            )
        if verbose:
            print(f"  sha256 {digest}")
            print("  matches the checksum pinned from GitHub release metadata")
    elif verbose:
        print(f"  sha256: {digest}")
        print("  No checksum pinned. Verify this against the release page and")
        print("  set TECTONIC_SHA256 in jobfinder/config.py.")

    if config.TECTONIC_SIZE and len(payload) != config.TECTONIC_SIZE:
        raise CompileError(
            f"Unexpected download size: got {len(payload)} bytes, expected "
            f"{config.TECTONIC_SIZE}."
        )

    archive = config.BIN_DIR / "tectonic.zip"
    archive.write_bytes(payload)
    try:
        with zipfile.ZipFile(archive) as zf:
            names = [n for n in zf.namelist() if n.endswith("tectonic.exe")]
            if not names:
                raise CompileError(
                    f"tectonic.exe not found in the archive: {zf.namelist()}")
            with zf.open(names[0]) as src, open(_local_tectonic(), "wb") as dst:
                shutil.copyfileobj(src, dst)
    finally:
        archive.unlink(missing_ok=True)

    if verbose:
        print(f"  installed {_local_tectonic()}")
    return Engine("tectonic", str(_local_tectonic()), not _bundle_cached())


# ── Compilation ──────────────────────────────────────────────────────────────
def _read_log(path: Path, lines: int = 50) -> str:
    """LaTeX logs mix encodings; a bare open() raises UnicodeDecodeError under
    the Windows cp1252 default."""
    if not path.exists():
        return ""
    content = path.read_text(encoding="utf-8", errors="replace")
    return "".join(content.splitlines(keepends=True)[-lines:])


def _rmtree(path: Path, attempts: int = 3) -> None:
    """Windows keeps handles open a moment after a subprocess exits."""
    import time

    for attempt in range(attempts):
        shutil.rmtree(path, ignore_errors=(attempt == attempts - 1))
        if not path.exists():
            return
        time.sleep(0.3)


def _command(engine: Engine, tex_name: str) -> list[str]:
    """Argv for one compile pass, run with cwd set to the work directory.

    Paths are deliberately relative. An absolute Windows temp path can contain
    the 8.3 short name "C:\\Users\\EXAMPL~1\\...", and TeX treats "~" as an
    active character, so pdflatex truncates the filename and dies with
    "I can't find file `C:/Users/Example'".
    """
    if engine.kind == "tectonic":
        # --synctex is a boolean flag on tectonic, not key=value: passing
        # "--synctex=0" is rejected outright with "unexpected value '0'".
        return [engine.path, "--untrusted", "--outdir", ".", "--keep-logs",
                "--chatter", "minimal", tex_name]
    return [engine.path, "-no-shell-escape", "-interaction=nonstopmode",
            "-halt-on-error",
            "-output-directory", ".", tex_name]


# Engine and package cache locations, system runtime paths, and locale are
# sufficient for normal compiles. Application credentials stay in this process.
_COMPILER_ENV_KEYS = {
    "PATH", "HOME", "USERPROFILE", "SYSTEMROOT", "WINDIR", "APPDATA",
    "LOCALAPPDATA", "PROGRAMDATA", "PROGRAMFILES", "PROGRAMFILES(X86)",
    "COMMONPROGRAMFILES", "COMMONPROGRAMFILES(X86)", "LANG", "LC_ALL",
    "LC_CTYPE", "TZ", "XDG_CACHE_HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME",
    "XDG_DATA_DIRS", "TEXMFHOME", "TEXMFVAR", "TMP", "TEMP", "TMPDIR",
}


def _compile_environment() -> dict[str, str]:
    env = {key: value for key, value in os.environ.items()
           if key.upper() in _COMPILER_ENV_KEYS}
    # Kpathsea controls for TeX Live. This does not isolate the filesystem.
    env.update(openin_any="p", openout_any="p")
    return env


def compile_tex(
    tex_content: str,
    output_dir: str | Path,
    basename: str,
    engine: Engine | None = None,
) -> str:
    """Compile to <output_dir>/<basename>.pdf and return that path."""
    engine = engine or find_engine()
    if engine is None:
        raise CompileError(
            "No LaTeX engine available. Run `python jf.py doctor "
            "--install-engine`, or use --skip-compile."
        )

    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    workdir = Path(tempfile.mkdtemp(prefix="jf_tex_"))
    timeout = (config.COMPILE_TIMEOUT_FIRST if engine.first_run
               else config.COMPILE_TIMEOUT)

    try:
        tex_path = workdir / "resume.tex"
        tex_path.write_text(tex_content, encoding="utf-8")

        # pdflatex needs two passes for refs and layout; tectonic handles its
        # own passes internally.
        passes = 1 if engine.kind == "tectonic" else 2
        result = None
        env = _compile_environment()
        for _ in range(passes):
            try:
                result = subprocess.run(
                    _command(engine, tex_path.name),
                    capture_output=True, text=True, encoding="utf-8",
                    errors="replace", timeout=timeout, cwd=str(workdir), env=env,
                )
                if result.returncode:
                    break
            except subprocess.TimeoutExpired as exc:
                raise CompileError(
                    f"{engine.kind} timed out after {timeout}s."
                    + (" First tectonic run downloads the TeX package bundle;"
                       " check the network and retry." if engine.first_run else "")
                ) from exc

        pdf_src = workdir / "resume.pdf"
        if result.returncode != 0 or not pdf_src.exists():
            tail = _read_log(workdir / "resume.log")
            if not tail and result is not None:
                tail = (result.stdout or "") + (result.stderr or "")
            failed_tex = output_dir / f"{basename}_FAILED.tex"
            failed_tex.write_text(tex_content, encoding="utf-8")
            (output_dir / f"{basename}.log").write_text(tail, encoding="utf-8")
            raise CompileError(
                f"{engine.kind} did not complete successfully. Source kept at {failed_tex} — "
                f"paste it into Overleaf ({config.OVERLEAF_URL}) to see the "
                f"error interactively.",
                log_tail=tail, tex_path=str(failed_tex),
            )

        pdf_dest = output_dir / f"{basename}.pdf"
        shutil.copy(pdf_src, pdf_dest)
        if engine.kind == "tectonic":
            _mark_bundle_cached()
        return str(pdf_dest)
    finally:
        _rmtree(workdir)


_MASTER_PAGES: int | None = None


def master_page_count(master_tex: str, engine: Engine | None = None) -> int:
    """Compile the untouched master to learn its real page count. Cached so the
    page-count guard costs one compile per session, not one per application."""
    global _MASTER_PAGES
    if _MASTER_PAGES is not None:
        return _MASTER_PAGES
    from . import pdfmeta

    tmp = Path(tempfile.mkdtemp(prefix="jf_master_"))
    try:
        pdf = compile_tex(master_tex, tmp, "master", engine=engine)
        _MASTER_PAGES = pdfmeta.page_count(pdf)
        return _MASTER_PAGES
    finally:
        _rmtree(tmp)
