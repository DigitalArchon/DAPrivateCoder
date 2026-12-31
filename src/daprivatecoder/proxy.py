"""The proxy Claude Code talks to: an Anthropic Messages endpoint on 127.0.0.1, for one session.

Claude Code is started with ANTHROPIC_BASE_URL pointing here and a random token of the session's
as its ANTHROPIC_AUTH_TOKEN (launcher.py); every request must carry the token, and the NanoGPT key
never leaves this process. After DA Vibe Manager's gateway (its model endpoint).

- A private/ model's request is translated to chat completions (llm/anthropic_bridge.py) and
  sealed on this computer to the attested Tinfoil enclave (llm/private_mode.py). Its tokens are
  counted here, roughly: nothing of it is sent anywhere to be counted.
- In a private profile that is all there is. A request for any other model (Claude Code asks for
  its own defaults now and then) goes sealed to the profile's quick model, never in the clear.
- A TEE/ model's request (a TEE profile's, or one picked on NanoGPT) is translated too, and sent
  through NanoGPT once its enclave has attested (llm/tee.py): never before, and again every 15
  minutes. NanoGPT's gateway reads it: it isn't sealed. Each reply is read as it came, every byte
  hashed, and once it has gone on to Claude Code (never held up or changed), checked against the
  record the attested key signed for it (check_reply): the request log says what that found, and a
  reply that fails has its model attested again before its next request. A TEE vision helper's
  description of an image is a reply like any other, read and checked the same way (_describe). A
  TEE session never sends to a model below TEE: its own model stands in.
- In a standard profile, any other model's request is translated and sent to its provider (NanoGPT,
  OpenRouter, another OpenAI-compatible one) in the clear, with the host the user chose for it
  (llm/routes.py); a Claude model's goes to the provider's Anthropic endpoint as Claude Code wrote
  it. On a provider that speaks Anthropic's API (Anthropic's own: providers.py), every request goes
  to it as Claude Code wrote it, never translated, with its key in x-api-key. A redirect is never
  followed. Once a private model has been used in a session, nothing more
  goes in the clear: what was said is in every request.
- Each request to the profile's provider takes its turn first, where the profile has limits (limits.py): so many at
  once, so many a minute. One the provider refuses for its rate all the same is asked again here, once it may be,
  and only then told Claude Code, which gives up after some ten.

Only what Claude Code needs is served: POST /v1/messages, POST /v1/messages/count_tokens and
GET /v1/models.
"""

from __future__ import annotations

import asyncio
import json
import os
import secrets
import socket
import sys
import time
from contextlib import aclosing
from contextvars import ContextVar
from typing import Awaitable, Callable

import httpx

from . import creds
from . import limits as limits_mod
from . import providers as providers_mod
from .config import Limits, Profile
from .llm import capabilities, privacy, routes
from .llm.dcap import since_boot
from .llm.anthropic_bridge import (VISION_PROMPT, ImageDescriber, estimate_tokens, for_messages, has_images, message,
                                   not_messages, sse, to_openai)
from .llm.client import RANK, LLMClient, is_claude, is_private_mode, is_tee, private_id
from .llm.errors import error_words, said as one_line, shown_error
from .llm.secure_http import ACCEPT_ENCODING, USER_AGENT, ProviderError, loads, without_fingerprints
from .llm.private_mode import (Attestation, Enclave, PrivateModeClient, list_private_models, offers_private_mode,
                               relay_said, relay_url)
from .netpolicy import check_url, key_problem, scrubbed, shown
from .providers import PROVIDERS
from .usagelog import UsageLog

MODEL_PATHS = frozenset({("POST", "/v1/messages"), ("POST", "/v1/messages/count_tokens"), ("GET", "/v1/models")})
# Claude Code's connection-warming probe (HEAD /api/hello): answered here, sent nowhere
PROBE = ("HEAD", "/api/hello")
# request headers passed on to the provider; everything else (auth, host, cookies, Claude Code's session id) stays here,
# and so do the headers that describe the software (Claude Code's User-Agent, its SDK's X-Stainless-* retry count): the
# provider is told the app's fixed User-Agent (secure_http.USER_AGENT), as DA Vibe Manager's gateway (Dec 2026)
PASS_HEADERS = ("content-type", "accept", "anthropic-version", "anthropic-beta", "x-app")
# response headers passed back
RETURN_HEADERS = ("content-type", "request-id", "x-request-id", "retry-after", "x-should-retry",
                  "anthropic-ratelimit-requests-remaining", "anthropic-ratelimit-tokens-remaining")
VISION_EFFORT = "low"
# Claude Code's efforts (output_config.effort: the editor's Effort, /effort, --effort, or where the
# session started, launcher.py), least to most. A model is sent the nearest one it takes (effort_for):
# measured live (Nov 8 2026), through NanoGPT's gateway one is taken but ignored (GLM-5.3 then reasons
# at its default, max: "medium" made it think harder than "high"). A private model is sent the effort as
# asked, and llm/private_mode.py's shape_body puts it as each family's template takes it (Kimi K3 and
# DeepSeek V4.1 Flash answer HTTP 400 to a "medium" sent as it is): until Dec 2026 the proxy sent the
# nearest of low, high and max instead, so the shaping never saw what was chosen
LEVELS = ("low", "medium", "high", "xhigh", "max")
# an OpenAI-compatible provider of your own: OpenAI's own levels
CUSTOM_EFFORTS = ("low", "medium", "high")
# Claude Code gives up on its model list after 3 seconds (its gateway model discovery)
MODEL_LIST_SECONDS = 2.5
# a provider's model list: how long it may take, and how soon it's asked for again after it couldn't be read
CAPS_SECONDS = 20
CAPS_RETRY_SECONDS = 30
# how old the list kept may be when it lacks a model asked for: older, and it is read again (Proxy.sees)
CAPS_KEPT_SECONDS = 600
# the proxy's server is given this long to start
START_SECONDS = 30
# a request still under way as the proxy stops (its Claude Code gone, a signal) is answered there and then
# (answered_as_it_stops), and its own end (the request's line in the log, the provider's connection closed) awaited
# this long: well within the 3 s uvicorn gives such a request before it cancels it, with a traceback
CLOSING_SECONDS = 1.0
STOPPING = "The reply was stopped there: this session's proxy is stopping (its Claude Code has gone, or was ended)."
# a reply on its way to Claude Code: whether it may go on (DA Private Coder still open, the editor's switch still this
# session's) is asked this often as it passes, and it is given this long in all (the provider's timeouts are each
# read's, which a stream's keep-alives start again: ReplyWatch)
GATE_EVERY_SECONDS = 1.0
REPLY_SECONDS = 60 * 60
# NanoGPT Private Mode's attestation is given this long in all, as Tinfoil's router's and a TEE model's are: the shared
# Enclave (llm/private_mode.py) waits on its verifier with no limit of its own, holding the lock every private request
# waits on (attesting_within)
ENCLAVE_SECONDS = 180.0


def rate_refused(e: BaseException) -> tuple[str, str | None] | None:
    """(what the provider said, its Retry-After if one can be read) of a refusal for the account's rate (HTTP 429), or
    None for any other, and for one that asking again won't change."""
    if getattr(e, "status_code", None) != 429 or getattr(e, "final", False):
        return None
    headers = getattr(getattr(e, "response", None), "headers", None)
    return error_words(e), headers.get("retry-after") if headers is not None else None


def handed_back(messages: list[dict]) -> bool:
    return any("reasoning_content" in m for m in messages)


def without_reasoning(messages: list[dict]) -> list[dict]:
    """The messages without the reasoning handed back (for a provider that won't take the field)."""
    return [{k: v for k, v in m.items() if k != "reasoning_content"} for m in messages]


def drop_our_thinking(data: dict) -> bool:
    """Take DA Private Coder's thinking blocks out of an Anthropic request's history (in place); whether
    there were any."""
    from .llm.anthropic_bridge import SIGNATURE
    found = False
    for m in data.get("messages") or []:
        content = m.get("content") if isinstance(m, dict) else None
        # a message that is no object has none of ours: it goes on as it came, for the provider to refuse (m.get was
        # asked of it until Nov 2026: a 500 here, and a traceback)
        if not isinstance(m, dict) or m.get("role") != "assistant" or not isinstance(content, list):
            continue
        kept = [b for b in content if not (isinstance(b, dict) and b.get("type") == "thinking"
                                           and b.get("signature") == SIGNATURE)]
        if len(kept) != len(content):
            found = True
            m["content"] = kept or [{"type": "text", "text": "…"}]
    return found


def with_effort(params: dict, effort: str) -> dict:
    """`params` with the reasoning effort to send ("": none, for a model that takes none)."""
    out = {k: v for k, v in params.items() if k != "reasoning_effort"}
    if effort:
        out["reasoning_effort"] = effort
    return out


class Refused(Exception):
    """A request this proxy won't send, and the reason Claude Code shows for it. Unless `retry`,
    asking again won't help, and Claude Code is told so (it would otherwise ask up to ten times)."""

    def __init__(self, status: int, message: str, kind: str = "permission_error", retry: bool = False):
        super().__init__(message)
        self.status = status
        self.kind = kind
        self.retry = retry
        # already in the request log as the request that was sent and refused (Proxy._translated): not logged
        # again, as one this proxy refused before sending anything
        self.logged = False


def upstream_url(base: str, path: str, query: str = "") -> str:
    """NanoGPT's URL for a request path. Claude Code appends /v1/messages to its base URL; a base
    that already ends in /v1 (NanoGPT documents https://nano-gpt.com/api/v1) would give
    .../v1/v1/messages, which NanoGPT answers with a redirect, so the /v1 isn't doubled."""
    base = base.rstrip("/")
    if base.endswith("/v1") and path.startswith("/v1/"):
        path = path[3:]
    return base + path + (f"?{query}" if query else "")


def _n(v) -> int:
    return v if isinstance(v, int) and not isinstance(v, bool) and v > 0 else 0


def anthropic_usage(u) -> dict:
    """An Anthropic usage block as tokens by kind (input here excludes the cache's)."""
    u = u if isinstance(u, dict) else {}
    return {"input": _n(u.get("input_tokens")), "output": _n(u.get("output_tokens")),
            "cache_read": _n(u.get("cache_read_input_tokens")), "cache_write": _n(u.get("cache_creation_input_tokens"))}


def openai_usage(u) -> dict:
    """A chat completions usage block as tokens by kind (its prompt_tokens include the cached ones),
    and what NanoGPT billed for it, when it says (USD)."""
    u = u if isinstance(u, dict) else {}
    cached = _n((u.get("prompt_tokens_details") or {}).get("cached_tokens"))
    out = {"input": max(_n(u.get("prompt_tokens")) - cached, 0), "output": _n(u.get("completion_tokens")),
           "cache_read": cached, "cache_write": 0}
    cost = u.get("cost")
    if isinstance(cost, (int, float)) and not isinstance(cost, bool) and cost >= 0:
        out["cost"] = float(cost)
    return out


class UsageReader:
    """Picks the usage out of an Anthropic event stream as it passes: message_start has the input
    side, message_delta the output so far."""

    def __init__(self) -> None:
        self._buf = b""
        self.usage: dict | None = None

    def feed(self, chunk: bytes) -> None:
        *lines, self._buf = (self._buf + chunk).split(b"\n")
        if len(self._buf) > 1 << 20:
            self._buf = b""                     # a line this long is no usage line
        for line in lines:
            if line.startswith(b"data:") and b'"usage"' in line:
                try:
                    data = loads(line[5:])
                except ValueError:
                    continue
                if not isinstance(data, dict):
                    continue
                if data.get("type") == "message_start":
                    self.usage = anthropic_usage((data.get("message") or {}).get("usage"))
                elif data.get("type") == "message_delta" and isinstance(data.get("usage"), dict):
                    later = anthropic_usage(data["usage"])
                    self.usage = {k: later[k] or v for k, v in (self.usage or later).items()}


def effort_of(data: dict, default: str) -> str:
    """How hard the model should reason for this request: what Claude Code asks for, else `default`
    (the profile's)."""
    config = data.get("output_config")
    asked = config.get("effort") if isinstance(config, dict) else None
    asked = asked.strip().lower() if isinstance(asked, str) else ""
    return asked if asked in LEVELS else default


def thinking_off(data: dict) -> bool:
    """Whether Claude Code's thinking is off for a request: it sends no `thinking` then (2.1.331; an older one sent
    {"type": "disabled"}), where it sends {"type": "adaptive"} with it on, as it is by default."""
    thinking = data.get("thinking")
    return thinking is None or (isinstance(thinking, dict) and thinking.get("type") == "disabled")


