"""The environment for programs DA Private Coder starts (a terminal with Claude Code in it, the user's editor, a
helper). When DA Private Coder runs from an AppImage, the AppImage runtime adds variables describing its own mount,
and AppRun the CA store it chose; they mean nothing to those programs, and another AppImage started from that
terminal would misread them, so they are left out. A program that is part of the app's own work gets the
environment as no_telemetry.seal() left it (host_env); one the app only opens for the user gets theirs, as it was
before (user_env). From DA Vibe Manager's hostenv.py."""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess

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


def _browsers(url: str, env: dict[str, str]) -> list[list[str]]:
    """What opens `url` in the user's browser, as their environment `env` names it: each of BROWSER's commands (as
    webbrowser reads it: %s for the address, else it goes last), then xdg-open. (DA Vibe Manager's hostenv.)"""
    found = []
    for entry in (env.get("BROWSER") or "").split(os.pathsep):
        try:
            parts = shlex.split(entry)
        except ValueError:
            continue
        if parts and shutil.which(parts[0], path=env.get("PATH")):
            found.append([a.replace("%s", url) for a in parts] if any("%s" in a for a in parts) else [*parts, url])
    opener = shutil.which("xdg-open", path=env.get("PATH"))
    if opener:
        found.append([opener, url])
    return found


def _launch(argv: list[str], env: dict[str, str]) -> bool:
    """`argv` started on its own, in a session of its own, with `env`, and never waited for: whether it could be
    started. What it prints goes where this process's does, as webbrowser's browsers' did."""
    try:
        subprocess.Popen(argv, env=env, stdin=subprocess.DEVNULL, start_new_session=True, close_fds=True)
    except OSError:
        return False
    return True


def open_url(url: str) -> bool:
    """The user's browser on `url`, started as the user's editor and terminal are: BROWSER's command, else xdg-open
    (_browsers), with the user's own environment (user_env: as it was before no_telemetry.seal(), an OTEL_ setting of
    theirs included, and what set_for_self changed for this process as it was, GTK_USE_PORTAL above all), never waited
    for. Whether one could be started: where there is none, False, and the caller says so (app.main prints the
    address). Until Dec 2026 webbrowser.open started it with this process's own environment, put back for the call:
    os.environ changed under the server's and the workers' threads, which a setenv while another thread reads the
    environment can crash. After seal() nothing here writes to os.environ."""
    if str(url).startswith("-"):                # never an option of the opener's
        return False
    env = user_env()
    return any(_launch(argv, env) for argv in _browsers(str(url), env))
