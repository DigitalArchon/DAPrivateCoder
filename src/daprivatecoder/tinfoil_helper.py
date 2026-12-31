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
- **Running** (`Runner`): one, by DA Private Coder's window, for every session on a plan, on 127.0.0.1 at the proxy's
  own usual port. The user starts and stops it there, and it ends with the window. What it is doing is kept in a
  file (`shared_path`) the sessions read (`Shared`): one that is stopped stops them, since none runs a proxy of its own.
  While it runs, other programs on this computer can use the plan through it.

No wait here is without a limit, and each can be stopped."""

from __future__ import annotations

import asyncio
import collections
import contextlib
import ctypes
import ctypes.util
import hashlib
import json
import os
import platform
import re
import shutil
import signal
import socket
import subprocess
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, NamedTuple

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
# where it listens: its own usual port, or the next free one of these where another program has that
PORTS = range(3301, 3310)
# started again by itself, unless stopped: this long after it ended or couldn't start, then the next, and the last each
# time after that
AGAIN_SECONDS = (2, 5, 15, 30, 60)
# a program told to stop is given this long before it is told again, then killed
END_SECONDS = 2
# and Stop waits this long for that
STOP_SECONDS = 5
# where the proxy signs in and out: only Tinfoil's own addresses, whatever the environment says
REDIRECTING = ("TINFOIL_OAUTH_AUTHORIZE_URL", "TINFOIL_OAUTH_TOKEN_URL", "TINFOIL_OAUTH_REVOKE_URL")
PLAN, CREDITS = "plan", "credits"
# what the window's proxy is doing (Runner): FAILED is started again by itself
OFF, STARTING, RUNNING, FAILED = "stopped", "starting", "running", "failed"
# the page the sign-in opens in the browser, as the proxy prints it: Tinfoil's, and nothing else is shown as it
SIGN_IN_PAGE = re.compile(r"https://dash\.tinfoil\.sh/\S+")

STOPPED = "Stopped, as you asked."


class HelperError(Exception):
    """Why Tinfoil's proxy couldn't be had, signed in or run, said as it is."""


class ProxyOff(HelperError):
    """The proxy isn't running because the user stopped it, or never started it: asking again won't change that."""


# ---------------------------------------------------------------------- the program

def _pinned() -> tuple[str, int, str]:
    try:
        return PROGRAMS[platform.machine()]
    except KeyError:
        raise HelperError(f"Tinfoil's proxy isn't available for this computer's processor ({platform.machine()}), so a "
                          "Tinfoil plan can't be used here. A Tinfoil API key can.") from None


def size() -> int:
    """How large the program is, in bytes."""
    return _pinned()[1]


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


def install(stop: threading.Event | None = None, *, client=None, got_so_far: Callable[[int], None] = lambda n: None) -> Path:
    """The pinned program, downloaded into the app's data folder if it isn't here. Blocking; `stop` ends it, and
    `got_so_far` is told how much of it is here, in bytes."""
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
                got_so_far(read)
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
    """The program's last words, why it ended: on one line, an address in them by its host alone, and cut short."""
    kept = [line.strip() for line in lines if line.strip()]
    said = kept[-1].split(" (first attempt:")[0] if kept else ""
    if said.startswith("network error:"):
        return f"Tinfoil couldn't be reached ({scrubbed(said.rsplit(': ', 1)[-1])[:200]})"
    return scrubbed(re.sub(r'"?https?://([^/\s"]+)[^\s"]*"?', r"\1", said))[:300]


def _command(name: str, seconds: float, stop: threading.Event, env: dict[str, str],
             page: Callable[[str], None] | None = None) -> None:
    """Run the proxy's command `name` to its end, `seconds` at most; `stop` ends it. `page` is told the address of the
    page it opens in the browser, once it has said it."""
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
                if page is not None:
                    # read where it is, not moved: the program writes on at the same place
                    at = SIGN_IN_PAGE.search(os.pread(words.fileno(), 8192, 0).decode(errors="replace"))
                    if at:
                        page(at[0])
                        page = None
        finally:
            _end(process)
        if process.returncode:
            words.seek(max(0, os.fstat(words.fileno()).st_size - 4096))
            why = _said(words.read().decode(errors="replace").splitlines())
            raise HelperError(f"Tinfoil's proxy couldn't do that{f': {why}' if why else '.'}")


def login(stop: threading.Event | None = None, page: Callable[[str], None] | None = None) -> str:
    """Sign in, in the user's browser: what it pays with now (signed_in). Blocking; `stop` ends it, and `page` is told
    the address of Tinfoil's page, for a browser that didn't open. A plan's sign-in already there (the user's own
    proxy's) is used as it is."""
    if signed_in() == PLAN:
        return PLAN
    _command("login", LOGIN_SECONDS, stop or threading.Event(), hostenv.user_env(), page)
    return signed_in()