def chose_no_thinking(data: dict) -> bool:
    """Whether the user switched Claude Code's thinking off (the editor's Thinking switch, Tab or /config in a
    terminal): a request of the session's own (its tools, and Claude Code's effort) with thinking off. Claude Code
    turns it off by itself for its helpers' requests (auto mode's check of an action: no tools, no effort of its own),
    which take their own effort as before (measured with 2.1.331, Dec 2026)."""
    config = data.get("output_config")
    return (thinking_off(data) and bool(data.get("tools")) and isinstance(config, dict)
            and isinstance(config.get("effort"), str) and not is_auto_mode_check(data))


# how auto mode's check of an action begins (Claude Code 2.1.322): its system prompt, a request of its own, no tools
AUTO_MODE_CHECK = "You are a security monitor for autonomous AI coding agents"


def is_auto_mode_check(data: dict) -> bool:
    """Whether a request is Claude Code's check of an action in auto mode, which it sends with no effort of its own:
    it gets the profile's check_effort, apart from the session's. Should Claude Code word it otherwise, the check
    takes the session's effort, as any request does."""
    if data.get("tools"):
        return False
    system = data.get("system")
    if isinstance(system, list):
        system = next((b.get("text") for b in system if isinstance(b, dict) and isinstance(b.get("text"), str)), "")
    return isinstance(system, str) and system.lstrip().startswith(AUTO_MODE_CHECK)


def effort_for(asked: str, takes) -> str:
    """The effort a model that takes `takes` (None: not known) is sent for `asked`: itself if it takes
    it, else the nearest it does, the higher of two as near (medium as high where there's no medium,
    xhigh as max). "none" (a private model's, for the user's thinking off: chose_no_thinking) goes as it is."""
    choices = [e for e in (takes or ()) if e in LEVELS]
    if not choices or asked in choices or asked not in LEVELS:
        return asked
    at = LEVELS.index(asked)
    return min(choices, key=lambda e: (abs(LEVELS.index(e) - at), -LEVELS.index(e)))


def efforts_named(error: str, sent: str | None) -> tuple[str, ...]:
    """The efforts a model's refusal says it takes ("Kimi K3 supports thinking_effort values: low,
    high, max (… value=medium)"; "reasoning_effort must be low, high, xhigh, max, or …"), or (). A
    list names two or more, as words of their own: "max_tokens", or "effort too high", lists none."""
    import re
    low = error.lower()
    if "effort" not in low:
        return ()
    named = set(re.findall(r"(?<![a-z_])(low|medium|high|xhigh|max)(?![a-z_])", low)) - {sent}
    return tuple(e for e in LEVELS if e in named) if len(named) >= 2 else ()


def effort_unsupported(error: str) -> bool:
    """Whether a refusal says the model takes no reasoning effort at all (OpenAI's models that don't
    reason: "Unsupported parameter: 'reasoning_effort' is not supported with this model.")."""
    low = error.lower()
    return "reasoning_effort" in low and any(w in low for w in (
        "not supported", "unsupported", "unrecognized", "unknown parameter", "not allowed", "extra inputs"))


def _their_words(e: BaseException) -> str:
    """The provider's own message alone ("Invalid session"), one line and cut short; "" where it gave none (DA Vibe
    Manager's gateway._their_words)."""
    body = getattr(e, "body", None)
    message = body.get("message") if isinstance(body, dict) else body if isinstance(body, str) else None
    return one_line(message) if isinstance(message, str) else ""


def upstream_refusal(model: str, e: BaseException, provider: str, answering: bool = False) -> Refused:
    """What Claude Code is told of a request for `model` that failed on its way to the provider (or,
    `answering`, while it answered), by the provider's HTTP status. Asked again only when that may
    help (a busy or failing provider, the network): Claude Code would otherwise ask up to ten times,
    calling it a temporary server-side issue, of a balance that's run out or a key refused."""
    from .llm.private_mode import ModelRetired
    status = getattr(e, "status_code", None)
    status = status if isinstance(status, int) else None
    name = NAMES.get(provider, provider)
    words = shown_error(e)              # the provider's own words labelled, on one line, cut short
    said = f"{model}: {words}"
    # nor a private model answered as another: asked again, NanoGPT pauses Private Mode on the whole account
    # (llm/private_mode.py not_again), and Claude Code asks up to ten times
    if isinstance(e, ModelRetired) or getattr(e, "final", False):
        return Refused(400, said, "invalid_request_error")
    if status == 402:
        return Refused(402, f"{model}: your balance with {name} is too low for this request, so it wasn't run. Top it up, "
                            f"then try again. ({name} said: {words})", "billing_error")
    if status in (401, 403):
        # never a 401 to Claude Code: it would take its own login for the one refused. In words, not statuses: until
        # Nov 2026 the user read "API Error: 403 … refused the request (HTTP 401): Error code: 401 - Invalid session",
        # and nothing of where the key is entered (DA Vibe Manager's c0dfab1)
        theirs = _their_words(e) or words
        if status == 401:
            flag = "" if provider == "nanogpt" else f" --provider {provider}"
            return Refused(403, f"The API key for {name} wasn't accepted, so {model} wasn't asked anything. Check the "
                                f"key in DA Private Coder's window (Settings), or enter it again with `daprivatecoder "
                                f"key set{flag}`. ({name} said: {theirs})")
        return Refused(403, f"{model} wasn't run for this API key: {name} refused it. ({name} said: {theirs})")
    if status == 429:
        return Refused(429, said, "rate_limit_error", retry=True)
    if status is not None and 400 <= status < 500:
        return Refused(400, said, "invalid_request_error")
    import openai
    network = isinstance(e, (httpx.TransportError, openai.APIConnectionError, asyncio.TimeoutError))
    return Refused(502, said, "api_error", retry=network or (status or 0) >= 500 or (answering and status is None))


async def answered(events):
    """`events` once the provider has answered (its first event, or "open" when its reply began), so
    that a request it refuses is told Claude Code by status, before any reply has started; the
    "open" markers aren't passed on."""
    it = aiter(events)
    try:
        first = await anext(it)
    except StopAsyncIteration:
        first = None

    async def rest():
        try:
            if first is not None and first[0] != "open":
                yield first
            if first is not None:
                async for event in it:
                    if event[0] != "open":
                        yield event
        finally:
            close = getattr(it, "aclose", None)
            if close is not None:
                await close()
    return rest()


def waited_field(turn: limits_mod.Turn | None) -> dict:
    """For the request log: how long a request waited here for its turn, if it did, and how often the provider had refused
    it for its rate."""
    if turn is None:
        return {}
    return {**({"waited": round(turn.waited, 1)} if turn.waited >= 0.5 else {}), **({"refused": turn.refused} if turn.refused else {})}


def letting_go(response, turn: limits_mod.Turn | None):
    """`response`, which lets go of its request's turn once it has gone to Claude Code, or to no one any more."""
    if turn is None:
        return response

    async def respond(scope, receive, send) -> None:
        try:
            await response(scope, receive, send)
        finally:
            turn.let_go()
    return respond


def broke_off(name: str, e: BaseException) -> str:
    """Why a reply passed on as it came stopped coming (a reset, a timeout, an answer past what is read), for the log
    and for Claude Code: the provider's words without a password in an address."""
    return f"{name}'s reply broke off before it was finished: {scrubbed(str(e)) or type(e).__name__}"


def stream_error(said: str) -> bytes:
    """An error as Anthropic tells one mid-stream: Claude Code says so, and may ask again."""
    return ("event: error\ndata: " + json.dumps({"type": "error", "error": {
        "type": "api_error", "message": f"{said}. Asking again may work."}}) + "\n\n").encode()


def stream_stopped(said: str, retry: bool) -> bytes:
    """A reply stopped here (ReplyWatch), as Anthropic tells an error mid-stream: one closed DA Private Coder stopped
    isn't to be asked again (it would be refused, saying why), one that took too long may be."""
    return ("event: error\ndata: " + json.dumps({"type": "error", "error": {
        "type": "api_error" if retry else "permission_error",
        "message": f"{said} Asking again may work." if retry else said}}) + "\n\n").encode()


class ReplyStopped(Exception):
    """A reply stopped here on its way (ReplyWatch): `retry` whether asking again may help."""

    def __init__(self, said: str, retry: bool):
        super().__init__(said)
        self.retry = retry


class ReplyWatch:
    """A reply as it passes to Claude Code: why it is to be stopped where it is ("": it goes on). DA Private Coder
    closed since it began, or the editor's switch no longer this session's (the gate, asked at most every
    GATE_EVERY_SECONDS), or the reply past REPLY_SECONDS in all. The gate was asked only as each request began, so a
    reply went on to its end after Quit, billed; and the provider's timeouts are each read's, which a stream's
    keep-alives start again, so one never ended (until Nov 2026)."""

    def __init__(self, gate: Callable[[], str] | None, model: str):
        self._gate, self._model = gate, model
        self._began = self._asked = time.monotonic()
        self.retry = False

    def why(self) -> str:
        now = time.monotonic()
        if now - self._began > REPLY_SECONDS:
            self.retry = True
            return f"{self._model}'s reply took longer than {_seconds_said(REPLY_SECONDS)}, so it was stopped there."
        if self._gate is not None and now - self._asked >= GATE_EVERY_SECONDS:
            self._asked = now
            why = self._gate()
            if why:
                self.retry = False
                return f"The reply was stopped there: {why}"
        return ""

    async def events(self, events):
        """`events` (the model's) as they come, until why() says otherwise: ReplyStopped then, the stream closed."""
        async with aclosing(events) as passing:
            async for event in passing:
                why = self.why()
                if why:
                    raise ReplyStopped(why, self.retry)
                yield event


def _error_text(raw: bytes) -> str:
    try:
        data = loads(raw)
        err = data.get("error", data) if isinstance(data, dict) else data
        msg = err.get("message") if isinstance(err, dict) else err
        return str(msg or data)[:500]
    except ValueError:
        return raw.decode("utf-8", errors="replace")[:500]


# Per incoming request, including the vision helper. The HTTP clients can be
# shared, and several calls can be in flight on the same event loop.
_disconnected = ContextVar("disconnected", default=None)
_permission = ContextVar("permission", default=None)
# a list that says, once it isn't empty, that what the request says was handed on to be sent (_dispatch): until then a
# request that failed, whatever its privacy was to be, went nowhere (its attestation failed, say)
_handed = ContextVar("handed", default=None)


async def _allowed():
    """Raises Refused when the request may not be sent after all."""
    check = _permission.get()
    if check is not None:
        await check()


async def _dispatch():
    """Right before handing off the body, even on a retry inside a provider SDK."""
    await _allowed()
    handed = _handed.get()
    if handed is not None:
        handed.append(True)


# errors that say a connection was never made, or (Tinfoil's TLS pin) not with the attested server: nothing of the request
# was written on one. By name, for httpx's and httpx2's (an SDK's) alike
_NEVER_LEFT = frozenset({"ConnectError", "ConnectTimeout", "PoolTimeout", "ProxyError", "TlsPinMismatch"})


def _never_left(error: BaseException) -> bool:
    return any(type(e).__name__ in _NEVER_LEFT for e in (error, error.__cause__))


def _take_back(error: BaseException) -> None:
    """The mark _dispatch made, taken back when `error` says the body it was made for never left this computer: the
    window's Usage said it had been sent, sealed, when the TLS pin had stopped it (until Dec 2026). What an earlier try
    left stands."""
    handed = _handed.get()
    if handed and _never_left(error):
        handed.pop()


class _CheckedTransport(httpx.AsyncBaseTransport):
    """The sealing transport for `key` (`make`'s, or llm/private_mode.py's), each request asked about right before it is
    handed on (_dispatch)."""

    def __init__(self, key, route, make=None):
        if make is None:
            from .llm.private_mode import sealing_transport as make
        self.inner = make(key, route)

    async def handle_async_request(self, request):
        await _dispatch()
        try:
            return await self.inner.handle_async_request(request)
        except Exception as e:
            _take_back(e)
            raise

    async def aclose(self):
        await self.inner.aclose()


class OpenedPrivateClient(PrivateModeClient):
    """The sealing client as the proxy uses it: its stream says ("open", None) once the enclave's sealed reply
    has begun, as LLMClient's says once a provider's has (`answered` tells Claude Code the provider's answer
    then, before the first word). The shared client (llm/private_mode.py, DA Toolkit's copy line for line)
    says so only when asked (`opened`), which this asks for every time."""

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("transport_factory", _CheckedTransport)
        super().__init__(*args, **kwargs)

    async def _preflight(self, model, body_bytes):
        await _allowed()                    # the model's name and a size: nothing of what the request says yet
        return await super()._preflight(model, body_bytes)

    def stream(self, *args, **kwargs):
        kwargs.setdefault("opened", True)
        return super().stream(*args, **kwargs)


