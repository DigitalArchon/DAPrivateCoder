"""Web search on Tinfoil's own search server (llm/tinfoil_search.py, and search.py's "tinfoil").

Offline. The fake enclave (tests/test_tinfoil_direct.py) holds a real X25519 key and speaks EHBP, so each query is really
sealed and each answer really opened. What the server answers is as the live one did on Dec 31 2026 (an event stream with
one JSON-RPC message), and as its source, tinfoilsh/confidential-websearch, says it does when it can't."""

from __future__ import annotations

import asyncio
import json
from functools import partial

import httpx
import pytest

pytest.importorskip("ehbp")

from ehbp import AsyncEHBPTransport  # noqa: E402

from daprivatecoder import config, creds, launcher, providers, search  # noqa: E402
from daprivatecoder.llm import tinfoil_search, tinfoil_v3  # noqa: E402
from daprivatecoder.llm.private_mode import Enclave, PrivateModeError  # noqa: E402
from daprivatecoder.llm.tinfoil_direct import TlsPin, TlsPinMismatch, origin_of, v3_verify  # noqa: E402
from daprivatecoder.llm.tinfoil_search import PRICE, TinfoilSearch  # noqa: E402
from daprivatecoder.llm.websearch import UNREADABLE, SearchError  # noqa: E402
from daprivatecoder.manager import _sent  # noqa: E402
from daprivatecoder.providers import TINFOIL_SEARCH_URL  # noqa: E402
from daprivatecoder.search import SearchServer  # noqa: E402
from daprivatecoder.usagelog import UsageLog, read  # noqa: E402

from test_setup_provider import window  # noqa: E402,F401
from test_window import call as window_call  # noqa: E402
from test_tinfoil_direct import Documents, FakeEnclave, _checked, facts, folder, keys, record  # noqa: E402,F401

HOST = "websearch.tinfoil.sh"
FOUND = {"results": [{"title": "Async generators", "url": "https://docs.python.org/3/reference/expressions.html",
                      "content": "An asynchronous generator...", "date": "2026-12-07T10:48:33.000Z"}],
         "pii_masked": False, "prompt_injection": {"blocked": 0}}


def told(result=None, *, id=1, **message) -> dict:
    return {"jsonrpc": "2.0", "id": id, **({"result": result} if result is not None else {}), **message}


def stream(*messages) -> bytes:
    return b"".join(b"event: message\ndata: " + json.dumps(m).encode() + b"\n\n" for m in messages)


def found(**changed) -> bytes:
    return stream(told({"content": [{"type": "text", "text": "…"}], "structuredContent": {**FOUND, **changed}}))


class SearchEnclave(FakeEnclave):
    def __init__(self):
        super().__init__()
        self.reply = found()
        self.content_type = "text/event-stream"
        self.refusal = None                         # answered by a server in front of it, unsealed

    def handler(self, request):
        if self.refusal is not None:
            self.wire.append(request.content)
            self.headers.append(request.headers)
            return self.refusal
        answered = super().handler(request)
        if answered.status_code == 200:
            answered.headers["content-type"] = self.content_type
        return answered

    @property
    def arguments(self) -> list[dict]:
        return [r["params"]["arguments"] for r in self.requests]


@pytest.fixture
def fake():
    return SearchEnclave()


@pytest.fixture
def tinfoil(fake, monkeypatch):
    attested = []

    def verifier(origin, secret):
        attested.append(origin)
        return record(fake, enclave=HOST)
    client = TinfoilSearch(enclave=Enclave(origin_of(TINFOIL_SEARCH_URL), verifier=verifier),
                           transport_factory=lambda key, route=None: AsyncEHBPTransport.from_public_key_hex(
                               key, inner=httpx.MockTransport(fake.handler)))
    client.attested = attested
    monkeypatch.setattr(TlsPin, "__call__", lambda self, *_a: _checked(self))     # the mock transport makes no TLS
    return client


async def refused(tinfoil, query="rust borrow checker", **more) -> SearchError:
    with pytest.raises(SearchError) as e:
        await tinfoil.search("tk-test", query, **more)
    return e.value


# --- what is asked, and of whom -----------------------------------------------------------------


