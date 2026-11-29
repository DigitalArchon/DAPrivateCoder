"""Nothing in DA Private Coder waits without a limit, and the user stays in control (the author's rule for every public
app, Nov 2026): a keyring that doesn't answer, a folder on a network share that has gone, an attestation that never
ends, a quit with work still under way. Each test here failed before its fix."""

from __future__ import annotations

import threading
import time

import keyring
import pytest

from daprivatecoder import config, creds

from conftest import MemoryKeyring


class StuckKeyring(MemoryKeyring):
    """A keyring that doesn't answer until `answer` is set (locked, its prompt shown to nobody), counting the calls
    it was asked."""

    def __init__(self):
        super().__init__()
        self.answer = threading.Event()
        self.asked = 0

    def get_password(self, service, username):
        self.asked += 1
        self.answer.wait(30)
        return super().get_password(service, username)

    def set_password(self, service, username, password):
        self.asked += 1
        self.answer.wait(30)
        super().set_password(service, username, password)


@pytest.fixture
def stuck(monkeypatch):
    """A keyring that hangs, given 0.3 s to answer; let go of (and its thread idle again) after the test."""
    monkeypatch.setattr(creds, "ANSWER_SECONDS", 0.3, raising=False)
    ring = StuckKeyring()
    keyring.set_keyring(ring)
    yield ring
    ring.answer.set()
    for _ in range(200):
        if getattr(creds, "_current", None) is None:
            break
        time.sleep(0.01)


def waited(fn) -> float:
    started = time.monotonic()
    try:
        fn()
    except creds.KeyringUnavailable:
        pass
    return time.monotonic() - started


# ---------------------------------------------------------------------- the keyring

def test_a_keyring_that_doesnt_answer_is_taken_as_locked_and_the_calls_after_it_fail_at_once(stuck):
    with pytest.raises(creds.NotAnswering, match="didn't answer in 0.3 seconds"):
        creds.get_key("nanogpt", "https://nano-gpt.com/api/v1")
    # while that call is still waiting, the next ones don't wait behind it
    assert waited(lambda: creds.get_key("nanogpt")) < 0.1
    assert waited(lambda: creds.set_key("sk-new")) < 0.1
    assert stuck.asked == 1
    # once it answers (its password given), it is asked again, as before
    stuck.answer.set()
    for _ in range(100):
        if getattr(creds, "_current", None) is None:
            break
        time.sleep(0.01)
    creds.set_key("sk-new")
    assert creds.get_key("nanogpt") == "sk-new"


def test_a_call_given_up_before_its_turn_came_is_never_made_late(stuck):
    first = threading.Thread(target=lambda: waited(lambda: creds.get_key("nanogpt")))
    first.start()
    time.sleep(0.1)
    # asked while the first is still within its time: queued behind it, then given up
    assert 0.2 < waited(lambda: creds.set_key("sk-late")) < 1
    first.join()
    stuck.answer.set()
    time.sleep(0.2)
    assert stuck.asked == 1 and ("daprivatecoder", "nanogpt") not in stuck.store


def test_the_settings_read_and_the_windows_look_go_on_without_a_keyring_that_doesnt_answer(stuck):
    """Every config.load() asks the keyring for the addresses typed with a password, and the window's look (every
    20 s) asks it for each key: behind a locked keyring both waited for good, and the server's worker threads with
    them (until Nov 2026)."""
    from daprivatecoder import manager
    assert waited(config.load) < 1
    started = time.monotonic()
    st = manager.Manager().state()
    assert time.monotonic() - started < 2
    assert "didn't answer" in st["key"]["error"] and st["config"] is not None


# ---------------------------------------------------------------------- a folder on a share that has gone

GONE = "gone-share"
# shares.look's own look, standing in for one on a share whose server has gone: it never answers
HANGING_LOOK = f"""\
import json, os, sys, time
path = sys.argv[1]
if {GONE!r} in path:
    time.sleep(30)
print(json.dumps([os.path.isdir(path), os.path.realpath(path)]))
"""


