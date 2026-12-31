"""The proxy Claude Code talks to: who may use it, what goes sealed, what goes in the clear (only in
a profile that isn't private), and what is logged."""

import asyncio
import json

import httpx
import pytest

from daprivatecoder import proxy as proxy_mod
from daprivatecoder.config import Profile
from daprivatecoder.llm import anthropic_bridge as bridge
from daprivatecoder.llm import capabilities
from daprivatecoder.llm.client import TurnResult
from daprivatecoder.proxy import Proxy, is_auto_mode_check, upstream_url
from daprivatecoder.usagelog import UsageLog, read

BASE = "https://nano-gpt.com/api/v1"
TOKEN = "session-token-" + "x" * 30
PRIVATE = Profile("private", "private", "private/glm-5-3", "private/kimi-k3-1-pro", "private/deepseek-v4-1-flash",
                  "private/deepseek-v4-1-flash", "low")
NANO = Profile("nano", "standard", "z-ai/glm-5.3", "moonshotai/kimi-k3", "z-ai/glm-5.3-flash", "", "low")
# a standard profile whose models are translated to chat completions: OpenRouter's (a standard NanoGPT one goes to
# NanoGPT's Anthropic endpoint as Claude Code wrote it: proxy._messages_any)
TRANSLATED = Profile("or", "standard", "z-ai/glm-5.3", "moonshotai/kimi-k3", "z-ai/glm-5.3-flash", "", "low",
                     provider="openrouter")
OPENROUTER_URL = "https://openrouter.ai/api/v1"


def on_openrouter(url=OPENROUTER_URL) -> dict:
    """make()'s arguments for TRANSLATED: OpenRouter's address, its key, and its listing of GLM-5.3."""
    return {"provider_url": url, "provider_key": lambda: "sk-or",
            "provider_caps": capabilities.parse_openrouter([{"id": "z-ai/glm-5.3", "architecture": {
                "input_modalities": ["text"]}, "supported_parameters": ["tools"]}])}
CAPS = [
    {"id": "TEE/kimi-k3", "capabilities": {"vision": True, "tool_calling": True}, "context_length": 1048576,
     "pricing": {"prompt": 3, "completion": 15, "cacheReadInputPer1kTokens": 0.0015, "currency": "USD", "unit": "per_million_tokens"}},
    {"id": "TEE/glm-5.3", "capabilities": {"vision": False, "tool_calling": True}, "context_length": 1048576,
     "pricing": {"prompt": 1.4, "completion": 4.4, "cacheReadInputPer1kTokens": 0.00026, "currency": "USD", "unit": "per_million_tokens"}},
    {"id": "TEE/deepseek-v4.1-flash", "capabilities": {"vision": True, "tool_calling": True}},
]
LISTED = ["private/deepseek-v4-1-flash", "private/gemma4-31b", "private/glm-5-3", "private/kimi-k3-1-pro"]
SAID = "what we said in private"
CACHED = {"prompt_tokens": 100_000, "completion_tokens": 50, "prompt_tokens_details": {"cached_tokens": 90_000}}
PNG = b"\x89PNG\r\n\x1a\n fake"


class FakePrivate:
    """Stands in for PrivateModeClient: what it was asked, sealed."""

    def __init__(self, usage=None):
        self.calls, self.keys, self.described = [], [], []
        self.usage = usage or {"prompt_tokens": 120, "completion_tokens": 7}

    def factory(self, base_url, key, enclave):
        self.keys.append(key)
        return self

    def stream(self, model, messages, tools=None, params=None):
        self.calls.append((model, messages, tools, params))

        async def go():
            yield "text", "Hi from "
            yield "text", model
            yield "done", TurnResult(content="Hi", finish_reason="stop", usage=self.usage)
        return go()

    async def complete(self, model, messages, params=None):
        self.described.append((model, messages, params))
        self.last_usage = {"prompt_tokens": 900, "completion_tokens": 40}
        return "A terminal with a failing test."


class FakePlain(FakePrivate):
    """Stands in for LLMClient: what went in the clear (or to a TEE model), to which endpoint, with which key."""

    def __init__(self, usage=None):
        super().__init__(usage)
        self.made = []

    def factory(self, base_url, key):
        self.made.append((base_url, key))
        return self


class Attester:
    """Stands in for llm/tee.py's attestation: what was attested, and what it found."""

    def __init__(self, level="full", fail=None):
        self.asked, self.level, self.fail = [], level, fail

    def __call__(self, base_url, key, model):
        self.asked.append((base_url, key, model))
        if self.fail is not None:
            raise self.fail
        return {"level": self.level, "summary": f"Intel TDX quote {self.level}", "shortfalls": [] if self.level == "full"
                else ["the model's own enclave unchecked (RedPill's gateway)"], "gpus": 8, "tcb_status": "UpToDate"}


# make(key=FROM_KEYRING): the proxy reads NanoGPT's key from the keyring, as a session does
FROM_KEYRING = object()


def make(profile=PRIVATE, fake=None, handler=None, key="sk-nano", listed=LISTED, log=None, base=BASE, plain=None,
         attester=None, provider_url="", provider_key=None, provider_caps=None):
    fake = fake or FakePrivate()

    def nothing_in_the_clear(request):
        pytest.fail(f"nothing may go in the clear: {request.method} {request.url}")

    async def load_caps():
        return capabilities.parse(CAPS)

    async def lister():
        if isinstance(listed, Exception):
            raise listed
        return listed

    async def no_plain_caps():
        return provider_caps

    p = Proxy(profile, base, TOKEN, key=None if key is FROM_KEYRING else (lambda: key), log=log,
              http=httpx.AsyncClient(transport=httpx.MockTransport(handler or nothing_in_the_clear)),
              private_client=fake.factory, capabilities_loader=load_caps, private_lister=lister,
              plain_client=(plain or FakePlain()).factory if plain is not False else None,
              tee_check=attester or Attester(), provider_url=provider_url,
              provider_key=provider_key, provider_capabilities_loader=no_plain_caps if provider_url else None)
    return p, fake


async def call(p, method, path, body=None, token=TOKEN, headers=None, raw=None):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=p.app()), base_url="http://127.0.0.1") as c:
        h = {"authorization": f"Bearer {token}", "content-type": "application/json", **(headers or {})}
        content = raw if raw is not None else (json.dumps(body) if body is not None else None)
        return await c.request(method, path, headers=h, content=content)


def message(model=None, text=SAID, stream=True, **extra):
    body = {"max_tokens": 32000, "stream": stream, "messages": [{"role": "user", "content": text}], **extra}
    if model is not None:
        body["model"] = model
    return body


def said(r) -> str:
    return "".join(d["delta"].get("text", "") for n, d in parse(r.content) if n == "content_block_delta")


def parse(raw: bytes):
    out = []
    for chunk in raw.decode().strip().split("\n\n"):
        name, data = chunk.split("\n", 1)
        out.append((name.removeprefix("event: "), json.loads(data.removeprefix("data: "))))
    return out


async def test_only_the_sessions_claude_code_gets_in():
    p, fake = make()
    r = await call(p, "POST", "/v1/messages", message("private/glm-5-3"), token="wrong")
    assert r.status_code == 401 and r.headers["x-should-retry"] == "false" and not fake.calls
    r = await call(p, "POST", "/v1/messages", message("private/glm-5-3"), token="", headers={"x-api-key": TOKEN})
    assert r.status_code == 200                                       # the token as Claude Code may send it
    r = await call(p, "HEAD", "/api/hello")
    assert r.status_code == 200                                       # its connection-warming probe
    r = await call(p, "GET", "/v1/organizations")
    assert r.status_code == 404 and "not GET /v1/organizations" in r.json()["error"]["message"]


async def test_a_private_session_seals_everything_and_runs_only_the_model_it_says():
    p, fake = make()
    for asked, sent in (("private/glm-5-3", "private/glm-5-3"), (" Private/Kimi-K3 ", "private/kimi-k3"),
                        ("claude-haiku-4-5-20251001", "private/deepseek-v4-1-flash"),     # Claude Code's quick work
                        (None, "private/glm-5-3")):
        r = await call(p, "POST", "/v1/messages?beta=true", message(asked))
        assert r.status_code == 200 and fake.calls[-1][0] == sent, asked
        assert said(r) == f"Hi from {sent}"
        assert SAID in json.dumps(fake.calls[-1][1])                   # what was said went to the sealed client
    assert fake.keys and set(fake.keys) == {"sk-nano"}
    assert {c[3]["reasoning_effort"] for c in fake.calls} == {"low"}   # Claude Code said none: the profile's
    assert p.used_private
    # a model the conversation would show but this session won't send to isn't swapped for another: refused
    for asked, why in (("claude-opus-5-5", "is one of Claude's own models"), ("z-ai/glm-5.3", "isn't end-to-end encrypted")):
        r = await call(p, "POST", "/v1/messages", message(asked))
        assert r.status_code == 400 and why in r.json()["error"]["message"] and r.headers["x-should-retry"] == "false"
        assert "private/kimi-k3-1-pro" in r.json()["error"]["message"]    # what /model opus is here
    assert len(fake.calls) == 4


async def test_a_private_model_is_given_the_effort_claude_code_says_as_it_says_it(tmp_path):
    """The editor's Effort, /effort and --effort all reach the proxy as output_config.effort. A private model's
    sealing client gets it as chosen, and shapes it for the model's family (private_mode.shape_body): until Dec
    2026 the proxy sent the nearest of low, high and max, so medium reached it as high and xhigh as max."""
    log = UsageLog(tmp_path / "requests.log", "s1")
    p, fake = make(log=log)
    for asked, run in (("low", "low"), ("medium", "medium"), ("high", "high"), ("xhigh", "xhigh"), ("max", "max"),
                       ("HIGH", "high"), ("turbo", "low"), (3, "low")):
        for model in ("private/glm-5-3", "private/kimi-k3-1-pro", "private/deepseek-v4-1-flash"):
            r = await call(p, "POST", "/v1/messages", message(model, output_config={"effort": asked}))
            assert r.status_code == 200 and fake.calls[-1][3]["reasoning_effort"] == run, (asked, model)
    recs = [r for r in read(tmp_path / "requests.log") if r.get("kind") == "request"]
    assert [r["effort"] for r in recs][:15:3] == ["low", "medium", "high", "xhigh", "max"]
    assert not any("effort_asked" in r for r in recs[:15])


