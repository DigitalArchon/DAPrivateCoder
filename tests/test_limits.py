"""How many requests go to a provider at once and in a minute (limits.py): more wait for their turn, whichever session
they are of; one refused for its rate all the same is asked again here; and nothing waits, or is held, for good."""

import asyncio
import json
import signal
import subprocess
import sys
import time
from dataclasses import replace

import httpx
import pytest

from daprivatecoder import config, limits, manager, providers, proxy
from daprivatecoder.config import Limits, Profile
from daprivatecoder.limits import Account, Gone, Line, NotNow, WaitedTooLong, refusal_wait
from daprivatecoder.llm.client import TurnResult
from daprivatecoder.llm.private_mode import PrivateModeError
from daprivatecoder.usagelog import UsageLog, read

from test_proxy import NANO, PRIVATE, TOKEN, FakePrivate, call, make, message

PNG = {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "iVBORw0KGgo="}}
TOO_MANY = '{"error":{"message":"Tinfoil Pro allows 5 concurrent coding agent requests. Wait for one to finish, then retry."}}'
A_MINUTE = '{"error":{"message":"Tinfoil Pro coding agent limit reached: 30 requests per minute."}}'


def line(tmp_path, at_once=0, a_minute=0, minute=60.0, **more):
    return Line(Account("tinfoil-plan", tmp_path, minute), lambda: Limits(at_once, a_minute), **more)


# ---------------------------------------------------------------------- the account, shared by every session

def test_no_more_places_than_the_limit_whichever_session_holds_them(tmp_path):
    one, other = Account("p", tmp_path), Account("p", tmp_path)
    held = [one.place(3), other.place(3), one.place(3)]
    assert None not in held and one.place(3) is None and other.place(3) is None
    assert Account("another", tmp_path).place(3) is not None                      # another provider's are its own
    import os
    os.close(held[1])
    assert one.place(3) is not None and other.place(3) is None


def test_a_session_that_is_killed_holds_no_place(tmp_path):
    code = ("import sys, time; from pathlib import Path; from daprivatecoder.limits import Account\n"
            "print(Account('p', Path(sys.argv[1])).place(1) is not None, flush=True); time.sleep(60)")
    held = subprocess.Popen([sys.executable, "-c", code, str(tmp_path)], stdout=subprocess.PIPE, text=True)
    try:
        assert held.stdout.readline() == "True\n" and Account("p", tmp_path).place(1) is None
    finally:
        held.send_signal(signal.SIGKILL)
        held.wait(10)
    assert Account("p", tmp_path).place(1) is not None


def test_any_minute_holds_no_more_than_the_limit_whichever_session_sent_them(tmp_path):
    sessions = [Account("p", tmp_path, 0.3), Account("p", tmp_path, 0.3)]
    went, began = [], time.monotonic()
    while len(went) < 12 and time.monotonic() - began < 20:
        if sessions[len(went) % 2].count(4) == 0:
            went.append(time.monotonic())
        else:
            time.sleep(0.005)
    assert len(went) == 12
    assert all(later - earlier > 0.29 for earlier, later in zip(went, went[4:]))
    assert went[3] - went[0] < 0.2                          # and the first of them at once, not spread out


def test_a_count_that_cant_be_read_or_is_from_before_a_restart_is_begun_again(tmp_path):
    account = Account("p", tmp_path)
    for kept in ("{", "[]", '{"sent": 5}', '{"sent": ["x"]}', '{"sent": [9e12, 9e12], "until": 9e12}', "\x00\xff"):
        (tmp_path / "p.sent").write_text(kept, encoding="latin-1")
        assert account.count(1) == 0 and 59 < account.count(1) <= limits.MINUTE, kept


def test_what_is_kept_says_when_and_nothing_else_and_is_the_users_alone(tmp_path):
    account = Account.of("custom", "https://user:secret@models.example.com/v1")
    fd = account.place(2)
    account.count(5)
    kept = sorted((config.state_dir() / "limits").iterdir())
    assert fd is not None and len(kept) == 2 and not any("example" in f.name or "secret" in f.name for f in kept)
    assert {f.stat().st_mode & 0o777 for f in kept} == {0o600} and kept[0].parent.stat().st_mode & 0o777 == 0o700
    assert sorted(json.loads(kept[1].read_text())) == ["sent", "until"]
    assert Account.of("custom", "https://models.example.com/v1").place(1) is None      # the same one, password or not


