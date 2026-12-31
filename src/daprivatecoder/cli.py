"""The commands.

  daprivatecoder                                    the window (--browser: in the web browser)
  claude-private [Claude Code's arguments]          Claude Code on NanoGPT's private models
  daprivatecoder claude-private [...]               the same (what the claude-private command runs)
  daprivatecoder claude [--profile NAME] [...]      the same on any profile (tee, standard: not end-to-end encrypted)
  daprivatecoder editor on|off|status [--profile]   the switch for Claude Code in VSCodium and VS Code
  daprivatecoder key set|clear|status [--provider]  an API key (NanoGPT's, OpenRouter's…), in your keyring
  daprivatecoder status                             what is set up here
  daprivatecoder check [--profile NAME]             attest the enclave(s), list the profile's models and prices
  daprivatecoder log [-n N]                         what each session asked of which model, and the cost
  daprivatecoder serve ...                          the proxy itself (claude-private starts it)
  daprivatecoder search-server ...                  the web search tool (Claude Code starts it)
"""

from __future__ import annotations

import argparse
import getpass
import os
import secrets
import sys
from dataclasses import replace
from pathlib import Path

from . import __version__, config, providers
from .config import ConfigError, state_dir
from .coredumps import no_core_dumps
from .netpolicy import shown

PRIVATE = "private"
# the window's own options (app.py): with none of the commands, they open it
WINDOW_OPTIONS = ("--browser", "--window", "--no-open", "--port")


class CliError(Exception):
    pass


def _fail(prog: str, e: Exception) -> int:
    from .netpolicy import scrubbed
    print(f"{prog}: {scrubbed(str(e))}", file=sys.stderr)      # no address with its password in it
    return 1


# ---------------------------------------------------------------------- starting Claude Code

def _launch(prog: str, profile: str, args: list[str]) -> int:
    from . import launcher
    try:
        launcher.run(config.load(), profile, args)       # becomes Claude Code: returns only by raising
    except (ConfigError, launcher.LaunchError, OSError) as e:
        return _fail(prog, e)
    return 1


def claude_private() -> None:
    """claude-private: every argument is Claude Code's."""
    no_core_dumps()                                      # first: nothing of a session may reach a core file
    sys.exit(_launch("claude-private", PRIVATE, sys.argv[1:]))


def _claude(argv: list[str]) -> int:
    if argv[:1] == ["--folders"]:                    # the editor's switch (claude-editor)
        from . import launcher
        try:
            launcher.run_for_folder(argv[1:])
        except (ConfigError, launcher.LaunchError, OSError) as e:
            return _fail("daprivatecoder", e)
        return 1
    profile = PRIVATE
    if argv[:1] == ["--profile"] and len(argv) > 1:
        profile, argv = argv[1], argv[2:]
    elif argv and argv[0].startswith("--profile="):
        profile, argv = argv[0].split("=", 1)[1], argv[1:]
    return _launch("daprivatecoder", profile, argv)


# ---------------------------------------------------------------------- the key