def test_the_nearest_effort_a_model_takes():
    from daprivatecoder.proxy import effort_for, efforts_named
    glm = ["low", "high", "max"]
    assert [effort_for(e, glm) for e in ("low", "medium", "high", "xhigh", "max")] == ["low", "high", "high", "max", "max"]
    every = ["low", "medium", "high", "xhigh", "max"]
    assert [effort_for(e, every) for e in every] == every
    assert effort_for("max", ["minimal", "low", "medium", "high"]) == "high"
    assert effort_for("low", ["none", "high"]) == "high" and effort_for("medium", None) == "medium"
    assert effort_for("xhigh", ["none", "low", "high", "max"]) == "max"
    kimi = ('Private Mode request failed (HTTP 400): {"error":{"message":"Kimi K3 supports thinking_effort values: '
            'low, high, max (parameter=thinking_effort, value=medium)"}}')
    deepseek = "DeepSeek V4.1 reasoning_effort must be low, high, xhigh, max, or an integer within [1, 100]"
    assert efforts_named(kimi, "medium") == ("low", "high", "max")
    assert efforts_named(deepseek, "medium") == ("low", "high", "xhigh", "max")
    assert efforts_named("HTTP 400: max_tokens is too high", "low") == ()


async def test_a_model_that_refuses_an_effort_is_asked_again_with_one_it_names(tmp_path):
    from dataclasses import replace

    class Picky(FakePlain):
        def stream(self, model, messages, tools=None, params=None):
            if params.get("reasoning_effort") not in ("low", "high", "xhigh", "max"):
                self.calls.append((model, messages, tools, params))

                async def refuse():
                    raise RuntimeError("HTTP 400: DeepSeek V4.1 reasoning_effort must be low, high, xhigh, max, or an integer")
                    yield
                return refuse()
            return super().stream(model, messages, tools, params)
    log = UsageLog(tmp_path / "requests.log", "s1")
    plain = Picky()
    # its provider's listing says it takes medium (as NanoGPT lists TEE/deepseek-v4.1-flash), but it refuses it
    p, _ = make(replace(TRANSLATED, model="deepseek/deepseek-v4.1-flash"), plain=plain, log=log, **on_openrouter())
    p._caps["openrouter"] = {"deepseek/deepseek-v4.1-flash": {"tools": True, "efforts": ["none", "low", "medium", "high", "max"]}}
    r = await call(p, "POST", "/v1/messages", message("deepseek/deepseek-v4.1-flash", output_config={"effort": "medium"}))
    assert r.status_code == 200 and "Hi from" in said(r)
    assert [c[3]["reasoning_effort"] for c in plain.calls] == ["medium", "high"]
    assert read(tmp_path / "requests.log")[-1]["effort"] == "high" and read(tmp_path / "requests.log")[-1]["effort_asked"] == "medium"
    await call(p, "POST", "/v1/messages", message("deepseek/deepseek-v4.1-flash", output_config={"effort": "medium"}))
    assert plain.calls[-1][3]["reasoning_effort"] == "high" and len(plain.calls) == 3      # learned: asked once
    r = await call(p, "POST", "/v1/messages", message("deepseek/deepseek-v4.1-flash", output_config={"effort": "xhigh"}))
    assert plain.calls[-1][3]["reasoning_effort"] == "xhigh"                               # which it does take


async def test_tokens_of_a_private_request_are_counted_here():
    p, fake = make()
    r = await call(p, "POST", "/v1/messages/count_tokens", message("private/glm-5-3", stream=False))
    assert r.status_code == 200 and r.json()["input_tokens"] > 0
    assert not fake.calls and not fake.keys                             # sent nowhere, not even sealed


async def test_a_reply_that_isnt_streamed_comes_whole():
    p, fake = make(fake=FakePrivate(usage=CACHED))
    r = await call(p, "POST", "/v1/messages", message("private/glm-5-3", stream=False))
    body = r.json()
    assert body["content"] == [{"type": "text", "text": "Hi from private/glm-5-3"}]
    assert body["usage"]["cache_read_input_tokens"] == 90_000 and body["usage"]["input_tokens"] == 10_000


async def test_without_a_key_claude_code_is_told_how_to_store_one():
    p, fake = make(key=None)
    r = await call(p, "POST", "/v1/messages", message("private/glm-5-3"))
    assert r.status_code == 403 and "daprivatecoder key set" in r.json()["error"]["message"]
    assert r.headers["x-should-retry"] == "false" and not fake.calls


@pytest.mark.parametrize("profile, model", [(PRIVATE, "private/glm-5-3"), (NANO, "z-ai/glm-5.3")])
async def test_a_key_no_header_can_carry_is_never_sent(profile, model):
    """Sent, the HTTP library would refuse its header in words quoting it, key and all, and Claude Code
    would show them: refused here, saying what's wrong and nothing of the key."""
    plain = FakePlain()
    p, fake = make(profile, key="sk-abc\n123", plain=plain)
    r = await call(p, "POST", "/v1/messages", message(model))
    assert r.status_code == 403 and "no API key has" in r.json()["error"]["message"] and "abc" not in r.text
    assert fake.calls == [] and plain.calls == [] and plain.made == []


async def test_nanogpts_key_isnt_sent_to_an_address_edited_since_it_was_stored(ring):
    """NanoGPT's base_url edited in the settings file (to another of its hosts, here): the key stored for nano-gpt.com
    isn't sent there, and Claude Code is told why and what to do (creds.KeyElsewhere)."""
    from daprivatecoder import creds

    creds.set_key("sk-nano-123456", "nanogpt", BASE)
    p, fake = make(key=FROM_KEYRING)
    r = await call(p, "POST", "/v1/messages", message("private/glm-5-3", stream=False))
    assert r.status_code == 200 and fake.calls                                # where it was stored for: sent
    p, fake = make(key=FROM_KEYRING, base="https://api.nano-gpt.com/api/v1")
    r = await call(p, "POST", "/v1/messages", message("private/glm-5-3"))
    said = r.json()["error"]["message"]
    assert r.status_code == 403 and "stored for https://nano-gpt.com," in said and "api.nano-gpt.com" in said
    assert "123456" not in r.text and not fake.calls


async def test_a_private_model_needs_nanogpt():
    p, fake = make(base="https://llm.example.com/v1")
    r = await call(p, "POST", "/v1/messages", message("private/glm-5-3"))
    assert r.status_code == 403 and "isn't NanoGPT" in r.text and not fake.calls


async def test_a_model_that_sees_gets_images_and_one_that_doesnt_has_them_described_privately(tmp_path):
    log = UsageLog(tmp_path / "requests.log", "s1")
    p, fake = make(log=log)
    body = message(None, stream=True)
    body["messages"] = [{"role": "user", "content": [{"type": "text", "text": "what is on screen?"}, bridge.b64_image(PNG)]}]
    await call(p, "POST", "/v1/messages", {**body, "model": "private/kimi-k3"})
    assert fake.calls[-1][1][-1]["content"][1]["type"] == "image_url" and not fake.described
    await call(p, "POST", "/v1/messages", {**body, "model": "private/glm-5-3"})
    assert "failing test" in fake.calls[-1][1][-1]["content"]
    model, messages, params = fake.described[0]
    assert model == "private/deepseek-v4-1-flash" and messages[1]["content"][1]["type"] == "image_url"
    records = read(tmp_path / "requests.log")
    assert [r["kind"] for r in records] == ["request", "vision", "request"]
    assert records[1]["model"] == "private/deepseek-v4-1-flash" and records[1]["usage"]["input"] == 900


