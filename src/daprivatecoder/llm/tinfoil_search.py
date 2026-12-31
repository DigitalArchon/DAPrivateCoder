"""Web search on Tinfoil's own search server, each query sealed to its attested enclave.

Tinfoil runs an MCP server (`https://websearch.tinfoil.sh/mcp`, its code tinfoilsh/confidential-websearch) in an
enclave of its own, beside the router its models are behind. This asks it for its one tool `search`, the way
llm/tinfoil_direct.py asks the router for a reply, with that module's own pieces:

- **Attested first** (`v3_verify`): the server's V3 document, fetched for a fresh nonce from the host the query goes to,
  verified on this computer and pinned to the search server's repository (`REPO`), not the router's. Kept as long as an
  attestation of the router's is (private_mode.Enclave).
- **Sealed** by EHBP to the key that attestation names, post-quantum where offered, over TLS pinned to the attested key
  (`TlsPin`). A key or a certificate that isn't the attested one sends nothing.
- A reply counts only sealed by the enclave.

Who reads a query: the enclave, and Exa, the search company it asks, which gets the words of the query from the
enclave's address, with the enclave's own key: not who asked. By Tinfoil's documentation Exa keeps nothing (zero data
retention). Tinfoil sees the account, the time, sizes and cost. So a search is more private here than through NanoGPT,
which reads the query and knows the account, but it is not between you and an enclave alone, as a private model's request
is: search.py says so to the model, and refuses the same queries (identity.py) as for any other provider.

Both of the server's filters are asked for by name, whatever its defaults: the one that takes personal details out of a
query before Exa gets it, and the one that withholds results holding instructions to the model.

It needs a Tinfoil API key: a Pro or Ultra plan's sign-in isn't one. Each search is billed when it reaches the server,
whether or not it finds anything (its reporter counts the call before it runs it), at `PRICE`; a reply doesn't say what it
cost, so what is logged is this estimate."""

from __future__ import annotations

import asyncio
from functools import partial
from typing import Callable
from urllib.parse import urlsplit

import httpx

from .. import netpolicy as netguard
from ..providers import TINFOIL_SEARCH_URL
from . import tinfoil_v3
from .client import read_lines
from .private_mode import Enclave, PrivateModeError, Verified, _reading, environment_proxy, sealing_transport
from .secure_http import ProviderError, loads
from .tinfoil_direct import NOT_PINNED, TlsPin, TlsPinMismatch, origin_of, v3_verify
from .websearch import NEVER_WRITTEN, UNREADABLE, MaySend, NotAllowed, SearchError, ask_leave, asking, broken, normalize

HOST = urlsplit(TINFOIL_SEARCH_URL).hostname or ""
REPO = "tinfoilsh/confidential-websearch"
# USD a search, as Tinfoil's public list of models has it ("websearch", its request price; Dec 31 2026), and what its
# filter for personal details adds ("pii-filter")
PRICE = 0.05 + 0.0002
ATTEST_SECONDS = 60                 # the server attested (about 2 s), or the search is given up
SECONDS = 60                        # and the search itself (a second or two)
MAX_REPLY_CHARS = 4 * 1024 * 1024
RESULTS = 8
ANSWER_CHARS, LINK_CHARS = 2000, 300        # of each result: extracts to answer from, or a line to choose a page by
# Every failure in these words, or ones like them below: never the server's own (websearch.py says why)
_REFUSED = {401: "it refused your Tinfoil API key", 402: "your Tinfoil account has no API credit left",
            403: "it refused your Tinfoil API key", 429: "it takes no more searches just now"}
_CODES = {-32600: "it didn't take the request as asked", -32601: "it no longer has a search to ask for",
          -32602: "it didn't take the search as asked", -32603: "something failed inside it"}
_TOOL_CODES = {
    "pii_check_unavailable": "its filter for personal details isn't answering, so it didn't pass the query on",
    "injection_check_unavailable": "its filter for harmful results isn't answering, so it withheld them"}


def _unsent(message: str) -> SearchError:
    error = SearchError(message)
    error.sent = False
    return error


class _Leave(httpx.AsyncBaseTransport):
    """`inner`, with `may_send` asked before each request is handed to it, and again once its connection is made
    (websearch.asking), so that a search never goes once the session may send nothing: what comes before it, a server
    verified and a key read, can take a minute."""

    def __init__(self, inner: httpx.AsyncBaseTransport, may_send: MaySend | None):
        self._inner = inner
        self._may_send = may_send

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        ask_leave(self._may_send)
        request.extensions = {**request.extensions, "trace": asking(self._may_send, request.extensions.get("trace"))}
        return await self._inner.handle_async_request(request)

    async def aclose(self) -> None:
        await self._inner.aclose()


