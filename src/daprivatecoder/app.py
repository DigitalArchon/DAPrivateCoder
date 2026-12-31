"""The window: the local server (server.py) shown in a small app window (pywebview on the host's
GTK and WebKitGTK), or in the web browser when there's no WebKitGTK or no display. After DA Vibe
Manager's app.py. Closing the window hides it to the tray (tray.py), where there is one: DA Private
Coder is still open, so the sessions on it go on until Quit. With no tray, closing it quits."""

from __future__ import annotations

import argparse
import asyncio
import os
import secrets
import shlex
import signal
import socket
import sys
import threading
import time
from pathlib import Path

from . import leaving, recentguard, shares
from .hostenv import HOST_TYPELIB_DIRS, open_url, set_for_self

NAME = "DA Private Coder"
DESKTOP_ID = "daprivatecoder"
WEBKIT_INSTALL = ("Ubuntu, Mint, Debian: sudo apt install gir1.2-webkit2-4.1 · Fedora: sudo dnf install webkit2gtk4.1 · "
                  "Arch, CachyOS: sudo pacman -S webkit2gtk-4.1")
WINDOW_SIZE = (1520, 980)              # the whole dashboard at once, on a 1920x1080 screen too (web/style.css)
MIN_SIZE = (400, 480)
SCREEN_MARGIN = (40, 100)            # for the panel, the title bar and some desk around it
BACKGROUND = {"dark": "#111418", "light": "#f4f6f9", "system": "#111418"}
# the folder chooser's start folder is given this long to answer (a share that has gone: it starts elsewhere), and
# GTK this long to open the chooser, else it is given up
START_SECONDS = 1.0
OPEN_SECONDS = 10.0
# the window's server is given this long to start, and to stop once quit (it gives open requests 3 s)
SERVER_START_SECONDS = 30.0
SERVER_STOP_SECONDS = 5.0


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Desktop:
    """What the page can't do itself inside the app window: the folder chooser (GTK's, on the main
    thread). The page reaches it through the server (token only): pywebview's own JS bridge builds
    its functions with `new Function`, which the page's Content-Security-Policy rightly refuses.
    Also the window's place in the tray: shown, or hidden there."""

    def __init__(self):
        self.window = None
        self.tray = None
        self.visible = True
        self._told = False
        # set as DA Private Coder quits: a folder chooser's wait for the user's choice ends with it
        self.closing = threading.Event()

    @property
    def has_tray(self) -> bool:
        return bool(self.tray and self.tray.available)

    def show(self) -> None:
        """On the GTK main thread."""
        if self.window is not None:
            self.window.show()
            self.window.restore()
            self.visible = True

    def hide(self) -> None:
        """To the tray (on the GTK main thread). The first time, a notification says what it means: the
        sessions on DA Private Coder go on, which a closed window would otherwise suggest they don't. It is
        shown from a thread of its own: libnotify asks the desktop's notification service over D-Bus and waits
        for its answer, which on the GTK main thread froze the window while the service didn't answer (until
        Nov 2026)."""
        if self.window is None or not self.has_tray:
            return
        self.window.hide()
        self.visible = False
        if not self._told:
            self._told = True
            from .tray import notify
            threading.Thread(target=notify, args=(
                "DA Private Coder is still running in the tray",
                "Sessions using it keep working. To stop them, choose Quit from its tray icon."),
                daemon=True, name="notification").start()

    def make_tray(self, on_quit, then=None) -> None:
        """The tray icon, made on the GTK main thread as tray.py's Tray must be (from pywebview's on_started, on a
        thread of its own: it was made there, against GTK's rule, until Nov 2026); `then` is told once it is."""
        from gi.repository import GLib

        def make():
            from .tray import Tray
            try:
                self.tray = Tray(on_open=self.show, on_quit=on_quit)
            finally:
                if then is not None:
                    then()
            return False
        GLib.idle_add(make)

    def tell_of_tray_library(self, manager) -> threading.Thread | None:
        """Where there's no tray only because the AppIndicator library isn't installed, a notification says once what
        to install for one (tray.tell_of_library), from a thread of its own (the thread; None where none is due): it
        reads the settings, asks the session bus and waits on the notification service, none of which the GTK main
        thread, which made the tray, may wait for. It is remembered in the window's settings once shown."""
        if not getattr(self.tray, "library_missing", False):
            return None
        from .manager import UserError
        from .tray import tell_of_library

        def told() -> bool:
            return manager.prefs()["told_tray_library"]

        def remember() -> None:
            try:
                manager.told_tray_library()
            except (OSError, UserError):      # not remembered: said again at the next start
                pass
        thread = threading.Thread(target=tell_of_library, args=(told, remember), daemon=True, name="tray-library")
        thread.start()
        return thread

    def choose_folder(self, start: str = "") -> str:
        """The folder the user picks ("" if they cancel, or DA Private Coder quits meanwhile). Blocks until they do
        (on the server's worker, never the GTK main thread). The folder it starts in is looked at here first, in a
        process of its own given START_SECONDS (shares.look): a remembered folder on a share that had gone was statted
        on the GTK main thread, which froze the window for good (until Nov 2026). One that doesn't answer in time, or
        isn't a folder, isn't started in. The chooser is the window's own (transient for it, and gone with it), and
        one GTK hasn't opened within OPEN_SECONDS is given up and never opened late."""
        from gi.repository import GLib, Gtk

        if start:
            try:
                is_dir, _ = shares.look(start, START_SECONDS)
            except shares.Gone:
                is_dir = False
            start = start if is_dir else ""
        result: dict = {}
        opened, done, deciding = threading.Event(), threading.Event(), threading.Lock()
        state = {"given_up": False}

        def run():
            try:
                with deciding:
                    if state["given_up"] or self.closing.is_set():
                        return False
                    opened.set()
                dialog = Gtk.FileChooserDialog(title="The folder to work in", action=Gtk.FileChooserAction.SELECT_FOLDER)
                dialog.add_buttons("Cancel", Gtk.ResponseType.CANCEL, "Open", Gtk.ResponseType.ACCEPT)
                dialog.set_modal(True)
                parent = getattr(self.window, "native", None)
                if isinstance(parent, Gtk.Window):
                    dialog.set_transient_for(parent)
                    dialog.set_destroy_with_parent(True)
                if start:
                    dialog.set_current_folder(start)
                # the folder chosen kept out of the desktop's recent files list (recentguard)
                if recentguard.run(dialog) == Gtk.ResponseType.ACCEPT:
                    result["folder"] = dialog.get_filename() or ""
                dialog.destroy()
            finally:
                done.set()
            return False

        GLib.idle_add(run)
        if not opened.wait(OPEN_SECONDS):
            with deciding:
                if not opened.is_set():
                    state["given_up"] = True     # the GTK main loop never came to it: it won't open late
                    return ""
        while not done.wait(0.5):
            if self.closing.is_set():
                return ""
        return result.get("folder", "")


