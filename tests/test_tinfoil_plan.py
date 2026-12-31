"""A Tinfoil Pro or Ultra plan as a provider: Tinfoil's own proxy (tinfoil_helper.py), only the pinned program, installed,
signed in, started and stopped from the window, one for every session; its sign-in, a plan's and never API credits; and each request sealed here to the
router attested through it (llm/tinfoil_plan.py), with no key of the user's. A program of the test's own stands in for
Tinfoil's, and no request leaves this computer."""

import asyncio
import hashlib
import json
import os
import socket
import subprocess
import sys
import threading
import time
from dataclasses import replace

import httpx
import pytest

from daprivatecoder import config, manager, providers, proxy, tinfoil_helper
from daprivatecoder.config import Profile
from daprivatecoder.llm import tinfoil_plan
from daprivatecoder.llm.private_mode import PrivateModeError, Verified
from daprivatecoder.proxy import upstream_refusal
from daprivatecoder.server import create_app
from daprivatecoder.tinfoil_helper import (CREDITS, FAILED, OFF, PLAN, RUNNING, STARTING, HelperError, ProxyOff, Runner,
                                           Running, Shared)

from test_proxy import call, make, message
from test_sealed_providers import TINFOIL_CAPS, FakeSealed
from test_window import TOKEN as WINDOW_TOKEN
from test_window import call as window_call

ON_PLAN = Profile("private", "private", "glm-5-3", "kimi-k3-1-pro", "deepseek-v4-1-flash", "", "low",
                  provider="tinfoil-plan")

# what stands in for Tinfoil's proxy: its commands, /healthz, and what each request carried
PROGRAM = '''#!%s
import http.server, json, os, sys, time
args = sys.argv[1:]
kept = os.environ["TINFOIL_PROXY_AUTH_FILE"]
mode = open(kept + ".mode").read() if os.path.exists(kept + ".mode") else ""
page = "https://dash.tinfoil.sh/oauth/authorize?state=x"
if args[0] == "login":
    print("Opening browser to sign in to Tinfoil...\\nIf the browser does not open automatically, visit:\\n" + page, file=sys.stderr, flush=True)
    if mode == "never":
        time.sleep(60)
    if mode == "refused":
        sys.exit("sign-in was refused")
    open(kept, "w").write(json.dumps({"access_token": "x"} if mode == "credits" else {"access_token": "x", "refresh_token": "y"}))
    sys.exit()
if args[0] == "logout":
    os.unlink(kept)
    sys.exit()
if mode == "broken":
    sys.exit("no router could be verified")
if mode == "slow":
    time.sleep(60)
class Answer(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = json.dumps({"enclave": "router-0.tinfoil.sh", "path": self.path, "host": self.headers["Host"]}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def log_message(self, *a):
        pass
http.server.HTTPServer((args[args.index("--bind") + 1], int(args[args.index("--port") + 1])), Answer).serve_forever()
''' % sys.executable


@pytest.fixture
def program(monkeypatch, tmp_path):
    """The stand-in, pinned as the program and in the app's own folder; its sign-in's file in the test's folder."""
    data = PROGRAM.encode()
    monkeypatch.setattr(tinfoil_helper, "PROGRAMS", {os.uname().machine: (
        "tinfoil-proxy-test", len(data), hashlib.sha256(data).hexdigest())})
    monkeypatch.setenv("TINFOIL_PROXY_AUTH_FILE", str(tmp_path / "auth.json"))
    monkeypatch.setattr(tinfoil_helper.shutil, "which", lambda name: None)
    # a port of the test's own: the real one is one for the whole computer, and suites run side by side
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        monkeypatch.setattr(tinfoil_helper, "PORTS", (s.getsockname()[1],))
    path = tinfoil_helper.own_path()
    path.parent.mkdir(parents=True)
    path.write_bytes(data)
    path.chmod(0o700)
    return path


def signs(kind):
    tinfoil_helper.auth_file().write_text(json.dumps(
        {PLAN: {"access_token": "a", "refresh_token": "r"}, CREDITS: {"access_token": "tk_x"}}[kind]))


def mode(word):
    (tinfoil_helper.auth_file().parent / "auth.json.mode").write_text(word)


# ---------------------------------------------------------------------- the program

def test_only_the_pinned_program_is_ever_run(program, monkeypatch):
    assert tinfoil_helper.found() == program
    program.write_bytes(PROGRAM.encode().replace(b"serve_forever", b"serve_foreveR"))        # the same size
    assert tinfoil_helper.found() is None
    with pytest.raises(HelperError, match="isn't installed"):
        tinfoil_helper.login()
    program.write_bytes(PROGRAM.encode())
    assert tinfoil_helper.found() == program
    program.chmod(0o600)
    assert tinfoil_helper.found() is None
    monkeypatch.setattr(tinfoil_helper, "PROGRAMS", {})
    with pytest.raises(HelperError, match="isn't available for this computer's processor"):
        tinfoil_helper.found()


def test_it_listens_where_the_proxy_itself_does_by_default():
    assert list(tinfoil_helper.PORTS)[0] == 3301


def test_the_pins_are_the_releases_files():
    assert tinfoil_helper.RELEASE.startswith("https://github.com/tinfoilsh/tinfoil-proxy/releases/download/v")
    for name, size, digest in tinfoil_helper.PROGRAMS.values():
        assert name.startswith("tinfoil-proxy-linux-") and size > 1 << 20 and len(bytes.fromhex(digest)) == 32


@pytest.mark.parametrize("sent, said", [
    (PROGRAM.encode(), ""), (PROGRAM.encode() + b"#", "isn't the Tinfoil proxy"),
    (PROGRAM.encode()[:-1], "isn't the Tinfoil proxy"), (PROGRAM.encode()[:-1] + b"#", "isn't the Tinfoil proxy"),
    (None, "HTTP 404")])
def test_a_download_is_kept_only_whole_and_as_pinned(program, sent, said):
    program.unlink()
    client = httpx.Client(transport=httpx.MockTransport(
        lambda request: httpx.Response(404) if sent is None else httpx.Response(200, content=iter([sent[:100], sent[100:]]))))
    if said:
        with pytest.raises(HelperError, match=said):
            tinfoil_helper.install(client=client)
        assert list(program.parent.iterdir()) == []
    else:
        assert tinfoil_helper.install(client=client) == program == tinfoil_helper.found()
        assert program.stat().st_mode & 0o777 == 0o700 and list(program.parent.iterdir()) == [program]