@pytest.fixture
def share_gone(monkeypatch, tmp_path):
    """A folder whose share has gone: any look at it here waits 3 s (the kernel's, for good), and shares.look's
    process never answers; a share is given 0.5 s. (The folder, a folder beside it that answers.)"""
    import os
    import pathlib

    try:
        from daprivatecoder import shares
        monkeypatch.setattr(shares, "SHARE_SECONDS", 0.5)
        monkeypatch.setattr(shares, "_LOOK", HANGING_LOOK)
    except ImportError:
        pass

    def hanging(real):
        def look(path, *a, **k):
            if GONE in str(path):
                time.sleep(3)
            return real(path, *a, **k)
        return look
    monkeypatch.setattr(os.path, "isdir", hanging(os.path.isdir))
    monkeypatch.setattr(os.path, "realpath", hanging(os.path.realpath))
    monkeypatch.setattr(pathlib.Path, "is_dir", hanging(pathlib.Path.is_dir))
    gone, here = tmp_path / GONE, tmp_path / "here"
    gone.mkdir()
    here.mkdir()
    return str(gone), str(here)


def test_a_folder_on_a_share_that_has_gone_is_said_so_and_holds_up_no_other_change(share_gone):
    """Choosing a folder for the editor statted it while every change waited (manager._writes): one on a share that
    had gone held the settings, the theme and the Open buttons for good, and what was queued behind it ran later,
    after Quit too (until Nov 2026)."""
    from daprivatecoder import manager
    gone, here = share_gone
    m = manager.Manager()
    said: list = []

    def choose():
        try:
            m.set_folder(gone, "private")
        except manager.UserError as e:
            said.append(str(e))
    started = time.monotonic()
    chooser = threading.Thread(target=choose)
    chooser.start()
    time.sleep(0.1)
    assert waited(lambda: m.set_theme("light")) < 0.4           # the theme changes meanwhile
    chooser.join(5)
    assert time.monotonic() - started < 2.5
    assert said and "didn't answer in 0.5 seconds" in said[0] and "Nothing was changed" in said[0]
    assert m.prefs()["theme"] == "light"
    m.set_folder(here, "tee")                                    # a folder that answers is chosen as before
    from daprivatecoder import folders
    assert folders.load().folders == {here: "tee"}


def test_claude_code_isnt_opened_on_a_folder_that_doesnt_answer_and_nothing_waits_on_it(share_gone):
    """The terminal was started in the folder (Popen's cwd), which has this process wait on its disk as the
    terminal starts, and the folder was statted first, both on the window's worker (until Nov 2026)."""
    from daprivatecoder import launch
    gone, here = share_gone
    started_terminals: list = []
    started = time.monotonic()
    with pytest.raises(launch.LaunchError, match="didn't answer"):
        launch.open_in_terminal(gone, ["claude-private"], {}, lambda n: "/usr/bin/xterm" if n == "xterm" else None,
                                popen=lambda argv, **kw: started_terminals.append(kw))
    assert time.monotonic() - started < 2 and not started_terminals
    launch.open_in_terminal(here, ["claude-private"], {}, lambda n: "/usr/bin/xterm" if n == "xterm" else None,
                            popen=lambda argv, **kw: started_terminals.append((argv, kw)))
    [(argv, kw)] = started_terminals
    assert "cwd" not in kw and argv[-2:] == [here, "claude-private"]