def _key(args) -> int:
    from . import creds
    provider, base_url = args.provider, ""
    spec = providers.get(provider)
    name = spec.name
    # the address the key goes to, whose origin is kept beside it (creds.py): NanoGPT's base_url, a provider's own
    # fixed one (providers.py), or the standard profile's, for one of your own
    if spec.base_url:
        base_url = spec.base_url
    elif provider == "nanogpt":
        try:
            base_url = config.load().base_url
        except ConfigError:
            base_url = ""                   # stored without one: it takes the address it is first read for
    if spec.own_address:
        cfg = config.load()
        standard = cfg.profile("standard")
        if not providers.get(standard.provider).own_address:
            raise CliError("The standard profile's provider isn't one of your own: set provider and base_url first.")
        base_url = cfg.provider_url(standard)
        name = f"the provider at {shown(base_url)}"
    flag = "" if provider == "nanogpt" else f" --provider {provider}"
    if args.action == "status":
        key = creds.get_key(provider, base_url, sending=False) if spec.own_address else creds.get_key(provider, base_url)
        print(f"A key for {name} is stored in your keyring (ending {key[-4:]})." if key
              else f"No key for {name} is stored. Store one with: daprivatecoder key set{flag}")
        if key and creds.in_the_clear_state(provider, base_url) in ("ask", "declined"):
            print(f"It isn't sent there: it would go unencrypted, over plain http. Store it again with: daprivatecoder "
                  f"key set{flag} in a terminal, and answer y, or use the server's https:// address.")
        return 0
    if args.action == "clear":
        creds.delete_key(provider, base_url)
        print(f"The key for {name} was removed from your keyring.")
        return 0
    if args.from_vibe_manager:
        if provider != "nanogpt":
            raise CliError("DA Vibe Manager's key is NanoGPT's.")
        key = creds.vibe_manager_key(base_url) or ""
        if not key:
            raise CliError("DA Vibe Manager has no NanoGPT key in your keyring.")
    elif sys.stdin.isatty():
        key = getpass.getpass(f"API key for {name} (it isn't shown as you type): ")
    else:
        key = sys.stdin.readline()
    from .netpolicy import key_problem
    key = key.strip()
    if not key:
        raise CliError("That isn't an API key: nothing was stored.")
    if key_problem(key):
        raise CliError("That isn't an API key (it has a space, a line break or another character no API key has, "
                       "picked up where it was copied from, perhaps): nothing was stored.")
    creds.set_key(key, provider, base_url)
    print(f"The key for {name} is stored in your keyring.")
    if creds.in_the_clear_state(provider, base_url) in ("ask", "declined"):
        # plain http to another machine on your network: anyone on it can read what goes, the key included
        asked = (f"It would go unencrypted, over plain http, to {shown(base_url)}, where anyone on your network can "
                 "read it. Send it there? [y/N] ")
        yes = sys.stdin.isatty() and input(asked).strip().lower() in ("y", "yes")
        creds.answer_in_the_clear(provider, base_url, yes)
        print("It is sent there unencrypted from now on." if yes else
              "It isn't sent there: use the server's https:// address, or store the key again in a terminal and "
              "answer y.")
    return 0


# ---------------------------------------------------------------------- the editor switch

def _wrapper_state(value) -> str:
    from . import editor
    named = editor.profile_of(value)
    if named == editor.PER_FOLDER:
        return "on (DA Private Coder: each folder as chosen, the rest as usual or as `other` says)"
    if named:
        return f"on (every session on DA Private Coder's {named} profile: claude-private set by hand)"
    return "off" if not value else f"another wrapper: {value}"


def _kind_words(profile: str) -> str:
    return {"private": "NanoGPT's private models", "tee": "NanoGPT's TEE models (attested, NOT end-to-end encrypted)",
            "": "Claude as usual, on Anthropic's models"}.get(profile, f"the {profile} profile's models (NOT private: in the clear)")


def _folders_said() -> str:
    from . import folders
    f = folders.load()
    lines = [f"  {folder}{' (this folder only)' if folder in f.only else ''}: {_kind_words(profile)}"
             for folder, profile in sorted(f.folders.items())]
    lines.append(f"  every other folder: {_kind_words(f.other)}")
    return "\n".join(lines)


def _editor(args) -> int:
    from . import editor, folders
    if args.action == "folder":
        if not args.which or not args.profile:
            raise CliError("Say the folder and how it runs: daprivatecoder editor folder PATH private|tee|standard|usual")
        profile = "" if args.profile == "usual" else args.profile
        if profile:
            config.load().profile(profile)               # said now if there's no such profile
        # looked at in a process of its own: a folder on a share that has gone is said so, not waited on for good
        from . import shares
        try:
            is_dir, real = shares.look(os.path.expanduser(args.which))
        except shares.Gone as e:
            raise CliError(f"{e} Nothing was changed.") from None
        if not is_dir:
            raise CliError(f"{args.which} isn't a folder.")
        folders.save(folders.with_folder(folders.load(), real, profile, resolved=True, only=args.only))
        print(f"Claude Code in {real} runs on {_kind_words(profile)}, in a new conversation, "
              "wherever the editor's switch is on.\n" + _folders_said())
        return 0
    found = [(name, path) for name, path in editor.editors()
             if not args.which or args.which.lower() in name.lower().replace(" ", "")]
    if not found:
        raise CliError("No VSCodium or VS Code settings were found here." if not args.which
                       else f"No settings of {args.which} were found here.")
    if args.action == "status":
        for name, path in found:
            print(f"{name}: {_wrapper_state(editor.current(path))}")
        print("Folders:\n" + _folders_said())
        return 0
    if args.action == "on" and args.other:
        other = "" if args.other == "usual" else args.other
        if other:
            config.load().profile(other)                 # said now if there's no such profile
        folders.save(replace(folders.load(), other=other))
    wrapper = editor.wrapper_path() if args.action == "on" else None
    # the folders' file read before any editor is changed: one that can't be read stopped `editor on` after it had
    # switched every editor on, with a traceback (until Nov 2026)
    listed = _folders_said() if wrapper else ""
    for name, path in found:
        value = editor.current(path)
        if editor.owner(value) == "other":
            print(f"{name}: left as it is: its Claude Code already runs through another program ({value}).")
            continue
        changed = editor.switch(path, wrapper)
        print(f"{name}: {'changed' if changed else 'already so'} ({path})")
    if wrapper:
        print("Claude Code in the editor now runs as each folder says (in a new conversation):\n" + listed
              + "\nTo choose a folder: daprivatecoder editor folder PATH private|tee|standard|usual"
              "\nTo switch back: daprivatecoder editor off")
    else:
        print("Claude Code in the editor runs as usual, on Anthropic's models, in every folder. Conversations open on "
              "DA Private Coder stop at their next request: start a new one.")
    return 0