async def test_a_query_is_sealed_to_the_search_enclave_with_both_filters_on(tinfoil, fake):
    out = await tinfoil.search("tk-test", "violet key third stair")
    assert out["results"][0]["url"] == "https://docs.python.org/3/reference/expressions.html"
    assert out["results"][0]["date"] == "2026-12-07" and out["provider"] == "tinfoil" and out["sealing"]
    assert out["cost"] == PRICE and out["estimated"] is True and out["note"] == ""
    assert b"violet" not in fake.wire[0] and fake.urls == [TINFOIL_SEARCH_URL] and tinfoil.attested == [f"https://{HOST}"]
    headers = fake.headers[0]
    assert headers["authorization"] == "Bearer tk-test"
    assert headers["x-tinfoil-tool-pii-check"] == headers["x-tinfoil-tool-injection-check"] == "true"
    [asked] = fake.requests
    assert asked["method"] == "tools/call" and asked["params"]["name"] == "search"
    assert fake.arguments == [{"query": "violet key third stair", "max_results": 8, "content_mode": "highlights",
                               "max_content_chars": 2000, "excluded_domains": list(UNREADABLE)}]
    # links want a line of each, on the sites asked for, no older than asked; and the attestation is kept between them
    await tinfoil.search("tk-test", "starlette documentation", links=True, sites=["starlette.io"], after="2026-01-01")
    assert fake.arguments[1] == {"query": "starlette documentation", "max_results": 8, "content_mode": "highlights",
                                 "max_content_chars": 300, "allowed_domains": ["starlette.io"],
                                 "start_published_date": "2026-01-01"}
    assert len(tinfoil.attested) == 1


def test_only_the_search_servers_own_code_at_its_own_address_is_trusted(folder):  # noqa: F811
    """The router's enclave is Tinfoil's too, and attested as well: it isn't the search server."""
    asked = []

    def verify(document, nonce, where, *, repo, environment):
        asked.append(repo)
        if repo != tinfoil_v3.ROUTER_REPO:
            raise tinfoil_v3.Rejected("it names another repository")
        return facts(hpke_public_key=keys()[0])
    verifier = TinfoilSearch().enclave._verifier
    assert verifier.func is v3_verify and verifier.args == (HOST,)
    ours = verifier.keywords["verify"]
    assert ours.func is tinfoil_v3.verify and ours.keywords == {"repo": "tinfoilsh/confidential-websearch"}
    with pytest.raises(PrivateModeError, match="attestation was refused"):
        v3_verify(HOST, f"https://{HOST}", folder=folder, client=Documents().client(), verify=partial(verify, **ours.keywords))
    assert asked == ["tinfoilsh/confidential-websearch"]


async def test_nothing_is_sent_to_a_server_that_isnt_verified(tinfoil, fake, monkeypatch):
    def fails(origin, secret):
        raise PrivateModeError("Tinfoil's attestation was refused (layer code)")
    tinfoil.enclave = Enclave(f"https://{HOST}", verifier=fails)
    e = await refused(tinfoil)
    assert "couldn't be verified, so nothing was sent" in str(e) and e.sent is False and e.cost is None
    tinfoil.enclave = Enclave(f"https://{HOST}", verifier=lambda *_a: record(fake, enclave=HOST, tls=""))
    assert (await refused(tinfoil)).sent is False                               # no TLS key to pin to

    async def never():
        await asyncio.Event().wait()
    monkeypatch.setattr(tinfoil_search, "ATTEST_SECONDS", 0.05)
    monkeypatch.setattr(tinfoil.enclave, "current", never)
    e = await refused(tinfoil)
    assert "wasn't verified within" in str(e) and e.sent is False
    assert not fake.wire


async def test_another_server_at_the_address_gets_nothing(tinfoil, fake, monkeypatch):
    async def another(self, *_a):
        raise TlsPinMismatch("its TLS key is another")
    monkeypatch.setattr(TlsPin, "__call__", another)
    real = tinfoil._transport_factory

    class Handshakes(httpx.AsyncBaseTransport):
        def __init__(self, key):
            self.inner = real(key)

        async def handle_async_request(self, request):
            await request.extensions["trace"]("connection.start_tls.complete", {})
            return await self.inner.handle_async_request(request)
    tinfoil._transport_factory = lambda key, route=None: Handshakes(key)
    e = await refused(tinfoil)
    assert "isn't the verified one" in str(e) and e.sent is False and not fake.wire


async def test_a_key_changed_since_is_verified_again_and_asked_once_more(tinfoil, fake):
    fake.refuse_key = 1
    assert (await tinfoil.search("tk-test", "zig comptime"))["results"] and len(tinfoil.attested) == 2
    fake.refuse_key = 9
    assert "twice" in str(await refused(tinfoil)) and fake.refuse_key == 7


