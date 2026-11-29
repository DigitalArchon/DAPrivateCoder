"""The API keys (NanoGPT's, and a standard profile's provider's: OpenRouter, another), in the OS
keyring (Secret Service on Linux), and an address with a user name and password written into it, as it
was typed (config.py keeps it without them). After DA Vibe Manager's creds.py.

Right after login the keyring may not be there yet, or still be locked. A key that can't be read
then is not a key that isn't there: reading raises KeyringUnavailable, and a key that isn't stored
reads as None. The keyring library picks its backend once per process; if it settled on none (no
Secret Service yet), it is asked to look again before each use. What has been read is kept in
memory for the rest of the run: every model request needs the key, and a keyring that locked
itself again (KWallet's timeout) would otherwise stop the session on its password prompt.

A key no HTTP header can carry (a line break, a zero-width space from a web page) is refused when it
is stored and whenever it is read, saying so and nothing of the key (netpolicy.key_problem).

A key never follows an edited address. Beside each key the keyring keeps the origin (scheme, host and
port) it was stored for, and a key is read for an address only when that address has the same origin
(`get_key` with its base URL): NanoGPT's base_url edited in the settings file to another server, or a
provider of your own's from https to http, gets no key, and says why and what to do (KeyElsewhere). A
key stored before origins were kept takes the origin of the address it is first read for, with no
question. No key is ever deleted for it. (A provider of your own's key was already its server's own,
by host and port: `account`.) A provider whose address is fixed (OpenRouter's; providers.py `key_origins`) has
its key held to that address's origin alone, whatever is stored beside it.

Nor does a key cross a network unencrypted without the user's say (the cross-app standard, Nov 2026, as
SealedLore's keys_in_the_clear): to plain http on another machine of the local network (netpolicy.in_the_clear),
where anyone on it can read it, a key goes only once the user has agreed for that origin (`answer_in_the_clear`:
the window asks, No the default, and a No is kept for that origin, not asked again; `daprivatecoder key set`
asks in a terminal). Without that it is refused, in words naming the address and the ways out (KeyInTheClear).
A key already going there when this version first reads it (stored before origins were kept) takes that address's
origin, as any such key does, but is not taken as agreed (nothing is grandfathered): it is held back until the user
says Yes.

A keyring that is locked asks for its password and waits for the answer, for good when nobody is there to give it (no
prompt shown, or one nobody sees), and a Secret Service that has hung never answers at all. So the keyring is asked on a
thread of its own, one call at a time, and a call it hasn't answered in ANSWER_SECONDS fails as a locked keyring does
(NotAnswering, a KeyringUnavailable): the window, the proxy and the commands go on, saying why there is no key. While a
call that went unanswered is still waiting, the calls after it fail at once rather than wait behind it; a call given up
before its turn came is never made late; once the keyring answers (its password given), it is asked again as before.
Until Nov 2026 every call waited for the keyring on the caller's own thread: the window's look at what is set up, every
20 s, stopped for good behind a locked keyring, and its worker threads with it (DA Media Browser's creds.py).

A locked keyring is asked to unlock only for something the user did (`users_own`: a command typed in a terminal, a
session's proxy and web search, a change made in the window). Its unlock prompt is the desktop keyring's, not the
app's: it stays up after the app has given up on it, and after the app has quit, and each call that asks while the
keyring is locked queues another, KDE Wallet's one after another (14 after 12 starts of another DA app). Nor can a
prompt be taken back: Prompt.Dismiss leaves KDE's dialog up, and closes GNOME Keyring 50's by bringing its whole
daemon down (seen live, Nov 2026). So whether the keyring is locked is found first, without unlocking it (the
collection's Locked property, which raises no prompt), and a call that may not unlock it fails at once (Locked, a
KeyringUnavailable): until Nov 2026 the window's look at what is set up raised a prompt as it opened, and again every
20 s after one was cancelled. While one prompt waits for its password, the calls after it fail at once (Unlocking):
never a second."""

from __future__ import annotations

import contextlib
import contextvars
import queue
import threading

import keyring
import keyring.core
from keyring.errors import PasswordDeleteError

from .providers import PROVIDERS

# how long the keyring is given to answer a call before it is taken as locked (NotAnswering)
ANSWER_SECONDS = 2.0