class TinfoilSearch:
    """Tinfoil's search server, for one session: its attestation kept between searches."""

    def __init__(self, *, enclave: Enclave | None = None,
                 transport_factory: Callable[[str, str | None], httpx.AsyncBaseTransport] = sealing_transport):
        self.enclave = enclave or Enclave(origin_of(TINFOIL_SEARCH_URL), verifier=partial(
            v3_verify, HOST, verify=partial(tinfoil_v3.verify, repo=REPO)))
        self._transport_factory = transport_factory

    async def _attested(self) -> Verified:
        try:
            verified = await asyncio.wait_for(self.enclave.current(), ATTEST_SECONDS)
        except asyncio.TimeoutError:
            raise _unsent(f"Tinfoil's search server wasn't verified within {ATTEST_SECONDS} seconds, so nothing was "
                          "sent") from None
        except PrivateModeError as e:
            raise _unsent(f"Tinfoil's search server couldn't be verified, so nothing was sent to it: {e}") from e
        if not verified.tls_public_key:
            raise _unsent(NOT_PINNED)
        return verified

    async def search(self, api_key: str, query: str, *, links: bool = False, sites: list[str] | None = None,
                     after: str = "", may_send: MaySend | None = None) -> dict:
        """As websearch.web_search answers, with `sealing` (the suite it was sealed with) and `note` (what the server's
        filters did, "" for nothing). SearchError otherwise: its `sent` False where nothing left, its `cost` what it
        cost all the same. `may_send` is asked each time the query is about to go, the second time too."""
        try:
            netguard.check_key(api_key, HOST)
        except ValueError as e:
            raise _unsent(str(e)) from None
        arguments: dict = {"query": query, "max_results": RESULTS, "content_mode": "highlights",
                           "max_content_chars": LINK_CHARS if links else ANSWER_CHARS}
        if sites:
            arguments["allowed_domains"] = sites
        else:
            arguments["excluded_domains"] = list(UNREADABLE)
        if after:
            arguments["start_published_date"] = after
        asked = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "search", "arguments": arguments}}
        from ehbp import KeyConfigMismatchError
        for attempt in (0, 1):
            try:
                return await self._once(api_key, asked, may_send)
            except KeyConfigMismatchError as e:
                # its key has changed since (a new release): it couldn't read the query. Attested again, asked once more
                if attempt:
                    raise SearchError("Tinfoil's search server refused the key it had just been verified with, twice") from e
            except SearchError as e:
                if not attempt or e.sent:
                    raise
                # the first did leave, sealed to the key the server had before
                why = "this session may send nothing now" if isinstance(e, NotAllowed) else str(e)
                raise SearchError("Tinfoil's search server couldn't read the query, its key having just changed, and it "
                                  f"wasn't sent again: {why}") from e
        raise AssertionError("unreachable")

    async def _once(self, api_key: str, asked: dict, may_send: MaySend | None) -> dict:
        """One request to the server, attested first where it isn't: what search() returns, or its SearchError;
        KeyConfigMismatchError for one the server had another key by then to open with."""
        from ehbp import EHBPError, KeyConfigMismatchError
        verified = await self._attested()
        try:
            result = await asyncio.wait_for(self._ask(api_key, asked, verified, may_send), SECONDS)
            return {**_found(result), "sealing": verified.sealing}
        except asyncio.TimeoutError:
            raise SearchError(f"Tinfoil's search server didn't answer within {SECONDS} seconds") from None
        except KeyConfigMismatchError:
            self.enclave.invalidate(verified)
            raise
        except TlsPinMismatch as e:
            self.enclave.invalidate(verified)
            raise _unsent("the server that answered isn't the verified one (its TLS key is another), so nothing was "
                          "sent") from e
        except EHBPError as e:
            raise SearchError(f"the encrypted answer couldn't be opened ({type(e).__name__})") from e
        except NEVER_WRITTEN as e:
            raise _unsent(f"could not reach Tinfoil's search server: {broken(e)}") from e
        except (httpx.HTTPError, ProviderError) as e:
            raise SearchError(f"Tinfoil's search server was asked, but {broken(e)}") from e

    async def _ask(self, api_key: str, asked: dict, verified: Verified, may_send: MaySend | None) -> dict:
        """The tool's result, as the server answers one request (streamable HTTP: an event stream, or JSON)."""
        from ehbp.protocol import RESPONSE_NONCE_HEADER
        headers = {"Authorization": f"Bearer {api_key}", "Accept": "application/json, text/event-stream",
                   "X-Tinfoil-Tool-PII-Check": "true", "X-Tinfoil-Tool-Injection-Check": "true"}
        # a pin for this request alone, on a connection of its own, as the router's (TinfoilDirectClient._one_request)
        pin = TlsPin(HOST, verified.tls_public_key)
        route = environment_proxy(TINFOIL_SEARCH_URL)
        async with httpx.AsyncClient(transport=_Leave(self._transport_factory(verified.hpke_public_key, route), may_send),
                                     **_reading(timeout=SECONDS, follow_redirects=False)) as client:
            async with client.stream("POST", TINFOIL_SEARCH_URL, json=asked, headers=headers,
                                     extensions={"trace": pin}) as resp:
                if resp.status_code >= 400:
                    why = _REFUSED.get(resp.status_code, "it couldn't answer")
                    raise SearchError(f"Tinfoil's search server didn't search: {why} (HTTP {resp.status_code})",
                                      status=resp.status_code)
                if not 200 <= resp.status_code < 300 or RESPONSE_NONCE_HEADER not in resp.headers:
                    raise SearchError(f"the answer wasn't sealed by the verified server (HTTP {resp.status_code}), so it "
                                      "isn't used", status=resp.status_code)
                return await _result_in(resp)