# --- what is answered ---------------------------------------------------------------------------


async def test_the_answer_is_read_as_a_stream_or_as_json(tinfoil, fake):
    fake.reply = stream({"jsonrpc": "2.0", "method": "notifications/progress", "params": {}}) + found()
    assert (await tinfoil.search("tk-test", "zig comptime"))["results"]
    fake.reply, fake.content_type = json.dumps(told({"structuredContent": FOUND}), indent=1).encode(), "application/json"
    assert (await tinfoil.search("tk-test", "zig comptime"))["results"]
    fake.reply, fake.content_type = found(results=None), "text/event-stream"        # as it says it found none
    assert (await tinfoil.search("tk-test", "zig comptime"))["results"] == []


async def test_an_answer_the_enclave_didnt_seal_is_never_used(tinfoil, fake):
    fake.sealed_reply = False
    e = await refused(tinfoil)
    assert "encrypted answer couldn't be opened" in str(e) or "wasn't sealed" in str(e)
    fake.refusal = httpx.Response(302, headers={"location": "https://elsewhere.example/"})
    assert "elsewhere" not in str(await refused(tinfoil))


@pytest.mark.parametrize("status, body, says", [
    (401, {"error": {"message": "invalid api key"}}, "it refused your Tinfoil API key (HTTP 401)"),
    (402, {"error": "insufficient credit"}, "no API credit left (HTTP 402)"),
    (429, {}, "it takes no more searches just now (HTTP 429)"), (503, {}, "it couldn't answer (HTTP 503)")])
async def test_a_refusal_says_why_and_costs_nothing(tinfoil, fake, status, body, says):
    fake.refusal = httpx.Response(status, json=body)
    e = await refused(tinfoil)
    assert says in str(e) and e.status == status and e.cost is None


@pytest.mark.parametrize("reply, says", [
    (stream(told({"isError": True, "structuredContent": {"error_code": "pii_check_unavailable"}})), "didn't pass the query on"),
    (stream(told({"isError": True, "structuredContent": {"error_code": "injection_check_unavailable"}})), "it withheld them"),
    (stream(told({"isError": True, "content": [{"type": "text", "text": "search failed: exa 500"}]})), "(Exa, which it asks, may not have answered)"),
    (stream(told(error={"code": -32602, "message": "bad arguments"})), "it didn't take the search as asked"),
    (stream(told(error={"code": [], "message": "bad arguments"})), "refused the search: it couldn't answer"),
    (stream(told({"structuredContent": {"results": "none"}})), "no list of results"),
    (b"data: {\"jsonrpc\"", "ended before it was complete"), (stream(told(FOUND, id=7)), "ended before it was complete")])
async def test_a_search_that_fails_once_it_got_there_is_counted_at_its_price(tinfoil, fake, reply, says):
    """Tinfoil's server bills a search before it runs it, so one that fails has cost what one that works does."""
    fake.reply = reply
    e = await refused(tinfoil)
    assert says in str(e) and e.cost == PRICE and e.sent is True


async def test_what_the_servers_filters_did_is_said(tinfoil, fake):
    fake.reply = found(pii_masked=True, prompt_injection={"blocked": 2})
    note = (await tinfoil.search("tk-test", "zig comptime"))["note"]
    assert "took what looked like personal details out" in note and "withheld 2 results" in note
    fake.reply = found(prompt_injection={"blocked": 1})
    assert (await tinfoil.search("tk-test", "zig comptime"))["note"] == "Tinfoil withheld 1 result holding instructions to the model"


async def test_an_answer_past_the_most_a_search_is_isnt_read(tinfoil, fake, monkeypatch):
    monkeypatch.setattr(tinfoil_search, "MAX_REPLY_CHARS", 50)
    assert "longer than a search's is" in str(await refused(tinfoil))


# --- the search server a session runs -----------------------------------------------------------


def server(tinfoil, log=None, key="tk-test"):
    def nothing_elsewhere(request):
        pytest.fail(f"a search on Tinfoil goes nowhere else: {request.url}")
    return SearchServer("tinfoil", "https://nano-gpt.com/api/v1", key=lambda: key, log=log, names=["alice"], tinfoil=tinfoil,
                        http=httpx.AsyncClient(transport=httpx.MockTransport(nothing_elsewhere)))


