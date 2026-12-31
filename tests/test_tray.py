"""The tray: one copy at a time, a second launch bringing the first up, and closing the window hiding it
there only when a tray shows it (and saying, once, that its sessions go on). Where there's none only because
no AppIndicator library is installed, on a desktop that would show its icon, a notification says once what to
install for one. Neither the session bus nor the notification service is asked: stand-ins answer for both."""

import os

import pytest

from daprivatecoder import app, tray
from daprivatecoder.manager import Manager


def test_a_second_launch_brings_the_first_up_and_says_how(monkeypatch):
    monkeypatch.setattr(tray, "_socket_name", lambda: f"\0daprivatecoder-test-{os.getpid()}".encode())
    asked = []
    assert tray.claim_single_instance(lambda: asked.append(1) or "window") == (True, "")
    assert tray.claim_single_instance(lambda: "never") == (False, "window")
    assert asked == [1]


def test_a_name_another_user_holds_is_taken_for_no_copy_of_ours(monkeypatch, capsys):
    """An abstract socket's name has no permissions: another user could bind ours first, and every
    launch then took itself for a second copy, asked the squatter to show its window, and quit."""
    import socket
    import threading

    name = f"\0daprivatecoder-test-squat-{os.getpid()}".encode()
    monkeypatch.setattr(tray, "_socket_name", lambda: name)
    squatter = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    squatter.bind(name)
    squatter.listen(1)
    heard = []

    def answer():
        conn, _ = squatter.accept()
        with conn:
            conn.settimeout(1)
            try:
                heard.append(conn.recv(64))
                conn.sendall(b"window\n")
            except OSError:
                pass
    thread = threading.Thread(target=answer, daemon=True)
    thread.start()
    monkeypatch.setattr(tray, "peer_uid", lambda sock: os.getuid() + 1)      # it is someone else's
    try:
        assert tray.claim_single_instance(lambda: "never") == (True, "")
        thread.join(3)
        assert heard in ([], [b""]), "it was asked nothing"
        assert "Another user's program holds DA Private Coder's name" in capsys.readouterr().err
    finally:
        squatter.close()


def test_another_users_program_is_told_nothing_and_shows_nothing(monkeypatch):
    import socket

    monkeypatch.setattr(tray, "_socket_name", lambda: f"\0daprivatecoder-test-other-{os.getpid()}".encode())
    asked = []
    assert tray.claim_single_instance(lambda: asked.append(1) or "window") == (True, "")
    monkeypatch.setattr(tray, "peer_uid", lambda sock: os.getuid() + 1)
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as c:
        c.settimeout(2)
        c.connect(tray._socket_name())
        try:
            c.sendall(b"show\n")                                           # it may have hung up already
            said = c.recv(256)
        except (ConnectionResetError, BrokenPipeError):
            said = b""
        assert said == b""                                                 # hung up on, untold
    assert asked == []


def test_the_peer_of_a_unix_socket_is_who_the_kernel_says():
    import socket

    a, b = socket.socketpair()
    with a, b:
        assert tray.peer_uid(a) == tray.peer_uid(b) == os.getuid()


def test_with_no_tray_there_is_none_to_hide_to(monkeypatch):
    def unavailable(self):
        raise ValueError("Namespace not available")
    for kind in ("_xapp", "_ayatana", "_appindicator"):
        monkeypatch.setattr(tray.Tray, kind, unavailable)
    t = tray.Tray(on_open=lambda: None, on_quit=lambda: None)
    assert not t.available and t.kind == ""


class Window:
    def __init__(self):
        self.calls = []

    def __getattr__(self, name):
        return lambda *a: self.calls.append(name)


class Shown:
    available = True


def test_closing_hides_to_the_tray_and_says_once_that_sessions_go_on(monkeypatch):
    said = []
    monkeypatch.setattr(tray, "notify", lambda title, body: said.append((title, body)))
    d = app.Desktop()
    d.window = Window()
    d.hide()                                     # no tray: nothing to hide to
    assert d.window.calls == [] and d.visible
    d.tray = Shown()
    d.hide()
    d.show()
    d.hide()
    assert d.window.calls == ["hide", "show", "restore", "hide"] and not d.visible
    assert len(said) == 1 and "still running" in said[0][0] and "Quit" in said[0][1]


