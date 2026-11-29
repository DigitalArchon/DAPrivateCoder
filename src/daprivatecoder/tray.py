"""The tray icon, and making sure only one copy of the app runs. After DA Vibe Manager's tray.py.

The icon is an XApp StatusIcon where the desktop has XApp (Cinnamon, MATE, Xfce on Mint: a left
click opens the window), otherwise an Ayatana AppIndicator (a menu, as on KDE, and GNOME with the
AppIndicator extension), or the original AppIndicator with the same API (Arch packages both; CachyOS
installs neither).
An AppIndicator counts only if something shows it: a desktop with no tray (GNOME without the
extension) would otherwise hide the window to an icon nobody can see. With none, there is no tray
and closing the window quits the app, as before.

Where there is no tray only because neither AppIndicator library is installed, on a desktop that would
show one (KDE, Omarchy's quickshell, GNOME with the AppIndicator extension), a notification says so
once, and what to install for one (tell_of_library): CachyOS installs neither, and its KDE showed no icon
and said nothing of why (until Nov 2026). Where nothing would show it, installing the library wouldn't help,
and nothing is said.

A second launch (from the menu, say, while the window is in the tray) finds the first through an
abstract Unix socket named for this user and asks it to show its window, then exits. Anyone on this
computer can take an abstract name, so each side asks the other's user (SO_PEERCRED): a launch hands
over only to a copy of this user's, and a copy shows its window only for this user's launches. A name
another user took makes no copy of this one's exit: it runs, unfound by later launches. (As DA Vibe
Manager's tray.py does, Nov 2026.)
"""

from __future__ import annotations

import os
import socket
import struct
import subprocess
import sys
import threading
from pathlib import Path
from typing import Callable

from .hostenv import host_env

NAME = "DA Private Coder"
ICON = Path(__file__).parent / "web" / "icon.svg"
# the AppIndicator libraries' GObject introspection namespaces (version 0.1), in the order they are tried:
# Ayatana's, then the original's, which has the same API
INDICATORS = ("AyatanaAppIndicator3", "AppIndicator3")
# what to install for one: Ayatana's typelib, which brings the library with it, from each distribution's own
# archive (each checked there, Nov 2026: Arch's extra, Fedora 44, Ubuntu 26.04 and 24.04 (Mint 22), Debian 12 and 13,
# openSUSE Tumbleweed and Leap 15.6 and 16.0)
INDICATOR_INSTALL = {
    "arch": "sudo pacman -S libayatana-appindicator",
    "fedora": "sudo dnf install libayatana-appindicator-gtk3",
    "debian": "sudo apt install gir1.2-ayatanaappindicator3-0.1",
    "opensuse": "sudo zypper install typelib-1_0-AyatanaAppIndicator3-0_1",
}
# gdbus is given this long to hand a notification to the desktop's notification service, then ended
NOTIFY_SECONDS = 10


def _socket_name() -> bytes:
    return f"\0daprivatecoder-{os.getuid()}".encode()


def peer_uid(sock: socket.socket) -> int | None:
    """The user of the process at the other end of a Unix socket (SO_PEERCRED), or None."""
    try:
        creds = sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
    except OSError:
        return None
    return struct.unpack("3i", creds)[1]


def claim_single_instance(on_show: Callable[[], str]) -> tuple[bool, str]:
    """(True, "") if this is the only copy: it then listens for later launches (this user's), and answers
    each with what on_show() did. (False, what the running copy did) if another copy is running, which
    has been asked to show its window. A name another user holds is no copy of ours: (True, "") too."""
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        srv.bind(_socket_name())
    except OSError:
        srv.close()
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as c:
                c.settimeout(2)
                c.connect(_socket_name())
                if peer_uid(c) != os.getuid():
                    # another user holds this user's name (anyone may take an abstract one): no copy of ours
                    print(f"Another user's program holds {NAME}'s name for this user; starting anyway.", file=sys.stderr)
                    return True, ""
                c.sendall(b"show\n")
                try:
                    said = c.recv(256).decode("utf-8", "replace").strip()
                except OSError:
                    said = ""
            return False, said
        except OSError:
            return True, ""          # a stale name nobody answers on: carry on (we just won't be found)
    srv.listen(4)

    def serve():
        while True:
            try:
                conn, _ = srv.accept()
            except OSError:
                return
            with conn:
                if peer_uid(conn) != os.getuid():
                    continue                # only this user's own launches bring the window up
                conn.settimeout(2)
                try:
                    if conn.recv(64).startswith(b"show"):
                        conn.sendall((on_show() or "").encode() + b"\n")
                except OSError:
                    continue
    threading.Thread(target=serve, daemon=True, name="single-instance").start()
    return True, ""


