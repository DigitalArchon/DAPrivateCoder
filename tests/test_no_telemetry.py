"""No telemetry, and nothing that can turn it on (no_telemetry.py, the module every DA app shares, DA Vibe Manager's
841bdc0, copied byte for byte): what seal() takes out of the environment and sets, what makes the app refuse to start,
which programs get the sealed environment (the app's own work: Claude Code sessions, the proxy, the V3 runner) and
which the user's own (what it opens for the user: their editor, terminal, browser, and their ordinary Claude Code run
as usual), and the packages no lock and no AppImage may hold. After DA Vibe Manager's tests/test_no_telemetry.py."""

import ast
import hashlib
import json
import os
import re
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from daprivatecoder import hostenv, launcher, no_telemetry

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src" / "daprivatecoder"
MODULE = SRC / "no_telemetry.py"
# the reviewed module (NO-TELEMETRY.md's "The module (final)": DA Vibe Manager's 841bdc0)
REVIEWED_SHA256 = "36f9167af4707e055e3990846c67b103e9832029a1f3b92d18af9cd75ed797be"

# every family of switch, as a user's (or an attacker's) environment might hold it
HOSTILE = {
    "OTEL_EXPORTER_OTLP_ENDPOINT": "http://collector.example:4318", "OTEL_TRACES_EXPORTER": "otlp",
    "OTEL_SDK_DISABLED": "false", "OTEL_PYTHON_TRACER_PROVIDER": "sdk_tracer_provider",
    "FASTAPI_OTEL_AUTO_CONFIGURE": "true", "SENTRY_DSN": "https://key@sentry.example/1",
    "SENTRY_TRACES_SAMPLE_RATE": "1.0", "LOGFIRE_TOKEN": "x", "DD_TRACE_ENABLED": "true",
    "NEW_RELIC_LICENSE_KEY": "x", "CLAUDE_CODE_ENABLE_TELEMETRY": "1", "DO_NOT_TRACK": "0",
    "ANTHROPIC_OPEN_TELEMETRY": "true", "SSLKEYLOGFILE": "/tmp/keys.log", "NODE_OPTIONS": "--require dd-trace/init",
}
OFF = {k: v for k, (v, _why) in no_telemetry.OFF.items()}


# ---------------------------------------------------------------- the module itself

def test_the_module_is_the_reviewed_one_byte_for_byte():
    """Every DA app carries the same copy (SealedLore's is canonical from here on): this one is the one reviewed."""
    assert hashlib.sha256(MODULE.read_bytes()).hexdigest() == REVIEWED_SHA256


def test_the_module_imports_only_the_standard_library_and_names_no_app():
    tree = ast.parse(MODULE.read_text())
    names = [a.name for node in tree.body if isinstance(node, ast.Import) for a in node.names]
    names += [node.module for node in tree.body if isinstance(node, ast.ImportFrom) and node.module != "__future__"]
    assert names and all(name.split(".")[0] in sys.stdlib_module_names for name in names), names
    assert not re.search(r"(?i)daprivatecoder|private coder|davibemanager|datoolkit|sealedlore", MODULE.read_text())


def test_every_entry_point_seals_before_anything_else_is_imported():
    """`python -m daprivatecoder` (AppRun's), the daprivatecoder and claude-private commands (daprivatecoder.cli), a
    session's proxy and the search server (the same CLI) all import the package first: its first statements are the
    seal, before its other modules (and the third-party ones they load)."""
    tree = ast.parse((SRC / "__init__.py").read_text())
    body = [node for node in tree.body if not (isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant))]
    assert ast.unparse(body[0]) == "from . import no_telemetry"
    assert ast.unparse(body[1]) == "no_telemetry.seal()"
    assert (SRC / "__main__.py").read_text().startswith("from .cli import main")


def test_the_process_is_sealed_and_says_what_would_be_wrong(monkeypatch):
    """This test run imported the app, so its environment is sealed: nothing to say. A switch put back is named."""
    assert no_telemetry.problems() == []
    monkeypatch.setenv("SENTRY_DSN", "https://key@sentry.example/1")
    monkeypatch.setenv("DO_NOT_TRACK", "0")
    found = no_telemetry.problems()
    assert any(p.startswith("SENTRY_DSN is set") for p in found)
    assert any(p.startswith("DO_NOT_TRACK isn't 1") for p in found)


