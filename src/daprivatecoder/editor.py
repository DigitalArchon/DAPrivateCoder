"""The editor switch. Claude Code's extension in VSCodium (or VS Code) starts Claude Code through
DA Private Coder's claude-editor while its claudeCode.claudeProcessWrapper setting names it, and as
usual when it doesn't. The extension takes that setting only from the user's settings, never a
workspace's, so the switch is for every window of that editor: claude-editor then runs each session
as its folder says (folders.py), on DA Private Coder or as usual, so windows can differ. A session
started on DA Private Coder stops once the switch is off or its folder says otherwise (gate.py).

The settings file is JSON with comments, often edited by hand: only that one entry is changed, in
place, and the rest of the text is kept as it was. The result is checked (every other setting the
same) before it is written, and the file as it was is kept beside it (settings.json.daprivatecoder-backup)."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

KEY = "claudeCode.claudeProcessWrapper"
# what profile_of says of claude-editor: each session as its folder says
PER_FOLDER = ":folders"
EDITORS = (
    ("VSCodium", "~/.config/VSCodium/User/settings.json"),
    ("VSCodium (Flatpak)", "~/.var/app/com.vscodium.codium/config/VSCodium/User/settings.json"),
    ("VS Code", "~/.config/Code/User/settings.json"),
)
# where each keeps its extensions, and so the Claude Code binary its extension runs
EXTENSIONS = {
    "VSCodium": "~/.vscode-oss/extensions",
    "VSCodium (Flatpak)": "~/.var/app/com.vscodium.codium/data/vscode/extensions",
    "VS Code": "~/.vscode/extensions",
}
_SPACE = " \t\r\n"


class EditorError(Exception):
    """The editor's settings can't be changed safely; the message says what to do instead."""


def _mask(text: str, keep_strings: bool = False) -> str:
    """The text with its comments blanked out (newlines kept) and, unless `keep_strings`, the inside
    of every string too: what's left is the structure, each character where it was."""
    out: list[str] = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c == '"':
            j = i + 1
            while j < n and text[j] != '"':
                j += 2 if text[j] == "\\" else 1
            end = min(j, n - 1)
            token = text[i:end + 1]
            out.append(token if keep_strings or len(token) < 2 else '"' + "x" * (len(token) - 2) + '"')
            i = end + 1
        elif text.startswith("//", i):
            j = text.find("\n", i)
            j = n if j < 0 else j
            out.append(" " * (j - i))
            i = j
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2)
            j = n if j < 0 else j + 2
            out.append("".join("\n" if ch == "\n" else " " for ch in text[i:j]))
            i = j
        else:
            out.append(c)
            i += 1
    return "".join(out)


def loads(text: str) -> dict:
    """Settings as VS Code reads them: JSON with comments and trailing commas."""
    code = list(_mask(text, keep_strings=True))
    for m in re.finditer(r",(?=\s*[}\]])", _mask(text)):
        code[m.start()] = " "
    try:
        data = json.loads("".join(code).strip() or "{}")
    except ValueError as e:
        raise EditorError(f"isn't valid settings JSON ({e})") from None
    if not isinstance(data, dict):
        raise EditorError("isn't a JSON object")
    return data


def _value_end(s: str, v: int) -> int:
    """Where the value starting at `v` ends (exclusive), in a structure mask."""
    depth, i, n = 0, v, len(s)
    while i < n:
        c = s[i]
        if c == '"':
            j = s.find('"', i + 1)
            i = j + 1 if j >= 0 else n
            if depth == 0:
                return i
            continue
        if c in "{[":
            depth += 1
        elif c in "}]":
            if depth == 0:
                break                      # the object's end: the value ended before it
            depth -= 1
            if depth == 0:
                return i + 1
        elif c == "," and depth == 0:
            break
        i += 1
    while i > v and s[i - 1] in _SPACE:
        i -= 1
    return i