SERVICE = "daprivatecoder"
USER = "nanogpt"            # NanoGPT's key: private and TEE sessions, web search, and a standard one on NanoGPT
# where DA Vibe Manager keeps its providers' keys, for `daprivatecoder key set --from-vibe-manager`: its keyring
# service, and the entry of the provider called {} (vibe_manager_key finds which of them is NanoGPT's)
VIBE_MANAGER = ("davibemanager", "provider:{}")


class KeyringUnavailable(Exception):
    """The keyring couldn't be read or written: not running yet, locked, or none at all."""


class KeyElsewhere(KeyringUnavailable):
    """The key stored was stored for another address than the one it would be sent to now: nothing is sent. A
    KeyringUnavailable, so whatever says why there is no key to send says this too."""


class KeyInTheClear(KeyringUnavailable):
    """The key would go over plain http to another machine on the local network, which the user hasn't agreed to
    for that address: nothing is sent. A KeyringUnavailable, so whatever says why there is no key says this too."""


class KeyUnusable(KeyringUnavailable):
    """The key stored, or to be stored, has a character no HTTP header can carry. A KeyringUnavailable,
    so whatever says why there is no key to send (the proxy, the web search, the window, the commands)
    says this too, rather than sending it to be quoted back in an error."""


class NotAnswering(KeyringUnavailable):
    """The keyring didn't answer in ANSWER_SECONDS, or a call before this one is still waiting for it: taken as a
    locked keyring is."""

    def __init__(self) -> None:
        super().__init__(f"Your keyring didn't answer in {ANSWER_SECONDS:g} seconds: it may be locked, waiting for its "
                         "password. Unlock it, then try again.")


class Unlocking(NotAnswering):
    """The keyring is locked, and its prompt for the password (raised by something the user did) hasn't been answered
    yet."""

    def __init__(self) -> None:
        KeyringUnavailable.__init__(self, "Your keyring is locked and asks for its password: unlock it, then try again.")


LOCKED_SAID = ("Your keyring is locked, so the keys saved in it can't be read until it is unlocked: it asks for its "
               "password when a session needs a key, or when you change one here.")


class Locked(KeyringUnavailable):
    """The keyring is locked, and nothing the user did needed it unlocked: it wasn't asked to (no prompt), and nothing
    was read, stored or removed."""

    def __init__(self) -> None:
        super().__init__(LOCKED_SAID)


# Set while something the user did is being done (users_own): a locked keyring may be asked to unlock then.
_users_own: contextvars.ContextVar[bool] = contextvars.ContextVar("daprivatecoder_users_own", default=False)


@contextlib.contextmanager
def users_own():
    """What is done inside is something the user did that needs the keyring (a command, a session's request, a change
    in the window): a locked keyring is asked to unlock, raising its prompt for the password, once. Outside it (the
    window's look at what is set up, a session's start), never."""
    token = _users_own.set(True)
    try:
        yield
    finally:
        _users_own.reset(token)


class _Call:
    """One call of the keyring's, made on its own thread (`_ask`)."""

    def __init__(self, fn) -> None:
        self.fn = fn
        self.done = threading.Event()
        self.value = None
        self.error: BaseException | None = None
        self.given_up = False
        self.unlocking = False              # it found the keyring locked, and asked it to unlock


_calls: queue.Queue = queue.Queue()
_calls_lock = threading.Lock()
_asker: threading.Thread | None = None
_current: _Call | None = None


def _ask() -> None:
    """The keyring's own thread: each call in turn, but one its caller has given up on before its turn came."""
    global _current
    while True:
        call = _calls.get()
        with _calls_lock:
            if call.given_up:
                continue                    # its caller went on without it: never made late
            _current = call
        try:
            call.value = call.fn()
        except BaseException as e:  # noqa: BLE001 - handed to the caller
            call.error = e
        with _calls_lock:
            _current = None
        call.done.set()


def _call(fn):
    """fn() on the keyring's own thread: what it returns, or raises; NotAnswering when it hasn't answered in
    ANSWER_SECONDS, or a call before it is still waiting for an answer that didn't come in time."""
    global _asker
    call = _Call(fn)
    with _calls_lock:
        if _current is not None and _current.given_up:
            raise _unanswered(_current)
        if _asker is None or not _asker.is_alive():
            _asker = threading.Thread(target=_ask, daemon=True, name="daprivatecoder-keyring")
            _asker.start()
        _calls.put(call)
    if not call.done.wait(ANSWER_SECONDS):
        with _calls_lock:
            call.given_up = True
        if not call.done.is_set():
            raise _unanswered(call)
    if call.error is not None:
        raise call.error
    return call.value


