"""A Tinfoil Pro or Ultra plan as a provider: Tinfoil's own proxy (tinfoil_helper.py), only the pinned program, run
for a session and ended with it; its sign-in, a plan's and never API credits; and each request sealed here to the
router attested through it (llm/tinfoil_plan.py), with no key of the user's. A program of the test's own stands in for
Tinfoil's, and no request leaves this computer."""

import asyncio
import hashlib
import json
import os
import subprocess
import sys
import threading
import time
from dataclasses import replace

import httpx
import pytest

from daprivatecoder import config, manager, providers, tinfoil_helper
from daprivatecoder.config import Profile
from daprivatecoder.llm import tinfoil_plan
from daprivatecoder.llm.private_mode import PrivateModeError, Verified
from daprivatecoder.proxy import upstream_refusal
from daprivatecoder.server import create_app
from daprivatecoder.tinfoil_helper import CREDITS, PLAN, Helper, HelperError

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
if args[0] == "login":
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
    with pytest.raises(HelperError, match="stopped"):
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

async def test_it_runs_on_this_computer_alone_once_and_ends_with_the_session(program):
    helper = Helper()
    url, again = await asyncio.gather(helper.url(), helper.url())
    assert url == again and url.startswith("http://127.0.0.1:")
    first = helper._process
    first.kill()
    first.wait(5)
    assert await helper.url() and helper._process is not first                 # one that ended is started again
    await helper.close()
    assert helper._process.poll() is not None
    with pytest.raises(HelperError, match="ending"):
        await helper.url()


async def test_one_that_cant_start_says_why_at_once(program):
    mode("broken")
    began = time.monotonic()
    with pytest.raises(HelperError, match="couldn't start: no router could be verified"):
        await Helper().url()
    assert time.monotonic() - began < 10


def test_it_ends_when_the_session_is_killed(program):
    code = ("import asyncio, hashlib, os\nfrom daprivatecoder import tinfoil_helper as t\n"
            f"t.found = lambda: {str(program)!r}\n"
            "async def go():\n    h = t.Helper(); await h.url(); print(h._process.pid, flush=True); os.kill(os.getpid(), 9)\n"
            "asyncio.run(go())")
    pid = int(subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60).stdout)

    def running():
        try:
            with open(f"/proc/{pid}/stat") as f:
                return f.read().rsplit(")", 1)[1].split()[0] != "Z"
        except OSError:
            return False
    until = time.monotonic() + 10
    while running() and time.monotonic() < until:
        time.sleep(0.02)
    assert not running()


# ---------------------------------------------------------------------- sealed through it

class Runs:
    """A Helper that is always up, at `at`."""

    def __init__(self, at="http://127.0.0.1:9"):
        self.at = at

    async def url(self):
        return self.at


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
    helper.at = "http://127.0.0.1:10"
    await attested.current()
    assert asked == ["http://127.0.0.1:9", "http://127.0.0.1:10"]


async def test_the_document_asked_for_is_the_routers_through_the_proxy(program):
    helper = Helper()
    url = await helper.url()
    try:
        seen = {}

        def verify(host, origin, secret, *, client):
            seen.update(host=host, origin=origin, said=client.get(origin + "/.well-known/x?nonce=1").json())
            return "verified"
        assert await asyncio.to_thread(tinfoil_plan.verify_through, url, "s", verify=verify) == "verified"
    finally:
        await helper.close()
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
    async with httpx.AsyncClient(transport=tinfoil_plan._SealedToHelper("key", "http://proxy.example")) as client:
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
    return app


async def test_the_window_signs_in_and_out_and_takes_no_key(window):
    st = (await window_call(window, "POST", "/api/setup", {"provider": "tinfoil-plan"}))[1]
    assert st["config"]["profiles"]["private"]["provider"] == "tinfoil-plan" and st["start"] == "private"
    assert st["setup_ready"] is False and st["services"]["private"] == "tinfoil"
    status, said = await window_call(window, "POST", "/api/key", {"key": "tk_123456", "provider": "tinfoil-plan"})
    assert status == 400 and "has no API key" in said["error"]
    st = (await window_call(window, "POST", "/api/tinfoil-plan", {"do": "sign-in"}))[1]
    assert st["ready"]["private"] is True and st["setup_ready"] is True and st["setup_key"]["pays"] == PLAN
    st = (await window_call(window, "POST", "/api/tinfoil-plan", {"do": "sign-out"}))[1]
    assert st["ready"]["private"] is False
    mode("credits")
    st = (await window_call(window, "POST", "/api/tinfoil-plan", {"do": "sign-in"}))[1]
    assert st["provider_keys"]["private"]["pays"] == CREDITS and st["ready"]["private"] is False
    assert (await window_call(window, "POST", "/api/tinfoil-plan", {"do": "x"}))[0] == 400


async def test_a_sign_in_under_way_is_stopped_at_once(window):
    mode("never")
    waiting = asyncio.ensure_future(window_call(window, "POST", "/api/tinfoil-plan", {"do": "sign-in"}))
    while window.state.manager._plan_stop is None:
        await asyncio.sleep(0.01)
    assert (await window_call(window, "POST", "/api/tinfoil-plan", {"do": "sign-in"}))[0] == 400        # one at a time
    began = time.monotonic()
    await window_call(window, "POST", "/api/tinfoil-plan", {"do": "stop"})
    status, said = await asyncio.wait_for(waiting, 5)
    assert status == 400 and "stopped" in said["error"] and time.monotonic() - began < 3
    mode("")
    assert (await window_call(window, "POST", "/api/tinfoil-plan", {"do": "sign-in"}))[0] == 200      # and again


def test_the_commands_sign_in_and_out(program, capsys, ring):
    from daprivatecoder import cli
    assert cli.main(["tinfoil-plan", "status"]) == 0 and "Not signed in" in capsys.readouterr().out
    assert cli.main(["tinfoil-plan", "sign-in"]) == 0 and "Signed in to your Tinfoil plan" in capsys.readouterr().out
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