def _members(text: str) -> list[tuple[str, int, int, int]]:
    """The top-level object's entries: (key, where the key starts, where its value starts and ends)."""
    s = _mask(text)
    start = s.find("{")
    out: list[tuple[str, int, int, int]] = []
    if start < 0:
        return out
    depth, i, n = 1, start + 1, len(s)
    while i < n and depth > 0:
        c = s[i]
        if c == '"':
            j = s.find('"', i + 1)
            if j < 0:
                break
            if depth == 1:
                k = j + 1
                while k < n and s[k] in _SPACE:
                    k += 1
                if k < n and s[k] == ":":
                    v = k + 1
                    while v < n and s[v] in _SPACE:
                        v += 1
                    end = _value_end(s, v)
                    out.append((json.loads(text[i:j + 1]), i, v, end))
                    i = max(end, v + 1)
                    continue
            i = j + 1
            continue
        if c in "{[":
            depth += 1
        elif c in "}]":
            depth -= 1
        i += 1
    return out


def set_value(text: str, key: str, value) -> str:
    """The settings text with `key` set to `value`: replaced where it is, or added at the end."""
    rendered = json.dumps(value)
    for k, _, vs, ve in _members(text):
        if k == key:
            return text[:vs] + rendered + text[ve:]
    pair = f"{json.dumps(key)}: {rendered}"
    nl = "\r\n" if "\r\n" in text else "\n"            # the file's own line ends
    if not text.strip():
        return "{" + nl + "    " + pair + nl + "}" + nl
    s = _mask(text)
    close = s.rfind("}")
    if close < 0 or s.find("{") < 0:
        raise EditorError("isn't a JSON object")
    p = close - 1
    while p >= 0 and s[p] in _SPACE:
        p -= 1
    joint = (nl if s[p] in "{," else "," + nl) + "    "
    return text[:p + 1] + joint + pair + text[p + 1:]


def remove_key(text: str, key: str) -> str:
    """The settings text without `key` (as it was if it isn't there)."""
    for k, ks, _, ve in _members(text):
        if k != key:
            continue
        s = _mask(text)
        start, end = ks, ve
        j = end
        while j < len(s) and s[j] in _SPACE:
            j += 1
        if j < len(s) and s[j] == ",":
            end = j + 1                    # with the comma after it
        else:
            i = start - 1
            while i >= 0 and s[i] in _SPACE:
                i -= 1
            if i >= 0 and s[i] == ",":
                start = i                  # or, the last entry, the comma before it
        line_start = text.rfind("\n", 0, start) + 1
        eol = text.find("\n", end)
        eol = len(text) if eol < 0 else eol
        if not text[line_start:start].strip() and not s[end:eol].strip():
            start, end = line_start, min(eol + 1, len(text))     # the whole line it was on
        return text[:start] + text[end:]
    return text


def editors() -> list[tuple[str, Path]]:
    """The editors installed here, by their settings folder."""
    return [(name, Path(os.path.expanduser(p))) for name, p in EDITORS if Path(os.path.expanduser(p)).parent.is_dir()]


def wrapper_path() -> str:
    """The program the editor should run: claude-editor, DA Private Coder's script out of the PATH
    (commands.wrapper_dir, written now if it isn't as it should be), which stays where it is. Never one
    inside the AppImage, which is mounted somewhere new each run."""
    from . import commands
    return str(commands.write_editor_script())


def owner(value) -> str:
    """Whose program the process wrapper setting `value` names: "ours" (DA Private Coder's
    claude-private, or its script for another profile), "other" (another program), or "" (none: the usual)."""
    if not value:
        return ""
    return "ours" if profile_of(value) else "other"


def profile_of(value) -> str:
    """What a process wrapper of DA Private Coder's runs: PER_FOLDER for claude-editor (as each folder
    says), "private" for claude-private (set by hand: every session private); "" for another program."""
    from . import commands
    if not isinstance(value, str):
        return ""
    if os.path.basename(value) == "claude-private":
        return "private"
    path = Path(os.path.expanduser(value))
    if path.parent == commands.wrapper_dir() and path.name == commands.EDITOR_SCRIPT:
        return PER_FOLDER
    return ""


