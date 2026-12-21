"""Every test gets its own home, settings and state folders and an in-memory keyring: nothing of
the user's (their DA Private Coder settings, request log, ~/.local/bin or keyring) is read or written."""

import keyring
import pytest
from keyring.backend import KeyringBackend
from keyring.errors import PasswordDeleteError

from daprivatecoder import creds


class MemoryKeyring(KeyringBackend):
    priority = 1

    def __init__(self):
        super().__init__()
        self.store: dict[tuple[str, str], str] = {}

    def get_password(self, service, username):
        return self.store.get((service, username))

    def set_password(self, service, username, password):
        self.store[(service, username)] = password

    def delete_password(self, service, username):
        if (service, username) not in self.store:
            raise PasswordDeleteError("not stored")
        del self.store[(service, username)]


@pytest.fixture(autouse=True)
def ended(monkeypatch):
    """leaving.leave ends the process when threads are still at work (a test's own loop's workers, when a command
    is run in it): never the test run's. The codes it would have ended with, instead."""
    from daprivatecoder import leaving
    codes: list[int] = []
    monkeypatch.setattr(leaving, "_end", codes.append)
    monkeypatch.setattr(leaving, "THREADS_SECONDS", 0.0)
    return codes


@pytest.fixture(autouse=True)
def users_environment_is_this_tests(monkeypatch):
    """What the app opens for the user gets the environment as it was before the package sealed its own
    (no_telemetry.user_environment, hostenv.user_env): in a test, the environment as the test sets it. A test of the
    kept copy itself sets one of its own. (DA Vibe Manager's conftest, 841bdc0.)"""
    from daprivatecoder import no_telemetry
    monkeypatch.setattr(no_telemetry, "_BEFORE", None)


@pytest.fixture(autouse=True)
def no_secret_service(monkeypatch):
    """Never ask the desktop's own Secret Service whether it is locked (creds._state): xvfb hides windows only, the
    session bus is still the real one. A test asks a stand-in of its own."""
    try:
        import secretstorage
    except ImportError:
        return

    def no_bus(*a, **k):
        raise secretstorage.exceptions.SecretServiceNotAvailableException("not in tests")
    monkeypatch.setattr(secretstorage, "dbus_init", no_bus)


@pytest.fixture(autouse=True)
def ring(tmp_path, monkeypatch):
    (tmp_path / "home").mkdir()
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.delenv("APPIMAGE", raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    memory = MemoryKeyring()
    keyring.set_keyring(memory)
    creds.forget()
    yield memory
    creds.forget()


@pytest.fixture
def suspend(monkeypatch):
    """`suspend(hours)`: the computer sleeps that long. The boot clock (dcap.since_boot) moves on;
    time.monotonic, which stops while the computer is suspended, doesn't (and the event loop keeps
    running on it). As DA Toolkit's tests have it."""
    import time

    if not hasattr(time, "CLOCK_BOOTTIME"):
        pytest.skip("no CLOCK_BOOTTIME here")
    slept = [0.0]
    real = time.clock_gettime
    monkeypatch.setattr(time, "clock_gettime",
                        lambda which: real(which) + (slept[0] if which == time.CLOCK_BOOTTIME else 0))

    def sleep(hours: float) -> None:
        slept[0] += hours * 3600

    return sleep