# ---------------------------------------------------------------------- a turn

async def test_without_limits_nothing_is_counted_or_waited_for(tmp_path):
    turn = line(tmp_path / "none").turn()
    await turn.take()
    assert not (tmp_path / "none").exists() and turn.waited == 0
    assert not turn.again(TOO_MANY)                          # Claude Code asks again itself, as before


async def test_a_check_goes_before_what_waits_and_one_refused_before_all(tmp_path):
    session, went = line(tmp_path, at_once=1, again_seconds=0.05), []
    first = session.turn()
    await first.take()

    async def one(name, turn):
        await turn.take()
        went.append(name)
        turn.let_go()
    refused = session.turn()
    refused.refused = 1
    waiting = [asyncio.create_task(one(name, turn)) for name, turn in
               (("a", session.turn()), ("b", session.turn()), ("check", session.turn(first=True)), ("refused", refused))]
    while len(session.waiting) < 4:
        await asyncio.sleep(0)
    first.let_go()
    await asyncio.gather(*waiting)
    assert went == ["refused", "check", "a", "b"] and not session.waiting


async def test_a_turn_that_doesnt_come_ends_saying_why_and_leaves_the_line(tmp_path):
    open_, there = [""], [False]

    async def gone():
        return there[0]
    session = line(tmp_path, at_once=1, wait_seconds=1.5, why=lambda: open_[0])
    holding = session.turn()
    await holding.take()
    with pytest.raises(WaitedTooLong):
        await session.turn().take()
    open_[0] = "DA Private Coder is closed"
    with pytest.raises(NotNow, match="closed"):
        await session.turn().take()
    open_[0], there[0] = "", True
    with pytest.raises(Gone):
        await session.turn(gone=gone).take()
    stopped = asyncio.create_task(session.turn().take())
    await asyncio.sleep(0)
    stopped.cancel()
    with pytest.raises(asyncio.CancelledError):
        await stopped
    assert not session.waiting
    holding.let_go()
    await session.turn().take()                              # and none of them holds a place


async def test_a_limit_raised_in_the_window_frees_what_waits(tmp_path):
    now = [Limits(1, 0)]
    session = Line(Account("p", tmp_path), lambda: now[0])
    held = session.turn()
    await held.take()
    waiting = asyncio.create_task(session.turn().take())
    await asyncio.sleep(0.05)
    assert not waiting.done()
    now[0] = Limits(2, 0)
    await asyncio.wait_for(waiting, 5)


async def test_files_that_cant_be_used_stop_no_request(tmp_path):
    (tmp_path / "file").write_text("")
    turn = Line(Account("p", tmp_path / "file" / "limits"), lambda: Limits(1, 1)).turn()
    await asyncio.wait_for(turn.take(), 5)
    assert turn.again(TOO_MANY)


def test_how_long_a_refusal_is_waited_out():
    assert refusal_wait(A_MINUTE, None, 1, now=1000 * 60 + 45) == 16              # the clock's next minute
    assert [refusal_wait(TOO_MANY, None, n) for n in (1, 2, 3, 9)] == [1.5, 3, 6, 30]
    assert refusal_wait("Too many requests", "7", 1) == 7 and refusal_wait(A_MINUTE, "0", 1) == 1
    assert refusal_wait("busy", "Thu, 31 Dec 2026 02:00:00 GMT", 1) == refusal_wait("busy", "nan", 1) == 1.5
    assert refusal_wait('{"error": {"code": "insufficient_quota"}}', "7", 1) is None


# ---------------------------------------------------------------------- a session's requests

class Busy(FakePrivate):
    """A provider that says how many it was running at once, and refuses the first `refuses` of them, saying `said`."""

    def __init__(self, seconds=0.03, refuses=0, said=TOO_MANY, final=False):
        super().__init__()
        self.now = self.most = 0
        self.seconds, self.refuses, self.said, self.final = seconds, refuses, said, final

    def stream(self, model, messages, tools=None, params=None):
        self.calls.append((model, messages, tools, params))

        async def go():
            if len(self.calls) <= self.refuses:
                error = PrivateModeError(f"Tinfoil's request failed (HTTP 429); Tinfoil said: {self.said}", 429, self.said)
                error.final = self.final
                raise error
            self.now += 1
            self.most = max(self.most, self.now)
            try:
                yield "text", "Hi"
                await asyncio.sleep(self.seconds)
                yield "done", TurnResult(content="Hi", finish_reason="stop", usage=self.usage)
            finally:
                self.now -= 1
        return go()