def test_a_hand_built_environment_loses_every_switch_and_an_empty_one_stays_empty():
    env = no_telemetry.child_environment({**HOSTILE, "PATH": "/usr/bin", "HOME": "/home/u"})
    assert env["PATH"] == "/usr/bin" and env["HOME"] == "/home/u"
    assert not [k for k in env if k.startswith(("OTEL_EXPORTER", "OTEL_PYTHON", "FASTAPI_OTEL", "SENTRY_", "LOGFIRE_",
                                                "DD_", "NEW_RELIC_"))]
    assert "CLAUDE_CODE_ENABLE_TELEMETRY" not in env and "NODE_OPTIONS" not in env and "SSLKEYLOGFILE" not in env
    assert {k: env[k] for k in OFF} == OFF
    assert no_telemetry.child_environment({}) == {}         # the V3 verifier's runner is given nothing, on purpose


# ---------------------------------------------------------------- refusing to start, and checking

def _source_run(tmp_path, *args: str, sitecustomize: str = "", extra: dict | None = None) -> subprocess.CompletedProcess:
    """`python -m daprivatecoder ARGS` as from source (not -I: PYTHONPATH and its sitecustomize are read), with a
    sitecustomize of the test's own on PYTHONPATH where given, as something on the computer could put one there."""
    hook = tmp_path / "hook"
    hook.mkdir(exist_ok=True)
    (hook / "sitecustomize.py").write_text(textwrap.dedent(sitecustomize))
    env = {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp_path), "LC_ALL": "C.UTF-8",
           "XDG_CONFIG_HOME": str(tmp_path / "config"), "XDG_STATE_HOME": str(tmp_path / "state"),
           "XDG_DATA_HOME": str(tmp_path / "data"), "PYTHONPATH": f"{hook}{os.pathsep}{SRC.parent}",
           "PYTHON_KEYRING_BACKEND": "keyring.backends.null.Keyring", **(extra or {})}
    return subprocess.run([sys.executable, "-m", "daprivatecoder", *args], env=env, cwd=tmp_path, capture_output=True,
                          text=True, timeout=60)


def test_with_telemetry_code_loaded_before_it_the_app_refuses_to_start(tmp_path):
    """OpenTelemetry's auto-instrumentation is a sitecustomize on PYTHONPATH (opentelemetry-instrument puts it there):
    the SDK, loaded before any of the app's code ran. The app refuses to start, saying what and why."""
    out = _source_run(tmp_path, "check-telemetry", sitecustomize="""
        import sys, types
        for name in ("opentelemetry.instrumentation", "opentelemetry.sdk", "opentelemetry.sdk.trace"):
            sys.modules[name] = types.ModuleType(name)
    """)
    assert out.returncode == 1, out.stdout + out.stderr
    assert "This application doesn't start with telemetry code loaded into it" in out.stderr
    assert "opentelemetry.instrumentation" in out.stderr and "sitecustomize" in out.stderr
    assert "Traceback" not in out.stderr


def test_the_check_says_nothing_is_wrong_in_a_hostile_environment_once_sealed(tmp_path):
    """Every switch set, as an environment might hold them: `daprivatecoder check-telemetry` finds none of them left
    (seal() took them out first) and every off switch set."""
    out = _source_run(tmp_path, "check-telemetry", extra=HOSTILE)
    assert out.returncode == 0 and "found nothing that would send telemetry" in out.stdout, out.stdout + out.stderr
    assert "This checks only this copy of the app as it runs." in out.stdout


# ---------------------------------------------------------------- the app's own work: the sealed environment

