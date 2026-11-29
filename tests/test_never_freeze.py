"""Nothing in DA Private Coder waits without a limit, and the user stays in control (the author's rule for every public
app, Nov 2026): a keyring that doesn't answer, a folder on a network share that has gone, an attestation that never
ends, a quit with work still under way. Each test here failed before its fix."""

from __future__ import annotations

import threading
import time

import keyring
import pytest

from daprivatecoder import config, creds

from conftest import MemoryKeyring


class StuckKeyring(MemoryKeyring):
    """A keyring that doesn't answer until `answer` is set (locked, its prompt shown to nobody), counting the calls
    it was asked."""

    def __init__(self):
        super().__init__()
        self.answer = threading.Event()
        self.asked = 0

    def get_password(self, service, username):
        self.asked += 1
        self.answer.wait(30)
        return super().get_password(service, username)

    def set_password(self, service, username, password):
        self.asked += 1
        self.answer.wait(30)
        super().set_password(service, username, password)


@pytest.fixture
def stuck(monkeypatch):
    """A keyring that hangs, given 0.3 s to answer; let go of (and its thread idle again) after the test."""
    monkeypatch.setattr(creds, "ANSWER_SECONDS", 0.3, raising=False)
    ring = StuckKeyring()
    keyring.set_keyring(ring)
    yield ring
    ring.answer.set()
    for _ in range(200):
        if getattr(creds, "_current", None) is None:
            break
        time.sleep(0.01)


def waited(fn) -> float:
    started = time.monotonic()
    try:
        fn()
    except creds.KeyringUnavailable:
        pass
    return time.monotonic() - started


# ---------------------------------------------------------------------- the keyring

def test_a_keyring_that_doesnt_answer_is_taken_as_locked_and_the_calls_after_it_fail_at_once(stuck):
    with pytest.raises(creds.NotAnswering, match="didn't answer in 0.3 seconds"):
        creds.get_key("nanogpt", "https://nano-gpt.com/api/v1")
    # while that call is still waiting, the next ones don't wait behind it
    assert waited(lambda: creds.get_key("nanogpt")) < 0.1
    assert waited(lambda: creds.set_key("sk-new")) < 0.1
    assert stuck.asked == 1
    # once it answers (its password given), it is asked again, as before
    stuck.answer.set()
    for _ in range(100):
        if getattr(creds, "_current", None) is None:
            break
        time.sleep(0.01)
    creds.set_key("sk-new")
    assert creds.get_key("nanogpt") == "sk-new"


def test_a_call_given_up_before_its_turn_came_is_never_made_late(stuck):
    first = threading.Thread(target=lambda: waited(lambda: creds.get_key("nanogpt")))
    first.start()
    time.sleep(0.1)
    # asked while the first is still within its time: queued behind it, then given up
    assert 0.2 < waited(lambda: creds.set_key("sk-late")) < 1
    first.join()
    stuck.answer.set()
    time.sleep(0.2)
    assert stuck.asked == 1 and ("daprivatecoder", "nanogpt") not in stuck.store


def test_the_settings_read_and_the_windows_look_go_on_without_a_keyring_that_doesnt_answer(stuck):
    """Every config.load() asks the keyring for the addresses typed with a password, and the window's look (every
    20 s) asks it for each key: behind a locked keyring both waited for good, and the server's worker threads with
    them (until Nov 2026)."""
    from daprivatecoder import manager
    assert waited(config.load) < 1
    started = time.monotonic()
    st = manager.Manager().state()
    assert time.monotonic() - started < 2
    assert "didn't answer" in st["key"]["error"] and st["config"] is not None