def session(tmp_path, fake, at_once=0, a_minute=0, profile=PRIVATE, minute=60.0, wait_seconds=240.0, **more):
    log = tmp_path / "requests.log"
    p, _ = make(replace(profile, requests_at_once=at_once, requests_per_minute=a_minute), fake=fake, log=UsageLog(log, "s1"), **more)
    p.line = Line(Account("p", tmp_path / "limits", minute), lambda: p.profile.limits, p.gated, wait_seconds, 0.05)
    return p, lambda: [r for r in read(log) if r["kind"] in ("request", "vision")]


async def test_more_agents_than_the_limit_all_get_their_replies_never_more_at_once(tmp_path):
    fake = Busy()
    one, logged = session(tmp_path, fake, at_once=2)
    other, _ = session(tmp_path, fake, at_once=2)
    replies = await asyncio.gather(*(call(p, "POST", "/v1/messages", message()) for p in (one, other) for _ in range(6)))
    assert [r.status_code for r in replies] == [200] * 12 and all("message_stop" in r.text for r in replies)
    assert fake.most == 2 and len(fake.calls) == 12
    assert {r["status"] for r in logged()} == {200} and all("refused" not in r for r in logged())


async def test_what_the_minute_has_no_room_for_waits_for_the_next(tmp_path):
    fake = Busy(0)
    p, logged = session(tmp_path, fake, a_minute=3, minute=0.8)
    began = time.monotonic()
    replies = await asyncio.gather(*(call(p, "POST", "/v1/messages", message(stream=False)) for _ in range(6)))
    assert [r.status_code for r in replies] == [200] * 6 and time.monotonic() - began >= 0.8
    assert sorted(bool(r.get("waited")) for r in logged()) == [False] * 3 + [True] * 3
    assert all(r["seconds"] < 0.5 for r in logged())         # the wait isn't the provider's time


@pytest.mark.parametrize("stream", [True, False])
async def test_one_refused_for_its_rate_is_asked_again_here_and_logged_once(tmp_path, stream):
    fake = Busy(0, refuses=2)
    p, logged = session(tmp_path, fake, at_once=5)
    r = await call(p, "POST", "/v1/messages", message(stream=stream))
    assert r.status_code == 200 and len(fake.calls) == 3
    (said,) = logged()
    assert (said["status"], said["refused"]) == (200, 2)


async def test_a_refusal_waiting_wont_change_or_without_limits_goes_to_claude_code_as_before(tmp_path):
    for at_once, final, status, asks in ((5, True, 400, False), (0, False, 429, True)):
        fake = Busy(0, refuses=9, final=final)
        p, _ = session(tmp_path, fake, at_once=at_once)
        r = await call(p, "POST", "/v1/messages", message())
        assert (r.status_code, "x-should-retry" not in r.headers, len(fake.calls)) == (status, asks, 1)


async def test_claude_code_is_told_to_ask_again_once_a_turn_took_too_long(tmp_path):
    fake = Busy(0)
    p, logged = session(tmp_path, fake, at_once=1, a_minute=30, wait_seconds=0.3)
    held = p.line.turn()
    await held.take()
    r = await call(p, "POST", "/v1/messages", message())
    assert r.status_code == 429 and "x-should-retry" not in r.headers and not fake.calls
    assert "waited 0.3 seconds for its turn and wasn't sent: NanoGPT gets 1 at once and 30 a minute at most" in r.json()["error"]["message"]
    assert [x["status"] for x in logged()] == [429]


async def test_nothing_that_waits_is_sent_once_the_app_is_closed(tmp_path):
    fake, closed = Busy(0), [""]
    p, _ = session(tmp_path, fake, at_once=1)
    p._gate = lambda: closed[0]
    held = p.line.turn()
    await held.take()
    asked = asyncio.create_task(call(p, "POST", "/v1/messages", message()))
    while not p.line.waiting:
        await asyncio.sleep(0.01)
    closed[0] = "DA Private Coder is closed, so nothing was sent."
    r = await asyncio.wait_for(asked, 5)
    assert r.status_code == 403 and "closed" in r.text and not fake.calls


