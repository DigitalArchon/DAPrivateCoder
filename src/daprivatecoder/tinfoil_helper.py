"""Tinfoil's own proxy (github.com/tinfoilsh/tinfoil-proxy), as the program that signs in to a Tinfoil Pro or Ultra
plan and pays for a private session's requests with it.

Tinfoil gives a plan's allowance only to a sign-in through a program of its own; its proxy is the one it documents
for any coding agent. What the app takes from it is the sign-in alone: every request is sealed here, to the router
this app attested itself through the proxy (llm/tinfoil_plan.py), so the proxy carries what it can't read.

- **Which program**: VERSION, by its sha256 (PROGRAMS), and no other: the app's own copy in its data folder, or one
  the user installed that is the same file. Both files were built from the release's source and compared, byte for
  byte (Dec 31 2026). A download comes from the release on GitHub, over https, of the size and hash pinned here, or
  nothing is kept.
- **The sign-in** is the proxy's (`login`, `logout`): in the user's browser, kept in its own file
  (~/.tinfoil/proxy_auth.json, readable by the user alone), shared with a proxy the user runs. The app reads of that
  file only whether it holds a plan's sign-in or one that pays with API credits (`signed_in`), which it refuses to
  use: nothing is charged that the user didn't choose here.
- **Running** (`Helper`): one for each session that needs it, on 127.0.0.1 at a port of its own, ended with the
  session. While it runs, other programs on this computer could use the plan through that port.

No wait here is without a limit, and each can be stopped."""

from __future__ import annotations

import asyncio
import collections
import ctypes
import ctypes.util
import hashlib
import json
import os
import platform
import shutil
import signal
import socket
import subprocess
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from . import config, hostenv
from .netpolicy import scrubbed

VERSION = "0.4.1"
RELEASE = f"https://github.com/tinfoilsh/tinfoil-proxy/releases/download/v{VERSION}/"
# the machine -> the release's file for it, its size and its sha256
PROGRAMS = {
    "x86_64": ("tinfoil-proxy-linux-amd64", 32641184, "0c1ab7c433741e72bbfd2145d0beb58ab306ba04d7cd9fba8ec390dfd49c5c2e"),
    "aarch64": ("tinfoil-proxy-linux-arm64", 30867616, "74723a6b623611b2f474058672f0e1159e8aa7704a4992f6b51efe625dc2b213"),
}
NAME = "tinfoil-proxy"
# the whole download, and each read of it
DOWNLOAD_SECONDS = 300
READ_SECONDS = 20
# the proxy waits five minutes for the browser itself; a little longer here, so that its own words are the ones said
LOGIN_SECONDS = 320
LOGOUT_SECONDS = 30
# from its start until it has attested Tinfoil's router and listens
START_SECONDS = 45
# a program told to stop is given this long before it is told again, then killed
END_SECONDS = 2
# where the proxy signs in and out: only Tinfoil's own addresses, whatever the environment says
REDIRECTING = ("TINFOIL_OAUTH_AUTHORIZE_URL", "TINFOIL_OAUTH_TOKEN_URL", "TINFOIL_OAUTH_REVOKE_URL")
PLAN, CREDITS = "plan", "credits"

STOPPED = "The Tinfoil sign-in was stopped."


class HelperError(Exception):
    """Why Tinfoil's proxy couldn't be had, signed in or run, said as it is."""


# ---------------------------------------------------------------------- the program

def _pinned() -> tuple[str, int, str]:
    try:
        return PROGRAMS[platform.machine()]
    except KeyError:
        raise HelperError(f"Tinfoil's proxy isn't available for this computer's processor ({platform.machine()}), so a "
                          "Tinfoil plan can't be used here. A Tinfoil API key can.") from None


def own_path() -> Path:
    """The app's own copy: a name of its own for each version, so one in use is never written over."""
    return config.data_dir() / NAME / f"{NAME}-{VERSION}"


_known: dict[str, tuple[tuple, bool]] = {}          # a file -> (what it was when read, whether it is the pinned one)


