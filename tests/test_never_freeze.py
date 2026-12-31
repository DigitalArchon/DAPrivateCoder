"""Nothing in DA Private Coder waits without a limit, and the user stays in control (the author's rule for every public
app, Nov 2026): a keyring that doesn't answer, a folder on a network share that has gone, an attestation that never
ends, a quit with work still under way. Each test here failed before its fix."""

from __future__ import annotations

import re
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


class PromptingKeyring(MemoryKeyring):
    """keyring's Secret Service backend over a collection that is `locked`: any call then raises the desktop's unlock
    prompt (`prompts`), which stays up, queued behind the others, after the app has given up on it and quit (KDE
    Wallet, GNOME Keyring), and waits for its password (`answer`). creds._state, standing in for the Locked property,
    says what `locked` is (the `prompting` fixture): neither prompts."""

    def __init__(self):
        super().__init__()
        self.prompts: list = []
        self.locked = True
        self.answer = threading.Event()

    def _unlock(self, what):
        if self.locked:
            self.prompts.append(what)
            self.answer.wait(30)
            self.locked = False

    def get_password(self, service, username):
        self._unlock(("get", username))
        return super().get_password(service, username)

    def set_password(self, service, username, password):
        self._unlock(("set", username))
        super().set_password(service, username, password)


@pytest.fixture
def prompting(monkeypatch):
    monkeypatch.setattr(creds, "ANSWER_SECONDS", 0.3)
    ring = PromptingKeyring()
    keyring.set_keyring(ring)
    monkeypatch.setattr(creds, "_state", lambda b: (creds.LOCKED if b.locked else creds.OPEN) if b is ring
                        else creds.UNKNOWN)
    yield ring
    ring.answer.set()
    for _ in range(200):
        if creds._current is None:
            break
        time.sleep(0.01)


def test_the_windows_look_and_a_sessions_start_raise_no_unlock_prompt(prompting):
    """The window's look at what is set up read the keys as it opened, and every 20 s: each read of a locked KDE
    Wallet raised its unlock prompt, which stayed after the app had given up on it, one after another."""
    from daprivatecoder import launcher, manager
    prompting.store[(creds.SERVICE, "nanogpt")] = "sk-kept"
    started = time.monotonic()
    st = manager.Manager().state()
    cfg = config.load()
    assert launcher.searching(cfg, cfg.profile("private")) is not None
    assert time.monotonic() - started < 1 and prompting.prompts == []
    assert st["key"]["error"] == creds.LOCKED_SAID and not st["key"]["stored"]
    for call in (lambda: creds.get_key("nanogpt"), lambda: creds.set_key("sk-new"), lambda: creds.delete_key()):
        with pytest.raises(creds.Locked):
            call()
    assert prompting.prompts == []


def test_what_the_user_does_asks_for_the_password_once(prompting):
    """A command typed in a terminal, a session's request, a change in the window: users_own."""
    prompting.store[(creds.SERVICE, "nanogpt")] = "sk-kept"
    with creds.users_own():
        with pytest.raises(creds.Unlocking, match="locked and asks for its password"):
            creds.get_key("nanogpt")
        started = time.monotonic()
        for call in (lambda: creds.get_key("nanogpt"), lambda: creds.set_key("sk-new")):
            with pytest.raises(creds.Unlocking):
                call()
        assert time.monotonic() - started < 0.2 and prompting.prompts == [("get", "nanogpt")], "never a second"
    prompting.answer.set()                              # its password given
    for _ in range(200):
        if creds._current is None:
            break
        time.sleep(0.01)
    assert creds.get_key("nanogpt") == "sk-kept"


async def test_the_windows_changes_may_unlock_and_its_look_may_not(prompting, tmp_path):
    """The window's server marks what the user did (creds.users_own), never its own look every 20 s."""
    from starlette.testclient import TestClient

    from daprivatecoder import manager, server
    app = server.create_app("t0ken", manager.Manager())
    with TestClient(app) as client:
        st = client.get("/api/state", headers={"x-token": "t0ken"}).json()
        assert st["key"]["error"] == creds.LOCKED_SAID and prompting.prompts == []
        # the list of models the page loads as it opens, and a model's hosts it draws: the page's own, not the user's
        client.get("/api/models?profile=standard", headers={"x-token": "t0ken"})
        client.post("/api/hosts", headers={"x-token": "t0ken"}, json={"profile": "standard", "model": "m"})
        assert prompting.prompts == []
        said = client.post("/api/key", headers={"x-token": "t0ken"}, json={"key": "sk-new-key-0001"}).json()
    assert "asks for its password" in said["error"] and len(prompting.prompts) == 1, "one, raised by the change"