def picture(model) -> dict:
    """A request with an image, as Claude Code sends one it read: in a tool's result."""
    return message(model, messages=[{"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "t1", "content": [bridge.b64_image(PNG)]}]}])


def got_the_image(fake) -> bool:
    return any(part.get("type") == "image_url" for m in fake.calls[-1][1] if isinstance(m["content"], list) for part in m["content"])


async def test_a_variant_of_a_model_that_sees_gets_the_image_too():
    """A model's variant that the list doesn't have ("…:thinking") was taken for one that can't see (until Dec 2026)."""
    p, fake = make()
    r = await call(p, "POST", "/v1/messages", picture("private/kimi-k3:thinking"))
    assert r.status_code == 200 and got_the_image(fake) and not fake.described
    r = await call(p, "POST", "/v1/messages", picture("private/glm-5-3:thinking"))
    assert r.status_code == 200 and not got_the_image(fake) and len(fake.described) == 1


async def test_a_model_newer_than_the_list_kept_is_looked_up_again_before_its_image_is_described(monkeypatch):
    """The list is read as the session begins. A model added since that sees had its images described by the helper
    for as long as the session ran (until Dec 2026)."""
    p, fake = make()
    listed, reads = list(CAPS), []

    async def load():
        reads.append(1)
        if listed is None:
            raise httpx.ConnectError("NanoGPT is down")
        return capabilities.parse(listed)
    p._caps_loaders["nanogpt"] = load
    monkeypatch.setattr(proxy_mod, "CAPS_KEPT_SECONDS", 0)                       # as if the list were ten minutes old
    assert (await call(p, "POST", "/v1/messages", picture("private/glm-5-3"))).status_code == 200
    assert len(reads) == 1 and len(fake.described) == 1                          # in the list: not read again
    listed.append({"id": "private/newer", "capabilities": {"vision": True, "tool_calling": True}})
    assert (await call(p, "POST", "/v1/messages", picture("private/newer"))).status_code == 200
    assert len(reads) == 2 and got_the_image(fake) and len(fake.described) == 1
    monkeypatch.setattr(proxy_mod, "CAPS_KEPT_SECONDS", 600)                      # a list just read isn't, for each request
    for _ in range(2):
        assert (await call(p, "POST", "/v1/messages", picture("private/unheard-of"))).status_code == 200
    assert len(reads) == 2 and not got_the_image(fake)
    monkeypatch.setattr(proxy_mod, "CAPS_KEPT_SECONDS", 0)
    # it can't be read: whether the model sees isn't known, so its image goes to no one, and Claude Code asks again. Until
    # Dec 2026 the helper was given it, as for one that can't see
    kept, listed = listed, None
    described, went = len(fake.described), len(fake.calls)
    for _ in range(2):
        r = await call(p, "POST", "/v1/messages", picture("private/unheard-of"))
        assert r.status_code == 503 and "isn't known whether private/unheard-of sees images" in r.text
        assert "x-should-retry" not in r.headers
    assert (len(fake.described), len(fake.calls), len(reads)) == (described, went, 3)       # tried again a little later
    # one in the list kept is as it says
    assert (await call(p, "POST", "/v1/messages", picture("private/newer"))).status_code == 200 and got_the_image(fake)
    listed = kept
    monkeypatch.setattr(proxy_mod, "CAPS_RETRY_SECONDS", 0)
    assert (await call(p, "POST", "/v1/messages", picture("private/unheard-of"))).status_code == 200
    assert len(reads) == 4 and not got_the_image(fake)


@pytest.mark.parametrize("error, shown", [(httpx.ConnectError("refused"), ""), (httpx.ConnectTimeout("late"), ""),
                                          (httpx.RemoteProtocolError("gone"), "clear"), (httpx.ReadTimeout("late"), "clear")])
async def test_a_request_passed_on_that_broke_off_is_logged_as_what_it_was(tmp_path, error, shown):
    """One the provider had, and never answered, was logged as a line of a request that hadn't left (until Dec 2026)."""
    from daprivatecoder.manager import _sent

    def breaks(request):
        raise error
    p, _ = make(NANO, handler=breaks, log=UsageLog(tmp_path / "log", "s1"))
    r = await call(p, "POST", "/v1/messages", message("anthropic/claude-opus-5.5"))
    assert r.status_code == 502 and "x-should-retry" not in r.headers
    [line] = [x for x in read(tmp_path / "log") if x["kind"] == "request"]
    assert _sent(line) == shown and "Could not reach" in line["error"]


@pytest.mark.parametrize("model", ["anthropic/claude-opus-5.5", "z-ai/glm-5.3", "private/glm-5-3"])
@pytest.mark.parametrize("begun", [False, True])
async def test_a_key_the_provider_quotes_is_in_neither_the_answer_nor_the_log(tmp_path, model, begun):
    """A refusal that says which key it refused went to Claude Code, and into the log, as it came (until Dec 2026)."""
    from daprivatecoder.llm.secure_http import ProviderError
    key = "sk-nano-secret-1234567"
    words = f"Incorrect API key provided: {key}"

    class Quotes(FakePrivate):
        def stream(self, *args, **kwargs):
            async def go():
                if begun:
                    yield "open", None
                    yield "text", "It "
                raise ProviderError(words, status_code=None if begun else 401)
            return go()
    p, _ = make(NANO, fake=Quotes(), key=key, log=UsageLog(tmp_path / "log", "s1"),
                handler=lambda request: httpx.Response(401, json={"error": {"message": words}}))
    r = await call(p, "POST", "/v1/messages", message(model))
    logged = (tmp_path / "log").read_text()
    assert "Incorrect API key provided: [your API key]" in r.text and key not in r.text
    assert "Incorrect API key provided: [your API key]" in logged and key not in logged


@pytest.mark.parametrize("errors, left", [(("ConnectError", "ConnectError"), 0), (("ReadError", "ConnectError"), 1)])
async def test_a_plain_request_is_marked_as_sent_only_where_it_left(monkeypatch, errors, left):
    """The SDK asks once more by itself, through httpx2: each try marked, and only one with no connection taken back."""
    import httpx2

    from daprivatecoder.llm import client as client_mod
    tries, real = list(errors), client_mod.sdk_http_client

    def fails(request):
        raise getattr(httpx2, tries.pop(0))("down")
    monkeypatch.setattr(client_mod, "sdk_http_client", lambda url: real(url, transport=httpx2.MockTransport(fails)))
    handed: list = []
    noting = proxy_mod._handed.set(handed)
    try:
        with pytest.raises(Exception, match="(?i)connection|down"):
            await proxy_mod.plain_chat(BASE, "sk-x").complete("some/model", [{"role": "user", "content": "hi"}])
    finally:
        proxy_mod._handed.reset(noting)
    assert not tries and len(handed) == left


async def test_a_helper_that_cant_see_is_asked_to_describe_nothing(tmp_path):
    """Set by hand in the settings file, or listed otherwise since: it was sent the image, and what it made up came
    back as what the image shows (until Dec 2026)."""
    from dataclasses import replace
    p, fake = make(replace(PRIVATE, vision_model="private/glm-5-3"), log=UsageLog(tmp_path / "requests.log", "s1"))
    r = await call(p, "POST", "/v1/messages", picture("private/glm-5-3"))
    assert r.status_code == 200 and not fake.described and not got_the_image(fake)
    assert "private/glm-5-3 can't see images either" in json.dumps(fake.calls[-1][1])        # the model is told why
    vision, _ = read(tmp_path / "requests.log")
    assert vision["kind"] == "vision" and vision["status"] == "refused" and vision["dispatched"] is False
    r = await call(p, "POST", "/v1/messages", picture("private/kimi-k3"))                   # one that sees needs no helper
    assert r.status_code == 200 and got_the_image(fake)


async def test_whether_a_model_sees_is_never_guessed_when_nanogpts_list_cant_be_read(tmp_path, monkeypatch):
    log = UsageLog(tmp_path / "requests.log", "s1")
    p, fake = make(log=log)
    up = {"now": False}

    async def flaky():
        if not up["now"]:
            raise httpx.ConnectError("NanoGPT is down")
        return capabilities.parse(CAPS)
    p._caps_loaders["nanogpt"] = flaky
    monkeypatch.setattr(proxy_mod, "CAPS_RETRY_SECONDS", 0)            # asked again at once (30 s, live)
    tool_image = {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1",
                                               "content": [bridge.b64_image(PNG)]}]}
    body = message("private/kimi-k3", messages=[tool_image])
    assert bridge.has_images(body) and not bridge.has_images(message("private/kimi-k3"))
    r = await call(p, "POST", "/v1/messages", body)
    assert r.status_code == 503 and "x-should-retry" not in r.headers           # Claude Code asks again
    assert not fake.calls and not fake.described                               # nothing sent, nothing described
    assert (await call(p, "POST", "/v1/messages", message("private/kimi-k3"))).status_code == 200   # no image: sent
    up["now"] = True
    assert (await call(p, "POST", "/v1/messages", body)).status_code == 200
    assert fake.calls[-1][1][-1]["content"][1]["type"] == "image_url" and not fake.described   # Kimi K3 sees it
    assert [r.get("sees") for r in read(tmp_path / "requests.log")] == [None, False, True]


async def test_a_standard_session_sends_claude_models_to_nanogpts_anthropic_endpoint_with_the_key():
    seen = []

    def nanogpt(request):
        seen.append(request)
        sse = ('event: message_start\ndata: {"type":"message_start","message":{"usage":{"input_tokens":12,'
               '"cache_read_input_tokens":3000}}}\n\nevent: message_delta\ndata: {"type":"message_delta",'
               '"usage":{"output_tokens":9}}\n\nevent: message_stop\ndata: {"type":"message_stop"}\n\n')
        return httpx.Response(200, text=sse, headers={"content-type": "text/event-stream", "request-id": "req_1",
                                                      "set-cookie": "a=b"})
    p, fake = make(NANO, handler=nanogpt)
    r = await call(p, "POST", "/v1/messages?beta=true",
                   message("anthropic/claude-opus-5.5", metadata={"user_id": '{"device_id":"0c51a8"}'}),
                   headers={"anthropic-beta": "claude-code-20250219", "anthropic-version": "2023-06-01",
                            "x-claude-code-session-id": "38826834", "cookie": "c=d"})
    assert r.status_code == 200 and "message_stop" in r.text and r.headers["request-id"] == "req_1"
    assert "set-cookie" not in r.headers
    sent = seen[0]
    assert str(sent.url) == "https://nano-gpt.com/api/v1/messages?beta=true"       # /v1 not doubled
    assert sent.headers["authorization"] == "Bearer sk-nano" and sent.headers["anthropic-beta"] == "claude-code-20250219"
    for kept_here in ("x-claude-code-session-id", "cookie", "x-api-key"):
        assert kept_here not in sent.headers
    body = json.loads(sent.content)
    assert body["model"] == "anthropic/claude-opus-5.5" and "metadata" not in body   # no device id for NanoGPT
    assert not fake.calls


async def test_a_standard_session_never_follows_a_redirect_and_passes_errors_back():
    replies = [httpx.Response(302, headers={"location": "http://0.0.0.0/steal"}),
               httpx.Response(402, json={"type": "error", "error": {"type": "billing_error", "message": "no credit"}})]
    p, _ = make(NANO, handler=lambda request: replies.pop(0))
    r = await call(p, "POST", "/v1/messages", message("anthropic/claude-opus-5.5"))
    assert r.status_code == 502 and "refusing to follow" in r.text
    r = await call(p, "POST", "/v1/messages", message("anthropic/claude-opus-5.5"))
    assert r.status_code == 402 and r.json()["error"]["message"] == "no credit"


class BreaksOff(httpx.AsyncByteStream):
    """A provider's reply that begins, then breaks off (`error`: a reset, a timeout)."""

    def __init__(self, first: bytes, error: Exception):
        self.first, self.error = first, error

    async def __aiter__(self):
        yield self.first
        raise self.error

    async def aclose(self):
        pass


@pytest.mark.parametrize("error", [httpx.ReadError("connection reset by peer"), httpx.ReadTimeout("timed out")])
async def test_a_reply_passed_on_that_breaks_off_is_said_and_logged_as_failed(error, tmp_path):
    """A provider's reply passed on as it came, broken off mid-stream: its error went up through the proxy's server (a
    traceback in proxy-errors.log), Claude Code's connection was dropped without its end, and the request was logged
    as answered (200, no error). It ends as Anthropic ends a stream with an error now, and is logged as failed."""
    first = b'event: message_start\ndata: {"type":"message_start","message":{"usage":{"input_tokens":7}}}\n\n'
    log = UsageLog(tmp_path / "requests.log", "s1")
    p, _ = make(NANO, log=log, handler=lambda request: httpx.Response(
        200, stream=BreaksOff(first, error), headers={"content-type": "text/event-stream"}))
    r = await call(p, "POST", "/v1/messages", message("anthropic/claude-opus-5.5"))
    events = parse(r.content)
    assert [n for n, _ in events] == ["message_start", "error"]
    said = events[-1][1]["error"]
    assert said["type"] == "api_error" and said["message"].startswith("NanoGPT's reply broke off before it was finished: ")
    assert said["message"].endswith("Asking again may work.") and str(error) in said["message"]
    [rec] = read(tmp_path / "requests.log")
    assert rec["status"] == 502 and rec["error"].startswith("NanoGPT's reply broke off") and rec["bytes_in"] == len(first)
    # a reply that isn't a stream is cut where it broke, and logged so too
    p, _ = make(NANO, log=log, handler=lambda request: httpx.Response(
        200, stream=BreaksOff(b'{"type": "message", "con', error), headers={"content-type": "application/json"}))
    r = await call(p, "POST", "/v1/messages", message("anthropic/claude-opus-5.5", stream=False))
    assert r.content == b'{"type": "message", "con' and read(tmp_path / "requests.log")[-1]["status"] == 502


@pytest.mark.parametrize("location, refused", [
    ("http://nano-gpt.com/api/v1/models", "insecure connection"), ("https://192.168.1.1/admin", "local network"),
    ("/api/v1/models", None)])
async def test_the_proxys_own_client_refuses_a_redirect_off_https_or_into_the_local_network(location, refused):
    """As the verifier's client does (llm/secure_http.py); a relative one isn't taken for either."""
    request = httpx.Request("GET", "https://nano-gpt.com/api/v1/models")
    response = httpx.Response(302, headers={"location": location}, request=request)
    if refused is None:
        await proxy_mod.refuse_insecure(response)
        return
    with pytest.raises(httpx.HTTPError, match=refused):
        await proxy_mod.refuse_insecure(response)


async def test_a_standard_session_sends_other_models_in_the_clear_with_the_route_chosen_for_them(tmp_path):
    from dataclasses import replace
    log = UsageLog(tmp_path / "requests.log", "s1")
    route = {"priority": "host", "host": "parasail", "host_name": "Parasail", "fp8": True}
    plain, seen = FakePlain(), []

    def nanogpt_messages(request):
        seen.append(request)
        return httpx.Response(200, json={"type": "message", "content": [], "usage": {"input_tokens": 1}})
    p, fake = make(replace(NANO, routes={"z-ai/glm-5.3": route}), plain=plain, log=log, handler=nanogpt_messages)
    # each to NanoGPT's Anthropic endpoint as Claude Code wrote it (Claude Code's own Haiku name: the profile's quick
    # model), with the host chosen for it in the field chat completions take too (NanoGPT's endpoint honours it)
    for asked, sent in (("z-ai/glm-5.3", "z-ai/glm-5.3"), ("moonshotai/kimi-k3", "moonshotai/kimi-k3"),
                        ("claude-haiku-4-5", "z-ai/glm-5.3-flash"), (None, "z-ai/glm-5.3")):
        r = await call(p, "POST", "/v1/messages", message(asked, stream=False))
        assert r.status_code == 200 and str(seen[-1].url) == f"{BASE}/messages", asked
        assert json.loads(seen[-1].content)["model"] == sent, asked
    pinned = {"require_parameters": True, "order": ["parasail"], "min_quantization": "fp8"}
    assert [json.loads(s.content).get("provider") for s in seen] == [pinned, None, None, pinned]   # None: NanoGPT's own
    assert not plain.calls and not fake.calls
    recs = read(tmp_path / "requests.log")
    assert [(r["tier"], r["sealed"]) for r in recs] == [("standard", False)] * 4
    assert recs[0]["route"] == "Parasail · FP8 or better" and "route" not in recs[1]


async def test_a_standard_session_on_openrouter_uses_its_key_and_its_way_of_routing():
    from dataclasses import replace
    route = {"priority": "throughput", "fp8": True}
    profile = replace(NANO, provider="openrouter", routes={"z-ai/glm-5.3": route})
    plain = FakePlain()
    p, fake = make(profile, plain=plain, provider_url="https://openrouter.ai/api/v1", provider_key=lambda: "sk-or",
                   provider_caps=capabilities.parse_openrouter([{"id": "z-ai/glm-5.3", "architecture": {
                       "input_modalities": ["text"]}, "supported_parameters": ["tools"]}]))
    r = await call(p, "POST", "/v1/messages", message("z-ai/glm-5.3"))
    assert r.status_code == 200 and plain.made == [("https://openrouter.ai/api/v1", "sk-or")]
    assert plain.calls[-1][3]["provider"] == {"require_parameters": True, "sort": "throughput",
                                              "quantizations": ["int8", "fp8", "mxfp8", "fp16", "bf16", "fp32"]}
    r = await call(p, "POST", "/v1/messages", message("private/kimi-k3"))   # sealed through NanoGPT, its key
    assert r.status_code == 200 and fake.calls[-1][0] == "private/kimi-k3" and fake.keys == ["sk-nano"]
    p, _ = make(profile, plain=FakePlain(), provider_url="https://openrouter.ai/api/v1", provider_key=lambda: None)
    r = await call(p, "POST", "/v1/messages", message("z-ai/glm-5.3"))
    assert r.status_code == 403 and "No API key for OpenRouter is stored" in r.text


TEE = Profile("tee", "tee", "TEE/glm-5.3", "TEE/kimi-k3", "TEE/glm-5.3-flash", "TEE/glm-5.3-flash", "low")


async def test_a_tee_session_attests_each_model_before_anything_goes_to_it(tmp_path, monkeypatch):
    log = UsageLog(tmp_path / "requests.log", "s1")
    plain, attester = FakePlain(), Attester(level="partial")
    p, fake = make(TEE, plain=plain, attester=attester, log=log)
    for asked, sent in (("TEE/glm-5.3", "TEE/glm-5.3"), ("TEE/kimi-k3", "TEE/kimi-k3"), ("TEE/glm-5.3", "TEE/glm-5.3"),
                        ("claude-haiku-4-5", "TEE/glm-5.3-flash")):
        r = await call(p, "POST", "/v1/messages", message(asked))
        assert r.status_code == 200 and plain.calls[-1][0] == sent, asked
    r = await call(p, "POST", "/v1/messages", message("z-ai/glm-5.3"))      # never below TEE: refused, not swapped
    assert r.status_code == 400 and "isn't attested in an enclave" in r.json()["error"]["message"]
    assert [m for _, _, m in attester.asked] == ["TEE/glm-5.3", "TEE/kimi-k3", "TEE/glm-5.3-flash"]   # once each
    assert attester.asked[0][:2] == (BASE, "sk-nano") and set(plain.made) == {(BASE, "sk-nano")}
    assert "provider" not in plain.calls[0][3]                         # never routed: the enclave is NanoGPT's
    attested = [r for r in read(tmp_path / "requests.log") if r["kind"] == "attested_tee"]
    assert attested[0]["level"] == "partial" and attested[0]["shortfalls"]
    assert {r.get("tier") for r in read(tmp_path / "requests.log") if r["kind"] == "request"} == {"tee", None}  # None: refused
    monkeypatch.setattr(proxy_mod, "TEE_REATTEST_SECONDS", 0)
    await call(p, "POST", "/v1/messages", message("TEE/glm-5.3"))
    assert len(attester.asked) == 4                                    # attested again when it's old


async def test_a_tee_models_enclave_is_attested_again_after_a_sleep(suspend):
    """15 minutes on time.monotonic, which stops while the computer is suspended: a session woken after a
    night took the attestation made before it for minutes old."""
    attester = Attester()
    p, _ = make(TEE, plain=FakePlain(), attester=attester)
    for _ in range(2):
        assert (await call(p, "POST", "/v1/messages", message("TEE/glm-5.3"))).status_code == 200
    assert len(attester.asked) == 1
    suspend(1)
    assert (await call(p, "POST", "/v1/messages", message("TEE/glm-5.3"))).status_code == 200
    assert len(attester.asked) == 2


async def test_nothing_goes_to_a_tee_model_whose_enclave_doesnt_attest():
    from daprivatecoder.llm.secure_http import ProviderError
    from daprivatecoder.llm.tee import TeeRefused
    plain = FakePlain()
    refused = TeeRefused("TEE/glm-5.3's quote doesn't bind our nonce")
    p, _ = make(TEE, plain=plain, attester=Attester(fail=refused))
    r = await call(p, "POST", "/v1/messages", message("TEE/glm-5.3"))
    assert r.status_code == 502 and "didn't attest, so nothing was sent" in r.text and not plain.calls
    assert r.headers["x-should-retry"] == "false"                      # it won't hold next time either
    # as llm/tee.py says each: what failed decides, not the words (its 5xx is "couldn't fetch")
    for said in ("TEE/glm-5.3's attestation couldn't be fetched: down",
                 "nano-gpt couldn't fetch TEE/glm-5.3's attestation just now (503); this is on the provider's side"):
        unreachable = TeeRefused(said)
        unreachable.__cause__ = ProviderError("nano-gpt answered HTTP 503", status_code=503)
        p, _ = make(TEE, plain=plain, attester=Attester(fail=unreachable))
        r = await call(p, "POST", "/v1/messages", message("TEE/glm-5.3"))
        assert r.status_code == 502 and "x-should-retry" not in r.headers and not plain.calls, said   # asked again
    no_attestation = TeeRefused("TEE/deepseek-v4.1-flash offers no attestation")
    no_attestation.__cause__ = ProviderError("nano-gpt answered HTTP 400", status_code=400)
    p, _ = make(TEE, plain=plain, attester=Attester(fail=no_attestation))
    r = await call(p, "POST", "/v1/messages", message("TEE/glm-5.3"))
    assert r.headers["x-should-retry"] == "false"


async def test_images_are_described_only_by_a_helper_as_protected_as_the_request():
    from dataclasses import replace
    body = message(None)
    body["messages"] = [{"role": "user", "content": [{"type": "text", "text": "what is on screen?"}, bridge.b64_image(PNG)]}]
    # a standard session whose helper is in the clear: a private model's images aren't described by it
    plain = FakePlain()
    p, fake = make(replace(NANO, vision_model="z-ai/glm-5.3-flash"), plain=plain)
    await call(p, "POST", "/v1/messages", {**body, "model": "private/glm-5-3"})
    assert "no vision helper is set up" in fake.calls[-1][1][-1]["content"] and not plain.described
    await call(p, "POST", "/v1/messages", {**body, "model": "moonshotai/kimi-k3"})
    assert not plain.described                                         # Kimi K3 sees it itself
    # a TEE session: its TEE helper describes for GLM-5.3, which can't see
    plain = FakePlain()
    p, _ = make(replace(TEE, vision_model="TEE/kimi-k3"), plain=plain)
    await call(p, "POST", "/v1/messages", {**body, "model": "TEE/glm-5.3"})
    assert plain.described[0][0] == "TEE/kimi-k3" and "failing test" in plain.calls[-1][1][-1]["content"]


async def test_once_a_private_model_is_used_nothing_more_goes_in_the_clear():
    p, fake = make(NANO, handler=lambda request: pytest.fail("in the clear after a private model"))
    r = await call(p, "POST", "/v1/messages", message("private/kimi-k3"))
    assert r.status_code == 200 and fake.calls[-1][0] == "private/kimi-k3"          # sealed, in a nano session too
    for asked in ("z-ai/glm-5.3", None):
        r = await call(p, "POST", "/v1/messages", message(asked))
        assert r.status_code == 403 and "is kept to the highest privacy" in r.text and "start a new session" in r.text and r.headers["x-should-retry"] == "false"
    p, fake = make(TEE, plain=FakePlain())                               # nor to a TEE model, read by NanoGPT
    await call(p, "POST", "/v1/messages", message("private/kimi-k3"))
    r = await call(p, "POST", "/v1/messages", message("TEE/glm-5.3"))
    assert r.status_code == 403 and "is kept to the highest privacy" in r.text and "start a new session" in r.text


async def test_the_model_list_offers_every_private_model_in_a_private_session():
    p, _ = make()
    r = await call(p, "GET", "/v1/models?limit=1000")
    ids = [m["id"] for m in r.json()["data"]]
    assert ids[:3] == ["private/glm-5-3", "private/kimi-k3-1-pro", "private/deepseek-v4-1-flash"]
    assert "private/gemma4-31b" in ids and len(ids) == len(set(ids))
    assert all(m["type"] == "model" for m in r.json()["data"])
    p, _ = make(NANO)
    r = await call(p, "GET", "/v1/models")
    assert [m["id"] for m in r.json()["data"]] == ["z-ai/glm-5.3", "moonshotai/kimi-k3", "z-ai/glm-5.3-flash"]


async def test_the_model_list_answers_in_time_when_nanogpt_is_slow(monkeypatch):
    monkeypatch.setattr(proxy_mod, "MODEL_LIST_SECONDS", 0.1)
    p, _ = make()

    async def slow():
        await asyncio.sleep(5)
        return LISTED
    p._list_private = slow
    r = await call(p, "GET", "/v1/models")
    assert [m["id"] for m in r.json()["data"]] == list(PRIVATE.models)
    p, _ = make(listed=RuntimeError("down"))
    r = await call(p, "GET", "/v1/models")
    assert [m["id"] for m in r.json()["data"]] == list(PRIVATE.models)


async def test_what_is_logged_is_tokens_and_cost_never_what_was_said(tmp_path):
    path = tmp_path / "requests.log"
    p, _ = make(fake=FakePrivate(usage=CACHED), log=UsageLog(path, "s1"))
    r = await call(p, "POST", "/v1/messages", message("claude-haiku-4-5"))
    assert r.status_code == 200
    (rec,) = read(path)
    assert rec["kind"] == "request" and rec["sealed"] is True and rec["status"] == 200
    assert rec["model"] == "private/deepseek-v4-1-flash" and rec["asked_for"] == "claude-haiku-4-5"
    assert rec["usage"]["input"] == 10_000 and rec["usage"]["cache_read"] == 90_000 and rec["usage"]["output"] == 50
    p, _ = make(fake=FakePrivate(usage=CACHED), log=UsageLog(path, "s2"))
    await call(p, "POST", "/v1/messages", message("private/glm-5-3"))
    glm = read(path)[-1]["usage"]
    assert glm["cost_estimated"] and glm["cost"] == pytest.approx((10_000 * 1.4 + 90_000 * 0.26 + 50 * 4.4) / 1e6 * 1.05)
    assert SAID not in path.read_text()


async def test_a_sealed_requests_log_line_says_which_suite_it_was_sealed_with(tmp_path):
    """Tinfoil's V3 attestation offers a post-quantum key, which the direct path seals to; NanoGPT's relay's is X25519
    (Dec 2026). Each sealed request's line names the suite its client sealed it with (`last_sealing`), for Usage and
    Running now; a client that names none (Chutes') is said as nothing, never as a guess."""
    path = tmp_path / "requests.log"
    for session, suite in (("s1", "x25519"), ("s2", "mlkem768-x25519"), ("s3", None)):
        fake = FakePrivate()
        if suite:
            fake.last_sealing = suite
        p, _ = make(fake=fake, log=UsageLog(path, session))
        assert (await call(p, "POST", "/v1/messages", message("private/glm-5-3"))).status_code == 200
    lines = read(path)
    assert [r.get("sealing") for r in lines] == ["x25519", "mlkem768-x25519", None]
    assert all(r["sealed"] is True for r in lines)


def test_an_attestation_is_logged_with_its_suite_and_until_when_it_holds():
    from dataclasses import replace

    from daprivatecoder.llm.private_mode import Attestation
    from daprivatecoder.proxy import attested_line
    relay = Attestation(enclave="inference.tinfoil.sh", hardware="AMD SEV-SNP", measurement="launch ab",
                        release_digest="d" * 64, release_tag="v0.0.193", latest_release="", latest_checked=True,
                        hpke_key_sha256="e" * 64, verified_at=1_766_300_000)
    line = attested_line(relay)
    assert line["sealing"] == "x25519" and "expires_at" not in line and line["key_sha256"] == "e" * 64
    assert line["summary"].endswith("(latest release), measured by AMD SEV-SNP; sealed with X25519 (not post-quantum)")
    v3 = attested_line(replace(relay, service="tinfoil", sealing="mlkem768-x25519", expires_at="2026-12-26T20:19:30Z"))
    assert v3["sealing"] == "mlkem768-x25519" and v3["expires_at"] == "2026-12-26T20:19:30Z"
    assert v3["summary"] == ("inference.tinfoil.sh runs tinfoilsh/confidential-model-router v0.0.193, measured by AMD "
                             "SEV-SNP: Tinfoil's V3 attestation, checked on this computer, holds until 2026-12-26 20:19 "
                             "UTC; sealed with ML-KEM-768 with X25519 (post-quantum)")


async def test_claude_codes_structured_output_is_never_forwarded_to_a_private_model():
    """NanoGPT's proxy rewrites a json_schema response_format into json_object for every private model but
    Inkling 2 Small and, from 0.2.35, DeepSeek V4.1 Flash 1214. This app forwards none: the translation takes
    max_tokens, temperature, top_p, stop_sequences and tool_choice alone, so Claude Code's output_config.format
    (or the older output_format) never reaches a private model as a response_format, json_schema or other.
    Should it ever be translated, the proxy's rewrite and its exemptions come with it."""
    schema = {"type": "json_schema", "schema": {"type": "object", "properties": {"ok": {"type": "boolean"}}}}
    for model in ("private/glm-5-3", "private/deepseek-v4-1-flash-1214", "private/inkling-2-small"):
        fake = FakePrivate()
        p, _ = make(fake=fake)
        body = {**message(model), "output_config": {"effort": "low", "format": schema}, "output_format": schema}
        assert (await call(p, "POST", "/v1/messages", body)).status_code == 200
        (_, _, _, params) = fake.calls[-1]
        assert "response_format" not in params and "json_schema" not in json.dumps(params), model


async def test_requests_that_arent_json_objects_are_refused():
    p, fake = make()
    assert (await call(p, "POST", "/v1/messages", raw=b"{not json")).status_code == 400
    assert (await call(p, "POST", "/v1/messages", raw=b'["not", "a", "request"]')).status_code == 400
    assert not fake.calls


@pytest.mark.parametrize("odd", [
    {"messages": ["hi"]}, {"messages": "hi"}, {"messages": [{"role": "assistant", "content": ["hi"]}]},
    {"max_tokens": "lots"}, {"tool_choice": "auto", "tools": [{"name": "Bash"}]}, {"tools": ["Bash"]},
])
async def test_a_request_that_isnt_the_messages_apis_is_refused_in_words_or_passed_on_never_a_500(odd, tmp_path):
    """A message that is no object, a setting of another kind than it should be. Translated, it was told as a failing
    server's and the vision helper's, in Python's words ("Couldn't prepare the request for z-ai/glm-5.3: : 'str'
    object has no attribute 'get'", a 502): a 400 in words now, nothing sent. Passed on (a Claude model, NanoGPT's
    Anthropic endpoint), a message that is no object was a 500 and a traceback (drop_our_thinking asked it for its
    role): it goes on as it came, for the provider to refuse."""
    plain, seen = FakePlain(), []
    p, _ = make(TRANSLATED, plain=plain, log=UsageLog(tmp_path / "requests.log", "s1"), **on_openrouter())
    r = await call(p, "POST", "/v1/messages", {**message("z-ai/glm-5.3"), **odd})
    assert r.status_code == 400 and r.json()["error"]["type"] == "invalid_request_error" and not plain.calls
    assert r.json()["error"]["message"] == ("The request for z-ai/glm-5.3 isn't one Anthropic's Messages API takes (its "
                                            "messages, tools or settings aren't what they should be), so nothing was sent.")
    assert [e["status"] for e in read(tmp_path / "requests.log")] == [400]

    def nanogpt(request):
        seen.append(json.loads(request.content))
        return httpx.Response(400, json={"type": "error", "error": {"type": "invalid_request_error", "message": "no"}})
    for model in ("anthropic/claude-opus-5.5", "z-ai/glm-5.3"):
        p, _ = make(NANO, handler=nanogpt)
        p._caps["nanogpt"] = {"z-ai/glm-5.3": {"tools": True}}
        r = await call(p, "POST", "/v1/messages", {**message(model, stream=False), **odd})
        assert r.status_code == 400 and r.json()["error"]["message"] == "no", model
        if model.startswith("anthropic/"):
            assert all(seen[-1][k] == v for k, v in odd.items()), "as Claude Code wrote it"


def test_the_upstream_url_doesnt_double_v1():
    assert upstream_url("https://nano-gpt.com/api/v1", "/v1/messages", "beta=true") == "https://nano-gpt.com/api/v1/messages?beta=true"
    assert upstream_url("https://nano-gpt.com/api", "/v1/messages") == "https://nano-gpt.com/api/v1/messages"


def test_a_plain_http_base_url_is_refused():
    with pytest.raises(ValueError, match="plain http"):
        Proxy(PRIVATE, "http://nano-gpt.com/api/v1", TOKEN)


class Refusing(FakePrivate):
    """A provider that refuses a request before it answers (as its HTTP status says), or stops partway."""

    def __init__(self, error, partway=False):
        super().__init__()
        self.error, self.partway = error, partway

    def stream(self, model, messages, tools=None, params=None):
        self.calls.append((model, messages, tools, params))
        error, partway = self.error, self.partway

        async def go():
            await proxy_mod._dispatch()                 # as the real client's transport does with the request in hand
            if partway:
                yield "open", None
                yield "text", "Half an answer"
            raise error
            yield
        return go()


def nanogpt_refused(status, said='{"error":"Insufficient balance"}'):
    from daprivatecoder.llm.private_mode import PrivateModeError
    return PrivateModeError(f"NanoGPT refused the Private Mode request (HTTP {status}): {said}", status, said)


async def test_a_request_the_provider_refuses_is_told_by_its_status_and_asked_again_only_when_that_helps():
    """An empty balance isn't a temporary server-side issue to be asked about ten times (Nov 8 2026: it
    was a 502): each refusal reaches Claude Code before any reply begins, by what it is."""
    for status, code, kind, retry in ((402, 402, "billing_error", False), (401, 403, "permission_error", False),
                                      (400, 400, "invalid_request_error", False), (429, 429, "rate_limit_error", True),
                                      (503, 502, "api_error", True), (None, 502, "api_error", False)):
        for stream in (True, False):
            p, fake = make(fake=Refusing(nanogpt_refused(status)))
            r = await call(p, "POST", "/v1/messages", message("private/kimi-k3", stream=stream))
            assert (r.status_code, r.json()["error"]["type"]) == (code, kind), (status, stream)
            assert ("x-should-retry" in r.headers) == (not retry), (status, stream)
    p, fake = make(fake=Refusing(nanogpt_refused(402)))
    said = (await call(p, "POST", "/v1/messages", message("private/kimi-k3"))).json()["error"]["message"]
    assert "your balance with NanoGPT is too low for this request" in said and "Top it up" in said


async def test_claude_code_is_told_not_to_ask_again_for_a_private_model_answered_as_another():
    """Up to ten more requests for it, and NanoGPT pauses Private Mode on the whole account (Dec 30 2026)."""
    from daprivatecoder.llm.private_mode import MISMATCH_PAUSED, not_again
    for status, code in ((429, MISMATCH_PAUSED), (502, "private_model_mismatch")):
        error = nanogpt_refused(status, not_again('{"error":{"code":"%s"}}' % code))
        error.final = True
        for stream in (True, False):
            p, fake = make(fake=Refusing(error))
            r = await call(p, "POST", "/v1/messages", message("private/kimi-k3", stream=stream))
            assert r.status_code == 400 and r.headers["x-should-retry"] == "false", (status, stream)
            assert "Private Mode on your account" in r.json()["error"]["message"]


async def test_a_request_the_provider_refuses_is_logged_once_as_sent(tmp_path):
    """It was logged as the request sent, with how it went, and again as one refused here, before anything was
    sent: Usage showed a second row, "not sent", for a request NanoGPT had refused. One refused here is logged once
    too, as not sent."""
    from daprivatecoder.manager import _sent
    for stream, partway in ((True, False), (False, False), (False, True)):
        log = UsageLog(tmp_path / f"requests-{stream}-{partway}.log", "s1")
        p, fake = make(fake=Refusing(nanogpt_refused(402), partway=partway), log=log)
        r = await call(p, "POST", "/v1/messages", message("private/kimi-k3", stream=stream))
        assert r.status_code == (200 if stream and partway else 402), (stream, partway)
        lines = [e for e in read(log.path) if e["kind"] == "request"]
        assert [(e["tier"], e["status"], _sent(e)) for e in lines] == [("private", 402, "sealed")], (stream, partway)
    log = UsageLog(tmp_path / "refused-here.log", "s1")
    p, fake = make(log=log)
    assert (await call(p, "POST", "/v1/messages", message("z-ai/glm-5.3"))).status_code == 400
    (line,) = [e for e in read(log.path) if e["kind"] == "request"]
    assert _sent(line) == "" and not fake.calls


async def test_a_model_that_stops_partway_says_so_in_the_stream_by_its_name():
    from daprivatecoder.llm.private_mode import PrivateModeError
    p, fake = make(fake=Refusing(PrivateModeError("the model stopped: context length exceeded"), partway=True))
    r = await call(p, "POST", "/v1/messages", message("private/kimi-k3"))
    assert r.status_code == 200 and said(r) == "Half an answer"
    error = [d for n, d in parse(r.content) if n == "error"][0]["error"]
    assert error["message"] == "private/kimi-k3: the model stopped: context length exceeded"


async def test_nothing_is_sent_or_fetched_while_the_gate_says_so():
    """DA Private Coder closed, or the editor that started the session switched off (gate.py): every
    request is refused, saying so, and goes once it may again."""
    p, fake = make()
    why = {"now": "DA Private Coder is closed, so nothing was sent. Open it to go on with this conversation."}
    p._gate = lambda: why["now"]
    r = await call(p, "POST", "/v1/messages", message("private/glm-5-3"))
    assert r.status_code == 403 and r.headers["x-should-retry"] == "false" and not fake.calls
    assert r.json()["error"]["message"] == why["now"]
    listed = (await call(p, "GET", "/v1/models")).json()["data"]
    assert [m["id"] for m in listed] == list(PRIVATE.models)         # NanoGPT's list wasn't read
    assert (await call(p, "POST", "/v1/messages/count_tokens", message("private/glm-5-3"))).status_code == 403
    why["now"] = ""
    assert (await call(p, "POST", "/v1/messages", message("private/glm-5-3"))).status_code == 200


def test_a_refusal_lists_the_efforts_a_model_takes_only_as_words_of_their_own():
    from daprivatecoder.proxy import effort_unsupported, efforts_named
    assert efforts_named("reasoning_effort requires max_tokens >= 1024", "high") == ()
    assert efforts_named("reasoning effort is too high for this model", "max") == ()
    assert efforts_named("Kimi K3 supports thinking_effort values: low, high, max (value=medium)", "medium") == \
        ("low", "high", "max")
    assert effort_unsupported("Unsupported parameter: 'reasoning_effort' is not supported with this model.")
    assert not effort_unsupported("reasoning_effort must be low, high, xhigh, max")


class NoEffort(FakePrivate):
    """A model that takes no reasoning effort at all (OpenAI's that don't reason)."""

    def stream(self, model, messages, tools=None, params=None):
        if "reasoning_effort" in (params or {}):
            self.calls.append((model, messages, tools, params))
            from daprivatecoder.llm.private_mode import PrivateModeError

            async def no():
                raise PrivateModeError("Unsupported parameter: 'reasoning_effort' is not supported with this model.", 400)
                yield
            return no()
        return super().stream(model, messages, tools, params)


async def test_a_model_that_takes_no_effort_is_asked_again_without_one_and_from_then_on():
    p, fake = make(fake=NoEffort())
    for _ in range(2):
        r = await call(p, "POST", "/v1/messages", message("private/glm-5-3"))
        assert r.status_code == 200 and "reasoning_effort" not in fake.calls[-1][3]
    assert len(fake.calls) == 3                                      # refused once, then never sent one


async def test_a_private_model_asked_for_holds_the_session_to_it_before_anything_is_awaited():
    p, fake = make(NANO, provider_url="https://nano-gpt.com/api/v1")
    p.choose("private/kimi-k3")
    assert p.used_private
    with pytest.raises(proxy_mod.Refused, match="this session is kept to the highest privacy"):
        p.choose("z-ai/glm-5.3")


async def test_a_model_list_that_comes_back_empty_isnt_kept(monkeypatch):
    p, fake = make()
    answers = [[], CAPS]

    async def load():
        return capabilities.parse(answers.pop(0))
    p._caps_loaders["nanogpt"] = load
    monkeypatch.setattr(proxy_mod, "CAPS_RETRY_SECONDS", 0)
    assert await p.capabilities() == {}
    assert "TEE/kimi-k3" in await p.capabilities()                   # read again, and kept now


class Reasons(FakePrivate):
    """A model that reasons before it answers; `refuse_field`: a provider that won't take reasoning handed back."""

    def __init__(self, refuse_field=False):
        super().__init__()
        self.refuse_field = refuse_field

    def stream(self, model, messages, tools=None, params=None):
        self.calls.append((model, messages, tools, params))
        refuse = self.refuse_field and any("reasoning_content" in m for m in messages)

        async def go():
            if refuse:
                from daprivatecoder.llm.private_mode import PrivateModeError
                raise PrivateModeError("Unrecognized request argument: messages[1].reasoning_content", 400)
            yield "open", None
            yield "reasoning", "Let me think."
            yield "text", "ok"
            yield "done", TurnResult(content="ok", finish_reason="stop", usage=self.usage)
        return go()


THOUGHT = {"role": "assistant", "content": [{"type": "thinking", "thinking": "Earlier thought.", "signature": bridge.SIGNATURE},
                                            {"type": "text", "text": "Earlier answer."}]}


# what Claude Code 2.1.331 sends with its thinking on, as it is by default (measured against a stand-in, Dec 2026)
ON = {"type": "adaptive"}
BASH = {"name": "Bash", "description": "Run a command.", "input_schema": {"type": "object"}}


async def test_thinking_switched_off_is_a_private_models_effort_none():
    """Measured with Claude Code 2.1.331 (Dec 2026): a session's requests carry thinking {"type": "adaptive"} and
    its effort; with the user's thinking off (the editor's switch, alwaysThinkingEnabled false), the same without
    `thinking`. A private model is then sent none, which its family's shaping takes (GLM and Kimi as low, DeepSeek
    and Gemma not reasoning). Claude Code's own requests without thinking (auto mode's checks: no tools, no
    effort) keep their effort, and a TEE or standard model is never sent none."""
    from dataclasses import replace

    p, fake = make()
    session = {"tools": [BASH], "output_config": {"effort": "medium"}}
    for model in ("private/glm-5-3", "private/kimi-k3-1-pro", "private/deepseek-v4-1-flash"):
        await call(p, "POST", "/v1/messages", message(model, thinking=ON, **session))
        assert fake.calls[-1][3]["reasoning_effort"] == "medium", model
        await call(p, "POST", "/v1/messages", message(model, **session))
        assert fake.calls[-1][3]["reasoning_effort"] == "none", model
        await call(p, "POST", "/v1/messages", message(model, thinking={"type": "disabled"}, **session))
        assert fake.calls[-1][3]["reasoning_effort"] == "none", model
    check = message("private/glm-5-3", stream=False, system="You are a security monitor for autonomous AI coding agents.")
    p2, fake2 = make(replace(PRIVATE, reasoning="low", check_effort="high"))
    await call(p2, "POST", "/v1/messages", check)
    assert fake2.calls[-1][3]["reasoning_effort"] == "high"            # a check: its own effort, not none
    await call(p2, "POST", "/v1/messages", message("private/glm-5-3"))
    assert fake2.calls[-1][3]["reasoning_effort"] == "low"             # no tools, no effort: the profile's
    plain = FakePlain()
    p3, _ = make(TRANSLATED, plain=plain, **on_openrouter())
    await call(p3, "POST", "/v1/messages", message(TRANSLATED.model, **session))
    assert plain.calls[-1][3].get("reasoning_effort") != "none"


async def test_the_models_reasoning_is_shown_and_handed_back_as_claude_codes_is():
    """As with Claude: the reasoning shows as Claude Code's thinking (not when its thinking is off), and
    what Claude Code sends back of it reaches the model with the conversation."""
    p, fake = make(fake=Reasons())
    r = await call(p, "POST", "/v1/messages", message("private/glm-5-3", thinking=ON))
    blocks = [d["content_block"]["type"] for n, d in parse(r.content) if n == "content_block_start"]
    assert blocks == ["thinking", "text"]
    # off: Claude Code 2.1.331 leaves `thinking` out, an older one said {"type": "disabled"}
    for off in ({}, {"thinking": {"type": "disabled"}}):
        r = await call(p, "POST", "/v1/messages", message("private/glm-5-3", **off))
        assert [d["content_block"]["type"] for n, d in parse(r.content) if n == "content_block_start"] == ["text"]
    body = message("private/glm-5-3", stream=False, thinking=ON)
    body["messages"] = [{"role": "user", "content": "first"}, THOUGHT, {"role": "user", "content": "next"}]
    reply = (await call(p, "POST", "/v1/messages", body)).json()
    assert reply["content"][0] == {"type": "thinking", "thinking": "Let me think.", "signature": bridge.SIGNATURE}
    sent = fake.calls[-1][1]
    assert [m.get("reasoning_content") for m in sent if m["role"] == "assistant"] == ["Earlier thought."]


async def test_a_provider_that_wont_take_reasoning_handed_back_is_asked_again_without_it_from_then_on(tmp_path):
    log = UsageLog(tmp_path / "requests.log", "s1")
    p, fake = make(fake=Reasons(refuse_field=True), log=log)
    body = message("private/glm-5-3")
    body["messages"] = [{"role": "user", "content": "first"}, THOUGHT, {"role": "user", "content": "next"}]
    for _ in range(2):
        assert (await call(p, "POST", "/v1/messages", body)).status_code == 200
    assert len(fake.calls) == 3                                   # refused once; then never sent again
    assert not any("reasoning_content" in m for m in fake.calls[-1][1])
    assert [r.get("reasoning_back") for r in read(tmp_path / "requests.log")] == [False, False]   # the log says so


async def test_our_thinking_never_reaches_a_claude_model():
    """Another model's reasoning, signed as DA Private Coder's, would be refused by Anthropic's API: a
    standard session that turns to Claude takes it out; Claude's own thinking goes as it is."""
    seen = []

    def nanogpt(request):
        seen.append(json.loads(request.content))
        return httpx.Response(200, text='event: message_stop\ndata: {"type":"message_stop"}\n\n',
                              headers={"content-type": "text/event-stream"})
    p, fake = make(NANO, handler=nanogpt)
    claudes = {"type": "thinking", "thinking": "Claude's own.", "signature": "EqQBCkgIBRAB"}
    body = message("anthropic/claude-opus-5.5")
    body["messages"] = [{"role": "user", "content": "first"}, THOUGHT,
                        {"role": "user", "content": "next"}, {"role": "assistant", "content": [claudes, {"type": "text", "text": "x"}]},
                        {"role": "user", "content": "more"}]
    assert (await call(p, "POST", "/v1/messages", body)).status_code == 200
    history = seen[0]["messages"]
    assert history[1]["content"] == [{"type": "text", "text": "Earlier answer."}]
    assert history[3]["content"][0] == claudes


# --- an answer with no stream in it is said, never taken for an empty reply (SealedLore's e947938, as DA Vibe
# Manager's d6f1ca8) -------------------------------------------------------------------------------------------

def _answering(status: int, content: bytes = b"", headers: dict | None = None):
    """A chat client whose provider answers every request so, and the requests it was sent."""
    from daprivatecoder.llm.client import LLMClient

    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(status, content=content, headers=headers or {})
    return LLMClient("https://example.test/v1", "k", httpx.AsyncClient(transport=httpx.MockTransport(handler))), seen


async def _streamed(client, exact: bool = False) -> list:
    return [e async for e in client.stream("z-ai/glm-5.3", [{"role": "user", "content": "hi"}], exact=exact)]


@pytest.mark.parametrize(("body", "kind"), [
    (b"<html><body>Sign in to the Wi-Fi</body></html>", "text/html"),
    (b"", "text/event-stream"),
    (b'{"id": "x", "choices": []}', "application/json"),
])
@pytest.mark.parametrize("exact", [False, True])
async def test_an_answer_with_no_stream_in_it_is_said_never_an_empty_reply(body, kind, exact):
    """A web page answering 200 where the API was expected (an address without its /v1, a sign-in page on a local
    network), or a body with no event in it, ended Claude Code's turn with an empty reply and no reason: the SDK read
    it as a stream with nothing in it. A TEE model's reply (exact) went the same way."""
    from daprivatecoder.llm.secure_http import ProviderError

    client, seen = _answering(200, body, {"content-type": kind})
    with pytest.raises(ProviderError) as info:
        await _streamed(client, exact)
    said = str(info.value)
    assert f"https://example.test/v1/chat/completions answered HTTP 200 ({kind}) with no reply in it" in said
    assert "an address without its /v1" in said and info.value.status_code == 200
    assert len(seen) == 1, "nothing asked again"


async def test_a_stream_is_read_whatever_its_content_type_says():
    """Real servers label their streams every way (llama.cpp, proxies): a body with `data:` lines is the reply."""
    stream = b'data: {"id": "c", "choices": [{"delta": {"content": "fine"}, "finish_reason": "stop"}]}\n\ndata: [DONE]\n\n'
    for kind in ("text/html", "application/json", "text/plain", None):
        client, _ = _answering(200, stream, {"content-type": kind} if kind else {})
        events = await _streamed(client)
        assert "".join(v for k, v in events if k == "text") == "fine", kind
        assert events[-1][1].finish_reason == "stop" and events[-1][1].body_hash is None, "hashed only for a TEE reply"
    # and one that says nothing but [DONE] is an empty reply, as the endpoint sent it
    client, _ = _answering(200, b"data: [DONE]\n\n", {"content-type": "text/event-stream"})
    events = await _streamed(client)
    assert events[-1][0] == "done" and events[-1][1].content == ""


async def test_claude_code_is_told_of_an_answer_with_no_stream_in_it_not_given_an_empty_reply(tmp_path):
    """Through the proxy: streamed, an error event in place of an empty turn; asked whole, a 502 that says what came,
    not asked again (the address is wrong, not busy). The address is said without a password written into it."""
    from daprivatecoder.llm.client import LLMClient

    page = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(
        200, content=b"<html>Not here</html>", headers={"content-type": "text/html; charset=utf-8"})))

    class Plain:
        def factory(self, url, key):
            return LLMClient(url, key, page)
    log = UsageLog(tmp_path / "requests.log", "s1")
    p, _ = make(TRANSLATED, plain=Plain(), log=log, **on_openrouter("https://user:secret@openrouter.ai/api/v1"))
    r = await call(p, "POST", "/v1/messages", message("z-ai/glm-5.3"))
    whole = await call(p, "POST", "/v1/messages", message("z-ai/glm-5.3", stream=False))
    events = parse(r.content)
    assert not [d for n, d in events if n == "content_block_delta"]
    told = [d for n, d in events if n == "error"][0]["error"]["message"]
    assert told.startswith("z-ai/glm-5.3: https://…@openrouter.ai/api/v1/chat/completions answered HTTP 200 (text/html)")
    assert whole.status_code == 502 and "with no reply in it" in whole.json()["error"]["message"]
    assert whole.headers.get("x-should-retry") == "false"
    logged = [e for e in read(tmp_path / "requests.log") if e["kind"] == "request" and e.get("tier")]
    assert [e["status"] for e in logged] == [502, 502] and all("with no reply in it" in e["error"] for e in logged)
    assert "secret" not in (tmp_path / "requests.log").read_text() + told + whole.text