def _unanswered(call: _Call) -> NotAnswering:
    return Unlocking() if call.unlocking else NotAnswering()


# What the Secret Service collection the keys are kept in was found to be (_state).
OPEN, LOCKED, NONE, UNKNOWN = "open", "locked", "none", "unknown"
DEFAULT_COLLECTION = "/org/freedesktop/secrets/aliases/default"
# keyring's backends that keep secrets in a Secret Service collection (KWallet's: the same wallet, which KDE's ksecretd
# serves as one)
_SECRET_SERVICE = ("keyring.backends.SecretService", "keyring.backends.libsecret", "keyring.backends.kwallet")


def _collection_of(backend) -> str | None:
    """The Secret Service collection `backend` keeps secrets in (a chain of backends: the first of them that does), or
    None for one that keeps none there."""
    for one in getattr(backend, "backends", None) or [backend]:
        if type(one).__module__ in _SECRET_SERVICE:
            return getattr(one, "preferred_collection", None) or DEFAULT_COLLECTION
    return None


def _state(backend) -> str:
    """Whether the collection `backend` keeps secrets in is OPEN or LOCKED, or NONE when there's none (keyring would
    make one, asking for a password for it), found without unlocking it: its Locked property, which neither KDE Wallet
    nor GNOME Keyring raises a prompt for. UNKNOWN for a backend that keeps nothing in the Secret Service, or one that
    can't be asked: its own call says why."""
    path = _collection_of(backend)
    if path is None:
        return UNKNOWN
    try:
        import secretstorage
        from secretstorage.exceptions import ItemNotFoundException
    except ImportError:
        return UNKNOWN
    try:
        bus = secretstorage.dbus_init()
    except Exception:  # noqa: BLE001 - no session bus: the backend's call says so
        return UNKNOWN
    try:
        return LOCKED if secretstorage.Collection(bus, path).is_locked() else OPEN
    except ItemNotFoundException:
        return NONE
    except Exception:  # noqa: BLE001 - not answering: the backend's call says so
        return UNKNOWN
    finally:
        bus.close()


def _may_ask(backend, unlock: bool, making: bool = False) -> str:
    """On the keyring's thread, before a call that would unlock a locked keyring: what its collection was found to be.
    Raises Locked when it is locked (or, `making` an entry, not there yet: making one asks for a password too) and the
    call may not unlock it; marks the call as unlocking when it may."""
    state = _state(backend)
    if state == LOCKED or (state == NONE and making):
        if not unlock:
            raise Locked()
        with _calls_lock:
            if _current is not None:
                _current.unlocking = True
    return state


# whose key, in what is said of it (providers.py)
NAMES = {p.id: p.name for p in PROVIDERS.values()}


def _usable(key: str | None, provider: str) -> None:
    from .netpolicy import key_problem
    problem = key_problem(key, NAMES.get(provider, provider))
    if problem:
        raise KeyUnusable(problem)


def _backend():
    backend = keyring.get_keyring()
    if getattr(backend, "priority", 0) < 1:
        keyring.core.init_backend()          # the Secret Service may have started since
        backend = keyring.get_keyring()
    if getattr(backend, "priority", 0) < 1:
        raise KeyringUnavailable(
            f"No secure keyring is available ({type(backend).__name__}). Install and unlock a Secret Service "
            "provider such as GNOME Keyring or KWallet.")
    return backend


_known: dict[tuple[str, str], str | None] = {}


def _read(service: str, user: str, unlock: bool) -> str | None:
    backend = _backend()
    if _may_ask(backend, unlock) == NONE:
        return None                         # nowhere anything is kept yet (none is made to read from)
    return backend.get_password(service, user)


def _get(service: str, user: str) -> str | None:
    if (service, user) in _known:
        return _known[(service, user)]
    unlock = _users_own.get()               # the caller's, not the keyring thread's
    try:
        value = _call(lambda: _read(service, user, unlock))
    except KeyringUnavailable:
        raise
    except Exception as e:  # noqa: BLE001 - locked, not running yet (never kept: asked again)
        raise KeyringUnavailable(f"Your keyring couldn't be read ({e or type(e).__name__}). Unlock it, then try "
                                 "again.") from e
    if value is not None:
        _known[(service, user)] = value       # none isn't kept: one may be stored from a terminal meanwhile
    return value


