"""How many requests go to a provider at once, and in any minute: more wait here for their turn.

A provider refuses (HTTP 429) what is over its limits, and Claude Code, refused some ten times in a row, gives
up: with several subagents at work on a Tinfoil Pro plan (30 requests a minute, 5 at once), half of a session's
requests were refused and its work kept stopping (Dec 31 2026). So each request takes a turn first:

- The limits are the profile's (config.py requests_at_once, requests_per_minute), or its provider's own where they
  are known (providers.Provider.at_once, a_minute). A profile with neither limit goes on as if this weren't here.
- They are an account's, not a session's, and each session has a proxy of its own: what is under way and what was
  sent in the last minute are kept in files the sessions share (Account), under locks the kernel lets go of however
  a session ends. They hold times, and nothing of what was sent.
- Any 60 seconds hold no more than the limit, not only each minute of the clock (Tinfoil counts those, UTC):
  that keeps to either way of counting, whatever this computer's clock says.
- A request refused all the same (another program on the same account, say) is asked again once the provider may
  take it, and nothing else is sent meanwhile (Turn.again).
- No request waits here for good: past WAIT_SECONDS Claude Code is told to ask again, which it does.
"""

from __future__ import annotations

import asyncio
import fcntl
import hashlib
import json
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Awaitable, Callable

from .config import Limits, made, state_dir
from .llm.dcap import since_boot
from .netpolicy import without_password

# a minute as counted here: what was sent up to a second apart may reach the provider closer together
MINUTE = 61.0
# how often the first in line looks whether it may go, and how often each asks whether it still should
LOOK_SECONDS = 0.1
ASK_SECONDS = 1.0
# the most a request waits here, for all its turns: Claude Code hangs up on one with no answer begun after 300 s, and
# asks again (measured with 2.1.355, Dec 31 2026), so it is told to by then, the provider's own time to begin allowed for
WAIT_SECONDS = 240.0
# after a refusal for too many at once, or one that doesn't say why: this long, doubled each time, up to the most
AGAIN_SECONDS = 1.5
AGAIN_MOST_SECONDS = 30.0
_AT_ONCE = re.compile(r"concurren|at once|in parallel|simultaneous", re.I)
_A_MINUTE = re.compile(r"per[ -]minute|/ ?min\b|\brpm\b|\btpm\b", re.I)
# a refusal no waiting here ends: a balance or an allowance used up
_USED_UP = re.compile(r"insufficient_quota|insufficient balance|billing", re.I)


class WaitedTooLong(Exception):
    """A request's turn didn't come within WAIT_SECONDS: nothing was sent."""


class NotNow(Exception):
    """The session may not send any more (gate.py says why): nothing was sent."""


class Gone(Exception):
    """Claude Code stopped waiting for the request: nothing was sent."""


class Account:
    """What this computer's sessions have sent to one provider account, in files they share."""

    def __init__(self, name: str, folder: Path | None = None, minute: float = MINUTE):
        self._folder = folder or state_dir() / "limits"
        self._name = name
        self._minute = minute

    @classmethod
    def of(cls, provider: str, own_address: str = "") -> Account:
        """`provider`'s account; one of the user's own by its address, which isn't written down as it is, and never
        with a password in it, hashed or not."""
        address = without_password(own_address)
        return cls(provider + (f"-{hashlib.sha256(address.encode()).hexdigest()[:12]}" if address else ""))

    def _open(self, name: str) -> int:
        return os.open(made(self._folder) / name, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)

    def place(self, at_once: int) -> int | None:
        """One of `at_once` places, held until its descriptor is closed; None when all are taken."""
        for i in range(at_once):
            fd = self._open(f"{self._name}.{i}")
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return fd
            except BlockingIOError:
                os.close(fd)
            except OSError:
                os.close(fd)
                raise
        return None

    def _sent(self, change: Callable[[list[float], float], tuple[list[float], float, float]]) -> float:
        """`change`(when each request of the last minute was sent, until when nothing goes) -> both as they are to
        be, and what to answer. Another session at it just now: LOOK_SECONDS, to look again."""
        fd = self._open(f"{self._name}.sent")
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return LOOK_SECONDS
            now = since_boot()
            try:
                kept = json.loads(os.pread(fd, 1 << 20, 0) or b"{}")
                sent = sorted(float(t) for t in kept.get("sent", ()) if now - self._minute < t <= now)
                until = float(kept.get("until", 0))
            except (ValueError, TypeError, AttributeError):
                sent, until = [], 0.0                        # damaged, or not ours: begun again
            if until > now + self._minute:
                until = 0.0                                  # from before the computer was started again
            sent, until, answer = change(sent, until)
            body = json.dumps({"sent": sent, "until": until}).encode()
            os.ftruncate(fd, 0)
            os.pwrite(fd, body, 0)
            return answer
        finally:
            os.close(fd)

    def count(self, a_minute: int) -> float:
        """0 when a request may go now, counted as sent; else how long until one may."""
        def change(sent, until):
            now = since_boot()
            wait = until - now
            if a_minute and len(sent) >= a_minute:
                wait = max(wait, sent[-a_minute] + self._minute - now)
            return (sent, until, wait) if wait > 0 else ([*sent, now], until, 0.0)
        return self._sent(change)

    def hold(self, seconds: float) -> None:
        """Nothing more goes to the account for `seconds`: the provider just refused a request."""
        self._sent(lambda sent, until: (sent, max(until, since_boot() + min(seconds, self._minute)), 0.0))