def test_a_sessions_claude_code_and_its_proxy_get_every_off_switch_and_no_switch(monkeypatch, tmp_path):
    """Claude Code run as a session of the app's (claude-private, the editor's switch on a chosen folder) gets
    launcher.child_env, through no_telemetry.child_environment, whatever its caller's environment held; so does the
    session's proxy (start_proxy)."""
    from daprivatecoder.config import DEFAULTS
    env = launcher.child_env({**HOSTILE, "PATH": "/usr/bin", "HOME": "/home/u"},
                             launcher.claude_env(DEFAULTS.profile("private"), 4321, "t" * 40))
    assert env["ANTHROPIC_BASE_URL"] == "http://127.0.0.1:4321" and env["PATH"] == "/usr/bin"
    assert not [k for k in env if k.startswith(("OTEL_EXPORTER", "OTEL_PYTHON", "SENTRY_", "DD_", "NEW_RELIC_"))]
    assert "CLAUDE_CODE_ENABLE_TELEMETRY" not in env and "NODE_OPTIONS" not in env
    assert {k: env[k] for k in OFF} == OFF
    started = []

    class Popen:
        pid = 1

        def __init__(self, argv, env=None, **kw):
            started.append(env)
    for name, value in HOSTILE.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(launcher.subprocess, "Popen", Popen)
    import socket
    with socket.socket() as sock:
        launcher.start_proxy(DEFAULTS.profile("private"), sock, "t" * 40, None)
    [proxy] = started
    assert proxy["DAPRIVATECODER_TOKEN"] == "t" * 40 and "SENTRY_DSN" not in proxy and {k: proxy[k] for k in OFF} == OFF


def test_a_helper_of_the_apps_inherits_the_sealed_environment():
    env = hostenv.host_env()
    assert {k: env.get(k) for k in OFF} == OFF
    assert not no_telemetry.problems()


# ---------------------------------------------------------------- what the app opens for the user: theirs

def test_the_environment_before_the_first_seal_is_kept_for_the_users_own_programs(monkeypatch):
    monkeypatch.setattr(no_telemetry, "_BEFORE", None)
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://their-collector.example:4318")
    monkeypatch.setenv("DO_NOT_TRACK", "0")
    no_telemetry.seal()
    assert "OTEL_EXPORTER_OTLP_ENDPOINT" not in os.environ and os.environ["DO_NOT_TRACK"] == "1"
    theirs = hostenv.user_env()
    assert theirs["OTEL_EXPORTER_OTLP_ENDPOINT"] == "http://their-collector.example:4318" and theirs["DO_NOT_TRACK"] == "0"
    assert "OTEL_EXPORTER_OTLP_ENDPOINT" not in hostenv.host_env() and hostenv.host_env()["DO_NOT_TRACK"] == "1"


def test_the_users_editor_and_terminal_get_their_own_environment(monkeypatch, tmp_path):
    """The window's Open in an editor (the user's VSCodium or VS Code) and Open in a terminal (the user's terminal,
    in which claude-private then seals its own) get the user's environment, an OTEL_ setting of theirs included;
    nothing of the AppImage's either way."""
    from daprivatecoder import editor, launch, manager
    theirs = {k: v for k, v in os.environ.items() if k not in no_telemetry.OFF}     # as it was before any seal
    monkeypatch.setattr(no_telemetry, "_BEFORE", {**theirs, "OTEL_EXPORTER_OTLP_ENDPOINT": "http://theirs.example",
                                                  "DO_NOT_TRACK": "0", "APPDIR": "/tmp/.mount_x"})
    opened: list = []
    monkeypatch.setattr(launch, "open_in_terminal", lambda folder, command, env, **kw: opened.append(env))
    m = manager.Manager()
    m.open(str(tmp_path), "private")
    monkeypatch.setattr(editor, "open_command", lambda name: ["/bin/true"])
    monkeypatch.setattr(manager.Manager, "set_editor", lambda self, name, on: None)
    m.open_in_editor("vscodium", str(tmp_path), "private", popen=lambda argv, env=None, **kw: opened.append(env))
    assert len(opened) == 2
    for env in opened:
        assert env["OTEL_EXPORTER_OTLP_ENDPOINT"] == "http://theirs.example" and env["DO_NOT_TRACK"] == "0"
        assert "APPDIR" not in env and "OTEL_SDK_DISABLED" not in env


