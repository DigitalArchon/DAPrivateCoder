"""The window: its commands in ~/.local/bin, opening Claude Code in a terminal, and the API the page
drives (server.py over manager.py), as the page calls it."""

import json
import os
import re
import sys
from pathlib import Path

import httpx
import pytest

from daprivatecoder import cli, commands, config, editor, launch, manager
from daprivatecoder.server import create_app

TOKEN = "window-token"


# ---------------------------------------------------------------------- the commands

def test_the_commands_run_the_app_as_it_runs_now(monkeypatch):
    text = commands.script("claude-private")
    assert text.startswith("#!/bin/sh\n# Written by DA Private Coder")
    assert f'exec {sys.executable} -I -m daprivatecoder claude-private "$@"' in text
    monkeypatch.setenv("APPIMAGE", "/home/u/Apps/DA Private Coder.AppImage")
    assert "exec '/home/u/Apps/DA Private Coder.AppImage' claude-private \"$@\"" in commands.script("claude-private")
    assert commands.script("daprivatecoder").endswith("exec '/home/u/Apps/DA Private Coder.AppImage' \"$@\"\n")


def test_installing_writes_ours_and_never_touches_someone_elses(monkeypatch, tmp_path):
    bin_dir = commands.bin_dir()
    bin_dir.mkdir(parents=True)
    theirs = tmp_path / "elsewhere/claude-private"
    theirs.parent.mkdir()
    theirs.write_text("#!/bin/sh\necho theirs\n")
    os.symlink(theirs, bin_dir / "claude-private")                   # a link to someone else's
    (bin_dir / "daprivatecoder").write_text("#!/bin/sh\necho mine\n")  # someone else's
    assert commands.state("claude-private") == "taken" and commands.state("daprivatecoder") == "taken"
    assert commands.install() == {"claude-private": "taken", "daprivatecoder": "taken"}
    assert (bin_dir / "claude-private").is_symlink() and theirs.read_text() == "#!/bin/sh\necho theirs\n"
    assert (bin_dir / "daprivatecoder").read_text() == "#!/bin/sh\necho mine\n"
    (bin_dir / "claude-private").unlink()
    assert commands.state("claude-private") == "missing"
    assert commands.install(["claude-private"]) == {"claude-private": "current"}
    assert os.access(bin_dir / "claude-private", os.X_OK)
    monkeypatch.setenv("APPIMAGE", "/moved/DAPrivateCoder.AppImage")    # the AppImage moved
    assert commands.state("claude-private") == "stale"
    commands.refresh()
    assert "/moved/DAPrivateCoder.AppImage" in (bin_dir / "claude-private").read_text()
    assert commands.state("daprivatecoder") == "taken"


def test_the_editor_runs_its_script_out_of_the_path(monkeypatch, tmp_path):
    monkeypatch.setenv("APPIMAGE", "/apps/DAPrivateCoder.AppImage")
    path = editor.wrapper_path()                                    # written now if it wasn't
    assert path == str(commands.wrapper_dir() / "claude-editor") and editor.profile_of(path) == editor.PER_FOLDER
    assert 'exec /apps/DAPrivateCoder.AppImage claude --folders "$@"' in Path(path).read_text()
    assert commands.state("claude-private") == "missing"            # the terminal's commands are another matter


# ---------------------------------------------------------------------- a terminal

def test_claude_code_opens_in_the_desktops_terminal_in_the_folder(tmp_path):
    found = {"gnome-terminal", "konsole", "xterm"}
    which = lambda name: f"/usr/bin/{name}" if name in found else None   # noqa: E731
    argv = launch.terminal_argv(["x"], {"XDG_CURRENT_DESKTOP": "KDE"}, which)
    assert argv[:2] == ["konsole", "-e"]
    assert launch.terminal_argv(["x"], {"XDG_CURRENT_DESKTOP": "X-Cinnamon"}, which)[:2] == ["gnome-terminal", "--"]
    assert launch.terminal_argv(["x"], {}, lambda n: None) is None
    started = []
    argv = launch.open_in_terminal(str(tmp_path), ["claude-private"], {"XDG_CURRENT_DESKTOP": "X-Cinnamon"}, which,
                                   popen=lambda a, **kw: started.append((a, kw)))
    assert argv[:4] == ["gnome-terminal", "--", "/bin/sh", "-c"] and argv[-2:] == [str(tmp_path), "claude-private"]
    # started where this process is, its shell going into the folder: never a wait on the folder's disk here
    assert "cwd" not in started[0][1] and started[0][1]["start_new_session"]
    with pytest.raises(launch.LaunchError, match="isn't a folder"):
        launch.open_in_terminal(str(tmp_path / "gone"), ["x"], {}, which, popen=lambda *a, **k: None)


def test_the_window_script_keeps_a_failed_session_open(tmp_path):
    import subprocess
    done = subprocess.run(launch.in_folder(str(tmp_path), ["sh", "-c", "pwd; exit 3"]), input="\n",
                          capture_output=True, text=True, timeout=10)
    assert done.stdout.startswith(str(tmp_path)) and "Claude Code ended (exit 3). Press Enter to close." in done.stdout


# ---------------------------------------------------------------------- the API the page drives

@pytest.fixture
def window(monkeypatch, tmp_path):
    started = []
    monkeypatch.setattr(launch.subprocess, "Popen", lambda argv, **kw: started.append((argv, kw)))
    monkeypatch.setattr(launch, "terminal_argv", lambda command, env=None, which=None: ["xterm", "-e", *command])
    monkeypatch.setattr("daprivatecoder.launcher.EXTENSION_DIRS", ())
    monkeypatch.setenv("PATH", str(tmp_path / "nothing"))
    settings = tmp_path / "VSCodium" / "settings.json"
    settings.parent.mkdir()
    settings.write_text('{\n    "editor.fontSize": 14 // mine\n}\n')
    monkeypatch.setattr(editor, "EDITORS", (("VSCodium", str(settings)),))
    quit_called = []
    app = create_app(TOKEN, manager.Manager(), on_quit=lambda: quit_called.append(1))
    return app, started, settings, quit_called


async def call(app, method, path, body=None, token=TOKEN):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1") as c:
        r = await c.request(method, path, headers={"X-Token": token} if token else {},
                            content=json.dumps(body) if body is not None else None)
        return r.status_code, (r.json() if r.headers.get("content-type", "").startswith("application/json") else r.text)


async def test_only_the_window_gets_in(window):
    app, *_ = window
    assert (await call(app, "GET", "/api/state", token="guess"))[0] == 403
    assert (await call(app, "GET", "/api/state", token=None))[0] == 403
    status, page = await call(app, "GET", "/")
    assert status == 200 and "Content-Security-Policy" in page
    assert (await call(app, "GET", "/static/app.js"))[0] == 200


def test_the_browser_is_opened_on_a_one_time_code_never_the_token(monkeypatch):
    """A browser's command line shows every user of this computer what it was opened with: it was the token
    (?t=…), which gave them the window for as long as it ran. (DA Vibe Manager's test, 41f957d.)"""
    from daprivatecoder import hostenv
    from daprivatecoder.app import browser_opener
    from daprivatecoder.server import Launches

    opened, launches = [], Launches()
    monkeypatch.setattr(hostenv, "_browsers", lambda url, env: [["xdg-open", url]])
    monkeypatch.setattr(hostenv, "_launch", lambda argv, env: opened.append(argv[-1]) or True)
    assert browser_opener(8123, launches)()
    assert browser_opener(8123, launches)()                    # a second launch: a code of its own
    assert all(u.startswith("http://127.0.0.1:8123/#c=") and "t=" not in u for u in opened)
    first, second = (u.split("#c=")[1] for u in opened)
    assert first != second and launches.take(second) and launches.take(first)
    assert not launches.take(first)                             # once
    # no browser to start (no BROWSER, no xdg-open): said (app.main prints the address)
    monkeypatch.setattr(hostenv, "_browsers", lambda url, env: [])
    assert not browser_opener(8123, launches)()