def window_size(screen: tuple[int, int] | None = None) -> tuple[int, int]:
    """The window's size, fitted to `screen` (its monitor's geometry: read here when not given)."""
    width, height = WINDOW_SIZE
    if screen is None:
        try:
            from gi.repository import Gdk
            display = Gdk.Display.get_default()
            monitor = display.get_primary_monitor() or display.get_monitor(0)
            geometry = monitor.get_geometry()
            screen = (geometry.width, geometry.height)
        except Exception:  # noqa: BLE001 - no display to ask: the size as it is
            screen = None
    if screen:
        width, height = min(width, screen[0] - SCREEN_MARGIN[0]), min(height, screen[1] - SCREEN_MARGIN[1])
    return max(width, MIN_SIZE[0]), max(height, MIN_SIZE[1])


def desktop_id() -> str:
    """The name the window identifies itself by (X11 WM_CLASS, Wayland app_id), which desktops match to
    an installed .desktop file for its icon. AppImage integrators (Gear Lever, AppImageLauncher) install
    our entry under a name of their own: running from an AppImage, the name of the installed entry that
    launches it; otherwise "daprivatecoder". From DA Vibe Manager's app.py."""
    appimage = os.environ.get("APPIMAGE")
    if not appimage:
        return DESKTOP_ID
    target = os.path.realpath(appimage)
    data_home = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    dirs = [data_home] + (os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share").split(":")
    for base in dict.fromkeys(d for d in dirs if d):
        apps = Path(base) / "applications"
        try:
            entries = sorted(apps.rglob("*.desktop"))
        except OSError:
            continue
        for f in entries:
            try:
                lines = f.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                continue
            for line in lines:
                key, _, value = line.partition("=")
                key, value = key.strip(), value.strip()
                if key == "TryExec" and value:
                    program = value
                elif key == "Exec" and value:
                    try:
                        program = shlex.split(value)[0]
                    except (ValueError, IndexError):
                        continue
                else:
                    continue
                program = os.path.expanduser(program)
                # a program on a network share isn't looked up on its disk (it is the AppImage only where that is
                # one too): one whose share had gone held DA Private Coder before its window opened (until Nov 2026)
                if os.path.isabs(program) and shares.remote(program) and not shares.remote(target):
                    continue
                if os.path.realpath(program) == target:
                    return str(f.relative_to(apps))[:-len(".desktop")].replace("/", "-")
    return DESKTOP_ID


def window_icon() -> str | None:
    """The icon file for the window itself (X11 shows it; Wayland takes the desktop entry's)."""
    appdir = os.environ.get("APPDIR")
    for path in ([Path(appdir) / "daprivatecoder.png"] if appdir else []) + [Path(__file__).parent / "web" / "icon.svg"]:
        if not path.is_file():
            continue
        try:
            import gi
            gi.require_version("GdkPixbuf", "2.0")
            from gi.repository import GdkPixbuf
            GdkPixbuf.Pixbuf.new_from_file(str(path))    # GTK would refuse a file it can't load
            return str(path)
        except Exception:  # noqa: BLE001 - no loader for it: try the next, or go without
            continue
    return None


def _bundled_girepository() -> None:
    """Fill gaps in the host's GObject introspection from the copies bundled in the AppImage (outside
    it there are none, and this does nothing); the host's own always win. As DA Vibe Manager does:
    PyGObject is built against girepository-2.0, which Debian and Ubuntu package apart from GLib, and
    GTK's typelibs refer to base ones that Arch packages apart."""
    import ctypes

    fallback = Path(sys.executable).resolve().parents[2] / "lib/girepository-fallback"
    if not fallback.is_dir():
        return
    try:
        ctypes.CDLL("libgirepository-2.0.so.0")
    except OSError:
        ctypes.CDLL(str(fallback / "libgirepository-2.0.so.0"), mode=ctypes.RTLD_GLOBAL)
    missing = [str(d) for d in sorted((fallback / "typelibs").glob("*"))
               if not any(os.path.exists(f"{h}/{d.name}.typelib") for h in HOST_TYPELIB_DIRS)]
    if missing:
        current = os.environ.get("GI_TYPELIB_PATH")
        set_for_self("GI_TYPELIB_PATH", ":".join(missing + ([current] if current else [])))


def browser_opener(port: int, launches):
    """What opens the default browser on the app: on a one-time code (server.Launches), never the token,
    since what a browser is opened with is on its command line, which every user of this computer can read.
    As DA Vibe Manager's does (41f957d); it says whether a browser could be started."""
    def open_in_browser() -> bool:
        # the browser gets the environment as it was (hostenv.open_url): not this process's GTK_USE_PORTAL=0
        return open_url(f"http://127.0.0.1:{port}/#c={launches.new()}") is not False
    return open_in_browser


def window_problem(girepository: Exception | None = None) -> str | None:
    """Why the app window can't open here (no WebKitGTK, no display), or None if it can. The bundled girepository's
    typelibs are named first (_bundled_girepository: main calls it, before any thread starts), and what stopped that
    (`girepository`: no GLib on this computer at all) means no window, said as any other."""
    if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return "There is no graphical display."
    if girepository is not None:
        return f"The app window needs WebKitGTK 4.1, which isn't installed ({girepository}). Install it ({WEBKIT_INSTALL})"
    try:
        import gi
        from gi.repository import GLib

        GLib.set_prgname(desktop_id())       # before Gtk: its class and app_id, for the desktop's icon
        GLib.set_application_name(NAME)
        gi.require_version("Gtk", "3.0")
        gi.require_version("WebKit2", "4.1")
        from gi.repository import Gtk, WebKit2  # noqa: F401
    except Exception as e:  # noqa: BLE001 - a missing typelib, an old GLib: all mean "no window"
        return f"The app window needs WebKitGTK 4.1, which isn't installed ({e}). Install it ({WEBKIT_INSTALL})"
    return None


def own_dialogs() -> None:
    """GTK's own folder chooser, never the desktop portal's, where the environment asks GTK for the
    portal's (GTK_USE_PORTAL=1, which some KDE desktops set). DA Private Coder isn't dumpable
    (no_core_dumps), and xdg-desktop-portal refuses every request of a process that isn't ("Unable to
    open /proc/PID/root", measured with 1.20.0), so choosing the folder to work in would never open.
    Set for this process only: the terminals and programs it starts get the value it was (hostenv).
    As DA Vibe Manager's and DA Toolkit's own_dialogs."""
    if os.environ.get("GTK_USE_PORTAL", "").startswith("1"):
        set_for_self("GTK_USE_PORTAL", "0")


def stop_on_signals(server) -> threading.Event:
    """In the browser, the signals that end DA Private Coder (Ctrl+C, SIGTERM, a logout's SIGHUP) ask the server to stop,
    as Quit does, so the window's server ends and the recent files list is put back; a second one stops without waiting
    for open requests, and ends the process at once (the event returned is set then: wait_for_server). Until Nov 2026
    Ctrl+C was a KeyboardInterrupt in the main thread's join of the server's thread, which Python 3.12 then takes for
    ended: the process left with that thread killed and none of this done, and SIGTERM and SIGHUP had no handler at all
    (DA Toolkit's stop_on_signals). The app window has its own (on_started)."""
    again = threading.Event()

    def stop(signum, frame) -> None:
        if server.should_exit:
            server.force_exit = True
            again.set()
        server.should_exit = True
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, stop)
    return again