# ---------------------------------------------------------------------- a Tinfoil plan

def _plan(args) -> int:
    """A Tinfoil Pro or Ultra plan's sign-in, which Tinfoil's own proxy holds (tinfoil_helper.py), and whether the
    window runs that proxy now."""
    from . import gate
    from . import tinfoil_helper as helper
    try:
        if args.action == "sign-in":
            if helper.found() is None:
                print(f"Downloading Tinfoil's proxy {helper.VERSION} from GitHub (about 33 MB)...", flush=True)
                helper.install()
            print("Sign in, in your browser, and choose your Pro or Ultra plan (Ctrl+C stops)...", flush=True)
            helper.login()
        elif args.action == "sign-out":
            helper.logout()
    except helper.HelperError as e:
        raise CliError(str(e)) from None
    pays, error = helper.sign_in_status()
    if error:
        raise CliError(error)
    print({helper.PLAN: "Signed in to your Tinfoil plan.", helper.CREDITS: "Signed in, but it pays with API credits, not "
           "your plan, so DA Private Coder doesn't use it: sign out, then in again, and choose your plan."}
          .get(pays, "Not signed in to a Tinfoil plan."))
    now = helper.shared() if gate.window_open() else {"run": helper.OFF, "port": 0, "why": ""}
    print({helper.RUNNING: f"Tinfoil's proxy is running on http://127.0.0.1:{now['port']}.",
           helper.STARTING: "Tinfoil's proxy is starting.",
           helper.STOPPING: "Tinfoil's proxy is stopping.",
           helper.FAILED: f"Tinfoil's proxy isn't running: {now['why'] or 'it ended'}. DA Private Coder keeps trying to start it."}
          .get(now["run"], "Tinfoil's proxy is stopped: start it in DA Private Coder's window (Tinfoil proxy)."))
    return 0 if pays == helper.PLAN or args.action != "sign-in" else 1


# ---------------------------------------------------------------------- looking

def _check_telemetry(args) -> int:
    """What, if anything, this copy can see now that could send telemetry (no_telemetry.problems): nothing, once the
    package has sealed its environment, unless telemetry code got in before it (then it wouldn't have started)."""
    from . import no_telemetry
    found = no_telemetry.problems()
    if found:
        print("DA Private Coder could send telemetry:", *(f"  {p}" for p in found), sep="\n")
        return 1
    print("DA Private Coder found nothing that would send telemetry: no switch for it is set, every off switch is "
          "(for it and the programs it runs), no known telemetry code is loaded. This checks only this copy of the "
          "app as it runs.")
    return 0


def _limits_said(limits: config.Limits) -> str:
    said = [f"{n} {what}" for n, what in ((limits.at_once, "at once"), (limits.a_minute, "a minute")) if n]
    return f"requests {', '.join(said)} at most" if said else "no limit on requests"


