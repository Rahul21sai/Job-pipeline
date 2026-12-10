"""Engine discovery and command construction.

Both bugs pinned here were found by running the real thing, not by reading it.
"""
from pathlib import Path
from subprocess import CompletedProcess

import pytest

from jobfinder import compiler, config


class TestCommandConstruction:
    def pdflatex(self):
        return compiler.Engine("pdflatex", r"C:\MiKTeX\pdflatex.exe", False)

    def tectonic(self):
        return compiler.Engine("tectonic", r"C:\jf\bin\tectonic.exe", False)

    def test_paths_are_relative_not_absolute(self):
        """An absolute Windows temp path can contain the 8.3 short name
        "C:\\Users\\EXAMPL~1\\...". TeX treats "~" as an active character, so
        pdflatex truncated the filename and died with
        "I can't find file `C:/Users/Example'". Relative paths plus cwd avoid it.
        """
        for engine in (self.pdflatex(), self.tectonic()):
            argv = compiler._command(engine, "resume.tex")
            assert "resume.tex" in argv
            assert not any("~" in arg for arg in argv[1:])
            assert not any(arg.startswith("C:\\Users") for arg in argv[1:])

    def test_output_directory_is_the_cwd(self):
        for engine in (self.pdflatex(), self.tectonic()):
            assert "." in compiler._command(engine, "resume.tex")

    def test_tectonic_synctex_is_not_key_value(self):
        """tectonic rejects "--synctex=0" outright: "unexpected value '0'"."""
        argv = compiler._command(self.tectonic(), "resume.tex")
        assert not any(arg.startswith("--synctex=") for arg in argv)

    def test_pdflatex_runs_non_interactively(self):
        argv = compiler._command(self.pdflatex(), "resume.tex")
        assert "-interaction=nonstopmode" in argv
        assert "-halt-on-error" in argv

    def test_engine_binary_is_argv_zero(self):
        engine = self.pdflatex()
        assert compiler._command(engine, "resume.tex")[0] == engine.path

    def test_everything_is_a_string_no_shell_needed(self):
        """All args go through argv, never a shell, because the project path
        contains a space."""
        argv = compiler._command(self.pdflatex(), "resume.tex")
        assert all(isinstance(arg, str) for arg in argv)


def test_compile_excludes_application_secrets_and_rejects_partial_pdf(
        monkeypatch, tmp_path):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "example")
    monkeypatch.setenv("TEXINPUTS", "unexpected")
    calls = []

    def fake_run(argv, *, cwd, env, **kwargs):
        calls.append(argv)
        assert "ANTHROPIC_API_KEY" not in env
        assert "TEXINPUTS" not in env
        assert env["openout_any"] == "p"
        assert "-no-shell-escape" in argv
        (Path(cwd) / "resume.pdf").write_bytes(b"partial")
        return CompletedProcess(argv, 1, stdout="", stderr="compile error")

    monkeypatch.setattr(compiler.subprocess, "run", fake_run)
    with pytest.raises(compiler.CompileError):
        compiler.compile_tex("source", tmp_path, "target",
                             compiler.Engine("pdflatex", "pdflatex", False))
    assert len(calls) == 1
    assert not (tmp_path / "target.pdf").exists()


def test_tectonic_disables_insecure_features():
    engine = compiler.Engine("tectonic", "tectonic", False)
    assert "--untrusted" in compiler._command(engine, "resume.tex")