async def test_a_session_searches_with_tinfoil_and_says_who_reads_it(tinfoil, fake, tmp_path):
    path = tmp_path / "requests.log"
    s = server(tinfoil, UsageLog(path, "s1"))
    text, failed = await s.search({"query": "python async generator aclose", "purpose": "links", "sites": ["python.org"]})
    assert not failed and "docs.python.org" in text and fake.arguments[0]["max_content_chars"] == 300
    assert text.startswith("Searched with Tinfoil, encrypted to its verified search server; Exa, the search company it asks, reads the query")
    about = s.tool()["description"]
    assert "through Tinfoil" in about and "Exa reads the query, though not who asked, and keeps nothing" in about and "NanoGPT" not in about
    [rec] = read(path)
    assert rec["provider"] == "tinfoil" and rec["cost"] == PRICE and rec["cost_estimated"] is True and rec["sealing"]
    assert _sent(rec) == "tinfoil-search" and "aclose" not in path.read_text()


async def test_one_that_fails_there_goes_nowhere_else_and_is_logged_as_it_was(tinfoil, fake, tmp_path):
    path = tmp_path / "requests.log"
    s = server(tinfoil, UsageLog(path, "s1"))
    fake.refusal = httpx.Response(503, json={})
    text, failed = await s.search({"query": "zig comptime"})
    assert failed and "HTTP 503" in text
    fake.refusal, fake.reply = None, stream(told({"isError": True, "content": []}))
    assert (await s.search({"query": "zig comptime"}))[1]
    tinfoil.enclave = Enclave(f"https://{HOST}", verifier=lambda *_a: record(fake, enclave=HOST, tls=""))
    assert (await s.search({"query": "zig comptime"}))[1]
    there, billed, unsent = read(path)
    assert "cost" not in there and _sent(there) == "tinfoil-search"
    assert billed["cost"] == PRICE and billed["cost_estimated"] is True
    assert unsent["dispatched"] is False and _sent(unsent) == "" and "cost" not in unsent


KEY, QUERY = "tk-synthetic-1234567", "summer example weather"


@pytest.mark.parametrize("answer", [
    httpx.Response(401, json={"error": {"message": f"invalid key {KEY}"}}), httpx.Response(500, text=f"{QUERY} {KEY}"),
    httpx.RemoteProtocolError(f"illegal status line: b'{QUERY} {KEY}'"),
    stream(told(error={"code": -32602, "message": f"invalid arguments: {QUERY}"})),
    stream(told({"isError": True, "structuredContent": {"error_code": QUERY}, "content": [{"type": "text", "text": f"can't search {QUERY}"}]}))])
async def test_what_the_server_says_of_a_failure_is_in_neither_the_reply_nor_the_log(tinfoil, fake, tmp_path, answer):
    """It may repeat what it was given: the key, quoted in a refusal, reached Claude Code and the log, and the query the
    log (until Dec 2026)."""
    s = server(tinfoil, UsageLog(tmp_path / "log", "s1"), key=KEY)
    if isinstance(answer, bytes):
        fake.reply = answer
    elif isinstance(answer, httpx.Response):
        fake.refusal = answer
    else:
        def breaks(request):
            raise answer
        tinfoil._transport_factory = lambda key, route=None: httpx.MockTransport(breaks)
    text, failed = await s.search({"query": QUERY})
    logged = (tmp_path / "log").read_text()
    assert failed and _sent(read(tmp_path / "log")[0]) == "tinfoil-search"
    for said in (KEY, "summer"):
        assert said not in text and said not in logged


@pytest.mark.parametrize("while_", ["it is verified", "it is verified again", "the connection is made"])
async def test_a_query_doesnt_go_once_the_app_is_closed_while_it_waited(tinfoil, fake, tmp_path, monkeypatch, while_):
    """Asked once, before the server was verified, which takes seconds: a search went out after Quit (until Dec 2026)."""
    closed, real = [], tinfoil._attested
    again = while_ == "it is verified again"
    fake.refuse_key = 1 if again else 0

    async def verified():
        found = await real()
        if while_ != "the connection is made" and len(tinfoil.attested) == 1 + again:
            closed.append(1)
        return found
    monkeypatch.setattr(tinfoil, "_attested", verified)
    if while_ == "the connection is made":
        class Connects(httpx.AsyncBaseTransport):
            async def handle_async_request(self, request):
                closed.append(1)
                await request.extensions["trace"]("http11.send_request_headers.started", {"request": None})
                pytest.fail("the headers were written")
        tinfoil._transport_factory = lambda key, route=None: Connects()
    s = server(tinfoil, UsageLog(tmp_path / "log", "s1"))
    s._gate = lambda: "DA Private Coder is closed, so nothing was sent." if closed else ""
    text, failed = await s.search({"query": "zig comptime"})
    [line] = read(tmp_path / "log")
    assert failed and not fake.requests                      # nothing the enclave could read
    if again:                                               # the first did go, sealed to the key it had before
        assert "wasn't sent again: this session may send nothing now" in text and _sent(line) == "tinfoil-search"
    else:
        assert text == "Not searched: DA Private Coder is closed, so nothing was sent."
        assert line["status"] == "refused" and _sent(line) == "" and s.count == 0 and not fake.wire