def test_a_launch_code_is_good_once_briefly_and_only_to_this_user(monkeypatch):
    from daprivatecoder import server as server_mod

    launches = server_mod.Launches()
    code = launches.new()
    assert not launches.take("guessed") and not launches.take(code + "x")
    monkeypatch.setattr(server_mod, "peer_uid", lambda peer, server: os.getuid() + 1)
    assert not launches.take(code, ("127.0.0.1", 40000), ("127.0.0.1", 8123))     # another user's process
    monkeypatch.setattr(server_mod, "peer_uid", lambda peer, server: os.getuid())
    assert launches.take(code, ("127.0.0.1", 40001), ("127.0.0.1", 8123))         # still this user's to use
    late = launches.new()
    monkeypatch.setattr(server_mod.time, "monotonic", lambda real=server_mod.time.monotonic: real() + server_mod.LAUNCH_SECONDS + 1)
    assert not launches.take(late)


def test_the_peer_of_a_loopback_connection_is_known_by_its_user():
    import socket

    from daprivatecoder.server import peer_uid

    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    client = socket.create_connection(server.getsockname())
    try:
        assert peer_uid(client.getsockname(), server.getsockname()) == os.getuid()
        assert peer_uid(("127.0.0.1", 1), server.getsockname()) is None
    finally:
        client.close()
        server.close()


async def test_the_page_exchanges_its_code_for_the_token_and_nothing_else_does():
    from daprivatecoder.server import Launches

    launches = Launches()
    page = create_app(TOKEN, manager.Manager(), launches=launches)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=page), base_url="http://127.0.0.1") as c:
        code = launches.new()
        r = await c.post("/api/launch", json={"code": code})
        assert r.status_code == 200 and r.json() == {"token": TOKEN}
        r = await c.post("/api/launch", json={"code": code})
        assert r.status_code == 403 and "used already" in r.json()["error"] and TOKEN not in r.text
        assert (await c.post("/api/launch", json={"code": "nope"})).status_code == 403
        assert (await c.post("/api/launch", content=b"x" * 2000)).status_code == 413     # nothing big read
        assert (await c.post("/api/launch", content=b"{")).status_code == 403
        assert (await c.get("/api/launch")).status_code == 405
    # without the codes to give (the app window's server), none is taken
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app(TOKEN, manager.Manager())),
                                 base_url="http://127.0.0.1") as c:
        assert (await c.post("/api/launch", json={"code": Launches().new()})).status_code == 403


def test_nothing_dropped_on_the_window_loads_in_its_place():
    """A dropped link or file was loaded in place of the page: every drop is cancelled, but for words
    dropped into a text field."""
    import re
    script = (Path(manager.__file__).parent / "web" / "app.js").read_text()
    assert re.search(r'for \(const kind of \["dragover", "drop"\]\) \{\s*document\.addEventListener\(kind, '
                     r'\(e\) => \{ if \(!intoField\(e\)\) e\.preventDefault\(\); \}\);', script)
    assert '!types.includes("Files")' in script


def test_the_page_takes_the_token_out_of_the_address_bar_and_exchanges_a_code_for_it():
    script = (Path(manager.__file__).parent / "web" / "app.js").read_text()
    assert 'sessionStorage.setItem("dpc-token"' in script and 'history.replaceState(null, "", "/")' in script
    assert "location.hash" in script and 'const LAUNCH = /(?:^#|&)c=([\\w-]+)/.exec(location.hash)' in script
    assert 'fetch("/api/launch", { method: "POST"' in script and "launchToken(LAUNCH).then" in script


def vibe_manager_has_nanogpt(tmp_path) -> None:
    """DA Vibe Manager's settings file, saying its provider NanoGPT's key was entered for NanoGPT's own address:
    which of its keys is NanoGPT's is read from there (creds.vibe_manager_key)."""
    folder = tmp_path / "config" / "davibemanager"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "config.toml").write_text('[[providers]]\nname = "NanoGPT"\nbase_url = "https://nano-gpt.com/api/v1"\n'
                                        'key_for = ["https://nano-gpt.com:443"]\n')


async def test_setting_it_up_from_the_window(window, ring, tmp_path):
    app, started, settings, quit_called = window
    status, st = await call(app, "GET", "/api/state")
    assert status == 200 and not any(st["ready"].values()) and st["key"]["stored"] is False
    assert st["config"]["profiles"]["private"]["model"] == "private/glm-5-3" and st["claude"]["error"]
    assert st["editors"] == [{"name": "VSCodium", "path": str(settings), "value": "", "state": "off", "mode": "",
                              "opens": False}]
    assert st["folders"] == {"list": [], "other": "", "error": ""} and st["sessions"] == []
    status, st = await call(app, "POST", "/api/key", {"key": "not a key"})
    assert status == 400 and "isn't an API key" in st["error"]
    ring.store[("davibemanager", "provider:NanoGPT")] = "sk-dvm"
    vibe_manager_has_nanogpt(tmp_path)
    st = (await call(app, "POST", "/api/key", {"from": "vibe-manager"}))[1]
    assert st["key"]["stored"] and st["key"]["ending"] == "-dvm"
    st = (await call(app, "POST", "/api/commands", {}))[1]
    assert {c["state"] for c in st["commands"].values()} == {"current"}
    st = (await call(app, "POST", "/api/editor", {"name": "VSCodium", "on": True}))[1]
    assert st["editors"][0]["state"] == "on" and "// mine" in settings.read_text()
    st = (await call(app, "POST", "/api/editor", {"name": "VSCodium", "on": False}))[1]
    assert st["editors"][0]["state"] == "off"
    st = (await call(app, "POST", "/api/key", {"clear": True}))[1]
    assert not st["key"]["stored"]
    await call(app, "POST", "/api/quit", {})
    assert quit_called == [1]


async def test_a_key_no_header_can_carry_is_refused_and_never_said(window, ring):
    """A key pasted with a line break or a zero-width space would be refused by the HTTP library in words
    quoting it whole: it isn't stored, and one stored before says what's wrong, not what it is."""
    app, *_ = window
    for key in ("sk-abc123\nsk-more", "sk-abc\u200b123", "sk-abcé123"):
        status, st = await call(app, "POST", "/api/key", {"key": key})
        assert status == 400 and "isn't an API key" in st["error"] and "abc" not in st["error"]
    assert ring.store == {}
    ring.store[("daprivatecoder", "nanogpt")] = "sk-abc\u200b123"
    st = (await call(app, "GET", "/api/state"))[1]
    assert not st["key"]["stored"] and "no API key has" in st["key"]["error"] and "abc" not in st["key"]["error"]


async def test_a_key_stored_in_the_window_is_kept_for_its_address_and_said_when_that_changes(window, ring, tmp_path):
    from dataclasses import replace

    from daprivatecoder import config

    app, *_ = window
    st = (await call(app, "POST", "/api/key", {"key": "sk-nano-123456"}))[1]
    assert st["key"]["stored"] and ring.store[("daprivatecoder", "nanogpt_origin")] == "https://nano-gpt.com:443"
    ring.store[("davibemanager", "provider:NanoGPT")] = "sk-dvm"
    vibe_manager_has_nanogpt(tmp_path)
    await call(app, "POST", "/api/key", {"from": "vibe-manager"})
    assert ring.store[("daprivatecoder", "nanogpt_origin")] == "https://nano-gpt.com:443"
    # NanoGPT's base_url edited by hand in the settings file: Setup says why the key isn't used, and asks for it
    config.save(replace(config.load(), base_url="https://other.example/api/v1"))
    st = (await call(app, "GET", "/api/state"))[1]
    assert not st["key"]["stored"] and "stored for https://nano-gpt.com," in st["key"]["error"]
    st = (await call(app, "POST", "/api/key", {"key": "sk-nano-123456"}))[1]
    assert st["key"]["stored"] and ring.store[("daprivatecoder", "nanogpt_origin")] == "https://other.example:443"