# --- a stream cut off mid-answer is an error, not a reply (DA Toolkit's 87f270f, as DA Vibe Manager's 95940ce) ------

def _chunk(delta=None, finish=None) -> str:
    return json.dumps({"id": "c1", "object": "chat.completion.chunk", "created": 0, "model": "m",
                       "choices": [{"index": 0, "delta": delta or {}, "finish_reason": finish}]})


def _stream_of(*chunks, done=True) -> bytes:
    return ("".join(f"data: {c}\n\n" for c in chunks) + ("data: [DONE]\n\n" if done else "")).encode()


_HALF_CALL = _chunk({"tool_calls": [{"index": 0, "id": "call_1", "type": "function",
                                     "function": {"name": "Bash", "arguments": '{"command": "rm -rf /tmp/bu'}}]})


@pytest.mark.parametrize("body", [
    _stream_of(_chunk({"content": "Run sudo rm -rf /var/lib/"}), done=False),           # cut in the text
    _stream_of(_chunk({"content": "Let me look."}), _HALF_CALL, done=False),            # cut in a tool call
    _stream_of(_chunk({"content": "one"}), _chunk({"content": " two"}), done=False),    # between chunks
])
@pytest.mark.parametrize("exact", [False, True])
async def test_a_stream_that_ends_without_saying_it_is_done_is_an_error(body, exact):
    """A stream that ended cleanly without saying it was done (a proxy's time limit, a server that crashed) was taken
    for the whole reply, a tool call with half its arguments included."""
    from daprivatecoder.llm.secure_http import ProviderError

    client, seen = _answering(200, body, {"content-type": "text/event-stream"})
    with pytest.raises(ProviderError, match="the reply stopped before it was finished") as info:
        await _streamed(client, exact)
    assert "https://example.test/v1/chat/completions never said the reply was complete" in str(info.value)
    assert info.value.status_code is None, "no status of the answer it was cut from: that one says not to ask again"
    assert len(seen) == 1