async def test_a_server_that_cant_be_reached_is_said_and_logged_as_not_sent(tinfoil, tmp_path):
    def down(request):
        raise httpx.ConnectError("connection refused")
    tinfoil._transport_factory = lambda key, route=None: httpx.MockTransport(down)
    text, failed = await server(tinfoil, UsageLog(tmp_path / "log", "s1")).search({"query": "zig comptime"})
    assert failed and "could not reach Tinfoil's search server: connection refused" in text
    assert _sent(read(tmp_path / "log")[0]) == ""


async def test_it_refuses_the_same_queries_and_needs_its_own_key(tinfoil, fake):
    text, failed = await server(tinfoil).search({"query": "why does /home/alice/secret fail"})
    assert failed and "A search company reads every query" in text
    text, failed = await server(tinfoil, key=None).search({"query": "zig comptime"})
    assert failed and "no Tinfoil API key is stored (daprivatecoder key set --provider tinfoil)" in text
    assert not fake.wire and not tinfoil.attested


def test_its_key_is_tinfoils_own_and_goes_to_tinfoils_two_servers_alone(ring):
    cfg = config.load()
    creds.set_key("sk-nano-123456", "nanogpt", cfg.base_url)
    s = SearchServer("tinfoil", cfg.base_url)
    assert s._key() is None                                                        # NanoGPT's is never tried there
    creds.set_key("tk-123456", "tinfoil", providers.TINFOIL_BASE_URL)
    assert s._key() == "tk-123456" and SearchServer("best", cfg.base_url)._key() == "sk-nano-123456"
    with pytest.raises(creds.KeyElsewhere):
        creds.get_key("tinfoil", "https://search.example.net/mcp")


def test_a_session_without_its_key_starts_with_search_off_and_says_which_is_missing(ring, monkeypatch):
    from dataclasses import replace
    cfg = config.load()
    creds.set_key("sk-nano-123456", "nanogpt", cfg.base_url)
    profile = replace(cfg.profile("private"), web_search="tinfoil")
    assert launcher.searching(cfg, profile).web_search == "off"
    assert "no Tinfoil API key is stored" in launcher.NO_SEARCH_KEY[providers.search_account("tinfoil", cfg.base_url)[0]]
    creds.set_key("tk-123456", "tinfoil", providers.TINFOIL_BASE_URL)
    assert launcher.searching(cfg, profile) == profile
    assert "Exa reads each search" in launcher.search_notice(profile)
    # its verifier is where the AppImage's AppRun says, which Claude Code's own environment is without
    given = launcher.mcp_config(profile, None, {"DAPRIVATECODER_TINFOIL_V3": "/app/v3", "SECRET": "x"})["mcpServers"]
    assert given[search.SERVER]["env"] == {"DAPRIVATECODER_TINFOIL_V3": "/app/v3"}
    assert "DAPRIVATECODER_TINFOIL_V3" not in launcher.child_env({"DAPRIVATECODER_TINFOIL_V3": "/app/v3"}, {})


async def test_the_window_stores_its_key_whatever_the_sessions_run_on(window, ring):  # noqa: F811
    st = (await window_call(window, "POST", "/api/profile", {"profile": "tee", "fields": {"web_search": "tinfoil"}}))[1]
    assert st["config"]["profiles"]["tee"]["web_search"] == "tinfoil" and st["tinfoil_key"]["stored"] is False
    st = (await window_call(window, "POST", "/api/key", {"provider": "tinfoil", "key": "tk-123456"}))[1]
    assert st["tinfoil_key"]["stored"] and st["tinfoil_key"]["ending"] == "3456" and not st["key"]["stored"]
    assert SearchServer("tinfoil", config.load().base_url)._key() == "tk-123456"
    st = (await window_call(window, "POST", "/api/key", {"provider": "tinfoil", "clear": True}))[1]
    assert st["tinfoil_key"]["stored"] is False