def test_a_running_sessions_folder_is_never_looked_up_on_its_disk(monkeypatch, tmp_path):
    """The window's look at the sessions running (every 20 s) and each session's proxy, before each request, found the
    folder's choice by its real path, read from its disk: a session's folder on a share that had gone held both (until
    Nov 2026). It is its proxy's os.getcwd(), which has no link in it."""
    import os

    from daprivatecoder import commands, folders, gate
    looked: list = []
    real = os.path.realpath
    monkeypatch.setattr(os.path, "realpath", lambda p, *a, **k: looked.append(str(p)) or real(p, *a, **k))
    project = tmp_path / "project"
    project.mkdir()
    settings = tmp_path / "settings.json"
    settings.write_text('{"claudeCode.claudeProcessWrapper": "%s"}' % (commands.wrapper_dir() / commands.EDITOR_SCRIPT))
    folders.save(folders.Folders({str(project): "private"}))
    monkeypatch.setattr(gate, "window_open", lambda: True)
    looked.clear()
    g = gate.Gate("tee", [("VSCodium", settings)], str(project / "sub"))
    assert "now runs DA Private Coder's Private sessions" in g.why()
    assert not [p for p in looked if p.startswith(str(project))], looked


def test_a_change_waits_for_the_one_before_it_only_so_long(monkeypatch):
    from daprivatecoder import manager
    monkeypatch.setattr(manager, "WRITE_WAIT_SECONDS", 0.2)
    m = manager.Manager()
    held, done = threading.Event(), threading.Event()

    def hold():
        with m._writing:
            held.set()
            done.wait(5)
    threading.Thread(target=hold, daemon=True).start()
    held.wait(1)
    try:
        with pytest.raises(manager.UserError, match="still being saved"):
            m.set_theme("light")
    finally:
        done.set()


def test_which_mounts_are_network_shares_is_read_from_the_kernels_table_and_a_folder_looked_at_apart(tmp_path):
    from daprivatecoder import shares
    table = "\n".join([
        "22 1 8:2 / / rw,relatime shared:1 - ext4 /dev/sda2 rw",
        "40 22 0:44 / /mnt/nas rw,relatime shared:20 - nfs4 nas:/export rw",
        "41 22 0:45 / /home/me/My\\040Drive rw - fuse.rclone drive: rw",
        "42 22 8:3 / /media/usb rw - fuseblk /dev/sdb1 rw",
        "43 40 8:4 / /mnt/nas/local rw - ext4 /dev/sdc1 rw"])
    assert shares.remote("/mnt/nas/projects/a", table) and shares.remote("/mnt/nas", table)
    assert shares.remote("/home/me/My Drive/code", table)
    assert not shares.remote("/home/me/code", table) and not shares.remote("/media/usb/x", table)
    assert not shares.remote("/mnt/nas/local/x", table)                  # a local disk mounted inside the share
    (tmp_path / "real").mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "real")
    assert shares.look(str(tmp_path / "link")) == (True, str(tmp_path / "real"))
    assert shares.look(str(tmp_path / "nothing")) == (False, str(tmp_path / "nothing"))


# ---------------------------------------------------------------------- the folder chooser

class StandInDialog:
    """Gtk.FileChooserDialog's stand-in: where it was told to start, whom it was made the child of, and how long it
    was open on the stand-in main thread."""
    made: list = []

    def __init__(self, **kw):
        self.started_in, self.parent, self.answer = None, None, threading.Event()
        StandInDialog.made.append(self)

    def add_buttons(self, *a):
        pass

    def set_modal(self, modal):
        pass

    def set_transient_for(self, parent):
        self.parent = parent

    def set_destroy_with_parent(self, yes):
        pass

    def set_current_folder(self, folder):
        self.started_in = folder

    def run(self):
        self.answer.wait(5)
        return 0

    def destroy(self):
        pass


@pytest.fixture
def chooser(monkeypatch):
    """Desktop.choose_folder with GTK's dialog stood in for, its main loop a thread of its own (`main["took"]`: how
    long each call there took), or none at all (main["held"]: what was handed to it)."""
    gi = pytest.importorskip("gi")
    gi.require_version("Gtk", "3.0")
    from gi.repository import GLib, Gtk

    from daprivatecoder import app, recentguard
    StandInDialog.made = []
    monkeypatch.setattr(Gtk, "FileChooserDialog", StandInDialog)
    monkeypatch.setattr(recentguard, "run", lambda dialog: dialog.run())
    main: dict = {"took": [], "held": [], "loop": True}

    def idle_add(fn, *a):
        if not main["loop"]:
            main["held"].append(fn)
            return 0

        def on_main():
            started = time.monotonic()
            fn()
            main["took"].append(time.monotonic() - started)
        threading.Thread(target=on_main, daemon=True).start()
        return 0
    monkeypatch.setattr(GLib, "idle_add", idle_add)
    return app, main