def _status(args) -> int:
    from . import creds, editor, launcher
    cfg = config.load()
    print(f"DA Private Coder {__version__}\nSettings: {cfg.path}\nNanoGPT: {shown(cfg.base_url)}")
    searches = {"zero-retention": "Linkup (keeps nothing)", "tinfoil": "Tinfoil (encrypted to its search server, keeps nothing)",
                "best": "Perplexity and Kagi (not zero retention)",
                "off": "off"}
    for p in cfg.profiles.values():
        kind = {"private": "private", "tee": "TEE, not end-to-end encrypted"}.get(
            p.kind, f"standard, not private, on {config.PROVIDERS[p.provider]}")
        service = providers.service_at(cfg.provider_url(p))
        if service == "tinfoil":
            kind = "private, end-to-end encrypted to Tinfoil" + (", on your Tinfoil plan" if providers.get(p.provider).signs_in
                                                                 else ", straight to it") + " (preliminary)"
        elif service == "chutes":
            kind = ("TEE, end-to-end encrypted to attested Chutes instances, partial privacy (preliminary)"
                    if p.kind == "tee" else "standard on Chutes: its -TEE models end-to-end encrypted, the others not private")
        print(f"  [{p.name}] {kind}: {p.model} (opus {p.opus_model}, quick {p.fast_model}); "
              f"vision {p.vision_model or 'none'}; reasoning {p.reasoning} (auto mode's checks {p.check_effort}); "
              f"web search {searches[p.web_search]}; {_limits_said(p.limits)}")
    try:
        print(f"Claude Code: {launcher.find_claude(cfg.claude)}")
    except launcher.LaunchError as e:
        print(f"Claude Code: {e}")
    try:
        key = creds.get_key("nanogpt", cfg.base_url)
        print("NanoGPT key: stored in your keyring" if key else "NanoGPT key: none (daprivatecoder key set)")
    except creds.KeyringUnavailable as e:
        print(f"NanoGPT key: {e}")
    for name, path in editor.editors():
        value = editor.current(path)
        print(f"Editor, {name}: {_wrapper_state(value)}")
    print(f"Request log: {state_dir() / 'requests.log'}")
    return 0


