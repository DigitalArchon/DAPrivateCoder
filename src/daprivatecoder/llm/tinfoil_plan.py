"""Tinfoil's models on a Pro or Ultra plan: Tinfoil direct (llm/tinfoil_direct.py), its requests carried by Tinfoil's
own proxy on this computer, which DA Private Coder's window runs and which adds the plan's sign-in
(../tinfoil_helper.py).

What the model is sent is sealed here, as on the direct path, and the proxy never reads it:

- The proxy chooses the router (router-0.tinfoil.sh or inference.tinfoil.sh, Dec 2026, each with keys of its own), so
  the attestation is that router's: its V3 document, asked for through the proxy with a fresh number of ours and
  verified here just as the direct path's (tinfoil_direct.v3_verify). A proxy that lied about it would have to forge
  the hardware's signature.
- Each request is sealed to the key that document binds. The proxy passes a sealed body on as it is, and adds its
  sign-in to a request whose key is the placeholder PLACEHOLDER: no key of the user's is ever sent to it.
- The proxy's word is taken for one thing, the router's name, as it is shown.
- To Tinfoil the proxy pins the attested TLS key itself. The hop to it is http on this computer alone, so the TLS pin
  of the direct path (TlsPin) has nothing to check here: the seal is what protects a request, wherever it goes.
- A proxy that moves to another router refuses our seal, and the router is attested again (TinfoilDirectClient.stream).

Nothing falls back: a plan whose allowance is used up, or a sign-in that pays with API credits, is said, and nothing
is sent."""

from __future__ import annotations

import asyncio
import json
import re
from datetime import datetime
from typing import Any, AsyncIterator, Callable

import httpx

from .. import tinfoil_helper
from ..tinfoil_helper import CREDITS, PLAN, HelperError, ProxyOff, Running, Shared
from . import tinfoil_direct
from .private_mode import Enclave, PrivateModeError, Verified, sealing_transport
from .privacy import TINFOIL_BASE_URL
from .secure_http import make_client
from .tinfoil_direct import TinfoilDirectClient, TinfoilState

# what the proxy takes for "use the sign-in" (its documentation's own example)
PLACEHOLDER = "tinfoil"
ROUTER = re.compile(r"[a-z0-9-]+(\.[a-z0-9-]+)*\.tinfoil\.sh")
SIGN_IN_SECONDS = 5
RUNS_CHECKED = 3            # a proxy that starts again while its router is being verified: this many runs of it at most
WHERE = "in DA Private Coder's window (Tinfoil proxy)"
NOT_SIGNED_IN = f"You aren't signed in to your Tinfoil plan, so nothing was sent. Sign in {WHERE}."
PAYS_CREDITS = ("Tinfoil's proxy is signed in with API credits, not your Pro or Ultra plan, so nothing was sent or "
                f"charged. Sign out {WHERE}, then sign in again and choose your plan.")
ENDED = f"Tinfoil didn't accept your plan's sign-in, so nothing was run. Sign out and in again {WHERE}."
# how a refusal says it is the plan's allowance, where it has no time it resets at
_ALLOWANCE = re.compile(r"allowance|subscription|usage limit", re.I)


def refused(message: str, status: int | None = None, body: str = "") -> PrivateModeError:
    """A refusal that asking again won't change."""
    error = PrivateModeError(message, status, body)
    error.final = True
    return error


class _ThroughHelper(httpx.BaseTransport):
    """The document's fetch, made for the router's https address, asked of the proxy instead, which passes it on."""

    def __init__(self, url: str) -> None:
        self._to = httpx.URL(url)
        self._inner = httpx.HTTPTransport()

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        url = request.url.copy_with(scheme=self._to.scheme, host=self._to.host, port=self._to.port)
        headers = [(b"Host", url.netloc)] + [(k, v) for k, v in request.headers.raw if k.lower() != b"host"]
        return self._inner.handle_request(httpx.Request(request.method, url, headers=headers, stream=request.stream,
                                                        extensions=request.extensions))

    def close(self) -> None:
        self._inner.close()