async def test_the_private_profile_is_changed_from_the_window_and_never_made_unprivate(window):
    app, *_ = window
    st = (await call(app, "POST", "/api/profile", {"profile": "private", "fields": {"model": "private/kimi-k3",
                                                                                     "web_search": "best"}}))[1]
    assert st["config"]["profiles"]["private"]["model"] == "private/kimi-k3"
    assert config.load().profile("private").web_search == "best"
    status, said = await call(app, "POST", "/api/profile", {"profile": "private", "fields": {"fast_model": "z-ai/glm-5.3"}})
    assert status == 400 and "isn't a NanoGPT Private Mode model" in said["error"]
    assert config.load().profile("private").fast_model == "private/deepseek-v4-1-flash-1214"
    status, said = await call(app, "POST", "/api/profile", {"profile": "private", "fields": {"web_search": "kagi"}})
    assert status == 400 and "web_search must be one of" in said["error"]
    assert (await call(app, "POST", "/api/theme", {"theme": "light"}))[0] == 200
    assert (await call(app, "GET", "/api/state"))[1]["theme"] == "light"


async def test_claude_code_is_opened_in_a_folder_and_the_folder_remembered(window, tmp_path):
    app, started, *_ = window
    project = tmp_path / "project"
    project.mkdir()
    st = (await call(app, "POST", "/api/open", {"folder": str(project)}))[1]
    argv, kw = started[-1]
    assert argv[:2] == ["xterm", "-e"] and argv[-6:] == [str(project), sys.executable, "-I", "-m", "daprivatecoder",
                                                         "claude-private"]
    assert "cwd" not in kw and "APPIMAGE" not in kw["env"]
    assert st["recent"] == [str(project)]
    status, said = await call(app, "POST", "/api/open", {"folder": str(tmp_path / "gone")})
    assert status == 400 and "isn't a folder" in said["error"]
    st = (await call(app, "POST", "/api/forget", {"folder": str(project)}))[1]
    assert st["recent"] == []
    status, said = await call(app, "POST", "/api/choose-folder", {})
    assert status == 400 and "Type the folder" in said["error"]           # no folder chooser in the browser


async def test_models_and_the_enclave_from_nanogpts_public_lists(window, monkeypatch):
    app, *_ = window

    async def listed(base_url, http=None):
        return ["private/glm-5-3", "private/kimi-k3"]

    async def caps(base_url, http=None):
        from daprivatecoder.llm import capabilities
        return capabilities.parse([{"id": "TEE/kimi-k3", "capabilities": {"vision": True, "tool_calling": True},
                                    "context_length": 1048576, "pricing": {"prompt": 3, "completion": 15,
                                    "cacheReadInputPer1kTokens": 0.0015, "currency": "USD", "unit": "per_million_tokens"}}])
    monkeypatch.setattr(manager, "list_private_models", listed)
    monkeypatch.setattr(manager.capabilities, "fetch_nanogpt", caps)
    models = (await call(app, "GET", "/api/models"))[1]["models"]
    kimi = next(m for m in models if m["id"] == "private/kimi-k3")
    assert kimi["vision"] and kimi["price"] == {"input": 3.15, "cache_read": 1.575, "output": 15.75}

    class Verified:
        class attestation:
            enclave, hardware, release_tag, release_digest = "inference.tinfoil.sh", "AMD SEV-SNP", "v0.0.170", "d" * 64
            latest_release, latest_checked, hpke_key_sha256 = "", True, "ab" * 32
            sealing, expires_at = "x25519", ""                  # the relay's key (private_mode.Attestation)
            summary = ("inference.tinfoil.sh runs tinfoilsh/confidential-model-router v0.0.170 (latest release); sealed "
                       "with X25519 (not post-quantum)")

    class Enclave:
        def __init__(self, relay, verifier=None):
            assert relay == "https://nano-gpt.com/api/v1/private/tinfoil"
            assert verifier is not None                 # its attestation given a limit (proxy.attesting_within)

        async def current(self):
            return Verified
    monkeypatch.setattr(manager, "Enclave", Enclave)
    att = (await call(app, "POST", "/api/check", {}))[1]["attestation"]
    assert att["hardware"] == "AMD SEV-SNP" and att["key_sha256"] == "ab" * 32
    assert (att["sealing"], att["post_quantum"]) == ("x25519", False)
    assert (await call(app, "GET", "/api/state"))[1]["attestation"]["release"] == "v0.0.170"


def test_the_command_opens_the_window_or_starts_claude_code(monkeypatch):
    opened, launched = [], []
    monkeypatch.setattr("daprivatecoder.app.main", lambda argv: opened.append(argv))
    monkeypatch.setattr(cli, "_launch", lambda prog, profile, args: launched.append((prog, profile, args)) or 0)
    assert cli.main([]) == 0 and cli.main(["--browser", "--port", "8790"]) == 0
    assert opened == [[], ["--browser", "--port", "8790"]]
    assert cli.main(["claude-private", "-p", "hi"]) == 0
    assert launched == [("claude-private", "private", ["-p", "hi"])]


# ---------------------------------------------------------------------- what the window says

async def test_usage_says_how_each_request_left_and_blanks_what_wasnt_counted(window, capsys):
    from daprivatecoder import usagelog
    log = usagelog.UsageLog(config.state_dir() / "requests.log", "s1")
    log.write("request", model="private/glm-5-3", sealed=True, status=200, usage={"input": 10, "cache_read": 90,
                                                                                    "output": 5, "cost": 0.001})
    log.write("request", model="z-ai/glm-5.3", sealed=False, status=200, usage={"input": 7, "output": 3})   # nano
    log.write("request", model="claude-opus-4", status=403, error="refused here")                         # never sent
    log.write("vision", model="private/deepseek-v4-1-flash", status=502, error="enclave down")
    log.write("search", mode="zero-retention", status="refused", reason="names this computer or holds a secret")
    log.write("search", mode="best", provider="kagi", status=200, results=8, cost=0.006)
    app, *_ = window
    rows = (await call(app, "GET", "/api/state"))[1]["usage"]["last"][::-1]
    assert [r["sent"] for r in rows] == ["sealed", "clear", "", "sealed", "", "clear"]
    assert [r["sealed"] for r in rows] == [True, False, False, True, False, False]
    assert (rows[0]["input"], rows[0]["cached"], rows[0]["output"]) == (100, 90, 5)
    assert all(rows[i][k] is None for i in (2, 3, 4, 5) for k in ("input", "cached", "output"))
    assert rows[5]["what"] == "Kagi" and rows[5]["results"] == 8 and rows[4]["what"] == ""
    assert rows[2]["error"] == "refused here" and rows[4]["error"].startswith("names this computer")

    import argparse
    assert cli._log(argparse.Namespace(n=10)) == 0
    lines = capsys.readouterr().out.splitlines()
    assert [line.split()[2] for line in lines[:6]] == ["sealed", "clear", "unsent", "sealed", "unsent", "clear"]