def test_the_folder_chooser_never_looks_at_its_start_folder_on_the_gtk_main_thread(chooser, share_gone):
    """A remembered folder on a share that had gone was statted on the GTK main thread as the chooser opened: the
    window froze for good (until Nov 2026). It is looked at first, apart, and not started in when it doesn't answer."""
    app, main = chooser
    gone, here = share_gone
    desktop = app.Desktop()
    picked: list = []
    worker = threading.Thread(target=lambda: picked.append(desktop.choose_folder(gone)))
    worker.start()
    for _ in range(300):
        if StandInDialog.made:
            break
        time.sleep(0.01)
    StandInDialog.made[0].answer.set()
    worker.join(5)
    assert picked == [""] and StandInDialog.made[0].started_in is None
    assert max(main["took"]) < 0.5
    StandInDialog.made = []
    worker = threading.Thread(target=lambda: picked.append(desktop.choose_folder(here)))
    worker.start()
    for _ in range(300):
        if StandInDialog.made:
            break
        time.sleep(0.01)
    StandInDialog.made[0].answer.set()
    worker.join(5)
    assert StandInDialog.made[0].started_in == here


def test_a_chooser_gtk_doesnt_open_in_time_is_given_up_and_never_opened_late(chooser, monkeypatch):
    app, main = chooser
    monkeypatch.setattr(app, "OPEN_SECONDS", 0.2, raising=False)
    main["loop"] = False
    picked: list = []
    worker = threading.Thread(target=lambda: picked.append(app.Desktop().choose_folder()), daemon=True)
    worker.start()
    worker.join(2)
    assert picked == [""]
    for fn in main["held"]:
        fn()                                        # the main loop comes to it, late
    assert StandInDialog.made == []


def test_quitting_ends_the_wait_for_a_chooser_left_open(chooser):
    app, main = chooser
    desktop = app.Desktop()
    picked: list = []
    worker = threading.Thread(target=lambda: picked.append(desktop.choose_folder()))
    worker.start()
    time.sleep(0.2)
    desktop.closing.set()
    worker.join(2)
    assert picked == [""]
    StandInDialog.made[0].answer.set()


# ---------------------------------------------------------------------- quitting

SRC = str(__import__("pathlib").Path(__file__).resolve().parents[1] / "src")
APP_PRELUDE = """\
import atexit, sys, threading, time
sys.path[:0] = [{src!r}]
from daprivatecoder import app, manager, tray
# never handed over to a DA Private Coder of this user's that is running here
tray.claim_single_instance = lambda on_show: (True, "")
atexit.register(lambda: print("exit handlers ran", flush=True))
{more}
app.main(["--no-open", "--port", "0"])
"""