def wait_for_server(thread: threading.Thread, server, again: threading.Event | None = None,
                    stop_seconds: float | None = None) -> bool:
    """In the browser: until the server's thread ends (Quit in the page, a signal), but once it was asked to stop, no
    longer than SERVER_STOP_SECONDS, and not at all after a second signal; whether it ended. The server reads that it
    was asked from its event loop: one held up by something that never answered never would, and the process stayed,
    Ctrl+C and SIGTERM read and nothing done about them, until Nov 2026 (DA Toolkit's wait_for_server). What isn't
    done by then is let go (leaving.leave)."""
    stop_seconds = SERVER_STOP_SECONDS if stop_seconds is None else stop_seconds
    asked = None
    while thread.is_alive():
        thread.join(0.2)
        if server.should_exit:
            asked = asked if asked is not None else time.monotonic()
            if (again is not None and again.is_set()) or time.monotonic() - asked >= stop_seconds:
                return not thread.is_alive()
    return True


def window_server(config, closing: asyncio.Event):
    """uvicorn's Server for the window's API, which sets `closing` as it begins to stop, before it waits for the calls
    still under way: the API answers them then (server.create_app), and none is left for uvicorn to cancel after its
    graceful 3 s, with a CancelledError's traceback printed (until Dec 2026)."""
    import uvicorn

    class WindowServer(uvicorn.Server):
        async def shutdown(self, sockets=None) -> None:
            closing.set()
            await super().shutdown(sockets)
    return WindowServer(config)