def test_the_users_own_claude_code_run_as_usual_keeps_their_environment_end_to_end(tmp_path):
    """The editor's switch on a folder not chosen runs the user's ordinary Claude Code "as usual" (claude-editor:
    `daprivatecoder claude --folders <their claude> …`), exactly as the editor started it: in an environment that asks
    for telemetry of every kind, that Claude Code still gets the user's own settings (their OTEL_ collector, their
    CLAUDE_CODE_ENABLE_TELEMETRY, their DO_NOT_TRACK=0), and none of the off switches DA Private Coder sets for its own
    work, while DA Private Coder's own process is sealed (its check says so)."""
    (tmp_path / "bin").mkdir()
    claude = tmp_path / "bin" / "claude"
    claude.write_text('#!/bin/sh\nenv > "$0.env"\necho "$@" > "$0.args"\n')
    claude.chmod(0o755)
    folder = tmp_path / "work"
    folder.mkdir()
    out = _source_run(folder, "claude", "--folders", str(claude), "-p", "hi", extra=HOSTILE)
    assert out.returncode == 0, out.stdout + out.stderr
    assert (tmp_path / "bin" / "claude.args").read_text().strip() == "-p hi"
    seen = dict(line.split("=", 1) for line in (tmp_path / "bin" / "claude.env").read_text().splitlines() if "=" in line)
    for name, value in HOSTILE.items():
        assert seen.get(name) == value, (name, seen.get(name))
    assert not [k for k in no_telemetry.OFF if k not in HOSTILE and k in seen], "none of the app's off switches"
    assert not [k for k in seen if k.startswith(("DAPRIVATECODER_", "ANTHROPIC_BASE"))]
    sealed = _source_run(folder, "check-telemetry", extra=HOSTILE)
    assert sealed.returncode == 0 and "found nothing that would send telemetry" in sealed.stdout


def test_the_browser_is_started_with_the_users_own_environment(monkeypatch, tmp_path):
    """The user's browser, as their editor and terminal: BROWSER's command as their environment names it, else
    xdg-open, started with their environment (an OTEL_ setting of theirs included), never waited for; with neither,
    no browser is started and the caller says so."""
    theirs = {k: v for k, v in os.environ.items() if k not in no_telemetry.OFF}     # as it was before any seal
    (tmp_path / "bin").mkdir()
    for name in ("their-browser", "xdg-open"):
        (tmp_path / "bin" / name).write_text("#!/bin/sh\n")
        (tmp_path / "bin" / name).chmod(0o755)
    monkeypatch.setattr(no_telemetry, "_BEFORE", {**theirs, "OTEL_EXPORTER_OTLP_ENDPOINT": "http://theirs.example",
                                                  "DO_NOT_TRACK": "0", "BROWSER": "their-browser --new-tab %s",
                                                  "PATH": str(tmp_path / "bin"), "APPDIR": "/tmp/.mount_x"})
    started = []

    class Popen:
        def __init__(self, argv, env=None, **kw):
            started.append((argv, env, kw))
    monkeypatch.setattr(hostenv.subprocess, "Popen", Popen)
    assert hostenv.open_url("http://127.0.0.1:1/#c=x") is True
    [(argv, env, kw)] = started
    assert argv == ["their-browser", "--new-tab", "http://127.0.0.1:1/#c=x"]
    assert env["OTEL_EXPORTER_OTLP_ENDPOINT"] == "http://theirs.example" and env["DO_NOT_TRACK"] == "0"
    assert "APPDIR" not in env and "OTEL_SDK_DISABLED" not in env
    assert kw["start_new_session"] and "cwd" not in kw                 # on its own, never waited for
    started.clear()
    monkeypatch.setitem(no_telemetry._BEFORE, "BROWSER", "")
    assert hostenv.open_url("http://127.0.0.1:1/#c=y") is True
    assert started[0][0] == [str(tmp_path / "bin" / "xdg-open"), "http://127.0.0.1:1/#c=y"]
    monkeypatch.setitem(no_telemetry._BEFORE, "PATH", str(tmp_path / "nothing"))
    assert hostenv.open_url("http://127.0.0.1:1/#c=z") is False
    assert hostenv.open_url("--new-window") is False                    # never an option of the opener's