def _is_pinned(path: Path) -> bool:
    """Whether the file at `path` is the pinned program (read whole once, and again only if it changed)."""
    _, size, digest = _pinned()
    try:
        st = path.stat()
        if st.st_size != size or not os.access(path, os.X_OK):
            return False
        now = (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
        known = _known.get(str(path))
        if known is None or known[0] != now:
            with open(path, "rb") as f:
                _known[str(path)] = known = (now, hashlib.file_digest(f, "sha256").hexdigest() == digest)
        return known[1]
    except OSError:
        return False


def found() -> Path | None:
    """The pinned program, if it is here: the app's own copy, else one the user installed that is the same file."""
    installed = shutil.which(NAME)
    for path in (own_path(), Path(installed) if installed else None, Path.home() / ".local" / "bin" / NAME):
        if path is not None and _is_pinned(path):
            return path
    return None


def install(stop: threading.Event | None = None, *, client=None) -> Path:
    """The pinned program, downloaded into the app's data folder if it isn't here. Blocking; `stop` ends it."""
    import httpx

    from .llm.secure_http import ProviderError, make_client
    have = found()
    if have is not None:
        return have
    name, size, digest = _pinned()
    stop = stop or threading.Event()
    url, path = RELEASE + name, own_path()
    config.made(path.parent)
    deadline = time.monotonic() + DOWNLOAD_SECONDS
    own = client is None
    client = client or make_client(url, follow_redirects=True, timeout=httpx.Timeout(READ_SECONDS))
    fd, part = tempfile.mkstemp(prefix=f".{NAME}.", dir=path.parent)
    try:
        got, read = hashlib.sha256(), 0
        with os.fdopen(fd, "wb") as out, client.stream("GET", url) as response:
            if response.status_code != 200:
                raise HelperError(f"Tinfoil's proxy couldn't be downloaded: GitHub answered HTTP {response.status_code}.")
            for chunk in response.iter_raw(1 << 16):
                if stop.is_set():
                    raise HelperError(STOPPED)
                read += len(chunk)
                if read > size:
                    break
                if time.monotonic() > deadline:
                    raise HelperError(f"Tinfoil's proxy didn't download within {DOWNLOAD_SECONDS // 60} minutes, so it "
                                      "was given up: try again later.")
                got.update(chunk)
                out.write(chunk)
        if read != size or got.hexdigest() != digest:
            raise HelperError("What GitHub sent isn't the Tinfoil proxy this version of DA Private Coder was checked "
                              "with, so it wasn't kept.")
        os.chmod(part, 0o700)
        os.replace(part, path)
    except (httpx.HTTPError, ProviderError) as e:
        raise HelperError(f"Tinfoil's proxy couldn't be downloaded: {scrubbed(str(e)) or type(e).__name__}") from e
    except OSError as e:
        raise HelperError(f"Tinfoil's proxy couldn't be kept in {path.parent}: {e.strerror or e}") from e
    finally:
        Path(part).unlink(missing_ok=True)
        if own:
            client.close()
    return path


# ---------------------------------------------------------------------- the sign-in

def auth_file() -> Path:
    """Where the proxy keeps its sign-in (its own rule)."""
    named = os.environ.get("TINFOIL_PROXY_AUTH_FILE", "").strip()
    return Path(named) if named else Path.home() / ".tinfoil" / "proxy_auth.json"


def signed_in() -> str:
    """What the proxy's sign-in pays with: PLAN, CREDITS (an API key of its own, which pays per token), or "" for no
    sign-in that still holds. Only which kind it is, is read: a plan's is renewed with a refresh token, a key has none."""
    try:
        with open(auth_file(), "rb") as f:
            kept = json.loads(f.read(1 << 16))
    except (OSError, ValueError):
        return ""
    if not isinstance(kept, dict):
        return ""
    if kept.get("refresh_token"):
        return PLAN
    if not kept.get("access_token"):
        return ""
    try:
        until = datetime.fromisoformat(str(kept.get("expires_at") or ""))
    except ValueError:
        return CREDITS
    # Go writes a time that isn't set as the year 1: a key without an end
    return CREDITS if until.year <= 1 or until > datetime.now(timezone.utc) else ""


def _clean(env: dict[str, str]) -> dict[str, str]:
    return {k: v for k, v in env.items() if k not in REDIRECTING}


def _end(process: subprocess.Popen) -> None:
    """Stop `process`: asked, asked again (the proxy ends at once at the second), then killed; never waited for
    without a limit."""
    for ask in (process.terminate, process.terminate, process.kill):
        if process.poll() is not None:
            return
        try:
            ask()
            process.wait(END_SECONDS)
        except (OSError, subprocess.TimeoutExpired):
            pass


def _said(lines) -> str:
    """The program's last words, on one line and cut short."""
    kept = [line.strip() for line in lines if line.strip() and "http" not in line.lower()]
    return scrubbed(kept[-1])[:300] if kept else ""


def _command(name: str, seconds: float, stop: threading.Event, env: dict[str, str]) -> None:
    """Run the proxy's command `name` to its end, `seconds` at most; `stop` ends it."""
    program = found()
    if program is None:
        raise HelperError("Tinfoil's proxy isn't installed.")
    with tempfile.TemporaryFile() as words:
        try:
            process = subprocess.Popen([str(program), name], stdin=subprocess.DEVNULL, stdout=words, stderr=words,
                                       start_new_session=True, env=_clean(env), preexec_fn=_dies_with_us())
        except OSError as e:
            raise HelperError(f"Tinfoil's proxy couldn't be started: {e.strerror or e}") from e
        deadline = time.monotonic() + seconds
        try:
            while process.poll() is None:
                if stop.wait(0.1):
                    raise HelperError(STOPPED)
                if time.monotonic() > deadline:
                    raise HelperError("Tinfoil's sign-in wasn't finished in time: try again.")
        finally:
            _end(process)
        if process.returncode:
            words.seek(max(0, os.fstat(words.fileno()).st_size - 4096))
            why = _said(words.read().decode(errors="replace").splitlines())
            raise HelperError(f"Tinfoil's proxy couldn't do that{f': {why}' if why else '.'}")


def login(stop: threading.Event | None = None) -> str:
    """Sign in, in the user's browser: what it pays with now (signed_in). Blocking; `stop` ends it. A plan's sign-in
    already there (the user's own proxy's) is used as it is."""
    if signed_in() == PLAN:
        return PLAN
    _command("login", LOGIN_SECONDS, stop or threading.Event(), hostenv.user_env())
    return signed_in()


def logout() -> None:
    """Sign out: the sign-in is revoked at Tinfoil and its file removed."""
    _command("logout", LOGOUT_SECONDS, threading.Event(), hostenv.host_env())


# ---------------------------------------------------------------------- running it

def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _dies_with_us():
    """For Popen's preexec_fn: SIGTERM to the program once the thread that started it is gone (with this process).
    What it calls is looked up here, before the fork."""
    try:
        prctl = ctypes.CDLL(ctypes.util.find_library("c") or None).prctl
    except (OSError, AttributeError):
        return None
    return lambda: prctl(1, signal.SIGTERM, 0, 0, 0)            # PR_SET_PDEATHSIG


class Helper:
    """The proxy, run for one session: `url` starts it if it isn't running and gives its address once it is ready."""

    def __init__(self, find=found):
        self._find = find
        self._lock = asyncio.Lock()
        self._process: subprocess.Popen | None = None
        self._url = ""
        self._closed = False

    def _run(self, port: int, began: threading.Event, lines: collections.deque) -> None:
        """The thread of one run: starts the program, reads what it says so that it never waits to say it, and lives
        as long as it does (the kernel's word to the program that its parent is gone is this thread's end)."""
        try:
            program = self._find()
            if program is None:
                raise HelperError("Tinfoil's proxy isn't installed: sign in to your Tinfoil plan in DA Private Coder's "
                                  "window (Settings, Private).")
            process = subprocess.Popen([str(program), "--bind", "127.0.0.1", "--port", str(port)],
                                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                       env=_clean(hostenv.host_env()), start_new_session=True, preexec_fn=_dies_with_us())
        except (HelperError, OSError, subprocess.SubprocessError) as e:
            lines.append(str(e))
            began.set()
            return
        self._process = process
        began.set()
        if self._closed:
            process.terminate()
        for line in process.stderr:
            lines.append(line.decode(errors="replace"))
        process.wait()

    async def url(self) -> str:
        async with self._lock:
            if self._process is not None and self._process.poll() is None and self._url:
                return self._url
            return await self._start()

    async def _start(self) -> str:
        from .llm.secure_http import USER_AGENT
        import httpx
        if self._closed:
            raise HelperError("The session is ending.")
        self._process, self._url = None, ""
        port, began, lines = _free_port(), threading.Event(), collections.deque(maxlen=20)
        url, deadline = f"http://127.0.0.1:{port}", time.monotonic() + START_SECONDS
        threading.Thread(target=self._run, args=(port, began, lines), daemon=True, name="tinfoil-proxy").start()
        try:
            async with httpx.AsyncClient(trust_env=False, timeout=2, headers={"User-Agent": USER_AGENT}) as client:
                while time.monotonic() < deadline:
                    process = self._process
                    if began.is_set() and (process is None or process.poll() is not None):
                        why = _said(lines)
                        raise HelperError(why if process is None and why else
                                          f"Tinfoil's proxy couldn't start{f': {why}' if why else '.'}")
                    if process is not None:
                        try:
                            if (await client.get(url + "/healthz")).status_code == 200:
                                self._url = url
                                return url
                        except httpx.HTTPError:
                            pass                                    # not listening yet
                    await asyncio.sleep(0.05)
            raise HelperError(f"Tinfoil's proxy wasn't ready within {START_SECONDS} seconds.")
        except BaseException:
            if self._process is not None:
                threading.Thread(target=_end, args=(self._process,), daemon=True).start()
            raise

    async def close(self) -> None:
        """End it; what doesn't end within a few seconds is let go of."""
        self._closed = True
        if self._process is not None:
            await asyncio.to_thread(_end, self._process)
