"""Which folders' Claude Code runs on DA Private Coder in the editor, and on which kind of session.

The editor's extension starts Claude Code through one program for every one of its windows (its
process wrapper, the switch: commands.editor_wrapper), in the window's folder. That program runs
each session as its folder says: a folder chosen here (or one inside it, the nearest chosen
counting), on that folder's profile; any other folder as `other` says: Claude as usual (""), or a
profile. So some windows run on Anthropic's models as usual while others run private.

A folder can be chosen for itself alone (`only`), which is how opening one in the editor from the window lists it: a
folder holding every project, opened as Private, had turned each of their windows Private with it (until Dec 31 2026). A
worktree Claude Code made in such a folder is still that folder's (WORKTREES): its sessions start there, and would
have left a private project for Claude as usual.

Kept light: the launcher reads it for every session the editor starts."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

from . import config
from .config import config_dir, made

# where Claude Code makes a project's worktrees, in the project
WORKTREES = os.path.join(".claude", "worktrees")


class FoldersError(Exception):
    """The folders' file can't be read: nothing starts on a guess."""


@dataclass(frozen=True)
class Folders:
    folders: dict[str, str] = field(default_factory=dict)   # folder (absolute) -> the profile it runs on
    other: str = ""                                         # every other folder: "" (Claude as usual) or a profile
    only: frozenset[str] = frozenset()                      # those of `folders` chosen without the folders inside them

    def covers(self, folder: str, here: str) -> bool:
        """Whether `folder`, one of those chosen, says how a session in `here` (a real path) runs."""
        inside = os.path.join(folder, WORKTREES) if folder in self.only else folder
        return here == folder or here.startswith(inside.rstrip(os.sep) + os.sep)


def path() -> Path:
    return config_dir() / "editor-folders.json"


def norm(folder: str) -> str:
    return os.path.realpath(os.path.expanduser(folder))


def load() -> Folders:
    try:
        text = path().read_text(encoding="utf-8")
    except FileNotFoundError:
        return Folders()
    except OSError as e:
        raise FoldersError(f"{path()} couldn't be read: {e}") from None
    try:
        data = json.loads(text)
        chosen = data.get("folders") or {}
        other = data.get("other") or ""
        only = data.get("only") or []
        if not (isinstance(chosen, dict) and isinstance(other, str)
                and isinstance(only, list) and all(isinstance(k, str) for k in only)
                and all(isinstance(k, str) and isinstance(v, str) and v for k, v in chosen.items())):
            raise ValueError("not as written")
    except (ValueError, AttributeError) as e:
        raise FoldersError(f"{path()} isn't as DA Private Coder writes it ({e}): fix or delete it.") from None
    return Folders(dict(chosen), other, frozenset(only) & frozenset(chosen))


def save(f: Folders) -> None:
    p = path()
    made(p.parent)
    config.write_private(p, json.dumps({"folders": dict(sorted(f.folders.items())), "only": sorted(f.only),
                                         "other": f.other}, indent=2) + "\n")


def choice(f: Folders, cwd: str, resolved: bool = False) -> tuple[str, str]:
    """(the profile a session started in `cwd` runs on, "" for Claude as usual; the chosen folder that
    says so, "" for `other`). `resolved`: `cwd` is a real path already (os.getcwd()'s, which has no link in
    it), so it isn't looked up on its disk again: the window's look at the sessions running, every 20 s, and
    each session's proxy before each request, waited there on a session's folder on a share that had gone
    (until Nov 2026)."""
    here = os.path.normpath(cwd) if resolved else norm(cwd)
    best = ""
    for folder in f.folders:
        if f.covers(folder, here) and len(folder) > len(best):
            best = folder
    return (f.folders[best], best) if best else (f.other, "")


def with_folder(f: Folders, folder: str, profile: str, resolved: bool = False, only: bool | None = None) -> Folders:
    """`f` with `folder` on `profile` ("": not chosen any more), for itself alone (`only`) or with the folders inside
    it; None leaves one already chosen as it is, and takes a new one with those inside. `resolved`: `folder` is its
    real path already (shares.look's, asked in a process of its own), not looked up again here."""
    key = os.path.normpath(folder) if resolved else norm(folder)
    chosen = dict(f.folders)
    chosen.pop(key, None)
    alone = key in f.only if only is None else only
    if profile:
        chosen[key] = profile
    return Folders(chosen, f.other, f.only | {key} if profile and alone else f.only - {key})


def any_on(f: Folders) -> bool:
    """Whether any session would run on DA Private Coder: the switch is worth having on."""
    return bool(f.other or f.folders)