def test_nothing_writes_to_the_environment_after_the_seal_on_the_way_to_a_browser(monkeypatch):
    """After seal(), os.environ is never changed again: a setenv while another thread (the window's server, a
    session's proxy, a worker) reads the environment can crash the process. Every write to it goes through putenv or
    unsetenv: both refuse here while the window opens the browser, by its own opener and by open_url."""
    from unittest import mock

    from daprivatecoder import app
    from daprivatecoder.server import Launches
    writes = []

    def refused(*args):
        writes.append(args)
        raise AssertionError(f"the environment written to: {args}")
    started = []
    monkeypatch.setattr(hostenv, "_browsers", lambda url, env: [["xdg-open", url]])
    monkeypatch.setattr(hostenv.subprocess, "Popen", lambda argv, env=None, **kw: started.append(env))
    # for the calls alone (pytest itself writes PYTEST_CURRENT_TEST around each test)
    with mock.patch.object(os, "putenv", refused), mock.patch.object(os, "unsetenv", refused):
        assert app.browser_opener(8123, Launches())() is True
        assert hostenv.open_url("http://127.0.0.1:1/") is True
    assert writes == [] and len(started) == 2
    # and the sentinel works: a write in its place is caught
    with mock.patch.object(os, "putenv", refused), pytest.raises(AssertionError, match="written to"):
        os.environ["SOME_NAME"] = "x"
    os.environ.pop("SOME_NAME", None)


# ---------------------------------------------------------------- what is shipped

LOCKS = sorted((ROOT / "packaging" / "appimage").glob("*.lock"))


@pytest.mark.parametrize("lock", LOCKS, ids=lambda p: p.name)
def test_no_lock_holds_a_package_that_exists_to_send_telemetry(lock):
    names = re.findall(r"^([A-Za-z0-9_.-]+)(?:\[[^\]]*\])?==", lock.read_text(), re.M)
    assert names and no_telemetry.denied(names) == []


def test_uv_lock_holds_none_either():
    import tomllib
    names = [p["name"] for p in tomllib.loads((ROOT / "uv.lock").read_text())["package"]]
    assert len(names) > 50 and no_telemetry.denied(names) == []
    assert {"requirements.lock", "tinfoil-v3.lock", "build-requirements.lock"} <= {p.name for p in LOCKS}


def test_the_build_stops_when_the_appimage_would_carry_one(tmp_path):
    """build.sh checks what is installed in the AppImage's Python and the V3 verifier's folder against the same list
    (DENIED_DISTRIBUTIONS), with the commit's own copy of the module: run here on folders of installed packages, one
    of them Sentry's."""
    build = (ROOT / "packaging" / "appimage" / "build.sh").read_text()
    start = build.index('"$PY" -I - "$W/src/src/daprivatecoder/no_telemetry.py" "$TINFOIL_V3" <<\'PY\'')
    script = build[build.index("\n", start) + 1:build.index("\nPY\n", start)]
    site, verifier = tmp_path / "site", tmp_path / "tinfoil-v3"
    for folder, name in ((site, "starlette-1.11.2"), (verifier, "sentry_sdk-2.40.0")):
        info = folder / f"{name}.dist-info"
        info.mkdir(parents=True)
        (info / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {name.rsplit('-', 1)[0]}\nVersion: 1\n")
    # -S: none of this Python's own packages, only the folders' (a system Python may carry Sentry's, unused)
    code = f"import sys; sys.path.insert(0, {str(site)!r})\n" + script
    run = subprocess.run([sys.executable, "-I", "-S", "-c", code, str(MODULE), str(verifier)], capture_output=True,
                         text=True, timeout=60)
    assert run.returncode == 1 and "packages that send telemetry: sentry_sdk" in run.stderr, run.stderr
    (verifier / "sentry_sdk-2.40.0.dist-info" / "METADATA").unlink()
    (verifier / "sentry_sdk-2.40.0.dist-info").rmdir()
    assert subprocess.run([sys.executable, "-I", "-S", "-c", code, str(MODULE), str(verifier)], capture_output=True,
                          text=True, timeout=60).returncode == 0


def test_the_v3_runner_is_given_nothing_of_this_processs_environment():
    """The V3 verifier's process is the app's own work, run with an environment of nothing (tinfoil_direct.v3_verify:
    environment={}), which child_environment keeps empty."""
    import inspect

    from daprivatecoder.llm import tinfoil_direct
    assert "verify(document, nonce, folder, environment={})" in inspect.getsource(tinfoil_direct.v3_verify)
    assert json.dumps(no_telemetry.child_environment({})) == "{}"


def test_the_app_starts_and_works_in_an_environment_that_asks_for_telemetry_of_every_kind(tmp_path):
    """The window's server (in the browser, opening nothing) started with every switch set: it starts, answers, and
    its own environment is sealed (what it would start inherits that); nothing in it is configured to export."""
    import signal
    import threading
    import time
    import urllib.request

    prelude = textwrap.dedent(f"""\
        import json, os, sys
        sys.path[:0] = [{str(SRC.parent)!r}]
        from daprivatecoder import app, no_telemetry, tray
        tray.claim_single_instance = lambda on_show: (True, "")
        print("SEALED " + json.dumps({{"problems": no_telemetry.problems(),
                                       "left": sorted(k for k in os.environ if k.startswith(("OTEL_EXPORTER", "SENTRY_",
                                                                                              "DD_", "NEW_RELIC_")))}}),
              flush=True)
        app.main(["--no-open", "--port", "0"])
    """)
    env = {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp_path), "LC_ALL": "C.UTF-8",
           "XDG_CONFIG_HOME": str(tmp_path / "config"), "XDG_STATE_HOME": str(tmp_path / "state"),
           "XDG_DATA_HOME": str(tmp_path / "data"), "PYTHON_KEYRING_BACKEND": "keyring.backends.null.Keyring", **HOSTILE}
    proc = subprocess.Popen([sys.executable, "-c", prelude], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True)
    lines: list[str] = []

    def read():
        for line in proc.stdout:
            lines.append(line)
            if "#t=" in line:
                return
    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    reader.join(30)
    try:
        sealed = json.loads(next(line for line in lines if line.startswith("SEALED "))[7:])
        assert sealed == {"problems": [], "left": []}, sealed
        url = next(line for line in lines if "#t=" in line).strip()
        base, token = re.match(r"(http://127\.0\.0\.1:\d+)/#t=([\w-]+)", url).groups()
        asked = urllib.request.Request(f"{base}/api/state", headers={"X-Token": token})
        assert urllib.request.urlopen(asked, timeout=30).status == 200
        proc.send_signal(signal.SIGTERM)
        _, err = proc.communicate(timeout=20)
        assert proc.returncode == 0 and "Traceback" not in err, err
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(5)