async def _result_in(resp: httpx.Response) -> dict:
    """The JSON-RPC result in `resp`, read no further than it, nor past MAX_REPLY_CHARS."""
    streamed = "text/event-stream" in resp.headers.get("content-type", "").lower()
    whole: list[str] = []
    got = 0
    async for line in read_lines(resp.aiter_bytes(), url=TINFOIL_SEARCH_URL):
        got += len(line) + 1
        if got > MAX_REPLY_CHARS:
            raise _billed("the answer was longer than a search's is, so it wasn't read")
        if not streamed:
            whole.append(line)
        elif line.startswith("data:") and (answer := _answer(line[5:])) is not None:
            return answer
    if (answer := _answer("\n".join(whole))) is not None:
        return answer
    raise _billed("Tinfoil's search server's answer ended before it was complete")


def _answer(text: str) -> dict | None:
    """The result one message carries (None: it carries none); SearchError for one that says it failed."""
    try:
        message = loads(text)
    except ValueError:
        return None
    if not isinstance(message, dict) or message.get("id") != 1:
        return None                                   # a notification on the way
    error = message.get("error")
    if isinstance(error, dict):
        code = error.get("code")
        raise _billed("Tinfoil's search server refused the search: "
                      + _CODES.get(code if isinstance(code, int) else 0, "it couldn't answer"))
    return message["result"] if isinstance(message.get("result"), dict) else None


def _billed(message: str) -> SearchError:
    error = SearchError(message)
    error.cost = PRICE
    return error


def _found(result: dict) -> dict:
    """The search's results in websearch.web_search's shape, from the tool's result."""
    data = result.get("structuredContent")
    data = data if isinstance(data, dict) else {}
    if result.get("isError"):
        raise _billed("Tinfoil's search failed: " + _TOOL_CODES.get(
            str(data.get("error_code")), "it couldn't search (Exa, which it asks, may not have answered)"))
    results = data.get("results", False)              # null when it found none
    if results is not None and not isinstance(results, list):
        raise _billed("Tinfoil's search server answered with no list of results")
    notes = []
    if data.get("pii_masked") is True:
        notes.append("Tinfoil took what looked like personal details out of the query first")
    screened = data.get("prompt_injection")
    blocked = screened.get("blocked") if isinstance(screened, dict) else 0
    if isinstance(blocked, int) and not isinstance(blocked, bool) and blocked > 0:
        notes.append(f"Tinfoil withheld {blocked} result{'' if blocked == 1 else 's'} holding instructions to the model")
    found = [{**r, "date": r["date"][:10]} for r in normalize(results or [])]         # the day, of 2026-12-07T10:48:33.000Z
    return {"results": found, "provider": "tinfoil", "cost": PRICE, "estimated": True,
            "dates_dropped": False, "note": "; ".join(notes)}