def _check(args) -> int:
    import asyncio

    from .llm import capabilities
    from .llm.client import is_tee
    from .llm.private_mode import Enclave, list_private_models, offered, offers_private_mode, relay_url
    cfg = config.load()
    profile = cfg.profile(args.profile)
    service = providers.service_at(cfg.provider_url(profile))
    if profile.kind != "standard" and not service and not offers_private_mode(cfg.base_url):
        raise CliError(f"{shown(cfg.base_url)} isn't NanoGPT, so it has no Private Mode or TEE models.")

    def line(m: str, c: dict, markup: float = 1.0) -> str:
        price = c.get("pricing")
        cost = (" ${:.2f} / ${:.2f} / ${:.2f}".format(*(price[k] * markup for k in ("input", "cache_read", "output")))
                if price else "")
        ctx = f" {c['context'] // 1000}k context" if c.get("context") else ""
        return f"  {m}{cost}{ctx}{', sees images' if c.get('vision') else ''}{', no tool calls' if c and not c.get('tools') else ''}"

    async def private() -> int:
        ids = await list_private_models(cfg.base_url)
        try:
            caps = await capabilities.fetch_nanogpt(cfg.base_url)
        except Exception:  # noqa: BLE001 - shown without what it can do
            caps = {}
        print("NanoGPT Private Mode models now (prices per million tokens, input / cached input / output):")
        for m in ids:
            print(line(m, capabilities.lookup(caps, m) or {}, capabilities.PRIVATE_MARKUP))
        bad = [m for m in (*profile.models, profile.vision_model) if m and offered(m, ids) is False]
        for m in bad:
            print(f"Profile [{profile.name}] uses {m}, which NanoGPT no longer offers: change it in {cfg.path}")
        print("Attesting the enclave...")
        from .proxy import attesting_within             # given a limit in all, as a session's is
        att = (await Enclave(relay_url(cfg.base_url), verifier=attesting_within()).current()).attestation
        print(f"Verified: {att.summary}\n  key fingerprint (sha256) {att.hpke_key_sha256}")
        return 1 if bad else 0

    async def tee() -> int:
        from . import creds
        from .llm.tee import ATTEMPT_SECONDS, TIMEOUT_SECONDS
        from .proxy import attest_tee, attested_as, what_attested
        TEE_SECONDS = ATTEMPT_SECONDS + TIMEOUT_SECONDS
        caps = await capabilities.fetch_nanogpt(cfg.base_url)
        print("NanoGPT TEE models now (prices per million tokens, input / cached input / output). Not end-to-end "
              "encrypted: NanoGPT's gateway reads what is sent to them.")
        for m in sorted(m for m in caps if is_tee(m)):
            print(line(m, caps[m]))
        key = creds.get_key("nanogpt", cfg.base_url)
        if not key:
            raise CliError("NanoGPT shows a TEE model's attestation only with your API key: daprivatecoder key set")
        failed = 0
        for m in dict.fromkeys(x for x in (*profile.models, profile.vision_model) if is_tee(x)):
            print(f"Attesting {m}...")
            try:
                # given a limit in all, as a session's is (proxy.Proxy._attest_tee): its thread is left to end then
                att = await asyncio.wait_for(asyncio.to_thread(attest_tee, cfg.base_url, key, m), TEE_SECONDS)
            except TimeoutError:
                print(f"  NOT verified: the attestation wasn't done within {TEE_SECONDS / 60:g} minutes, and was given up")
                failed += 1
                continue
            except Exception as e:  # noqa: BLE001 - said as it is
                print(f"  NOT verified: {e}")
                failed += 1
                continue
            # what was attested, and what that leaves to someone's word (RedPill's gateway isn't the machine
            # that runs the model), then what was found
            print(f"  {attested_as(att)}. {what_attested(att)}".rstrip() + f"\n  {att.get('summary')}")
        return 1 if failed else 0

    async def standard() -> int:
        url = cfg.provider_url(profile)
        caps = await capabilities.fetch(profile.provider, url)
        if caps is None:
            print(f"{shown(url)} lists nothing of what its models can do or cost.")
            return 0
        print(f"{config.PROVIDERS[profile.provider]}: the profile's models (prices per million tokens, input / cached "
              "input / output). Not private: they're sent in the clear.")
        missing = [m for m in (*profile.models, profile.vision_model) if m and capabilities.lookup(caps, m) is None]
        for m in dict.fromkeys(x for x in (*profile.models, profile.vision_model) if x):
            print(line(m, capabilities.lookup(caps, m) or {}) + ("  (not offered now)" if m in missing else ""))
        return 1 if missing else 0
    async def tinfoil() -> int:
        # Tinfoil direct (preliminary): its keyless list, then its router attested from its own V3 document, checked here
        from .llm.tinfoil_direct import TinfoilState, listing_capabilities
        if providers.get(profile.provider).signs_in:
            from .llm.tinfoil_plan import plan_state
            from .tinfoil_helper import Shared
            state = plan_state(Shared())
        else:
            state = TinfoilState(cfg.provider_url(profile))
        caps = capabilities.from_listing(listing_capabilities(await state.listing.fetch()))
        print("Tinfoil's models now, every one end-to-end encrypted (preliminary; prices per million tokens, input / "
              "cached input / output):")
        for m in sorted(caps):
            print(line(m, caps[m]))
        missing = [m for m in (*profile.models, profile.vision_model) if m and m not in caps]
        for m in dict.fromkeys(missing):
            print(f"Profile [{profile.name}] uses {m}, which Tinfoil doesn't list now: change it in {cfg.path}")
        print("Attesting Tinfoil's router...")
        att = (await state.enclave.current()).attestation
        print(f"Verified: {att.summary}\n  key fingerprint (sha256) {att.hpke_key_sha256}")
        return 1 if missing else 0

    async def chutes() -> int:
        # Chutes (preliminary): its keyless list, then what its -TEE models' instances show without the key
        from .llm.chutes_client import ChutesE2EEClient, list_chutes_models
        from .llm.chutes_client import listing_capabilities as chutes_capabilities
        from .llm.privacy import CHUTES_BASE_URL, chutes_tee
        from .proxy import attested_as, what_attested
        caps = capabilities.from_listing(chutes_capabilities(await list_chutes_models()))
        print("Chutes' models now (prices per million tokens, input / cached input / output). Its -TEE models are end-"
              "to-end encrypted to an attested instance (partial privacy); the others go in the clear.")
        for m in sorted(caps):
            print(line(m, caps[m]) + ("  (end-to-end encrypted)" if chutes_tee(m, CHUTES_BASE_URL) else ""))
        failed = 0
        client = ChutesE2EEClient(CHUTES_BASE_URL, None)
        try:
            for m in dict.fromkeys(x for x in (*profile.models, profile.vision_model) if x and chutes_tee(x, CHUTES_BASE_URL)):
                print(f"Checking {m}'s instances (Chutes' public evidence, no key)...")
                try:
                    att = (await asyncio.to_thread(client.attest_public, m)).to_dict()
                except Exception as e:  # noqa: BLE001 - said as it is
                    print(f"  NOT verified: {e}")
                    failed += 1
                    continue
                att["service"] = "chutes"
                print(f"  {attested_as(att)}. {what_attested(att)}".rstrip() + f"\n  {att.get('summary')}")
        finally:
            client.close()
        return 1 if failed else 0
    run = {"tinfoil": tinfoil, "chutes": chutes}.get(service) or {"private": private, "tee": tee}.get(profile.kind, standard)
    from . import leaving
    return leaving.run(run())