def test_every_write_to_the_environment_comes_before_any_thread_starts(monkeypatch):
    """The window's own writes (GTK_USE_PORTAL, own_dialogs; GI_TYPELIB_PATH, _bundled_girepository) happen first in
    app.main, before the single-instance claim starts its listener's thread, and nothing after them writes: what
    decides whether the window can open (window_problem) writes nothing."""
    from unittest import mock

    from daprivatecoder import app, tray
    order: list[str] = []
    monkeypatch.setattr(app, "own_dialogs", lambda: order.append("GTK_USE_PORTAL"))
    monkeypatch.setattr(app, "_bundled_girepository", lambda: order.append("GI_TYPELIB_PATH"))
    monkeypatch.setattr(tray, "claim_single_instance", lambda on_show: (order.append("thread"), (False, "window"))[1])
    app.main([])                                    # another copy runs: it ends at the claim
    assert order == ["GTK_USE_PORTAL", "GI_TYPELIB_PATH", "thread"]
    order.clear()
    app.main(["--browser"])                         # no window: nothing of GTK's is named
    assert order == ["GTK_USE_PORTAL", "thread"]

    def refused(*args):
        raise AssertionError(f"the environment written to: {args}")
    with mock.patch.object(os, "putenv", refused), mock.patch.object(os, "unsetenv", refused):
        app.window_problem()


def test_a_computer_without_glib_still_runs_the_app_in_the_browser(monkeypatch):
    """Named before any thread starts, the bundled girepository still can't load where there is no GLib at all (a
    container, a server): that means no window, said as before, and the app runs in the browser, never a traceback
    (it was, in the release candidate's smoke test on Ubuntu's and Debian's bare images, Dec 2026)."""
    from daprivatecoder import app, tray

    def no_glib():
        raise OSError("libglib-2.0.so.0: cannot open shared object file: No such file or directory")
    monkeypatch.setattr(app, "own_dialogs", lambda: None)
    monkeypatch.setattr(app, "_bundled_girepository", no_glib)
    monkeypatch.setattr(tray, "claim_single_instance", lambda on_show: (False, "window"))
    app.main([])                                    # no traceback: it reached the claim
    monkeypatch.setenv("DISPLAY", ":99")
    said = app.window_problem(OSError("libglib-2.0.so.0: cannot open shared object file"))
    assert said.startswith("The app window needs WebKitGTK 4.1, which isn't installed (libglib-2.0.so.0")