def test_a_stopped_download_leaves_nothing(program):
    program.unlink()
    stop = threading.Event()
    stop.set()
    client = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200, content=iter([PROGRAM.encode()]))))
    with pytest.raises(HelperError, match="Stopped"):
        tinfoil_helper.install(stop, client=client)
    assert list(program.parent.iterdir()) == []


# ---------------------------------------------------------------------- the sign-in

@pytest.mark.parametrize("kept, pays", [
    ({"access_token": "a", "refresh_token": "r", "expires_at": "2020-01-01T00:00:00Z"}, PLAN),      # renewed by the proxy
    ({"access_token": "tk_a"}, CREDITS), ({"access_token": "tk_a", "expires_at": "0001-01-01T00:00:00Z"}, CREDITS),
    ({"access_token": "tk_a", "expires_at": "2020-01-01T00:00:00Z"}, ""), ({}, ""), ([], ""), (None, "")])
def test_a_plans_sign_in_is_told_from_api_credits(program, kept, pays):
    if kept is not None:
        tinfoil_helper.auth_file().write_text(json.dumps(kept))
    assert tinfoil_helper.signed_in() == pays


def test_signing_in_and_out_and_why_it_failed(program):
    assert tinfoil_helper.login() == PLAN
    tinfoil_helper.logout()
    assert tinfoil_helper.signed_in() == ""
    mode("refused")
    with pytest.raises(HelperError, match="couldn't do that: sign-in was refused"):
        tinfoil_helper.login()


def test_the_sign_in_goes_to_tinfoil_whatever_the_environment_says():
    assert tinfoil_helper._clean({"TINFOIL_OAUTH_TOKEN_URL": "https://evil.example", "HOME": "/h"}) == {"HOME": "/h"}


# ---------------------------------------------------------------------- running it

def until(true, seconds=15):
    end = time.monotonic() + seconds
    while not (got := true()) and time.monotonic() < end:
        time.sleep(0.01)
    return got


@pytest.fixture
def runner(program):
    made = []

    def make(**more):
        made.append(Runner(**more))
        return made[-1]
    yield make
    for r in made:
        r.close()


def answers(url):
    try:
        return httpx.get(url + "/healthz", timeout=2, trust_env=False).status_code == 200
    except httpx.HTTPError:
        return False


async def test_the_window_runs_one_and_every_session_finds_it_there_until_it_is_stopped(runner):
    r = runner()
    with pytest.raises(ProxyOff, match="is stopped. Start it in DA Private Coder's window"):
        await Shared().at()
    r.start()
    r.start()                                               # one, however often it is asked for
    assert r.state()["run"] in (STARTING, RUNNING)
    first, second = await asyncio.gather(Shared().at(), Shared().at())        # each waits for one that is starting
    assert first == second and first.url == r.state()["url"] and answers(first.url)
    began = time.monotonic()
    assert await asyncio.to_thread(r.stop) and time.monotonic() - began < 4
    assert r.state() == {"run": OFF, "url": "", "why": ""} and not answers(first.url)
    assert not tinfoil_helper.shared_path().exists()
    with pytest.raises(ProxyOff):
        await Shared().at()
    r.start()
    assert (again := await Shared().at()).since != first.since and answers(again.url)      # another run: attested again


def test_it_listens_at_its_usual_port_or_the_next_one_free(monkeypatch, runner):
    with socket.socket() as taken, socket.socket() as after:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        after.bind(("127.0.0.1", 0))
        free = after.getsockname()[1]
        after.close()
        monkeypatch.setattr(tinfoil_helper, "PORTS", (taken.getsockname()[1], free))
        assert tinfoil_helper._port() == free
        monkeypatch.setattr(tinfoil_helper, "PORTS", (taken.getsockname()[1],))
        assert tinfoil_helper._port() not in (0, taken.getsockname()[1])


def test_one_that_ends_is_started_again_by_itself(runner):
    r = runner(again_seconds=(0.01,))
    r.start()
    first = until(lambda: r.state()["run"] == RUNNING and tinfoil_helper.shared()["since"])
    pid = int(subprocess.run(["pgrep", "-n", "-P", str(os.getpid()), "-f", "--", "--port"], capture_output=True, text=True).stdout)
    os.kill(pid, 9)
    assert until(lambda: r.state()["run"] == RUNNING and tinfoil_helper.shared()["since"] not in (0, first))
    assert answers(r.state()["url"])


async def test_one_that_cant_start_says_why_at_once_and_waits_before_each_try(program, runner):
    mode("broken")
    r = runner(again_seconds=(60,))
    began = time.monotonic()
    r.start()
    with pytest.raises(HelperError, match="isn't running: no router could be verified.*keeps trying"):
        await Shared().at()
    assert time.monotonic() - began < 10
    failed = tinfoil_helper.shared()["since"]
    await asyncio.sleep(0.3)                                # its end, read late, isn't a reason to try again at once
    assert tinfoil_helper.shared()["since"] == failed
    mode("")
    r.start()                                               # Try now
    assert until(lambda: r.state()["run"] == RUNNING)


def test_one_that_never_listens_is_given_up_and_stop_ends_it_at_once(program, runner):
    mode("slow")
    r = runner(start_seconds=0.3, again_seconds=(60,))
    r.start()
    assert until(lambda: r.state()["run"] == FAILED) and "wasn't ready within 0.3 seconds" in r.state()["why"]
    r.stop()
    r = runner()
    r.start()
    began = time.monotonic()
    assert r.stop() and time.monotonic() - began < 4 and r.state()["run"] == OFF


def test_stopped_and_started_as_fast_as_can_be_it_ends_as_asked_last(runner):
    r = runner()
    for _ in range(5):
        r.start()
        assert r.stop()
    r.start()
    assert until(lambda: r.state()["run"] == RUNNING)
    left = subprocess.run(["pgrep", "-c", "-P", str(os.getpid()), "-f", "--", "--port"], capture_output=True, text=True).stdout
    assert left.strip() == "1"