async def test_usage_says_what_each_tee_replys_check_found(window):
    """Each TEE request's row says how its reply's check came out (proxy.py's tee_reply lines, which name
    it by session and ref), and that it is being checked until then; no other row has one."""
    from daprivatecoder import usagelog
    s1 = usagelog.UsageLog(config.state_dir() / "requests.log", "s1")
    s2 = usagelog.UsageLog(config.state_dir() / "requests.log", "s2")
    s1.write("request", model="TEE/glm-5.3", tier="tee", status=200, ref="aa11", reply="checking")
    s2.write("request", model="TEE/glm-5.3", tier="tee", status=200, ref="aa11", reply="checking")   # another session's
    s1.write("request", model="TEE/kimi-k3", tier="tee", status=200, ref="bb22", reply="checking")
    s1.write("request", model="z-ai/glm-5.3", tier="standard", status=200)
    s1.write("vision", model="TEE/kimi-k3", tier="tee", status=200, ref="cc33", reply="checking")   # an image's description
    s1.write("tee_reply", of="cc33", model="TEE/kimi-k3", reply="verified")
    s1.write("tee_reply", of="aa11", model="TEE/glm-5.3", reply="failed")
    s1.write("tee_reply", of="bb22", model="TEE/kimi-k3", reply="unchecked", detail="the provider has no signature for this reply")
    app, *_ = window
    rows = (await call(app, "GET", "/api/state"))[1]["usage"]["last"][::-1]
    assert [(r["sent"], r.get("reply")) for r in rows] == [("tee", "failed"), ("tee", "checking"), ("tee", "unchecked"),
                                                           ("clear", None), ("tee", "verified")]
    assert rows[2]["reply_detail"] == "the provider has no signature for this reply"
    script = (Path(manager.__file__).parent / "web" / "app.js").read_text()
    for outcome in ("verified", "signed", "failed", "unchecked", "checking"):
        assert re.search(rf"^  {outcome}: \[", script, re.M), outcome
    import argparse
    import contextlib
    import io
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        assert cli._log(argparse.Namespace(n=10)) == 0
    lines = out.getvalue().splitlines()
    assert lines[0].endswith("reply ⚠ failed") and lines[1].endswith("reply checking")
    assert lines[2].endswith("reply ⚠ unchecked") and "reply" not in lines[3]
    assert "(vision)" in lines[4] and lines[4].endswith("reply verified")


async def test_a_tee_request_with_no_reply_to_check_is_never_said_to_be_checked_or_received(window, tmp_path, monkeypatch):
    """Refused, stopped or cut short, a TEE request has no reply to check: the proxy logged one as "checking" until
    Nov 11 2026, and the window said so of it for ever. Read now by the reply shown with it (SealedLore's, Nov 11
    2026): none, so it isn't shown to have reached the attested enclave. Running now has what was attested too."""
    from daprivatecoder import launcher, usagelog
    s1 = usagelog.UsageLog(config.state_dir() / "requests.log", "s1")
    s1.write("request", model="TEE/glm-5.3", tier="tee", status=402, ref="aa11", reply="checking",
             error="Error code: 402 - Insufficient balance")                        # logged so before Nov 11 2026
    s1.write("request", model="TEE/glm-5.3", tier="tee", status=502, ref="bb22", reply="checking", error="cut short")
    s1.write("request", model="TEE/glm-5.3", tier="tee", status=200, attested="gateway")      # stopped, logged now
    s1.write("request", model="TEE/glm-5.3", tier="tee", status=200, ref="cc33", reply="checking", attested="gateway")
    app, *_ = window
    rows = (await call(app, "GET", "/api/state"))[1]["usage"]["last"][::-1]
    assert [(r["sent"], r.get("reply")) for r in rows] == [("tee", None)] * 3 + [("tee", "checking")]
    import argparse
    import contextlib
    import io
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        assert cli._log(argparse.Namespace(n=10)) == 0
    lines = out.getvalue().splitlines()
    assert all(line.endswith("⚠ not shown to reach the attested enclave") for line in lines[:3])
    assert lines[3].endswith("reply checking")
    # Running now: the last request, its reply still being checked, attested as RedPill's gateway
    me = os.getpid()
    monkeypatch.setattr(launcher, "proxy_alive", lambda pid: pid == me)
    launcher.sessions_dir().mkdir(parents=True)
    launcher.session_file(me).write_text(json.dumps({"session": "s1", "profile": "tee", "kind": "tee",
                                                     "folder": str(tmp_path), "editors": [], "started": 1}))
    [s] = (await call(app, "GET", "/api/state"))[1]["sessions"]
    assert (s["last"]["sent"], s["last"]["reply"], s["last"]["attested"]) == ("tee", "checking", "gateway")


def test_enclave_checks_say_which_suite_each_key_seals_with(tmp_path):
    """The window's Enclave checks (manager.last_attestation): the suite each attested key seals with, post-quantum
    for Tinfoil V3's on the direct path, X25519 for NanoGPT's relay's, and for a line logged before Dec 2026, which
    names none (it was X25519 then on both paths); a V3 attestation also says until when it holds."""
    from daprivatecoder import config
    from daprivatecoder.usagelog import UsageLog
    log = UsageLog(config.state_dir() / "requests.log", "s1")
    log.write("attested", enclave="inference.tinfoil.sh", summary="older", key_sha256="a" * 64)
    log.write("attested", service="tinfoil", enclave="inference.tinfoil.sh", summary="older", key_sha256="b" * 64)
    m = manager.Manager()
    assert (m.last_attestation()["sealing"], m.last_attestation()["post_quantum"]) == ("x25519", False)
    assert m.last_attestation("tinfoil")["sealing"] == "x25519"
    log.write("attested", service="tinfoil", enclave="inference.tinfoil.sh", summary="v3", key_sha256="c" * 64,
              sealing="mlkem768-x25519", expires_at="2026-12-26T20:19:30Z")
    log.write("attested", enclave="inference.tinfoil.sh", summary="relay", key_sha256="d" * 64, sealing="x25519")
    tinfoil, relay = m.last_attestation("tinfoil"), m.last_attestation()
    assert (tinfoil["sealing"], tinfoil["post_quantum"], tinfoil["expires_at"]) == ("mlkem768-x25519", True,
                                                                                    "2026-12-26T20:19:30Z")
    assert (relay["summary"], relay["post_quantum"], relay["expires_at"]) == ("relay", False, None)


async def test_enclave_checks_say_what_was_attested_and_what_is_someones_word(window, monkeypatch):
    """A model RedPill serves is attested as its gateway, which passes each request on to the machine that runs the
    model, and that machine is the gateway's word; Chutes' instances sign no replies. Enclave checks said "partly
    verified" of either, and nothing of what had been attested (SealedLore's, Nov 11 2026: "always make clear to
    the user what is actually happening and if it is properly attested or not")."""
    from daprivatecoder import creds, proxy, usagelog
    from daprivatecoder.llm.tee import GPUS_LOOSE, OWN_ENCLAVE_UNCHECKED
    log = usagelog.UsageLog(config.state_dir() / "requests.log", "s1")
    log.write("attested_tee", model="TEE/kimi-k3", level="full", attested="instances", instances=4, shortfalls=[],
              summary="Intel TDX quote verified (4 instances, 32 GPUs verified by NVIDIA, Intel TCB UpToDate)")
    log.write("attested_tee", model="TEE/old", level="partial", shortfalls=["receipt keys not in the quote"],
              summary="partially verified: receipt keys not in the quote")       # logged before Nov 11 2026
    log.write("attested_tee", model="TEE/qwen3.8-27b", error="TEE/qwen3.8-27b's attestation couldn't be fetched")
    gateway = {"level": "partial", "attested": "gateway", "instances": 0, "gpus": 8, "tcb_status": "UpToDate",
               "shortfalls": [OWN_ENCLAVE_UNCHECKED, GPUS_LOOSE], "signing_address": "0xabc",
               "summary": f"partially verified: {OWN_ENCLAVE_UNCHECKED}, {GPUS_LOOSE} (8 GPUs verified by NVIDIA)"}
    monkeypatch.setattr(proxy, "attest_tee", lambda base, key, model: gateway)
    creds.set_key("sk-nano-123")
    app, *_ = window
    status, said = await call(app, "POST", "/api/check", {"model": "TEE/glm-5.3"})      # Check, in the window
    assert status == 200 and said["attestation"]["attested_as"] == "TEE gateway attested, only in part"
    rows = {a["model"]: a for a in (await call(app, "GET", "/api/state"))[1]["tee_attestations"]}
    glm = rows["TEE/glm-5.3"]
    assert glm["attested"] == "gateway" and glm["what"].startswith("Attested: RedPill's TEE gateway")
    assert "That machine isn't attested by DA Private Coder" in glm["what"] and "the gateway's word" in glm["what"]
    assert "passes NanoGPT's servers in the clear" in glm["what"]
    assert rows["TEE/kimi-k3"]["attested_as"] == "TEE attested" and "each of the 4 instances" in rows["TEE/kimi-k3"]["what"]
    assert rows["TEE/old"]["attested_as"] == "TEE attested, only in part" and rows["TEE/old"]["what"] == ""
    # what each shortfall costs, for its tooltip, an older entry's too (the cross-app standard, Nov 14 2026)
    from daprivatecoder.llm.tee import SHORTFALL_COSTS
    assert glm["costs"] == [SHORTFALL_COSTS[OWN_ENCLAVE_UNCHECKED], SHORTFALL_COSTS[GPUS_LOOSE]]
    assert rows["TEE/old"]["costs"] == [SHORTFALL_COSTS["receipt keys not in the quote"]]
    assert rows["TEE/kimi-k3"]["costs"] == []
    assert "attested_as" not in rows["TEE/qwen3.8-27b"] and rows["TEE/qwen3.8-27b"]["error"]
    from daprivatecoder.usagelog import read
    logged = [r for r in read(config.state_dir() / "requests.log") if r.get("model") == "TEE/glm-5.3"]
    assert logged[-1]["attested"] == "gateway" and logged[-1]["shortfalls"] == [OWN_ENCLAVE_UNCHECKED, GPUS_LOOSE]