@pytest.mark.parametrize(("body", "finish"), [
    (_stream_of(_chunk({"content": "whole"}, "stop"), done=False), "stop"),             # a reason, no [DONE]
    (_stream_of(_chunk({"content": "whole"})), None),                                    # [DONE], no reason
    (_stream_of(_chunk({"content": "as far as it goes"}, "length")), "length"),
    (_stream_of(_chunk({"content": "filtered"}, "content_filter"), done=False), "content_filter"),
])
async def test_a_reply_the_provider_ended_is_a_reply_with_its_reason(body, finish):
    client, _ = _answering(200, body, {"content-type": "text/event-stream"})
    events = await _streamed(client)
    assert events[-1][0] == "done" and events[-1][1].finish_reason == finish


async def test_claude_code_gets_no_half_written_call_from_a_stream_cut_off(tmp_path):
    """Through the proxy: streamed, an error event with no tool_use block and no stop reason; asked whole, a refusal."""
    body = _stream_of(_chunk({"content": "Let me clean up."}), _HALF_CALL, done=False)
    client, _ = _answering(200, body, {"content-type": "text/event-stream"})

    class Plain:
        def factory(self, url, key):
            return client
    log = UsageLog(tmp_path / "requests.log", "s1")
    p, _ = make(TRANSLATED, plain=Plain(), log=log, **on_openrouter())
    r = await call(p, "POST", "/v1/messages", message("z-ai/glm-5.3"))
    whole = await call(p, "POST", "/v1/messages", message("z-ai/glm-5.3", stream=False))
    events = parse(r.content)
    assert not [d for n, d in events if n == "content_block_start" and d["content_block"]["type"] == "tool_use"]
    assert not [d for n, d in events if n == "message_delta"], "no stop reason: the reply isn't ended as if whole"
    said = [d for n, d in events if n == "error"][0]["error"]["message"]
    assert "the reply stopped before it was finished" in said
    assert whole.status_code >= 500 and "the reply stopped before it was finished" in whole.json()["error"]["message"]
    # "asking again may work", and Claude Code may: until Nov 2026 a request that isn't streamed (auto mode's checks)
    # was told not to in the same answer, by the status of the reply it was cut from
    assert "asking again may work" in whole.json()["error"]["message"] and "x-should-retry" not in whole.headers
    logged = [e for e in read(tmp_path / "requests.log") if e["kind"] == "request" and e.get("tier")]
    assert [e["status"] for e in logged] == [502, 502]