class SealedToHelper(httpx.AsyncBaseTransport):
    """The sealing transport, for the hop to the proxy: http on this computer, so without the direct path's TLS pin
    (the request's `trace`), and never through a proxy of the environment's."""

    def __init__(self, key: str, _route: str | None = None) -> None:
        self._inner = sealing_transport(key, None)

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        request.extensions = {k: v for k, v in request.extensions.items() if k != "trace"}
        return await self._inner.handle_async_request(request)

    async def aclose(self) -> None:
        await self._inner.aclose()


def router_of(url: str) -> str:
    """The router the proxy at `url` says it uses."""
    try:
        with make_client(url, timeout=10, follow_redirects=False) as client:
            said = client.get(url + "/verification-document").json()
    except (httpx.HTTPError, ValueError) as e:
        raise PrivateModeError("Tinfoil's proxy didn't say which router it uses; nothing was sent") from e
    host = said.get("enclave") if isinstance(said, dict) else None
    if not isinstance(host, str) or not ROUTER.fullmatch(host):
        raise PrivateModeError("Tinfoil's proxy named no router of Tinfoil's; nothing was sent")
    return host


def verify_through(url: str, cache_secret: str = "", *, verify: Callable[..., Verified] = tinfoil_direct.v3_verify) -> Verified:
    """Attest the router the proxy at `url` uses, from the V3 document it serves through it (blocking)."""
    host = router_of(url)
    with make_client(f"https://{host}", transport=_ThroughHelper(url), follow_redirects=False,
                     timeout=httpx.Timeout(tinfoil_direct.DOCUMENT_TIMEOUT_SECONDS)) as client:
        return verify(host, f"https://{host}", cache_secret, client=client)


class PlanEnclave(Enclave):
    """The router the window's proxy uses, attested through it. Before each request: the sign-in is the plan's, and
    the proxy is running."""

    def __init__(self, helper: Shared, *, verify: Callable[[str, str], Verified] = verify_through,
                 signed_in: Callable[[], str] = tinfoil_helper.signed_in, on_attested=None, on_failed=None) -> None:
        super().__init__(TINFOIL_BASE_URL, verifier=lambda _relay, secret: verify(self.url, secret))
        self._report, self._failed = on_attested, on_failed
        self._selection = asyncio.Lock()
        self.helper = helper
        self._running: Running | None = None
        self._signed_in = signed_in

    async def _where(self) -> Running:
        try:
            pays = await asyncio.wait_for(asyncio.to_thread(self._signed_in), SIGN_IN_SECONDS)
        except TimeoutError:
            raise PrivateModeError("Whether you are signed in to Tinfoil couldn't be read in time. Nothing was sent.") from None
        if pays != PLAN:
            raise refused(PAYS_CREDITS if pays == CREDITS else NOT_SIGNED_IN)
        try:
            return await self.helper.at()
        except ProxyOff as e:
            raise refused(f"{e} Nothing was sent.") from e
        except HelperError as e:
            # the window is starting it again by itself: a failure that passes (503), so Claude Code asks again
            raise PrivateModeError(f"{e} Nothing was sent.", 503) from e

    async def current(self, fresh: bool = False) -> Verified:
        """The router of the proxy that runs now, as attested through it. Finding the proxy, verifying its router and
        keeping the result are one step (`_selection`): the proxy can start again meanwhile, at the same port too, and
        what was found of its last run, or failed because that run ended, says nothing of this one, which is verified
        in its turn."""
        await self._where()                     # a proxy that is starting is waited for by every request at once
        async with self._selection:
            for last in (False,) * (RUNS_CHECKED - 1) + (True,):
                at = await self._where()
                if at != self._running:
                    self.invalidate()
                    self._running = at
                previous, checked, failed = self._verified, None, None
                try:
                    checked = await super().current(fresh)
                except PrivateModeError as e:
                    failed = e
                if checked is not None and checked is previous and not fresh:
                    return checked
                if await self._where() != at:
                    self.invalidate()
                    if not last:
                        continue
                    failed = PrivateModeError("Tinfoil's proxy keeps starting again, so its router couldn't be verified. "
                                              "Nothing was sent.", 503)
                if failed is not None:
                    self._tell(self._failed, failed)
                    raise failed
                self._tell(self._report, checked.attestation)
                return checked

    @staticmethod
    def _tell(whom, what) -> None:
        if whom:
            try:
                whom(what)
            except Exception:  # noqa: BLE001 - only its report
                pass

    async def holds(self, run: Running, checked: Verified) -> bool:
        """Whether `checked` is still the router of the proxy that runs now, `run`."""
        return await self._where() == run == self._running and checked is self._verified

    @property
    def since(self) -> int:
        return self._running.since if self._running else 0

    @property
    def url(self) -> str:
        return self._running.url if self._running else ""