def test_the_window_is_told_whether_closing_it_keeps_it_in_the_tray(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    m = Manager()
    monkeypatch.setattr(m, "prefs", lambda: {"theme": "dark", "recent": [], "start": "private"})
    assert m.tray is False
    m.tray = True
    assert m.state()["tray"] is True


# ---------------------------------------------------------------------- no AppIndicator library: said once

class FakeIndicator:
    """An AppIndicator module (gi.repository.AyatanaAppIndicator3 or AppIndicator3) that makes nothing real."""
    class IndicatorCategory:
        APPLICATION_STATUS = 0

    class IndicatorStatus:
        ACTIVE = 1

    class Indicator:
        @staticmethod
        def new(*a):
            return type("I", (), {"__getattr__": lambda self, name: lambda *a: None})()


def gi_with(monkeypatch, installed: set[str], host: bool):
    """GObject introspection with only `installed` of the AppIndicator namespaces (no XApp tray), and a desktop
    whose session bus has a StatusNotifierWatcher or not (`host`): neither GI nor the bus is really asked."""
    import sys

    gi = pytest.importorskip("gi")
    real = gi.require_version

    def require_version(namespace, version):
        if namespace in tray.INDICATORS:
            if namespace not in installed:
                raise ValueError(f"Namespace {namespace} not available")
            return None
        return real(namespace, version)
    monkeypatch.setattr(gi, "require_version", require_version)
    for namespace in installed:
        monkeypatch.setitem(sys.modules, f"gi.repository.{namespace}", FakeIndicator)
    monkeypatch.setattr(tray.Tray, "_xapp", lambda self: False)
    monkeypatch.setattr(tray.Tray, "_menu", lambda self: type("M", (), {"get_children": lambda self: [None]})())
    monkeypatch.setattr(tray, "_tray_host", lambda: host)


def made_tray():
    return tray.Tray(on_open=lambda: None, on_quit=lambda: None)


@pytest.mark.parametrize("installed, host, kind, missing", [
    (set(), True, "", True),                                         # neither library: installing one would help
    (set(), False, "", True),                                        # (whether anything would show it is asked later)
    ({"AyatanaAppIndicator3"}, False, "", False),                    # the library, but nothing shows its icon
    ({"AyatanaAppIndicator3"}, True, "ayatana", False),
    ({"AppIndicator3"}, True, "appindicator", False),                # the original's is just as good
])
def test_the_tray_knows_whether_it_has_none_because_no_appindicator_library_is_installed(
        monkeypatch, installed, host, kind, missing):
    gi_with(monkeypatch, installed, host)
    t = made_tray()
    assert t.kind == kind and t.library_missing is missing


class Said:
    """tell_desktop's stand-in: what would have been shown (the real one would reach the desktop)."""
    def __init__(self, takes=True):
        self.shown: list[tuple[str, str]] = []
        self.takes = takes

    def __call__(self, summary, body):
        self.shown.append((summary, body))
        return self.takes


CACHYOS = {"NAME": "CachyOS Linux", "ID": "cachyos", "ID_LIKE": "arch"}


def started(manager, monkeypatch, *, installed=frozenset(), host=True, release=CACHYOS, takes=True) -> Said:
    """One start of the app window's tray (stubbed GI, bus and notifications): what the desktop was shown."""
    gi_with(monkeypatch, set(installed), host)
    said = Said(takes)
    monkeypatch.setattr(tray, "tell_desktop", said)
    monkeypatch.setattr(tray, "os_release", lambda: release)
    d = app.Desktop()
    d.tray = made_tray()
    thread = d.tell_of_tray_library(manager)
    if thread is not None:
        thread.join(5)
        assert not thread.is_alive()
    return said


def test_with_no_appindicator_library_where_a_tray_would_show_it_a_notification_says_what_to_install_once(monkeypatch):
    m = Manager()
    said = started(m, monkeypatch)
    assert len(said.shown) == 1
    summary, body = said.shown[0]
    assert summary == "DA Private Coder has no tray icon here"
    assert "A tray icon needs the Ayatana AppIndicator library, which isn't installed." in body
    assert "(sudo pacman -S libayatana-appindicator)" in body and "open it again" in body
    assert m.prefs()["told_tray_library"] is True                     # in the window's own settings
    assert started(Manager(), monkeypatch).shown == []                # the next start says nothing


def test_with_no_appindicator_library_and_nothing_to_show_a_tray_icon_nothing_is_said(monkeypatch):
    """GNOME without the AppIndicator extension, say: the library alone wouldn't give it a tray."""
    m = Manager()
    assert started(m, monkeypatch, host=False).shown == []
    assert m.prefs()["told_tray_library"] is False                    # said once there is one, if ever


@pytest.mark.parametrize("installed", [{"AyatanaAppIndicator3"}, {"AppIndicator3"}])
@pytest.mark.parametrize("host", [True, False])
def test_with_an_appindicator_library_nothing_is_said(monkeypatch, installed, host):
    m = Manager()
    assert started(m, monkeypatch, installed=installed, host=host).shown == []
    assert m.prefs()["told_tray_library"] is False


def test_once_it_has_been_said_it_isnt_again_and_the_bus_isnt_asked(monkeypatch):
    m = Manager()
    m.told_tray_library()
    asked: list = []
    gi_with(monkeypatch, set(), True)
    monkeypatch.setattr(tray, "_tray_host", lambda: asked.append(1) or True)
    said = Said()
    monkeypatch.setattr(tray, "tell_desktop", said)
    d = app.Desktop()
    d.tray = made_tray()
    d.tell_of_tray_library(m).join(5)
    assert said.shown == [] and asked == []


def test_a_notification_the_desktop_didnt_take_is_said_at_the_next_start(monkeypatch):
    m = Manager()
    assert len(started(m, monkeypatch, takes=False).shown) == 1
    assert m.prefs()["told_tray_library"] is False
    assert len(started(m, monkeypatch).shown) == 1 and m.prefs()["told_tray_library"] is True


def test_that_it_was_said_is_kept_through_the_windows_other_changes():
    """Each change of the window's settings writes back what prefs() read: a key it left out would go."""
    m = Manager()
    m.told_tray_library()
    m.set_theme("light")
    m.set_start("tee")
    assert m.prefs()["told_tray_library"] is True and m.prefs()["theme"] == "light"


def test_the_notification_is_sent_off_the_gtk_main_thread(monkeypatch):
    """The settings file, the session bus and the notification service may each keep it waiting: the tray is made
    on the GTK main thread, which hands this on at once."""
    import inspect
    import threading
    import time

    gi_with(monkeypatch, set(), True)
    where: list = []

    def slow(summary, body):
        time.sleep(2)
        where.append(threading.current_thread().name)
        return True
    monkeypatch.setattr(tray, "tell_desktop", slow)
    d = app.Desktop()
    d.tray = made_tray()
    began = time.monotonic()
    thread = d.tell_of_tray_library(Manager())
    assert time.monotonic() - began < 0.3
    thread.join(5)
    assert where == ["tray-library"]
    assert "desktop.tell_of_tray_library(manager)" in inspect.getsource(app.main)


def test_where_there_is_a_tray_or_no_tray_yet_nothing_is_started():
    d = app.Desktop()
    assert d.tell_of_tray_library(Manager()) is None                  # no tray made (the browser)
    d.tray = Shown()
    assert d.tell_of_tray_library(Manager()) is None


ZYPPER = "sudo zypper install typelib-1_0-AyatanaAppIndicator3-0_1"


@pytest.mark.parametrize("release, install", [
    (CACHYOS, "sudo pacman -S libayatana-appindicator"),
    ({"ID": "arch"}, "sudo pacman -S libayatana-appindicator"),
    ({"ID": "omarchy", "ID_LIKE": "arch"}, "sudo pacman -S libayatana-appindicator"),
    ({"ID": "fedora", "VERSION_ID": "44"}, "sudo dnf install libayatana-appindicator-gtk3"),
    ({"ID": "ubuntu", "ID_LIKE": "debian"}, "sudo apt install gir1.2-ayatanaappindicator3-0.1"),
    ({"ID": "linuxmint", "ID_LIKE": "ubuntu debian"}, "sudo apt install gir1.2-ayatanaappindicator3-0.1"),
    ({"ID": "debian"}, "sudo apt install gir1.2-ayatanaappindicator3-0.1"),
    ({"ID": "opensuse-tumbleweed", "ID_LIKE": "opensuse suse"}, ZYPPER),
    ({"ID": "opensuse-leap", "ID_LIKE": "suse opensuse"}, ZYPPER),
])
def test_the_package_named_is_the_distributions_own(release, install):
    _, body = tray.library_notice(release)
    assert f"install it ({install})" in body


@pytest.mark.parametrize("release", [{}, {"ID": "gentoo"}, {"ID": "nixos"}, {"ID": "sles", "ID_LIKE": "suse"},
                                     {"ID": "almalinux", "ID_LIKE": "rhel centos fedora"},
                                     {"ID": "rhel", "ID_LIKE": "fedora"}])
def test_elsewhere_the_library_is_named(release):
    """Where its package's name wasn't checked (RHEL and its kin take theirs from EPEL), none is guessed."""
    _, body = tray.library_notice(release)
    assert ("the Ayatana AppIndicator library for GTK 3 and its GObject introspection data "
            "(AyatanaAppIndicator3 0.1)") in body
    assert "sudo" not in body and "from your distribution's packages" in body


def test_os_release_is_read_as_systemd_writes_it(tmp_path):
    f = tmp_path / "os-release"
    f.write_text('# a comment\nNAME="CachyOS Linux"\nID=cachyos\nID_LIKE=\'arch\'\n\nBUILD_ID=rolling\n')
    release = tray.os_release((str(tmp_path / "none"), str(f)))          # /etc's, else /usr/lib's
    assert release == {"NAME": "CachyOS Linux", "ID": "cachyos", "ID_LIKE": "arch", "BUILD_ID": "rolling"}
    assert tray.distribution(release) == "arch"
    assert tray.os_release((str(tmp_path / "none"),)) == {}


# ---------------------------------------------------------------------- the notification itself: gdbus

def fake_gdbus(tmp_path, monkeypatch, script: str):
    """A gdbus of the test's first on PATH: the real one would reach the desktop's notification service."""
    import os

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "gdbus").write_text("#!/bin/sh\n" + script)
    (bin_dir / "gdbus").chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    return tmp_path / "argv"