def _log(args) -> int:
    from . import usagelog
    from .manager import _reply_checks, _reply_of, _sent
    path = state_dir() / "requests.log"
    everything = usagelog.read(path)
    checks = _reply_checks(everything)                 # what each TEE reply's check found
    records = [r for r in everything if r.get("kind") in ("request", "vision", "search")]
    if not records:
        print(f"Nothing logged yet ({path}).")
        return 0
    shown = records[-args.n:]
    total = 0.0
    for r in shown:
        if r.get("kind") == "search":
            cost = r.get("cost")
            total += cost or 0
            what = f"web search, {r.get('provider', '')}" if r.get("provider") else "web search"
            extra = f" {r['error']}" if r.get("error") else f" {r['reason']}" if r.get("reason") else ""
            how = {"": "unsent", "tinfoil-search": "sealed"}.get(_sent(r), "clear ")
            print(f"{r.get('t', '')[:19]} {r.get('session', '')} {how} {str(r.get('status', '')):>3} {what:<30} "
                  f"{str(r.get('results', '')) + ' results' if 'results' in r else '':<36} "
                  f"{f'${cost:.4f}' + ('~' if r.get('cost_estimated') else '') if cost is not None else '':>9} "
                  f"{r.get('seconds', '')}s{extra}")
            continue
        u = r.get("usage") or {}
        cost = u.get("cost")
        total += cost or 0
        tokens = f"{u.get('input', 0) + u.get('cache_read', 0):>7} in ({u.get('cache_read', 0)} cached) {u.get('output', 0):>6} out" \
            if u else " " * 20
        price = (f"${cost:.4f}{'~' if u.get('cost_estimated') else ''}" if cost is not None else "")
        # by its tier, as the window says it (manager._sent): a request refused here never left this computer
        how = {"sealed": "sealed", "tee": "TEE   ", "clear": "clear "}.get(_sent(r), "unsent")
        what = r.get("model", "") + (" (vision)" if r.get("kind") == "vision" else "")
        found = _reply_of(r, checks)
        reply, up = found.get("reply"), found.get("reply_upstream") or {}
        named = f" · run by {up.get('label') or up.get('name')}" if up.get("name") and reply in ("verified", "signed") else ""
        if found.get("reply_receipt") is False and reply in ("verified", "signed"):
            named += " (no receipt read)"          # checked against the attested signing key alone (sentChip's tooltip)
        extra = (f" {r['error']}" if r.get("error") else "") + (
            f" reply {'⚠ ' if reply in ('failed', 'unchecked') else ''}{reply}{named}" if reply else "")
        if _sent(r) == "tee" and not reply:
            extra += " ⚠ not shown to reach the attested enclave"       # no reply's record shows it got there
        print(f"{r.get('t', '')[:19]} {r.get('session', '')} {how} {r.get('status', ''):>3} {what:<30} {tokens} "
              f"{price:>9} {r.get('seconds', '')}s{extra}")
    print(f"{len(shown)} requests, ${total:.4f} (~: estimated from NanoGPT's listed prices)")
    return 0


def _search_server(args) -> int:
    from . import gate, leaving, search
    from .usagelog import UsageLog
    cfg = config.load(Path(args.config) if args.config else None)
    profile = cfg.profile(args.profile)
    log = UsageLog(state_dir() / "requests.log", secrets.token_hex(4))
    editors = [(name, Path(path)) for name, path in args.editor]
    # only while the session may send, as its proxy asks before every request (gate.py): DA Private Coder open, and
    # the editor that started the session (if one did) still running it, in its folder
    # what the session was started with, not what the settings say by now (launcher.mcp_config)
    server = search.SearchServer(args.search or profile.web_search, cfg.base_url, log=log,
                                 gate=gate.Gate(profile.name, editors, args.folder or os.getcwd()).why)
    leaving.run(search.serve_stdio(server))
    return 0


# ---------------------------------------------------------------------- the proxy