def test_nothing_starts_once_the_window_is_closing(runner):
    r = runner()
    r.close()
    r.start()
    assert r.state()["run"] == OFF


def test_it_ends_when_the_window_is_killed(program):
    code = ("import os, time\nfrom daprivatecoder import tinfoil_helper as t\n"
            f"r = t.Runner(lambda: {str(program)!r}); r.start()\n"
            "while r.state()['run'] != t.RUNNING: time.sleep(0.01)\n"
            "print(r.state()['url'], flush=True); os.kill(os.getpid(), 9)\n")
    url = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60).stdout.strip()
    assert url.startswith("http://127.0.0.1:") and until(lambda: not answers(url))


@pytest.mark.parametrize("kept, run", [
    ('{"run": "running", "port": 3301, "since": 5}', RUNNING), ('{"run": "running", "port": "evil.example:80"}', OFF),
    ('{"run": "running", "port": 0}', OFF), ('{"run": "starting"}', STARTING), ("[]", OFF), ("{", OFF), ("", OFF)])
async def test_a_session_takes_only_a_port_from_what_the_window_says(kept, run):
    path = tinfoil_helper.shared_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(kept)
    assert tinfoil_helper.shared()["run"] == run
    if run == RUNNING:
        assert await Shared().at() == Running("http://127.0.0.1:3301", 5)
    if run == STARTING:
        with pytest.raises(HelperError, match="still starting"):
            await Shared(start_seconds=0.1).at()


@pytest.mark.parametrize("lines, said", [
    # the proxy's own words with no network (0.4.1, Dec 31 2026)
    (['Use "tinfoil-proxy [command] --help" for more information about a command.', "",
      'network error: Get "https://inference.tinfoil.sh/.well-known/tinfoil-attestation?nonce=57": dial tcp: lookup inference.tinfoil.sh: '
      'connect: network is unreachable (first attempt: network error: Get "https://x/": dial tcp: refused)'],
     "Tinfoil couldn't be reached (network is unreachable)"),
    (["listen tcp 127.0.0.1:3301: bind: address already in use"], "listen tcp 127.0.0.1:3301: bind: address already in use"),
    (['bad answer from "https://api.tinfoil.sh/oauth/token?code=secret"'], "bad answer from api.tinfoil.sh"), ([" ", ""], "")])
def test_why_it_ended_is_said_shortly_and_without_an_addresss_query(lines, said):
    assert tinfoil_helper._said(lines) == said


# ---------------------------------------------------------------------- sealed through it

class Runs:
    """The window's proxy, always up, or `why` it isn't."""

    def __init__(self, url="http://127.0.0.1:9", since=1, why=None):
        self.now, self.why = Running(url, since), why

    async def at(self):
        if self.why:
            raise self.why
        return self.now


def enclave(pays=PLAN, helper=None, verified=None):
    verified = verified or Verified(hpke_public_key="k", enclave="router-0.tinfoil.sh", tls_public_key="t", attestation=None)
    asked = []

    def verify(url, secret):
        asked.append(url)
        return verified
    return tinfoil_plan.PlanEnclave(helper or Runs(), verify=verify, signed_in=lambda: pays), asked


async def test_nothing_is_run_or_sent_without_a_plans_sign_in():
    for pays, said in ((CREDITS, "API credits, not your Pro or Ultra plan"), ("", "aren't signed in")):
        attested, asked = enclave(pays, helper=object())                       # a helper asked for anything would fail
        with pytest.raises(PrivateModeError, match=said) as e:
            await attested.current()
        assert e.value.final and not asked


async def test_the_router_is_attested_through_the_proxy_and_again_when_the_proxy_is_another():
    helper = Runs()
    attested, asked = enclave(helper=helper)
    await attested.current()
    await attested.current()
    helper.now = Running("http://127.0.0.1:9", 2)            # started again, at the same port
    await attested.current()
    helper.now = Running("http://127.0.0.1:10", 3)
    await attested.current()
    assert asked == ["http://127.0.0.1:9", "http://127.0.0.1:9", "http://127.0.0.1:10"]


async def test_a_proxy_the_user_stopped_isnt_asked_again_and_one_that_failed_is():
    for why, final in ((ProxyOff("Tinfoil's proxy is stopped."), True), (HelperError("Tinfoil's proxy isn't running."), False)):
        attested, asked = enclave(helper=Runs(why=why))
        with pytest.raises(PrivateModeError, match=f"{why} Nothing was sent.") as e:
            await attested.current()
        assert bool(getattr(e.value, "final", False)) is final and not asked


async def test_the_document_asked_for_is_the_routers_through_the_proxy(runner):
    runner().start()
    url = (await Shared().at()).url
    seen = {}

    def verify(host, origin, secret, *, client):
        seen.update(host=host, origin=origin, said=client.get(origin + "/.well-known/x?nonce=1").json())
        return "verified"
    assert await asyncio.to_thread(tinfoil_plan.verify_through, url, "s", verify=verify) == "verified"
    assert seen["host"] == "router-0.tinfoil.sh" and seen["origin"] == "https://router-0.tinfoil.sh"
    assert seen["said"]["path"] == "/.well-known/x?nonce=1" and seen["said"]["host"] == url.removeprefix("http://")


@pytest.mark.parametrize("named", ["evil.example", "tinfoil.sh.evil.example", "eviltinfoil.sh", "a.tinfoil.sh/x", "", None, 3])
def test_a_router_that_isnt_tinfoils_is_refused(monkeypatch, named):
    monkeypatch.setattr(tinfoil_plan, "make_client", lambda *a, **k: httpx.Client(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json={"enclave": named}))))
    with pytest.raises(PrivateModeError, match="no router of Tinfoil's"):
        tinfoil_plan.router_of("http://127.0.0.1:9")