def run_app(tmp_path, more: str = ""):
    """DA Private Coder's server (app.main, in the browser, opening nothing) in a process of its own, with a home of
    its own; (the process, its address with the token, the environment it has)."""
    import os
    import re
    import subprocess
    import sys
    env = {k: v for k, v in os.environ.items() if not k.startswith(("XDG_", "DISPLAY", "WAYLAND"))}
    for name, sub in (("HOME", "home"), ("XDG_CONFIG_HOME", "config"), ("XDG_STATE_HOME", "state"),
                      ("XDG_DATA_HOME", "data")):
        env[name] = str(tmp_path / "app" / sub)
        os.makedirs(env[name], exist_ok=True)
    env["PYTHON_KEYRING_BACKEND"] = "keyring.backends.null.Keyring"
    proc = subprocess.Popen([sys.executable, "-c", APP_PRELUDE.format(src=SRC, more=more)], env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    # what it prints read aside, given 20 s to name the address: a server that never starts prints nothing, and the
    # test mustn't wait on it
    found: list = []

    def read():
        for line in proc.stdout:
            match = re.search(r"(http://127\.0\.0\.1:\d+)/#t=([\w-]+)", line)
            if match:
                found.append(match.group(0))
                return
    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    reader.join(20)
    return proc, found[0] if found else "", env


def test_quit_ends_the_app_with_work_still_waiting_and_its_sessions_stop_at_once(tmp_path):
    """Quit stopped the window's server, which then gave its workers 300 s, and Python waited for each for good: one
    waiting on a keyring or a share that never answered kept the process, its lock (its sessions went on sending)
    and its single-instance name (every launch after it said it was running already), until Nov 2026."""
    import os
    import re

    import httpx
    proc, url, env = run_app(tmp_path, more="manager.Manager.state = lambda self: time.sleep(600)")
    try:
        assert url, proc.stderr.read() if proc.poll() is not None else "no address printed"
        base, token = re.match(r"(.*)/#t=(.*)", url).groups()
        # a look at what is set up that never comes back (as one on a share that has gone would)
        threading.Thread(target=lambda: httpx.get(f"{base}/api/state", headers={"X-Token": token}, timeout=60),
                         daemon=True).start()
        time.sleep(0.5)
        quit_at = time.monotonic()
        assert httpx.post(f"{base}/api/quit", headers={"X-Token": token}, timeout=10).status_code == 200
        out, _ = proc.communicate(timeout=20)
        assert time.monotonic() - quit_at < 10
        assert proc.returncode == 0 and "exit handlers ran" in out
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(5)
    from daprivatecoder import gate
    os.environ["XDG_STATE_HOME"] = env["XDG_STATE_HOME"]
    assert not gate.window_open()


def test_the_windows_server_that_doesnt_start_is_said_so_in_time(tmp_path):
    more = ("app.SERVER_START_SECONDS = 0.5\nimport uvicorn, asyncio\n"
            "async def never(self, sockets=None): await asyncio.sleep(600)\nuvicorn.Server.serve = never")
    proc, url, _ = run_app(tmp_path, more=more)
    try:
        _, err = proc.communicate(timeout=20)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(5)
    assert proc.returncode == 1 and "didn't start within 0.5 seconds" in err


def test_a_sessions_proxy_ends_and_takes_its_files_with_it_whatever_its_workers_wait_on(monkeypatch, ended):
    """Once its Claude Code had gone, the proxy's asyncio.run gave its workers 300 s, Python then waited for each for
    good, and the session's files (its token, and what the window lists of it) went only after that (until Nov
    2026)."""
    import asyncio
    import socket

    from daprivatecoder import cli, launcher, proxy
    stuck = threading.Event()

    async def served(p, sock, ready=None, parent=None):
        asyncio.get_running_loop().run_in_executor(None, stuck.wait, 30)      # an attestation that never ends
        await asyncio.sleep(0.05)
    monkeypatch.setattr(proxy, "serve", served)
    monkeypatch.setattr(launcher, "die_with_parent", lambda parent: None)
    monkeypatch.setenv("DAPRIVATECODER_TOKEN", "t" * 40)
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen()
    seen: list = []
    real_unlink = __import__("pathlib").Path.unlink

    def unlink(self, missing_ok=False):
        seen.append((self.name, round(time.monotonic() - started, 1)))
        return real_unlink(self, missing_ok=missing_ok)
    monkeypatch.setattr(__import__("pathlib").Path, "unlink", unlink)
    started = time.monotonic()
    try:
        assert cli.main(["serve", "--profile", "private", "--fd", str(sock.detach())]) == 0
        assert time.monotonic() - started < 5
        assert any(name.startswith("session-") for name, _ in seen) and not launcher.live_sessions()
        assert ended == [0]                       # and the process would have ended there, its worker left
    finally:
        stuck.set()


async def test_a_proxy_that_doesnt_start_is_said_so_in_time(monkeypatch):
    import uvicorn

    from daprivatecoder import config, proxy

    async def never(self, sockets=None):
        import asyncio
        await asyncio.sleep(600)
    monkeypatch.setattr(uvicorn.Server, "serve", never)
    monkeypatch.setattr(proxy, "START_SECONDS", 0.3)
    p = proxy.Proxy(config.DEFAULTS.profile("private"), "https://nano-gpt.com/api/v1", "t" * 40, key=lambda: "k")
    sock = proxy.listen()
    try:
        import asyncio
        with pytest.raises(TimeoutError, match="didn't start within 0.3 seconds"):
            await asyncio.wait_for(proxy.serve(p, sock), 5)
    finally:
        sock.close()


def test_a_loop_ending_lets_go_of_its_workers_and_a_process_at_work_still_ends(tmp_path):
    import subprocess
    import sys
    script = f"""\
import asyncio, atexit, sys, threading, time
sys.path[:0] = [{SRC!r}]
from daprivatecoder import leaving
atexit.register(lambda: print("exit handlers ran", flush=True))
stuck = threading.Event()

async def main():
    asyncio.get_running_loop().run_in_executor(None, stuck.wait, 600)
    await asyncio.sleep(0.05)
    return "done"
began = time.monotonic()
print(leaving.run(main()), round(time.monotonic() - began), flush=True)
leaving.leave(3)
print("not ended", flush=True)
"""
    started = time.monotonic()
    done = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=30)
    assert time.monotonic() - started < 10
    assert done.returncode == 3 and done.stdout.splitlines() == ["done 0", "exit handlers ran"], done.stderr