def _tray_host() -> bool:
    """Whether something on the desktop shows AppIndicators (a StatusNotifierWatcher on the session bus)."""
    from gi.repository import Gio, GLib
    bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    reply = bus.call_sync("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "NameHasOwner",
                          GLib.Variant("(s)", ("org.kde.StatusNotifierWatcher",)), GLib.VariantType("(b)"),
                          Gio.DBusCallFlags.NONE, 1000, None)
    return bool(reply.unpack()[0])


class Tray:
    """A tray icon with Open / Quit. Made on the GTK main thread, and its callbacks run there."""

    def __init__(self, *, on_open: Callable[[], None], on_quit: Callable[[], None]):
        self.on_open, self.on_quit = on_open, on_quit
        self.kind = ""
        self._icon = None
        self._missing: set[str] = set()      # the AppIndicator namespaces that aren't installed here
        for make in (self._xapp, self._ayatana, self._appindicator):
            try:
                if make():
                    break
            except Exception:  # noqa: BLE001 - this kind isn't available here: try the next
                continue

    @property
    def available(self) -> bool:
        return bool(self.kind)

    @property
    def library_missing(self) -> bool:
        """Whether there's no tray because neither AppIndicator library is installed (not because nothing on the
        desktop would show one)."""
        return not self.available and self._missing >= set(INDICATORS)

    def _menu(self):
        import gi
        gi.require_version("Gtk", "3.0")
        from gi.repository import Gtk
        menu = Gtk.Menu()
        for label, fn in ((f"Open {NAME}", self.on_open), (None, None), ("Quit (stops its sessions)", self.on_quit)):
            item = Gtk.SeparatorMenuItem() if label is None else Gtk.MenuItem(label=label)
            if fn:
                item.connect("activate", lambda _w, f=fn: f())
            menu.append(item)
        menu.show_all()
        return menu

    def _xapp(self) -> bool:
        import gi
        gi.require_version("XApp", "1.0")
        from gi.repository import XApp
        if not XApp.StatusIcon.any_monitors():
            return False
        icon = XApp.StatusIcon()
        icon.set_name("daprivatecoder")
        icon.set_icon_name(str(ICON))
        icon.set_tooltip_text(NAME)
        icon.set_secondary_menu(self._menu())

        def activate(_icon, button, _time):
            if button == 1:
                self.on_open()
        icon.connect("activate", activate)
        icon.set_visible(True)
        self._icon, self.kind = icon, "xapp"
        return True

    def _ayatana(self) -> bool:
        return self._indicator("AyatanaAppIndicator3", "ayatana")

    def _appindicator(self) -> bool:
        # the original libappindicator, with the same API, which Arch packages as well as Ayatana's (KDE's
        # tray speaks its protocol, StatusNotifierItem)
        return self._indicator("AppIndicator3", "appindicator")

    def _indicator(self, module: str, kind: str) -> bool:
        import importlib
        import gi
        try:
            gi.require_version(module, "0.1")
            AI = importlib.import_module(f"gi.repository.{module}")
        except (ValueError, ImportError):
            self._missing.add(module)        # its typelib isn't installed
            raise
        if not _tray_host():
            return False
        ind = AI.Indicator.new("daprivatecoder", str(ICON), AI.IndicatorCategory.APPLICATION_STATUS)
        ind.set_title(NAME)
        menu = self._menu()
        ind.set_menu(menu)
        ind.set_secondary_activate_target(menu.get_children()[0])   # middle click opens the window
        ind.set_status(AI.IndicatorStatus.ACTIVE)
        self._icon, self.kind = ind, kind
        return True


def notify(title: str, body: str) -> bool:
    """A desktop notification (libnotify): whether it was shown (not when there's no notification service)."""
    try:
        import gi
        gi.require_version("Notify", "0.7")
        from gi.repository import GLib, Notify
        if not Notify.is_initted():
            Notify.init(NAME)
        n = Notify.Notification.new(title, body, str(ICON))
        # our own desktop entry (the window's): libnotify would name the default GApplication's instead,
        # and pywebview's has no id, which makes a hint of nothing and the notification fail
        n.set_hint("desktop-entry", GLib.Variant("s", GLib.get_prgname() or "daprivatecoder"))
        return bool(n.show())
    except Exception:  # noqa: BLE001 - a missed notification is no reason to interrupt anything
        return False