def account(provider: str = "nanogpt", base_url: str = "") -> str:
    """The keyring entry for a provider's key (providers.Provider.account): "nanogpt", "openrouter", or, for a
    provider of your own, "custom:<host>[:<port>]" (each server its own, two on one host included, so a key never
    goes to another server)."""
    spec = PROVIDERS.get(provider)
    if spec is not None and spec.own_address:
        from urllib.parse import urlparse
        u = urlparse(base_url)
        try:
            port = u.port
        except ValueError:
            port = None
        return f"{spec.account}:{(u.hostname or '').lower()}{f':{port}' if port else ''}"
    return spec.account if spec is not None else USER


# the keyring entry of the origin a key was stored for, beside the key's own (its account's name)
ORIGIN = "{}_origin"
# the origin the user agreed the key may go to over plain http (another machine on the local network), and the one
# they said no for (kept so that the window doesn't ask again: answer_in_the_clear)
CLEAR = "{}_in_the_clear"
CLEAR_NO = "{}_in_the_clear_no"


def origin(url: str) -> str:
    """`url`'s origin as a key is held to it: scheme://host:port, in lower case, the port its scheme's when none
    is written. "" for what isn't an http(s) address. The DA apps' one form (llm/privacy.py key_origin), which the
    Chutes key's three origins are written in."""
    from .llm.privacy import key_origin
    return key_origin(url)


def _said(kept: str) -> str:
    """An origin as said to the user: without its scheme's own port."""
    for scheme, port in (("https", 443), ("http", 80)):
        if kept.startswith(f"{scheme}://") and kept.endswith(f":{port}"):
            return kept[: -len(f":{port}")]
    return kept


def _held_to(user: str, provider: str, base_url: str) -> None:
    """Raise KeyElsewhere unless the key `user` names was stored for `base_url`'s origin. A key with no origin kept
    (stored before they were) takes this one's; one going there over plain http to another machine is not taken as
    agreed to (the author, Nov 14 2026: nothing is grandfathered), and is held back until the user says Yes."""
    here = origin(base_url)
    spec = PROVIDERS.get(provider)
    fixed = spec.key_origins if spec is not None else frozenset()
    from .netpolicy import shown
    where = shown(base_url) or "an address that can't be read"
    if fixed:
        # a provider whose address is fixed: its key goes there alone, whatever origin is stored beside it
        if here in fixed:
            return
        raise KeyElsewhere(
            f"The {spec.name} API key goes only to {' or '.join(_said(o) for o in sorted(fixed))}, and would go to "
            f"{where} now, so it wasn't sent.")
    kept = _get(SERVICE, ORIGIN.format(user))
    if kept is None and here:
        try:
            _keep(ORIGIN.format(user), here)
        except KeyringUnavailable:
            pass                                    # used as before, and its origin kept the next time it can be
        return
    if kept == here:
        return
    name = NAMES.get(provider, provider)
    raise KeyElsewhere(
        f"The API key for {name} in your keyring was stored for {_said(kept or '') or 'another address'}, and would "
        f"go to {where} now, so it wasn't sent: a key goes only to the address it was stored for. If that is where "
        "it should go, store the key again for it (in DA Private Coder's window, or with daprivatecoder key set); "
        "otherwise put the address back as it was.")


def _write(user: str, value: str, unlock: bool) -> None:
    backend = _backend()
    _may_ask(backend, unlock, making=True)
    backend.set_password(SERVICE, user, value)


def _keep(user: str, value: str) -> None:
    unlock = _users_own.get()
    try:
        _call(lambda: _write(user, value, unlock))
    except KeyringUnavailable:
        raise
    except Exception as e:  # noqa: BLE001 - said to the user as it is
        raise KeyringUnavailable(f"Your keyring couldn't store the key: {e}") from e
    _known[(SERVICE, user)] = value