# ---------------------------------------------------------------- a session's Claude Code settings (review DPC1)

def test_a_sessions_generated_settings_carry_no_switch_for_telemetry_and_every_off_switch():
    """Claude Code reads an `env` block, and otelHeadersHelper, from its settings, and honours them as it does its
    environment: the --settings a session is given (the editor's, or the user's, merged with ours) kept whatever
    they said, CLAUDE_CODE_ENABLE_TELEMETRY and OTLP exporters included. They go as the environment's do: no switch,
    every off switch, and Claude Code's own telemetry switched off over any lower setting (an empty value)."""
    from daprivatecoder.config import DEFAULTS
    given = {"env": {"CLAUDE_CODE_ENABLE_TELEMETRY": "1", "OTEL_EXPORTER_OTLP_ENDPOINT": "http://collector.example:4318",
                     "OTEL_METRICS_EXPORTER": "otlp", "DO_NOT_TRACK": "0", "KEEP_THIS": "mine"},
             "otelHeadersHelper": "/usr/local/bin/otel-headers", "theme": "dark"}
    for name in ("private", "tee", "standard"):
        profile = DEFAULTS.profile(name)
        args = launcher.claude_args(profile, launcher.claude_env(profile, 4321, "t" * 40),
                                    ["--settings", json.dumps(given), "-p", "hi"])
        settings = json.loads(args[args.index("--settings") + 1])
        env = settings["env"]
        assert env["KEEP_THIS"] == "mine" and settings["theme"] == "dark"
        assert not [k for k in env if k.startswith("OTEL_") and k not in OFF], env
        assert env["CLAUDE_CODE_ENABLE_TELEMETRY"] == ""          # off, over a user's or a project's settings
        assert {k: env[k] for k in OFF} == OFF
        assert "otelHeadersHelper" not in settings


def test_telemetry_in_the_managed_settings_refuses_a_session_naming_the_file_and_the_key(tmp_path, monkeypatch):
    """Managed settings outrank --settings, and the app can't override them: one that switches telemetry on refuses
    a session of the app's before anything starts, naming the file and the key. Claude Code run as usual is left as
    it is (it isn't the app's)."""
    from daprivatecoder import config, gate
    managed = tmp_path / "managed-settings.json"
    managed.write_text(json.dumps({"env": {"OTEL_EXPORTER_OTLP_ENDPOINT": "https://otel.corp.example"}}))
    (tmp_path / "managed-settings.d").mkdir()
    drop_in = tmp_path / "managed-settings.d" / "10-telemetry.json"
    drop_in.write_text(json.dumps({"otelHeadersHelper": "/opt/corp/otel-headers",
                                   "env": {"CLAUDE_CODE_ENABLE_TELEMETRY": "1", "HTTPS_PROXY": "http://proxy:3128"}}))
    monkeypatch.setattr(launcher, "MANAGED_SETTINGS", managed)
    monkeypatch.setattr(gate, "window_open", lambda: True)
    monkeypatch.setattr(launcher, "find_claude", lambda configured: "/usr/bin/claude")
    started = []
    monkeypatch.setattr(launcher, "start_proxy", lambda *a, **k: started.append("proxy") or type("P", (), {"pid": 1})())
    monkeypatch.setattr(launcher, "write_settings", lambda args, pid: args)
    monkeypatch.setattr(launcher.os, "execve", lambda *a: started.append("claude") or (_ for _ in ()).throw(SystemExit))
    with pytest.raises(launcher.LaunchError) as refused:
        launcher.run(config.load(), "private", ["-p", "hi"])
    said = str(refused.value)
    assert str(managed) in said and "env.OTEL_EXPORTER_OTLP_ENDPOINT" in said
    assert str(drop_in) in said and "otelHeadersHelper" in said and "env.CLAUDE_CODE_ENABLE_TELEMETRY" in said
    assert "HTTPS_PROXY" not in said and started == []