def logout() -> None:
    """Sign out: the sign-in is revoked at Tinfoil and its file removed."""
    _command("logout", LOGOUT_SECONDS, threading.Event(), hostenv.host_env())


# ---------------------------------------------------------------------- running it

def _port() -> int:
    """Where the proxy is to listen: the first of PORTS nothing on this computer listens on, else any free one."""
    for port in (*PORTS, 0):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            # as the proxy itself asks: a port only just let go of counts as free, one listened on doesn't
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            with contextlib.suppress(OSError):
                s.bind(("127.0.0.1", port))
                return s.getsockname()[1]
    raise HelperError("No port on this computer is free for Tinfoil's proxy.")


def _dies_with_us():
    """For Popen's preexec_fn: SIGTERM to the program once the thread that started it is gone (with this process).
    What it calls is looked up here, before the fork."""
    try:
        prctl = ctypes.CDLL(ctypes.util.find_library("c") or None).prctl
    except (OSError, AttributeError):
        return None
    return lambda: prctl(1, signal.SIGTERM, 0, 0, 0)            # PR_SET_PDEATHSIG


def shared_path() -> Path:
    """What the window's proxy is doing, for the sessions to read: its state, its port, and which run of it this is."""
    return config.state_dir() / "tinfoil-proxy.json"


class Runner:
    """The proxy, run by DA Private Coder's window from `start` until `stop`: one that ends or can't start is started
    again (AGAIN_SECONDS). Each run is a thread of its own, which starts the program and lives as long as it does (the
    kernel's word to the program that its parent is gone is that thread's end). A run let go of changes nothing any
    more: only the one `start` made last is listened to (`_say`)."""

    def __init__(self, find: Callable[[], Path | None] = found, *, start_seconds: float = START_SECONDS,
                 again_seconds: tuple[float, ...] = AGAIN_SECONDS):
        self._find, self._start_seconds, self._again_seconds = find, start_seconds, again_seconds
        self._lock = threading.Lock()
        self._run: _Run | None = None                       # the run wanted now; None: stopped
        self._closed = False
        self._now = {"run": OFF, "url": "", "why": ""}

    def state(self) -> dict:
        """{"run": OFF, STARTING, RUNNING or FAILED, "url": its address while it runs, "why": what stopped it or kept it
        from starting}."""
        with self._lock:
            return dict(self._now)

    def start(self) -> None:
        """Run it, if it isn't: at once, as `state` says how it goes. One waiting to be started again is started now."""
        with self._lock:
            if self._closed:
                return
            if self._run is not None:
                self._run.wake.set()
                return
            self._run = run = _Run()
            self._note(STARTING)
            run.thread = threading.Thread(target=self._keep, args=(run,), daemon=True, name="tinfoil-proxy")
            run.thread.start()                  # under the lock: a stop finds a thread that has begun

    def stop(self, seconds: float = STOP_SECONDS) -> bool:
        """End it, and wait `seconds` at most for that: whether it has ended. Nothing uses it from now on either way."""
        with self._lock:
            run, self._run = self._run, None
            self._note(OFF)
        if run is None:
            return True
        run.stopped = True
        run.wake.set()
        run.thread.join(seconds)
        return not run.thread.is_alive()

    def close(self) -> None:
        """`stop`, for good: the window is closing."""
        with self._lock:
            self._closed = True
        self.stop()

    # ---------------------------------------------------------------- the run's thread

    def _note(self, now: str, url: str = "", why: str = "") -> None:
        """Under the lock: what it is doing, for the window and in the sessions' file (none: stopped)."""
        self._now = {"run": now, "url": url, "why": why}
        path = shared_path()
        try:
            if now == OFF:
                path.unlink(missing_ok=True)
                return
            config.made(path.parent)
            config.write_private(path, json.dumps({"run": now, "port": int(url.rsplit(":", 1)[1]) if url else 0, "why": why,
                                                   "since": time.time_ns()}))
        except OSError as e:
            # sessions would go by what it said before: said here, where the user can do something about it
            self._now["why"] = f"{path} couldn't be written: {e.strerror or e}"

    def _say(self, run: _Run, now: str, url: str = "", why: str = "") -> None:
        with self._lock:
            if self._run is run:
                self._note(now, url, why)

    def _keep(self, run: _Run) -> None:
        tries = 0
        while not run.stopped:
            try:
                ran, why = self._once(run)
            except Exception as e:  # noqa: BLE001 - said, and tried again: never a proxy that is "starting" for good
                ran, why = False, scrubbed(str(e)) or type(e).__name__
            run.wake.clear()                    # the program's end; a stop from now on is seen in `stopped`, or wakes it
            if run.stopped:
                return
            tries = 0 if ran else tries
            self._say(run, FAILED, why=why)
            run.wake.wait(self._again_seconds[min(tries, len(self._again_seconds) - 1)])
            tries += 1

    def _once(self, run: _Run) -> tuple[bool, str]:
        """One run of the program, to its end: (whether it got as far as running, why it ended)."""
        import httpx

        from .llm.secure_http import USER_AGENT
        lines: collections.deque[str] = collections.deque(maxlen=20)
        try:
            program = self._find()
            if program is None:
                raise HelperError("it isn't installed")
            port = _port()
            process = subprocess.Popen([str(program), "--bind", "127.0.0.1", "--port", str(port)],
                                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                       env=_clean(hostenv.host_env()), start_new_session=True, preexec_fn=_dies_with_us())
        except (HelperError, OSError, subprocess.SubprocessError) as e:
            return False, str(e)

        def read() -> None:
            """What it says, read so that it never waits to say it; its end wakes the run."""
            for line in process.stderr:
                lines.append(line.decode(errors="replace"))
            process.wait()
            run.wake.set()
        reader = threading.Thread(target=read, daemon=True, name="tinfoil-proxy-says")
        reader.start()
        url, deadline = f"http://127.0.0.1:{port}", time.monotonic() + self._start_seconds
        try:
            with httpx.Client(trust_env=False, timeout=2, headers={"User-Agent": USER_AGENT}) as client:
                while True:
                    if run.stopped:
                        return False, ""
                    if process.poll() is not None:
                        reader.join(1)                                    # its last words, all of them
                        return False, _said(lines) or "it ended as it started"
                    if time.monotonic() > deadline:
                        return False, f"it wasn't ready within {self._start_seconds:g} seconds"
                    with contextlib.suppress(httpx.HTTPError):            # not listening yet
                        if client.get(url + "/healthz").status_code == 200 and process.poll() is None:
                            break
                    time.sleep(0.05)
            self._say(run, RUNNING, url)
            while not run.stopped and process.poll() is None:
                run.wake.wait()
                run.wake.clear()
            if not run.stopped:
                reader.join(1)
            return True, _said(lines) or "it ended"
        finally:
            _end(process)
            reader.join(1)