def _serve(args) -> int:
    import json
    import socket
    import time

    from . import gate, launcher, proxy
    from .usagelog import UsageLog
    if args.parent:
        launcher.die_with_parent(args.parent)
    cfg = config.load(Path(args.config) if args.config else None)
    profile = cfg.profile(args.profile)
    token = os.environ.pop("DAPRIVATECODER_TOKEN", "")
    if args.fd is not None:
        if not token:
            raise CliError("serve --fd needs its token in DAPRIVATECODER_TOKEN.")
        sock = socket.socket(fileno=args.fd)
    else:
        sock = proxy.listen(args.port)
        token = token or secrets.token_urlsafe(32)
    sock.setblocking(False)
    log = UsageLog(state_dir() / "requests.log", secrets.token_hex(4))
    editors = [(name, Path(path)) for name, path in args.editor]
    # its models by what each is for (default, Opus, quick), as the window's Running now reads them: each once
    # (profile.models), a profile whose Opus is its default had its quick model shown as "Opus" (until Dec 2026)
    log.write("session", profile=profile.name, profile_kind=profile.kind, private=profile.private,
              models=[profile.model, profile.opus_model, profile.fast_model],
              vision=profile.vision_model, provider=profile.provider, service=providers.service_at(cfg.provider_url(profile)),
              base_url=shown(cfg.provider_url(profile)), pid=os.getpid(),
              folder=os.getcwd(), editor=", ".join(name for name, _ in editors),
              **({"began_on": args.began_on} if args.began_on else {}))
    # only while DA Private Coder is open, and the editor that started it (if one did) still runs its profile
    allowed = gate.Gate(profile.name, editors)
    p = proxy.Proxy(profile, cfg.base_url, token, log=log, provider_url=cfg.provider_url(profile),
                    gate=allowed.why, reply_gate=allowed.why_replying,
                    # whether to name the provider behind each TEE reply, as the settings file says now
                    name_upstreams=lambda: config.names_upstreams(cfg.path),
                    # how many requests go at once and in a minute, as it says now
                    limits=lambda: config.limits_of(profile, cfg.path))

    def ready(port: int) -> None:
        if args.fd is None:
            print(f"DA Private Coder's proxy for [{profile.name}] is on http://127.0.0.1:{port}\n"
                  f"  ANTHROPIC_BASE_URL=http://127.0.0.1:{port}\n  ANTHROPIC_AUTH_TOKEN={token}", flush=True)
    # the session's --settings file goes with it (its token is of no use to anyone then): uvicorn hands a
    # SIGTERM back to the handler it found once it has shut down, which is this
    import signal
    settings, about = launcher.settings_file(os.getpid()), launcher.session_file(os.getpid())
    activity = None
    if args.fd is not None:
        # what the window's Sessions says of it: what it runs, where, started by what
        config.made(about.parent)
        session = {
            "session": log.session, "profile": profile.name, "kind": profile.kind, "folder": os.getcwd(),
            "editors": [[name, str(path)] for name, path in editors], "started": time.time(),
            "provider": profile.provider, "service": p.service,
            "models": [profile.model, profile.opus_model, profile.fast_model], "began_on": args.began_on}
        config.write_private(about, json.dumps(session))
        if p.spec.signs_in:
            activity = launcher.Activity(about, session)
            p.line.on_activity = activity.told

    def gone() -> None:
        settings.unlink(missing_ok=True)
        about.unlink(missing_ok=True)
        if activity is not None:
            activity.end()                  # which may be writing it just now

    def ended(signum, _frame) -> None:
        gone()
        signal.signal(signum, signal.SIG_DFL)
        os.kill(os.getpid(), signum)
    signal.signal(signal.SIGTERM, ended)

    async def serving() -> None:
        try:
            await proxy.serve(p, sock, ready=ready, parent=args.parent)
        finally:
            gone()                      # at once: the window lists the session as long as its file is there
    from . import leaving
    try:
        # its workers aren't waited for as it ends (leaving.run): asyncio.run gave them 300 s, and Python then waited
        # for each for good, and the session's files went only after that (until Nov 2026)
        leaving.run(serving())
    finally:
        gone()
    return 0


def _count(text: str) -> int:
    """-n: how many, at least one (0 showed every request, and -3 all but the first three, until Nov 2026)."""
    try:
        n = int(text)
    except ValueError:
        n = 0
    if n < 1:
        raise argparse.ArgumentTypeError(f"a number of requests, 1 or more (not {text!r})")
    return n


def _port(text: str) -> int:
    """--port: one a socket can have (99999 was a traceback, until Nov 2026)."""
    try:
        n = int(text)
    except ValueError:
        n = -1
    if not 0 <= n <= 65535:
        raise argparse.ArgumentTypeError(f"a port from 0 to 65535 (not {text!r})")
    return n