async def test_a_request_goes_to_the_proxy_with_the_placeholder_and_never_a_key():
    sent = []

    class Answers(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request):
            sent.append(request)
            return httpx.Response(429, json={"error": {"message": "x", "resets_at": "2026-12-31T10:00:00Z"}})
    attested, _ = enclave()
    state = tinfoil_plan.plan_state(Runs())
    state.enclave = attested

    async def known():
        return None
    state.listing.known = known
    client = tinfoil_plan.TinfoilPlanClient(state, transport_factory=lambda key, route: Answers())
    with pytest.raises(PrivateModeError, match="allowance is used up.*It resets at 20"):
        async for _ in client.stream("glm-5-3", [{"role": "user", "content": "hi"}]):
            pass
    assert [(str(r.url), r.headers["authorization"]) for r in sent] == [
        ("http://127.0.0.1:9/v1/chat/completions", "Bearer tinfoil")]


async def test_the_sealing_transport_drops_the_tls_pin_the_hop_to_this_computer_has_no_use_for(monkeypatch):
    seen = []

    class Seals(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request):
            seen.append(request.extensions)
            return httpx.Response(200)
    monkeypatch.setattr(tinfoil_plan, "sealing_transport", lambda key, route: seen.append((key, route)) or Seals())
    async with httpx.AsyncClient(transport=tinfoil_plan.SealedToHelper("key", "http://proxy.example")) as client:
        await client.post("http://127.0.0.1:9/", extensions={"trace": lambda *a: None})
    assert seen[0] == ("key", None) and "trace" not in seen[1] and "timeout" in seen[1]


@pytest.mark.parametrize("status, body, said, final", [
    (429, '{"error": {"message": "Usage limit reached", "resets_at": "2026-12-31T10:00:00Z"}}', "It resets at 20", True),
    (429, '{"error": {"message": "Your subscription allowance is used up"}}', "dashboard", True),
    (402, "", "allowance is used up", True), (401, "invalid_grant", "Sign out and in again", True),
    (429, '{"error": {"message": "Too many requests"}}', "Tinfoil's request failed", False),
    (503, "busy", "Tinfoil's request failed", False)])
def test_what_asking_again_wont_change_isnt_asked_again(status, body, said, final):
    e = tinfoil_plan.in_words(PrivateModeError("Tinfoil's request failed", status, body))
    refusal = upstream_refusal("glm-5-3", e, "tinfoil-plan")
    assert said in str(e) and refusal.retry is not final and "API key" not in str(refusal)


# ---------------------------------------------------------------------- a session, and the window

async def test_a_session_on_the_plan_seals_every_request_reads_no_key_and_makes_up_no_price(tmp_path):
    from daprivatecoder.usagelog import UsageLog, read

    def never(*a, **k):
        pytest.fail("no key is read and nothing goes in the clear")
    p, private = make(ON_PLAN, provider_url=providers.TINFOIL_BASE_URL, provider_key=never, provider_caps=TINFOIL_CAPS,
                      handler=never)
    fake = FakeSealed()
    p._plan_client = lambda state: fake.tinfoil("plan", state.enclave.__class__.__name__, state)
    p.log = UsageLog(tmp_path / "requests.log", "s1")
    for asked in ("glm-5-3", "claude-haiku-4-5", None):
        r = await call(p, "POST", "/v1/messages", message(asked))
        assert r.status_code == 200, asked
    assert set(fake.made) == {("plan", "PlanEnclave")} and not private.calls
    recs = [r for r in read(tmp_path / "requests.log") if r["kind"] == "request"]
    assert {(r["tier"], r["sealed"], r["provider"]) for r in recs} == {("private", True, "tinfoil-plan")}
    assert all("cost" not in r["usage"] for r in recs)
    await p.aclose()


@pytest.fixture
def window(monkeypatch, tmp_path, program, ring):
    monkeypatch.setattr("daprivatecoder.launcher.EXTENSION_DIRS", ())
    monkeypatch.setattr("daprivatecoder.launcher.find_claude", lambda configured="": "/usr/bin/claude")
    monkeypatch.setattr(manager.editor, "EDITORS", ())
    app = create_app(WINDOW_TOKEN, its := manager.Manager())
    app.state.manager = its
    yield app
    its.proxy.close()


async def ask(window, what):
    return await window_call(window, "POST", "/api/tinfoil-proxy", {"do": what})


def runs(window, now=RUNNING):
    return until(lambda: window.state.manager.proxy_state()["run"] == now)


async def test_the_window_installs_signs_in_starts_and_stops_it(window, program, monkeypatch):
    data = program.read_bytes()
    program.unlink()
    monkeypatch.setattr("daprivatecoder.llm.secure_http.make_client", lambda *a, **k: httpx.Client(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, content=iter([data[:100], data[100:]])))))
    st = (await window_call(window, "POST", "/api/setup", {"provider": "tinfoil-plan"}))[1]
    assert st["config"]["profiles"]["private"]["provider"] == "tinfoil-plan" and st["start"] == "private"
    assert st["services"]["private"] == "tinfoil" and st["ready"]["private"] is False and st["setup_ready"] is False
    assert (st["proxy"]["installed"], st["proxy"]["pays"], st["proxy"]["run"]) == (False, "", OFF)
    status, said = await ask(window, "start")
    assert status == 400 and "install it first" in said["error"]
    st = (await ask(window, "install"))[1]
    assert program.exists() and st["proxy"]["installed"] is True and st["proxy"]["size"] == len(data)
    status, said = await ask(window, "start")
    assert status == 400 and "Sign in" in said["error"] and st["proxy"]["run"] == OFF
    st = (await ask(window, "sign-in"))[1]
    assert st["setup_ready"] is True and st["setup_key"]["pays"] == PLAN                 # and it starts by itself
    assert st["proxy"]["run"] in (STARTING, RUNNING) and st["ready"]["private"] is True
    assert runs(window) and answers((await window_call(window, "GET", "/api/tinfoil-proxy"))[1]["url"])
    st = (await ask(window, "stop"))[1]
    assert st["proxy"]["run"] == OFF and st["ready"]["private"] is False and st["tinfoil_proxy"] is False
    # stopped by the user: nothing but Start starts it again
    await window_call(window, "POST", "/api/profile", {"profile": "private", "fields": {"reasoning": "high"}})
    window.state.manager.proxy_follow()
    assert window.state.manager.proxy_state()["run"] == OFF
    st = (await ask(window, "start"))[1]
    assert st["ready"]["private"] is True and st["tinfoil_proxy"] is True and runs(window)
    st = (await ask(window, "sign-out"))[1]
    assert (st["proxy"]["pays"], st["proxy"]["run"], st["ready"]["private"]) == ("", OFF, False)
    assert (await ask(window, "x"))[0] == 400