async def test_a_request_claude_code_gave_up_isnt_sent_and_one_cut_short_holds_no_place(tmp_path):
    """Over a real connection, as Claude Code closes it (Esc)."""
    fake = Busy(30)
    p, logged = session(tmp_path, fake, at_once=1)
    from unittest.mock import AsyncMock
    # serve starts a real verifier independently of the stand-in model.
    p.enclave.current = AsyncMock()
    sock, ready = proxy.listen(), asyncio.Event()
    port = sock.getsockname()[1]
    serving = asyncio.create_task(proxy.serve(p, sock, ready=lambda _: ready.set()))
    try:
        await asyncio.wait_for(ready.wait(), 20)
        body = json.dumps(message("private/glm-5-3")).encode()

        async def ask():
            reader, writer = await asyncio.open_connection("127.0.0.1", port)
            writer.write(b"POST /v1/messages HTTP/1.1\r\nHost: x\r\nAuthorization: Bearer %s\r\nContent-Type: application/json\r\n"
                         b"Content-Length: %d\r\n\r\n" % (TOKEN.encode(), len(body)) + body)
            await writer.drain()
            return reader, writer
        reader, running = await ask()
        assert b"200" in await asyncio.wait_for(reader.readline(), 10)
        _, waiting = await ask()
        while not p.line.waiting:
            await asyncio.sleep(0.01)
        waiting.close()                                      # given up while it waited
        async with asyncio.timeout(10):
            while p.line.waiting:
                await asyncio.sleep(0.01)
        assert len(fake.calls) == 1 and p.line.account.place(1) is None
        running.close()                                      # and the one under way, partway through its reply
        async with asyncio.timeout(10):
            while (place := p.line.account.place(1)) is None:
                await asyncio.sleep(0.01)
        import os
        os.close(place)
        assert not [r for r in logged() if r["status"] == 400]             # stopped by the user: not a failure
    finally:
        serving.cancel()
        await asyncio.gather(serving, return_exceptions=True)


async def test_an_image_described_takes_a_turn_of_its_own_never_one_its_request_holds(tmp_path):
    fake = Busy(0)
    p, logged = session(tmp_path, fake, at_once=1, a_minute=2)
    r = await asyncio.wait_for(call(p, "POST", "/v1/messages", message(text=[{"type": "text", "text": "see"}, PNG])), 10)
    assert r.status_code == 200 and len(fake.described) == 1 and [x["kind"] for x in logged()] == ["vision", "request"]
    assert p.line.account.count(2) > 0                       # both counted


async def test_a_request_passed_on_as_it_came_waits_its_turn_and_a_refusal_out_too(tmp_path):
    asked = []

    def handler(request):
        asked.append(request.url.path)
        if len(asked) == 1:
            return httpx.Response(429, json={"error": {"message": "Too many concurrent requests"}})
        return httpx.Response(200, headers={"content-type": "application/json"}, json={"usage": {"input_tokens": 5}})
    p, logged = session(tmp_path, Busy(), at_once=1, profile=NANO, handler=handler)
    r = await call(p, "POST", "/v1/messages", message("z-ai/glm-5.3", stream=False))
    assert r.status_code == 200 and len(asked) == 2
    assert [(x["status"], x["refused"]) for x in logged()] == [(200, 1)]
    held = p.line.turn()
    await held.take()                                        # let go of by the request: there for the next


async def test_a_model_of_another_provider_isnt_held_to_the_profiles_limits(tmp_path):
    fake = Busy(0)
    p, _ = session(tmp_path, fake, at_once=1, profile=Profile("s", "standard", "a/b", "a/b", "a/b", provider="openrouter"),
                   provider_url=providers.OPENROUTER_BASE_URL, provider_key=lambda: "k", provider_caps={})
    held = p.line.turn()
    await held.take()
    r = await asyncio.wait_for(call(p, "POST", "/v1/messages", message("private/glm-5-3")), 5)
    assert r.status_code == 200 and fake.calls


# ---------------------------------------------------------------------- the settings

def test_a_tinfoil_plans_limits_are_known_and_any_can_be_your_own(tmp_path):
    cfg = config.load()
    assert {p.limits for p in cfg.profiles.values()} == {Limits(0, 0)} and not Limits(0, 0)
    text = cfg.path.read_text()
    assert text.count('requests_at_once = "auto"') == text.count('requests_per_minute = "auto"') == 3
    plan = Profile("private", "private", "glm-5-3", "glm-5-3", "glm-5-3", provider="tinfoil-plan")
    assert plan.limits == Limits(5, 30)
    saved = config.save(cfg.with_profile(replace(plan, requests_at_once=0, requests_per_minute=60))).profile("private")
    assert saved.limits == Limits(0, 60) == config.load().profile("private").limits
    for wrong in ("-1", "101", "true", '"many"', "2.5"):
        cfg.path.write_text(text.replace('requests_at_once = "auto"', f"requests_at_once = {wrong}", 1))
        with pytest.raises(config.ConfigError, match=r'requests_at_once must be "auto" or a number from 0 \(no limit\) to 100'):
            config.load()
    cfg.path.write_text(text.replace('requests_at_once = "auto"\n', "").replace('requests_per_minute = "auto"\n', ""))
    assert config.load().profile("private").requests_at_once is None               # a file from before them