def test_whether_it_is_locked_is_asked_without_unlocking_it(monkeypatch):
    import secretstorage
    from keyring.backends import SecretService
    from secretstorage.exceptions import ItemNotFoundException

    asked = []

    class Bus:
        def close(self):
            asked.append("closed")

    class Collection:
        locked = True

        def __init__(self, bus, path):
            asked.append(path)
            if path == "/gone":
                raise ItemNotFoundException("No such object")

        def is_locked(self):
            return Collection.locked

        def unlock(self):
            raise AssertionError("never asked to unlock")

    monkeypatch.setattr(secretstorage, "dbus_init", Bus)
    monkeypatch.setattr(secretstorage, "Collection", Collection)
    backend = SecretService.Keyring()
    assert creds._state(backend) == creds.LOCKED
    assert asked == [creds.DEFAULT_COLLECTION, "closed"]
    Collection.locked = False
    assert creds._state(backend) == creds.OPEN
    backend.preferred_collection = "/gone"
    assert creds._state(backend) == creds.NONE
    asked.clear()
    assert creds._state(MemoryKeyring()) == creds.UNKNOWN and asked == []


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


def test_a_folder_its_share_still_answers_from_cache_is_asked_of_the_server_too(tmp_path, monkeypatch):
    """Right after a share has gone, its client answers isdir and realpath from what it has cached: a CIFS folder
    looked at shortly before read as there (seen in the lab), and the folder chooser was then started in it. statvfs
    always goes to the server, and waits while it is gone: here a statvfs that never answers, on a folder that is."""
    from daprivatecoder import shares
    monkeypatch.setattr(shares, "_LOOK", "import os, time\nos.statvfs = lambda path: time.sleep(60)\n" + shares._LOOK)
    started = time.monotonic()
    with pytest.raises(shares.Gone):
        shares.look(str(tmp_path), timeout=1)
    assert time.monotonic() - started < 5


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


def test_a_request_still_under_way_as_the_app_stops_is_answered_and_nothing_is_said_of_it(tmp_path):
    """The window closed while the page's list of models was still coming (NanoGPT's detailed /models, slow some
    days): uvicorn waited its 3 s for that request, then cancelled it and printed the CancelledError's traceback
    ("Cancel 1 running task(s), timeout graceful shutdown exceeded", "Exception in ASGI application"), which the
    AppImage's smoke test counted as a failure though the app ended as it should (until Dec 2026). A request under
    way as the server stops is answered there and then (503, closing), what it waited on let go of: the stop is
    quicker, and nothing is printed of it."""
    import re
    import signal

    import httpx
    began = tmp_path / "listing"
    more = ("import asyncio, pathlib\n"
            "async def models(self, profile='private', fresh=False):\n"
            f"    pathlib.Path({str(began)!r}).touch()\n"
            "    await asyncio.sleep(600)                 # a download that hasn't finished\n"
            "manager.Manager.models = models")
    proc, url, _ = run_app(tmp_path, more=more)
    answer: list = []
    try:
        assert url, proc.stderr.read() if proc.poll() is not None else "no address printed"
        base, token = re.match(r"(.*)/#t=(.*)", url).groups()
        # until then, a call is answered as ever
        assert httpx.get(f"{base}/api/state", headers={"X-Token": token}, timeout=30).status_code == 200

        def listing():
            try:
                answer.append(httpx.get(f"{base}/api/models?profile=private", headers={"X-Token": token}, timeout=30))
            except httpx.HTTPError as e:
                answer.append(e)
        asker = threading.Thread(target=listing, daemon=True)
        asker.start()
        deadline = time.monotonic() + 10
        while not began.exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        assert began.exists(), "the list was never asked for"
        stopped_at = time.monotonic()
        proc.send_signal(signal.SIGTERM)                  # as the smoke test stops the window, and a logout does
        out, err = proc.communicate(timeout=20)
        took = time.monotonic() - stopped_at
        asker.join(10)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(5)
    assert proc.returncode == 0 and "exit handlers ran" in out
    assert "Traceback" not in err and "CancelledError" not in err and "Cancel 1 running task" not in err, err
    assert took < 2, took                                 # not uvicorn's 3 s of waiting for it
    assert len(answer) == 1 and isinstance(answer[0], httpx.Response), answer
    assert answer[0].status_code == 503 and "closing" in answer[0].json()["error"]


PROXY_SCRIPT = """\
import asyncio, pathlib, sys
sys.path[:0] = [{src!r}]
from starlette.responses import StreamingResponse
from daprivatecoder import config, leaving, proxy
marks = pathlib.Path({marks!r})

async def listing(self):                          # NanoGPT's list, still coming
    (marks / "listing").touch()
    await asyncio.sleep(600)

async def replying(self, path, data, model, asked, size, tier, turn=None):
    async def body():                             # a reply on its way, the model still writing
        yield b"event: message_start\\ndata: {{}}\\n\\n"
        (marks / "replying").touch()
        await asyncio.sleep(600)
    return StreamingResponse(body(), media_type="text/event-stream")

async def quiet(self):
    pass
proxy.Proxy.model_list, proxy.Proxy._translated, proxy.Proxy.warm_up = listing, replying, quiet
p = proxy.Proxy(config.DEFAULTS.profile("private"), "https://nano-gpt.com/api/v1", "t" * 40, key=lambda: "k")
leaving.run(proxy.serve(p, proxy.listen(), ready=lambda port: print(port, flush=True)))
"""