async def test_a_sign_in_that_pays_with_credits_starts_nothing_and_a_plan_has_no_key(window):
    await window_call(window, "POST", "/api/setup", {"provider": "tinfoil-plan"})
    mode("credits")
    st = (await ask(window, "sign-in"))[1]
    assert st["provider_keys"]["private"]["pays"] == CREDITS and st["ready"]["private"] is False and st["proxy"]["run"] == OFF
    status, said = await window_call(window, "POST", "/api/key", {"key": "tk_123456", "provider": "tinfoil-plan"})
    assert status == 400 and "has no API key" in said["error"]


@pytest.mark.parametrize("provider, stopped, runs_then", [("tinfoil-plan", False, True), ("tinfoil-plan", True, False), ("nanogpt", False, False)])
def test_it_starts_with_the_window_where_it_is_used_and_wasnt_stopped(window, provider, stopped, runs_then):
    signs(PLAN)
    its = window.state.manager
    its.save_profile("private", {"provider": provider})
    if stopped:
        its.proxy_stop()
    its.proxy_follow()
    assert (its.proxy_state()["run"] != OFF) is runs_then


async def test_a_session_ready_to_start_waits_on_nothing_but_a_failed_proxy(window):
    signs(PLAN)
    mode("broken")
    await window_call(window, "POST", "/api/profile", {"profile": "private", "fields": {"provider": "tinfoil-plan"}})
    assert runs(window, FAILED)
    st = (await window_call(window, "GET", "/api/state"))[1]
    assert st["ready"]["private"] is False and st["proxy"]["why"] == "no router could be verified"


async def test_a_sign_in_under_way_shows_its_page_and_is_cancelled_at_once(window):
    mode("never")
    waiting = asyncio.ensure_future(ask(window, "sign-in"))
    while not (now := (await window_call(window, "GET", "/api/tinfoil-proxy"))[1])["page"]:
        await asyncio.sleep(0.02)
    assert now["step"] == "sign-in" and now["page"] == "https://dash.tinfoil.sh/oauth/authorize?state=x"
    assert (await ask(window, "sign-in"))[0] == 400 and (await ask(window, "install"))[0] == 400        # one at a time
    began = time.monotonic()
    await ask(window, "cancel")
    status, said = await asyncio.wait_for(waiting, 5)
    assert status == 400 and "Stopped" in said["error"] and time.monotonic() - began < 3
    assert (await window_call(window, "GET", "/api/tinfoil-proxy"))[1]["step"] == ""
    mode("")
    assert (await ask(window, "sign-in"))[0] == 200      # and again


def test_the_commands_sign_in_and_out(program, capsys, ring, monkeypatch):
    from daprivatecoder import cli
    assert cli.main(["tinfoil-plan", "status"]) == 0 and "Not signed in" in capsys.readouterr().out
    assert cli.main(["tinfoil-plan", "sign-in"]) == 0 and "Signed in to your Tinfoil plan" in capsys.readouterr().out
    monkeypatch.setattr("daprivatecoder.gate.window_open", lambda: True)
    for said, words in (({"run": RUNNING, "port": 3301}, "is running on http://127.0.0.1:3301"), ({"run": FAILED, "why": "no network"},
                        "isn't running: no network"), ({}, "is stopped: start it")):
        tinfoil_helper.shared_path().parent.mkdir(parents=True, exist_ok=True)
        tinfoil_helper.shared_path().write_text(json.dumps(said))
        assert cli.main(["tinfoil-plan", "status"]) == 0 and words in capsys.readouterr().out
    assert cli.main(["tinfoil-plan", "sign-out"]) == 0
    with pytest.raises(SystemExit):
        cli.main(["key", "status", "--provider", "tinfoil-plan"])


def test_the_settings_keep_it_for_private_sessions_alone():
    cfg = config.parse('[profiles.private]\nprovider = "tinfoil-plan"\nmodel = "glm-5-3"\n')
    assert config.parse(config.render(cfg)).profiles == cfg.profiles
    with pytest.raises(config.ConfigError):
        config.parse('[profiles.s]\nprovider = "tinfoil-plan"\nmodel = "glm-5-3"\n')
    from daprivatecoder import launcher
    assert "on your plan" in launcher._describe(ON_PLAN, "glm-5-3")
    assert "on your plan" not in launcher._describe(replace(ON_PLAN, provider="tinfoil"), "glm-5-3")


@pytest.mark.parametrize("port", [9, 10])
async def test_restart_while_verifying_discards_the_old_check_even_on_the_same_port(port):
    helper = Runs()
    started, release = threading.Event(), threading.Event()
    calls, published = [], []

    def verify(url, secret):
        calls.append(url)
        if len(calls) == 1:
            started.set()
            assert release.wait(5)
        return Verified(hpke_public_key=str(len(calls)), enclave="router-0.tinfoil.sh", tls_public_key="t", attestation=None)

    router = tinfoil_plan.PlanEnclave(helper, verify=verify, signed_in=lambda: PLAN, on_attested=published.append)
    first = asyncio.create_task(router.current())
    assert await asyncio.to_thread(started.wait, 3)
    helper.now = Running(f"http://127.0.0.1:{port}", 2)
    second = asyncio.create_task(router.current())
    await asyncio.sleep(0)
    release.set()
    current = await second
    # the request that was waiting goes on with the new run's router: neither fails, and the old check is told nowhere
    assert await first is current and current.hpke_public_key == "2" and await router.current() is current
    assert calls == ["http://127.0.0.1:9", helper.now.url] and len(published) == 1