async def test_naming_a_tee_replys_provider_is_switched_in_the_window_and_said_beside_its_mark(window):
    """Enclave checks' switch (off by default, its note beside it) saves the settings file, which every running
    session's proxy reads before each TEE reply's check. Usage and Running now carry who ran the model as the
    reply's check found it (RedPill's word), and `daprivatecoder log` says it too."""
    import argparse
    import contextlib
    import io

    from daprivatecoder import usagelog
    app, *_ = window
    st = (await call(app, "GET", "/api/state"))[1]
    assert st["config"]["tee_name_upstreams"] is False and st["tee_upstreams_note"] == config.TEE_UPSTREAMS_NOTE
    st = (await call(app, "POST", "/api/tee-names", {"on": True}))[1]
    assert st["config"]["tee_name_upstreams"] is True and config.names_upstreams() is True
    assert (await call(app, "POST", "/api/tee-names", {"on": "yes"}))[0] == 400
    st = (await call(app, "POST", "/api/tee-names", {"on": False}))[1]
    assert st["config"]["tee_name_upstreams"] is False and config.names_upstreams() is False
    s1 = usagelog.UsageLog(config.state_dir() / "requests.log", "s1")
    s1.write("request", model="TEE/glm-5.3-flash", tier="tee", status=200, ref="aa11", reply="checking", attested="gateway")
    up = {"name": "fortanix-272", "label": "Fortanix", "words": "Run by Fortanix (as GLM-5.3-Flash): RedPill's record …"}
    s1.write("tee_reply", of="aa11", model="TEE/glm-5.3-flash", reply="verified", upstream=up)
    (row,) = (await call(app, "GET", "/api/state"))[1]["usage"]["last"]
    assert row["reply"] == "verified" and row["reply_upstream"] == up
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        assert cli._log(argparse.Namespace(n=10)) == 0
    assert out.getvalue().splitlines()[0].endswith("reply verified · run by Fortanix")


async def test_an_editor_on_another_programs_wrapper_is_left_as_it_is(window, capsys):
    app, started, settings, _ = window
    assert [editor.owner(v) for v in (None, "", "/home/u/.local/bin/claude-private", "/opt/wrap", 3)] == \
        ["", "", "ours", "other", "other"]
    st = (await call(app, "POST", "/api/editor", {"name": "VSCodium", "on": True}))[1]
    assert st["editors"][0]["state"] == "on" and "// mine" in settings.read_text()
    assert editor.current(settings) == str(commands.wrapper_dir() / "claude-editor")
    assert cli.main(["editor", "status"]) == 0
    assert "VSCodium: on (DA Private Coder: each folder as chosen" in capsys.readouterr().out
    settings.write_text('{"claudeCode.claudeProcessWrapper": "/opt/wrap"}')
    status, said = await call(app, "POST", "/api/editor", {"name": "VSCodium", "on": True})
    assert status == 400 and "another program" in said["error"] and editor.current(settings) == "/opt/wrap"


async def test_tee_and_standard_sessions_from_the_window(window, ring, monkeypatch, tmp_path):
    app, started, settings, _ = window
    ring.store[("daprivatecoder", "nanogpt")] = "sk-nano"
    project = tmp_path / "project"
    project.mkdir()
    # Start opens what was chosen last
    st = (await call(app, "POST", "/api/start", {"session": "tee"}))[1]
    assert st["start"] == "tee" and (await call(app, "POST", "/api/start", {"session": "secret"}))[0] == 400
    await call(app, "POST", "/api/open", {"folder": str(project), "profile": "tee"})
    assert started[-1][0][-3:] == ["claude", "--profile", "tee"]
    # the editor runs DA Private Coder's script, kept out of the PATH, as each folder says
    st = (await call(app, "POST", "/api/editor", {"name": "VSCodium", "on": True}))[1]
    wrapper = commands.wrapper_dir() / "claude-editor"
    assert st["editors"][0]["state"] == "on" and st["editors"][0]["mode"] == editor.PER_FOLDER
    assert editor.current(settings) == str(wrapper) and 'claude --folders "$@"' in wrapper.read_text()
    monkeypatch.setenv("APPIMAGE", "/moved/DAPrivateCoder.AppImage")             # the AppImage moved: it follows
    commands.refresh()
    assert "exec /moved/DAPrivateCoder.AppImage claude --folders" in wrapper.read_text()
    # a standard profile on OpenRouter: its own key, a host for a model
    await call(app, "POST", "/api/profile", {"profile": "standard", "fields": {"provider": "openrouter"}})
    st = (await call(app, "GET", "/api/state"))[1]
    assert st["provider_key"]["provider"] == "openrouter" and not st["provider_key"]["stored"]
    assert st["ready"]["tee"] is False and st["ready"]["standard"] is False             # no Claude Code here
    st = (await call(app, "POST", "/api/key", {"key": "sk-or-1234", "provider": "openrouter"}))[1]
    assert st["provider_key"]["stored"] and ring.store[("daprivatecoder", "openrouter")] == "sk-or-1234"
    assert ring.store[("daprivatecoder", "nanogpt")] == "sk-nano"
    route = {"priority": "host", "host": "parasail/fp8", "host_name": "Parasail", "fp8": True}
    st = (await call(app, "POST", "/api/route", {"profile": "standard", "model": "z-ai/glm-5.3", "route": route}))[1]
    assert st["config"]["profiles"]["standard"]["routes"]["z-ai/glm-5.3"]["host"] == "parasail/fp8"
    assert config.load().profile("standard").routes["z-ai/glm-5.3"]["priority"] == "host"
    status, said = await call(app, "POST", "/api/route", {"profile": "standard", "model": "z-ai/glm-5.3",
                                                         "route": {"priority": "speed"}})
    assert status == 400 and "one of: auto, latency" in said["error"]          # OpenRouter has no "speed"
    st = (await call(app, "POST", "/api/route", {"profile": "standard", "model": "z-ai/glm-5.3", "route": None}))[1]
    assert st["config"]["profiles"]["standard"]["routes"] == {}
    status, said = await call(app, "POST", "/api/route", {"profile": "tee", "model": "TEE/glm-5.3", "route": route})
    assert status == 400 and "can't be given a route" in said["error"]
    await call(app, "POST", "/api/route", {"profile": "standard", "model": "z-ai/glm-5.3", "route": route})
    st = (await call(app, "POST", "/api/profile", {"profile": "standard", "fields": {"provider": "nanogpt"}}))[1]
    assert st["config"]["profiles"]["standard"]["routes"] == {}                # another provider's hosts: gone
    # a custom provider: https, or local
    status, said = await call(app, "POST", "/api/profile", {"profile": "standard", "fields": {
        "provider": "custom", "base_url": "http://llm.example.com/v1"}})
    assert status == 400 and "https" in said["error"]
    st = (await call(app, "POST", "/api/profile", {"profile": "standard", "fields": {
        "provider": "custom", "base_url": "https://llm.example.com/v1"}}))[1]
    assert st["provider_key"]["provider"] == "custom" and st["config"]["profiles"]["standard"]["base_url"] == \
        "https://llm.example.com/v1"