class Opened:
    """A sealed client of the shared ones (llm/tinfoil_direct.py, llm/chutes_client.py) as the proxy uses it: its
    stream says ("open", None) once the sealed reply has begun, as OpenedPrivateClient's does."""

    def __init__(self, client):
        self.client = client

    def stream(self, *args, **kwargs):
        kwargs.setdefault("opened", True)
        return self.client.stream(*args, **kwargs)

    def __getattr__(self, name):
        return getattr(self.client, name)


def tinfoil_client(base_url: str, key: str, state) -> object:
    """Tinfoil direct (llm/tinfoil_direct.py): every request sealed to Tinfoil's attested router, over TLS pinned
    to its attested key."""
    from .llm.tinfoil_direct import TinfoilDirectClient
    return TinfoilDirectClient(base_url, key, state, transport_factory=_CheckedTransport)


def tinfoil_plan_client(state) -> object:
    """Tinfoil on a Pro or Ultra plan (llm/tinfoil_plan.py): sealed here as Tinfoil direct's, carried by Tinfoil's own
    proxy, which adds the sign-in. No key is read or sent."""
    from .llm.tinfoil_plan import SealedToHelper, TinfoilPlanClient
    return TinfoilPlanClient(state, transport_factory=lambda key, route: _CheckedTransport(key, route, SealedToHelper))


def chutes_client(base_url: str, key: str, key_origin: str, state, on_attested, client=None) -> object:
    """Chutes' end-to-end encryption (llm/chutes_client.py): a -TEE model's every request sealed to an attested
    Chutes instance, through api.chutes.ai."""
    from .llm.chutes_client import ChutesE2EEClient
    class CheckedChutes(ChutesE2EEClient):
        async def _invoke(self, *args, **kwargs):
            await _dispatch()
            try:
                async for event in super()._invoke(*args, **kwargs):
                    yield event
            except Exception as e:
                _take_back(e)
                raise

    return CheckedChutes(base_url, key, key_origin=key_origin, state=state, on_attested=on_attested, client=client)


def plain_chat(base_url, key):
    from .llm.client import sdk_http_client
    http = sdk_http_client(base_url)
    send = http.send

    async def checked(*args, **kwargs):
        await _dispatch()
        try:
            return await send(*args, **kwargs)
        except Exception as e:
            _take_back(e)
            raise
    http.send = checked
    return LLMClient(base_url, key, http_client=http)


PrivateClientFactory = Callable[[str, str, Enclave], object]   # (base_url, key, enclave) -> PrivateModeClient
PlainClientFactory = Callable[[str, "str | None"], object]     # (base_url, key) -> LLMClient
# (NanoGPT's base_url, key, model) -> the attestation (AttestedTee, or what it found: no reply is checked then)
TeeCheck = Callable[[str, str, str], "AttestedTee | dict"]
# a TEE model's enclave is attested again after this, before its next request (as DA Vibe Manager does), on a
# clock that runs on while the computer sleeps (dcap.since_boot: time.monotonic stops during a suspend)
TEE_REATTEST_SECONDS = 900
# providers with an Anthropic endpoint, where a Claude model goes as Claude Code wrote the request (providers.py)
ANTHROPIC_ENDPOINTS = tuple(p.id for p in PROVIDERS.values() if p.claude)
NAMES = {p.id: p.name for p in PROVIDERS.values()}


def _seconds_said(seconds: float) -> str:
    return f"{seconds / 60:g} minutes" if seconds >= 60 else f"{seconds:g} seconds"


def attesting_within(seconds: float | None = None):
    """A verifier for llm/private_mode.py's Enclave: its tinfoil_verify on a thread of its own, given `seconds`
    (ENCLAVE_SECONDS when not said): what it returns or raises, or once the time is up a refusal, the thread left to
    finish on its own and nothing it brings used. The Enclave's lock, which every private request and the window's
    Check wait on, is let go of then: an attestation whose fetches never ended (Sigstore's or AMD's service answering a
    byte at a time) held them all for good (until Nov 2026; the shared copy is to have a limit of its own)."""
    import threading

    from .llm import private_mode

    def verify(relay: str, cache_secret: str):
        limit = ENCLAVE_SECONDS if seconds is None else seconds
        done = threading.Event()
        result: list = []
        failure: list[BaseException] = []

        def run() -> None:
            try:
                result.append(private_mode.tinfoil_verify(relay, cache_secret))
            except BaseException as e:  # noqa: BLE001 - handed back to the caller
                failure.append(e)
            finally:
                done.set()
        threading.Thread(target=run, name="private-mode-attest", daemon=True).start()
        if not done.wait(limit):
            raise private_mode.PrivateModeError(
                f"the private model's enclave wasn't attested within {_seconds_said(limit)}, and was given up; nothing "
                "was sent (this may pass if tried again)")
        if failure:
            raise failure[0]
        return result[0]
    return verify


def attest_tee(base_url: str, key: str, model: str) -> dict:
    """A TEE model's enclave, attested now (llm/tee.py; blocking, so run in a thread): raises when it
    doesn't hold."""
    from .llm import tee
    client = tee.TeeClient(base_url, key, model)
    try:
        return client.attest().to_dict()
    finally:
        client.close()


# what the request log keeps of a TEE model's attestation (its "attested_tee" line, a session's or the window's
# Check): what was found and what was attested (llm/tee.py Attestation.attested: "gateway", "instances",
# "enclave"; none before Nov 11 2026), never the evidence itself
ATTESTED = ("level", "summary", "shortfalls", "tcb_status", "gpus", "instances", "signing_address", "attested")


def attested_as(found: dict) -> str:
    """A TEE model's attestation that held, as the window's Enclave checks and `daprivatecoder check` name it:
    "TEE gateway attested" where what was attested is RedPill's gateway, which passes the model's requests on
    to the machine that runs it, else "TEE attested"; "only in part" where it fell short (SealedLore's,
    Nov 11 2026: say what was attested, not only that something was)."""
    if found.get("service") == "chutes":
        # Chutes' own end-to-end encryption: sealed to each attested instance, always partial (llm/chutes_client.py)
        return "E2EE attested (Chutes), only in part"
    what = "TEE gateway attested" if found.get("attested") == "gateway" else "TEE attested"
    return f"{what}, only in part" if found.get("level") == "partial" else what


def what_attested(found: dict) -> str:
    """What that attestation was of, and what it leaves to someone's word, plainly (llm/tee.py
    what_was_attested): "" for one logged before Nov 11 2026, which didn't say."""
    from .llm import tee
    instances = found.get("instances")
    return tee.what_was_attested(tee.Attestation(
        attested=found.get("attested") if isinstance(found.get("attested"), str) else "",
        instances=instances if isinstance(instances, int) and not isinstance(instances, bool) else 0))


def upstream_view(upstream) -> dict:
    """Who ran a TEE reply's model (llm/tee.py served_by), as its check's log line carries it: RedPill's record
    as read, the provider's name as the mark shows it ("Phala"), and what it means, for the mark's tooltip (DA
    Vibe Manager's models.upstream_view)."""
    return upstream.to_dict()


def attested_line(att: Attestation) -> dict:
    """An attestation that held, as the request log keeps it (the window's Enclave checks read it back:
    manager.last_attestation): with the suite its key seals with ("x25519", NanoGPT's relay's; "mlkem768-x25519",
    post-quantum, Tinfoil V3's on the direct path) and, for a V3 one, until when it holds."""
    return {"enclave": att.enclave, "hardware": att.hardware, "release": att.release_tag, "digest": att.release_digest,
            "latest": att.latest_release, "latest_checked": att.latest_checked, "key_sha256": att.hpke_key_sha256,
            "summary": att.summary, "sealing": att.sealing, **({"expires_at": att.expires_at} if att.expires_at else {})}


def sealing_of(client) -> dict:
    """The suite a sealed request went with (its client's `last_sealing`: llm/tinfoil_v3.py), for its log line; {}
    for a client that names none (Chutes', a plain one)."""
    suite = getattr(client, "last_sealing", None)
    return {"sealing": suite} if isinstance(suite, str) and suite else {}


def as_sent(rec: dict, ended: dict) -> dict:
    """A TEE request's log line as it went. One whose whole reply never came (refused, stopped, cut short) has no
    check coming (Proxy._check_later), so it names none: it was "checking" for ever, and the window marked it so.
    Its request is then not shown to have reached the attested enclave (SealedLore's, Nov 11 2026)."""
    if rec.get("reply") == "checking" and ended.get("reply") is None:
        return {k: v for k, v in rec.items() if k not in ("ref", "reply")}
    return rec


class AttestedTee:
    """A TEE model's enclave as it attested: what it found, and the client that attested it, kept for
    its replies' checks against it (as DA Vibe Manager keeps it)."""

    def __init__(self, client, found: dict):
        self.client = client
        self.found = found

    def check(self, reply, name_upstream: bool = False):
        """A reply read with exact=True (its TurnResult), against the record the attested key signed
        (llm/tee.py check; blocking): a ReplyCheck of its mark ("verified", "signed" or "failed"), whether
        its receipt was read under the attested keys and held, and, with `name_upstream`, who ran its model
        (a lookup on api.redpill.ai, the user's choice: llm/tee.py served_by), which never changes the
        mark. Its receipt must have been served after its request went (`sent_at`, the client's): one served
        before is another request's, handed back. The price nano-gpt takes out of a reply is put back in the
        bytes that came (`carried`: llm/tee_price.py), which are the check's alone and go with it. Raises when
        it can't be checked ("unchecked")."""
        carried = getattr(reply, "carried", None)
        if carried is not None:
            reply.carried = None
        return self.client.check(getattr(reply, "id", None), receipt_id=getattr(reply, "receipt_id", None),
                                 body_hash=getattr(reply, "body_hash", None), route=getattr(reply, "tee_route", None),
                                 sent_at=getattr(reply, "sent_at", None), altered=getattr(reply, "tee_altered", False),
                                 carried=carried, name_upstream=name_upstream)

    def close(self) -> None:
        self.client.close()


def attest_tee_for_replies(base_url: str, key: str, model: str) -> AttestedTee:
    """A TEE model's enclave, attested now as attest_tee does it, its client kept to check the replies."""
    from .llm import tee
    client = tee.TeeClient(base_url, key, model)
    try:
        return AttestedTee(client, client.attest().to_dict())
    except BaseException:
        client.close()
        raise


def _close_attested(attested) -> None:
    """Close what attested a TEE model (AttestedTee: its client), if it has anything to close."""
    close = getattr(attested, "close", None)
    if close is not None:
        try:
            close()
        except Exception:  # noqa: BLE001 - it is forgotten all the same
            pass


def _close_when_done(attempt: asyncio.Future) -> None:
    """An attestation given up (Proxy._attest_tee): once its thread is done, what it made is closed, never kept."""
    if not attempt.cancelled() and attempt.exception() is None:
        _close_attested(attempt.result())


async def read_capped(response: httpx.Response) -> None:
    """The proxy's own client's other response hook: an answer read only so far (llm/client.py capped_lines: one
    compressed in a way not asked for refused unread, an error's body to 64 KB, a whole one to 32 MB, a line to
    32 MB), its refusals the HTTP errors the callers here take, as refuse_insecure's are."""
    from .llm.client import capped_lines
    from .llm.secure_http import ProviderError
    try:
        await capped_lines(response)
    except ProviderError as e:
        raise httpx.HTTPError(str(e)) from None
    capped = response.aiter_bytes

    async def aiter_bytes(chunk_size: int | None = None):
        try:
            async for chunk in capped(chunk_size):
                yield chunk
        except ProviderError as e:
            raise httpx.HTTPError(str(e)) from None
    response.aiter_bytes = aiter_bytes


async def refuse_insecure(response: httpx.Response) -> None:
    """The proxy's own client's response hook: a redirect is never followed, and one off https, or from
    the internet into this computer or its network, is refused as the verifier's client refuses it
    (llm/secure_http.py), as an HTTP error, which is what the callers here take."""
    from .llm.secure_http import ProviderError, refuse_insecure_redirect
    try:
        refuse_insecure_redirect(response)
    except ProviderError as e:
        raise httpx.HTTPError(str(e)) from None


def _worth_retrying(e: BaseException) -> bool:
    """An attestation that couldn't be fetched (the network, NanoGPT's 5xx) may well be fetched next
    time; one that was fetched and didn't hold, or a key NanoGPT refused, won't."""
    from .llm.secure_http import ProviderError
    cause = e.__cause__
    return isinstance(cause, httpx.TransportError) or (
        isinstance(cause, ProviderError) and (cause.status_code is None or cause.status_code >= 500))