def _drop(user: str) -> None:
    unlock = _users_own.get()

    def drop() -> None:
        backend = _backend()
        if _may_ask(backend, unlock) == NONE:
            return                          # nowhere anything is kept yet
        try:
            backend.delete_password(SERVICE, user)
        except PasswordDeleteError:
            # "no such password" from the Secret Service, and from KWallet; but KWallet says the same when its
            # unlock prompt was cancelled, so the key is looked for: still there, and it wasn't removed (DA
            # Toolkit's creds.delete_secret; until Nov 2026 the key was taken as gone)
            if backend.get_password(SERVICE, user) is not None:
                raise
    try:
        _call(drop)
    except KeyringUnavailable:
        raise
    except Exception as e:  # noqa: BLE001 - locked, say: said to the user as it is
        raise KeyringUnavailable(f"Your keyring couldn't remove the key: {e or type(e).__name__}") from e
    _known.pop((SERVICE, user), None)


def in_the_clear(base_url: str) -> bool:
    from .netpolicy import in_the_clear as crosses
    return crosses(base_url)


def get_key(provider: str = "nanogpt", base_url: str = "", *, sending: bool = True) -> str | None:
    """The provider's key (NanoGPT's when not said), or None if none is stored. With `base_url`, the address it is
    to go to: KeyElsewhere if the key was stored for another origin, KeyInTheClear if it would go there over plain
    http to another machine without the user's say (`sending`: the window's look at what is stored asks neither).
    None is sent then. Raises KeyUnusable for one no header can carry (stored before this was checked, or by another
    program)."""
    user = account(provider, base_url)
    key = _get(SERVICE, user)
    _usable(key, provider)
    if key and base_url:
        _held_to(user, provider, base_url)
    # the key, or a password written into the address (sent beside it as a login), over plain http to another
    # machine of the network: only once the user has said so for that address
    if sending and base_url and (key or has_password(base_url)) and in_the_clear(base_url) \
            and _get(SERVICE, CLEAR.format(user)) != origin(base_url):
        from .netpolicy import shown
        what = "key" if key else "password in its address"
        raise KeyInTheClear(
            f"The {what} for {NAMES.get(provider, provider)} would go unencrypted, over plain http, to "
            f"{shown(base_url)}, another machine on your network, where anyone on it can read it, so nothing was "
            "sent. Use the server's https:// address, or say Yes where DA Private Coder's window asks (Settings, "
            "Standard, API key), or store the key again with `daprivatecoder key set --provider custom` in a "
            "terminal, which asks.")
    return key


def held_origin(provider: str, base_url: str) -> str:
    """The origin the provider's key is held to, for `base_url` (origin's form; "" when none is kept): one of a fixed
    address's own, else the one it was stored for. Chutes' end-to-end encryption sends the key to api.chutes.ai only
    when it was stored for one of Chutes' own hosts (llm/chutes_client.py not_chutes)."""
    spec = PROVIDERS.get(provider)
    here = origin(base_url)
    if spec is not None and spec.key_origins:
        return here if here in spec.key_origins else ""
    return _get(SERVICE, ORIGIN.format(account(provider, base_url))) or ""


def has_password(url: str) -> bool:
    from urllib.parse import urlparse
    try:
        parsed = urlparse(url)
        return parsed.username is not None or parsed.password is not None
    except ValueError:
        return False


def in_the_clear_state(provider: str, base_url: str) -> str:
    """What the user said of the key going over plain http to `base_url`: "" (it doesn't: https, or this computer),
    "allowed", "declined" (asked, and No: not asked again for that origin), or "ask"."""
    if not in_the_clear(base_url):
        return ""
    user, here = account(provider, base_url), origin(base_url)
    if _get(SERVICE, CLEAR.format(user)) == here:
        return "allowed"
    return "declined" if _get(SERVICE, CLEAR_NO.format(user)) == here else "ask"


def answer_in_the_clear(provider: str, base_url: str, allow: bool | None) -> None:
    """The user's answer for the key going over plain http to `base_url`'s origin: True sends it there from now on,
    False keeps it from there and isn't asked again for that origin, None asks again (the window's Ask again)."""
    user, here = account(provider, base_url), origin(base_url)
    if allow is True:
        _keep(CLEAR.format(user), here)
        _drop(CLEAR_NO.format(user))
    elif allow is False:
        _keep(CLEAR_NO.format(user), here)
        if _get(SERVICE, CLEAR.format(user)) == here:
            _drop(CLEAR.format(user))
    else:
        _drop(CLEAR_NO.format(user))
        if _get(SERVICE, CLEAR.format(user)) == here:
            _drop(CLEAR.format(user))