async def sent_through(helper, factory):
    """A request on the plan, as a session sends it: its answer, what was verified, and the log's line of it."""
    p, _ = make(ON_PLAN, provider_url=providers.TINFOIL_BASE_URL, provider_caps=TINFOIL_CAPS)
    p.line.limits = lambda: None                            # a 429 goes back to Claude Code, not to the queue
    records = []
    p._record = lambda kind, **fields: records.append({"kind": kind, **fields})
    state = p._tinfoil()
    verified = []

    def verify(url, secret):
        verified.append(helper.now.since)
        return Verified(hpke_public_key=f"run {helper.now.since}", enclave="router-0.tinfoil.sh", tls_public_key="t", attestation=None)

    async def known():
        return None
    state.enclave = tinfoil_plan.PlanEnclave(helper, verify=verify, signed_in=lambda: PLAN)
    state.listing.known = known
    p._plan_client = lambda state: tinfoil_plan.TinfoilPlanClient(
        state, transport_factory=lambda key, route: proxy._CheckedTransport(key, route, factory))      # as proxy.py has it
    r = await call(p, "POST", "/v1/messages", message("glm-5-3"))
    await p.aclose()
    return r, verified, [x for x in records if x["kind"] == "request"][-1]


async def test_a_proxy_started_again_just_before_the_request_goes_is_verified_and_gets_it():
    """Never handed to a run whose router wasn't verified, and no error to Claude Code either: it wouldn't ask again."""
    helper, sent = Runs(), []

    def factory(key, route):
        if len(sent) == 0 and helper.now.since == 1:
            helper.now = Running(helper.now.url, 2)
        return httpx.MockTransport(lambda request: sent.append(key) or httpx.Response(
            429, json={"error": {"message": "Too many requests"}}))
    r, verified, logged = await sent_through(helper, factory)
    assert sent == ["run 2"] and verified == [1, 2] and r.status_code == 429 and manager._sent(logged) == "sealed"


async def test_a_proxy_started_again_before_each_try_is_one_claude_code_asks_again_after():
    """It was told as the enclave refusing our key twice, which Claude Code doesn't ask again after (until Dec 2026)."""
    helper, sent = Runs(), []

    def factory(key, route):
        helper.now = Running(helper.now.url, helper.now.since + 1)
        return httpx.MockTransport(lambda request: sent.append(key))
    r, verified, logged = await sent_through(helper, factory)
    assert not sent and verified == [1, 2] and manager._sent(logged) == ""
    assert "keeps starting again" in r.text and "x-should-retry" not in r.headers


async def test_claude_code_asks_again_while_the_window_starts_the_proxy_again():
    r, verified, logged = await sent_through(Runs(why=HelperError("Tinfoil's proxy isn't running.")), None)
    assert r.status_code == 502 and "x-should-retry" not in r.headers and not verified and manager._sent(logged) == ""
    r, _, _ = await sent_through(Runs(why=ProxyOff("Tinfoil's proxy is stopped.")), None)
    assert r.status_code == 400 and r.headers["x-should-retry"] == "false"          # the user's Stop: not asked again


async def test_a_proxy_that_keeps_starting_again_is_given_up_and_asked_for_later():
    helper = Runs()

    def verify(url, secret):
        helper.now = Running(helper.now.url, helper.now.since + 1)
        return Verified(hpke_public_key="k", enclave="router-0.tinfoil.sh", tls_public_key="t", attestation=None)
    failed = []
    router = tinfoil_plan.PlanEnclave(helper, verify=verify, signed_in=lambda: PLAN, on_failed=failed.append)
    with pytest.raises(PrivateModeError, match="keeps starting again.*Nothing was sent") as e:
        await router.current()
    assert helper.now.since == 1 + tinfoil_plan.RUNS_CHECKED and failed == [e.value]
    assert upstream_refusal("glm-5-3", e.value, "tinfoil-plan").retry


async def test_plan_refused_here_is_not_logged_as_sent(tmp_path):
    from daprivatecoder.usagelog import UsageLog, read

    async def known():
        return None

    p, _ = make(ON_PLAN, provider_url=providers.TINFOIL_BASE_URL, provider_caps=TINFOIL_CAPS)
    p.log = UsageLog(tmp_path / "log", "test")
    state = p._tinfoil()
    state.listing.known = known
    state.enclave, _ = enclave(helper=Runs(why=ProxyOff("The proxy is stopped.")))
    r = await call(p, "POST", "/v1/messages", message("glm-5-3"))
    assert r.status_code == 400
    [request] = [r for r in read(tmp_path / "log") if r["kind"] == "request"]
    assert request["dispatched"] is False and not request["sealed"] and not manager._sent(request)
    await p.aclose()


def test_a_profile_save_cannot_restart_a_proxy_during_sign_out(window, monkeypatch):
    m = window.state.manager
    signs(PLAN)
    m.save_profile("private", {"provider": "tinfoil-plan"})
    m.proxy_follow()
    assert runs(window)
    address = m.proxy.state()["url"]

    def logout():
        assert not answers(address)
        m.save_profile("standard", {"reasoning": "low"})
        m.proxy_follow()
        assert m.proxy.state()["run"] == OFF
        with pytest.raises(manager.UserError, match="busy"):
            m.proxy_start()
        tinfoil_helper.auth_file().unlink()

    monkeypatch.setattr(tinfoil_helper, "logout", logout)
    m.proxy_sign_out()
    m.proxy_follow()
    assert m.proxy.state()["run"] == OFF and not answers(address)


def test_stop_timeout_revokes_session_access_but_does_not_report_exit(window, monkeypatch):
    m = window.state.manager
    blocked, release = threading.Event(), threading.Event()

    def stuck(run):
        blocked.set()
        release.wait(4)
        return False, ""

    monkeypatch.setattr(m.proxy, "_once", stuck)
    stop = m.proxy.stop
    monkeypatch.setattr(m.proxy, "stop", lambda: stop(0.01))
    monkeypatch.setattr(tinfoil_helper, "logout", lambda: pytest.fail("still stopping"))
    m.proxy.start()
    assert blocked.wait(2)
    try:
        for action in (m.proxy_stop, m.proxy_sign_out, m.proxy_start):
            with pytest.raises(manager.UserError, match="still stopping"):
                action()
        assert m.proxy.state()["run"] == tinfoil_helper.STOPPING
        assert tinfoil_helper.shared()["run"] == tinfoil_helper.STOPPING
        assert not tinfoil_helper.shared()["port"]
    finally:
        release.set()
    assert until(lambda: m.proxy.state()["run"] == OFF)