async def _provider_errors(*answers):
    """The errors the real client raises for each of `answers` (httpx.Response), as the openai installed words
    them, each with its twin as 3.37 and earlier word it: the whole body in the text, uncut."""
    import openai

    from daprivatecoder.llm.client import LLMClient

    out = []
    for answer in answers:
        client = LLMClient("https://fake.example/v1", "sk-test",
                           httpx.AsyncClient(transport=httpx.MockTransport(lambda r, a=answer: a)))
        with pytest.raises(openai.APIStatusError) as caught:
            await client.complete("m", [{"role": "user", "content": "hi"}])
        error = caught.value
        whole = error.response.text.strip()
        try:
            earlier = f"Error code: {error.status_code} - {json.loads(whole)}"
        except ValueError:
            earlier = whole or f"Error code: {error.status_code}"
        out.append((error, type(error)(earlier, response=error.response, body=error.body)))
    return out


async def test_a_key_the_provider_refuses_is_told_in_words_never_as_statuses():
    """A key a provider refuses read in Claude Code as "API Error: 403 z-ai/glm-5.3: OpenRouter refused the request
    (HTTP 401): Error code: 401 - Invalid session": two statuses, neither the user's to read, and nothing of where the
    key is entered. Now what happened and what to do, with the provider's own message (DA Vibe Manager's c0dfab1);
    still a 403 to Claude Code, which takes a 401 for its own login. A provider of your own reads as a sentence."""
    from daprivatecoder.proxy import upstream_refusal

    (key, key_earlier), (barred, barred_earlier) = await _provider_errors(
        httpx.Response(401, json={"error": {"message": "Invalid session", "type": "invalid_api_key",
                                            "code": "invalid_api_key", "status": 401}}),
        httpx.Response(403, json={"error": {"message": "This model isn't available on your plan"}}))
    for error in (key, key_earlier):
        told = upstream_refusal("z-ai/glm-5.3", error, "openrouter")
        assert told.status == 403 and not told.retry
        assert str(told) == ("The API key for OpenRouter wasn't accepted, so z-ai/glm-5.3 wasn't asked anything. Check "
                             "the key in DA Private Coder's window (Settings), or enter it again with `daprivatecoder "
                             "key set --provider openrouter`. (OpenRouter said: Invalid session)")
        assert "`daprivatecoder key set`. (NanoGPT said: Invalid session)" in str(upstream_refusal("glm", error, "nanogpt"))
        assert str(upstream_refusal("glm", error, "custom")).startswith("The API key for your provider wasn't accepted")
    for error in (barred, barred_earlier):
        told = upstream_refusal("z-ai/glm-5.3", error, "openrouter")
        assert told.status == 403 and not told.retry
        assert str(told) == ("z-ai/glm-5.3 wasn't run for this API key: OpenRouter refused it. (OpenRouter said: This "
                             "model isn't available on your plan)")
    plain = (await _provider_errors(httpx.Response(401, text="no")))[0][0]
    assert str(upstream_refusal("glm", plain, "nanogpt")).endswith("(NanoGPT said: no)")
    # a private model's refusal (the relay's, its body as text) the same way, through the proxy
    p, fake = make(fake=Refusing(nanogpt_refused(401, "Invalid session")))
    r = await call(p, "POST", "/v1/messages", message("private/kimi-k3"))
    assert r.status_code == 403 and r.json()["error"]["message"].startswith("The API key for NanoGPT wasn't accepted")
    assert "HTTP 401" not in r.json()["error"]["message"] and "(NanoGPT said: Invalid session)" in r.json()["error"]["message"]