class Proxy:
    """One session's proxy: `profile` says which models it uses, and how their requests travel."""

    def __init__(self, profile: Profile, base_url: str, token: str,
                 key: Callable[[], str | None] | None = None, log: UsageLog | None = None,
                 http: httpx.AsyncClient | None = None,
                 private_client: PrivateClientFactory = OpenedPrivateClient,
                 capabilities_loader: Callable[[], Awaitable[dict]] | None = None,
                 private_lister: Callable[[], Awaitable[list[str]]] | None = None,
                 provider_url: str = "", provider_key: Callable[[], str | None] | None = None,
                 plain_client: PlainClientFactory | None = None, tee_check: TeeCheck = attest_tee_for_replies,
                 provider_capabilities_loader: Callable[[], Awaitable[dict | None]] | None = None,
                 gate: Callable[[], str] | None = None, name_upstreams: Callable[[], bool] | None = None,
                 tinfoil: Callable[..., object] = tinfoil_client, chutes: Callable[..., object] = chutes_client,
                 reply_gate: Callable[[], str] | None = None, tinfoil_plan: Callable[..., object] = tinfoil_plan_client,
                 limits: Callable[[], Limits] | None = None):
        """`base_url` and `key` are NanoGPT's (private and TEE models); a standard profile's provider
        is at `provider_url`, with `provider_key`. `gate` says why nothing may be sent now ("": it may;
        gate.py: DA Private Coder closed, the editor switched off). `name_upstreams` says whether to name
        the provider behind each TEE reply now (config.names_upstreams: the user's choice, off by default,
        asked before each reply's check); without it, none is. `tinfoil` and `chutes` make the sealed clients
        of Tinfoil's and Chutes' addresses (tests give their own). `reply_gate` is `gate` as asked while a reply is
        passing to Claude Code (gate.Gate.why_replying: the request was sent, its reply is stopped); `gate` without it.
        `limits` says how many requests go to the profile's provider at once and in a minute now (config.limits_of; the
        profile's as it was given, without it), counted with every session's on this computer."""
        self._gate = gate
        self._reply_gate = reply_gate
        self._name_upstreams = name_upstreams
        self.profile = profile
        self.base_url = check_url(base_url, "NanoGPT's base URL").rstrip("/")
        self.token = token
        self.log = log
        # NanoGPT's key, read for its base_url: one stored for another address isn't sent (creds.KeyElsewhere)
        self._key = key or (lambda: creds.get_key("nanogpt", self.base_url))
        self._http = http                                   # given (tests): every request goes by it
        self._own_http: httpx.AsyncClient | None = None      # the proxy's own, for any address on the internet
        self._local_http: httpx.AsyncClient | None = None    # and for one on this computer or its network
        self._private_client = private_client
        # where the profile's models are (a private one's NanoGPT's or Tinfoil's, a TEE one's NanoGPT's or Chutes')
        self.provider = profile.provider
        self.spec = providers_mod.get(self.provider)
        self.provider_url = check_url(provider_url or self.base_url, f"{NAMES[self.provider]}'s base URL").rstrip("/")
        self._given_key = provider_key is not None             # given (tests): it is the key wherever it goes
        self._provider_key = provider_key or (self._key if self.provider == "nanogpt"
                                              else lambda: creds.get_key(self.provider, self.provider_url))
        self._keys: set[str] = set()                           # each key read: in nothing said or logged (_unkeyed)
        self._plain_client = plain_client or plain_chat
        # the service its address is (providers.service_at): "tinfoil", "chutes", or "": what seals what (privacy_of)
        self.service = providers_mod.service_at(self.provider_url)
        self._tinfoil_client, self._chutes_client = tinfoil, chutes
        self._plan_client = tinfoil_plan
        self._tinfoil_state = None                           # Tinfoil's attested router and listing, once needed
        self._chutes_state = None                            # Chutes' instances' attestations and nonces
        self._chutes_http: httpx.Client | None = None        # the blocking client Chutes' discovery goes by
        self._plain: dict[tuple[str, str], object] = {}
        self._tee_check = tee_check
        # (NanoGPT's base_url, model) -> when it attested, what it found, the check of its replies against that
        # (None: none), and what attested it (AttestedTee: its client, closed once it is forgotten)
        self._tee: dict[tuple[str, str], tuple[float, dict, Callable | None, object]] = {}
        # the NanoGPT key those attestations were made with: their clients look up each reply's signature with it,
        # so another key read drops them all (_forget_tee), and its models are attested again with it
        self._tee_key: str | None = None
        self._doubted: set[str] = set()                     # TEE models a reply of failed its check: attested again
        self._checks: set[asyncio.Task] = set()              # replies being checked, after they went on
        self._tee_lock = asyncio.Lock()
        self._caps_loaders: dict[str, Callable[[], Awaitable[dict | None]]] = {
            "nanogpt": capabilities_loader or (lambda: capabilities.fetch_nanogpt(self.base_url, self._client(self.base_url)))}
        if self.provider != "nanogpt":
            self._caps_loaders[self.provider] = provider_capabilities_loader or self._listing
        self._list_private = private_lister or (lambda: list_private_models(self.base_url, self._client(self.base_url)))
        self._caps: dict[str, dict | None] = {}
        self._caps_at: dict[str, float] = {}           # provider -> when its list was last read
        self._caps_failed: dict[str, float] = {}       # provider -> when its list last couldn't be read
        self._caps_lock = asyncio.Lock()
        # one enclave a session: its attestation, and the prompt cache's secret (llm/private_mode.py)
        self.enclave = Enclave(relay_url(self.base_url), verifier=attesting_within(), on_attested=self._attested) \
            if offers_private_mode(self.base_url) else None
        self._describers: dict[str, ImageDescriber] = {}
        self._efforts: dict[str, tuple[str, ...]] = {}      # model -> the efforts its refusal said it takes
        self._no_reasoning_back: set[str] = set()          # providers that refused the reasoning handed back
        # how private the session has been made so far (the most private model it has used): it moves only to a
        # model as private or more (llm/privacy.py move_refusal), since every request carries what was said
        self.held = privacy.NONE
        self.line = limits_mod.Line(
            limits_mod.Account.of(self.provider, self.provider_url if self.spec.own_address else ""),
            limits or (lambda: profile.limits), self.gated)

    @property
    def used_private(self) -> bool:
        """Whether the session has used a model with the highest privacy (NanoGPT's private/ ones, Tinfoil's)."""
        return self.held.level == privacy.HIGHEST

    async def _listing(self) -> dict | None:
        """The profile's provider's list of models, what they can do and cost: Tinfoil's and Chutes' public ones
        (no key sent), else capabilities.fetch's (None for one that lists none)."""
        if self.service == "tinfoil":
            from .llm.tinfoil_direct import listing_capabilities
            return capabilities.from_listing(listing_capabilities(await self._tinfoil().listing.fetch()))
        if self.service == "chutes":
            from .llm.chutes_client import list_chutes_models
            from .llm.chutes_client import listing_capabilities as chutes_capabilities
            return capabilities.from_listing(chutes_capabilities(await list_chutes_models(self._client(
                "https://llm.chutes.ai/v1"))))
        return await capabilities.fetch(self.provider, self.provider_url, self._client(self.provider_url))

    def _tinfoil(self):
        """What every request to Tinfoil's address shares in a session: its attested router (attested again when
        old) with the prompt cache's secret, in memory only, and its keyless listing."""
        if self._tinfoil_state is None:
            def attested(att):
                self._record("attested", **self._router_route(), **attested_line(att))
            if self.spec.signs_in:
                from .llm.tinfoil_plan import plan_state
                from .tinfoil_helper import Shared
                def failed(error):
                    self._record("attested", **self._router_route(), error=str(error)[:300])
                self._tinfoil_state = plan_state(Shared(), attested, on_failed=failed)
            else:
                from .llm.tinfoil_direct import TinfoilState
                self._tinfoil_state = TinfoilState(self.provider_url, on_attested=attested)
        return self._tinfoil_state

    # ------------------------------------------------------------------ what is sent where

    def privacy(self, model: str) -> privacy.Privacy:
        """How private `model` is as this session sends it, by the address its requests go to (providers.privacy_of):
        when in doubt, sealed."""
        return providers_mod.privacy_of(self.provider, self.provider_url, model)

    def tier(self, model: str) -> str:
        """How a request for `model` travels: private (sealed, the highest privacy: NanoGPT's private/ models,
        Tinfoil's), tee (partial: NanoGPT's attested TEE/ models, Chutes' sealed -TEE ones) or standard."""
        return providers_mod.TIER_OF_LEVEL[self.privacy(model).level]

    def _provider_of(self, model: str) -> str:
        """Whose `model` is: NanoGPT's for its private/ and TEE/ models, else the profile's provider's."""
        return "nanogpt" if self.privacy(model).service in (privacy.NANOGPT_PRIVATE, privacy.NANOGPT_TEE) \
            else self.provider

    def gated(self) -> str:
        """Why nothing may be sent now ("": it may)."""
        return self._gate() if self._gate is not None else ""

    def choose(self, asked: str) -> str:
        """The model a request for `asked` goes to; raises Refused when it can't go anywhere. A model is
        never swapped for another the conversation doesn't show: one this session won't send to is
        refused, saying why. Only Claude Code's own quick work under a Haiku name of Claude's (its
        background tasks, unseen) goes to the profile's quick model."""
        p = self.profile
        model = private_id(asked) if is_private_mode(asked) else (asked.strip() or p.model)
        tier = self.tier(model)
        name = model.lower()
        # a provider that speaks Anthropic's API takes every model as Claude Code asked, its own names included; a
        # private/ model is the user's own choice wherever it is asked for (sealed through NanoGPT)
        own = model in p.models or is_private_mode(model) or \
            (p.kind == "standard" and tier == "standard" and self.spec.api == "anthropic")
        if not own and name.startswith("claude-"):
            # Claude Code's own names (its quick model's for titles and summaries, its subagents'): its quick work
            # goes to the profile's quick model, of the profile's kind; any other is refused, never sent as it is
            if "haiku" in name:
                return self.choose(p.fast_model)
            raise Refused(400, self._not_here(model, tier), "invalid_request_error")
        if RANK[tier] < RANK[p.kind]:
            # whatever asked for it, nothing of a session goes to a model less private than its kind
            raise Refused(400, self._not_here(model, tier), "invalid_request_error")
        # a session moves only to a model as private as the most private it has used, or more: everything said so
        # far is in every request. Held before anything is awaited, so a request alongside this one (Claude Code's
        # quick model's) is held to it too
        found = self.privacy(model)
        refusal = privacy.move_refusal(self.held, found, model, what="this session",
                                       way_out="or start a new session for it")
        if refusal:
            raise Refused(403, refusal)
        self.held = privacy.more_private(self.held, found)
        return private_id(model) if is_private_mode(model) else model

    def _not_here(self, model: str, tier: str) -> str:
        p = self.profile
        label = {"private": "Private", "tee": "TEE", "standard": "Standard"}[p.kind]
        pick = f"Pick one of its models with /model (Opus here is {p.opus_model})"
        if model.lower().startswith("claude-"):
            claude = (f", or anthropic/… for Claude through {NAMES[self.provider]}"
                      if p.kind == "standard" and self.provider in ANTHROPIC_ENDPOINTS else "")
            return (f"{model} is one of Claude's own models, and this conversation runs on DA Private Coder's {label} "
                    f"models, so nothing was sent. {pick}{claude}; or start a conversation as usual for Claude.")
        what = "end-to-end encrypted" if p.kind == "private" else "attested in an enclave"
        return f"{model} isn't {what}, and this is a {label} conversation, so nothing was sent. {pick}."

    def _turn(self, model: str, first: bool = False, gone: Callable[[], Awaitable[bool]] | None = None) -> limits_mod.Turn | None:
        """The turn a request for `model` takes before it is sent (limits.py), or None: one that goes to another provider
        than the profile's (a private/ model picked in a session elsewhere), whose limits these aren't."""
        return self.line.turn(first, gone) if self._provider_of(model) == self.provider else None

    async def _before_send(self, model: str) -> None:
        gone = _disconnected.get()
        if gone is not None and await gone():
            error = Refused(400, "Claude Code stopped waiting for this request, so it wasn't sent.", "invalid_request_error")
            error.logged = True
            raise error
        why = self.gated() or privacy.move_refusal(self.held, self.privacy(model), model, what="this session",
                                                  way_out="or start a new session for it")
        if why:
            raise Refused(403, why)
        if self.privacy(model).service == privacy.NANOGPT_TEE:
            hit = self._tee.get((self.base_url, model))
            if not hit or model in self._doubted or since_boot() - hit[0] >= TEE_REATTEST_SECONDS:
                raise Refused(503, "The TEE check expired while waiting. Nothing was sent. Try again.", "api_error", retry=True)

    async def _take(self, turn: limits_mod.Turn | None, model: str) -> None:
        """Wait for `turn`; raises Refused, with nothing sent, when it doesn't come."""
        if turn is None:
            return
        try:
            await turn.take()
        except limits_mod.NotNow as e:
            raise Refused(403, str(e)) from None
        except limits_mod.Gone:
            gone = Refused(400, "Claude Code stopped waiting for this request, so it wasn't sent.", "invalid_request_error")
            gone.logged = True                             # the user stopped it: nothing went wrong
            raise gone from None
        except limits_mod.WaitedTooLong:
            limits = self.line.limits()
            most = " and ".join(f"{n} {what}" for n, what in ((limits.at_once, "at once"), (limits.a_minute, "a minute")) if n)
            raise Refused(429, f"{model}: this request waited {_seconds_said(self.line.wait_seconds)} for its turn and wasn't "
                               f"sent: {NAMES[self.provider]} gets {most or 'no more'} at most (DA Private Coder's Settings, "
                               "Limits). Claude Code asks again.", "rate_limit_error", retry=True) from None

    def _read_key(self, provider: str = "nanogpt", at: str = "") -> str | None:
        """The provider's key, read for `at`, the address it goes to when that isn't where its models are (a Claude
        endpoint of its own elsewhere): a key goes only to the addresses it is held to (creds.py)."""
        try:
            if provider == "nanogpt":
                key = self._key()
            elif at and at != self.provider_url and not self._given_key:
                key = creds.get_key(provider, at)
            else:
                key = self._provider_key()
        except (creds.KeyUnusable, creds.KeyElsewhere, creds.KeyInTheClear) as e:
            raise Refused(403, str(e)) from None            # said, and nothing sent: never sent without it instead
        except creds.KeyringUnavailable as e:
            if providers_mod.get(provider).key_optional:
                return None                                  # a server of your own may need none: it says if it does
            raise Refused(403, str(e)) from None
        # a key no header can carry is never sent: the HTTP library's error would quote it to Claude Code
        problem = key_problem(key, NAMES[provider])
        if problem:
            raise Refused(403, problem)
        if key or providers_mod.get(provider).key_optional:  # a server of your own may need none
            if key and len(key) >= 8:                        # a stand-in ("x") for a server that takes any is no secret
                self._keys.add(key)
            return key
        if provider == "nanogpt":
            raise Refused(403, "No NanoGPT API key is stored. Run `daprivatecoder key set` in a terminal, then try again.")
        tab = {"private": "Private", "tee": "TEE"}.get(self.profile.kind, "Standard")
        raise Refused(403, f"No API key for {NAMES[provider]} is stored: add it in DA Private Coder's window (Settings, "
                           f"{tab}), or run `daprivatecoder key set --provider {provider}`, then try again.")

    async def _key_for(self, provider: str = "nanogpt", at: str = "") -> str | None:
        """_read_key, off the session's loop: the keyring may not answer for a while (creds.ANSWER_SECONDS), and every
        request of the session, its replies streaming meanwhile, waited on the loop with it (until Nov 2026)."""
        return await asyncio.to_thread(self._read_key, provider, at)

    async def _private(self, model: str):
        if self.enclave is None:
            raise Refused(403, f"{model} is a NanoGPT Private Mode model, and {shown(self.base_url)} isn't NanoGPT: "
                               "nothing was sent.")
        return self._private_client(self.base_url, await self._key_for(), self.enclave)

    async def _chat_client(self, model: str, tier: str = ""):
        """The client for a model's chat completions, by who seals or attests it (privacy): NanoGPT's Private Mode,
        Tinfoil direct and Chutes' end-to-end encryption sealed; NanoGPT's TEE/ models plain to NanoGPT (their
        enclave attested first, by the caller); any other plain to the provider, never to an address that takes
        only sealed requests, nor with a model only its own client sends (privacy.plain_refusal)."""
        found = self.privacy(model)
        if found.service == privacy.NANOGPT_PRIVATE:
            return await self._private(model)
        if found.service == privacy.TINFOIL and self.spec.signs_in:
            return Opened(self._plan_client(self._tinfoil()))
        if found.service == privacy.TINFOIL:
            return Opened(self._tinfoil_client(self.provider_url, await self._key_for(self.provider), self._tinfoil()))
        if found.service == privacy.CHUTES:
            return Opened(await self._chutes(model))
        url, key = (self.base_url, await self._key_for()) if found.service == privacy.NANOGPT_TEE \
            else (self.provider_url, await self._key_for(self.provider))
        refusal = privacy.plain_refusal(url, f"the request for {model}", model=model,
                                        way_out="Choose another model with /model.")
        if refusal:
            raise Refused(403, refusal)
        client = self._plain.get((url, key or ""))
        if client is None:
            client = self._plain[(url, key or "")] = self._plain_client(url, key)
        return client

    async def _chutes(self, model: str):
        """A client for Chutes' -TEE `model`, every request sealed to an attested instance. The key goes to
        api.chutes.ai only when it was stored for one of Chutes' own hosts (llm/chutes_client.py not_chutes, the one
        exception to a key going only to its own origin); the instances' attestations and nonces are the session's
        (ChutesState), and each that checked an instance anew is logged for `model`."""
        from .llm.chutes_client import ChutesState
        from .llm.secure_http import make_client
        if self._chutes_state is None:
            self._chutes_state = ChutesState()
            self._chutes_http = make_client("https://api.chutes.ai", follow_redirects=False)
        key = await self._key_for(self.provider)
        try:
            held = "" if self._given_key else await asyncio.to_thread(creds.held_origin, self.provider, self.provider_url)
        except creds.KeyringUnavailable as e:
            raise Refused(403, str(e)) from None           # said, and nothing sent
        return self._chutes_client(self.provider_url, key, held or creds.origin(self.provider_url),
                                   self._chutes_state, lambda att: self._chutes_attested(model, att),
                                   client=self._chutes_http)

    def _chutes_attested(self, model: str, att) -> None:
        """Chutes' instances of `model` attested anew: logged as a TEE model's attestation is (its "attested_tee"
        line), with whose it was and that every request is sealed to what was attested."""
        found = att.to_dict()
        self._record("attested_tee", model=model, **{k: found.get(k) for k in ATTESTED}, service="chutes",
                     encrypted=True, measurement=found.get("measurement", ""))

    def _client(self, url: str) -> httpx.AsyncClient:
        """The client for a request to `url`: the one the proxy was given (tests), else one of its own. A
        provider on this computer or its network gets one that never goes through a proxy the environment
        names (secure_http.local_http_options): the key and the conversation went to it, as they did to
        any other address until Nov 2026 (DA Toolkit's c6de017, as DA Vibe Manager's gateway)."""
        from .llm.secure_http import is_local, local_http_options

        def make(**options) -> httpx.AsyncClient:
            # only gzip and deflate asked for, and every answer read only so far (read_capped), a pass-through
            # stream held to its 32 MB line
            # and nothing that describes this computer or the software (secure_http.without_fingerprints)
            return without_fingerprints(httpx.AsyncClient(
                timeout=httpx.Timeout(600, connect=30), follow_redirects=False,
                headers={"Accept-Encoding": ACCEPT_ENCODING, "User-Agent": USER_AGENT},
                event_hooks={"response": [refuse_insecure, read_capped]}, **options))
        if self._http is not None:
            return self._http
        if is_local(url):
            if self._local_http is None:
                self._local_http = make(**local_http_options(url))
            return self._local_http
        if self._own_http is None:
            self._own_http = make()
        return self._own_http

    async def aclose(self) -> None:
        for task in list(self._checks):
            task.cancel()
        self._forget_tee()
        for http in (self._http, self._own_http, self._local_http):
            if http is not None:
                await http.aclose()
        for client in self._plain.values():
            close = getattr(client, "aclose", None)
            if close is not None:
                await close()
        if self._chutes_http is not None:
            self._chutes_http.close()

    async def capabilities(self, provider: str = "nanogpt") -> dict | None:
        """The provider's model list, loaded once: None when it lists none (another provider), {} when
        it can't be read now (asked again next time)."""
        async with self._caps_lock:
            if provider not in self._caps:
                if time.monotonic() - self._caps_failed.get(provider, -CAPS_RETRY_SECONDS) < CAPS_RETRY_SECONDS:
                    return {}
                try:
                    caps = await asyncio.wait_for(self._caps_loaders[provider](), CAPS_SECONDS)
                except Exception:  # noqa: BLE001 - unknown for now: asked again a little later
                    caps = {}
                if caps == {}:                       # read, but nothing in it: not kept either
                    self._caps_failed[provider] = time.monotonic()
                    return {}
                self._caps[provider], self._caps_at[provider] = caps, time.monotonic()
            return self._caps[provider]

    async def sees(self, model: str, tier: str = "private") -> bool:
        """Whether `model` reads images itself (they go to it as they are) or has them described by
        the vision helper. Without its provider's list it isn't known, and a model that sees mustn't be
        given descriptions, nor one that doesn't images: Claude Code is told to ask again. A provider
        that lists nothing of what its models do: described. A model the list doesn't have may be newer than
        the list, read as the session began: it is read again before the model is taken for one that can't see, and when
        it can't be, that isn't known either."""
        provider = self._provider_of(model)
        caps = await self.capabilities(provider)
        if caps is None:
            return False
        sees = capabilities.vision(caps, model) if caps else None
        if caps and sees is None:
            caps = await self._listed_again(provider)
            sees = capabilities.vision(caps, model) if caps else None
        if not caps:
            raise Refused(503, f"{NAMES[provider]}'s list of models couldn't be read, so it isn't known "
                               f"whether {model} sees images: nothing was sent. Claude Code asks again.", "api_error",
                          retry=True)
        return bool(sees)

    async def _listed_again(self, provider: str) -> dict:
        """The provider's list, read again if the one kept is CAPS_KEPT_SECONDS old; {} when it is and can't be read now
        (tried again CAPS_RETRY_SECONDS later). The old one is still kept, for the models it has."""
        async with self._caps_lock:
            if time.monotonic() - self._caps_at.get(provider, 0.0) >= CAPS_KEPT_SECONDS:
                if time.monotonic() - self._caps_failed.get(provider, -CAPS_RETRY_SECONDS) < CAPS_RETRY_SECONDS:
                    return {}
                try:
                    caps = await asyncio.wait_for(self._caps_loaders[provider](), CAPS_SECONDS)
                except Exception:  # noqa: BLE001 - not known now
                    caps = None
                if not caps:
                    self._caps_failed[provider] = time.monotonic()
                    return {}
                self._caps[provider], self._caps_at[provider] = caps, time.monotonic()
            return self._caps.get(provider) or {}

    def _service_field(self, model: str) -> dict:
        """Who sealed a request for `model`, where another than NanoGPT's Private Mode did ("tinfoil", "chutes"): for
        the request log, and the window's mark."""
        service = self.privacy(model).service
        return {"service": service} if service in (privacy.TINFOIL, privacy.CHUTES) else {}

    def _unkeyed(self, text: str) -> str:
        """`text` without the API keys this session has read: a provider's words about a failure go to Claude Code and the
        log, and may quote the key they were given (until Dec 2026 they were passed on as they came)."""
        for key in self._keys:
            text = text.replace(key, "[your API key]")
        return text

    def _record(self, kind: str, **fields) -> None:
        if self.log is not None:
            self.log.write(kind, **{k: self._unkeyed(v) if isinstance(v, str) else v for k, v in fields.items()})

    def _router_route(self) -> dict:
        if self.spec.signs_in:
            return {"service": "tinfoil-plan", "since": self._tinfoil().enclave.since}
        return {"service": "tinfoil"}

    def _attested(self, att: Attestation, service: str = "") -> None:
        self._record("attested", **attested_line(att), **({"service": service} if service else {}))

    async def _attest_tee(self, model: str) -> dict:
        """Nothing goes to a TEE model whose enclave hasn't attested (llm/tee.py); an attestation older
        than TEE_REATTEST_SECONDS, or one a reply failed its check against, is made again first (DA
        Assistant's rule for a reply that fails, a50e414), as is every one made with a NanoGPT key other
        than the one stored now. Raises Refused when it doesn't hold, or isn't done in time."""
        from .llm import tee
        async with self._tee_lock:
            key = await self._key_for() or ""
            if key != self._tee_key:
                # the kept clients look up each reply's signature with the key they were made with: a new key
                # went unused by the checks until the attestations aged out (DA Toolkit's review, Nov 2026)
                self._forget_tee()
                self._tee_key = key
            kept = (self.base_url, model)
            hit = self._tee.get(kept)
            doubted = model in self._doubted
            if hit and not doubted and since_boot() - hit[0] < TEE_REATTEST_SECONDS:
                return hit[1]
            why = {"after": "a reply that failed its check"} if doubted else {}
            # the client gives the whole attempt tee.ATTEMPT_SECONDS; one request's timeout after that it is given
            # up here whatever it is doing (Intel's or NVIDIA's service answering a byte at a time), as a refusal:
            # nothing waits on "attesting" longer (DA Toolkit's review, Nov 2026, as DA Vibe Manager's tee_guard)
            limit = tee.ATTEMPT_SECONDS + tee.TIMEOUT_SECONDS
            attempt = asyncio.ensure_future(asyncio.to_thread(self._tee_check, self.base_url, key, model))
            try:
                try:
                    attested = await asyncio.wait_for(asyncio.shield(attempt), limit)
                except TimeoutError:
                    attempt.add_done_callback(_close_when_done)     # its thread ends soon after: its client goes then
                    raise tee.TeeRefused(f"the attestation wasn't done within {limit / 60:g} minutes, and was given "
                                         "up; this may pass if tried again") from None
            except Exception as e:  # noqa: BLE001 - said as it is, and nothing sent
                # logged and told Claude Code: on one line, short, without what can't be seen (relay_said), whoever
                # wrote it (DA Toolkit's review, Nov 2026)
                said = relay_said(scrubbed(e), 700)
                self._record("attested_tee", model=model, error=said[:300], **why)
                raise Refused(502, f"{model}'s enclave didn't attest, so nothing was sent to it: {said}", "api_error",
                              retry=_worth_retrying(e)) from e
            att = getattr(attested, "found", attested)
            self._tee[kept] = (since_boot(), att, getattr(attested, "check", None), attested)
            self._doubted.discard(model)
            self._record("attested_tee", model=model, **why, **{k: att.get(k) for k in ATTESTED})
            return att

    def _forget_tee(self) -> None:
        """Drop, and close, every attested TEE client kept: they were made with the NanoGPT key as it was (DA
        Vibe Manager's Models._forget_tee). Their models are attested again before anything more is sent."""
        for kept in list(self._tee):
            _close_attested(self._tee.pop(kept)[3])
        self._doubted.clear()

    def _reply_check(self, model: str) -> Callable | None:
        """How a reply of TEE `model` is checked, against the attestation in force now (_attest_tee made
        it just before the request); None when there is none to make."""
        hit = self._tee.get((self.base_url, model))
        return hit[2] if hit else None

    def _check_later(self, model: str, check, ended: dict, rec: dict) -> None:
        """A TEE model's reply, which has gone on to Claude Code as it came, checked against the record
        its attested key signed, aside: the request log says what that found, as a line naming the
        request (rec["ref"]). Only a reply its stream carried to the end is checked; one stopped or cut
        short has no record to match. One that fails is said there, and on the proxy's error output,
        and its model attested again before its next request; one that couldn't be checked
        ("unchecked": a provider that signs no replies, a record not found) is no reason to."""
        reply = ended.get("reply")
        if check is None or reply is None:
            return

        def checked():
            # who ran its model too, where the user asked for it (the settings file, read afresh: a lookup on
            # api.redpill.ai, off by default; llm/tee.py served_by), never the mark's concern
            named = self._name_upstreams is not None and self._name_upstreams()
            found = check(reply, name_upstream=True) if named else check(reply)
            # a ReplyCheck (AttestedTee.check), or a bare mark from a check of another making
            mark = getattr(found, "mark", found)
            # whether its receipt was read under the attested keys and held, as for each since Dec 30 2026
            # (llm/tee.py check): a line logged before may say otherwise, and the window's tooltip then does
            receipt = getattr(found, "receipt", None)
            return str(mark), (getattr(found, "upstream", None) if named else None), \
                (receipt if mark in ("verified", "signed") and isinstance(receipt, bool) else None)

        async def run():
            upstream = receipt = None
            try:
                (outcome, upstream, receipt), detail = await asyncio.to_thread(checked), ""
            except Exception as e:  # noqa: BLE001 - a check that couldn't be made is "unchecked", never a failure
                outcome, detail = "unchecked", str(e)[:300]
            if outcome == "failed":
                self._doubted.add(model)
                print(f"daprivatecoder: {model}'s reply didn't match the record its attested enclave signed: its "
                      "enclave is attested again before anything more is sent to it.", file=sys.stderr, flush=True)
            self._record("tee_reply", of=rec.get("ref"), model=model, reply=outcome, **({"detail": detail} if detail else {}),
                         **({"receipt": receipt} if receipt is not None else {}),
                         **({"upstream": upstream_view(upstream)} if upstream is not None else {}))
        task = asyncio.get_running_loop().create_task(run())
        self._checks.add(task)
        task.add_done_callback(self._checks.discard)

    async def _priced(self, model: str, usage: dict, tier: str) -> dict:
        """The usage with what it cost: the provider's own bill when it gives one, else the listed prices'.
        On a plan none is made up: the plan pays, not the token."""
        if "cost" not in usage and not (self.spec.signs_in and self.privacy(model).service == privacy.TINFOIL):
            caps = await self.capabilities(self._provider_of(model)) or {}
            estimate = capabilities.cost(capabilities.lookup(caps, model), usage,
                                         self.privacy(model).service == privacy.NANOGPT_PRIVATE)
            if estimate is not None:
                usage = {**usage, "cost": round(estimate, 6), "cost_estimated": True}
        return usage

    async def efforts(self, model: str, tier: str):
        """The efforts `model` takes: what it said when it refused one, else for a private model those
        every private model takes, else its provider's listing (another provider: OpenAI's levels); None
        when not known (sent as asked)."""
        if model in self._efforts:
            return self._efforts[model]
        found = self.privacy(model)
        if found.service == privacy.NANOGPT_PRIVATE:
            return None                     # as asked: the sealing client shapes it for the model (shape_body)
        if found.service == privacy.CHUTES:
            return None                     # its thinking is its template's: the lowest switch it off (chutes_body)
        provider = self._provider_of(model)
        if providers_mod.get(provider).own_address:
            return CUSTOM_EFFORTS
        caps = await self.capabilities(provider) or {}
        return (capabilities.lookup(caps, model) or {}).get("efforts")

    async def _effort(self, model: str, tier: str, asked: str) -> str:
        """The effort `model` is sent for `asked` ("": none, a model that takes none)."""
        takes = await self.efforts(model, tier)
        return "" if takes == () else effort_for(asked, takes)

    def _learned(self, model: str, error: BaseException, sent: str | None) -> str | None:
        """When `model` refused the effort it was sent and said which it takes (or that it takes none):
        remember them, and the one to send instead ("": none; None: not that kind of refusal)."""
        if not sent:
            return None
        words = error_words(error)         # the body too: openai 3.38 and later leave it out of str(error)
        takes = efforts_named(words, sent)
        if takes:
            self._efforts[model] = takes
            return effort_for(sent, takes)
        if effort_unsupported(words):
            self._efforts[model] = ()
            return ""
        return None

    def _stream(self, client, model: str, messages, tools, params: dict, rec: dict, where: str = "",
                exact: bool = False, ended: dict | None = None):
        """The model's events. Refused before it answers, it is asked again (twice at most): without the
        reasoning handed back, if `where` (its provider) won't take that field, as from then on; with an
        effort it takes, if it named those it takes (rec["effort"] says which went). With `exact` (a TEE
        model's reply, to be checked), its stream's every byte is hashed as it passes (LLMClient.stream);
        the whole reply, once the stream has ended, goes in `ended`["reply"]."""
        async def events():
            msgs, prm = messages, params
            for attempt in range(3):
                await self._before_send(model)
                sent = prm.get("reasoning_effort")
                started = False
                try:
                    # closed with this stream, at once: a reply stopped here (ReplyWatch) ends its request to the model
                    # then, not once the garbage collector comes to it
                    async with aclosing(client.stream(model, msgs, tools, prm, **({"exact": True} if exact else {}))) \
                            as replying:
                        async for event in replying:
                            started = True
                            if event[0] == "done" and ended is not None:
                                ended["reply"] = event[1]
                            yield event
                    return
                except Exception as e:
                    if started or attempt == 2:
                        raise
                    if "reasoning_content" in error_words(e).lower() and handed_back(msgs):
                        self._no_reasoning_back.add(where)
                        msgs = without_reasoning(msgs)
                        rec["reasoning_back"] = False          # in the log: the provider wouldn't take it
                        continue
                    instead = self._learned(model, e, sent)
                    if instead is None or instead == sent:
                        raise
                    rec.setdefault("effort_asked", sent)
                    rec["effort"] = instead
                    prm = with_effort(prm, instead)
        return events()

    def _images(self, tier: str) -> ImageDescriber:
        """The vision helper for a request of `tier`: what an image shows is part of the request, so
        only a helper no less protected than it describes one (else the model is told it can't see)."""
        if tier not in self._describers:
            vision = self.profile.vision_model
            allowed = bool(vision) and RANK[self.tier(vision)] >= RANK[tier]
            self._describers[tier] = ImageDescriber(self._describe if allowed else None, vision)
        return self._describers[tier]

    async def _describe(self, data_url: str, context: str) -> str:
        """The vision helper: a model that can see describes an image for one that can't. A TEE model's
        description is a reply like any other: read as it came, every byte hashed, and once it is in
        hand, checked against the record its attested enclave signed, as the chat's replies are
        (_check_later): the request log says what that found, and one that fails has the model
        attested again before its next request."""
        model = self.profile.vision_model
        tier = self.tier(model)
        if capabilities.vision(await self.capabilities(self._provider_of(model)) or {}, model) is False:
            # chosen by hand in the settings file, or its provider's list says otherwise now: a model that can't see
            # either has nothing to describe. (One no list speaks of is asked: a provider of your own's says nothing.)
            why = f"{model} can't see images either: choose another for Images in DA Private Coder's settings"
            self._record("vision", model=model, tier=tier, status="refused", error=why, dispatched=False,
                         **self._service_field(model))
            raise ProviderError(why)
        messages = [{"role": "system", "content": VISION_PROMPT},
                    {"role": "user", "content": [
                        {"type": "text", "text": "What the assistant is doing: " + (context.strip() or "(not said)")},
                        {"type": "image_url", "image_url": {"url": data_url}}]}]
        started = time.monotonic()
        nanogpt_tee = self.privacy(model).service == privacy.NANOGPT_TEE
        attested = await self._attest_tee(model) if nanogpt_tee else {}
        # checked against the record its attested key signs, as the attestation just made has it
        check = self._reply_check(model) if nanogpt_tee else None
        client = await self._chat_client(model, tier)
        effort = await self._effort(model, tier, VISION_EFFORT)
        # what was attested goes with it (the window says "TEE gateway" for RedPill's gateway)
        rec = {"model": model, "tier": tier, **self._service_field(model), **({"attested": attested["attested"]} if attested.get("attested") else {})}
        # a TEE model's reply is read as a stream, every byte hashed (LLMClient.complete, exact): the record
        # names the hash of a stream's bytes, and NanoGPT's records of replies not streamed can't be compared
        exact = {"exact": True} if check is not None else {}
        if check is not None:
            rec.update(ref=secrets.token_hex(6), reply="checking")    # its check comes later, as the chat's
        ended: dict = {}
        turn = self._turn(model, gone=_disconnected.get())
        handed: list = []

        async def asked(params: dict) -> str:
            nonlocal started
            while True:
                await self._take(turn, model)
                started = time.monotonic()
                try:
                    await self._before_send(model)
                    token, noting = _permission.set(lambda: self._before_send(model)), _handed.set(handed)
                    try:
                        text = await client.complete(model, messages, params=params, **exact)
                    finally:
                        _permission.reset(token)
                        _handed.reset(noting)
                    break
                except Exception as e:
                    refused = rate_refused(e)
                    if turn is None or refused is None or not turn.again(*refused):
                        raise
                finally:
                    if turn is not None:
                        turn.let_go()
            if check is not None:
                ended["reply"] = getattr(client, "last_reply", None)     # read at once: the client is shared
            return text
        try:
            try:
                text = await asked(with_effort({}, effort))
            except Exception as e:
                instead = self._learned(model, e, effort)
                if instead is None or instead == effort:
                    raise
                text = await asked(with_effort({}, instead))
        except Exception as e:
            self._record("vision", model=model, tier=tier, status=502, error=self._unkeyed(shown_error(e))[:300],
                         dispatched=bool(handed), **self._service_field(model))
            raise
        usage = getattr(client, "last_usage", None)
        sealed = self.privacy(model).sealed
        self._record("vision", **as_sent(rec, ended), **waited_field(turn), sealed=sealed, **(sealing_of(client) if sealed else {}),
                     status=200, seconds=round(time.monotonic() - started, 2),
                     **({"usage": await self._priced(model, openai_usage(usage), tier)} if usage else {}))
        self._check_later(model, check, ended, rec)
        return text.strip()

    async def _private_ids(self) -> list[str]:
        """NanoGPT's public list of Private Mode models, kept with the enclave's attestation ([]: unread)."""
        async def read() -> list[str]:
            try:
                return await self._list_private()
            except Exception:  # noqa: BLE001 - read again next time
                return []
        return await self.enclave.private_ids(read) if self.enclave is not None else []

    async def warm_up(self) -> None:
        """Attest the enclaves and read the model lists before the first request needs them (not while
        nothing may be sent: DA Private Coder is closed, say)."""
        if self.gated():
            return
        if self.enclave is not None and any(is_private_mode(m) for m in self.profile.models):
            await self._private_ids()
            try:
                await self.enclave.current()
            except Exception as e:  # noqa: BLE001 - the first request attests again, and says why it can't
                self._record("attested", error=self._unkeyed(str(e))[:300])
        if self.privacy(self.profile.model).service == privacy.NANOGPT_TEE:
            try:
                await self._attest_tee(self.profile.model)
            except Refused:
                pass                                    # the first request attests again, and says why it can't
        if self.service == "tinfoil":
            try:
                await self._tinfoil().enclave.current()     # keyless: its V3 document, checked here
            except Exception as e:  # noqa: BLE001 - the first request attests again, and says why it can't
                if not self.spec.signs_in:  # PlanEnclave reports every attempted check, including later failures
                    self._record("attested", **self._router_route(), error=self._unkeyed(str(e))[:300])
        for provider in self._caps_loaders:
            await self.capabilities(provider)

    # ------------------------------------------------------------------ the endpoint

    def app(self):
        from starlette.applications import Starlette
        from starlette.requests import Request
        from starlette.routing import Route

        async def handle(request: Request):
            path = request.url.path
            supplied = request.headers.get("authorization", "").removeprefix("Bearer ").strip() \
                or request.headers.get("x-api-key", "").strip()
            if not secrets.compare_digest(supplied.encode(), self.token.encode()):
                return self._error(Refused(401, "This session's token doesn't match: only the Claude Code that "
                                                "DA Private Coder started can use this proxy.", "authentication_error"))
            if (request.method, path) == PROBE:
                from starlette.responses import Response
                return Response(status_code=200)
            if (request.method, path) not in MODEL_PATHS:
                return self._error(Refused(404, f"DA Private Coder passes on Claude Code's messages, not {request.method} {path}.",
                                           "not_found_error"))
            if path == "/v1/models":
                from starlette.responses import JSONResponse
                return JSONResponse(await self.model_list())
            body = await request.body()
            try:
                data = loads(body)          # nested past 200 levels is refused as no JSON (secure_http.loads)
            except ValueError:
                return self._error(Refused(400, "The request body isn't JSON.", "invalid_request_error"))
            if not isinstance(data, dict):
                return self._error(Refused(400, "The request body isn't a JSON object.", "invalid_request_error"))
            asked = str(data.get("model") or "")
            try:
                why = self.gated()
                if why:
                    raise Refused(403, why)
                model = self.choose(asked)
                tier = self.tier(model)
                # its turn among the session's requests (limits.py), kept until its reply has gone to Claude Code. A
                # count of tokens takes none: most are made here, and Anthropic's own has limits apart
                turn = self._turn(model, is_auto_mode_check(data), request.is_disconnected) if path == "/v1/messages" else None
                caller = _disconnected.set(request.is_disconnected)
                permission = _permission.set(lambda: self._before_send(model))
                try:
                    if tier == "standard" and (self.spec.api == "anthropic" or (is_claude(model) and self.spec.claude)
                                               or self._messages_any(model)):
                        response = await self._forward(request, path, data, model, asked, body, turn)
                    else:
                        response = await self._translated(path, data, model, asked, len(body), tier, turn)
                except BaseException:
                    if turn is not None:
                        turn.let_go()
                    raise
                finally:
                    _permission.reset(permission)
                    _disconnected.reset(caller)
                return letting_go(response, turn)
            except Refused as e:
                if not e.logged:              # refused here, before anything was sent: a line of its own
                    self._record("request", path=path, model=asked, status=e.status, error=str(e))
                return self._error(e, self._unkeyed(str(e)))

        return Starlette(routes=[Route("/{path:path}", handle, methods=["GET", "POST", "HEAD"])])

    @staticmethod
    def _error(e: Refused, said: str = ""):
        from starlette.responses import JSONResponse
        # an address in it never with its password (an error from the network can quote one)
        return JSONResponse({"type": "error", "error": {"type": e.kind, "message": scrubbed(said or str(e))}},
                            status_code=e.status,
                            headers={} if e.retry else {"x-should-retry": "false"})

    async def model_list(self) -> dict:
        """The models of this session's profile, as Anthropic lists them (Claude Code's /model picker);
        a private profile adds every model NanoGPT's Private Mode offers now (its public list), and a
        TEE one every TEE model that takes tools."""
        ids = list(self.profile.models)
        listed: list[str] = []
        try:
            if self.gated():
                pass                          # nothing fetched: the profile's own models only
            elif self.service in ("tinfoil", "chutes"):
                # Tinfoil's models, or Chutes' (a TEE profile: its -TEE ones), that take tools
                caps = await asyncio.wait_for(self.capabilities(self.provider), MODEL_LIST_SECONDS) or {}
                listed = sorted(m for m, c in caps.items() if c.get("tools")
                                and RANK[self.tier(m)] >= RANK[self.profile.kind])
            elif self.profile.private and self.enclave is not None:
                listed = await asyncio.wait_for(self._private_ids(), MODEL_LIST_SECONDS)
            elif self.profile.kind == "tee":
                caps = await asyncio.wait_for(self.capabilities("nanogpt"), MODEL_LIST_SECONDS) or {}
                listed = sorted(m for m, c in caps.items() if is_tee(m) and c.get("tools"))
        except asyncio.TimeoutError:
            listed = []                       # the profile's own models are listed all the same
        ids += [m for m in listed if m not in ids]
        data = [{"type": "model", "id": m, "display_name": m, "created_at": "2026-01-01T00:00:00Z"} for m in ids]
        return {"data": data, "has_more": False, "first_id": ids[0] if ids else None, "last_id": ids[-1] if ids else None}

    async def _translated(self, path: str, data: dict, model: str, asked: str, size: int, tier: str,
                          turn: limits_mod.Turn | None = None):
        """A request for a model other than Claude: Anthropic in, chat completions out (sealed to the
        enclave for a private model; to an attested enclave through NanoGPT for a TEE one; to the
        provider for any other), Anthropic back."""
        from starlette.responses import JSONResponse, StreamingResponse

        if path == "/v1/messages/count_tokens":
            return JSONResponse({"input_tokens": estimate_tokens(data)})
        # raises Refused: nothing goes to a TEE model unattested
        nanogpt_tee = self.privacy(model).service == privacy.NANOGPT_TEE
        attested = await self._attest_tee(model) if nanogpt_tee else {}
        # a TEE model's reply is checked against the record its attested key signs, once it has gone on
        check = self._reply_check(model) if nanogpt_tee else None
        client = await self._chat_client(model, tier)      # raises Refused: no key, not NanoGPT
        started = time.monotonic()
        # raises Refused (asked again) when it isn't known whether the model sees: never guessed
        native = await self.sees(model, tier) if has_images(data) else False
        try:
            messages, tools, params = await to_openai(data, self._images(tier), native=native)
        except Refused:
            raise
        except Exception as e:  # noqa: BLE001 - a request that isn't the Messages API's, said in words
            # never the vision helper's failure: that is a note in the request (ImageDescriber.text_for). Until Nov
            # 2026 it was told as the helper's all the same, by its name, in Python's words and as a failing server's
            # (502): "Couldn't prepare the request for glm: : 'str' object has no attribute 'get'"
            raise Refused(400, not_messages(model), "invalid_request_error") from e
        checking = is_auto_mode_check(data)
        wanted = effort_of(data, self.profile.check_effort if checking else self.profile.reasoning)
        if chose_no_thinking(data) and self.privacy(model).service == privacy.NANOGPT_PRIVATE:
            # the user's thinking off: none, which the sealing client's shaping takes for each family (GLM and Kimi,
            # which always reason, as low; DeepSeek and Gemma not reasoning). Until Dec 2026 it ran at the session's
            # effort all the same, its reasoning only hidden
            wanted = "none"
        effort = await self._effort(model, tier, wanted)
        params = with_effort(params, effort)
        route = self.profile.routes.get(model) if tier == "standard" else None
        params.update(routes.body(self.provider, route))      # which of the provider's hosts runs it, if chosen
        estimate = estimate_tokens(data)
        # the model's reasoning is shown as Claude Code shows Claude's, unless its thinking is off (until Dec 2026 only a
        # {"type": "disabled"} hid it, which Claude Code 2.1.331 no longer sends: it leaves `thinking` out)
        show = not thinking_off(data)
        rec = {"path": path, "model": model, "asked_for": asked if asked and asked.strip().lower() != model.lower() else "",
               "sealed": self.privacy(model).sealed, "tier": tier, "provider": self._provider_of(model),
               **self._service_field(model), "sees": native,
               "effort": effort, **({"effort_asked": wanted} if wanted != effort else {}), "bytes_out": size,
               **({"check": True} if checking else {}),
               **({"route": routes.describe(self.provider, route)} if route else {}),
               # what was attested, for the window to say (RedPill's gateway is not the machine that runs the model)
               **({"attested": attested["attested"]} if attested.get("attested") else {})}
        if check is not None:
            # its reply's check comes later, as a line of its own naming this one (the window marks the request)
            rec.update(ref=secrets.token_hex(6), reply="checking")
        ended: dict = {}                                    # the provider's whole reply, once its stream has ended
        handed: list = []

        async def done(stats: dict, status: int, **extra) -> None:
            usage = stats.get("usage")
            if status != 200 and not handed and not usage:      # failed here first: Usage doesn't call it sent
                rec.update(dispatched=False, sealed=False)
            self._record("request", **as_sent(rec, ended), **waited_field(turn), **(sealing_of(client) if rec["sealed"] else {}),
                         status=status, seconds=round(time.monotonic() - started, 2), **extra,
                         **({"usage": await self._priced(model, openai_usage(usage), tier)} if usage else {}))

        where = f"{tier}:{self._provider_of(model)}"
        while True:
            await self._take(turn, model)                   # raises Refused: nothing was sent
            started = time.monotonic()
            try:
                # the provider's answer first: a request it refuses (no credit, its key, too long) is told by status
                if where in self._no_reasoning_back and handed_back(messages):
                    messages = without_reasoning(messages)
                    rec["reasoning_back"] = False
                noting = _handed.set(handed)
                try:
                    events = await answered(self._stream(client, model, messages, tools, params, rec, where,
                                                         exact=check is not None, ended=ended))
                finally:
                    _handed.reset(noting)
                break
            except Refused:
                raise
            except Exception as e:  # noqa: BLE001
                refused = rate_refused(e)
                if turn is not None and refused is not None and turn.again(*refused):
                    continue
                refusal = upstream_refusal(model, e, self._provider_of(model))
                await done({}, refusal.status, error=self._unkeyed(str(e))[:300])
                refusal.logged = True
                raise refusal from e

        if not data.get("stream"):
            stats: dict = {}
            try:
                watch = ReplyWatch(self._reply_gate or self._gate, model)
                reply = await message(watch.events(events), model, estimate, stats=stats, thinking=show)
            except Exception as e:  # noqa: BLE001
                refusal = Refused(403 if not e.retry else 502, str(e), "permission_error" if not e.retry else "api_error",
                                  retry=e.retry) if isinstance(e, ReplyStopped) \
                    else upstream_refusal(model, e, self._provider_of(model), answering=True)
                await done(stats, refusal.status, error=self._unkeyed(str(e))[:300])
                refusal.logged = True
                raise refusal from e
            await done(stats, 200)
            self._check_later(model, check, ended, rec)
            return JSONResponse(reply)

        async def body():
            stats: dict = {}
            n = 0
            watch = ReplyWatch(self._reply_gate or self._gate, model)
            try:
                # sse pings every few seconds while the model is quiet, so it is looked at then too
                async with aclosing(sse(events, model, estimate, stats=stats, thinking=show)) as chunks:
                    async for chunk in chunks:
                        why = watch.why()
                        if why:
                            stats["error"] = why
                            yield stream_stopped(why, watch.retry)
                            break
                        n += len(chunk)
                        yield self._unkeyed(chunk.decode()).encode() if stats.get("error") else chunk
            finally:
                await done(stats, 502 if stats.get("error") else 200, bytes_in=n,
                           **({"error": stats["error"][:300]} if stats.get("error") else {}))
                self._check_later(model, check, ended, rec)
        return StreamingResponse(body(), media_type="text/event-stream")

    def _messages_any(self, model: str) -> bool:
        """Whether a standard request for `model` goes to the provider's Anthropic endpoint though it isn't Claude's:
        the provider's endpoint takes any of its models (providers.Provider.messages_any: NanoGPT's)."""
        return self.spec.messages_any

    async def _forward(self, request, path: str, data: dict, model: str, asked: str, body: bytes,
                       turn: limits_mod.Turn | None = None):
        """A request for a Claude model in a standard session, any request to a provider that speaks Anthropic's API,
        or a standard one to a provider whose Anthropic endpoint takes all its models (_messages_any): to the
        provider's Anthropic endpoint, as Claude Code wrote it, with the provider's key in the header the provider
        takes it in (providers.auth_headers). For a model that isn't Claude, what the translation would give it too
        (for_messages: images described for one that can't see, the marker's note) and the effort it takes."""
        from starlette.responses import Response, StreamingResponse

        base = self.spec.anthropic_url(self.provider_url)
        # never in the clear to an address that takes only sealed requests, nor a model only its own client sends
        refusal = privacy.plain_refusal(base, f"the request for {model}", model=model,
                                        way_out="Choose another model with /model.")
        if refusal:
            raise Refused(403, refusal)
        key = await self._key_for(self.provider, at=base)
        # Claude Code's metadata is this computer's device id and the session's: the provider knows the
        # account by its key, and needs neither
        # the thinking blocks of DA Private Coder's (another model's reasoning) aren't Claude's: Anthropic's
        # API refuses a signature it didn't make, so they go no further
        ours = drop_our_thinking(data)
        extra: dict = {}
        other = path == "/v1/messages" and self.spec.api != "anthropic" and not is_claude(model)
        if other:
            # images described for a model that can't see (raises Refused when it isn't known whether it does), and the
            # effort as the translation gives it: Claude Code's, or the profile's (an auto mode check: its check_effort),
            # at the nearest level the model takes
            native = await self.sees(model, "standard") if has_images(data) else False
            data = await for_messages(data, self._images("standard"), native=native)
            checking = is_auto_mode_check(data)
            wanted = effort_of(data, self.profile.check_effort if checking else self.profile.reasoning)
            effort = await self._effort(model, "standard", wanted)
            config = {k: v for k, v in (data.get("output_config") or {}).items() if k != "effort"} \
                if isinstance(data.get("output_config"), dict) else {}
            if effort:
                config["effort"] = effort
            if config:
                data["output_config"] = config
            else:
                data.pop("output_config", None)
            # Claude Code's thinking setting is Claude's: NanoGPT runs a model given one as its ":thinking" variant,
            # which reasons at length whatever the effort (measured Nov 2026: GLM-5.3 asked for low gave seven replies
            # of 16K tokens or more in 123, two cut off at 32K, where the translation, which never passes it on, gave
            # none in 128). The effort says how much the model reasons, as in the translation; it still shows it
            data.pop("thinking", None)
            # the host chosen for it (in the window, beside the model), as on chat completions: NanoGPT's Anthropic endpoint takes
            # the same field (measured: a request pinned to a host was billed, not covered by the subscription)
            route = self.profile.routes.get(model)
            data.update(routes.body(self.provider, route))
            extra = {"sees": native, "effort": effort, **({"effort_asked": wanted} if wanted != effort else {}),
                     **({"check": True} if checking else {}),
                     **({"route": routes.describe(self.provider, route)} if route else {})}
        if other or data.get("model") != model or "metadata" in data or ours:
            data["model"] = model
            data.pop("metadata", None)
            body = json.dumps(data).encode()
        headers = {k: v for k, v in request.headers.items() if k.lower() in PASS_HEADERS}
        headers.update(providers_mod.auth_headers(self.provider, key, base))     # Chutes' proxy: a bearer token
        url = upstream_url(base, path, request.url.query)
        client = self._client(url)
        rec = {"path": path, "model": model, "asked_for": asked if asked and asked != model else "", "sealed": False,
               "tier": "standard", "provider": self.provider, "bytes_out": len(body), **extra}
        name = NAMES[self.provider]
        while True:
            await self._take(turn, model)                   # raises Refused: nothing was sent
            started = time.monotonic()
            try:
                await self._before_send(model)
                resp = await client.send(client.build_request(request.method, url, content=body, headers=headers), stream=True)
            except httpx.HTTPError as e:
                refusal = Refused(502, f"Could not reach {name}: {e}", "api_error", retry=True)
                if not _never_left(e):
                    # it broke off after the request had gone, or some of it: logged as sent, which it was not until Dec 2026
                    self._record("request", **rec, **waited_field(turn), status=502, error=self._unkeyed(str(refusal))[:300],
                                 seconds=round(time.monotonic() - started, 2))
                    refusal.logged = True
                raise refusal from e
            raw = self._unkeyed((await resp.aread()).decode(errors="replace")).encode()[:8000] if resp.status_code >= 400 else b""
            if resp.status_code == 429 and turn is not None and turn.again(raw.decode(errors="replace"), resp.headers.get("retry-after")):
                await resp.aclose()
                continue
            break
        rec.update(waited_field(turn))
        if resp.is_redirect:
            # never followed: the key would go wherever it points
            where = shown(resp.headers.get("location", ""))[:200]
            await resp.aclose()
            raise Refused(502, f"{name} redirected the request to {where}; refusing to follow.", "api_error")
        out_headers = {k: v for k, v in resp.headers.items() if k.lower() in RETURN_HEADERS}
        if resp.status_code >= 400:
            # the provider's own explanation (wrong key, unknown model, no credit), for the log and Claude Code
            await resp.aclose()
            self._record("request", **rec, status=resp.status_code, error=_error_text(raw),
                         seconds=round(time.monotonic() - started, 2))
            return Response(raw, status_code=resp.status_code, headers=out_headers)

        async def stream():
            n = 0
            usage = UsageReader()
            whole = b"" if "json" in resp.headers.get("content-type", "") else None
            broken = ""
            watch = ReplyWatch(self._reply_gate or self._gate, model)
            try:
                try:
                    async for chunk in resp.aiter_bytes():     # decoded here: Claude Code gets plain bytes
                        why = watch.why()
                        if why:
                            broken = why
                            if "event-stream" in resp.headers.get("content-type", ""):
                                yield stream_stopped(why, watch.retry)
                            break
                        n += len(chunk)
                        if whole is None:
                            usage.feed(chunk)
                        elif len(whole) < 8 << 20:
                            whole += chunk
                        yield chunk
                except (httpx.HTTPError, ProviderError) as e:
                    # the provider's reply broke off (a reset, a timeout): until Nov 2026 its error went up through the
                    # server, a traceback in its error output, Claude Code's connection dropped without its end, and the
                    # request logged as answered
                    broken = broke_off(name, e)
                    if "event-stream" in resp.headers.get("content-type", ""):
                        yield stream_error(broken)
            finally:
                await resp.aclose()
                if whole and not broken:
                    try:
                        usage.usage = anthropic_usage(loads(whole).get("usage"))
                    except (ValueError, AttributeError):
                        pass
                self._record("request", **rec, status=502 if broken else resp.status_code, bytes_in=n,
                             seconds=round(time.monotonic() - started, 2), **({"error": broken[:300]} if broken else {}),
                             **({"usage": await self._priced(model, usage.usage, "standard")} if usage.usage else {}))
        return StreamingResponse(stream(), status_code=resp.status_code, headers=out_headers)


