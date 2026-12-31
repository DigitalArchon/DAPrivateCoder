"""What the window shows and does: the state of everything DA Private Coder needs (the keys, Claude
Code, the commands, the editor switch), the private, TEE and standard profiles' models and the hosts
that run them, what it cost, the enclaves' last attestations, and the user's actions on them. The window's server (server.py) calls these; they
do what the commands do (cli.py), on the same files."""

from __future__ import annotations

import asyncio
import functools
import json
import os
import threading
import time
from contextlib import contextmanager
from dataclasses import asdict, replace
from pathlib import Path

from . import __version__, commands, config, creds, editor, folders, gate, hostenv, launch, providers, shares, tinfoil_helper, usagelog
from .config import ConfigError
from .llm import capabilities, routes
from .llm.client import is_tee
from .llm.private_mode import Enclave, list_private_models, offers_private_mode, relay_url
from .llm.tinfoil_v3 import MLKEM768_X25519
from .netpolicy import shown
from .search import NAMES as SEARCH_NAMES

PROFILE_FIELDS = ("model", "opus_model", "fast_model", "vision_model", "reasoning", "check_effort", "web_search",
                  "provider", "base_url")
# the limits on a profile's requests (limits.py), and the most each can be
LIMIT_FIELDS = {"requests_at_once": config.MOST_AT_ONCE, "requests_per_minute": config.MOST_PER_MINUTE}
# the window's three kinds of session, each a profile of that name (config.DEFAULTS)
SESSIONS = ("private", "tee", "standard")
# the kind of session a provider chosen in Setup runs (setup_provider): Tinfoil's private sessions, Chutes' TEE ones
# (its -TEE models, end-to-end encrypted), any other's standard ones; NanoGPT runs all three
SETUP_KIND = {"tinfoil": "private", "tinfoil-plan": "private", "chutes": "tee"}
THEMES = ("dark", "light", "system")
RECENT = 8                                  # folders remembered for "Open Claude Code"
MODELS_FOR = 10 * 60                        # the list of private models is read again after this
SHOWN = 40                                  # requests shown in Usage
# a change waits this long at most for the one before it (_writes): nothing that can wait longer is done under it
WRITE_WAIT_SECONDS = 15
# a button of the Tinfoil proxy panel waits this long at most for the window's own look at the proxy (proxy_follow)
PROXY_WAIT_SECONDS = 3
PROXY_LOOK_SECONDS = 3
PROXY_BUSY = "Tinfoil's proxy is busy. Finish or cancel the current action first."
# a check in Enclave checks is given this long in all, as a session's attestation of a TEE model is (llm/tee.py's
# ATTEMPT_SECONDS and one request's TIMEOUT_SECONDS), and can be stopped meanwhile (stop_checks)
CHECK_SECONDS = 210
# a list of models, or of a model's hosts, is given this long in all
LIST_SECONDS = 60


class UserError(Exception):
    """Something the user can fix, said as it is."""


def _sent(record: dict) -> str:
    """How a logged request or search left this computer: "sealed", "chutes" (sealed to an attested Chutes instance,
    partial privacy), "tee" (to an attested enclave, through NanoGPT's gateway), "clear", or "" (it didn't: refused
    here first). A request the proxy
    sent says which (its tier, or before there were TEE sessions, "sealed"); one it refused doesn't."""
    # Earlier plan logs recorded the intended tier even for these local refusals.
    if ("dispatched" not in record and record.get("provider") == "tinfoil-plan" and not record.get("sealing")
            and record.get("status") != 200 and "nothing was sent" in str(record.get("error", "")).lower()):
        return ""
    if record.get("dispatched") is False:
        return ""
    kind = record.get("kind")
    if kind == "search":
        if record.get("status") == "refused":
            return ""
        # sealed to Tinfoil's search enclave, which passes the query on to Exa (llm/tinfoil_search.py): not "sealed"
        return "tinfoil-search" if record.get("provider") == "tinfoil" else "clear"
    tier = record.get("tier")
    if record.get("service") == "chutes" and tier == "tee":
        return "chutes"                       # sealed end to end to an attested Chutes instance: partial privacy
    if tier in ("private", "tee", "standard"):
        return {"private": "sealed", "tee": "tee", "standard": "clear"}[tier]
    if kind == "vision":
        return "sealed"                       # before there were other helpers, only ever a private model's
    if "sealed" not in record:
        return ""
    return "sealed" if record["sealed"] else "clear"


def _reply_checks(records: list[dict]) -> dict[tuple, dict]:
    """What each TEE reply's check found (proxy.py's "tee_reply" lines), by the session and the request
    it names."""
    return {(r.get("session"), r.get("of")): r for r in records if r.get("kind") == "tee_reply" and r.get("of")}


def _reply_of(record: dict, checks: dict[tuple, dict]) -> dict:
    """A TEE request's reply as its check found it ("verified", "signed", "failed", "unchecked", or
    "checking" until then), and why when it couldn't be checked; {} for any other request, and for one whose
    whole reply never came (refused, stopped, cut short), which has nothing to check: the proxy logs none of
    those as checking now (proxy.as_sent), but did until Nov 11 2026, and they read so for ever."""
    if not record.get("ref"):
        return {}
    found = checks.get((record.get("session"), record["ref"])) or {}
    if not found and (record.get("error") or record.get("status") != 200):
        return {}
    return {"reply": found.get("reply") or record.get("reply") or "checking", "reply_detail": found.get("detail", ""),
            # whether a verified or signed reply's receipt was read under the attested keys and held (proxy.py, from
            # Nov 13 2026; a line from before doesn't say): the mark's tooltip words one without as what it is
            **({"reply_receipt": found["receipt"]} if isinstance(found.get("receipt"), bool) else {}),
            # who ran its model, where the user asked for it (proxy.upstream_view: RedPill's word)
            **({"reply_upstream": found["upstream"]} if isinstance(found.get("upstream"), dict) else {})}


def _key_state(provider: str = "nanogpt", base_url: str = "") -> dict:
    """What the window shows of a provider's key: whether one is stored, and, for one that would go over plain http
    to another machine on your network, what you said of that (creds.in_the_clear_state: "ask" until you answer;
    `clear_host` the machine's address as shown)."""
    out = {"provider": provider, "stored": False, "ending": "", "error": "", "in_the_clear": "", "clear_host": ""}
    if providers.get(provider).signs_in:
        # no key: a sign-in, `pays` what it pays with ("plan", "credits", or "" for none), and `program` whether
        # Tinfoil's proxy is here (tinfoil_helper.py). Only the plan's lets a session start, once the proxy runs too
        pays, program = tinfoil_helper.signed_in(), _helper_here()
        return {**out, "signs_in": True, "pays": pays, "program": program,
                "stored": pays == tinfoil_helper.PLAN and program}
    try:
        stored = creds.get_key(provider, base_url, sending=False)
        out.update(stored=bool(stored), ending=stored[-4:] if stored else "")
        if (stored or creds.has_password(base_url)) and base_url:
            out["in_the_clear"] = creds.in_the_clear_state(provider, base_url)
            out["clear_host"] = shown(base_url) if out["in_the_clear"] else ""
    except creds.KeyringUnavailable as e:
        out["error"] = str(e)
    return out


def _helper_here() -> bool:
    try:
        return tinfoil_helper.found() is not None
    except tinfoil_helper.HelperError:
        return False


def prefs_path() -> Path:
    return config.config_dir() / "window.json"


def _writes(method):
    """A change to the settings, the folders' choices or the window's preferences, made one at a time. Each reads its
    file, changes it and writes it whole, and the server answers each request on a thread of its own: two changes at
    once (Effort on one tab and Context on another, in quick succession) both read the file as it was, and the second
    written took the first back out (until Nov 2026). Nothing that can wait on a share is done while one is made (a
    user's folder is looked at first, in a process of its own: shares.look), and a change waits for the one before it
    WRITE_WAIT_SECONDS at most, then says so: one whose folder was on a share that had gone held every change after
    it, and the Open buttons, for good (until Nov 2026)."""
    @functools.wraps(method)
    def one_at_a_time(self, *args, **kwargs):
        if not self._writing.acquire(timeout=WRITE_WAIT_SECONDS):
            raise UserError("Another change is still being saved, so this one wasn't made: try it again in a moment.")
        try:
            return method(self, *args, **kwargs)
        finally:
            self._writing.release()
    return one_at_a_time