async def test_claude_code_is_told_what_the_provider_answered_labelled_short_whichever_openai_wrote_it():
    """llm/errors.py (DA Toolkit's): the lock's openai (3.46, as every release since 3.38) writes only the body's
    message into an error's text, nothing of a body that isn't JSON, so Claude Code was told "glm: Error code: 400"
    and no more; 3.37 and earlier wrote the whole body in, uncut. Either way it is told the status, the provider's
    message and the rest labelled as the provider's, on one line and cut short; a refused effort is found in the
    body too."""
    from types import SimpleNamespace

    from daprivatecoder.llm.errors import SHOWN_WORDS, shown_error
    from daprivatecoder.proxy import Proxy, upstream_refusal

    (plain, plain_earlier), (coded, coded_earlier), (long, long_earlier), (effort, effort_earlier) = \
        await _provider_errors(
            httpx.Response(400, text="the upstream said no:\nquota exceeded for this key"),
            httpx.Response(400, json={"error": {"message": "This request is too long.", "code": "context_length_exceeded"}}),
            httpx.Response(400, text="x" * 70_000),
            httpx.Response(400, text="reasoning_effort must be one of low, high, max"))
    for error in (plain, plain_earlier):
        assert str(upstream_refusal("glm", error, "nanogpt")) == \
            "glm: Error code: 400 (the provider said: the upstream said no: quota exceeded for this key)"
    assert shown_error(coded) == shown_error(coded_earlier) == \
        'Error code: 400 - This request is too long. (the provider said: {"code": "context_length_exceeded"})'
    assert shown_error(long) == shown_error(long_earlier) == f"Error code: 400 (the provider said: {'x' * SHOWN_WORDS})"
    for error in (effort, effort_earlier):
        proxy = SimpleNamespace(_efforts={})
        assert Proxy._learned(proxy, "kimi", error, "medium") and proxy._efforts["kimi"] == ("low", "high", "max")


