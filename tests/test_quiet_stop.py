"""The window's server and a session's proxy, once they begin to stop (their `closing`, set as uvicorn's shutdown
starts): nothing more is begun, and nothing waits on a request's body. The external review of Dec 22 2026 (DPC2):
work was scheduled before `closing` was looked at, so a handler could start after it was set (a settings change
during shutdown, the proxy answering 200), and the window read a POST's body outside the cancellation."""

import asyncio
import json

import httpx

from daprivatecoder import manager, proxy as proxy_mod
from daprivatecoder.server import CLOSING, create_app


async def _asgi(app, method: str, path: str, body: bytes = b"", headers: dict | None = None,
                stall: asyncio.Event | None = None) -> tuple[int, bytes]:
    """`app` called once as uvicorn would: (status, body). With `stall`, the request's body is half sent and the
    rest never comes (a client that stopped): `stall` is set once the first half has been read."""
    sent: list[dict] = []
    pieces = [body[: len(body) // 2], body[len(body) // 2:]] if stall else [body]

    async def receive():
        if pieces:
            piece = pieces.pop(0)
            if stall is not None and not pieces:
                stall.set()
                await asyncio.sleep(3600)                    # the rest of the body never comes
            return {"type": "http.request", "body": piece, "more_body": bool(pieces)}
        await asyncio.sleep(3600)
        return {"type": "http.disconnect"}

    async def send(message):
        sent.append(message)
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method, "scheme": "http",
             "path": path, "raw_path": path.encode(), "query_string": b"", "root_path": "",
             "headers": [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()],
             "client": ("127.0.0.1", 1), "server": ("127.0.0.1", 2)}
    await app(scope, receive, send)
    start = next(m for m in sent if m["type"] == "http.response.start")
    return start["status"], b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")


async def test_the_window_begins_nothing_once_it_is_closing(monkeypatch):
    """A settings change that arrives after `closing` is set is answered 503 and never begun."""
    saved = []
    monkeypatch.setattr(manager.Manager, "save_profile", lambda self, *a: saved.append(a))
    closing = asyncio.Event()
    closing.set()
    app = create_app("t" * 40, manager.Manager(), closing=closing)
    status, said = await _asgi(app, "POST", "/api/profile", json.dumps({"profile": "private", "fields": {}}).encode(),
                               {"x-token": "t" * 40, "content-type": "application/json"})
    await asyncio.sleep(0.3)                                 # a worker it had started would have saved by now
    assert status == 503 and json.loads(said)["error"] == CLOSING
    assert saved == []


async def test_the_window_waits_on_no_body_once_it_is_closing(monkeypatch):
    """A POST whose body stops coming: the call is ended when the window begins to stop, not left reading."""
    saved = []
    monkeypatch.setattr(manager.Manager, "save_profile", lambda self, *a: saved.append(a))
    closing, stalled = asyncio.Event(), asyncio.Event()
    app = create_app("t" * 40, manager.Manager(), closing=closing)
    call = asyncio.ensure_future(_asgi(app, "POST", "/api/profile",
                                       json.dumps({"profile": "private", "fields": {}}).encode(),
                                       {"x-token": "t" * 40, "content-type": "application/json"}, stall=stalled))
    await asyncio.wait_for(stalled.wait(), 5)
    closing.set()
    status, said = await asyncio.wait_for(call, 5)
    assert status == 503 and json.loads(said)["error"] == CLOSING and saved == []


async def test_the_proxy_answers_nothing_but_its_stop_once_it_is_closing():
    """Claude Code's warming probe, the quickest thing the proxy answers, after `closing` is set: 503, never 200."""
    from daprivatecoder.config import DEFAULTS
    p = proxy_mod.Proxy(DEFAULTS.profile("private"), "https://nano-gpt.com/api/v1", "t" * 40, key=lambda: "k")
    closing = asyncio.Event()
    closing.set()
    app = proxy_mod.answered_as_it_stops(p.app(), closing)
    try:
        status, said = await _asgi(app, "HEAD", "/api/hello", headers={"authorization": "Bearer " + "t" * 40})
    finally:
        await p.aclose()
    assert status == 503 and proxy_mod.STOPPING in json.loads(said)["error"]["message"]


async def test_a_call_that_ends_before_the_stop_is_answered_as_ever():
    closing = asyncio.Event()
    app = create_app("t" * 40, manager.Manager(), closing=closing)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1") as c:
        r = await c.get("/api/state", headers={"x-token": "t" * 40})
    assert r.status_code == 200