class _Run:
    """One `start` of the Runner's, until its `stop`."""

    def __init__(self) -> None:
        self.stopped = False
        self.wake = threading.Event()           # stopped, started again now, or the program has ended
        self.thread: threading.Thread


class Running(NamedTuple):
    """Where the proxy is, and which run of it: another one may have chosen another router."""
    url: str
    since: int


def shared() -> dict:
    """What the window says its proxy is doing: {"run", "port", "why", "since"}, stopped where it says nothing. Only a
    port is taken from it: the address is always this computer's."""
    try:
        with open(shared_path(), "rb") as f:
            said = json.loads(f.read(1 << 16))
    except (OSError, ValueError):
        said = None
    said = said if isinstance(said, dict) else {}
    port, since = said.get("port"), said.get("since")
    port = port if type(port) is int and 0 < port < 65536 else 0
    run = said.get("run") if said.get("run") in (STARTING, FAILED) or (said.get("run") == RUNNING and port) else OFF
    return {"run": run, "port": port, "why": str(said.get("why") or ""), "since": since if type(since) is int else 0}


class Shared:
    """The window's proxy, as a session finds it: `at` says where it is, once it runs."""

    def __init__(self, read: Callable[[], dict] = shared, *, start_seconds: float = START_SECONDS):
        self._read, self._start_seconds = read, start_seconds

    async def at(self) -> Running:
        deadline = time.monotonic() + self._start_seconds
        while True:
            try:
                said = await asyncio.wait_for(asyncio.to_thread(self._read), 5)
            except TimeoutError:
                raise HelperError("What Tinfoil's proxy is doing couldn't be read in time.") from None
            if said["run"] == RUNNING:
                return Running(f"http://127.0.0.1:{said['port']}", said["since"])
            if said["run"] == OFF:
                raise ProxyOff("Tinfoil's proxy is stopped. Start it in DA Private Coder's window (Tinfoil proxy).")
            if said["run"] == FAILED:
                raise HelperError(f"Tinfoil's proxy isn't running{': ' + said['why'] if said['why'] else ''}. DA Private Coder "
                                  "keeps trying to start it.")
            if time.monotonic() > deadline:
                raise HelperError("Tinfoil's proxy is still starting.")
            await asyncio.sleep(0.1)