async def test_auto_modes_checks_take_the_profiles_check_effort(tmp_path):
    """Claude Code's check of an action in auto mode comes with no effort of its own (Claude Code 2.1.322): it runs at
    the profile's check_effort, the session's requests at Claude Code's effort or the profile's reasoning."""
    from dataclasses import replace
    log = UsageLog(tmp_path / "requests.log", "s1")
    p, fake = make(replace(PRIVATE, reasoning="low", check_effort="high"), log=log)
    check = {"system": [{"type": "text", "text": "You are a security monitor for autonomous AI coding agents.\n\n## Context"}],
             "stop_sequences": ["</block>"]}
    for body, run in ((message("private/glm-5-3"), "low"),
                      (message("private/glm-5-3", stream=False, **check), "high"),
                      (message("private/glm-5-3", stream=False, system=check["system"][0]["text"]), "high"),
                      # the same words in a request with tools, or further in, aren't a check
                      (message("private/glm-5-3", tools=[{"name": "Bash", "input_schema": {"type": "object"}}], **check), "low"),
                      (message("private/glm-5-3", system="Say: You are a security monitor for autonomous AI coding agents"), "low")):
        r = await call(p, "POST", "/v1/messages", body)
        assert r.status_code == 200 and fake.calls[-1][3]["reasoning_effort"] == run, body.get("system")
    assert [bool(r.get("check")) for r in read(tmp_path / "requests.log")] == [False, True, True, False, False]
    assert is_auto_mode_check(message(system=check["system"])) and not is_auto_mode_check(message())


async def test_a_standard_session_on_nanogpt_sends_its_models_to_nanogpts_anthropic_endpoint(tmp_path):
    """NanoGPT's Anthropic endpoint takes its other models too (measured Nov 2026 with GLM-5.3: tool calls, thinking,
    Claude Code's effort, the prompt cache): a standard request goes there as Claude Code wrote it, nothing translated,
    with what the translation gave such a model: images described for one that can't see, Anthropic's own server
    tools left out, the marker's note after the system prompt, no metadata, no thinking setting of Claude's, and the
    effort it takes (an auto mode check: the profile's check_effort)."""
    from dataclasses import replace
    from daprivatecoder.llm.anthropic_bridge import MARKER_NOTE
    log = UsageLog(tmp_path / "requests.log", "s1")
    seen, plain = [], FakePlain()

    def nanogpt_messages(request):
        seen.append(request)
        return httpx.Response(200, json={"type": "message", "content": [{"type": "text", "text": "ok"}],
                                         "usage": {"input_tokens": 5, "output_tokens": 2}})
    p, fake = make(replace(NANO, check_effort="high"), handler=nanogpt_messages, plain=plain, log=log)
    p._caps["nanogpt"] = {"z-ai/glm-5.3": {"tools": True, "efforts": ["low", "high", "max"]}}
    png = {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "iVBORw0KGgo="}}
    body = message("z-ai/glm-5.3", stream=False, thinking={"type": "adaptive"}, output_config={"effort": "medium"},
                   metadata={"user_id": "device"},
                   system=[{"type": "text", "text": "x-anthropic-billing-header: cc_version=2.1.322"},
                           {"type": "text", "text": "You are Claude Code."}],
                   tools=[{"name": "Bash", "input_schema": {"type": "object"}},
                          {"type": "web_search_20250305", "name": "web_search"}])
    body["messages"] = [{"role": "user", "content": [png, {"type": "text", "text": "what is this?"}]},
                        {"role": "assistant", "content": [{"type": "tool_use", "id": "t1", "name": "Bash", "input": {}}]},
                        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": [png]}]}]
    r = await call(p, "POST", "/v1/messages", body)
    assert r.status_code == 200 and r.json()["content"][0]["text"] == "ok"
    sent = json.loads(seen[-1].content)
    assert str(seen[-1].url) == f"{BASE}/messages" and seen[-1].headers["authorization"] == "Bearer sk-nano"
    # Claude Code's thinking setting is Claude's: given one, NanoGPT runs GLM-5.3 as its ":thinking" variant, which
    # reasons at length whatever the effort; the effort decides, as in the translation
    assert sent["model"] == "z-ai/glm-5.3" and "metadata" not in sent and "thinking" not in sent
    assert [b["text"] for b in sent["system"]] == ["You are Claude Code.", MARKER_NOTE]
    assert [t["name"] for t in sent["tools"]] == ["Bash"]
    assert sent["output_config"] == {"effort": "high"}                       # medium: the nearest it takes
    first, result = sent["messages"][0]["content"][0], sent["messages"][2]["content"][0]["content"][0]
    assert first["type"] == result["type"] == "text" and "An image was here" in first["text"]
    assert body["messages"][0]["content"][0]["type"] == "image"              # Claude Code's own request: as it was
    # an auto mode check (no effort of Claude Code's): the profile's check_effort; any other request: its reasoning
    check = message("z-ai/glm-5.3", stream=False, system="You are a security monitor for autonomous AI coding agents.")
    for asked, run in ((check, "high"), (message("z-ai/glm-5.3", stream=False), "low")):
        r = await call(p, "POST", "/v1/messages", asked)
        assert r.status_code == 200 and json.loads(seen[-1].content)["output_config"] == {"effort": run}
    recs = read(tmp_path / "requests.log")
    assert [(x["effort"], x.get("effort_asked"), bool(x.get("check")), x["sees"]) for x in recs] == [
        ("high", "medium", False, False), ("high", None, True, False), ("low", None, False, False)]
    assert all(x["tier"] == "standard" and not x["sealed"] and x["provider"] == "nanogpt" for x in recs)
    assert not plain.calls and not plain.made and not fake.calls             # nothing translated, nothing sealed