def main(argv: list[str] | None = None) -> None:
    import uvicorn

    from . import commands, tinfoil_helper
    from .manager import Manager
    from .server import Launches, create_app

    ap = argparse.ArgumentParser(prog="daprivatecoder", description=f"{NAME}: Claude Code on NanoGPT's private models")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--browser", action="store_true", help="open in the web browser instead of the app window")
    mode.add_argument("--window", action="store_true", help="open the app window (the default)")
    ap.add_argument("--no-open", action="store_true", help="with the browser: only print the URL")
    ap.add_argument("--port", type=int, default=0, help="port to listen on (default: random)")
    args = ap.parse_args(argv)
    own_dialogs()                    # before GTK's first dialog, which reads it once
    girepository = None
    if not (args.browser or args.no_open):
        # the bundled girepository's typelibs, which GTK reads from the environment, named now: every write to the
        # environment comes before any thread starts (the single-instance claim's, below), since a setenv while
        # another thread reads the environment can crash the process (Dec 2026). What stops it (a computer without
        # GLib, where the bundled girepository can't load) means no window: said by window_problem, as it was when
        # this ran there, and the app runs in the browser
        try:
            _bundled_girepository()
        except Exception as e:  # noqa: BLE001 - a library that won't load: all mean "no window"
            girepository = e

    # one copy at a time: a second launch (the menu, while this one is in the tray) brings this one up
    from . import tray as tray_mod
    shown: dict = {}

    def show_from_elsewhere() -> str:
        if shown.get("show"):
            return shown["show"]()
        return "starting"
    first, said = tray_mod.claim_single_instance(show_from_elsewhere)
    if not first:
        print({"window": f"{NAME} is already running: its window was brought up.",
               "browser": f"{NAME} is already running: it was opened in your web browser."}.get(
            said, f"{NAME} is already running (with --no-open, at the address it printed)."), file=sys.stderr)
        return

    token = secrets.token_urlsafe(32)
    port = args.port or _free_port()
    use_browser = args.browser or args.no_open
    notice = ""
    if not use_browser:
        problem = window_problem(girepository)
        if problem:
            use_browser, notice = True, f"{problem}. Running in your web browser until then."
            print(notice, file=sys.stderr)
    desktop = None if use_browser else Desktop()
    manager = Manager(ui_notice=notice, can_choose_folder=desktop is not None)
    # no proxy of Tinfoil's runs yet, whatever a window that crashed left said of its own (before any session may ask)
    manager.proxy.stop()
    # DA Private Coder is open: sessions may send while this process runs, however it ends (gate.py)
    from . import gate
    gate.hold()
    # Tinfoil's proxy, where a profile is on a Tinfoil plan, it is set up and the user didn't stop it
    stop_watching = threading.Event()
    threading.Thread(target=manager.watch_proxy, args=(stop_watching,), daemon=True, name="tinfoil-proxy-watch").start()
    try:
        commands.refresh()                   # an AppImage that moved: the commands it installed follow it
    except OSError:
        pass

    def quit_all():
        server.should_exit = True
        if desktop is not None and desktop.window is not None:
            from gi.repository import GLib
            GLib.idle_add(lambda: (desktop.window.destroy(), False)[1])

    launches = Launches()
    closing = asyncio.Event()
    app = create_app(token, manager, desktop, on_quit=lambda: quit_all(), launches=launches, closing=closing)
    server = window_server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", http="h11",
                                          ws="none", loop="asyncio", lifespan="off", timeout_graceful_shutdown=3),
                           closing)
    # on a loop whose workers aren't waited for as it ends (leaving.run): asyncio.run gave them 300 s, and Python
    # then waited for each for good (one on a keyring that never answered, say)
    thread = threading.Thread(target=lambda: leaving.run(server.serve()), daemon=True, name="window-server")
    thread.start()
    started = time.monotonic()
    while not server.started:
        if not thread.is_alive():
            raise SystemExit("The window's server failed to start.")
        if time.monotonic() - started > SERVER_START_SECONDS:
            server.should_exit = True
            raise SystemExit(f"The window's server didn't start within {SERVER_START_SECONDS:g} seconds.")
        time.sleep(0.05)
    base = f"http://127.0.0.1:{port}"
    # the token in the fragment, which a browser never sends anywhere (nor keeps in a server's logs); the
    # page moves it out of the address bar (web/app.js)
    url = f"{base}/#t={token}"
    open_in_browser = browser_opener(port, launches)

    try:
        if use_browser:
            again = stop_on_signals(server)
            told = f"{NAME} is running. Open this address (keep it to yourself: it opens the app):\n{url}"
            if args.no_open or sys.stdout.isatty():
                print(told, flush=True)
            else:
                print(f"{NAME} is running, in your web browser.", flush=True)     # stdout may be the session's log
            if not args.no_open:
                if not open_in_browser() and not sys.stdout.isatty():
                    print(f"No web browser could be started. {told}", flush=True)      # the only way in, then

                def open_again() -> str:
                    open_in_browser()                # a page of its own, on a code of its own
                    return "browser"
                shown["show"] = open_again
            # until Quit in the page, or Ctrl+C; once asked, SERVER_STOP_SECONDS at most
            if not wait_for_server(thread, server, again) and not again.is_set():
                print(f"{NAME}'s server didn't stop within {SERVER_STOP_SECONDS:g} seconds of being asked to, so "
                      f"{NAME} was ended without waiting for it.", file=sys.stderr, flush=True)
        else:
            import webview
            from gi.repository import GLib

            theme = manager.prefs()["theme"]
            width, height = window_size()
            window = webview.create_window(NAME, f"{base}/?desktop=1#t={token}", width=width, height=height, min_size=MIN_SIZE,
                                           text_select=True, background_color=BACKGROUND.get(theme, "#111418"))
            desktop.window = window

            def on_closing():
                if desktop.has_tray and not server.should_exit:
                    desktop.hide()
                    return False                 # still open, in the tray: its sessions go on
                server.should_exit = True
                return True
            window.events.closing += on_closing

            def show_window() -> str:
                GLib.idle_add(lambda: (desktop.show(), False)[1])
                return "window"

            def on_started():
                def made() -> None:
                    manager.tray = desktop.has_tray
                    desktop.tell_of_tray_library(manager)
                desktop.make_tray(quit_all, made)
                shown["show"] = show_window

                def close(*_):
                    quit_all()
                    return False
                for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
                    GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, sig, close)

            # pywebview's own dialogs and the page's <input type="file">, if it ever has one, keep
            # their files out of the recent files list too (recentguard)
            recentguard.guard_pywebview(window)
            webview.start(on_started, gui="gtk", private_mode=True, icon=window_icon())
    except KeyboardInterrupt:
        pass
    finally:
        recentguard.put_back()          # GTK writes the list from its model as the loop ends
        # closed: its sessions stop at their next request from now on, and a folder chooser left open stops waiting
        gate.let_go()
        # Tinfoil's proxy, asked to end while the server is; one that doesn't in time gets the kernel's word as this
        # process ends
        stop_watching.set()
        ending = threading.Thread(target=manager.proxy.close, daemon=True, name="tinfoil-proxy-stop")
        ending.start()
        if desktop is not None:
            desktop.closing.set()
        server.should_exit = True
        # in the browser, wait_for_server has waited for it already, as long as it is waited for
        thread.join(timeout=1 if use_browser else SERVER_STOP_SECONDS)
        ending.join(timeout=0.5 if server.force_exit else tinfoil_helper.STOP_SECONDS)       # asked twice: at once
        # and the process ends, whatever its workers still wait on (a keyring, a share): Python would wait for them
        leaving.leave()
