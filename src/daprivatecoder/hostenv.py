"""The environment for programs DA Private Coder starts (a terminal with Claude Code in it, the user's editor, a
helper). When DA Private Coder runs from an AppImage, the AppImage runtime adds variables describing its own mount,
and AppRun the CA store it chose; they mean nothing to those programs, and another AppImage started from that
terminal would misread them, so they are left out. A program that is part of the app's own work gets the
environment as no_telemetry.seal() left it (host_env); one the app only opens for the user gets theirs, as it was
before (user_env). From DA Vibe Manager's hostenv.py."""

from __future__ import annotations

import os
import threading

# where the system keeps its GObject introspection typelibs (Fedora, Debian/Ubuntu, Arch)
HOST_TYPELIB_DIRS = ("/usr/lib64/girepository-1.0", "/usr/lib/x86_64-linux-gnu/girepository-1.0",
                     "/usr/lib/girepository-1.0")
APPIMAGE_VARS = ("APPIMAGE", "APPDIR", "ARGV0", "OWD", "APPIMAGE_EXTRACT_AND_RUN")
# AppRun names here the variables it set itself (the CA store)
APPRUN_SET = "DAPRIVATECODER_APPRUN_SET"
# variables DA Private Coder changed for itself, with their values before (None: they weren't set)
ORIGINAL: dict[str, str | None] = {}


def set_for_self(name: str, value: str) -> None:
    """Set an environment variable for DA Private Coder's own process only: host_env() gives children
    the value it had before."""
    ORIGINAL.setdefault(name, os.environ.get(name))
    os.environ[name] = value


def host_env(**extra: str) -> dict[str, str]:
    """The environment for a program that is part of the app's own work (a helper: the notification's gdbus): the
    environment as it was, as no_telemetry.seal() left it (no switch for telemetry, every off switch set)."""
    return _as_it_was(os.environ, extra)


def user_env(**extra: str) -> dict[str, str]:
    """The environment for a program the app only opens for the user (their browser, their editor, their terminal,
    their own Claude Code run as usual): theirs as it was before the app sealed its own
    (no_telemetry.user_environment), so their own settings, an OTEL_ one of theirs included, and their programs'
    updates stay theirs. (DA Vibe Manager's hostenv.user_env, Dec 2026.)"""
    from . import no_telemetry
    return _as_it_was(no_telemetry.user_environment(), extra)


def _as_it_was(base, extra: dict[str, str]) -> dict[str, str]:
    """`base` without what the AppImage set (its runtime's variables, and those AppRun names), with what
    set_for_self changed as it was, and `extra`."""
    drop = set(APPIMAGE_VARS) | set((base.get(APPRUN_SET) or "").split()) | {APPRUN_SET}
    env = {k: v for k, v in base.items() if k not in drop}
    for name, value in ORIGINAL.items():
        if value is None:
            env.pop(name, None)
        else:
            env[name] = value
    env.update(extra)
    return env


_ENVIRON = threading.Lock()


def _set(values: dict[str, str | None]) -> None:
    for name, value in values.items():
        if value is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = value


def _sealed(name: str) -> bool:
    """Whether no_telemetry.seal() takes the variable `name` out of the environment or sets it."""
    from . import no_telemetry
    return name in no_telemetry.OFF or name in no_telemetry.INJECTED or any(
        name.startswith(key) if key.endswith("_") else name == key for key in no_telemetry.SWITCHES)


def open_url(url: str) -> bool:
    """webbrowser.open(`url`), the browser it starts given what set_for_self changed as it was (GTK_USE_PORTAL
    above all: this process's 0, which the portal's refusal of an undumpable process needs, would have the
    browser's own file dialogs skip the portal the desktop asks for), and the user's own telemetry settings as
    they were (user_env's rule: the browser is the user's). webbrowser takes no environment of its own: the
    variables are put back for the call, under a lock, and set again after it. The cross-app standard, Nov 2026."""
    import webbrowser

    from . import no_telemetry

    with _ENVIRON:
        # and the user's own telemetry settings, as they were before the app sealed its own environment
        # (no_telemetry.user_environment): each variable seal() takes out or sets, put back as the user had it for
        # the call, and nothing else
        before = no_telemetry.user_environment()
        theirs: dict[str, str | None] = {name: before.get(name) for name in set(before) | set(os.environ)
                                         if _sealed(name) and before.get(name) != os.environ.get(name)}
        theirs.update(ORIGINAL)
        mine = {name: os.environ.get(name) for name in theirs}
        _set(theirs)
        try:
            return webbrowser.open(url)
        finally:
            _set(mine)