def _looked_at(folder: str) -> tuple[bool, str]:
    """(whether `folder` is a folder, its real path), looked at in a process of its own (shares.look), and said as the
    window says it when it doesn't answer: nothing was changed."""
    try:
        return shares.look(folder)
    except shares.Gone as e:
        raise UserError(f"{e} Nothing was changed.") from None


class Manager:
    def __init__(self, ui_notice: str = "", can_choose_folder: bool = False):
        self.ui_notice = ui_notice
        self.can_choose_folder = can_choose_folder
        self.tray = False            # whether closing the window keeps DA Private Coder open, in the tray (app.py)
        self._models: dict[tuple, tuple[float, list[dict]]] = {}
        self._writing = threading.RLock()          # _writes: one change of a file at a time
        self._stops: set[asyncio.Event] = set()    # each check under way's Stop (stop_checks)
        # Tinfoil's proxy, run for every session on a plan (tinfoil_helper.py), and what is being done to set it up
        # (_proxy_step): what ends its thread, what ends the wait for it, and how far it is, for the window
        self.proxy = tinfoil_helper.Runner()
        self._proxy_lock = threading.Lock()
        self._step_stop: threading.Event | None = None
        self._step_stopped: asyncio.Event | None = None
        self._step = {"step": "", "got": 0, "page": ""}
        self.log = usagelog.UsageLog(config.state_dir() / "requests.log", "window")

    # ------------------------------------------------------------------ what there is

    def prefs(self) -> dict:
        try:
            data = json.loads(prefs_path().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        # a file that isn't as it is written here (a list, "recent" no list) is read as far as it is: it was an error
        # in every look at what is set up, and at the window's start, which reads its colours here (until Dec 2026)
        if not isinstance(data, dict):
            data = {}
        recent = data.get("recent")
        return {"theme": data.get("theme") if data.get("theme") in THEMES else "dark",
                "recent": [f for f in recent if isinstance(f, str)][:RECENT] if isinstance(recent, list) else [],
                # what "Start Claude Code" opens: a private, TEE or standard session
                "start": data.get("start") if data.get("start") in SESSIONS else "private",
                # the provider Setup was given (setup_provider): NanoGPT unless another was chosen there
                "setup": data.get("setup") if data.get("setup") in providers.PROVIDERS else "nanogpt",
                # whether a notification has said that a tray icon needs the AppIndicator library (tray.tell_of_library)
                "told_tray_library": data.get("told_tray_library") is True,
                # whether Tinfoil's proxy runs while private sessions are on a plan: until the user stops it, and
                # again once they start it (proxy_start, proxy_stop)
                "tinfoil_proxy": data.get("tinfoil_proxy") is not False}

    def _save_prefs(self, prefs: dict) -> None:
        path = prefs_path()
        config.made(path.parent)
        config.write_private(path, json.dumps(prefs, indent=1))

    def state(self) -> dict:
        """Everything the window shows (blocking: the keyring is asked)."""
        from . import launcher
        out: dict = {"version": __version__, "ui_notice": self.ui_notice, "appimage": bool(os.environ.get("APPIMAGE")),
                     "can_choose_folder": self.can_choose_folder, "tray": self.tray, **self.prefs()}
        try:
            cfg = config.load()
            # an address with a password: as typed for its field, never so in what the window says of it
            out["config"] = {"base_url": shown(cfg.base_url), "path": str(cfg.path),
                             "profiles": {n: {**asdict(p), "base_url_shown": shown(p.base_url),
                                              # its provider's own limits, where they are known (0: not)
                                              "own_limits": {"requests_at_once": providers.get(p.provider).at_once,
                                                             "requests_per_minute": providers.get(p.provider).a_minute}}
                                          for n, p in cfg.profiles.items()},
                             # Enclave checks' switch: off unless the user turned it on (config.py)
                             "tee_name_upstreams": cfg.tee_name_upstreams}
            out["config_error"] = ""
        except ConfigError as e:
            cfg, out["config"], out["config_error"] = None, None, str(e)
        key = {**_key_state("nanogpt", cfg.base_url if cfg else ""), "vibe_manager": False}
        if not key["stored"] and not key["error"]:
            try:
                key["vibe_manager"] = bool(creds.vibe_manager_key(cfg.base_url if cfg else ""))
            except creds.KeyringUnavailable:
                pass
        out["key"] = key
        # Tinfoil's, which its web search needs whatever the session's provider (search.py)
        out["tinfoil_key"] = _key_state("tinfoil", providers.TINFOIL_BASE_URL)
        # each session's provider's key, where it isn't NanoGPT's (a server of your own may need none); provider_key
        # is the standard one's, as the window had it before every kind could take another provider
        out["provider_keys"] = {name: _key_state(p.provider, cfg.provider_url(p))
                                for name, p in (cfg.profiles.items() if cfg else ())
                                if name in SESSIONS and p.provider != "nanogpt"}
        out["provider_key"] = out["provider_keys"].get("standard")
        try:
            out["claude"] = {"path": launcher.find_claude(cfg.claude if cfg else ""), "error": ""}
        except launcher.LaunchError as e:
            out["claude"] = {"path": "", "error": str(e)}
        out["commands"] = {name: {"state": commands.state(name), "path": str(commands.path_of(name))}
                           for name in commands.COMMANDS}
        out["commands_on_path"] = commands.on_path()
        out["editors"] = []
        for name, path in editor.editors():
            value = editor.current(path)
            state = {"ours": "on", "": "off"}.get(editor.owner(value), "other")      # other: another program's
            # mode: PER_FOLDER (each folder as chosen), or a profile (claude-private set by hand: all private)
            out["editors"].append({"name": name, "path": str(path), "value": value or "", "state": state,
                                   "mode": editor.profile_of(value), "opens": editor.open_command(name) is not None})
        try:
            chosen = folders.load()
            out["folder_inheritance"] = {
                f: folders.choice(folders.with_folder(chosen, f, "", resolved=True), f, resolved=True)
                for f in chosen.folders}
            out["folders"] = {"list": [{"folder": f, "profile": p, "only": f in chosen.only}
                                       for f, p in sorted(chosen.folders.items())],
                              "other": chosen.other, "error": ""}
        except folders.FoldersError as e:
            out["folders"] = {"list": [], "other": "", "error": str(e)}
        out["sessions"] = self.sessions()
        out["usage"] = self.usage()
        out["tee_upstreams_note"] = config.TEE_UPSTREAMS_NOTE          # beside its switch, in Enclave checks
        out["attestation"] = self.last_attestation()
        # the service each window profile's address is ("tinfoil", "chutes", ""), whichever provider names it
        out["services"] = {name: providers.service_at(cfg.provider_url(p)) for name, p in cfg.profiles.items()
                           if name in SESSIONS} if cfg else {}
        out["tee_attestations"] = self.tee_attestations()
        out["proxy"] = proxy = self.proxy_state(out["sessions"])
        plan = bool(cfg and cfg.profile("private").provider == "tinfoil-plan")
        out["tinfoil_attestation"] = proxy["attestation"] if plan else self.last_attestation("tinfoil")
        # whether a session of each kind can start: Claude Code, and the key its models need (on a Tinfoil plan, its
        # sign-in, and Tinfoil's proxy running: a session waits for one that is starting)
        base = bool(cfg) and bool(out["claude"]["path"])

        def key_ok(name: str) -> bool:
            pk = out["provider_keys"].get(name)
            if pk is None:
                return key["stored"]
            if pk.get("signs_in"):
                return pk["stored"] and proxy["run"] in (tinfoil_helper.STARTING, tinfoil_helper.RUNNING)
            return pk["stored"] or providers.get(pk["provider"]).key_optional
        out["ready"] = {name: base and key_ok(name) for name in SESSIONS}
        # Setup's provider and its key: NanoGPT's, or the one another provider's session runs on (setup_provider), so
        # a key of Anthropic's, Tinfoil's or Chutes' alone gets through Setup
        chosen = out.get("setup") if out.get("setup") in providers.PROVIDERS else "nanogpt"
        # the kind of session Setup's provider was set for, and the provider that kind runs on now
        kind = SETUP_KIND.get(chosen, "standard")
        if chosen != "nanogpt" and cfg:
            # the kind Setup set, moved to another provider in Settings since: Setup is that one's, whose key the kind
            # needs now. It asked for the first one's key, which nothing used, and stayed to do with it stored (until
            # Nov 2026); and still did where the standard kind was moved to Chutes, which Setup itself sets for TEE
            # sessions: the kind is kept, not read again from the provider it was moved to (until Dec 2026)
            chosen = cfg.profile(kind).provider
        out["setup"] = chosen
        out["setup_kind"] = kind if chosen != "nanogpt" else ""
        spec = providers.get(chosen)
        if chosen == "nanogpt":
            setup_key = key
        else:
            setup_key = out["provider_keys"].get(kind) or {
                "provider": chosen, "stored": False, "ending": "", "error": "", "in_the_clear": "", "clear_host": ""}
        out["setup_key"] = setup_key
        out["setup_ready"] = bool(cfg) and (setup_key["stored"] or spec.key_optional)
        return out

    def usage(self) -> dict:
        records = usagelog.read(config.state_dir() / "requests.log")
        checks = _reply_checks(records)
        today, month = time.strftime("%Y-%m-%d"), time.strftime("%Y-%m")
        rows, spent_today, spent_month, asked_today = [], 0.0, 0.0, 0
        for r in records:
            kind = r.get("kind")
            if kind not in ("request", "vision", "search"):
                continue
            u = r.get("usage") or {}
            cost = r.get("cost") if kind == "search" else u.get("cost")
            day = str(r.get("t", ""))[:10]
            if isinstance(cost, (int, float)):
                spent_month += cost if day.startswith(month) else 0
                spent_today += cost if day == today else 0
            asked_today += day == today
            sent = _sent(r)
            rows.append({"t": str(r.get("t", ""))[:19].replace("T", " "), "kind": kind,
                         "provider": r.get("provider") if kind != "search" else "",
                         "what": SEARCH_NAMES.get(r.get("provider"), r.get("provider") or "") if kind == "search"
                         else r.get("model", ""),
                         "asked_for": r.get("asked_for", ""), "sent": sent, "sealed": sent in ("sealed", "chutes"),
                         "check": bool(r.get("check")), "effort": r.get("effort", ""),
                         "service": r.get("service", ""),
                         # the suite a sealed request went with (proxy.sealing_of): "" where it wasn't kept
                         "sealing": r.get("sealing", "") if sent == "sealed" else "",
                         "status": r.get("status", ""),
                         # no usage (refused, failed, a search): no tokens, rather than none
                         "input": u.get("input", 0) + u.get("cache_read", 0) if u else None,
                         "cached": u.get("cache_read", 0) if u else None, "output": u.get("output", 0) if u else None,
                         "results": r.get("results"),
                         "cost": cost if isinstance(cost, (int, float)) else None, "estimated": bool(u.get("cost_estimated") or r.get("cost_estimated")),
                         "seconds": r.get("seconds"),
                         # how long it waited here for its turn, and how often its provider refused it for its rate first
                         "waited": r.get("waited") or 0, "refused": r.get("refused") or 0, "error": r.get("error") or r.get("reason") or "",
                         **_reply_of(r, checks)})
        return {"today": round(spent_today, 4), "month": round(spent_month, 4), "requests_today": asked_today,
                "last": rows[-SHOWN:][::-1], "log": str(config.state_dir() / "requests.log")}

    def last_attestation(self, service: str = "", since: int | None = None) -> dict | None:
        """Latest result for this route and, for the plan, this particular proxy run."""
        found = None
        for r in usagelog.read(config.state_dir() / "requests.log"):
            if r.get("kind") != "attested" or (r.get("service") or "") != service:
                continue
            if since is not None and r.get("since", 0) != since:
                continue
            if service or not r.get("error"):
                found = r
        if not found:
            return None
        if found.get("error"):
            return {"t": found.get("t"), "error": str(found["error"])[:300]}
        # the suite its key seals with: a line logged before Dec 2026 names none, and was X25519 (the relay's key, and
        # Tinfoil's direct path's until its V3 attestation)
        sealing = found.get("sealing") if isinstance(found.get("sealing"), str) and found.get("sealing") else "x25519"
        return {**{k: found.get(k) for k in ("t", "summary", "hardware", "release", "latest", "key_sha256", "enclave",
                                              "expires_at")},
                "sealing": sealing, "post_quantum": sealing == MLKEM768_X25519}

    def tee_attestations(self) -> list[dict]:
        """Each TEE model's last attestation (the newest first): what was found, or why it didn't hold. One that
        held says what was attested ("TEE gateway attested" for RedPill's gateway) and, first in what it says of
        it, what that leaves to someone's word (proxy.attested_as, what_attested)."""
        from .llm.tee import shortfall_cost
        from .proxy import attested_as, what_attested
        last: dict[str, dict] = {}
        for r in usagelog.read(config.state_dir() / "requests.log"):
            if r.get("kind") == "attested_tee" and r.get("model"):
                found = {k: r.get(k) for k in ("t", "model", "level", "summary", "shortfalls", "attested", "error",
                                               "service")}
                if not r.get("error"):
                    # and what each shortfall costs, for its tooltip (llm/tee.py SHORTFALL_COSTS: the standard every
                    # DA app keeps), read now, so an attestation logged before has its words too
                    shortfalls = r.get("shortfalls") if isinstance(r.get("shortfalls"), list) else []
                    found.update(attested_as=attested_as(r), what=what_attested(r),
                                 costs=[shortfall_cost(str(w)) for w in shortfalls])
                last[r["model"]] = found
        return sorted(last.values(), key=lambda a: str(a.get("t")), reverse=True)

    # ------------------------------------------------------------------ the keys

    def _provider_of(self, provider: str, profile: str = "standard") -> tuple[str, str]:
        """(provider, its base URL) for a key: the address it goes to, whose origin is kept beside it (creds.py).
        NanoGPT's is the settings' base_url, a provider's with a fixed address that one (providers.py), one of
        your own's the endpoint of `profile` (the window's tab: the standard one's unless said)."""
        spec = providers.PROVIDERS.get(provider)
        if spec is None:
            raise UserError(f"There's no provider called {provider!r}.")
        if spec.signs_in:
            raise UserError("A Tinfoil plan has no API key: sign in to it instead. To use a Tinfoil API key, choose "
                            "Tinfoil as the provider.")
        if spec.base_url:
            return provider, spec.base_url
        cfg = config.load()
        if provider == "nanogpt":
            return provider, cfg.base_url
        if profile not in config.KINDS:
            raise UserError(f"There's no kind of session called {profile!r}.")
        return provider, cfg.provider_url(cfg.profile(profile))

    def set_key(self, key: str, provider: str = "nanogpt", profile: str = "standard") -> None:
        from .netpolicy import key_problem
        key = (key or "").strip()
        if not key:
            spec = providers.PROVIDERS.get(provider)
            where = f" ({spec.key_hint})" if spec and spec.key_hint else ""
            raise UserError(f"That isn't an API key: paste the key {spec.name if spec else 'the provider'} "
                            f"shows you{where}.")
        if key_problem(key):                       # said without anything of the key: it may be most of it
            raise UserError("That isn't an API key: it has a space, a line break or another character no API key "
                            "has, picked up where it was copied from, perhaps. Nothing was stored: copy it again and "
                            "paste it here.")
        creds.set_key(key, *self._provider_of(provider, profile))

    def answer_in_the_clear(self, provider: str, allow, profile: str = "standard") -> None:
        """Your answer for a provider's key going over plain http to another machine on your network (the window's
        question): True sends it, False doesn't and isn't asked again for that address, None asks again."""
        if allow not in (True, False, None):
            raise UserError("The answer must be yes, no, or ask again.")
        creds.answer_in_the_clear(*self._provider_of(provider, profile), allow)

    def import_key(self) -> None:
        provider, base_url = self._provider_of("nanogpt")
        key = creds.vibe_manager_key(base_url)
        if not key:
            raise UserError("DA Vibe Manager has no NanoGPT key in your keyring.")
        creds.set_key(key, provider, base_url)

    def clear_key(self, provider: str = "nanogpt", profile: str = "standard") -> None:
        creds.delete_key(*self._provider_of(provider, profile))

    # ------------------------------------------------------------------ Tinfoil's proxy

    @staticmethod
    def _plan_sessions() -> list[dict]:
        """Only the live session files, without probing editors or the keyring."""
        from . import launcher
        result = []
        old = None
        for _, path in launcher.live_sessions():
            try:
                info = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if not isinstance(info, dict):
                continue
            if "provider" not in info:  # sessions opened by an earlier window
                if old is None:
                    old = {r.get("session"): r.get("provider") for r in usagelog.read(config.state_dir() / "requests.log")
                           if r.get("kind") == "session"}
                info["provider"] = old.get(info.get("session"))
            if info.get("provider") == "tinfoil-plan":
                result.append(info)
        return result

    def proxy_state(self, sessions=None, *, include_check=True) -> dict:
        """Tinfoil's proxy, for the window: whether it is `installed` (or the `problem` that keeps it from being: this
        computer's processor), what its sign-in `pays` with, whether it runs (`run`, `url`, `why`: Runner.state) and at
        its `usual` port, and what is being done to set it up: the `step`, how much of the download is here (`got` of
        `size` bytes), and the address of the sign-in's `page`."""
        problem, size, installed = "", 0, False
        try:
            size = tinfoil_helper.size()
            installed = tinfoil_helper.found() is not None
        except tinfoil_helper.HelperError as e:
            problem = str(e)
        now = self.proxy.state()
        plans = self._plan_sessions() if sessions is None else [s for s in sessions if s["provider"] == "tinfoil-plan"]
        pays, error = tinfoil_helper.sign_in_status()

        def total(key):
            return sum(s[key] for s in plans if type(s.get(key)) is int and s[key] > 0)

        return {"version": tinfoil_helper.VERSION, "installed": installed, "problem": problem, "size": size,
                "sessions": len(plans), "active": total("active"),
                "waiting": total("waiting"), "auth_error": error,
                "attestation": self.last_attestation("tinfoil-plan", now["since"]) if include_check and now.get("since") else None,
                "pays": pays, "usual": now["url"].endswith(f":{tinfoil_helper.PORTS[0]}"), **now, **self._step}

    @contextmanager
    def _proxy_action(self):
        """One change of the proxy at a time. Not on the server's loop: a look under way (proxy_follow) is waited for;
        a download or a sign-in isn't."""
        if not self._proxy_lock.acquire(timeout=0 if self._step_stop is not None else PROXY_WAIT_SECONDS):
            raise UserError(PROXY_BUSY)
        try:
            yield
        finally:
            self._proxy_lock.release()

    async def _proxy_step(self, name: str, work) -> None:
        """Do `work` (_set_up_proxy) as the one step of the proxy's setting up under way: from here on, while it waits
        for the window's own look at the proxy too, so that a Cancel then ends it before it has begun (until Dec 2026
        that one was lost, and the download or the sign-in started all the same)."""
        if self._step_stop is not None:
            raise UserError(PROXY_BUSY)
        stop = self._step_stop = threading.Event()
        stopped = self._step_stopped = asyncio.Event()
        self._step = {"step": name, "got": 0, "page": ""}
        try:
            until = time.monotonic() + PROXY_WAIT_SECONDS
            while not self._proxy_lock.acquire(blocking=False):
                if stop.is_set():
                    raise UserError(tinfoil_helper.STOPPED)
                if time.monotonic() >= until:
                    raise UserError(PROXY_BUSY)
                await asyncio.sleep(0.05)
            try:
                if stop.is_set():
                    raise UserError(tinfoil_helper.STOPPED)
                await self._set_up_proxy(work, stop, stopped)
            finally:
                self._proxy_lock.release()
        finally:
            stop.set()
            self._step_stop = self._step_stopped = None
            self._step = {"step": "", "got": 0, "page": ""}
        await in_thread(self.proxy_follow)

    async def _set_up_proxy(self, work, stop: threading.Event, stopped: asyncio.Event) -> None:
        """`work` (blocking, on a thread; given the event that ends it) until it is done. proxy_cancel (`stopped`), or the
        call given up (the window closing), ends it at once: the thread it leaves ends on its own."""
        task = asyncio.ensure_future(in_thread(work, stop))
        waiting = asyncio.ensure_future(stopped.wait())
        try:
            await asyncio.wait({task, waiting}, return_when=asyncio.FIRST_COMPLETED)
            if not task.done():
                raise UserError(tinfoil_helper.STOPPED)
            task.result()
        except tinfoil_helper.HelperError as e:
            raise UserError(str(e)) from None
        finally:
            stop.set()
            waiting.cancel()
            # read whenever it ends, so that nothing is said of it later
            task.add_done_callback(lambda t: t.cancelled() or t.exception())

    def _step_told(self, stop: threading.Event, **what) -> None:
        """How far the step that `stop` ends is, told by its thread: nothing once it is over."""
        if not stop.is_set():
            self._step = {**self._step, **what}

    async def proxy_install(self) -> None:
        """Download Tinfoil's proxy, the version this app was checked with, and keep it if it is exactly that."""
        await self._proxy_step("install", lambda stop: tinfoil_helper.install(
            stop, got_so_far=lambda got: self._step_told(stop, got=got)))

    async def proxy_sign_in(self) -> None:
        """Sign in to a Tinfoil plan, on Tinfoil's page in the user's browser, with its proxy."""
        await self._proxy_step("sign-in", lambda stop: tinfoil_helper.login(
            stop, page=lambda url: self._step_told(stop, page=url)))

    def proxy_cancel(self) -> None:
        """End the download or the sign-in under way, or about to be (on the server's loop)."""
        if self._step_stop is not None:
            self._step_stop.set()
            self._step_stopped.set()

    def _stop_proxy(self) -> None:
        if not self.proxy.stop():
            raise UserError(tinfoil_helper.STOP_TIMEOUT)

    def proxy_sign_out(self) -> None:
        """Keep starts excluded from before shutdown until logout has finished."""
        with self._proxy_action():
            try:
                self._stop_proxy()
                tinfoil_helper.logout()
                if tinfoil_helper.signed_in():
                    raise UserError("Tinfoil's sign-in is still present. Try signing out again.")
            except (UserError, tinfoil_helper.HelperError) as e:
                # A failed logout (including a late exit) is never an instruction
                # to reopen the listener with the remaining credentials.
                self._proxy_wanted(False)
                raise UserError(f"{e} Automatic startup is off.") from None

    @_writes
    def _proxy_wanted(self, on: bool) -> None:
        self._save_prefs({**self.prefs(), "tinfoil_proxy": on})

    def proxy_start(self) -> None:
        """Run the proxy, from now on whenever this app is open with private sessions on the plan."""
        with self._proxy_action():
            try:
                with tinfoil_helper.sign_in_lock():
                    self._start_proxy()
            except tinfoil_helper.HelperError as e:
                raise UserError(str(e)) from None

    def _start_proxy(self) -> None:
        if self.proxy.state()["run"] == tinfoil_helper.STOPPING:
            raise UserError(tinfoil_helper.STOP_TIMEOUT)
        try:
            if tinfoil_helper.found() is None:
                raise UserError("Tinfoil's proxy isn't installed yet: install it first.")
        except tinfoil_helper.HelperError as e:
            raise UserError(str(e)) from None
        if tinfoil_helper.signed_in() != tinfoil_helper.PLAN:
            raise UserError("Sign in to your Tinfoil plan first.")
        self._proxy_wanted(True)
        self.proxy.start()

    def proxy_stop(self) -> None:
        """Stop the proxy, until the user starts it again: the sessions on the plan stop at their next request."""
        with self._proxy_action():
            try:
                self._proxy_wanted(False)
            finally:
                self._stop_proxy()

    def _proxy_needed(self) -> bool:
        """Whether the proxy is to run: a profile is on a Tinfoil plan, or a session that runs still is, whatever its
        profile is on now; the user hasn't stopped it; and the sign-in is the plan's."""
        return (any(providers.get(p.provider).signs_in for p in config.load().profiles.values()) or bool(self._plan_sessions())) \
            and self.prefs()["tinfoil_proxy"] and tinfoil_helper.signed_in() == tinfoil_helper.PLAN

    def proxy_follow(self) -> None:
        """Run the proxy where it is needed, and end it where it isn't any more: as the window opens, after each change
        that may have made it so, and every few seconds (watch_proxy). Never while the user's own Start, Stop, sign-in
        or sign-out is under way."""
        if not self._proxy_lock.acquire(blocking=False):
            return
        try:
            state = self.proxy.state()["run"]
            if state == tinfoil_helper.STOPPING:
                return
            try:
                with tinfoil_helper.sign_in_lock():
                    if self._proxy_needed():
                        if state == tinfoil_helper.OFF and tinfoil_helper.found() is not None:
                            self.proxy.start()
                        return
            except tinfoil_helper.SignInChanging:
                pass                                # the command's sign-out, which waits for the proxy to end
            except (ConfigError, tinfoil_helper.HelperError):
                return                              # said where they are shown; a settings file half edited stops nothing
            # one that is off too: its file may be left from a window that was killed. Not ended in time: "Stopping" says so
            self.proxy.stop()
        finally:
            self._proxy_lock.release()

    def watch_proxy(self, closing: threading.Event) -> None:
        """proxy_follow until the window closes: a session can end, or the command sign out, with nothing asked of the
        window."""
        while True:
            try:
                self.proxy_follow()
            except Exception:  # noqa: BLE001 - looked at again in a moment: never a proxy nobody looks after
                pass
            if closing.wait(PROXY_LOOK_SECONDS):
                return

    # ------------------------------------------------------------------ commands and the editor

    def install_commands(self) -> dict:
        done = commands.install()
        taken = [commands.path_of(n) for n, s in done.items() if s == "taken"]
        if taken:
            raise UserError(f"{', '.join(map(str, taken))} is someone else's program, so it was left as it is.")
        return done

    @_writes
    def set_editor(self, name: str, on: bool) -> None:
        """The editor's switch: on, its Claude Code runs as each folder says (set_folder); off, as usual."""
        found = dict(editor.editors())
        if name not in found:
            raise UserError(f"{name}'s settings weren't found here.")
        path = found[name]
        value = editor.current(path)
        if editor.owner(value) == "other":
            raise UserError(f"{name}'s Claude Code already runs through another program ({value}): it was left as it is.")
        editor.switch(path, editor.wrapper_path() if on else None)

    def set_folder(self, folder: str, profile: str, only: bool | None = None, inherited=None) -> None:
        """How the editor's Claude Code runs in `folder`: on `profile`, or as usual (""); in the folders inside it
        too, or not (`only`; None: as it is listed now, a new one with them). The folder is looked at before the change is made, never while it is (_writes)."""
        folder = os.path.expanduser((folder or "").strip())
        if profile:
            config.load().profile(profile)                 # said now if there's no such profile
            is_dir, real = _looked_at(folder)
            if not is_dir:
                raise UserError(f"{folder or 'That'} isn't a folder.")
        else:
            real = self._listed_as(folder)
        self._choose(real, profile, only, inherited=inherited)

    def _listed_as(self, folder: str) -> str:
        """The folders' list's own name for `folder`, to take it off: as the list has it (the window's ×, which names
        it so: nothing is looked at), else its real path, else, where it doesn't answer, as it is written."""
        if os.path.normpath(folder) in self._folders().folders:
            return os.path.normpath(folder)
        try:
            return shares.look(folder)[1]
        except shares.Gone:
            return os.path.normpath(os.path.abspath(folder))

    @_writes
    def _choose(self, real: str, profile: str, only: bool | None = None, new_only: bool = False,
                confirmation: dict | None = None, inherited=None) -> bool | dict:
        """The folders' list with `real` (a real path) on `profile` ("": off it); `only` as set_folder's, and `new_only`
        what it is for one not listed yet. Whether the choice reaches the folders inside it."""
        f = self._folders()
        if only is None and real not in f.folders:
            only = new_only
        if confirmation is not None and real in f.folders and real not in f.only and f.folders[real] != profile:
            scope = {"folder": real, "previous": f.folders[real], "profile": profile}
            if scope != confirmation:
                return scope  # no changes until the exact resolved path and scope are confirmed
        f = folders.with_folder(f, real, profile, resolved=True, only=only)
        if not profile and inherited is not None and list(folders.choice(f, real, resolved=True)) != inherited:
            raise UserError("The parent folder rule changed. Refresh and review the new choice before removing this folder.")
        folders.save(f)
        return real in f.folders and real not in f.only

    @_writes
    def set_other(self, profile: str) -> None:
        """How the editor's Claude Code runs in every folder not chosen: as usual (""), or on `profile`."""
        if profile:
            config.load().profile(profile)
        folders.save(replace(self._folders(), other=profile))

    @staticmethod
    def _folders() -> folders.Folders:
        try:
            return folders.load()
        except folders.FoldersError as e:
            raise UserError(str(e)) from None

    def open_in_editor(self, name: str, folder: str, profile: str, popen=None, *, confirmation=None) -> bool | dict:
        """`folder` in editor `name`, its Claude Code on `profile`: the folder chosen so, the editor's switch
        on, and the editor opened on it. It is chosen for itself alone: other windows, on folders inside it, stay as
        they are. One listed already with the folders inside it keeps them (they would leave a private kind
        unasked): returned, whether it does, for the window to say. The folder is looked at first, in a process of
        its own, and no change waits on it (_writes)."""
        folder = os.path.expanduser((folder or "").strip())
        if not folder:
            raise UserError("Choose the folder to work in first.")
        folder = os.path.normpath(folder)        # one folder once in Recent folders, typed with a "/" at its end or not
        is_dir, real = _looked_at(folder)
        if not is_dir:
            raise UserError(f"{folder} isn't a folder.")
        command = editor.open_command(name)
        if command is None:
            raise UserError(f"{name} couldn't be found here to open it.")
        if profile:
            config.load().profile(profile)                 # said now if there's no such profile
        reaches = self._choose(real, profile, new_only=True, confirmation=confirmation)
        if isinstance(reaches, dict):
            return reaches
        self.set_editor(name, True)
        import subprocess
        # the user's editor, with the user's own environment (hostenv.user_env: not the app's sealed one)
        (popen or subprocess.Popen)([*command, folder], env=hostenv.user_env(), stdin=subprocess.DEVNULL,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        self._remember(folder)
        return reaches

    @_writes
    def _remember(self, folder: str) -> None:
        """`folder` first in Recent folders."""
        prefs = self.prefs()
        prefs["recent"] = [folder] + [f for f in prefs["recent"] if f != folder][:RECENT - 1]
        self._save_prefs(prefs)

    def sessions(self) -> list[dict]:
        """The sessions running on DA Private Coder now: what started each, in which folder, on which
        profile; the last request it made and how it went; and why it would stop at its next one."""
        from . import launcher
        records = usagelog.read(config.state_dir() / "requests.log")
        checks = _reply_checks(records)
        # each session's last request, its last one a model answered, the requests refused here (sent nowhere)
        # since then, and what it was started with (its "session" line: provider and models)
        last: dict[str, dict] = {}
        answered: dict[str, dict] = {}
        refused: dict[str, list[dict]] = {}
        began: dict[str, dict] = {}
        for r in records:
            sid = r.get("session")
            if not sid:
                continue
            if r.get("kind") == "session":
                began[sid] = r
            elif r.get("kind") == "request":
                last[sid] = r
                if r.get("status") == 200:
                    answered[sid] = r
                    refused.pop(sid, None)
                elif not _sent(r):
                    refused.setdefault(sid, []).append(r)

        def said(r: dict) -> dict:
            return {"t": r.get("t", "")[:19].replace("T", " "), "model": r.get("model", ""),
                    "asked_for": r.get("asked_for", ""), "sent": _sent(r), "status": r.get("status"),
                    "error": str(r.get("error") or "")[:300], "provider": r.get("provider", ""),
                    "service": r.get("service", ""), "sealing": r.get("sealing", "") if _sent(r) == "sealed" else "",
                    # what the TEE model's attestation was of ("gateway": RedPill's), for the window
                    "attested": r.get("attested", ""), **_reply_of(r, checks)}

        out = []
        for pid, path in launcher.live_sessions():
            try:
                info = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            editors = [(n, Path(p)) for n, p in info.get("editors") or []]
            sid = info.get("session")
            r, ok, no, start = last.get(sid), answered.get(sid), refused.get(sid) or [], began.get(sid) or {}
            models = info.get("models", start.get("models"))
            models = models if isinstance(models, list) else []
            provider = info.get("provider", start.get("provider", ""))
            service = info.get("service", start.get("service", ""))
            stops = gate.Gate(info.get("profile", ""), editors, info.get("folder", "")).why()
            if provider == "tinfoil-plan" and self.proxy.state()["run"] in (tinfoil_helper.OFF, tinfoil_helper.STOPPING):
                stops = stops or "Tinfoil's proxy is stopped or stopping."
            out.append({"pid": pid, "profile": info.get("profile", ""), "kind": info.get("kind", ""),
                        "folder": info.get("folder", ""), "editor": ", ".join(n for n, _ in editors),
                        "started": info.get("started"),
                        # what it runs: the provider and the models it started with (default, opus, quick)
                        "provider": provider, "service": service,
                        "active": info.get("active", 0), "waiting": info.get("waiting", 0), "models": [m for m in models if isinstance(m, str)][:3],
                        "began_on": info.get("began_on") or "",
                        "last": said(r) if r else None,
                        "answered": said(ok) if ok else None,
                        # refused since the last answer: the latest, and how many (the model each asked for)
                        "refused": {**said(no[-1]), "count": len(no),
                                    "models": sorted({x.get("model", "") for x in no})} if no else None,
                        "stops": stops})
        return sorted(out, key=lambda s: s.get("started") or 0, reverse=True)

    # ------------------------------------------------------------------ settings

    @_writes
    def save_profile(self, name: str, fields: dict) -> None:
        cfg = config.load()
        profile = cfg.profile(name)
        change = {}
        if "context" in fields:
            if fields["context"] not in config.CONTEXTS:
                raise UserError(f"The context must be one of {', '.join(map(str, config.CONTEXTS))}.")
            change["context"] = fields["context"]
        for key, most in LIMIT_FIELDS.items():
            if key in fields:
                value = fields[key]                 # None: the provider's own
                if value is not None and (isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= most):
                    raise UserError(f"A limit is a whole number from 0 (no limit) to {most}; leave it empty for the provider's own.")
                change[key] = value
        for key in PROFILE_FIELDS:
            if key in fields:
                if not isinstance(fields[key], str):
                    raise UserError(f"{key} must be text.")
                change[key] = fields[key].strip()
        if "base_url" in change and providers.PROVIDERS.get(change.get("provider", profile.provider)) and \
                providers.get(change.get("provider", profile.provider)).own_address:
            # said of the address typed, as the field has it: the settings file's error began with the file's path and
            # "[profiles.standard]: base_url" (until Nov 2026)
            from .netpolicy import InsecureURL, check_url
            if not change["base_url"]:
                raise UserError("Give your provider's address first.")
            try:
                check_url(change["base_url"], "That address")
            except InsecureURL as e:
                raise UserError(str(e)) from None
        if change.get("provider", profile.provider) != profile.provider or \
                change.get("base_url", profile.base_url) != profile.base_url:
            change["routes"] = {}           # one provider's hosts mean nothing to another, nor do its limits
            change.update({key: None for key in LIMIT_FIELDS if key not in fields})
        new = providers.PROVIDERS.get(change.get("provider", profile.provider))
        if new is not None and new.id != profile.provider and {new.id, profile.provider} != {"tinfoil", "tinfoil-plan"}:
            # another provider's models: its own for this kind, unless chosen with it (a model of NanoGPT's private/
            # isn't one of Tinfoil's, nor a TEE/ one Chutes'); NanoGPT's are the settings' own defaults
            own = config.DEFAULTS.profiles.get(profile.kind)
            models = new.defaults.get(profile.kind) or (
                (own.model, own.opus_model, own.fast_model, own.vision_model) if new.id == "nanogpt" and own and profile.kind != "standard" else None)
            for key, value in zip(("model", "opus_model", "fast_model", "vision_model"), models or ()):
                change.setdefault(key, value)
        config.save(cfg.with_profile(replace(profile, **change)))

    @_writes
    def save_route(self, name: str, model: str, route) -> None:
        """Which of the provider's hosts runs `model` in profile `name` (None or auto: its own choice)."""
        cfg = config.load()
        profile = cfg.profile(name)
        if not routes.routable(profile.provider, model):
            raise UserError(f"{model} can't be given a route here: only a model of NanoGPT or OpenRouter that goes in "
                            "the clear (not a private, TEE or Claude one).")
        try:
            route = routes.clean(profile.provider, route)
        except ValueError as e:
            raise UserError(str(e)) from None
        chosen = {k: v for k, v in profile.routes.items() if k != model}
        if route:
            chosen[model] = route
        config.save(cfg.with_profile(replace(profile, routes=chosen)))

    @_writes
    def set_tee_names(self, on: bool) -> None:
        """Enclave checks' "Name the provider behind each TEE reply" (config.py tee_name_upstreams): saved in the
        settings file, which every running session's proxy reads before each TEE reply's check, so it holds from
        the next reply on; off, nothing more is asked of api.redpill.ai."""
        cfg = config.load()
        config.save(replace(cfg, tee_name_upstreams=bool(on)))

    @_writes
    def setup_provider(self, provider: str, base_url: str = "") -> None:
        """Setup's provider: NanoGPT (as before: every kind of session on it), or another, whose kind of session is
        set to it (SETUP_KIND: Tinfoil's private one, Chutes' TEE one, any other's standard one), with its models,
        and made the session Start opens. A provider of your own needs its address."""
        spec = providers.PROVIDERS.get(provider)
        if spec is None:
            raise UserError(f"There's no provider called {provider!r}.")
        prefs = self.prefs()
        if provider != "nanogpt":
            kind = SETUP_KIND.get(provider, "standard")
            fields = {"provider": provider, **({"base_url": base_url} if spec.own_address else {})}
            if spec.own_address and not (base_url or "").strip():
                raise UserError("Give your provider's address first.")
            current = config.load().profile(kind)
            if current.provider != provider or (spec.own_address and current.base_url != base_url.strip()):
                self.save_profile(kind, fields)
            prefs["start"] = kind
        prefs["setup"] = provider
        self._save_prefs(prefs)

    @_writes
    def set_start(self, session: str) -> None:
        if session not in SESSIONS:
            raise UserError(f"A session is one of {', '.join(SESSIONS)}.")
        prefs = self.prefs()
        prefs["start"] = session
        self._save_prefs(prefs)

    @_writes
    def told_tray_library(self) -> None:
        """Remember that the tray library's notification was shown (tray.tell_of_library), so it isn't again."""
        prefs = self.prefs()
        prefs["told_tray_library"] = True
        self._save_prefs(prefs)

    @_writes
    def set_theme(self, theme: str) -> None:
        if theme not in THEMES:
            raise UserError(f"The colours are one of {', '.join(THEMES)}.")
        prefs = self.prefs()
        prefs["theme"] = theme
        self._save_prefs(prefs)

    # ------------------------------------------------------------------ NanoGPT: models and the enclave

    async def models(self, profile: str = "private", fresh: bool = False) -> list[dict]:
        """The models a profile can choose, with what they can do and cost: for a private one NanoGPT's
        Private Mode models now, for a TEE one its TEE models, for a standard one its provider's that take
        tool calls (public lists: no key is sent, but to a provider of your own that asks for one). The settings
        are read off the server's loop (they ask the keyring), and the whole list is given LIST_SECONDS."""
        cfg = await in_thread(config.load)
        try:
            return await asyncio.wait_for(self._list_models(cfg, profile, fresh), LIST_SECONDS)
        except TimeoutError:
            raise UserError(f"The list of models didn't come within {LIST_SECONDS} seconds, so it was given up: try "
                            "again later.") from None

    async def _list_models(self, cfg, profile: str, fresh: bool) -> list[dict]:
        p = cfg.profile(profile)
        url = cfg.provider_url(p)
        cache = (p.kind, p.provider, url)
        hit = self._models.get(cache)
        if hit and not fresh and time.monotonic() - hit[0] < MODELS_FOR:
            return hit[1]
        service = providers.service_at(url)
        if p.kind != "standard" and not service and not offers_private_mode(cfg.base_url):
            raise UserError(f"{shown(cfg.base_url)} isn't NanoGPT, so it has no Private Mode or TEE models.")
        caps: dict | None
        whole = True                    # kept for MODELS_FOR only when what each model can do and costs was read too
        if service:
            # Tinfoil's or Chutes' public list (no key is sent): every model at Tinfoil's address is sealed to its
            # attested router, a -TEE one at Chutes' to an attested instance; a profile lists those of its kind
            caps = await self._sealed_listing(service, url)
            ids = sorted(m for m, c in caps.items() if c.get("tools")
                         and config.RANK[providers.tier_of(p.provider, url, m)] >= config.RANK[p.kind])
        elif p.kind == "private":
            ids = await list_private_models(cfg.base_url)
            try:
                caps = await capabilities.fetch_nanogpt(cfg.base_url)
            except Exception:  # noqa: BLE001 - listed without what they can do, and asked again next time
                caps, whole = {}, False
        elif p.kind == "tee":
            caps = await capabilities.fetch_nanogpt(cfg.base_url)
            ids = sorted(m for m in caps if is_tee(m))
        elif p.provider in ("nanogpt", "openrouter"):
            caps = await capabilities.fetch(p.provider, url) or {}
            ids = sorted(m for m, c in caps.items() if c.get("tools"))
        else:
            spec = providers.get(p.provider)
            key = await in_thread(creds.get_key, p.provider, url)
            if not key and not spec.key_optional:
                raise UserError(f"{spec.name}'s list of models needs your {spec.name} API key: add it below, and its "
                                "models are listed here.")
            caps, ids = None, await self._listed(url, key, p.provider)
        out = []
        for m in ids:
            c = (caps.get(m) if service else capabilities.lookup(caps, m)) or {} if caps else {}
            price = c.get("pricing")
            found = providers.privacy_of(p.provider, url, m)
            # NanoGPT's Private Mode costs its TEE twin's listed prices and 5%; Tinfoil's are its own
            markup = capabilities.PRIVATE_MARKUP if found.service == "nanogpt-private" and not service else 1.0
            out.append({"id": m, "vision": bool(c.get("vision")) if c else None, "tools": bool(c.get("tools")) if c else None,
                        # how private it is where its requests go (llm/privacy.py): its level, words and mark
                        "privacy": found.to_dict(),
                        "context": c.get("context"), "included": bool(c.get("included")) and p.provider == "nanogpt",
                        "routable": routes.routable(p.provider, m),
                        "price": {k: round(price[k] * markup, 4) for k in ("input", "cache_read", "output")} if price else None})
        if whole:
            # a list without prices or what each can see stayed so for ten minutes (until Nov 2026)
            self._models[cache] = (time.monotonic(), out)
        return out

    @staticmethod
    async def _sealed_listing(service: str, url: str) -> dict:
        """Tinfoil's or Chutes' public list of models, what each can do and costs (no key is sent)."""
        try:
            if service == "tinfoil":
                from .llm.tinfoil_direct import Listing, listing_capabilities
                listed = listing_capabilities(await Listing(url).fetch())
            else:
                from .llm.chutes_client import list_chutes_models
                from .llm.chutes_client import listing_capabilities as chutes_capabilities
                listed = chutes_capabilities(await list_chutes_models())
        except Exception as e:  # noqa: BLE001 - said as it is
            raise UserError(f"{providers.name(service)}'s list of models couldn't be read: {e}") from None
        return capabilities.from_listing(listed)

    @staticmethod
    async def _listed(url: str, key: str | None, provider: str = "custom") -> list[str]:
        """The ids a provider's list of models has, asked for with its key: OpenAI's /models (a provider of your
        own), or the Messages API's /v1/models (one that speaks Anthropic's: each model it lists, at most 1000)."""
        import httpx

        from .llm.client import reading_options
        from .llm.secure_http import loads
        from .netpolicy import check_url
        check_url(url, "Your provider's base URL")
        # a provider on this computer or its network is reached directly, never through a proxy the environment
        # names: its key went to it (DA Toolkit's c6de017, as DA Vibe Manager's)
        if providers.get(provider).api == "anthropic":
            from .proxy import upstream_url
            where = upstream_url(url, "/v1/models", "limit=1000")
            headers = {"anthropic-version": providers.ANTHROPIC_VERSION}
        else:
            where, headers = url.rstrip("/") + "/models", {}
        headers.update(providers.auth_headers(provider, key))
        # what went wrong said in words: an address that never answered was "ConnectTimeout: " (httpx's timeouts say
        # nothing), and one that answered with a page, not a list, a JSON parser's complaint (until Nov 2026)
        try:
            async with httpx.AsyncClient(timeout=30, follow_redirects=False, **reading_options(url)) as client:
                r = await client.get(where, headers=headers)
                if r.status_code >= 300:            # said without the address's password (httpx's own error quotes it)
                    raise UserError(f"{shown(url)} answered HTTP {r.status_code} when asked for its models.")
                listed = loads(r.content)
                data = listed.get("data") if isinstance(listed, dict) else None
        except httpx.TimeoutException:
            raise UserError(f"{shown(url)} didn't answer in time when asked for its models.") from None
        except httpx.TransportError:
            raise UserError(f"{shown(url)} couldn't be reached to ask for its models.") from None
        except ValueError:
            raise UserError(f"{shown(url)} didn't answer with a list of models.") from None
        return sorted(m["id"] for m in data or [] if isinstance(m, dict) and isinstance(m.get("id"), str))

    async def hosts(self, profile: str, model: str) -> dict:
        """The hosts the profile's provider lists for `model`, for a route of the user's choosing (given LIST_SECONDS
        in all)."""
        cfg = await in_thread(config.load)
        p = cfg.profile(profile)
        if not routes.routable(p.provider, model):
            raise UserError(f"{model} can't be given a route here.")
        try:
            return await asyncio.wait_for(routes.fetch_hosts(p.provider, cfg.provider_url(p), model), LIST_SECONDS)
        except TimeoutError:
            raise UserError(f"The list of hosts for {model} didn't come within {LIST_SECONDS} seconds, so it was given "
                            "up: try again later.") from None
        except Exception as e:  # noqa: BLE001 - said as it is
            raise UserError(f"The list of hosts for {model} couldn't be read: {e}") from None

    async def check(self, model: str = "", service: str = "") -> dict:
        """Attest the private enclave now (or with `model`, a TEE model's; with `service` "tinfoil", Tinfoil's router,
        via the selected route; with "chutes" and `model`, Chutes' instances of that -TEE model, as far as is shown without
        the key), as a session does before it sends anything. Given CHECK_SECONDS in all, and stopped by stop_checks
        (the window's Stop): what it waits on is let go of then, and nothing it finds later is logged or shown. Until
        Nov 2026 a check had no limit of its own, nor a Stop, and every Check button waited on it."""
        # its Stop is there before anything is waited for: one pressed while the settings were still being read (behind
        # a keyring that didn't answer, two seconds) stopped nothing, and the window said "Stopping…" for the whole check
        stop = asyncio.Event()
        self._stops.add(stop)
        work = stopped = None
        finished = False
        try:
            cfg = await in_thread(config.load)
            work = asyncio.ensure_future(self._check(cfg, model, service))
            stopped = asyncio.ensure_future(stop.wait())
            await asyncio.wait({work, stopped}, timeout=CHECK_SECONDS, return_when=asyncio.FIRST_COMPLETED)
        finally:
            self._stops.discard(stop)
            if stopped is not None:
                stopped.cancel()
            finished = work is not None and work.done()
            if work is not None and not finished:
                work.cancel()               # what it waits on is let go of: a thread ends on its own, its result unread
        if finished:
            return work.result()
        if stop.is_set():
            raise UserError("The check was stopped: nothing it finds is kept.")
        raise UserError(f"The check wasn't done within {CHECK_SECONDS / 60:g} minutes, so it was given up and nothing it "
                        "finds is kept: try again later.")

    def stop_checks(self) -> None:
        """Stop each check under way (the window's Stop)."""
        for stop in list(self._stops):
            stop.set()

    async def _check(self, cfg, model: str, service: str) -> dict:
        if service == "tinfoil":
            return await self.check_tinfoil(cfg)
        if service == "chutes":
            return await self.check_chutes(model)
        if model:
            return await self.check_tee(cfg, model)
        if not offers_private_mode(cfg.base_url):
            raise UserError(f"{shown(cfg.base_url)} isn't NanoGPT, so it has no Private Mode.")
        from .proxy import attesting_within
        try:
            # given a limit of its own, as a session's is (proxy.attesting_within)
            att = (await Enclave(relay_url(cfg.base_url), verifier=attesting_within()).current()).attestation
        except Exception as e:  # noqa: BLE001 - said as it is
            self.log.write("attested", error=str(e)[:300])
            raise UserError(f"The enclave couldn't be verified: {e}") from None
        from .proxy import attested_line
        self.log.write("attested", **attested_line(att))
        return self.last_attestation() or {}

    async def check_tinfoil(self, cfg=None) -> dict:
        """Tinfoil's router attested now, from its own V3 document, checked on this computer by Tinfoil's verifier in a
        process of its own (no key is sent), as a session on Tinfoil does before it sends anything
        (llm/tinfoil_direct.py)."""
        from .llm.tinfoil_direct import TinfoilState
        from .proxy import attested_line
        from .llm.tinfoil_plan import plan_state
        cfg = cfg or await in_thread(config.load)
        plan = cfg.profile("private").provider == "tinfoil-plan"
        service = "tinfoil-plan" if plan else "tinfoil"
        before = self.proxy.state().get("since", 0) if plan else 0
        enclave = (plan_state(tinfoil_helper.Shared()) if plan else TinfoilState(providers.TINFOIL_BASE_URL)).enclave
        try:
            att = (await enclave.current()).attestation
        except Exception as e:
            self.log.write("attested", service=service, since=getattr(enclave, "since", 0) or before, error=str(e)[:300])
            raise UserError(f"Tinfoil's router couldn't be verified: {e}") from None
        self.log.write("attested", service=service, since=getattr(enclave, "since", 0), **attested_line(att))
        return self.last_attestation(service, enclave.since if plan else None) or {}

    async def check_chutes(self, model: str) -> dict:
        """What can be checked of Chutes' instances of -TEE `model` without the key (llm/chutes_client.py
        attest_public: Chutes' public evidence for a nonce of ours, Intel's and NVIDIA's checks, the published
        images; each instance's key binding is shown only to a session, which has the key)."""
        from .llm.chutes_client import ChutesE2EEClient
        from .llm.privacy import CHUTES_BASE_URL, is_tee_id
        from .proxy import ATTESTED
        if not is_tee_id(model):
            raise UserError(f"{model} isn't one of Chutes' end-to-end encrypted models (…-TEE).")
        def attest():
            # its client closed by the thread that uses it, once it is done: a check stopped or given up lets go of
            # the thread, which closes it when it ends
            client = ChutesE2EEClient(CHUTES_BASE_URL, None)
            try:
                return client.attest_public(model)
            finally:
                client.close()
        try:
            att = await in_thread(attest)
        except Exception as e:  # noqa: BLE001 - said as it is
            self.log.write("attested_tee", model=model, service="chutes", error=str(e)[:300])
            raise UserError(f"Chutes' instances of {model} couldn't be checked: {e}") from None
        found = att.to_dict()
        self.log.write("attested_tee", model=model, service="chutes", **{k: found.get(k) for k in ATTESTED})
        return next(a for a in self.tee_attestations() if a["model"] == model)

    async def check_tee(self, cfg, model: str) -> dict:
        """A TEE model's enclave, attested now (llm/tee.py): NanoGPT asks for the key to answer."""
        from .proxy import ATTESTED, attest_tee
        if not is_tee(model):
            raise UserError(f"{model} isn't one of NanoGPT's TEE models.")
        try:
            key = await in_thread(creds.get_key, "nanogpt", cfg.base_url)
        except creds.KeyringUnavailable as e:
            raise UserError(str(e)) from None
        if not key:
            raise UserError("NanoGPT shows a TEE model's attestation only with your API key: store it first (Setup).")
        try:
            att = await in_thread(attest_tee, cfg.base_url, key, model)
        except Exception as e:  # noqa: BLE001 - said as it is
            self.log.write("attested_tee", model=model, error=str(e)[:300])
            raise UserError(f"{model}'s enclave didn't attest: {e}") from None
        self.log.write("attested_tee", model=model, **{k: att.get(k) for k in ATTESTED})
        return next(a for a in self.tee_attestations() if a["model"] == model)

    # ------------------------------------------------------------------ opening Claude Code

    def open(self, folder: str, profile: str = "private", popen=None) -> None:
        """Claude Code on `profile` in a terminal, in `folder` (looked at by a process of its own: launch.py), and the
        folder remembered."""
        folder = os.path.expanduser((folder or "").strip())
        if not folder:
            raise UserError("Choose the folder to work in first.")
        # one folder once in Recent folders, typed with a "/" at its end or not (it was there twice, until Nov 2026)
        folder = os.path.normpath(folder)
        config.load().profile(profile)                     # said now if there's no such profile
        command = commands.target_argv() + (["claude-private"] if profile == "private"
                                            else ["claude", "--profile", profile])
        try:
            # the user's terminal, with the user's own environment (hostenv.user_env); the claude-private it runs seals
            # its own, and gives Claude Code the sealed one (launcher.child_env)
            launch.open_in_terminal(folder, command, hostenv.user_env(), **({"popen": popen} if popen else {}))
        except launch.LaunchError as e:
            raise UserError(str(e)) from None
        self._remember(folder)

    @_writes
    def forget_folder(self, folder: str) -> None:
        prefs = self.prefs()
        prefs["recent"] = [f for f in prefs["recent"] if f != folder]
        self._save_prefs(prefs)


async def in_thread(fn, *args, **kwargs):
    """Blocking work (the keyring, files, starting a terminal) off the server's loop."""
    return await asyncio.to_thread(fn, *args, **kwargs)