def plan_state(helper: Shared, on_attested=None, base_url: str = TINFOIL_BASE_URL, *, on_failed=None) -> TinfoilState:
    """What a session's requests on the plan share: the router attested through the proxy, and Tinfoil's keyless list."""
    return TinfoilState(base_url, enclave=PlanEnclave(helper, on_attested=on_attested, on_failed=on_failed))


def _reset(body: str) -> tuple[str, str]:
    """(when the allowance resets, in this computer's time, "" if not said; the refusal's words)."""
    try:
        said: Any = json.loads(body)
    except ValueError:
        return "", body
    error = said.get("error") if isinstance(said, dict) else None
    error = error if isinstance(error, dict) else said if isinstance(said, dict) else {}
    try:
        at = datetime.fromisoformat(str(error.get("resets_at") or "")).astimezone().strftime("%Y-%m-%d %H:%M")
    except ValueError:
        at = ""
    return at, str(error.get("message") or "")


def in_words(error: PrivateModeError) -> PrivateModeError:
    """A refusal of the proxy's or of Tinfoil's, as it is on a plan: a sign-in that ended, an allowance used up (each
    said, and not asked again); any other as it came."""
    status = error.status_code
    if status in (401, 403):
        return refused(ENDED, None, error.body)
    if status in (402, 429):
        at, words = _reset(error.body)
        if at or status == 402 or _ALLOWANCE.search(words):
            return refused("Your Tinfoil plan's allowance is used up for now, so this request wasn't run. "
                           + (f"It resets at {at}. " if at else "tinfoil.sh's dashboard (Limits, Subscription) says when it "
                              "resets. ") + "Nothing was charged to API credits.", None, error.body)
    return error


def _restarted() -> Exception:
    """What _ForRun refuses a request with: a KeyConfigMismatchError, for TinfoilDirectClient.stream to seal it anew,
    `restarted` to tell it from one the router itself refused."""
    from ehbp import KeyConfigMismatchError
    error = KeyConfigMismatchError("Tinfoil's proxy was started again")
    error.restarted = True
    return error


class _ForRun(httpx.AsyncBaseTransport):
    """Hands a request only to the run of the proxy whose router was verified for it. Another by now: the router is
    verified again and the request sealed to it anew, once, as after a refused seal (TinfoilDirectClient.stream)."""

    def __init__(self, client, run: Running, verified: Verified, inner: httpx.AsyncBaseTransport):
        self.client, self.run, self.verified, self.inner = client, run, verified, inner

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if not await self.client.enclave.holds(self.run, self.verified) \
                or request.url != httpx.URL(self.run.url + "/v1/chat/completions"):
            raise _restarted()
        return await self.inner.handle_async_request(request)

    async def aclose(self) -> None:
        await self.inner.aclose()


class TinfoilPlanClient(TinfoilDirectClient):
    """TinfoilDirectClient, each sealed request sent to the window's proxy with the placeholder for a key."""

    def __init__(self, state: TinfoilState, base_url: str = TINFOIL_BASE_URL, *, transport_factory=SealedToHelper):
        # made right after `current` said which key to seal to, with nothing awaited between: what is kept then is that
        super().__init__(base_url, PLACEHOLDER, state, transport_factory=lambda key, route: _ForRun(
            self, self.enclave._running, self.enclave._verified, transport_factory(key, route)))

    @property
    def endpoint(self) -> str:
        return self.enclave.url + "/v1/chat/completions"

    async def stream(self, *args, **kwargs) -> AsyncIterator[tuple[str, object]]:
        try:
            async for event in super().stream(*args, **kwargs):
                yield event
        except PrivateModeError as e:
            if getattr(e.__cause__, "restarted", False):
                # started again between the check and the request twice running: it will settle, so a status Claude Code
                # asks again after, as PlanEnclave.current says of the same (until Dec 2026 "refused our key twice", for good)
                raise PrivateModeError("Tinfoil's proxy keeps starting again, so this request wasn't run.", 503) from e
            said = in_words(e)
            if said is e:
                raise
            raise said from e