def refusal_wait(words: str, asked: str | None, times: int, now: float | None = None,
                 again: float = AGAIN_SECONDS) -> float | None:
    """How long to wait after a provider's `times`th refusal of a request for its rate, by what it said (`asked`: its
    Retry-After); None when no wait here would help."""
    if _USED_UP.search(words):
        return None
    try:
        if asked is not None and 0 <= float(asked) < float("inf"):
            return max(1.0, float(asked))
    except ValueError:                                       # a date, or no number: as if it said none
        pass
    if _A_MINUTE.search(words) and not _AT_ONCE.search(words):
        # until the clock's next minute, which is when a provider that counts those takes more
        return 60 - (time.time() if now is None else now) % 60 + 1
    return min(again * 2 ** (times - 1), AGAIN_MOST_SECONDS)


@dataclass(eq=False)
class _Place:
    rank: int                       # 0: refused, and to be asked again; 1: auto mode's check of an action; 2: any other


class Line:
    """A session's requests waiting for their turn, first come first served; but one the provider refused goes before
    the rest, and so does auto mode's check of an action, which the work it checks is waiting on."""

    def __init__(self, account: Account, limits: Callable[[], Limits], why: Callable[[], str] | None = None,
                 wait_seconds: float = WAIT_SECONDS, again_seconds: float = AGAIN_SECONDS):
        self.account = account
        self.limits = limits
        self.why = why or (lambda: "")
        self.wait_seconds, self.again_seconds = wait_seconds, again_seconds
        self.waiting: list[_Place] = []
        self.active = 0
        self.on_activity: Callable[[int, int], None] | None = None

    def changed(self) -> None:
        if self.on_activity:
            try:
                self.on_activity(self.active, len(self.waiting))
            except OSError:
                pass  # a dashboard update must never cost a request its turn

    def turn(self, first: bool = False, gone: Callable[[], Awaitable[bool]] | None = None) -> Turn:
        return Turn(self, first, gone)

    def join(self, rank: int) -> _Place:
        place = _Place(rank)
        at = next((i for i, p in enumerate(self.waiting) if p.rank > rank), len(self.waiting))
        self.waiting.insert(at, place)
        return place


class Turn:
    """One request's turn: `take` it before each time the request is sent, `let_go` once its reply has ended."""

    def __init__(self, line: Line, first: bool = False, gone: Callable[[], Awaitable[bool]] | None = None):
        self._line, self._gone = line, gone
        self._rank = 1 if first else 2
        self._held: int | None = None
        self._active = False
        self.waited = 0.0
        self.refused = 0
        self._not_before = 0.0

    def _try(self, limits: Limits) -> bool:
        """Whether it may go now: a place of its own and room in the minute, or neither is taken."""
        if time.monotonic() < self._not_before:
            return False
        try:
            if limits.at_once and self._held is None:
                self._held = self._line.account.place(limits.at_once)
                if self._held is None:
                    return False
            if self._line.account.count(limits.a_minute) > 0:
                self.let_go()                    # never a place held by one that waits: another may be able to go
                return False
        except OSError:
            pass                                 # the files can't be used: sent uncounted, rather than never
        return True

    async def _allowed(self) -> None:
        if self._gone is not None and await self._gone():
            raise Gone
        why = self._line.why()
        if why:
            raise NotNow(why)

    async def take(self) -> None:
        """Check again on admission, even if a slot opened between periodic checks."""
        line = self._line
        limits = line.limits()
        place = line.join(0 if self.refused else self._rank) if limits else None
        began = asked = time.monotonic()
        waiting = False
        try:
            while place is not None and not (line.waiting[0] is place and self._try(limits)):
                if not waiting:
                    waiting = True
                    line.changed()
                await asyncio.sleep(LOOK_SECONDS)
                now = time.monotonic()
                if self.waited + now - began > line.wait_seconds:
                    raise WaitedTooLong
                if now - asked >= ASK_SECONDS:
                    asked = now
                    await self._allowed()
                    limits = line.limits()
            await self._allowed()
            if not self._active:
                self._active = True
                line.active += 1
        except BaseException:
            self.let_go()
            raise
        finally:
            if place is not None:
                line.waiting.remove(place)
                self.waited += time.monotonic() - began
            line.changed()

    def again(self, words: str, retry_after: str | None = None) -> bool:
        """After the provider refused it for its rate (HTTP 429), saying `words`: whether to take another turn and ask
        again. Not without limits (Claude Code then asks again itself, as it always did), nor once the wait would be
        longer than is left."""
        if not self._line.limits():
            return False
        self.refused += 1
        wait = refusal_wait(words, retry_after, self.refused, again=self._line.again_seconds)
        self.let_go()
        if wait is None or self.waited + wait > self._line.wait_seconds:
            return False
        self._not_before = time.monotonic() + wait
        try:
            self._line.account.hold(wait)
        except OSError:
            pass
        return True

    def let_go(self) -> None:
        held, self._held = self._held, None
        if held is not None:
            os.close(held)
        if self._active:
            self._active = False
            self._line.active -= 1
            self._line.changed()