def test_a_running_session_follows_the_settings_file_while_its_provider_is_the_same():
    plan = Profile("private", "private", "glm-5-3", "glm-5-3", "glm-5-3", provider="tinfoil-plan")
    cfg = config.save(config.load().with_profile(plan))
    assert config.limits_of(plan) == Limits(5, 30)
    config.save(cfg.with_profile(replace(plan, requests_at_once=10, requests_per_minute=0)))
    assert config.limits_of(plan) == Limits(10, 0)
    config.save(cfg.with_profile(replace(PRIVATE, requests_at_once=1)))
    assert config.limits_of(plan) == Limits(5, 30)           # NanoGPT's by now: this session isn't on it
    cfg.path.write_text("broken = ")
    assert config.limits_of(plan) == Limits(5, 30)


def test_the_window_saves_a_limit_and_a_new_provider_starts_with_its_own(monkeypatch):
    m = manager.Manager()
    m.save_profile("private", {"requests_at_once": 3, "requests_per_minute": 0})
    assert config.load().profile("private").limits == Limits(3, 0)
    m.save_profile("private", {"requests_at_once": None})
    assert config.load().profile("private").requests_at_once is None
    for wrong in (-1, 101, "5", True, 2.5):
        with pytest.raises(manager.UserError, match="whole number from 0"):
            m.save_profile("private", {"requests_at_once": wrong})
    m.save_profile("private", {"requests_at_once": 50, "requests_per_minute": 500})
    m.save_profile("private", {"provider": "tinfoil-plan"})
    assert config.load().profile("private").limits == Limits(5, 30)


async def test_cancelling_a_middle_waiter_keeps_both_neighbors_in_order(tmp_path):
    queue = line(tmp_path, at_once=1)
    held = queue.turn()
    await held.take()
    order = []

    async def run(index):
        turn = queue.turn()
        await turn.take()
        order.append(index)
        turn.let_go()

    tasks = [asyncio.create_task(run(i)) for i in range(3)]
    await asyncio.sleep(0)
    assert len(queue.waiting) == 3
    tasks[1].cancel()
    with pytest.raises(asyncio.CancelledError):
        await tasks[1]
    held.let_go()
    await asyncio.wait_for(asyncio.gather(tasks[0], tasks[2]), 3)
    assert order == [0, 2] and not queue.waiting and not queue.active


@pytest.mark.parametrize("image", [False, True])
async def test_switching_off_just_as_a_slot_opens_blocks_chat_and_images(tmp_path, image):
    fake = Busy(0)
    p, _ = session(tmp_path, fake, at_once=1)
    activity = []
    p.line.on_activity = lambda active, waiting: activity.append((active, waiting))
    held = p.line.turn()
    await held.take()
    body = message(text=[{"type": "text", "text": "see"}, PNG]) if image else message()
    task = asyncio.create_task(call(p, "POST", "/v1/messages", body))
    async with asyncio.timeout(3):
        while not p.line.waiting:
            await asyncio.sleep(0)
    p._gate = lambda: "Switched off."
    held.let_go()
    response = await asyncio.wait_for(task, 3)
    assert response.status_code == 403
    assert not fake.calls and not fake.described
    assert (1, 1) in activity and activity[-1] == (0, 0)
    p._gate = None
    await asyncio.wait_for(held.take(), 1)
    held.let_go()


async def test_disconnect_checked_on_admission_even_between_polls(tmp_path):
    queue = line(tmp_path, at_once=1)
    held = queue.turn()
    await held.take()

    async def gone():
        return True

    task = asyncio.create_task(queue.turn(gone=gone).take())
    await asyncio.sleep(0)
    held.let_go()
    with pytest.raises(Gone):
        await asyncio.wait_for(task, 3)
    await asyncio.wait_for(held.take(), 1)
    held.let_go()