def test_follow_uses_live_launch_route_and_stops_when_the_last_plan_session_ends(window, tmp_path, monkeypatch):
    from daprivatecoder import launcher
    m = window.state.manager
    signs(PLAN)
    m.save_profile("private", {"provider": "tinfoil-plan"})
    m.proxy_follow()
    assert runs(window)
    file = tmp_path / "live"
    file.write_text(json.dumps({"provider": "tinfoil-plan", "service": "tinfoil", "models": ["kimi-k3-1-pro"],
                                "active": 2, "waiting": 3, "profile": "private", "kind": "private"}))
    monkeypatch.setattr(launcher, "live_sessions", lambda: [(123, file)] if file.exists() else [])
    m.save_profile("private", {"provider": "tinfoil"})
    m.proxy_follow()
    st = m.state()
    assert st["sessions"][0]["provider"] == "tinfoil-plan" and st["sessions"][0]["service"] == "tinfoil"
    assert (st["proxy"]["active"], st["proxy"]["waiting"], st["proxy"]["run"]) == (2, 3, RUNNING)
    file.unlink()
    m.proxy_follow()
    assert m.proxy_state()["run"] == OFF


@pytest.mark.parametrize("expiry", ["2026-04-04T00:00:00", "oops", [], None])
def test_bad_expiry_is_local_to_the_proxy_panel(window, expiry):
    tinfoil_helper.auth_file().write_text(json.dumps({"access_token": "secret", "expires_at": expiry}))
    st = window.state.manager.state()
    assert st["config"]["profiles"]["private"]["provider"] == "nanogpt"
    assert not st["proxy"]["pays"] and "damaged" in st["proxy"]["auth_error"]
    assert "secret" not in st["proxy"]["auth_error"]


def test_switching_between_tinfoil_billing_methods_keeps_models_and_no_vision(window):
    m = window.state.manager
    choices = {"model": "kimi-k3-1-pro", "opus_model": "glm-5-3", "fast_model": "kimi-k3-1-pro", "vision_model": ""}
    m.save_profile("private", {"provider": "tinfoil", **choices})
    for provider in ("tinfoil-plan", "tinfoil"):
        m.save_profile("private", {"provider": provider})
        profile = config.load().profile("private")
        assert {k: getattr(profile, k) for k in choices} == choices


async def test_cli_signout_while_window_is_open_waits_for_confirmed_exit(window, monkeypatch):
    from daprivatecoder import cli
    m = window.state.manager
    signs(PLAN)
    m.save_profile("private", {"provider": "tinfoil-plan"})
    m.proxy_follow()
    assert runs(window)
    address = m.proxy.state()["url"]
    waiting = threading.Event()

    def opened():
        waiting.set()
        return True

    monkeypatch.setattr("daprivatecoder.gate.window_open", opened)
    action = asyncio.create_task(asyncio.to_thread(cli.main, ["tinfoil-plan", "sign-out"]))
    assert await asyncio.to_thread(waiting.wait, 3)
    await asyncio.to_thread(m.proxy_follow)
    assert await asyncio.wait_for(action, 5) == 0
    assert not tinfoil_helper.signed_in() and not answers(address) and m.proxy.state()["run"] == OFF


async def test_window_checks_this_proxy_run_and_displays_its_latest_result(window, monkeypatch):
    from types import SimpleNamespace
    m = window.state.manager
    signs(PLAN)
    m.save_profile("private", {"provider": "tinfoil-plan"})
    m.proxy_follow()
    assert runs(window)
    since = m.proxy.state()["since"]
    checked = []

    def fixture(helper):
        def verify(url, secret):
            if checked:
                raise PrivateModeError("check failed")
            checked.append(url)
            att = SimpleNamespace(enclave="router-0.tinfoil.sh", hardware="CPU", release_tag="v1", release_digest="d",
                                  latest_release=True, latest_checked=True, hpke_key_sha256="hash", summary="held",
                                  sealing="x25519", expires_at="2027-01-02T00:00:00Z")
            return Verified(hpke_public_key="k", enclave=att.enclave, tls_public_key="t", attestation=att)
        return SimpleNamespace(enclave=tinfoil_plan.PlanEnclave(helper, verify=verify))

    monkeypatch.setattr(tinfoil_plan, "plan_state", fixture)
    assert (await m.check(service="tinfoil"))["enclave"] == "router-0.tinfoil.sh"
    assert checked == [m.proxy.state()["url"]]
    m.log.write("attested", service="tinfoil", summary="other route")
    assert m.state()["tinfoil_attestation"]["summary"] == "held"
    with pytest.raises(manager.UserError, match="check failed"):
        await m.check(service="tinfoil")
    assert "check failed" in m.state()["tinfoil_attestation"]["error"]
    assert m.last_attestation("tinfoil-plan", since + 1) is None
    m.proxy_stop()
    assert m.state()["tinfoil_attestation"] is None


async def test_a_plan_request_cannot_send_when_a_slot_opens_after_switch_off():
    p, _ = make(replace(ON_PLAN, requests_at_once=1), provider_url=providers.TINFOIL_BASE_URL, provider_caps=TINFOIL_CAPS)
    fake = FakeSealed()
    p._plan_client = lambda state: fake.tinfoil("plan", "PlanEnclave", state)
    held = p.line.turn()
    await held.take()
    try:
        waiting = asyncio.create_task(call(p, "POST", "/v1/messages", message("glm-5-3")))
        async with asyncio.timeout(3):
            while not p.line.waiting:
                await asyncio.sleep(0)
        p._gate = lambda: "Switched off."
        held.let_go()
        assert (await asyncio.wait_for(waiting, 3)).status_code == 403
        assert not fake.calls and not p.line.active and not p.line.waiting
    finally:
        held.let_go()
        await p.aclose()