# ---------------------------------------------------------------------- the tray

def test_the_first_close_to_the_tray_doesnt_wait_on_the_notification_service(monkeypatch):
    """libnotify asks the desktop's notification service over D-Bus and waits for its answer: on the GTK main thread
    (the window's close), a service that didn't answer froze the window (until Nov 2026)."""
    from types import SimpleNamespace

    from daprivatecoder import app, tray
    shown: list = []

    def notify(title, body):
        time.sleep(2)
        shown.append(threading.current_thread().name)
        return True
    monkeypatch.setattr(tray, "notify", notify)
    desktop = app.Desktop()
    desktop.window = SimpleNamespace(hide=lambda: None)
    desktop.tray = SimpleNamespace(available=True)
    assert waited(desktop.hide) < 0.3 and not desktop.visible
    for _ in range(300):
        if shown:
            break
        time.sleep(0.01)
    assert shown == ["notification"]


def test_the_tray_is_made_on_the_gtk_main_thread(monkeypatch):
    """pywebview calls on_started on a thread of its own, and the tray (GTK's widgets, its menu) was made there,
    against GTK's rule and tray.py's own word (until Nov 2026)."""
    import inspect

    gi = pytest.importorskip("gi")
    gi.require_version("Gtk", "3.0")
    from gi.repository import GLib

    from daprivatecoder import app, tray
    made: list = []
    monkeypatch.setattr(tray, "Tray", lambda **kw: made.append(threading.current_thread().name) or
                        type("T", (), {"available": True})())
    handed: list = []
    monkeypatch.setattr(GLib, "idle_add", lambda fn, *a: handed.append(fn) or 0)
    desktop = app.Desktop()
    told: list = []
    started = threading.Thread(target=lambda: desktop.make_tray(lambda: None, lambda: told.append(1)),
                               name="on_started")
    started.start()
    started.join()
    assert made == [] and len(handed) == 1           # nothing of it made on pywebview's thread
    handed[0]()                                      # the GTK main loop runs it
    assert made == [threading.current_thread().name] and told == [1] and desktop.has_tray
    assert "desktop.make_tray(" in inspect.getsource(app.main) and "tray_mod.Tray(" not in inspect.getsource(app.main)