def test_a_sessions_proxy_stopping_with_requests_under_way_answers_them_and_says_nothing_of_it(tmp_path):
    """The window's server's fault, in the session's proxy too: stopped (its Claude Code gone, a signal) with a request
    under way, uvicorn waited 3 s, cancelled it and printed the CancelledError's traceback (until Dec 2026). A request
    not yet answered is answered 503, a reply on its way ends with an error event saying why, and nothing is printed."""
    import json
    import os
    import signal
    import subprocess
    import sys

    import httpx
    env = {k: v for k, v in os.environ.items() if not k.startswith("XDG_")}
    for name, sub in (("HOME", "home"), ("XDG_CONFIG_HOME", "config"), ("XDG_STATE_HOME", "state"),
                      ("XDG_DATA_HOME", "data")):
        env[name] = str(tmp_path / sub)
        os.makedirs(env[name], exist_ok=True)
    env["PYTHON_KEYRING_BACKEND"] = "keyring.backends.null.Keyring"
    proc = subprocess.Popen([sys.executable, "-c", PROXY_SCRIPT.format(src=SRC, marks=str(tmp_path))], env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    answers: dict = {}
    try:
        port = proc.stdout.readline().strip()
        assert port.isdigit(), proc.stderr.read() if proc.poll() is not None else port
        base, auth = f"http://127.0.0.1:{port}", {"Authorization": "Bearer " + "t" * 40}

        def models():
            answers["models"] = httpx.get(f"{base}/v1/models", headers=auth, timeout=30)

        def messages():
            body = {"model": "private/glm-5-3", "max_tokens": 10, "stream": True,
                    "messages": [{"role": "user", "content": "hi"}]}
            with httpx.stream("POST", f"{base}/v1/messages", headers=auth, json=body, timeout=30) as r:
                answers["messages"] = (r.status_code, r.read())
        askers = [threading.Thread(target=f, daemon=True) for f in (models, messages)]
        for asker in askers:
            asker.start()
        deadline = time.monotonic() + 10
        while not all((tmp_path / m).exists() for m in ("listing", "replying")) and time.monotonic() < deadline:
            time.sleep(0.02)
        assert (tmp_path / "listing").exists() and (tmp_path / "replying").exists()
        stopped_at = time.monotonic()
        proc.send_signal(signal.SIGTERM)
        _, err = proc.communicate(timeout=20)
        took = time.monotonic() - stopped_at
        for asker in askers:
            asker.join(10)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(5)
    # uvicorn hands the SIGTERM back once it has stopped (cli._serve's handler takes the session's files with it)
    assert proc.returncode == -signal.SIGTERM
    assert "Traceback" not in err and "CancelledError" not in err and "Cancel " not in err and "ASGI" not in err, err
    assert took < 2.5, took                               # not uvicorn's 3 s of waiting for them
    listed = answers["models"]
    assert listed.status_code == 503 and "proxy is stopping" in listed.json()["error"]["message"]
    status, streamed = answers["messages"]
    assert status == 200 and streamed.startswith(b"event: message_start")
    said = json.loads(streamed.split(b"event: error\ndata: ", 1)[1].split(b"\n\n", 1)[0])
    assert said["error"]["type"] == "permission_error" and "proxy is stopping" in said["error"]["message"]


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


@pytest.mark.parametrize("signals", [1, 2])
def test_a_signal_ends_the_app_in_the_browser_even_when_its_server_is_held_up(tmp_path, signals):
    """In the browser, a signal only asked the window's server to stop, which it reads from its event loop, and main
    waited for the server's thread with no limit: with the loop held up, Ctrl+C and SIGTERM did nothing, and the app
    couldn't be ended but by SIGKILL (until Nov 2026). It is given SERVER_STOP_SECONDS once asked, and says so when it
    gives up; a second signal ends it at once."""
    import re
    import signal

    import httpx
    more = ("app.SERVER_STOP_SECONDS = 1.5\n"
            "manager.Manager.stop_checks = lambda self: time.sleep(600)")      # on the server's event loop
    proc, url, _ = run_app(tmp_path, more=more)
    try:
        assert url, proc.stderr.read() if proc.poll() is not None else "no address printed"
        base, token = re.match(r"(.*)/#t=(.*)", url).groups()
        def held_up():
            try:
                httpx.post(f"{base}/api/check", json={"stop": True}, headers={"X-Token": token}, timeout=60)
            except httpx.HTTPError:
                pass                                       # the app ended under it, as it should
        threading.Thread(target=held_up, daemon=True).start()
        time.sleep(0.5)
        started = time.monotonic()
        for _ in range(signals):
            proc.send_signal(signal.SIGTERM)
            time.sleep(0.2)
        _, err = proc.communicate(timeout=20)
        took = time.monotonic() - started
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(5)
    if signals == 1:
        assert took < 1.5 + 3, took
        assert "server didn't stop within 1.5 seconds of being asked to" in err
    else:
        assert took < 3, took
        assert "didn't stop within" not in err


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


# ---------------------------------------------------------------------- the window's lists and checks

async def ticking_while(work) -> tuple[object, int]:
    """(what `work` gave, how often a task ticked meanwhile, every 20 ms): the server's loop stays free, or not."""
    import asyncio
    ticks = 0

    async def tick():
        nonlocal ticks
        while True:
            await asyncio.sleep(0.02)
            ticks += 1
    ticker = asyncio.create_task(tick())
    try:
        out = await work
    except Exception as e:  # noqa: BLE001 - handed back
        out = e
    ticker.cancel()
    return out, ticks


def fake_lists(monkeypatch, caps_fail: list | None = None):
    from daprivatecoder import manager
    from daprivatecoder.llm import capabilities

    async def listed(base_url, http=None):
        return ["private/glm-5-3", "private/kimi-k3-1-pro"]

    async def caps(base_url, http=None):
        if caps_fail:
            raise caps_fail.pop()
        return capabilities.parse([{"id": "TEE/kimi-k3.1-pro", "capabilities": {"vision": True, "tool_calling": True},
                                    "pricing": {"prompt": 4, "completion": 20, "currency": "USD",
                                                "unit": "per_million_tokens"}}])
    monkeypatch.setattr(manager, "list_private_models", listed)
    monkeypatch.setattr(manager.capabilities, "fetch_nanogpt", caps)


async def test_the_windows_list_of_models_and_its_check_read_the_settings_off_its_loop(monkeypatch):
    """Manager.models, hosts and check read the settings (which ask the keyring) on the window's server's loop: a
    keyring that didn't answer stopped every request the window made meanwhile (until Nov 2026)."""
    from daprivatecoder import manager

    class Enclave:
        def __init__(self, relay, verifier=None):
            pass

        async def current(self):
            raise OSError("not reached in this test")
    fake_lists(monkeypatch)
    monkeypatch.setattr(manager, "Enclave", Enclave)
    m = manager.Manager()
    monkeypatch.setattr(creds, "ANSWER_SECONDS", 0.5)
    for work, said in ((lambda: m.models("private"), list), (lambda: m.hosts("private", "private/glm-5-3"),
                       manager.UserError), (lambda: m.check(), manager.UserError)):
        ring = StuckKeyring()                     # a keyring that doesn't answer, afresh for each
        keyring.set_keyring(ring)
        try:
            out, ticks = await ticking_while(work())
            assert isinstance(out, said) and ticks >= 10, (out, ticks)
        finally:
            ring.answer.set()
            for _ in range(200):
                if creds._current is None:
                    break
                time.sleep(0.01)


async def test_a_list_of_models_read_without_what_they_can_do_isnt_kept(monkeypatch):
    """NanoGPT's list of what each model can do and costs couldn't be read once, and the window showed them without
    prices or vision for ten minutes (until Nov 2026)."""
    from daprivatecoder import manager
    fake_lists(monkeypatch, caps_fail=[OSError("unreachable")])
    m = manager.Manager()
    first = {x["id"]: x for x in await m.models("private")}
    assert first["private/kimi-k3-1-pro"]["vision"] is None
    again = {x["id"]: x for x in await m.models("private")}
    assert again["private/kimi-k3-1-pro"]["vision"] is True and again["private/kimi-k3-1-pro"]["price"]


async def test_a_check_in_the_window_stops_when_asked_and_keeps_nothing(monkeypatch):
    """Check now disabled every Check button until it was done, with no limit and no Stop (until Nov 2026)."""
    import asyncio

    import httpx

    from daprivatecoder import manager, usagelog
    from daprivatecoder.server import create_app
    stuck = threading.Event()

    class Enclave:
        def __init__(self, relay, verifier=None):
            pass

        async def current(self):
            await asyncio.to_thread(stuck.wait, 30)       # an attestation that never ends
            raise AssertionError("never let go of")
    monkeypatch.setattr(manager, "Enclave", Enclave)
    app = create_app("t" * 40, manager.Manager())
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1") as c:
            checking = asyncio.create_task(c.post("/api/check", headers={"X-Token": "t" * 40}, json={}))
            await asyncio.sleep(0.2)
            assert not checking.done()
            started = time.monotonic()
            assert (await c.post("/api/check", headers={"X-Token": "t" * 40}, json={"stop": True})).json() == {"ok": True}
            answer = await asyncio.wait_for(checking, 2)
            assert time.monotonic() - started < 1
        assert answer.status_code == 400 and answer.json()["error"] == "The check was stopped: nothing it finds is kept."
        assert not [r for r in usagelog.read(config.state_dir() / "requests.log") if r.get("kind") == "attested"]
    finally:
        stuck.set()


async def test_a_tee_models_check_in_the_window_is_given_a_limit_in_all(monkeypatch):
    """The window's TEE and Chutes checks had no limit of their own (a session's proxy had one): one whose services
    answered a byte at a time kept Check waiting for good (until Nov 2026)."""
    from daprivatecoder import manager, proxy
    creds.set_key("sk-nano", "nanogpt", "https://nano-gpt.com/api/v1")
    stuck = threading.Event()
    monkeypatch.setattr(proxy, "attest_tee", lambda base_url, key, model: stuck.wait(30) and {})
    monkeypatch.setattr(manager, "CHECK_SECONDS", 0.3)
    started = time.monotonic()
    try:
        with pytest.raises(manager.UserError, match="wasn't done within 0.005 minutes"):
            await manager.Manager().check("TEE/glm-5.3")
        assert time.monotonic() - started < 1.5
    finally:
        stuck.set()


async def test_a_private_mode_attestation_is_given_a_limit_in_all_and_lets_go_of_its_lock(monkeypatch):
    """NanoGPT Private Mode's attestation (the shared Enclave, llm/private_mode.py) had no limit in all: every private
    request of a session, and the window's Check, waited for good on its lock behind one that never ended (until Nov
    2026). The proxy, the window and the check command give it one of their own."""
    import asyncio

    from daprivatecoder import proxy
    from daprivatecoder.llm import private_mode
    from test_proxy import PRIVATE
    stuck = threading.Event()
    monkeypatch.setattr(private_mode, "tinfoil_verify", lambda relay, secret, **kw: stuck.wait(30))
    monkeypatch.setattr(proxy, "ENCLAVE_SECONDS", 0.3)
    p = proxy.Proxy(PRIVATE, "https://nano-gpt.com/api/v1", "t" * 40, key=lambda: "sk-nano")
    try:
        started = time.monotonic()
        results = await asyncio.gather(p.enclave.current(), p.enclave.current(), return_exceptions=True)
        assert time.monotonic() - started < 1.5               # the second wasn't held behind the first for good
        assert all(isinstance(r, private_mode.PrivateModeError) and "wasn't attested within 0.3 seconds" in str(r)
                   for r in results), results
    finally:
        stuck.set()


async def test_a_stop_pressed_while_a_check_still_reads_the_settings_stops_it(monkeypatch):
    """The check's Stop was there only once the settings had been read (behind a keyring that doesn't answer, two
    seconds): one pressed before stopped nothing, and the window said "Stopping…" until the check ended by itself."""
    import asyncio

    from daprivatecoder import config, manager
    reading, go = threading.Event(), threading.Event()
    load = config.load

    def slow():
        reading.set()
        go.wait(10)
        return load()
    monkeypatch.setattr(manager.config, "load", slow)
    began = []

    async def never(self, cfg, model, service):
        began.append(model)
        await asyncio.sleep(30)
    monkeypatch.setattr(manager.Manager, "_check", never)
    m = manager.Manager()
    checking = asyncio.create_task(m.check())
    assert await asyncio.to_thread(reading.wait, 5)
    m.stop_checks()                                     # pressed now, the settings still being read
    go.set()
    started = time.monotonic()
    with pytest.raises(manager.UserError, match="The check was stopped"):
        await asyncio.wait_for(checking, 5)
    assert time.monotonic() - started < 2 and not m._stops


def test_the_windows_check_has_a_stop():
    """Beside the spinner of each check under way: Stop asks the server to end it (manager.stop_checks), and a check
    stopped is said as that, not as a failure."""
    import json
    import shutil
    import subprocess

    import test_web
    if shutil.which("node") is None:
        pytest.skip("no node here to run the window's script")
    code = test_web.script("stopCheck") + """
const S = { stopping: false };
const posted = [];
let drawn = 0;
function render() { drawn += 1; }
async function guarded(fn) { return fn(); }
async function api(method, path, body) { posted.push([method, path, body]); return { ok: true }; }
stopCheck().then(() => console.log(JSON.stringify({ stopping: S.stopping, posted, drawn })));
"""
    done = subprocess.run(["node", "-e", code], capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout) == {"stopping": True, "posted": [["POST", "/api/check", {"stop": True}]], "drawn": 1}
    section = test_web.script("verifySection")
    # every check's button is made by one function, which puts the spinner and Stop beside it
    assert section.count('[h("span", { class: "spinner" }), stopButton()]') == 1 and "if (!S.stopping) throw e;" in section
    made = section[section.index("const button = (key, label, start"):]
    assert "stopButton()" in made[:made.index(";\n")]
    assert len(re.findall(r"\bbutton\((?:\"tinfoil\"|\"private\"|tee\.model), \"Check now\"", section)) == 4


# ---------------------------------------------------------------------- a session's processes

async def test_a_sessions_proxy_reads_its_key_off_its_loop():
    """The proxy read the key from the keyring on its event loop, before each request: one that didn't answer held
    every request of the session, and the replies streaming meanwhile (until Nov 2026)."""
    from test_proxy import call, make, message
    p, fake = make()

    def slowly():
        time.sleep(0.5)
        return "sk-nano"
    p._key = slowly
    answer, ticks = await ticking_while(call(p, "POST", "/v1/messages", message("private/glm-5-3")))
    assert answer.status_code == 200 and fake.keys == ["sk-nano"] and ticks >= 10


async def test_the_search_server_reads_its_key_off_its_loop():
    from daprivatecoder import search

    def slowly():
        time.sleep(0.5)
        return None
    server = search.SearchServer("zero-retention", "https://nano-gpt.com/api/v1", key=slowly, names=[])
    (text, failed), ticks = await ticking_while(server.search({"query": "python asyncio timeout"}))
    assert failed and "no NanoGPT API key" in text and ticks >= 10


# ---------------------------------------------------------------------- a reply on its way

class SlowModel:
    """A model that answers a word every 50 ms for 5 s: stands in for the sealed client (test_proxy.FakePrivate's
    `factory`), and says whether its stream was closed."""

    def __init__(self):
        self.closed = False

    def factory(self, base_url, key, enclave):
        return self

    def stream(self, model, messages, tools=None, params=None):
        async def go():
            import asyncio
            try:
                for _ in range(100):
                    yield "text", "word "
                    await asyncio.sleep(0.05)
                yield "done", None
            finally:
                self.closed = True
        return go()


class SlowStream(__import__("httpx").AsyncByteStream):
    """A provider's Anthropic stream that pings every 50 ms for 5 s."""

    def __init__(self):
        self.closed = False

    async def __aiter__(self):
        import asyncio
        yield b'event: message_start\ndata: {"type":"message_start","message":{"usage":{"input_tokens":7}}}\n\n'
        for _ in range(100):
            await asyncio.sleep(0.05)
            yield b'event: ping\ndata: {"type": "ping"}\n\n'

    async def aclose(self):
        self.closed = True


@pytest.fixture
def watching(monkeypatch):
    from daprivatecoder import proxy
    monkeypatch.setattr(proxy, "GATE_EVERY_SECONDS", 0.05, raising=False)
    return proxy


async def test_a_reply_under_way_stops_once_da_private_coder_is_closed(watching, tmp_path):
    """The gate was asked only as each request began: Quit, or the editor switched off, and a reply under way went
    on to its end, billed (until Nov 2026). It stops at once now, saying why, and the request to the model with it."""
    import asyncio

    from daprivatecoder.usagelog import UsageLog, read
    from test_proxy import call, make, message, parse
    slow = SlowModel()
    p, _ = make(fake=slow, log=UsageLog(tmp_path / "requests.log", "s1"))
    closed = {"why": ""}
    p._gate = lambda: closed["why"]

    async def quit_soon():
        await asyncio.sleep(0.4)
        closed["why"] = "DA Private Coder is closed, so nothing was sent. Open it to go on with this conversation."
    started = time.monotonic()
    answer, _ = await asyncio.gather(call(p, "POST", "/v1/messages", message("private/glm-5-3")), quit_soon())
    assert time.monotonic() - started < 2
    name, last = parse(answer.content)[-1]
    assert name == "error" and last["error"]["type"] == "permission_error"
    assert last["error"]["message"] == "The reply was stopped there: " + closed["why"] and slow.closed
    [rec] = [r for r in read(tmp_path / "requests.log") if r["kind"] == "request"]
    assert rec["status"] == 502 and rec["error"].startswith("The reply was stopped there: DA Private Coder is closed")


async def test_a_reply_passed_on_stops_once_da_private_coder_is_closed(watching):
    import asyncio

    import httpx

    from test_proxy import NANO, call, make, message, parse
    upstream = SlowStream()
    p, _ = make(NANO, handler=lambda request: httpx.Response(200, stream=upstream,
                                                             headers={"content-type": "text/event-stream"}))
    closed = {"why": ""}
    p._gate = lambda: closed["why"]

    async def switch_off_soon():
        await asyncio.sleep(0.4)
        closed["why"] = "DA Private Coder was switched off for VSCodium (Back to normal), so nothing was sent."
    started = time.monotonic()
    answer, _ = await asyncio.gather(call(p, "POST", "/v1/messages", message("anthropic/claude-opus-5.5")),
                                     switch_off_soon())
    assert time.monotonic() - started < 2 and upstream.closed
    name, last = parse(answer.content)[-1]
    assert name == "error" and last["error"]["message"].startswith("The reply was stopped there: DA Private Coder was "
                                                                   "switched off for VSCodium")


def test_a_reply_stopped_on_its_way_says_its_request_was_sent(tmp_path, monkeypatch):
    """A reply stopped as it passed to Claude Code, DA Private Coder closed meanwhile (or the editor's switch changed),
    said "so nothing was sent", the gate's words for a request refused before it went: the request had been sent, and
    billed (until Nov 2026). What it says now is what happened."""
    from daprivatecoder import gate
    settings = tmp_path / "settings.json"
    settings.write_text("{}")                          # VSCodium's switch: back to normal
    g = gate.Gate("private", [("VSCodium", settings)], str(tmp_path))
    monkeypatch.setattr(gate, "window_open", lambda: False)
    assert "is closed, so nothing was sent" in g.why()
    said = g.why_replying()
    assert "nothing was sent" not in said and said.startswith("DA Private Coder was closed after this request was sent.")
    monkeypatch.setattr(gate, "window_open", lambda: True)
    assert "switched off for VSCodium (Back to normal), so nothing was sent" in g.why()
    said = g.why_replying()
    assert "nothing was sent" not in said
    assert "switched off for VSCodium (Back to normal), a change made after this request was sent" in said


async def test_a_reply_stopped_on_its_way_is_said_in_the_reply_gates_words(watching):
    """The proxy asks its reply gate (gate.Gate.why_replying) while a reply passes, its gate as each request begins."""
    import asyncio

    from test_proxy import call, make, message, parse
    slow = SlowModel()
    p, _ = make(fake=slow)
    closed = {"now": False}
    p._gate = lambda: "nothing was sent" if closed["now"] else ""
    p._reply_gate = lambda: "DA Private Coder was closed after this request was sent." if closed["now"] else ""

    async def quit_soon():
        await asyncio.sleep(0.4)
        closed["now"] = True
    started = time.monotonic()
    answer, _ = await asyncio.gather(call(p, "POST", "/v1/messages", message("private/glm-5-3")), quit_soon())
    assert time.monotonic() - started < 2 and slow.closed
    name, last = parse(answer.content)[-1]
    assert name == "error" and last["error"]["message"] == ("The reply was stopped there: DA Private Coder was closed "
                                                            "after this request was sent.")


def test_a_sessions_proxy_is_given_its_gate_for_replies_on_their_way(monkeypatch, ended):
    import socket

    from daprivatecoder import cli, gate, launcher, proxy
    made: list = []

    async def served(p, sock, ready=None, parent=None):
        made.append(p)
    monkeypatch.setattr(proxy, "serve", served)
    monkeypatch.setattr(launcher, "die_with_parent", lambda parent: None)
    monkeypatch.setenv("DAPRIVATECODER_TOKEN", "t" * 40)
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen()
    assert cli.main(["serve", "--profile", "private", "--fd", str(sock.detach())]) == 0
    [p] = made
    assert p._gate.__func__ is gate.Gate.why and p._reply_gate.__func__ is gate.Gate.why_replying
    assert p._gate.__self__ is p._reply_gate.__self__


async def test_a_reply_is_given_a_limit_in_all_whatever_keeps_it_alive(watching, monkeypatch):
    """The provider's timeouts are each read's (600 s in the proxy, 300 s in Private Mode), which a stream's
    keep-alives start again: a reply that never ended was waited on for good (until Nov 2026)."""
    from test_proxy import call, make, message, parse
    monkeypatch.setattr(watching, "REPLY_SECONDS", 0.3, raising=False)
    slow = SlowModel()
    p, _ = make(fake=slow)
    started = time.monotonic()
    answer = await call(p, "POST", "/v1/messages", message("private/glm-5-3"))
    assert time.monotonic() - started < 2 and slow.closed
    name, last = parse(answer.content)[-1]
    assert name == "error" and last["error"]["type"] == "api_error"
    assert last["error"]["message"] == "private/glm-5-3's reply took longer than 0.3 seconds, so it was stopped there. " \
                                       "Asking again may work."
    # and one that isn't streamed
    slow = SlowModel()
    p, _ = make(fake=slow)
    answer = await call(p, "POST", "/v1/messages", message("private/glm-5-3", stream=False))
    assert answer.status_code == 502 and "took longer than 0.3 seconds" in answer.json()["error"]["message"]
    assert slow.closed


# ---------------------------------------------------------------------- the page

def node(code: str):
    import json
    import shutil
    import subprocess
    if shutil.which("node") is None:
        pytest.skip("no node here to run the window's script")
    done = subprocess.run(["node", "-e", code], capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def test_the_page_looks_again_only_once_its_last_look_is_back():
    """The page asked for the state every 20 s whether or not its last request had come back: behind a keyring that
    didn't answer, each one held a worker of the server's until there were none left (until Nov 2026)."""
    import test_web
    code = test_web.script("lookAgain") + """
let lookOut = false;
const document = { hidden: false };
function editing() { return false; }
async function guarded(fn) { return fn(); }
let asked = 0, answer = null;
function refresh() { asked += 1; return new Promise((resolve) => { answer = resolve; }); }
(async () => {
  lookAgain(); lookAgain(); lookAgain();          // 20 s apart, the first still out
  const whileOut = asked;
  answer();
  await new Promise((r) => setTimeout(r, 0));
  lookAgain();
  console.log(JSON.stringify([whileOut, asked]));
})();
"""
    assert node(code) == [1, 2]


def test_the_page_waits_for_its_server_only_so_long():
    """A server that never answered left the page waiting for good: the Open buttons stayed disabled (S.busy) and
    the request was never said to have failed (until Nov 2026)."""
    import test_web
    code = test_web.script("api") + """
const TOKEN = "t";
function answerMs(path) { return path === "/api/choose-folder" ? 0 : 50; }
let signals = [];
function fetch(path, options) {
  signals.push(Boolean(options.signal));
  return new Promise((resolve, reject) => {
    if (options.signal) options.signal.addEventListener("abort", () => reject(new Error("aborted")));
  });
}
(async () => {
  let said = "";
  try { await api("POST", "/api/open", { folder: "/x" }); } catch (e) { said = e.message; }
  api("POST", "/api/choose-folder", {});            // the user's own time: no limit of the page's
  console.log(JSON.stringify([said, signals]));
  process.exit(0);
})();
"""
    assert node(code) == ["DA Private Coder didn't answer in 0.05 seconds. Try again.", [True, False]]
    limits = test_web.script("ANSWER_MS", "answerMs") + """
console.log(JSON.stringify(["/api/state", "/api/open", "/api/check", "/api/models?profile=tee", "/api/choose-folder"]
  .map(answerMs)));
"""
    assert node(limits) == [60000, 60000, 240000, 90000, 0]


# ---------------------------------------------------------------------- more of the same kind

async def test_the_pages_looks_share_one_still_on_its_way(monkeypatch):
    """However long a look at what is set up takes, the page's next ones share it rather than each taking a worker of
    the server's (they ran out, until Nov 2026)."""
    import asyncio

    import httpx

    from daprivatecoder import manager
    from daprivatecoder.server import create_app
    looked, answer = [], threading.Event()

    def state(self):
        looked.append(1)
        answer.wait(10)
        return {"version": "x"}
    monkeypatch.setattr(manager.Manager, "state", state)
    app = create_app("t" * 40, manager.Manager())
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1") as c:
            looks = [asyncio.create_task(c.get("/api/state", headers={"X-Token": "t" * 40})) for _ in range(3)]
            await asyncio.sleep(0.3)
            answer.set()
            answers = await asyncio.wait_for(asyncio.gather(*looks), 5)
        assert looked == [1] and all(a.json() == {"version": "x"} for a in answers)
    finally:
        answer.set()


def test_the_windows_name_isnt_looked_up_on_a_share(monkeypatch, tmp_path):
    """Before its window opened, DA Private Coder looked up the real path of every desktop entry's program, one on a
    share that had gone too, which held it there (until Nov 2026)."""
    import os

    from daprivatecoder import app
    apps = tmp_path / "data" / "applications"
    apps.mkdir(parents=True)
    image = tmp_path / "DAPrivateCoder.AppImage"
    image.write_text("")
    (apps / "nas-tool.desktop").write_text("[Desktop Entry]\nExec=/mnt/nas/tools/tool --flag\n")
    (apps / "daprivatecoder-gearlever.desktop").write_text(f"[Desktop Entry]\nExec={image} %U\n")
    monkeypatch.setenv("APPIMAGE", str(image))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_DATA_DIRS", str(tmp_path / "none"))
    monkeypatch.setattr(app.shares, "remote", lambda path, mountinfo=None: str(path).startswith("/mnt/nas"),
                        raising=False)
    looked: list = []
    real = os.path.realpath
    monkeypatch.setattr(os.path, "realpath", lambda p, *a, **k: looked.append(str(p)) or real(p, *a, **k))
    assert app.desktop_id() == "daprivatecoder-gearlever"
    assert not [p for p in looked if p.startswith("/mnt/nas")], looked


def test_the_search_server_ends_once_claude_code_has_gone_whatever_a_search_waits_on(tmp_path):
    import subprocess
    import sys
    script = f"""\
import asyncio, sys
sys.path[:0] = [{SRC!r}]
from daprivatecoder import leaving, search
search.END_SECONDS = 0.3

class Searching(search.SearchServer):
    async def handle(self, msg):
        await asyncio.sleep(600)              # a search whose provider never answers
leaving.run(search.serve_stdio(Searching("zero-retention", "https://nano-gpt.com/api/v1", key=lambda: "k")))
print("ended", flush=True)
"""
    started = time.monotonic()
    done = subprocess.run([sys.executable, "-c", script], input='{"jsonrpc": "2.0", "id": 1, "method": "tools/call"}\n',
                          capture_output=True, text=True, timeout=30)
    assert time.monotonic() - started < 10 and done.stdout.strip() == "ended", done.stderr