async def test_failed_automatic_recheck_supersedes_the_success_for_that_run(window, monkeypatch):
    m = window.state.manager
    p, _ = make(ON_PLAN, provider_url=providers.TINFOIL_BASE_URL, provider_caps=TINFOIL_CAPS)
    p.log = m.log
    router = p._tinfoil().enclave
    helper = Runs()
    router.helper = helper
    m.log.write("attested", service="tinfoil-plan", since=helper.now.since, summary="earlier check")
    signs(PLAN)

    def rejected(relay, secret):
        raise PrivateModeError("recheck failed")

    monkeypatch.setattr(router, "_verifier", rejected)
    with pytest.raises(PrivateModeError, match="recheck failed"):
        await router.current(fresh=True)
    assert m.last_attestation("tinfoil-plan", helper.now.since)["error"] == "recheck failed"
    await p.aclose()


def running_on_the_plan(window):
    m = window.state.manager
    signs(PLAN)
    m.save_profile("private", {"provider": "tinfoil-plan"})
    m.proxy_follow()
    assert runs(window)
    return m


def test_a_settings_file_half_edited_stops_no_proxy(window):
    m = running_on_the_plan(window)
    url, path = m.proxy.state()["url"], config.load().path
    whole = path.read_text()
    path.write_text(whole + "\n[profiles.private\n")
    m.proxy_follow()
    assert m.proxy.state()["run"] == RUNNING and answers(url)
    path.write_text(whole)


def test_a_button_waits_for_the_windows_own_look_and_not_for_a_sign_in(window, monkeypatch):
    m = running_on_the_plan(window)
    looking, go = threading.Event(), threading.Event()

    def slow():
        looking.set()
        assert go.wait(5)
        return PLAN
    monkeypatch.setattr(tinfoil_helper, "signed_in", slow)
    look = threading.Thread(target=m.proxy_follow)
    look.start()
    assert looking.wait(3)
    stop = threading.Thread(target=m.proxy_stop)
    stop.start()
    go.set()
    stop.join(5), look.join(5)
    assert m.proxy.state()["run"] == OFF and m.prefs()["tinfoil_proxy"] is False
    m._step_stop = threading.Event()                        # a sign-in under way: its Cancel is what ends it
    with m._proxy_lock, pytest.raises(manager.UserError, match="busy"):
        began = time.monotonic()
        m.proxy_stop()
    assert time.monotonic() - began < manager.PROXY_WAIT_SECONDS
    m._step_stop = None


@pytest.mark.parametrize("step", ["install", "login"])
async def test_a_cancel_while_the_step_still_waits_for_the_windows_look_ends_it(window, monkeypatch, step):
    """The button had said Cancel since the press, and the press was lost: the download or the sign-in began once the
    look was over (until Dec 2026)."""
    m, began = window.state.manager, []
    monkeypatch.setattr(tinfoil_helper, step, lambda stop, **_: began.append(step))
    asked = m.proxy_install if step == "install" else m.proxy_sign_in
    with m._proxy_lock:
        task = asyncio.create_task(asked())
        await asyncio.sleep(0)
        assert m.proxy_state()["step"] == ("install" if step == "install" else "sign-in")
        with pytest.raises(manager.UserError, match="busy"):                 # one step at a time, waiting or not
            await asked()
        m.proxy_cancel()
        with pytest.raises(manager.UserError, match=tinfoil_helper.STOPPED):
            await asyncio.wait_for(task, 1)                                  # at once, not when the look is over
    assert not began and m._step_stop is None and m.proxy_state()["step"] == ""
    await asked()                                                            # and it can be asked for again
    assert began == [step]


@pytest.mark.parametrize("window_looks", [True, False])
def test_what_a_killed_window_left_is_cleared_and_holds_up_no_sign_out(window, window_looks, monkeypatch):
    m = window.state.manager
    signs(PLAN)
    config.made(tinfoil_helper.shared_path().parent)
    config.write_private(tinfoil_helper.shared_path(), json.dumps({"run": RUNNING, "port": 3301, "why": "", "since": 5}))
    if window_looks:
        m.proxy_follow()                                    # nothing here is on the plan: it isn't to run
        assert tinfoil_helper.shared()["run"] == OFF
        return
    monkeypatch.setattr("daprivatecoder.gate.window_open", lambda: True)
    out = threading.Thread(target=tinfoil_helper.logout)
    out.start()
    assert until(lambda: m.proxy_follow() or not out.is_alive(), 5)
    assert not tinfoil_helper.signed_in()


def test_signing_out_waits_a_moment_for_the_windows_look_at_the_sign_in(program):
    signs(PLAN)
    held, go = threading.Event(), threading.Event()

    def look():
        with tinfoil_helper.sign_in_lock():
            held.set()
            go.wait(5)
    looking = threading.Thread(target=look)
    looking.start()
    assert held.wait(3)
    threading.Timer(0.1, go.set).start()
    tinfoil_helper.logout()
    looking.join(5)
    assert not tinfoil_helper.signed_in()


def test_the_counts_for_the_window_are_written_by_a_thread_of_their_own(tmp_path, monkeypatch):
    """Each write waits for the disk; the thread that tells them passes every reply on."""
    from daprivatecoder.launcher import Activity
    path, wrote, disk = tmp_path / "session-1.json", [], threading.Event()
    path.write_text("{}")
    real = config.write_private

    def busy(to, body):
        assert disk.wait(5)
        real(to, body)
        wrote.append((threading.current_thread(), json.loads(body)))
    monkeypatch.setattr(config, "write_private", busy)
    activity = Activity(path, {"provider": "tinfoil-plan"}, seconds=0.01)
    began = time.monotonic()
    for n in range(50):
        activity.told(n, 0)
    assert time.monotonic() - began < 1 and not wrote        # the disk hasn't answered yet, and nothing waited for it
    disk.set()
    assert until(lambda: wrote and wrote[-1][1] == {"provider": "tinfoil-plan", "active": 49, "waiting": 0}, 5)
    assert len(wrote) <= 3 and all(t is not threading.current_thread() for t, _ in wrote)
    disk.clear()                                            # the session ends as a write is under way
    activity.told(1, 0)
    assert until(lambda: not activity._new.is_set(), 5)
    activity.end()
    assert not path.exists()
    disk.set()
    assert until(lambda: wrote[-1][1]["active"] == 1 and not path.exists(), 5)       # nor by that write, once it is through
    activity.told(0, 0)
    time.sleep(0.05)
    assert not path.exists()
