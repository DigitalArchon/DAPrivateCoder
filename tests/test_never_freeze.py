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