async def test_each_profiles_models_come_from_its_provider(window, monkeypatch):
    app, *_ = window
    from daprivatecoder.llm import capabilities

    async def nanogpt(base_url, http=None):
        return capabilities.parse([
            {"id": "TEE/kimi-k3", "capabilities": {"vision": True, "tool_calling": True}},
            {"id": "TEE/llama3-3-70b", "capabilities": {"vision": False, "tool_calling": False}},
            {"id": "z-ai/glm-5.3", "capabilities": {"tool_calling": True}, "subscription": {"included": True},
             "pricing": {"prompt": 1.4, "completion": 4.4, "currency": "USD", "unit": "per_million_tokens"}},
            {"id": "flux/image", "capabilities": {"tool_calling": False}}])
    monkeypatch.setattr(manager.capabilities, "fetch_nanogpt", nanogpt)
    tee = (await call(app, "GET", "/api/models?profile=tee"))[1]["models"]
    assert [m["id"] for m in tee] == ["TEE/kimi-k3", "TEE/llama3-3-70b"] and tee[1]["tools"] is False
    assert not any(m["routable"] for m in tee)
    standard = (await call(app, "GET", "/api/models?profile=standard"))[1]["models"]
    assert [m["id"] for m in standard] == ["TEE/kimi-k3", "z-ai/glm-5.3"]       # the ones that take tool calls
    glm = standard[1]
    assert glm["included"] and glm["routable"] and glm["price"] == {"input": 1.4, "cache_read": 1.4, "output": 4.4}

    async def hosts(provider, base_url, model, http=None):
        assert (provider, base_url, model) == ("nanogpt", "https://nano-gpt.com/api/v1", "z-ai/glm-5.3")
        return {"model": model, "supported": True, "auto": {}, "hosts": [{"id": "parasail", "name": "Parasail"}]}
    monkeypatch.setattr(manager.routes, "fetch_hosts", hosts)
    listed = (await call(app, "POST", "/api/hosts", {"profile": "standard", "model": "z-ai/glm-5.3"}))[1]
    assert listed["hosts"][0]["id"] == "parasail"


async def test_a_password_in_a_providers_address_is_kept_in_the_keyring_and_never_said(window, ring, monkeypatch):
    """The Address field keeps what was typed; the settings file and whatever the window says of it
    don't: the password is in the keyring (config.py)."""
    app, *_ = window
    typed = "https://bob:hunter2@llm.example/v1"
    st = (await call(app, "POST", "/api/profile", {"profile": "standard",
                                                   "fields": {"provider": "custom", "base_url": typed}}))[1]
    p = st["config"]["profiles"]["standard"]
    assert p["base_url"] == typed and p["base_url_shown"] == "https://…@llm.example/v1"
    assert "hunter2" not in config.config_path().read_text()
    assert ring.store[("daprivatecoder", "profiles.standard.base_url_with_password")] == typed
    # the server refusing its list of models: httpx's error names the URL it was for, password and all
    import httpx
    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda *a, **kw: real(*a, **{
        "transport": httpx.MockTransport(lambda r: httpx.Response(401, json={"error": "who?"})), **kw}))
    status, said = await call(app, "GET", "/api/models?profile=standard&fresh=1")
    assert status >= 400 and "hunter2" not in said["error"] and "llm.example" in said["error"]


async def test_opening_a_folder_leaves_the_windows_on_folders_inside_it_as_they_are(window, tmp_path, monkeypatch):
    """The folder that holds every project, opened as Private from Start, turned each project's window Private too
    (Dec 31 2026). One listed with the folders inside it keeps them, and that is said."""
    from daprivatecoder import folders
    app, *_ = window
    monkeypatch.setattr(editor, "open_command", lambda name: ["/usr/bin/codium"])
    monkeypatch.setattr("subprocess.Popen", lambda argv, **kw: None)
    everything, chosen, other = tmp_path / "docs", tmp_path / "docs" / "chosen", tmp_path / "docs" / "other"
    chosen.mkdir(parents=True), other.mkdir()

    def runs(folder):
        return folders.choice(folders.load(), str(folder))[0]
    await call(app, "POST", "/api/open-editor", {"name": "VSCodium", "folder": str(chosen), "profile": "standard"})
    st = (await call(app, "POST", "/api/open-editor", {"name": "VSCodium", "folder": str(everything), "profile": "private"}))[1]
    assert st["opened_with_inside"] is False
    assert (runs(everything), runs(chosen), runs(other)) == ("private", "standard", "")
    # Claude Code's worktrees in a folder are that folder's: a private project's never run as usual
    assert runs(everything / ".claude" / "worktrees" / "fix") == "private" and runs(everything / ".claude") == ""
    # what every other folder runs, changed, leaves how each is listed
    await call(app, "POST", "/api/folder", {"other": "tee"})
    assert (runs(everything), runs(other)) == ("private", "tee")
    await call(app, "POST", "/api/folder", {"other": ""})
    # ticked in the list, it reaches them, and opening it again leaves it so, and says so
    await call(app, "POST", "/api/folder", {"folder": str(everything), "profile": "private", "only": False})
    assert runs(other) == "private"
    body = {"name": "VSCodium", "folder": str(everything), "profile": "tee"}
    pending = (await call(app, "POST", "/api/open-editor", body))[1]
    assert pending["confirm_scope"] == {"folder": str(everything), "previous": "private", "profile": "tee"}
    assert runs(other) == "private"
    st = (await call(app, "POST", "/api/open-editor", {**body, "confirmation": pending["confirm_scope"]}))[1]
    assert st["folder_inheritance"][str(chosen)] == ["tee", str(everything)]
    assert st["opened_with_inside"] is True and (runs(other), runs(chosen)) == ("tee", "standard")
    # taken off the list and opened anew, it is on its own again; added in the list, with those inside, as before
    await call(app, "POST", "/api/folder", {"folder": str(everything), "profile": ""})
    assert runs(other) == "" and folders.load().only == {str(chosen)}
    await call(app, "POST", "/api/folder", {"folder": str(everything), "profile": "private"})
    assert runs(other) == "private"


def test_a_folders_file_from_before_reaches_the_folders_inside_as_it_did(ring):
    from daprivatecoder import cli, folders
    folders.path().parent.mkdir(parents=True, exist_ok=True)
    folders.path().write_text('{"folders": {"/p": "private"}, "other": ""}')
    assert folders.load().only == frozenset() and folders.choice(folders.load(), "/p/in", resolved=True)[0] == "private"
    folders.save(folders.load())
    assert folders.choice(folders.load(), "/p/in", resolved=True)[0] == "private"
    # and the command says which it is
    here = str(folders.path().parent)
    assert cli.main(["editor", "folder", here, "private", "--only"]) == 0 and folders.load().only == {here}
    assert cli.main(["editor", "folder", here, "tee"]) == 0 and folders.load().only == {here}
    assert cli.main(["editor", "folder", here, "tee", "--no-only"]) == 0 and not folders.load().only
    folders.path().write_text('{"folders": {}, "other": "", "only": "/p"}')
    with pytest.raises(folders.FoldersError):
        folders.load()