def set_key(value: str, provider: str = "nanogpt", base_url: str = "") -> None:
    """Store `value` as the provider's key, for `base_url` (the address it is to go to: its origin is kept beside
    it). Stored without one, it takes the origin of the address it is first read for."""
    _usable(value, provider)
    user = account(provider, base_url)
    _keep(user, value)
    here = origin(base_url)
    if here:
        _keep(ORIGIN.format(user), here)
    else:
        _drop(ORIGIN.format(user))


def delete_key(provider: str = "nanogpt", base_url: str = "") -> None:
    user = account(provider, base_url)
    _drop(user)
    _drop(ORIGIN.format(user))
    _drop(CLEAR.format(user))
    _drop(CLEAR_NO.format(user))


# the keyring entry of an address typed with a user name and password (`setting`: config.py's name for
# where it is, "base_url" or "profiles.standard.base_url"), as DA Assistant names its own
ADDRESS = "{}_with_password"


def address(setting: str) -> str | None:
    """The address `setting` was typed as, user name and password and all, if the keyring has one."""
    return _get(SERVICE, ADDRESS.format(setting))


def keep_address(setting: str, value: str) -> None:
    """Keep `value`, an address with a user name and password written into it, as `setting`'s."""
    user = ADDRESS.format(setting)
    if _known.get((SERVICE, user)) == value:
        return                                # it has it already: nothing is written
    unlock = _users_own.get()
    try:
        _call(lambda: _write(user, value, unlock))
    except KeyringUnavailable:
        raise
    except Exception as e:  # noqa: BLE001 - said to the user as it is
        raise KeyringUnavailable(f"Your keyring couldn't store the address's password: {e}") from e
    _known[(SERVICE, user)] = value


def forget_address(setting: str) -> None:
    """Take the address kept for `setting` out of the keyring, if there is one."""
    user = ADDRESS.format(setting)
    unlock = _users_own.get()

    def drop() -> None:
        backend = _backend()
        if _may_ask(backend, unlock) != NONE:
            backend.delete_password(SERVICE, user)
    try:
        _call(drop)
    except PasswordDeleteError:
        pass
    except KeyringUnavailable:
        raise
    except Exception as e:  # noqa: BLE001 - said to the user as it is
        raise KeyringUnavailable(f"Your keyring couldn't remove the address's password: {e}") from e
    _known.pop((SERVICE, user), None)


def _vibe_manager_provider(base_url: str) -> str | None:
    """The name of DA Vibe Manager's provider whose key was entered for `base_url`'s origin, from its settings
    file; None when there is none (or no settings file to say). There a provider is NanoGPT by its address, not its
    name, and its key is held to the addresses it was entered for (its Provider.key_for; an older file has none,
    and the key goes where the provider's addresses are)."""
    import os
    import tomllib
    from pathlib import Path

    want = origin(base_url)
    path = Path(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")) / "davibemanager" / "config.toml"
    try:
        listed = tomllib.loads(path.read_text("utf-8")).get("providers")
    except (OSError, ValueError):
        return None
    for p in listed if isinstance(listed, list) else []:
        if not isinstance(p, dict) or not isinstance(p.get("name"), str):
            continue
        held = p.get("key_for")
        if not isinstance(held, list):
            held = [origin(url) for url in (p.get("base_url"), p.get("builder_url")) if isinstance(url, str) and url]
        if want and want in held:
            return p["name"]
    return None


def vibe_manager_key(base_url: str = "") -> str | None:
    """The NanoGPT key DA Vibe Manager stored, if it did: asked each time (stored there since). The key of its
    provider that was entered for `base_url` (where NanoGPT's key goes here; NanoGPT's own address when not said),
    whatever that provider is called there. Until Nov 2026 it was the entry of the provider *called* NanoGPT: one of
    that name pointed at another server gave that server's key to nano-gpt.com, and NanoGPT under another name
    wasn't found."""
    from .providers import NANOGPT_BASE_URL
    name = _vibe_manager_provider(base_url or NANOGPT_BASE_URL)
    if name is None:
        return None
    entry = (VIBE_MANAGER[0], VIBE_MANAGER[1].format(name))
    _known.pop(entry, None)
    return _get(*entry)


def forget() -> None:
    """Read the keyring again next time (tests)."""
    _known.clear()