class TestEngineDiscovery:
    def test_prefers_pdflatex_over_tectonic(self, monkeypatch):
        """ATS text fidelity: tectonic emits ligature glyphs, pdflatex does
        not. See guards.check_ats_text_fidelity."""
        monkeypatch.setattr(compiler.shutil, "which",
                            lambda name: rf"C:\fake\{name}.exe")
        assert compiler.find_engine().kind == "pdflatex"

    def test_falls_back_to_tectonic(self, monkeypatch):
        monkeypatch.setattr(compiler.shutil, "which",
                            lambda name: r"C:\fake\tectonic.exe"
                            if name == "tectonic" else None)
        monkeypatch.setattr(config, "PDFLATEX_SEARCH_DIRS", ())
        assert compiler.find_engine().kind == "tectonic"

    def test_finds_a_per_user_miktex_off_path(self, monkeypatch, tmp_path):
        """A per-user MiKTeX install does not add itself to the PATH of an
        already-running shell, so shutil.which alone misses it."""
        monkeypatch.setattr(compiler.shutil, "which", lambda name: None)
        (tmp_path / "pdflatex.exe").write_text("", encoding="utf-8")
        monkeypatch.setattr(config, "PDFLATEX_SEARCH_DIRS", (tmp_path,))
        engine = compiler.find_engine()
        assert engine is not None
        assert engine.kind == "pdflatex"
        assert engine.path == str(tmp_path / "pdflatex.exe")

    def test_path_wins_over_search_dirs(self, monkeypatch, tmp_path):
        monkeypatch.setattr(compiler.shutil, "which",
                            lambda name: r"C:\onpath\pdflatex.exe"
                            if name == "pdflatex" else None)
        (tmp_path / "pdflatex.exe").write_text("", encoding="utf-8")
        monkeypatch.setattr(config, "PDFLATEX_SEARCH_DIRS", (tmp_path,))
        assert compiler.find_engine().path == r"C:\onpath\pdflatex.exe"

    def test_none_when_nothing_present(self, monkeypatch):
        monkeypatch.setattr(compiler.shutil, "which", lambda name: None)
        monkeypatch.setattr(config, "PDFLATEX_SEARCH_DIRS", ())
        monkeypatch.setattr(compiler, "_local_tectonic",
                            lambda: Path("nonexistent"))
        assert compiler.find_engine() is None

    def test_pdflatex_never_reports_first_run(self, monkeypatch):
        """Only tectonic has a package bundle to fetch."""
        monkeypatch.setattr(compiler.shutil, "which",
                            lambda name: rf"C:\fake\{name}.exe")
        assert compiler.find_engine().first_run is False


class TestProvisioningConsent:
    def test_refuses_without_consent(self):
        with pytest.raises(compiler.CompileError) as excinfo:
            compiler.provision_tectonic(consent=False)
        message = str(excinfo.value)
        assert "--install-engine" in message
        assert "--skip-compile" in message
        assert "third-party binary" in message

    def test_checksum_is_pinned(self):
        """An unpinned binary download must never be executed silently."""
        assert len(config.TECTONIC_SHA256) == 64
        assert config.TECTONIC_SIZE > 0


class TestLogReading:
    def test_mixed_encoding_log_does_not_raise(self, tmp_path):
        """LaTeX logs mix encodings; a bare open() raises UnicodeDecodeError
        under the Windows cp1252 default."""
        log = tmp_path / "resume.log"
        log.write_bytes(b"Overfull \\hbox caf\xe9 \xff\xfe bad bytes\nline two\n")
        assert "line two" in compiler._read_log(log)

    def test_missing_log_is_empty_not_an_error(self, tmp_path):
        assert compiler._read_log(tmp_path / "nope.log") == ""

    def test_only_the_tail_is_returned(self, tmp_path):
        log = tmp_path / "resume.log"
        log.write_text("\n".join(f"line {i}" for i in range(200)),
                       encoding="utf-8")
        assert len(compiler._read_log(log, lines=10).splitlines()) == 10


class TestBundleMarker:
    def test_marker_round_trip(self, monkeypatch, tmp_path):
        """Detection uses a marker we write, not tectonic's cache directory:
        the venv descends from the Store Python and has AppData
        virtualisation, so Python cannot see a directory that exists on disk."""
        monkeypatch.setattr(config, "BIN_DIR", tmp_path)
        assert not compiler._bundle_cached()
        compiler._mark_bundle_cached()
        assert compiler._bundle_cached()

    def test_marking_is_idempotent(self, monkeypatch, tmp_path):
        monkeypatch.setattr(config, "BIN_DIR", tmp_path)
        compiler._mark_bundle_cached()
        compiler._mark_bundle_cached()
        assert compiler._bundle_cached()