async def test_some_folders_on_da_private_coder_in_the_editor_the_rest_as_usual(window, tmp_path, monkeypatch):
    """Windows can differ: a folder chosen runs on its kind of session in the editor, any other as
    usual (or as `other` says); Open in VSCodium chooses the folder, switches the editor on, opens it."""
    from daprivatecoder import folders, gate
    app, started, settings, _ = window
    private, tee = tmp_path / "secret-project", tmp_path / "work"
    private.mkdir(), tee.mkdir()
    (private / "sub").mkdir()
    opened = []
    monkeypatch.setattr(editor, "open_command", lambda name: ["/usr/bin/codium"])
    monkeypatch.setattr("subprocess.Popen", lambda argv, **kw: opened.append((argv, kw)))
    st = (await call(app, "POST", "/api/open-editor", {"name": "VSCodium", "folder": str(private), "profile": "private"}))[1]
    assert opened[-1][0] == ["/usr/bin/codium", str(private)] and opened[-1][1]["start_new_session"]
    assert st["editors"][0]["state"] == "on" and st["folders"]["list"] == [
        {"folder": str(private), "profile": "private", "only": True}] and st["opened_with_inside"] is False
    assert folders.choice(folders.load(), str(private / "sub")) == ("", "")        # opened: that folder alone
    st = (await call(app, "POST", "/api/folder", {"folder": str(private), "profile": "private", "only": False}))[1]
    st = (await call(app, "POST", "/api/folder", {"folder": str(tee), "profile": "tee"}))[1]
    assert [f["profile"] for f in st["folders"]["list"]] == ["private", "tee"]
    f = folders.load()
    assert folders.choice(f, str(private / "sub")) == ("private", str(private))     # a folder inside counts
    assert folders.choice(f, str(tee)) == ("tee", str(tee))
    assert folders.choice(f, str(tmp_path)) == ("", "")                            # any other: Claude as usual
    st = (await call(app, "POST", "/api/folder", {"other": "standard"}))[1]
    assert st["folders"]["other"] == "standard" and folders.choice(folders.load(), "/")[0] == "standard"
    status, said = await call(app, "POST", "/api/folder", {"folder": str(tmp_path / "gone"), "profile": "private"})
    assert status == 400 and "isn't a folder" in said["error"]
    st = (await call(app, "POST", "/api/folder", {"folder": str(tee), "profile": ""}))[1]
    assert [f["folder"] for f in st["folders"]["list"]] == [str(private)]

    # a session the editor started in a folder stops once that folder says otherwise, or the switch is off
    g = gate.Gate("private", [("VSCodium", settings)], str(private / "sub"))
    monkeypatch.setattr(gate, "window_open", lambda: True)
    assert g.why() == ""
    await call(app, "POST", "/api/folder", {"folder": str(private), "profile": "tee"})
    assert "now runs DA Private Coder's TEE sessions in VSCodium" in g.why()
    await call(app, "POST", "/api/folder", {"folder": str(private), "profile": ""})
    await call(app, "POST", "/api/folder", {"other": ""})
    assert "now runs Claude as usual in VSCodium" in g.why()
    await call(app, "POST", "/api/folder", {"folder": str(private), "profile": "private"})
    assert g.why() == ""
    await call(app, "POST", "/api/editor", {"name": "VSCodium", "on": False})
    assert "switched off for VSCodium" in g.why()
    monkeypatch.setattr(gate, "window_open", lambda: False)
    assert g.why().startswith("DA Private Coder is closed, so nothing was sent")


async def test_the_window_lists_the_sessions_running_now_and_where_their_requests_went(window, tmp_path, monkeypatch):
    from daprivatecoder import launcher
    from daprivatecoder.usagelog import UsageLog
    app, *_ = window
    me = os.getpid()
    monkeypatch.setattr(launcher, "proxy_alive", lambda pid: pid == me)
    launcher.sessions_dir().mkdir(parents=True)
    launcher.session_file(me).write_text(json.dumps({"session": "s1", "profile": "private", "kind": "private",
                                                     "folder": str(tmp_path), "editors": [], "started": 1}))
    launcher.session_file(1).write_text(json.dumps({"session": "gone", "profile": "tee"}))   # its proxy has ended
    log = UsageLog(config.state_dir() / "requests.log", "s1")
    log.write("request", model="private/kimi-k3", tier="private", sealed=True, status=200)
    st = (await call(app, "GET", "/api/state"))[1]
    [s] = st["sessions"]
    assert s["pid"] == me and s["kind"] == "private" and s["folder"] == str(tmp_path) and s["editor"] == ""
    assert s["last"]["model"] == "private/kimi-k3" and s["last"]["sent"] == "sealed" and s["last"]["status"] == 200
    assert s["stops"].startswith("DA Private Coder is closed")       # this test holds no window open


async def test_where_claude_code_compacts_is_saved_from_the_window(window):
    app, *_ = window
    st = (await call(app, "POST", "/api/profile", {"profile": "private", "fields": {"context": 400000}}))[1]
    assert st["config"]["profiles"]["private"]["context"] == 400000 and config.load().profile("private").context == 400000
    status, said = await call(app, "POST", "/api/profile", {"profile": "private", "fields": {"context": 123}})
    assert status == 400 and "200000, 400000, 1000000" in said["error"]


async def test_a_sessions_refused_requests_are_said_apart_from_its_answers(window, tmp_path, monkeypatch):
    """A request refused here went nowhere: shown as a session's "last request", Claude Code's ask for the model a
    conversation began on (when it summarised itself) read as calls to Claude (Nov 2026). Running now says what the
    session runs, its last answer, and the requests refused since, apart; one answered after clears them."""
    from daprivatecoder import launcher
    from daprivatecoder.usagelog import UsageLog
    app, *_ = window
    me = os.getpid()
    monkeypatch.setattr(launcher, "proxy_alive", lambda pid: pid == me)
    launcher.sessions_dir().mkdir(parents=True)
    launcher.session_file(me).write_text(json.dumps({"session": "s1", "profile": "standard", "kind": "standard",
                                                     "folder": str(tmp_path), "editors": [], "started": 1,
                                                     "began_on": "claude-opus-5-5"}))
    log = UsageLog(config.state_dir() / "requests.log", "s1")
    log.write("session", profile="standard", provider="nanogpt",
              models=["z-ai/glm-5.3", "moonshotai/kimi-k3", "z-ai/glm-5.3-flash"])
    log.write("request", model="z-ai/glm-5.3", tier="standard", provider="nanogpt", status=200)
    for _ in range(2):
        log.write("request", model="claude-opus-5-5", status=400, error="claude-opus-5-5 is one of Claude's own models")
    [s] = (await call(app, "GET", "/api/state"))[1]["sessions"]
    assert s["provider"] == "nanogpt" and s["models"] == ["z-ai/glm-5.3", "moonshotai/kimi-k3", "z-ai/glm-5.3-flash"]
    assert s["began_on"] == "claude-opus-5-5" and s["answered"]["model"] == "z-ai/glm-5.3"
    assert s["refused"]["count"] == 2 and s["refused"]["models"] == ["claude-opus-5-5"] and s["refused"]["sent"] == ""
    assert s["last"]["model"] == "claude-opus-5-5"            # as before: the last request, whatever became of it
    log.write("request", model="z-ai/glm-5.3", tier="standard", provider="nanogpt", status=200)
    [s] = (await call(app, "GET", "/api/state"))[1]["sessions"]
    assert s["refused"] is None and s["answered"]["model"] == "z-ai/glm-5.3"