# ---------------------------------------------------------------------- running it

def _seen(task: asyncio.Task) -> None:
    """A task let go of: whatever it ends with is read, never "exception was never retrieved"."""
    if not task.cancelled():
        task.exception()


def answered_as_it_stops(app, closing: asyncio.Event):
    """The proxy's ASGI `app`, with each request still under way once its server begins to stop (`closing`, set by
    serve's Server as its shutdown starts) ended there: its work cancelled (a reply stopped ends its request to the
    model) and given CLOSING_SECONDS to end; one not yet answered is answered 503 (STOPPING), a reply on its way to
    Claude Code ends with STOPPING as an error event, and nothing is left for uvicorn to cancel after its graceful 3 s,
    with the CancelledError's traceback in the session's error output (as the window's server did, until Dec 2026).
    A request that ends by itself ends as it would without this."""
    async def asgi(scope, receive, send) -> None:
        if scope["type"] != "http":
            await app(scope, receive, send)
            return
        sent = {"started": False, "ended": False, "stream": False}

        async def passing(message) -> None:
            if message["type"] == "http.response.start":
                sent["started"] = True
                sent["stream"] = any(name.lower() == b"content-type" and b"event-stream" in value.lower()
                                     for name, value in message.get("headers") or [])
            elif message["type"] == "http.response.body" and not message.get("more_body", False):
                sent["ended"] = True
            await send(message)

        if closing.is_set():
            # begun to stop already: nothing is begun, and the request is answered so (review, Dec 2026: scheduled
            # first, a quick one could be answered 200 after the stop)
            await Proxy._error(Refused(503, STOPPING, "api_error"))(scope, receive, send)
            return
        work = asyncio.ensure_future(app(scope, receive, passing))
        stopping = asyncio.ensure_future(closing.wait())
        cut = False
        try:
            await asyncio.wait({work, stopping}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            stopping.cancel()
            if not work.done():
                cut = True
                work.cancel()
                await asyncio.wait({work}, timeout=CLOSING_SECONDS)
                work.add_done_callback(_seen)
        if not cut:
            work.result()
            return
        try:
            if not sent["started"]:
                await Proxy._error(Refused(503, STOPPING, "api_error"))(scope, receive, send)
            elif not sent["ended"]:
                await send({"type": "http.response.body", "more_body": False,
                            "body": stream_stopped(STOPPING, False) if sent["stream"] else b""})
        except Exception:  # noqa: BLE001 - Claude Code gone already: there is no one to tell
            pass
    return asgi

def listen(port: int = 0) -> socket.socket:
    """A listening socket on 127.0.0.1 (port 0: any free one)."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind(("127.0.0.1", port))
        sock.listen(128)
        sock.setblocking(False)
    except OSError:
        sock.close()
        raise
    return sock


async def serve(proxy: Proxy, sock: socket.socket, ready: Callable[[int], None] | None = None,
                parent: int | None = None) -> None:
    """Serve until stopped (SIGTERM, SIGINT) or, given `parent`, until that process is gone."""
    import uvicorn

    closing = asyncio.Event()

    class Server(uvicorn.Server):
        """uvicorn's, which says it is stopping (`closing`) before it waits for the requests still under way: each is
        ended then (answered_as_it_stops), and none is left for it to cancel."""

        async def shutdown(self, sockets=None) -> None:
            closing.set()
            await super().shutdown(sockets)

    # its parts named, not whatever happens to import (a system's older websockets broke "auto")
    config = uvicorn.Config(answered_as_it_stops(proxy.app(), closing), log_level="warning", lifespan="off",
                            access_log=False, timeout_keep_alive=75, timeout_graceful_shutdown=3, http="h11", ws="none",
                            loop="asyncio")
    server = Server(config)
    task = asyncio.create_task(server.serve(sockets=[sock]))
    began = time.monotonic()
    while not server.started:
        if task.done():
            task.result()                       # it failed to start: say why
            return
        if time.monotonic() - began > START_SECONDS:
            server.should_exit = True
            task.cancel()
            raise TimeoutError(f"DA Private Coder's proxy didn't start within {START_SECONDS} seconds.")
        await asyncio.sleep(0.01)
    if ready is not None:
        ready(sock.getsockname()[1])
    warm = asyncio.create_task(proxy.warm_up())

    async def watch_parent() -> None:
        while parent is not None and not server.should_exit:
            if os.getppid() != parent:
                server.should_exit = True       # Claude Code is gone: so is its proxy
            await asyncio.sleep(2)

    watcher = asyncio.create_task(watch_parent())
    try:
        await task
    finally:
        watcher.cancel()
        warm.cancel()
        await proxy.aclose()
