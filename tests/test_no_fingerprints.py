"""Nothing that describes this computer or the software goes with a request (the user's rule for every DA
app, Dec 2026: no telemetry of any kind). Every request names the app's client as secure_http.USER_AGENT,
the same on every computer, never httpx's "python-httpx/0.28.1" or the SDK's "AsyncOpenAI/Python 3.46.0",
and none carries the SDK's X-Stainless-* headers (the operating system, processor, Python and their
versions, the retry count). Seen where the request leaves the client: its transport, the SDK's client and
every client the app builds itself, the modules copied from DA Toolkit included, and the proxy's, which
passes on none of Claude Code's own. DA Toolkit's tests/test_no_fingerprints.py (34193ec), ported."""

import json

import httpx
import pytest

from daprivatecoder.llm import secure_http, tinfoil_direct
from daprivatecoder.llm.client import LLMClient, reading_options, sdk_http_client
from daprivatecoder.llm.privacy import TINFOIL_BASE_URL
from daprivatecoder.llm.private_mode import Enclave, PrivateModeClient, _reading, list_private_models
from daprivatecoder.llm.secure_http import USER_AGENT, make_client

from test_llm_clients import CHUNK, USER
from test_private_mode import BASE, RELAY, Relay, collect

FIXED = "DAPrivateCoder"


def plain(headers) -> dict[str, str]:
    """The headers as they left: what a server reads."""
    return {name.lower(): value for name, value in headers.items()}


def holds(headers) -> None:
    seen = plain(headers)
    assert seen.get("user-agent") == FIXED, seen.get("user-agent")
    assert not [name for name in seen if name.startswith("x-stainless")], seen
    text = json.dumps(seen).lower()
    for word in ("python", "httpx", "openai/", "claude-cli", "linux", "x86", "arm64", "cpython"):
        assert word not in text, (word, seen)


def test_the_apps_name_is_one_fixed_word():
    assert USER_AGENT == FIXED and FIXED.isalnum()


async def test_the_sdks_client_sends_no_stainless_header_and_the_apps_name():
    """The OpenAI SDK sets its User-Agent and X-Stainless-* headers on every request; the client's transport sends
    a copy without them (the SDK reads its own request back: a stream asked for raw still comes back raw). A
    client given to LLMClient is held to it as the one it makes is."""
    import httpx2

    got: list = []

    def handler(request):
        got.append(request.headers)
        if not json.loads(request.content).get("stream"):
            return httpx2.Response(200, json={"id": "c", "object": "chat.completion", "created": 0, "model": "m",
                                              "choices": [{"index": 0, "finish_reason": "stop",
                                                           "message": {"role": "assistant", "content": "fine"}}]})
        return httpx2.Response(200, headers={"content-type": "text/event-stream"},
                               content=f"data: {json.dumps(CHUNK)}\n\ndata: [DONE]\n\n".encode())

    base = "https://models.example/api/v1"
    for http in (sdk_http_client(base, transport=httpx2.MockTransport(handler)),
                 httpx2.AsyncClient(transport=httpx2.MockTransport(handler))):
        client = LLMClient(base, "PROVIDER-KEY", http_client=http)
        assert [e async for e in client.stream("m", USER)]
        assert await client.complete("m", USER) == "fine"
        assert await client.complete("m", USER, exact=True) == "fine"
    assert len(got) == 6
    for headers in got:
        holds(headers)


async def test_the_sdks_default_client_is_held_to_it_through_a_proxy_too(monkeypatch):
    """The SDK's own default client, as the app makes it, with a proxy from the environment: every transport it
    may send through, the proxy's included, is held to it."""
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.example:3128")
    client = LLMClient("https://models.example/v1", "k")._client._client
    transports = [client._transport, *[t for t in client._mounts.values() if t is not None]]
    assert len(transports) >= 2 and all(isinstance(t, secure_http._NoFingerprints) for t in transports)


@pytest.fixture
def wire(monkeypatch):
    """httpx's own transports, sync and async, answered here: what the app's clients send, as it leaves."""
    seen: list[httpx.Request] = []
    answers: list = []

    def answer(request):
        seen.append(request)
        for match, respond in answers:
            if match in str(request.url):
                return respond(request)
        return httpx.Response(404, text="none")

    async def handle_async(self, request):
        return answer(request)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handle_async)
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", lambda self, request: answer(request))
    return seen, answers


async def test_the_apps_own_clients_name_the_app_alone(wire):
    """The clients the app builds for a provider's lists, search and routes (client.reading_options), the relay's
    (private_mode._reading) and the attestations' (secure_http.make_client)."""
    seen, answers = wire
    answers.append(("", lambda request: httpx.Response(200, json={"data": []})))
    async with httpx.AsyncClient(**reading_options("https://models.example/v1")) as client:
        await client.get("https://models.example/v1/models")
    async with httpx.AsyncClient(**_reading(timeout=5)) as client:
        await client.get("https://nano-gpt.com/api/v1/models")
    with make_client("https://attest.example/", timeout=5) as client:
        client.get("https://attest.example/quote", headers={"X-Stainless-OS": "Linux"})
    assert len(seen) == 3
    for request in seen:
        holds(request.headers)