async def test_a_key_box_stores_the_key_for_its_own_tabs_server(window, ring):
    """Each kind of session may run on a provider of your own at its own address. Every tab's key box posted no
    tab, so the key was stored for the standard one's server: the TEE tab's key went to that server, and the TEE
    one's still had none (until Nov 2026)."""
    from daprivatecoder import config
    app, *_ = window
    config.config_path().parent.mkdir(parents=True, exist_ok=True)
    config.config_path().write_text(
        'base_url = "https://nano-gpt.com/api/v1"\n'
        '[profiles.standard]\nkind = "standard"\nprovider = "custom"\nbase_url = "https://my-server.example.com/v1"\n'
        'model = "my-model"\n'
        '[profiles.tee]\nkind = "tee"\nprovider = "custom"\nbase_url = "https://llm.chutes.ai/v1"\n'
        'model = "zai-org/GLM-5.2-TEE"\n')
    await call(app, "POST", "/api/key", {"key": "sk-my-server", "provider": "custom", "profile": "standard"})
    st = (await call(app, "POST", "/api/key", {"key": "cpk-chutes", "provider": "custom", "profile": "tee"}))[1]
    assert st["provider_keys"]["tee"]["stored"] and st["provider_keys"]["standard"]["stored"]
    assert ring.store[("daprivatecoder", "custom:my-server.example.com")] == "sk-my-server"
    assert ring.store[("daprivatecoder", "custom:llm.chutes.ai")] == "cpk-chutes"
    st = (await call(app, "POST", "/api/key", {"clear": True, "provider": "custom", "profile": "tee"}))[1]
    assert not st["provider_keys"]["tee"]["stored"] and st["provider_keys"]["standard"]["stored"]
    status, st = await call(app, "POST", "/api/key", {"key": "sk-x", "provider": "custom", "profile": "nope"})
    assert status == 400 and "no kind of session" in st["error"]


def test_two_settings_changed_at_once_are_both_kept():
    """Each change reads the settings file, changes it and writes it whole, and the server answers each request on a
    thread of its own: Effort on one tab and Context on another, changed in quick succession, both read the file as it
    was, and the second written took the first back out (until Nov 2026)."""
    import threading
    m = manager.Manager()
    efforts, contexts = ("low", "medium", "high", "max"), config.CONTEXTS
    for i in range(12):
        effort, context = efforts[i % 4], contexts[i % 3]
        m.save_profile("tee", {"reasoning": efforts[(i + 1) % 4]})
        m.save_profile("private", {"context": contexts[(i + 1) % 3]})
        both = threading.Barrier(2)

        def change(name, fields):
            both.wait()
            m.save_profile(name, fields)
        threads = [threading.Thread(target=change, args=("tee", {"reasoning": effort})),
                   threading.Thread(target=change, args=("private", {"context": context}))]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        cfg = config.load()
        assert (cfg.profile("tee").reasoning, cfg.profile("private").context) == (effort, context), i


async def test_a_list_of_models_that_cant_be_read_says_why_in_words(window, monkeypatch):
    """A provider of your own that never answered was "ConnectTimeout: " (httpx's timeouts say nothing), and one that
    answered with a page rather than a list, a JSON parser's complaint (until Nov 2026)."""
    import httpx
    app, *_ = window
    await call(app, "POST", "/api/profile", {"profile": "standard", "fields": {
        "provider": "custom", "base_url": "https://my-server.example.com/v1", "model": "my-model"}})
    answers = []

    async def get(self, url, **kw):
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer
    monkeypatch.setattr(httpx.AsyncClient, "get", get)
    answers += [httpx.ConnectTimeout(""), httpx.ConnectError("[Errno 111] Connection refused"),
                httpx.Response(200, content=b"<html>Welcome</html>")]
    said = []
    for _ in range(3):
        status, body = await call(app, "GET", "/api/models?profile=standard&fresh=1")
        said.append((status, body["error"]))
    assert said == [(400, "https://my-server.example.com/v1 didn't answer in time when asked for its models."),
                    (400, "https://my-server.example.com/v1 couldn't be reached to ask for its models."),
                    (400, "https://my-server.example.com/v1 didn't answer with a list of models.")]


async def test_the_colours_chosen_come_back_in_the_state_the_page_is_drawn_from(window):
    """The theme's answer was {"ok": true}: the page, drawn again from the state it had, took the colours back until
    its next look 20 s later (until Nov 2026)."""
    app, *_ = window
    status, st = await call(app, "POST", "/api/theme", {"theme": "light"})
    assert status == 200 and st["theme"] == "light" and st["version"]
    text = (Path(manager.__file__).parent / "web" / "app.js").read_text(encoding="utf-8")
    assert "S.state.theme = e.target.value; applyTheme(e.target.value);" in text


async def test_a_folder_opened_is_remembered_once_and_an_address_refused_is_said_as_typed(window, tmp_path):
    """A folder opened as "~/project/" and as "~/project" was in Recent folders twice; and an address refused in
    Settings began with the settings file's path and "[profiles.standard]: base_url" (until Nov 2026)."""
    app, *_ = window
    project = Path(os.environ["HOME"]) / "project"
    project.mkdir()
    await call(app, "POST", "/api/open", {"folder": "~/project/"})
    st = (await call(app, "POST", "/api/open", {"folder": "~/project"}))[1]
    assert st["recent"] == [str(project)]
    for typed, said in (("http://example.com/v1", "That address uses plain http to example.com, which isn't on this "
                                                  "machine"),
                        ("", "Give your provider's address first.")):
        status, body = await call(app, "POST", "/api/profile", {"profile": "standard", "fields": {
            "provider": "custom", "base_url": typed}})
        assert status == 400 and body["error"].startswith(said), body


def test_in_the_browser_the_signals_that_end_the_app_stop_its_server_first():
    """Ctrl+C was a KeyboardInterrupt in the main thread's join of the server's thread, which Python 3.12 then
    takes for ended: the process left with that thread killed and the server's shutdown never run; SIGTERM and
    SIGHUP had no handler at all (until Nov 2026; DA Toolkit's stop_on_signals). A second signal stops at once."""
    import os
    import signal as signals
    from types import SimpleNamespace

    from daprivatecoder import app as app_mod
    before = {sig: signals.getsignal(sig) for sig in (signals.SIGINT, signals.SIGTERM, signals.SIGHUP)}
    try:
        for sig in before:
            server = SimpleNamespace(should_exit=False, force_exit=False)
            app_mod.stop_on_signals(server)
            os.kill(os.getpid(), sig)
            assert server.should_exit and not server.force_exit
            os.kill(os.getpid(), sig)
            assert server.force_exit
    finally:
        for sig, handler in before.items():
            signals.signal(sig, handler)


def test_the_window_opens_large_enough_for_the_dashboard_and_never_larger_than_the_screen():
    """All of it on one screen (style.css: side by side from 1100 wide); on a smaller screen, what fits it."""
    from daprivatecoder.app import MIN_SIZE, SCREEN_MARGIN, WINDOW_SIZE, window_size
    assert window_size((1920, 1080)) == window_size((2560, 1440)) == WINDOW_SIZE
    assert window_size((1366, 768)) == (1366 - SCREEN_MARGIN[0], 768 - SCREEN_MARGIN[1])
    assert window_size((320, 400)) == MIN_SIZE
    css = (Path(manager.__file__).parent / "web" / "style.css").read_text(encoding="utf-8")
    wide = int(re.search(r"@media \(min-width: (\d+)px\) \{\n  \.narrow-only", css).group(1))
    assert wide < 1366 - SCREEN_MARGIN[0] < WINDOW_SIZE[0]