def test_the_notification_is_sent_by_gdbus_each_parameter_typed(tmp_path, monkeypatch):
    argv = fake_gdbus(tmp_path, monkeypatch, f'for a in "$@"; do printf "%s\\n" "$a"; done > {tmp_path / "argv"}\n'
                                             'echo "(uint32 7,)"\n')
    assert tray.tell_desktop("A summary", "It's a body") is True
    sent = argv.read_text().splitlines()
    assert sent[:5] == ["call", "--session", "--timeout", str(tray.NOTIFY_SECONDS), "--dest"]
    assert "org.freedesktop.Notifications.Notify" in sent
    assert sent[-8:] == ["'DA Private Coder'", "uint32 0", f"'{tray.ICON}'", "'A summary'", "'It\\'s a body'",
                         "@as []", "@a{sv} {}", "int32 -1"]
    assert "-1" not in sent                                            # gdbus would take it for an option


@pytest.mark.parametrize("script", ["exit 1\n", "echo 'Error: no such name'\n"])
def test_a_notification_the_service_didnt_take_is_said_so(tmp_path, monkeypatch, script):
    fake_gdbus(tmp_path, monkeypatch, script)
    assert tray.tell_desktop("A summary", "A body") is False


def test_without_gdbus_nothing_is_sent(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path))
    assert tray.tell_desktop("A summary", "A body") is False


def test_a_notification_service_that_doesnt_answer_is_waited_for_within_the_limit(tmp_path, monkeypatch):
    import time

    pid = tmp_path / "pid"
    fake_gdbus(tmp_path, monkeypatch, f"echo $$ > {pid}\nexec sleep 60\n")
    monkeypatch.setattr(tray, "NOTIFY_SECONDS", 0.5)
    began = time.monotonic()
    assert tray.tell_desktop("A summary", "A body") is False
    assert time.monotonic() - began < 3
    gone = int(pid.read_text())
    with pytest.raises(ProcessLookupError):
        os.kill(gone, 0)                                               # killed, and reaped