def os_release(paths: tuple[str, ...] = ("/etc/os-release", "/usr/lib/os-release")) -> dict[str, str]:
    """The system's os-release (the first of `paths` there is), as a dict: {} if there's none."""
    for path in paths:
        try:
            text = Path(path).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        out = {}
        for line in text.splitlines():
            name, eq, value = line.strip().partition("=")
            if eq and name and not name.startswith("#"):
                value = value.strip()
                if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                    value = value[1:-1]
                out[name] = value
        return out
    return {}


def distribution(release: dict[str, str]) -> str:
    """Whose packages the system takes (a key of INDICATOR_INSTALL), from os-release's ID and ID_LIKE: "" where it
    is none of theirs, or RHEL or its kin, whose packages (EPEL's) weren't checked."""
    ids = [w.lower() for w in (release.get("ID", "") + " " + release.get("ID_LIKE", "")).split()]
    if {"rhel", "centos"} & set(ids):
        return ""
    for w in ids:
        if w == "arch":
            return "arch"
        if w == "fedora":
            return "fedora"
        if w in ("debian", "ubuntu"):
            return "debian"
        if w == "opensuse" or w.startswith("opensuse-"):
            return "opensuse"
    return ""


def library_notice(release: dict[str, str]) -> tuple[str, str]:
    """The notification that says a tray icon needs the AppIndicator library, and what to install for one: the
    distribution's package where it is one INDICATOR_INSTALL knows, else the library and its typelib by name."""
    install = INDICATOR_INSTALL.get(distribution(release))
    if install:
        needs, how = "the Ayatana AppIndicator library", f" ({install})"
    else:
        needs = ("the Ayatana AppIndicator library for GTK 3 and its GObject introspection data "
                 "(AyatanaAppIndicator3 0.1)")
        how = " from your distribution's packages"
    body = (f"A tray icon needs {needs}, which isn't installed. If you'd like one, install it{how}, then close "
            f"{NAME} and open it again.")
    return f"{NAME} has no tray icon here", body


def _gvariant_text(text: str) -> str:
    """`text` as a GVariant string in its text form (what gdbus call reads), quoted and escaped."""
    escaped = text.replace("\\", "\\\\").replace("'", "\\'").replace("\n", "\\n")
    return f"'{escaped}'"


def tell_desktop(summary: str, body: str) -> bool:
    """`summary` and `body` as a desktop notification: whether the notification service took it. Sent as DA Toolkit's
    tell_desktop sends one, by gdbus (GLib's own, there wherever the window can open) in a process of its own, each
    parameter typed (a bare -1 is taken by gdbus for an option); its answer is waited for here, on a thread of its
    own (never the GTK main thread), NOTIFY_SECONDS at most: gdbus is told the same limit, and one that hasn't
    ended by then is killed, and let go of a second later whatever it does."""
    argv = ["gdbus", "call", "--session", "--timeout", str(NOTIFY_SECONDS), "--dest", "org.freedesktop.Notifications",
            "--object-path", "/org/freedesktop/Notifications", "--method", "org.freedesktop.Notifications.Notify",
            _gvariant_text(NAME), "uint32 0", _gvariant_text(str(ICON)), _gvariant_text(summary), _gvariant_text(body),
            "@as []", "@a{sv} {}", "int32 -1"]
    try:
        proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                start_new_session=True, env=host_env())
    except OSError:                           # no gdbus here
        return False
    try:
        out, _ = proc.communicate(timeout=NOTIFY_SECONDS + 1)
    except subprocess.TimeoutExpired:
        proc.kill()
        try:
            proc.communicate(timeout=1)
        except subprocess.TimeoutExpired:
            pass
        return False
    return proc.returncode == 0 and out.strip().startswith(b"(uint32")


def _host_there() -> bool:
    """_tray_host(), and False where the session bus can't be asked."""
    try:
        return _tray_host()
    except Exception:  # noqa: BLE001 - no session bus, or no answer within its limit: nothing would show an icon
        return False


def tell_of_library(told: Callable[[], bool], remember: Callable[[], None]) -> bool:
    """Where there's no tray because neither AppIndicator library is installed (Tray.library_missing), say once, as
    a desktop notification, that a tray icon needs one and what to install for it: only if told() says it hasn't
    been said yet, and only where something on the desktop would show the icon (_tray_host). remember() is called
    once the notification service has taken it. On a thread of its own: each step may wait (the settings file, the
    session bus, the notification service). Whether it was shown."""
    if told() or not _host_there():
        return False
    if not tell_desktop(*library_notice(os_release())):
        return False                          # not shown: said at a later start
    remember()
    return True