# how each is opened on a folder, as installed here (the first found)
OPEN = {
    "VSCodium": (("codium",), ("vscodium",)),
    "VSCodium (Flatpak)": (("flatpak", "run", "com.vscodium.codium"),),
    "VS Code": (("code",),),
}


def open_command(name: str) -> list[str] | None:
    """The command that opens editor `name` (on a folder given after it), or None: not found here."""
    import shutil
    for command in OPEN.get(name, ()):
        found = shutil.which(command[0])
        if found and (command[0] != "flatpak" or Path(os.path.expanduser(dict(EDITORS)[name])).parent.is_dir()):
            return [found, *command[1:]]
    return None


def started_by(binary: str, profile: str) -> list[tuple[str, Path]]:
    """The editor (name, settings file) whose switch started a session of `profile` running `binary`,
    its extension's Claude Code: the editor whose extensions hold it; else any whose switch names
    `profile` now ([]: none, so not the editor's)."""
    real = os.path.realpath(binary)
    for name, settings in EDITORS:
        root = os.path.realpath(os.path.expanduser(EXTENSIONS[name]))
        if real.startswith(root + os.sep):
            return [(name, Path(os.path.expanduser(settings)))]
    return [(name, path) for name, path in editors() if profile_of(current(path)) in (profile, PER_FOLDER)]


def current(path: Path) -> str | None:
    # UTF-8, as the editor writes it and switch reads it; one that isn't can't be read (an error in the window's every
    # look at what is set up, until Dec 2026)
    try:
        return loads(path.read_text(encoding="utf-8")).get(KEY) if path.exists() else None
    except (OSError, UnicodeDecodeError, EditorError):
        return None


def _write(path: Path, text: str) -> None:
    """The editor's settings, written whole or not at all (config.write_private), keeping the mode they had."""
    from . import config
    path = Path(os.path.realpath(path))          # through a link (stow, chezmoi, home-manager): it stays one
    path.parent.mkdir(parents=True, exist_ok=True)
    config.write_private(path, text, mode=path.stat().st_mode & 0o777 if path.exists() else 0o600)


def switch(path: Path, wrapper: str | None) -> bool:
    """Name `wrapper` as the extension's process wrapper in the settings at `path` (None: name none).
    Whether the file changed."""
    backup = path.with_name(path.name + ".daprivatecoder-backup")
    # read as it is, its line ends too: read as text, a file of CRLF lines was written back with LF ones (until Nov 2026)
    existed = path.exists()
    try:
        text = path.read_bytes().decode("utf-8") if existed else ""
    except (OSError, UnicodeDecodeError) as e:
        raise EditorError(f"{path} couldn't be read: {e}") from None
    try:
        before = loads(text)
    except EditorError as e:
        raise EditorError(f"{path} {e}, so it wasn't changed. Set {KEY} in the editor's Settings instead.") from None
    want = dict(before)
    if wrapper is None:
        want.pop(KEY, None)
    else:
        want[KEY] = wrapper
    new = set_value(text, KEY, wrapper) if wrapper is not None else remove_key(text, KEY)
    if wrapper is None and KEY in before:
        # off, with the file as on left it: the file as it was before, kept beside it. Taking the entry out left
        # an empty file as "{}", a value of null gone, and a trailing comma dropped (until Nov 2026)
        try:
            kept = backup.read_bytes().decode("utf-8")
            if set_value(kept, KEY, before[KEY]) == text and loads(kept) == want:
                new = kept
        except (OSError, UnicodeDecodeError, EditorError):
            pass
    if new == text:
        return False
    try:
        after = loads(new)
    except EditorError:
        after = None
    if after != want:
        raise EditorError(f"Editing {path} in place didn't give the settings it should, so it wasn't changed. "
                          f"Set {KEY} in the editor's Settings instead.")
    if existed:                                  # an empty file too: off gives it back as it was
        _write(backup, text)
    _write(path, new)
    return True