def _parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="daprivatecoder", description="Claude Code on NanoGPT's end-to-end encrypted "
                                 "private models. Start it with: claude-private")
    ap.add_argument("--version", action="version", version=f"DA Private Coder {__version__}")
    sub = ap.add_subparsers(dest="command", required=True)
    sub.add_parser("claude", help="start Claude Code on a profile: daprivatecoder claude [--profile NAME] [its arguments]")
    k = sub.add_parser("key", help="an API key, in your keyring: NanoGPT's, or a standard profile's provider's")
    k.add_argument("action", choices=("set", "clear", "status"))
    k.add_argument("--provider", choices=tuple(p.id for p in providers.PROVIDERS.values() if not p.signs_in), default="nanogpt",
                   help="whose key (default nanogpt; custom: the standard profile's own endpoint)")
    k.add_argument("--from-vibe-manager", action="store_true", help="set: copy the key DA Vibe Manager stored")
    k.set_defaults(func=_key)
    t = sub.add_parser("tinfoil-plan", help="sign in to a Tinfoil Pro or Ultra plan, for private sessions on it")
    t.add_argument("action", choices=("sign-in", "sign-out", "status"))
    t.set_defaults(func=_plan)
    e = sub.add_parser("editor", help="the switch for Claude Code in VSCodium and VS Code")
    e.add_argument("action", choices=("on", "off", "status", "folder"))
    e.add_argument("which", nargs="?", help="on, off, status: only this editor (vscodium or code); folder: the folder")
    e.add_argument("profile", nargs="?", help="folder: how it runs (private; tee, standard: not end-to-end encrypted; "
                   "usual: Claude as usual)")
    e.add_argument("--profile", dest="other", help="on: how every folder not chosen runs (private, tee, standard, "
                   "or usual: the default)")
    e.add_argument("--only", action=argparse.BooleanOptionalAction, help="folder: this folder only, or (--no-only) the "
                   "folders inside it too, as a new one is unless you say")
    e.set_defaults(func=_editor)
    sub.add_parser("status", help="what is set up here").set_defaults(func=_status)
    sub.add_parser("check-telemetry", help="whether anything here could send telemetry (it says what, if so)") \
        .set_defaults(func=_check_telemetry)
    c = sub.add_parser("check", help="attest the profile's enclaves, and list its models and their prices")
    c.add_argument("--profile", default=PRIVATE)
    c.set_defaults(func=_check)
    lg = sub.add_parser("log", help="what each session asked of which model, and what it cost")
    lg.add_argument("-n", type=_count, default=30, help="how many requests (default 30)")
    lg.set_defaults(func=_log)
    s = sub.add_parser("serve", help="the proxy itself (claude-private starts one for each session)")
    s.add_argument("--profile", default=PRIVATE)
    s.add_argument("--port", type=_port, default=0, help="on its own: the port on 127.0.0.1 (default: any free one)")
    s.add_argument("--fd", type=int, help=argparse.SUPPRESS)
    s.add_argument("--parent", type=int, help=argparse.SUPPRESS)
    s.add_argument("--config", help=argparse.SUPPRESS)
    # the editor whose switch started the session (its name and settings file): it stops once that's off
    s.add_argument("--editor", nargs=2, action="append", default=[], help=argparse.SUPPRESS)
    # the Claude model a conversation taken up again began on, in Claude Code as usual (launcher.began_elsewhere)
    s.add_argument("--began-on", default="", help=argparse.SUPPRESS)
    s.set_defaults(func=_serve)
    w = sub.add_parser("search-server", help="the web search tool for Claude Code (claude-private adds it)")
    w.add_argument("--profile", default=PRIVATE)
    w.add_argument("--search", choices=config.WEB_SEARCH, help="what it searches with (default: the profile's web search)")
    w.add_argument("--config", help=argparse.SUPPRESS)
    # as the session's proxy has them: the editor whose switch started the session, and its folder (gate.py)
    w.add_argument("--editor", nargs=2, action="append", default=[], help=argparse.SUPPRESS)
    w.add_argument("--folder", help=argparse.SUPPRESS)
    w.set_defaults(func=_search_server)
    return ap


def main(argv: list[str] | None = None) -> int:
    no_core_dumps()                                      # first: the window, every command, the proxy, the search server
    argv = sys.argv[1:] if argv is None else argv
    if not argv or argv[0] in WINDOW_OPTIONS:
        from . import app
        app.main(argv)
        return 0
    if argv[:1] == ["claude-private"]:
        return _launch("claude-private", PRIVATE, argv[1:])
    if argv[:1] == ["claude"]:
        return _claude(argv[1:])
    args = _parser().parse_args(argv)
    from . import creds, editor, folders, leaving
    try:
        # a command typed in a terminal, and a session's proxy and web search: the user's own doing, so a locked
        # keyring is asked for its password (creds.users_own), once
        with creds.users_own():
            code = args.func(args) or 0
    # the folders' file that can't be read, and a port taken (serve), were tracebacks (until Nov 2026)
    except (ConfigError, CliError, creds.KeyringUnavailable, editor.EditorError, folders.FoldersError, OSError) as e:
        code = _fail("daprivatecoder", e)
    except KeyboardInterrupt:
        code = 130
    # done: whatever its workers still wait on (an attestation given up, a keyring), the command ends here
    leaving.leave(code)
    return code