async def test_the_relays_every_request_names_the_app_and_nothing_else(wire):
    """NanoGPT's relay, as the client makes its requests: the public list of private models, the preflight, and the
    sealed request itself (llm/private_mode.py, DA Toolkit's copy)."""
    seen, answers = wire
    relay = Relay()
    answers.append(("/private/tinfoil", relay.preflight))
    answers.append(("/models", lambda request: httpx.Response(200, json={"data": [{"id": "private/glm-5-3"}]})))
    client = PrivateModeClient(BASE, "sk-test", Enclave(RELAY, verifier=relay.verifier), transport_factory=relay.transport)
    assert [kind for kind, _ in await collect(client)][-1] == "done"
    assert await list_private_models(BASE)
    sealed = [headers for _body, headers in relay.requests]
    assert len(seen) >= 2 and len(sealed) == 1
    for headers in [request.headers for request in seen] + sealed:
        holds(headers)


async def test_tinfoils_every_request_names_the_app_and_nothing_else(wire, monkeypatch):
    """Tinfoil's own API (llm/tinfoil_direct.py, DA Toolkit's copy): the V3 document, the model list and the sealed
    request."""
    from ehbp import AsyncEHBPTransport

    from test_tinfoil_direct import MODELS, FakeEnclave, _checked, record

    seen, answers = wire
    answers.append(("/v1/models", lambda request: httpx.Response(200, json=MODELS)))
    answers.append(("/.well-known/tinfoil-attestation", lambda request: httpx.Response(200, content=b"doc")))
    assert tinfoil_direct.fetch_document("https://inference.tinfoil.sh/.well-known/tinfoil-attestation?nonce=00") == b"doc"
    fake = FakeEnclave()
    sealed: list = []

    def handler(request):
        sealed.append(request.headers)
        return fake.handler(request)

    state = tinfoil_direct.TinfoilState(TINFOIL_BASE_URL, enclave=Enclave("https://inference.tinfoil.sh",
                                                                          verifier=lambda o, s: record(fake)))
    client = tinfoil_direct.TinfoilDirectClient(TINFOIL_BASE_URL, "tk-test", state, transport_factory=lambda key, route=None: (
        AsyncEHBPTransport.from_public_key_hex(key, inner=httpx.MockTransport(handler))))
    monkeypatch.setattr(tinfoil_direct.TlsPin, "__call__", lambda self, *_a: _checked(self))
    events = [event async for event in client.stream("glm-5-3", USER)]
    assert events[-1][0] == "done"
    assert len(seen) == 2 and len(sealed) == 1
    for headers in [request.headers for request in seen] + sealed:
        holds(headers)


async def test_the_proxy_passes_on_none_of_claude_codes_own_and_names_the_app(wire):
    """A standard session's request passed on to an Anthropic endpoint as Claude Code wrote it (NanoGPT's for a
    Claude model): Claude Code's User-Agent ("claude-cli/<version> …") and its SDK's X-Stainless-* headers stay
    here, and the provider is told the app's name, as DA Vibe Manager's gateway does (Dec 2026)."""
    from daprivatecoder.proxy import Proxy

    from test_proxy import NANO, TOKEN, call, message

    seen, answers = wire
    sse = ('event: message_start\ndata: {"type":"message_start","message":{"usage":{"input_tokens":1}}}\n\n'
           'event: message_stop\ndata: {"type":"message_stop"}\n\n')
    answers.append(("/messages", lambda request: httpx.Response(200, text=sse,
                                                                  headers={"content-type": "text/event-stream"})))
    p = Proxy(NANO, BASE, TOKEN, key=lambda: "sk-nano")
    try:
        r = await call(p, "POST", "/v1/messages", message("anthropic/claude-opus-5.5"), headers={
            "user-agent": "claude-cli/2.1.346 (external, cli)", "x-stainless-retry-count": "0",
            "x-stainless-os": "Linux", "x-stainless-runtime-version": "v24.3.0", "anthropic-version": "2023-06-01",
            "x-app": "cli"})
        assert r.status_code == 200 and "message_stop" in r.text
    finally:
        await p.aclose()
    [sent] = [request for request in seen if request.url.path.endswith("/messages")]
    for request in seen:                    # the request, and what else the proxy asked for (a model list)
        holds(request.headers)
    assert plain(sent.headers)["x-app"] == "cli" and plain(sent.headers)["anthropic-version"] == "2023-06-01"


def test_the_fingerprints_go_on_a_copy_and_the_request_keeps_its_own():
    """The SDK reads its own request back once it is sent (its X-Stainless-Raw-Response): the wire's copy loses
    them, the request it holds doesn't."""
    request = httpx.Request("GET", "https://x.example/", headers={"User-Agent": "AsyncOpenAI/Python 3.46.0",
                                                                    "X-Stainless-OS": "Linux",
                                                                    "x-stainless-raw-response": "true"})
    sent: list = []
    transport = secure_http._NoFingerprints(httpx.MockTransport(lambda r: (sent.append(r), httpx.Response(204))[1]))
    transport.handle_request(request)
    holds(sent[0].headers)
    assert request.headers["x-stainless-raw-response"] == "true" and request.headers["user-agent"].startswith("Async")
