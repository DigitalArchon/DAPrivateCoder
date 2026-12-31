"""The window's own script (web/app.js), where it decides something on its own: its pure functions run
here in node, as the browser runs them (DA Vibe Manager's tests/test_web.py does the same with its own).
Skipped where there is no node."""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

APP_JS = Path(__file__).resolve().parents[1] / "src" / "daprivatecoder" / "web" / "app.js"
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="no node here to run the window's script")


def script(*names: str) -> str:
    """The constants and functions named, as app.js has them."""
    text = APP_JS.read_text(encoding="utf-8")
    parts = []
    for name in names:
        if m := re.search(rf"^const {name} = .*;$", text, re.M):
            parts.append(m.group(0))
            continue
        # one written over several lines: an object or array closed on a line of its own
        if m := re.search(rf"^const {name} = [{{\[]$.*?^[}}\]];$", text, re.M | re.S):
            parts.append(m.group(0))
            continue
        m = re.search(rf"^(?:async )?function {name}\(.*?^}}$", text, re.M | re.S)
        assert m, f"{name} isn't in app.js"
        parts.append(m.group(0))
    return "\n".join(parts)


def run(code: str, cases: list):
    """`test` (which `code` defines) of each case, as node gives it."""
    js = code + f"\nconst CASES = {json.dumps(cases)};\nconsole.log(JSON.stringify(CASES.map(test)));"
    done = subprocess.run([NODE, "-e", js], capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def test_a_tee_attestation_is_named_by_what_was_attested():
    """Enclave checks' chip, and the toast after Check: "TEE gateway attested" for RedPill's gateway, as the window's
    server names it (proxy.attested_as); one logged before Nov 11 2026 says only how far it went."""
    code = script("attestedAs") + "\nconst test = (t) => attestedAs(t);"
    assert run(code, [{"attested_as": "TEE gateway attested, only in part", "level": "partial"},
                      {"level": "full"}, {"level": "partial"}]) == [
        "TEE gateway attested, only in part", "TEE attested", "TEE attested, only in part"]


def sent_chip() -> str:
    """How a request left this computer, as Usage and Running now mark it (sentChip): [colour, words, tooltip]."""
    return script("TEE_CLEAR", "REPLY", "TEE_UNPROVEN", "SENT", "chutesTip", "replyTip", "sentChip") + \
        "\nconst test = (r) => sentChip(r);"


def test_a_tee_replys_mark_says_what_is_the_gateways_word_and_that_it_passed_in_the_clear():
    """SealedLore's marks (Nov 11 2026): for a model RedPill serves, the attested enclave is its gateway, and the
    machine that ran the model is the gateway's word; every mark short of end-to-end encryption says the text
    passed NanoGPT in the clear. "Verified" read as though the model itself had been checked."""
    cases = [{"sent": "tee", "reply": "verified"}, {"sent": "tee", "reply": "signed"},
             {"sent": "tee", "reply": "unchecked",
              "reply_detail": "the reply came with no receipt to say the model's enclave answered"},
             {"sent": "tee", "reply": "failed"}, {"sent": "tee", "reply": "checking"}]
    verified, signed, unchecked, failed, checking = run(sent_chip(), cases)
    assert verified[:2] == ["tee", "TEE, reply verified"]
    assert "that enclave is RedPill's gateway" in verified[2] and "which is the gateway's word, not checked" in verified[2]
    assert signed[1] == "TEE, reply signed" and "the machine running the model is the gateway's word" in signed[2]
    assert unchecked[:2] == ["warn", "TEE ⚠ reply not verified"] and "as Chutes doesn't" in unchecked[2]
    assert "a model may be served elsewhere when its provider is busy" in unchecked[2]
    assert unchecked[2].endswith("(the reply came with no receipt to say the model's enclave answered)")
    for tip in (verified[2], signed[2], unchecked[2], checking[2]):
        assert "passed NanoGPT's servers in the clear: a private model is end-to-end encrypted instead" in tip
    assert failed[0] == "bad" and "its receipt doesn't hold" in failed[2] and "attested again" in failed[2]


def test_a_tee_requests_mark_follows_its_reply():
    """A request was marked "TEE" (to an enclave) and Running now said it went "to a verified enclave", whatever its
    reply's check showed. NanoGPT routes each request: only a reply whose record the attested key signed shows the
    attested enclave received it (SealedLore's, Nov 11 2026), and one with no reply to check is said not to be shown."""
    requests = [{"sent": "tee"}, {"sent": "tee", "reply": ""}, {"sent": "clear"}, {"sent": "sealed"}]
    none, empty, clear, sealed = run(sent_chip(), requests)
    for chip in (none, empty):
        assert chip[:2] == ["warn", "TEE ⚠ not shown to reach the enclave"]
        assert chip[2].startswith("Not shown to reach the attested enclave: sent to the TEE model while its attestation held")
        assert "in the clear" in chip[2]
    assert clear[:2] == ["warn", "clear"] and sealed[:2] == ["private", "sealed"]

    went = script("whereItWent") + "\nconst test = (last) => whereItWent(last);"
    lasts = [{"sent": "tee", "reply": "verified"}, {"sent": "tee", "reply": "signed", "attested": "gateway"},
             {"sent": "tee", "reply": "verified", "attested": "gateway"}, {"sent": "tee", "reply": "checking"},
             {"sent": "tee", "reply": "unchecked"}, {"sent": "tee", "reply": "failed"}, {"sent": "tee"},
             # a model Chutes serves, whose instances sign no replies: verified, its reply was the gateway's (live,
             # TEE/deepseek-v3.2, Nov 11 2026)
             {"sent": "tee", "reply": "verified", "attested": "instances"},
             {"sent": "tee", "reply": "unchecked", "attested": "instances"}]
    said = run(went, lasts)
    assert said[0] == "received by the attested TEE, through NanoGPT (which can read it)"
    assert said[1] == said[2] == said[7] == "received by the attested TEE gateway, through NanoGPT (which can read it)"
    assert "received" not in said[3] and said[3].endswith("its reply is being checked")
    assert set(said[4:7] + said[8:]) == {"⚠ not shown to reach the attested enclave; sent through NanoGPT (which can read it)"}


def test_a_tee_reply_says_who_ran_its_model_beside_its_mark_when_settings_ask():
    """Enclave checks' switch (SealedLore's, Nov 11 2026): the provider RedPill's record names goes beside a mark whose
    receipt the name rests on, "TEE, reply verified · run by Phala", and what that means in its tooltip; never beside
    a failed check, and a lookup that named nobody says why in the tooltip alone."""
    phala = {"name": "phala-244", "label": "Phala", "words": "Run by Phala: RedPill's record of its gateway's session …"}
    nobody = {"name": "", "label": "", "words": "The provider that ran it wasn't named: api.redpill.ai answered HTTP 503."}
    cases = [{"sent": "tee", "reply": "verified", "reply_upstream": phala},
             {"sent": "tee", "reply": "signed", "reply_upstream": {**phala, "label": "Tinfoil"}},
             {"sent": "tee", "reply": "failed", "reply_upstream": phala},
             {"sent": "tee", "reply": "verified", "reply_upstream": nobody}, {"sent": "tee", "reply": "verified"}]
    verified, signed, failed, unnamed, plain = run(sent_chip(), cases)
    assert verified[1] == "TEE, reply verified · run by Phala" and verified[2].endswith("\n\n" + phala["words"])
    assert signed[1] == "TEE, reply signed · run by Tinfoil"
    assert failed[1] == "TEE ⚠ reply check failed" and phala["words"] not in failed[2]
    assert unnamed[1] == "TEE, reply verified" and unnamed[2].endswith("\n\n" + nobody["words"])
    assert plain[1] == "TEE, reply verified" and "\n\n" not in plain[2]


def test_a_tee_marks_tooltip_says_whether_a_receipt_was_read():
    """A model attested itself is verified by its own key's signature, with a receipt or without, yet the tooltip
    said "the gateway's signed receipt, read too" either way (DA Toolkit's review, Nov 2026; DA Vibe Manager's
    teeTip). The check says which (proxy.py's tee_reply "receipt", the row's reply_receipt), and a line logged
    before says that wasn't kept."""
    read, unread, old, signed_unread, unchecked = run(sent_chip(), [
        {"sent": "tee", "reply": "verified", "reply_receipt": True}, {"sent": "tee", "reply": "verified", "reply_receipt": False},
        {"sent": "tee", "reply": "verified"}, {"sent": "tee", "reply": "signed", "reply_receipt": False},
        {"sent": "tee", "reply": "unchecked", "reply_receipt": False}])
    assert "the gateway's signed receipt, read too" in read[2] and "wasn't kept" not in read[2]
    assert read[1] == unread[1] == old[1] == "TEE, reply verified"     # which replies count as verified doesn't change
    assert "receipt, read too" not in unread[2] and "No receipt was read" in unread[2]
    assert "exact text that came back" in unread[2] and "nothing here says the machine running the model was verified" in unread[2]
    assert "wasn't kept with it" in old[2]
    assert "No receipt was read" in signed_unread[2] and "can't be compared" in signed_unread[2]
    assert "No receipt" not in unchecked[2]
    for tip in (unread[2], old[2], signed_unread[2]):
        assert "passed NanoGPT's servers in the clear" in tip


def test_naming_a_tee_replys_provider_is_a_switch_with_its_note_beside_it():
    """The author, Nov 11 2026: "Port it, off by default, include the warning to the user about what it does". The
    note is the settings file's (config.TEE_UPSTREAMS_NOTE), sent with the window's state."""
    text = APP_JS.read_text(encoding="utf-8")
    switch = text[text.index("Name the provider behind each TEE reply (config.py"):]
    switch = switch[:switch.index(");\n}")]
    assert 'checked: Boolean(st.config.tee_name_upstreams)' in switch and 'act("POST", "/api/tee-names"' in switch
    assert '"Name the provider behind each TEE reply"' in switch and "st.tee_upstreams_note" in switch


def test_a_checkbox_keeps_its_size_whatever_the_systems_theme_draws():
    """Seen in the lab on Fedora 44's WebKitGTK (Nov 11 2026): the general input style (padding, a border) and the
    flex row of its label squeezed Enclave checks' "Name the provider behind each TEE reply" to a dot, so whether it
    was on couldn't be seen. Radio buttons had a size of their own; checkboxes have it too now."""
    css = (APP_JS.parent / "style.css").read_text(encoding="utf-8")
    rule = re.search(r"^([^{}\n]*input\[type=checkbox\][^{}\n]*)\{([^}]*)\}", css, re.M)
    assert rule, "no rule sizes a checkbox"
    for wanted in ("width: 15px", "height: 15px", "flex: none"):
        assert wanted in rule.group(2), wanted


def test_the_key_fields_ask_for_the_key_in_plain_words():
    """Each key field's placeholder, the words keyControls puts after "Paste your" (another provider's read "Paste your
    your provider's API key", seen on the lab VMs, Nov 14 2026)."""
    text = APP_JS.read_text(encoding="utf-8")
    assert 'keyControls("nanogpt", k, "nanogpt", "NanoGPT",' in text
    assert "keyControls(`provider:${tab}:${p.provider}`, pk, p.provider, keyName(p.provider)," in text
    code = script("PROVIDERS", "providerSaid", "keyName", "keyControls") + """
const h = (tag, attrs, ...children) => ({ tag, attrs, children });
const S = { drafts: {}, replacing: "" };
const test = (provider) => keyControls("x", { stored: false }, provider, keyName(provider), "").controls[0].attrs.placeholder;"""
    assert run(code, ["nanogpt", "openrouter", "custom"]) == [
        "Paste your NanoGPT API key", "Paste your OpenRouter API key", "Paste your provider's API key"]


def test_a_private_session_offers_nanogpt_or_tinfoil_and_a_tee_one_nanogpt_or_chutes_each_marked_as_it_is():
    """Tinfoil direct and Chutes (preliminary): the Provider list of a kind holds the providers that serve it, and a
    session's mark says what its service makes it: end-to-end encrypted to Tinfoil, or to Chutes with partial
    privacy, never "TEE: not end-to-end encrypted" for Chutes."""
    code = script("PROVIDERS", "KINDS", "providersFor", "serviceOf", "SEALED_KINDS", "kindOn") + """
const test = ([kind, service]) => [providersFor(kind), kindOn({ services: { [kind]: service } }, kind).chip[1]];"""
    assert run(code, [["private", "tinfoil"], ["tee", "chutes"], ["tee", ""], ["standard", "chutes"]]) == [
        [["nanogpt", "tinfoil", "tinfoil-plan"], "end-to-end encrypted (Tinfoil)"],
        [["nanogpt", "chutes"], "end-to-end encrypted (Chutes, partial)"],
        [["nanogpt", "chutes"], "TEE: not end-to-end encrypted"],
        [["nanogpt", "chutes", "openrouter", "anthropic", "custom", "custom-anthropic"], "not private"]]
    cases = [{"sent": "chutes"}, {"sent": "sealed", "service": "tinfoil"}]
    chutes, tinfoil = run(sent_chip(), cases)
    assert chutes[:2] == ["tee", "sealed (Chutes, partial)"] and "Partial privacy" in chutes[2]
    assert "aegis" in chutes[2] and tinfoil[:2] == ["private", "sealed (Tinfoil)"]


def test_a_sealed_request_and_an_attestation_say_which_suite_they_seal_with():
    """Tinfoil's V3 attestation offers a post-quantum key (ML-KEM-768 with X25519), which the direct path seals to;
    NanoGPT's relay's is X25519 alone. Each sealed request's mark and Running now say which it went with, where its
    log line says (proxy.sealing_of: one logged before Dec 2026 names none, and nothing is said), and the Enclave
    checks' chips say which the key seals with (manager.last_attestation: X25519 for a line that names none)."""
    code = script("POST_QUANTUM", "suiteWords") + "\nconst test = (it) => suiteWords(it);"
    assert run(code, [{"sealing": "mlkem768-x25519"}, {"post_quantum": True}, {"sealing": "x25519"},
                      {"post_quantum": False}, {}]) == ["post-quantum", "post-quantum"] + ["X25519 only"] * 3
    chips = run(script("POST_QUANTUM", "suiteWords") + "\n" + sent_chip(), [
        {"sent": "sealed", "service": "tinfoil", "sealing": "mlkem768-x25519"}, {"sent": "sealed", "sealing": "x25519"},
        {"sent": "sealed"}, {"sent": "clear", "sealing": "x25519"}])
    assert [c[1] for c in chips] == ["sealed · post-quantum (Tinfoil)", "sealed · X25519 only", "sealed", "clear"]
    went = script("POST_QUANTUM", "suiteWords", "whereItWent") + "\nconst test = (last) => whereItWent(last);"
    assert run(went, [{"sent": "sealed", "service": "tinfoil", "sealing": "mlkem768-x25519"},
                      {"sent": "sealed", "sealing": "x25519"}, {"sent": "sealed"}]) == [
        "end-to-end encrypted, straight to Tinfoil's verified router, post-quantum",
        "end-to-end encrypted, to the verified enclave, X25519 only", "end-to-end encrypted, to the verified enclave"]
    # on a plan it isn't "straight to" Tinfoil: Tinfoil's proxy carries it
    assert run(went, [{"sent": "sealed", "service": "tinfoil", "provider": "tinfoil-plan", "sealing": "mlkem768-x25519"}]) == [
        "end-to-end encrypted to Tinfoil's verified router, on your plan, post-quantum"]
    checked = script("tinfoilChecked") + "\nconst test = (ta) => tinfoilChecked(ta);"
    said, older = run(checked, [{"t": "2026-12-21T22:01:02", "expires_at": "2026-12-26T20:19:30Z"},
                                {"t": "2026-12-01T10:00:00"}])
    assert said.startswith("Last checked 2026-12-21 22:01. Document expiry 2026-12-26 20:19 UTC. ")
    assert "Tinfoil's V3 attestation" in said and "checked on this computer" in said and "bundle" not in said
    assert older.startswith("Last checked 2026-12-01 10:00. A session on Tinfoil")


KEY_USE = ("KINDS", "SESSIONS", "searchAccount", "searchKey", "joined", "keyUse")


def test_setup_says_what_each_key_is_used_for_as_the_settings_are():
    """It said web search needs NanoGPT's key with private sessions and their search on Tinfoil, its key in place (until
    Dec 2026). And Tinfoil's key, the same one for its sessions and its search, was "For web search" alone."""
    code = script(*KEY_USE, "nanogptFor") + """
const st = (...kinds) => ({ config: { profiles: Object.fromEntries(SESSIONS.map((k, i) => [k, { provider: kinds[i][0], web_search: kinds[i][1] }])) } });
const test = (kinds) => [keyUse(st(...kinds), "nanogpt"), keyUse(st(...kinds), "tinfoil"), nanogptFor(st(...kinds))];"""
    nano, off = ["nanogpt", "zero-retention"], ["anthropic", "off"]
    assert run(code, [
        [nano, nano, ["nanogpt", "best"]], [["tinfoil", "tinfoil"], nano, off], [["tinfoil-plan", "tinfoil"], off, off],
        [["tinfoil", "tinfoil"], ["chutes", "tinfoil"], ["anthropic", "best"]], [["tinfoil", "off"], nano, ["openrouter", "best"]]]) == [
        ["Private, TEE and Standard sessions and their web search", "", "Needed for Private, TEE and Standard sessions and their web search."],
        ["TEE sessions and their web search", "Private sessions and their web search", "Needed for TEE sessions and their web search."],
        ["", "web search in Private sessions", "Optional: nothing in Settings uses it now."],
        ["web search in Standard sessions", "Private sessions, and web search in Private and TEE sessions",
         "Needed for web search in Standard sessions."],
        ["TEE sessions, and web search in TEE and Standard sessions", "Private sessions",
         "Needed for TEE sessions, and web search in TEE and Standard sessions."]]
    assert run(code, [[["tinfoil-plan", "zero-retention"], ["chutes", "best"], ["anthropic", "best"]]])[0][0] == "web search"


def test_setup_asks_for_its_providers_key_alone():
    code = script("PROVIDERS", "providerSaid", "needsSetup", "setupWhat") + """
const test = (st) => st.what ? setupWhat(st.what) : needsSetup(st);"""
    base = {"config_error": "", "claude": {"path": "/usr/bin/claude"}, "key": {"stored": False}}
    assert run(code, [{**base, "setup_ready": True}, {**base, "setup_ready": False}, base,
                      {**base, "key": {"stored": True}}]) == [False, True, True, False]
    tinfoil, chutes, anthropic, own = run(code, [{"what": w} for w in ("tinfoil", "chutes", "anthropic", "custom")])
    assert "end-to-end encrypted straight to Tinfoil" in tinfoil and "partial privacy" in chutes
    assert "Standard sessions run on Anthropic, not private" in anthropic and "Only if your provider needs a key" in own


def test_setup_stays_where_the_window_opened_it():
    """Choosing a provider in Setup whose key isn't stored yet (Tinfoil) made setup needed again, and the whole
    section moved to the top of the window; choosing NanoGPT put it back near the end. Where it goes is settled as the
    window opens: across the top when it was still needed then, else on the right. Tinfoil's proxy, where it is
    used, stands beside it either way: it is set up there too."""
    code = script("needsSetup", "layout", "render", "FIELDS", "scrollsAt", "scrollsBack", "fieldAt", "fieldBack") + """
const S = { setupFirst: null };
const drawn = [];
const page = { scrollTop: 0, className: "", querySelectorAll: () => [], replaceChildren: (...c) => drawn.push([page.className, c]) };
const $ = () => page;
const h = (tag, attrs, ...children) => ({ [attrs.class]: children.filter(Boolean) });
const applyTheme = () => {}, renderTop = () => {}, renderBar = () => {}, watchProxy = () => {}, proxySection = (st) => st.proxied ? "proxy" : null;
const [setupSection, startSection, sessionsSection, editorSection, modelsSection, verifySection,
  usageSection] = ["setup", "start", "sessions", "editor", "models", "verify", "usage"].map((n) => () => n);
const document = { activeElement: null };
const test = (opened) => {
  S.setupFirst = null; drawn.length = 0;
  for (const st of opened) { S.state = st; render(); }
  return drawn.slice();
};"""
    done = {"config_error": "", "claude": {"path": "/usr/bin/claude"}, "setup_ready": True}
    tinfoil = {**done, "setup_ready": False}       # Setup's provider changed to one with no key stored
    plan = {**done, "proxied": True}
    opened_done, opened_new, on_a_plan, new_on_a_plan = run(
        code, [[done, tinfoil, done], [tinfoil, done, tinfoil], [plan], [tinfoil, plan]])

    def panels(side, *below):
        return [{"left": ["start", "sessions", *below]},
                {"main": ["models", {"lower": [{"mid": ["editor", "usage"]}, {"side": side}]}]}]
    assert opened_done == [["", panels(["setup"], "verify")]] * 3
    assert opened_new == [["setup-first", [{"first": ["setup"]}, *panels(["verify"])]]] * 3
    assert on_a_plan == [["", panels(["proxy", "setup"], "verify")]]
    assert new_on_a_plan[1] == ["setup-first", [{"first": ["setup", "proxy"]}, *panels(["verify"])]]


def test_usages_heading_says_what_today_and_this_month_cost():
    code = script("money", "usageSaid") + "\nconst test = (u) => usageSaid(u);"
    assert run(code, [{"today": 0.1234, "month": 2.5, "requests_today": 3},
                      {"today": None, "month": None, "requests_today": 1}]) == [
        "$0.12 today (3 requests) · $2.50 this month", "$0.00 today (1 request) · $0.00 this month"]


def test_running_now_says_what_a_session_runs_and_its_refused_requests_apart():
    """A request refused here (Claude Code's ask for the Claude model a conversation began on, when it summarised
    itself) was shown as the session's last request, and read as calls to Claude (Nov 2026)."""
    code = script("PROVIDERS", "providerSaid", "shortModel", "sessionRuns", "refusedSaid") + """
const test = ([s, kind]) => [sessionRuns(s, kind), refusedSaid(s)];"""
    refused = {"t": "2026-11-16 21:36:30", "count": 2, "models": ["claude-opus-5-5"]}
    began, other, plain = run(code, [
        [{"provider": "nanogpt", "models": ["z-ai/glm-5.3", "moonshotai/kimi-k3", "z-ai/glm-5.3-flash"],
          "refused": refused, "began_on": "claude-opus-5-5"}, "standard"],
        [{"provider": "nanogpt", "models": ["private/glm-5-3", "private/glm-5-3", "private/glm-5-3"],
          "refused": {**refused, "count": 1, "models": ["claude-sonnet-5-5"]}}, "private"],
        [{"provider": "nanogpt", "models": []}, "standard"]])
    assert began[0] == "Runs on NanoGPT: z-ai/glm-5.3 (Opus: moonshotai/kimi-k3, Quick: z-ai/glm-5.3-flash)"
    assert began[1].startswith("Refused 21:36: claude-opus-5-5 (2 requests), nothing sent. This conversation began in "
                               "Claude Code as usual, on claude-opus-5-5")
    assert other == ["Runs on NanoGPT: glm-5-3", "Refused 21:36: claude-sonnet-5-5, nothing sent."]
    assert plain == ["Runs on NanoGPT", ""]


def test_start_says_what_its_kind_runs_and_settings_are_tabs_not_its_toggle():
    """Start said "Any model from NanoGPT. Choose them under Models, below.", and Models had a Private / TEE / Standard
    toggle drawn as Start's, which only chose the settings shown. Start says what the kind runs; Settings has tabs."""
    code = script("KINDS", "PROVIDERS", "providerSaid", "providerName", "shortModel", "EFFORTS", "SEARCHES",
                  "kindSummary", "SESSIONS", "seg", "tabs") + """
const h = (tag, attrs, ...children) => ({ tag, attrs, children });
const profiles = {
  standard: { provider: "nanogpt", model: "z-ai/glm-5.3", opus_model: "moonshotai/kimi-k3", fast_model: "z-ai/glm-5.3-flash",
    reasoning: "high", web_search: "best" },
  private: { provider: "nanogpt", model: "private/glm-5-3", opus_model: "private/kimi-k3-1-pro",
    fast_model: "private/deepseek-v4-1-flash", reasoning: "low", web_search: "zero-retention" } };
const test = (c) => c.summary ? kindSummary({ config: { profiles } }, c.summary)
  : [seg("tee", () => {}).attrs.class, tabs("tee", () => {}).attrs.class, tabs("tee", () => {}).children[0][1].attrs];"""
    standard, private, drawn = run(code, [{"summary": "standard"}, {"summary": "private"}, {"drawn": True}])
    assert standard == ("NanoGPT · z-ai/glm-5.3 · Opus: moonshotai/kimi-k3 · Quick: z-ai/glm-5.3-flash · effort high, "
                        "checks low · web search Perplexity and Kagi")      # a profile without check_effort: low
    assert private.startswith("NanoGPT · glm-5-3 · Opus: kimi-k3-1-pro · Quick: deepseek-v4-1-flash · effort low")
    assert drawn[0] == "seg" and drawn[1] == "tabs" and drawn[2]["role"] == "tab" and drawn[2]["aria-selected"] == "true"


def test_a_field_keeps_the_focus_and_its_cursor_when_the_page_is_drawn_again():
    """The page is drawn anew whenever something arrives: the list of models, as the window opened, took the focus
    from the project folder being typed, and the rest of the path went nowhere; a list changed with the keyboard lost
    it too (until Nov 2026). The same field, by its name, is given the focus back, and the cursor where it was: with
    three kinds of session side by side, one's list arriving adds fields before another's, and by its place the next key
    would have changed another kind's setting."""
    code = script("FIELDS", "fieldAt", "fieldBack") + """
class El {
  constructor(key, text = false) {
    Object.assign(this, { dataset: key ? { key } : {}, focused: false });
    if (text) Object.assign(this, { selectionStart: 0, selectionEnd: 0 });
  }
  matches() { return true; }
  focus() { this.focused = true; }
  setSelectionRange(a, b) { Object.assign(this, { selectionStart: a, selectionEnd: b }); }
}
const page = (...fields) => ({ fields, contains: (el) => fields.includes(el), querySelectorAll: () => fields });
const draw = (route) => page(new El("start.folder", true), new El("private.model"), ...(route ? [new El("standard.route.glm")] : []),
  new El("standard.model"), new El("standard.reasoning"), new El(""));
const test = ([index, route, gone]) => {
  const before = draw(false), after = gone ? page(new El("private.model")) : draw(route);
  const el = before.fields[index];
  if ("selectionStart" in el) el.setSelectionRange(9, 9);
  fieldBack(after, fieldAt(before, el));
  return after.fields.filter((e) => e.focused).map((e) => [e.dataset.key, e.selectionStart ?? null]);
};"""
    folder, effort, shifted, gone, unnamed = run(code, [[0, False], [3, False], [3, True], [2, False, True], [4, False]])
    assert folder == [["start.folder", 9]]                       # the folder being typed, the cursor where it was
    assert effort == shifted == [["standard.reasoning", None]]   # a list changed with the keyboard, one come before it too
    assert gone == unnamed == []                                 # no other field is given it


def test_every_field_of_the_page_has_a_name_to_be_given_the_focus_back_by():
    """fieldBack finds a field by its data-key: one without lost the focus each time the page was drawn."""
    text = APP_JS.read_text(encoding="utf-8")
    fields = [text[m.start():m.start() + 420] for m in re.finditer(r'h\("(?:input|select|textarea)"', text)]
    assert len(fields) > 12
    for field in fields:
        assert '"data-key"' in field, field[:120]


def test_a_panel_keeps_where_it_was_scrolled_to_when_the_page_is_drawn_again():
    code = script("scrollsAt", "scrollsBack") + """
const test = () => {
  const els = (tops) => { const list = Object.entries(tops).map(([scroll, scrollTop]) => ({ dataset: { scroll }, scrollTop })); return { list, querySelectorAll: () => list }; };
  const after = els({ usage: 0, editor: 0, setup: 0 });
  scrollsBack(after, scrollsAt(els({ usage: 240, editor: 0, verify: 30 })));
  return after.list.map((e) => [e.dataset.scroll, e.scrollTop]);
};"""
    assert node(code) == [["usage", 240], ["editor", 0], ["setup", 0]]


def test_only_the_list_of_models_last_asked_for_is_shown():
    """An address saved, then another: the first's list, slower to answer (one that never did, after 30 s), came after
    the second's and put its error in its place (until Nov 2026). While a list is on its way, the tab says so."""
    code = script("loadModels") + """
const S = { tab: "", state: { start: "standard" }, models: {}, modelsError: {}, modelsAsked: 0, modelsLoading: {} };
const answers = [];
const api = (method, path) => new Promise((ok, bad) => answers.push({ ok, bad }));
let drawn = 0;
const render = () => { drawn += 1; };
const test = async () => {
  const first = loadModels("standard", true), second = loadModels("standard", true);
  const loading = S.modelsLoading.standard;
  answers[1].ok({ models: [{ id: "stub/alpha" }] });
  await second;
  answers[0].bad(new Error("ConnectTimeout: "));
  await first;
  return [loading, S.models.standard, S.modelsError.standard, S.modelsLoading.standard ?? null, drawn];
};"""
    js = code + "\ntest().then((r) => console.log(JSON.stringify(r)));"
    done = subprocess.run([NODE, "-e", js], capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout) == [2, [{"id": "stub/alpha"}], "", None, 1]


def test_a_kind_shown_asks_for_its_list_of_models_once():
    """Choosing a kind of session showed its settings without asking for its list: "Loading NanoGPT's TEE models…"
    stayed for good (until Nov 2026)."""
    text = APP_JS.read_text(encoding="utf-8")
    settings = re.search(r"^function kindSettings\(.*?^}$", text, re.M | re.S).group(0)
    assert "if (asksList(st, tab)) wantModels(tab);" in settings
    code = script("wantModels") + """
const S = { models: { private: [] }, modelsLoading: {} };
const asked = [];
const loadModels = (tab) => asked.push(tab);
const later = [];
const setTimeout = (fn) => later.push(fn);
const test = (tabs) => { asked.length = 0; for (const t of tabs) wantModels(t); later.splice(0).forEach((fn) => fn());
  return asked.slice(); };"""
    assert run(code, [["private"], ["tee", "tee", "tee"], ["standard"]]) == [[], ["tee"], ["standard"]]


def test_setup_says_what_it_set_and_what_still_runs_elsewhere():
    """Setup's provider saved: the kind it set lists its new provider's models (the list before was shown, Tinfoil's
    models "no longer listed" among NanoGPT's), and NanoGPT chosen says which kinds still run on another provider,
    where "NanoGPT is set up" alone read as if every kind were back on it (until Nov 2026)."""
    code = script("KINDS", "SESSIONS", "PROVIDERS", "providerSaid", "providerName", "SETUP_KINDS", "joined", "setupDone") + """
const S = { hosts: { x: 1 }, models: { private: [{ id: "private/glm-5-3" }], standard: [] } };
const asked = [];
const loadModels = (kind, fresh) => asked.push([kind, fresh]);
const test = ([provider, profiles]) => [setupDone({ config: { profiles } }, provider), asked.splice(0), Object.keys(S.models)];"""
    def on(provider):
        return {"provider": provider}
    nano = {"private": on("nanogpt"), "tee": on("nanogpt"), "standard": on("nanogpt")}
    tinfoil, back, alone, own = run(code, [
        ["tinfoil", {**nano, "private": on("tinfoil")}],
        ["nanogpt", {**nano, "private": on("tinfoil"), "tee": on("chutes"), "standard": on("anthropic")}],
        ["nanogpt", nano],
        ["custom", {**nano, "standard": {"provider": "custom", "base_url_shown": "https://my.example/v1"}}]])
    assert tinfoil == ["Tinfoil is set up for Private sessions.", [["private", True]], ["standard"]]
    assert back[0] == ("NanoGPT is set up. Private sessions still run on Tinfoil, TEE sessions on Chutes and Standard "
                       "sessions on Anthropic: change that in Settings.") and back[1] == []
    assert alone[0] == "NanoGPT is set up."
    assert own[:2] == ["Your provider is set up for Standard sessions.", [["standard", True]]]


def test_setups_own_provider_address_is_saved_by_enter_and_then_put_away():
    """Setup's address of a provider of your own, once saved, stayed with its Save, and a second Save sent no provider
    ("There's no provider called ''"); Enter in the field did nothing (until Nov 2026)."""
    code = script("KINDS", "SESSIONS", "PROVIDERS", "providerSaid", "keyName", "SETUP_KINDS", "needsSetup", "setupWhat",
                  "searchAccount", "searchKey", "joined", "keyUse", "keyRow", "serviceOf", "searchesOnTinfoil", "nanogptFor",
                  "tinfoilSearchRow", "check", "keyControls", "panel", "setupSection") + """
const h = (tag, attrs, ...children) => ({ tag, attrs: attrs || {}, value: (attrs || {}).value, children: children.flat(),
  querySelector: () => ({ append: () => {} }) });
const S = { drafts: { setupUrl: "https://my.example/v1" }, replacing: "", setupOwn: "custom" };
const sent = [], said = [];
let drawn = 0;
const act = (method, path, body) => { sent.push(body); return Promise.resolve(true); };
const render = () => { drawn += 1; };
const toast = (text) => said.push(text);
const setupDone = (st, provider) => `${provider} set up`;
const setupRest = () => [];
const find = (node, tag) => node && typeof node === "object" ? (node.tag === tag ? node
  : node.children.map((c) => find(c, tag)).find(Boolean)) : null;
const st = { config_error: "", claude: { path: "/usr/bin/claude" }, setup_ready: false, setup: "nanogpt",
  key: { stored: false }, editors: [] };
S.state = st;
const test = async () => {
  const field = find(setupSection(st), "input");
  field.attrs.onkeydown({ key: "Enter" });
  await new Promise((r) => setTimeout(r, 0));
  return [sent, said, S.setupOwn, drawn];
};"""
    js = code + "\ntest().then((r) => console.log(JSON.stringify(r)));"
    done = subprocess.run([NODE, "-e", js], capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout) == [[{"provider": "custom", "base_url": "https://my.example/v1"}], ["custom set up"],
                                       "", 1]


def test_web_search_on_tinfoil_asks_for_its_key_in_setup_and_says_what_is_missing():
    """Its key is Tinfoil's, whatever the sessions run on: a Tinfoil plan's sign-in isn't one."""
    code = SETTINGS + KINDS_SHOWN + script("searchesOnTinfoil", "tinfoilSearchRow", "keyRow", "check") + """
const key = (stored) => ({ stored, ending: stored ? "4b1d" : "" });
const test = () => {
  const st = (more, web_search) => state(more, { private: { provider: "tinfoil-plan", web_search } });
  const seen = (s) => [text(tinfoilSearchRow(S.state = s)), cells(modelsSection(s), "web_search")[0]];
  const drawn = modelsSection(st({ tinfoil_key: key(true) }, "tinfoil"));
  return [seen(st({ tinfoil_key: key(false) }, "zero-retention")), seen(st({ tinfoil_key: key(false) }, "tinfoil")),
    seen(st({ tinfoil_key: key(true), key: key(false) }, "tinfoil")), seen(st({ tinfoil_key: key(true), key: key(false) }, "best")),
    chosen(all(drawn, "select").find((s) => s.attrs["data-key"] === "private.web_search"))];
};"""
    elsewhere, missing, there, nano = (r := node(code))[:4]
    assert elsewhere[0] == "" and "Off until" not in elsewhere[1]
    assert "Needed for web search in Private sessions: a plan's sign-in doesn't cover searches" in missing[0] and missing[1].endswith("Off until Setup has a Tinfoil key")
    assert "For web search in Private sessions. Ending 4b1d" in there[0] and "Off until" not in there[1]       # NanoGPT's isn't needed for it
    assert nano[1].endswith("Off until Setup has a NanoGPT key")
    assert r[4] == [["tinfoil", "Tinfoil and Exa (encrypted, ~$0.05 each)"]]


def test_removing_a_key_says_first_what_stops():
    """Tinfoil's one key runs its sessions and its search: removed from the row of either, both stopped, unsaid (until
    Dec 2026)."""
    code = script(*KEY_USE, "keyControls") + TREE + """
const S = { drafts: {}, replacing: "", state: { config: { profiles: { private: { provider: "tinfoil", web_search: "tinfoil" } } } } };
const sent = [], later = [];
const act = (method, path, body) => { sent.push(body); return Promise.resolve(false); };
const setTimeout = (fn) => later.push(fn);
const test = () => ["search", "provider"].map((slot) => {
  const keys = keyControls(slot, { stored: true, ending: "1234" }, slot === "search" ? "tinfoil" : "anthropic", "It", "Stored.");
  const [remove, stops] = [keys.controls[1], keys.extra[1]], seen = [];
  stops.classList.toggle = (name, on) => seen.push(on);
  sent.length = 0;
  remove.attrs.onclick();
  const before = sent.length;
  later.splice(0).forEach((fn) => fn());
  return [text(stops), stops.attrs.class.includes("hidden"), before, seen];
});"""
    shared, unused = node(code)
    assert shared == ["This key is used for Private sessions and their web search: without it, that stops working.", True, 0, [False, True]]
    assert unused[3] == [True, True]                        # nothing to say of a key nothing uses


def test_a_helper_that_cant_see_images_is_said_in_the_open():
    code = SETTINGS + KINDS_SHOWN + """
const test = () => {
  S.models = { private: [{ id: "private/a", vision: false, tools: true }, { id: "private/eyes", vision: true, tools: true },
    { id: "private/unsaid", vision: null, tools: true }] };
  return ["private/a", "private/eyes", "private/unsaid", ""].map((vision_model) =>
    /can't see images[.] /.test(text(modelsSection(state({}, { private: { vision_model } })))));
};"""
    assert node(code) == [True, False, False, False]


def test_models_their_provider_doesnt_list_are_said_rather_than_ready():
    """A provider changed in Settings keeps the models of the one before where it has none of its own to give
    (Anthropic, a provider of your own): a session on them was refused by the provider at its first request, under a
    window that said Ready (until Nov 2026). Once the provider's list is there, the models it doesn't have are said."""
    code = script("KINDS", "SESSIONS", "PROVIDERS", "providerSaid", "providerName", "unlisted", "renderTop") + """
const S = { models: {}, modelsLoading: {}, modelsError: {} };
const shown = { "#status": {}, "#status-text": {}, "#banner": { classList: { toggle: () => {} } } };
const $ = (sel) => shown[sel];
const profiles = { standard: { provider: "custom-anthropic", base_url_shown: "https://my.example/anthropic",
  model: "stub/alpha", opus_model: "claude-opus-5-5", fast_model: "stub/alpha" } };
const st = { config: { profiles }, claude: { path: "/usr/bin/claude" }, ready: { standard: true }, start: "standard" };
const test = ([list, loading]) => {
  S.models = list ? { standard: list.map((id) => ({ id })) } : {};
  S.modelsLoading = loading ? { standard: 1 } : {};
  renderTop(st);
  return [unlisted(st, "standard"), shown["#status-text"].textContent];
};"""
    known, unknown, loading, listed = run(code, [[["claude-opus-5-5", "claude-sonnet-5"], False], [None, False],
                                                 [["claude-opus-5-5"], True], [["claude-opus-5-5", "stub/alpha"], False]])
    assert known == [["stub/alpha"], "Standard models not listed by https://my.example/anthropic"]
    assert unknown == loading == [[], "Ready · new sessions are Standard"]       # no list yet: nothing is said of it
    assert listed == [[], "Ready · new sessions are Standard"]


def test_the_header_and_start_agree_on_whether_new_sessions_can_start():
    """Another kind ready made the header "Ready · new sessions are Private" beside a Start saying "Can't start yet";
    and with the settings file in error Start asked for an API key (until Nov 2026)."""
    code = script("KINDS", "SESSIONS", "PROVIDERS", "providerSaid", "providerName", "onPlan", "proxyNeeds", "PROXY_NEEDS", "unlisted",
                  "renderTop", "notReady") + """
const S = { models: {}, modelsLoading: {}, modelsError: {} };
const shown = { "#status": {}, "#status-text": {}, "#banner": { classList: { toggle: () => {} } } };
const $ = (sel) => shown[sel];
const test = (st) => { renderTop(st); return [shown["#status-text"].textContent, notReady(st, st.start)]; };"""
    ok = {"claude": {"path": "/usr/bin/claude"}, "config": {"profiles": {}}, "provider_keys": {}}
    private, standard, broken = run(code, [
        {**ok, "ready": {"private": False, "tee": False, "standard": True}, "start": "private"},
        {**ok, "ready": {"private": False, "tee": False, "standard": True}, "start": "standard"},
        {**ok, "config": None, "config_error": "reasoning must be one of low, medium, high, max",
         "ready": {"private": False, "tee": False, "standard": False}, "start": "standard"}])
    assert private == ["Private sessions need an API key", "Can't start yet: add your NanoGPT API key in Setup."]
    assert standard == ["Ready · new sessions are Standard", ""]
    # on a Tinfoil plan, what its proxy still needs, one step at a time
    plan = {**ok, "config": {"profiles": {"private": {"provider": "tinfoil-plan"}}}, "start": "private",
            "provider_keys": {"private": {"signs_in": True}}, "ready": {"private": False, "tee": False, "standard": True}}
    on_plan = {"installed": True, "pays": "plan"}
    assert run(code, [{**plan, "proxy": proxy} for proxy in (
        {"installed": False, "problem": "", "pays": "plan"}, {"installed": True, "pays": "", "run": "stopped"},
        {"installed": True, "pays": "credits", "run": "running"}, {**on_plan, "run": "stopped"}, {**on_plan, "run": "failed"})]) == [
        ["Tinfoil's proxy isn't installed", "Can't start yet: install Tinfoil's proxy."],
        ["Needs you to sign in to Tinfoil", "Can't start yet: sign in to your Tinfoil plan."],
        ["Tinfoil's proxy is on API credits", "Can't start yet: sign in to Tinfoil again and choose your plan, not API credits."],
        ["Tinfoil's proxy is stopped", "Can't start yet: start Tinfoil's proxy."],
        ["Tinfoil's proxy isn't running", "Can't start yet: Tinfoil's proxy isn't running."]]
    assert broken == ["The settings file has an error",
                      "Can't start yet: the settings file has an error, shown at the top of the window."]


# ---------------------------------------------------------------------- found reading it for clear bugs, Dec 2026

TREE = """
const h = (tag, attrs, ...children) => ({ tag, attrs: attrs || {}, children: children.flat().filter((c) => c !== null && c !== undefined && c !== false),
  querySelector: () => ({ append: () => {} }), focus() { focused.push(this.attrs.class || tag); }, classList: { toggle: () => {} }, dataset: {} });
const focused = [];
const all = (node, tag) => !node || typeof node !== "object" ? [] : Array.isArray(node) ? node.flatMap((c) => all(c, tag))
  : [...(node.tag === tag ? [node] : []), ...node.children.flatMap((c) => all(c, tag))];
const text = (node) => !node || typeof node !== "object" ? String(node ?? "") : (Array.isArray(node) ? node : node.children).map(text).join("");
const chosen = (select) => select.children.filter((o) => o.attrs.selected).map((o) => [o.attrs.value, text(o)]);
"""


# the settings of the three kinds, drawn (modelsSection), over what a test puts in S and the state
SETTINGS = script("KINDS", "SESSIONS", "PROVIDERS", "providerSaid", "keyName", "serviceOf", "SEALED_KINDS", "kindOn", "chipOf", "onPlan", "providerName",
                  "leadOf", "shortModel", "warningSaid", "readers", "tabs", "panel", "about", "aboutKind", "listSaid", "providersFor", "keyControls",
                  "ROLES", "CONTEXTS", "asksList", "ROWS", "SEARCH_CHOICES", "searchAccount", "searchKey", "joined", "keyUse", "LEVELS", "providerCells", "kindSettings", "modelsSection") + TREE + """
const modelLabel = (m) => m.id, act = () => Promise.resolve(true), render = () => {}, loadModels = () => {}, inTheClear = () => null;
"""


def node(code: str):
    js = code + "\nPromise.resolve(test()).then((r) => console.log(JSON.stringify(r)));"
    done = subprocess.run([NODE, "-e", js], capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def test_a_profile_of_the_settings_files_own_in_the_editors_folders_is_drawn_by_its_name():
    """`daprivatecoder editor on --profile work`, or `editor folder PATH work`: with it as what every other folder
    runs, and a folder listed, the page wasn't drawn at all (KINDS[…] of it was read); and a folder on it was shown
    as Private, the first of its choices, every other folder as normal Claude Code (until Dec 2026)."""
    code = script("KINDS", "SESSIONS", "PER_FOLDER", "NORMAL", "kindLabel", "kindName", "modelsOf", "profileChoices",
                  "check", "panel", "about", "warningSaid", "warningOf", "editorSection") + TREE + """
const S = { drafts: {}, state: null };
const kindModels = (k) => `${k} models`;
const serviceOf = () => "", providerName = () => "NanoGPT";
const act = () => Promise.resolve(true), api = () => Promise.resolve({}), guarded = (fn) => fn(), once = (n, fn) => fn();
const render = () => {};
const st = (other, list) => ({ can_choose_folder: true, editors: [{ name: "VSCodium", state: "on", mode: PER_FOLDER }],
  folders: { list, other, error: "" } });
const test = () => [["work", [{ folder: "/a", profile: "work" }, { folder: "/b", profile: "tee" }]],
                    ["", [{ folder: "/a", profile: "private" }]], ["standard", []]].map(([other, list]) => {
  const drawn = editorSection(st(other, list));
  const selects = all(drawn, "select");
  return [selects.map(chosen), all(drawn, "button").map((b) => b.attrs.title).filter(Boolean),
          selects.map((s) => s.children.length)];
});"""
    own, usual, standard = node(code)
    said = "work (a profile of your settings file)"
    assert own[0] == [[["work", said]], [["tee", "TEE"]], [["work", said]]]
    assert own[1][0] == f"Remove from the list. This folder then uses {said}, like all other folders."
    assert own[2] == [4, 3, 5]                        # its own choice beside the three kinds, only where it is chosen
    assert usual[0] == [[["private", "Private"]], [["", "Normal Claude Code (Anthropic)"]]] and usual[2] == [3, 4]
    assert usual[1][0] == "Remove from the list. This folder then uses normal Claude Code, like all other folders."
    assert standard[0] == [[["standard", "Standard"]]]


def test_the_look_goes_on_while_the_window_isnt_the_one_being_typed_in():
    """A field keeps the page's focus when the user goes to another window, and is given it back each time the page is
    drawn: after Enter in the folder field no look was made again, and the session just started never showed under
    Running now; a key left in a Replace field put away again stopped every look for good (until Dec 2026)."""
    code = script("editing") + """
const field = { matches: () => true }, button = { matches: () => false };
let doc;
const document = { get activeElement() { return doc.active; }, hasFocus: () => doc.focus,
  querySelectorAll: () => doc.keys.map(([value, hidden]) => ({ value, closest: () => (hidden ? {} : null) })) };
const $ = () => ({ contains: () => true });
const test = () => [
  { active: field, focus: true, keys: [] },             // typing in the window: not drawn under the user
  { active: field, focus: false, keys: [] },            // gone to the terminal, the folder field still the page's
  { active: button, focus: true, keys: [] },
  { active: button, focus: true, keys: [["sk-half", false]] },      // a key typed, in sight: kept as it is
  { active: button, focus: true, keys: [["sk-half", true]] },       // one in a Replace field put away again
  { active: null, focus: false, keys: [["", false]] },
].map((c) => { doc = c; return editing(); });"""
    assert node(code) == [True, False, False, True, False, False]


def test_a_key_stored_or_removed_asks_again_for_the_lists_of_models_that_failed():
    """Anthropic (or a provider of your own) chosen before its key was there: its list said it needs the key, and with
    the key stored still did, never asked for again; and with no list the window said Ready on the models of the
    provider before, which this one doesn't have (until Dec 2026). Start's kind asks for its list as its tab does."""
    text = APP_JS.read_text(encoding="utf-8")
    start = re.search(r"^function startSection\(.*?^}$", text, re.M | re.S).group(0)
    assert "wantModels(kind);" in start
    code = script("listsAgain", "wantModels", *KEY_USE, "keyControls") + TREE + """
const S = { drafts: { "key:k": "sk-ant-123" }, replacing: "", modelsLoading: {},
  models: { standard: [], private: [{ id: "private/glm-5-3" }], tee: [] },
  modelsError: { standard: "Anthropic's list of models needs your Anthropic API key", private: "", tee: "" } };
const sent = [], asked = [];
let drawn = 0, works = true;
const act = (method, path, body) => { sent.push(body); return Promise.resolve(works); };
const render = () => { drawn += 1; };
const loadModels = (tab) => asked.push(tab);
const later = [];
const setTimeout = (fn) => later.push(fn);
const test = async () => {
  const out = [];
  for (const [how, ok] of [["save", false], ["save", true], ["remove", true]]) {
    works = ok;
    S.models.standard = []; S.modelsError.standard = "needs your key"; S.modelsLoading = {}; asked.length = 0;
    const keys = keyControls("k", { stored: true, ending: "1234" }, "anthropic", "Anthropic", "Stored.", "standard");
    if (how === "save") all(keys.extra, "button")[0].attrs.onclick();
    else { const remove = keys.controls[1]; remove.attrs.onclick(); remove.attrs.onclick(); }
    await new Promise((r) => setImmediate(r));
    const cleared = !("standard" in S.models) && !S.modelsError.standard;
    for (const tab of ["standard", "private", "tee"]) wantModels(tab);
    later.splice(0).forEach((fn) => fn());
    out.push([cleared, asked.slice(), S.models.private.length]);
  }
  return out;
};"""
    failed, saved, removed = node(code)
    assert failed == [False, [], 1]                      # not stored: nothing changes
    assert saved == removed == [True, ["standard"], 1]   # the list that failed alone, asked for again by what shows it


def test_a_routes_choice_is_shown_as_it_was_saved():
    """"A host I choose…", then "Cheapest": the priority was saved, and the list went back to "A host I choose…" with
    the hosts beside it, since that it was being chosen was taken back only after the page had been drawn."""
    labels = re.search(r"^const ROUTE_LABELS = .*?;$", APP_JS.read_text(encoding="utf-8"), re.M | re.S).group(0)
    code = script("ROUTES", "PROVIDERS", "providerSaid", "price", "routePicks") + labels + TREE + """
const S = { models: { standard: [{ id: "z-ai/glm-5.3", routable: true }] }, hosts: { "z-ai/glm-5.3": { hosts: [] } },
  routeHost: {}, routeFp8: {} };
const p = { provider: "nanogpt", routes: {} };
const saved = [];
let drawnAs = null;
const draw = () => { drawnAs = chosen(all(routePicks({}, "standard", p, "z-ai/glm-5.3"), "select")[0])[0][0]; };
const render = draw;
// the server's part: the route kept, and the page drawn with it before the action's promise is answered (act)
const act = (method, path, body) => { saved.push(body.route); p.routes = body.route ? { [body.model]: body.route } : {};
  draw(); return Promise.resolve(true); };
const loadHosts = () => {};
const pick = (v) => all(routePicks({}, "standard", p, "z-ai/glm-5.3"), "select")[0].attrs.onchange({ target: { value: v } });
const test = async () => {
  const out = [];
  for (const v of ["host", "price", "host", "auto"]) {
    pick(v);
    await new Promise((r) => setImmediate(r));
    out.push([v, drawnAs, Boolean(S.routeHost["z-ai/glm-5.3"])]);
  }
  return [out, saved];
};"""
    steps, saved = node(code)
    assert steps == [["host", "host", True], ["price", "price", False], ["host", "host", True], ["auto", "auto", False]]
    assert saved == [{"priority": "price", "fp8": True}, None]


def test_the_plain_http_question_takes_the_focus_once_not_at_every_draw():
    """No is the button focused as the question appears. It was focused each time the page was drawn while the
    question stood: the focus left a field being typed in (the next Space or Enter answered No), and the page went to
    the question with every look, each 20 s (until Dec 2026)."""
    code = script("inTheClear") + TREE + """
const S = { clearAsked: "" };
const act = () => Promise.resolve(true);
const later = [];
const setTimeout = (fn) => later.push(fn);
const ask = { in_the_clear: "ask", clear_host: "http://192.168.1.50:8080" };
const test = () => {
  const out = [];
  const draw = (pk, profile = "standard") => { inTheClear(pk, "custom", profile); later.splice(0).forEach((fn) => fn());
    out.push(focused.length); };
  draw(ask); draw(ask); draw(ask);                                   // drawn again and again: once
  draw({ in_the_clear: "declined", clear_host: ask.clear_host });      // answered
  draw(ask);                                                           // Ask me again: once more
  draw({ ...ask, clear_host: "http://192.168.1.51:8080" });            // another address: its own question
  inTheClear({ in_the_clear: "" }, "chutes", "tee");                   // another kind's key, drawn beside it, asks nothing
  draw({ ...ask, clear_host: "http://192.168.1.51:8080" });
  return out;
};"""
    assert node(code) == [1, 1, 1, 1, 2, 3, 3]


def test_the_model_chosen_is_shown_as_chosen_also_where_its_choices_leave_it_out():
    """A model its provider lists, but without what the choice asks of it (tool calls; for Images, that it sees, which
    a provider of your own doesn't say): the list showed its first choice as if that were the one chosen."""
    code = SETTINGS + """
const S = { tab: "standard", models: { standard: [{ id: "stub/alpha", tools: true, vision: null },
  { id: "stub/eyes", tools: true, vision: null }, { id: "stub/talks", tools: false, vision: null }] }, modelsError: {},
  modelsLoading: {}, hosts: {}, customUrl: "", drafts: {} };
const wantModels = () => {}, routePicks = () => null;
const profile = (fields) => ({ kind: "standard", provider: "custom", model: "stub/alpha", opus_model: "stub/alpha",
  fast_model: "stub/alpha", vision_model: "", reasoning: "low", web_search: "off", context: 200000, ...fields });
const test = () => [{ vision_model: "stub/eyes" }, { model: "stub/talks" }, { opus_model: "stub/gone" }, {}].map((fields) =>
  all(modelsSection({ start: "standard", key: { stored: true }, config: { profiles: { standard: profile(fields) } } }), "select")
    .filter((s) => /model$/.test(s.attrs["data-key"])).map(chosen));"""
    eyes, talks, gone, plain = node(code)
    assert eyes[3] == [["stub/eyes", "stub/eyes"]]                           # listed: said as it is, not "no longer listed"
    assert talks[0] == [["stub/talks", "stub/talks"]]
    assert gone[1] == [["stub/gone", "stub/gone (no longer listed)"]]
    assert plain == [[["stub/alpha", "stub/alpha"]]] * 3 + [[["", "None (a model that can't see is told so)"]]]


def test_running_now_says_opus_only_of_the_opus_model():
    code = script("PROVIDERS", "providerSaid", "shortModel", "sessionRuns") + "\nconst test = (s) => sessionRuns(s, 'private');"
    assert run(code, [{"provider": "nanogpt", "models": ["private/glm-5-3", "private/glm-5-3", "private/deepseek-v4-1-flash"]}]) \
        == ["Runs on NanoGPT: glm-5-3 (Quick: deepseek-v4-1-flash)"]


def test_setup_says_what_chutes_is_for_by_the_kind_it_runs():
    code = script("PROVIDERS", "providerSaid", "setupWhat") + "\nconst test = ([p, k]) => setupWhat(p, k);"
    tee, standard, unsaid = run(code, [["chutes", "tee"], ["chutes", "standard"], ["chutes", None]])
    assert tee == unsaid and tee.startswith("TEE sessions run on Chutes' -TEE models")
    assert standard.startswith("Standard sessions run on Chutes, not private")


def test_one_folder_chooser_at_a_time():
    text = APP_JS.read_text(encoding="utf-8")
    assert text.count('once("choose", () => guarded(async () => {') == 2 == text.count('api("POST", "/api/choose-folder"')


# ---------------------------------------------------------------------- the dashboard, Dec 2026

KINDS_SHOWN = """
const S = { state: null, tab: "", models: {}, modelsError: {}, modelsLoading: {}, hosts: {}, customUrl: "", drafts: {}, replacing: "" };
const asked = [];
const wantModels = (kind) => asked.push(kind);
const routePicks = () => null;
const profile = (kind, more) => ({ kind, provider: "nanogpt", model: `${kind}/a`, opus_model: `${kind}/a`, fast_model: `${kind}/a`, vision_model: "",
  reasoning: "low", web_search: "zero-retention", context: 200000, ...more });
const state = (more, profiles = {}) => S.state = { start: "private", key: { stored: true, ending: "1234" }, ready: {}, services: {}, provider_keys: {},
  config: { profiles: Object.fromEntries(SESSIONS.map((k) => [k, profile(k, profiles[k])])) }, ...more };
const cells = (drawn, row) => all(drawn, "div").filter((d) => new RegExp(`^cell kind-\\\\w+ ${row}( |$)`).test(d.attrs.class)).map(text);
"""


def test_the_three_kinds_settings_are_in_sight_together_each_saying_who_can_read_it():
    """All of it on one screen (the author, Dec 31 2026): the three kinds side by side, where tabs showed one. What
    isn't private is said in the open in each column, never only behind an ⓘ."""
    code = SETTINGS + KINDS_SHOWN + """
const test = () => {
  const plain = modelsSection(state({}));
  const readable = cells(plain, "readers"), heads = cells(plain, "head");
  const sealed = modelsSection(state({ services: { private: "tinfoil", tee: "chutes" } }, { standard: { provider: "openrouter" } }));
  return [readable, heads, cells(sealed, "readers"), cells(sealed, "head"), all(plain, "select").map((s) => s.attrs["data-key"]).filter((k) => /reasoning/.test(k)),
    all(plain, "select").every((s) => s.attrs["aria-label"])];
};"""
    readable, heads, sealed, sealed_heads, efforts, labelled = node(code)
    assert readable == ["Only the verified enclave", "NanoGPT; not the company running the model",
                        "NanoGPT and the company running the model"]
    assert [h.rstrip("i") for h in heads] == ["Privateend-to-end encrypted", "TEETEE: not end-to-end encrypted", "Standardnot private"]
    assert sealed == ["Only the verified enclave", "Only the model's instance, on Chutes' word", "OpenRouter and the company running the model"]
    assert "(Tinfoil)" in sealed_heads[0] and "(Chutes, partial)" in sealed_heads[1]
    assert efforts == ["private.reasoning", "tee.reasoning", "standard.reasoning"] and labelled


def test_a_provider_isnt_asked_for_its_models_only_because_its_kind_is_in_sight():
    """With the three kinds shown at once, their lists would all be asked for as the window opens: of a provider the
    user has nothing with, too. Asked for: Start's kind's, those whose key is there, and one asked for by its button."""
    code = SETTINGS + KINDS_SHOWN + """
const test = () => [state({}), state({ start: "standard", ready: { private: true } }), state({ ready: { private: true, tee: true, standard: true } })].map((st) => {
  asked.length = 0;
  const drawn = modelsSection(st);
  const first = asked.slice(), buttons = all(drawn, "button").filter((b) => /^Show /.test(text(b)));
  buttons.forEach((b) => b.attrs.onclick());
  return [first, buttons.map(text), asked.slice(first.length)];
});"""
    fresh, tinfoil_only, everything = node(code)
    assert fresh == [["private"], ["Show NanoGPT's models"] * 3, ["private", "tee", "standard"]]
    assert tinfoil_only[0] == ["private", "standard"] and everything[0] == ["private", "tee", "standard"]


def test_the_settings_say_what_wont_work_or_isnt_private_in_them():
    code = SETTINGS + KINDS_SHOWN + """
const test = () => {
  S.models = { private: [{ id: "private/a", context: 200000 }], tee: [{ id: "tee/a" }], standard: [{ id: "standard/a" }] };
  const st = state({ key: { stored: false } }, { private: { web_search: "best", context: 1000000 }, standard: { provider: "anthropic", web_search: "off" } });
  const drawn = modelsSection(st);
  return [cells(drawn, "notes"), cells(drawn, "web_search").map((c) => /Off until Setup has a NanoGPT key$/.test(c)), cells(drawn, "key"), cells(drawn, "check_effort")];
};"""
    notes, search_off, keys, checks = node(code)
    assert "holds only 200K" in notes[0] and "These searches aren't private." in notes[0] and notes[1] == notes[2] == ""
    assert search_off == [True, True, False]
    assert keys[0] == keys[1] == "None yet: add your NanoGPT key in Setup"
    # Claude Code's requests go to an Anthropic-compatible provider as they are: no choice that would do nothing
    assert checks[2] == "As Claude Code asks" and "Low (fastest)" in checks[0]


def test_a_limit_is_a_number_of_your_own_or_empty_for_the_providers_which_it_shows():
    """How many requests go at once and in a minute (limits.py): what isn't a number is never saved as "the
    provider's own", and 0 is said as it is, not as empty."""
    code = SETTINGS.replace("act = () => Promise.resolve(true)", "sent = [], act = (...a) => { sent.push([a[2].profile, a[2].fields]); return Promise.resolve(true); }") + KINDS_SHOWN + """
const said = [], toast = (words, kind) => said.push([words, kind]);
const plan = { provider: "tinfoil-plan", requests_at_once: null, requests_per_minute: 0, own_limits: { requests_at_once: 5, requests_per_minute: 30 } };
const test = () => {
  const drawn = modelsSection(state({ services: { private: "tinfoil" } }, { private: plan }));
  const fields = all(drawn, "input").filter((i) => /requests_/.test(i.attrs["data-key"]));
  const [once, minute] = fields;
  const change = (field, value, bad) => field.attrs.onchange({ target: { value, validity: { badInput: Boolean(bad) } } });
  change(once, "8"); change(once, " "); change(minute, "0"); change(once, "", true);
  return [fields.map((f) => [f.attrs["data-key"], f.attrs.value, f.attrs.placeholder, f.attrs["aria-label"]]), sent, said, cells(drawn, "limits")];
};"""
    fields, sent, said, drawn = node(code)
    assert fields[:3] == [["private.requests_at_once", "", "5", "Requests at once, Private sessions"],
                          ["private.requests_per_minute", "0", "30", "Requests a minute, Private sessions"],
                          ["tee.requests_at_once", "", "none", "Requests at once, TEE sessions"]] and len(fields) == 6
    assert sent == [["private", {"requests_at_once": 8}], ["private", {"requests_at_once": None}], ["private", {"requests_per_minute": 0}]]
    assert said == [["A limit is a whole number, or empty for the provider's own.", "error"]]
    assert drawn == ["at onceAutoa minuteAuto"] * 3


def test_usage_says_how_long_a_request_waited_for_its_turn():
    code = script("usageSection") + TREE + """
const sentChip = () => ["", "sealed", ""], providerSaid = (p) => p, tokens = String, money = () => "", panel = (n, t, ...c) => h("div", {}, ...c),
  about = () => null, usageSaid = () => "";
const row = (more) => ({ t: "2026-12-31 02:14:09", kind: "request", provider: "tinfoil-plan", what: "glm-5-3", error: "", ...more });
const test = () => all(usageSection({ usage: { last: [row({ waited: 12.4, refused: 1 }), row({ waited: 0.6, refused: 0 }), row({})] } }), "tr")
  .slice(1).map((r) => [text(all(r, "summary")[0]), all(r, "td")[1].attrs.title, text(all(r, "td")[3]), text(all(r, "details")[0])]);"""
    waited, little, none = node(code)
    assert waited[:3] == ["glm-5-3 · tinfoil-plan", "glm-5-3 · tinfoil-plan\nRefused 1 time for the provider's limit, then asked again", "12 s"]
    assert little[2] == "<1 s" and none[2] == "—"
    assert "Wait 12 s" in waited[3] and "Cached" in waited[3]


def test_what_isnt_private_is_said_in_the_open_where_the_kind_is_chosen():
    code = script("PROVIDERS", "providerSaid", "providerName", "serviceOf", "warningSaid", "warningOf") + TREE + """
const st = (service) => ({ services: { tee: service }, config: { profiles: { standard: { provider: "openrouter" } } } });
const test = () => [["private", ""], ["tee", ""], ["tee", "chutes"], ["standard", ""]].map(([kind, service]) => text(warningOf(st(service), kind)));"""
    private, tee, chutes, standard = node(code)
    assert private == ""
    assert tee.startswith("Not end-to-end encrypted. NanoGPT can read every prompt, file and reply.")
    assert chutes.startswith("Partial privacy. That only the model can read your text rests on software Chutes signs.")
    assert standard.startswith("Not private. OpenRouter and the company running the model can read every prompt, file and reply")
    start = re.search(r"^function startSection\(.*?^}$", APP_JS.read_text(encoding="utf-8"), re.M | re.S).group(0)
    assert "warningOf(st, kind)," in start


def test_a_mark_of_what_is_private_is_never_cut_short():
    """"end-to-end encrypted (Chutes, partial)" cut to "(Chutes,…" where its column was narrow said more than is so."""
    css = (APP_JS.parent / "style.css").read_text(encoding="utf-8")
    rules = re.findall(r"^([^{}\n]*\.chip(?![-\w])[^{}\n]*)\{([^}]*)\}", css, re.M)
    assert rules and not [r for r in rules if "ellipsis" in r[1] or "overflow" in r[1]]


def test_quit_asks_again_while_sessions_run_on_it():
    """It stands in the top bar, where a slip would stop every session."""
    text = APP_JS.read_text(encoding="utf-8")
    handler = text[text.index('$("#quit-btn").addEventListener'):]
    code = """
let onclick, looking = 0;
const button = { dataset: {}, textContent: "Quit", addEventListener: (_, fn) => { onclick = fn; } };
const $ = () => button, sent = [], timers = [];
const setTimeout = (fn) => timers.push(fn), clearInterval = () => {}, h = () => null, guarded = (fn) => fn();
const api = (method, path) => { sent.push(path); return Promise.resolve({}); };
const document = { body: { replaceChildren: () => {} } };
const S = { state: { sessions: [{}, {}] } };
""" + handler[:handler.index("\n});") + 4] + """
const press = () => { onclick({ currentTarget: button }); return [sent.length, button.textContent]; };
const test = () => {
  const out = [press()];
  timers.splice(0).forEach((fn) => fn());                       // left alone: Quit again, and nothing was stopped
  out.push([sent.length, button.textContent], press(), press());
  S.state.sessions = []; button.dataset = {}; sent.length = 0;
  return [...out, press()];                                     // none running: at once
};"""
    asks, left, again, quits, none = node(code)
    assert asks == again == [0, "Click again: stops 2 sessions"] and left == [0, "Quit"]
    assert quits[0] == 1 and none[0] == 1


def test_enclave_checks_show_the_tee_profiles_model_first_and_as_checked_when_it_was():
    """Four attestations are shown, the newest: the profile's own model, checked before four others, read "not checked
    yet" beside its Check now."""
    code = script("PROVIDERS", "KINDS", "serviceOf", "onPlan", "panel", "about", "attestedAs", "verifySection") + TREE + """
const S = { checking: "", stopping: false };
const attested = (model) => ({ t: "2026-12-31T01:50:00", model, level: "full", summary: "held", what: `about ${model}`, error: "" });
const state = (models) => ({ services: {}, provider_keys: {}, key: { stored: true }, attestation: null, tinfoil_attestation: null, tee_upstreams_note: "",
  config: { profiles: { private: { provider: "nanogpt" }, tee: { provider: "nanogpt", model: "TEE/mine" } } }, tee_attestations: models.map(attested) });
const test = () => [["TEE/a", "TEE/b", "TEE/c", "TEE/d", "TEE/mine"], ["TEE/a"], []].map((models) =>
  all(verifySection(state(models)), "div").filter((d) => d.attrs.class === "attest").slice(1)
    .map((d) => [text(all(d, "b")[0]), /not checked yet/.test(text(d)), all(d, "button").some((b) => text(b) === "Check now")]));"""
    old, other, none = node(code)
    assert old == [["TEE/mine", False, True], ["TEE/a", False, False], ["TEE/b", False, False], ["TEE/c", False, False]]
    assert other == [["TEE/mine", True, True], ["TEE/a", False, False]]
    assert none == [["TEE/mine", True, True]]


# ---------------------------------------------------------------------- Tinfoil's proxy

PROXY = script("PROVIDERS", "onPlan", "proxyNeeds", "check", "needsSetup", "setupHasProxy", "panel", "proxyRows", "proxySection", "askProxy", "once") + TREE + """
const S = { busy: {}, setupOwn: "", proxyDoing: "", proxyCancelled: false }, asked = [], said = [];
const about = () => null, aboutProxy = () => null, render = () => {}, refresh = async () => {}, setTimeout = () => {};
const guarded = async (fn) => { try { return await fn(); } catch (e) { said.push(e.message); } };
const toast = (words) => said.push(words);
let api = async (method, path, body) => { asked.push([method, path, body.do]); };
const plan = { config: { profiles: { private: { provider: "tinfoil-plan" } } }, claude: { path: "/c" }, setup: "tinfoil-plan", setup_ready: true, sessions: [] };
const base = { version: "0.4.1", size: 32641184, got: 0, step: "", page: "", problem: "", url: "", why: "", usual: false, installed: true, pays: "plan", run: "stopped" };
const row = (r) => [text(all(r, "div").find((d) => d.attrs.class === "what")).trim(), text(all(r, "div").find((d) => d.attrs.class === "detail")),
  all(r, "button").map((b) => text(b) + (b.attrs.disabled ? " (off)" : "") + (b.attrs.class.includes("primary") ? "*" : ""))];
"""


def test_tinfoils_proxy_is_set_up_and_run_a_row_at_a_time():
    """What is still to do has its button, and only the next step's can be pressed (its button filled: *)."""
    shown = node(PROXY + """
const test = () => [{ installed: false, pays: "" }, { step: "install", got: 12400000, installed: false, pays: "" }, { pays: "" },
  { step: "sign-in", pays: "", page: "https://dash.tinfoil.sh/x" }, {}, { run: "starting" }, { run: "running", url: "http://127.0.0.1:3301", usual: true },
  { run: "failed", why: "Tinfoil couldn't be reached (network is unreachable)" }, { pays: "credits" },
  { installed: false, pays: "", problem: "Tinfoil's proxy isn't available for this computer's processor (riscv64)" }]
  .map((p) => proxyRows({ ...plan, proxy: { ...base, ...p } }).map(row));""")
    new, installing, to_sign_in, signing_in, ready, starting, running, failed, credits, elsewhere = shown
    assert [r[0] for r in new] == ["Not installed", "Not signed in", "Stopped"]
    assert "from GitHub (33 MB)" in new[0][1] and [r[2] for r in new] == [["Install*"], ["Sign in (off)"], ["Start (off)"]]
    assert installing[0] == ["Installing", "12 of 33 MB", ["Cancel"]] and installing[1][2] == ["Sign in (off)"]
    assert to_sign_in[0] == ["Installed", "Version 0.4.1", []] and to_sign_in[1][2] == ["Sign in*"] and to_sign_in[2][2] == ["Start (off)"]
    assert signing_in[1] == ["Signing in", "Finish on Tinfoil's page in your browser: choose your Pro or Ultra plan.", ["Cancel"]]
    assert ready[1:] == [["Signed in", "On your Tinfoil plan", ["Sign out"]], ["Stopped", "Private sessions need it running.", ["Start*"]]]
    assert starting[2] == ["Starting", "Checking Tinfoil's enclave", ["Stop"]]
    assert running[2] == ["Running", "127.0.0.1:3301", ["Stop"]]
    assert failed[2] == ["Not running", "Tinfoil couldn't be reached (network is unreachable). Trying again by itself.", ["Try now", "Stop"]]
    assert credits[1][0] == "Signed in with API credits" and credits[1][2] == ["Sign out"] and credits[2][2] == ["Start (off)"]
    assert elsewhere[0][2] == [] and "riscv64" in elsewhere[0][1]
    assert node(PROXY + "const test = () => proxyRows({ ...plan, proxy: { ...base, step: 'sign-in', pays: '' } }, true).map((r) => row(r)[0]);") == [
        "Tinfoil proxy: installed", "Tinfoil: signing in", "Tinfoil proxy: stopped"]


def test_stopping_it_takes_a_second_click_while_sessions_run_on_it_and_a_cancel_is_no_error():
    first, second, idle, cancelled = node(PROXY + """
const press = (st, label) => { const b = all(proxyRows(st), "button").find((x) => text(x) === label); return b; };
const test = async () => {
  const running = { ...plan, proxy: { ...base, run: "running", url: "http://127.0.0.1:3301" } };
  const on = { ...running, sessions: [{ provider: "tinfoil-plan" }, { provider: "nanogpt" }, { provider: "tinfoil-plan" }] };
  const b = press(on, "Stop");
  b.attrs.onclick(); const first = [asked.length, b.textContent];
  await b.attrs.onclick(); const second = asked.splice(0); said.length = 0;
  await press(running, "Stop").attrs.onclick(); const idle = [asked.splice(0), said.splice(0)];
  api = async () => { S.proxyCancelled = true; throw new Error("Stopped, as you asked."); };
  await askProxy("sign-in"); const quiet = said.splice(0);
  api = async () => { throw new Error("No network."); };
  await askProxy("sign-in");
  return [first, second, idle, [quiet, said, S.proxyDoing]];
};""")
    assert first == [0, "Click again: stops 2 sessions"]
    assert second == [["POST", "/api/tinfoil-proxy", "stop"]]
    assert idle == [[["POST", "/api/tinfoil-proxy", "stop"]], ["Tinfoil's proxy is stopped."]]
    assert cancelled == [[], ["No network."], ""]


def test_its_panel_is_there_where_it_is_used_and_in_setup_at_the_first_start():
    assert node(PROXY + """
const other = { ...plan, config: { profiles: { private: { provider: "nanogpt" } } }, setup: "nanogpt" };
const test = () => [[plan, {}], [{ ...plan, setup_ready: false }, {}], [other, {}], [other, { run: "running", url: "http://127.0.0.1:3301" }]]
  .map(([st, p]) => Boolean(proxySection({ ...st, proxy: { ...base, ...p } })));""") == [True, False, False, True]


def test_saved_custom_provider_context_and_limit_drafts_survive_redraw():
    code = SETTINGS + KINDS_SHOWN + """
const test = () => {
  const st = state({ services: { private: "tinfoil" } }, { private: { provider: "custom", context: 256000, base_url: "https://inference.tinfoil.sh/v1" } });
  const field = (page, key) => all(page, "input").find((i) => i.attrs["data-key"] === key);
  field(modelsSection(st), "private.requests_at_once").attrs.oninput({ target: { value: "9" } });
  const next = modelsSection(st);
  const selected = (key) => chosen(all(next, "select").find((s) => s.attrs["data-key"] === key))[0][0];
  return [selected("private.provider"), selected("private.context"), field(next, "private.requests_at_once").attrs.value,
    field(next, "tee.requests_at_once").attrs.value];
};"""
    assert node(code) == ["custom", "256000", "9", ""]


def test_running_sessions_never_borrow_a_new_profiles_privacy_badge():
    code = script("KINDS", "SESSIONS", "PROVIDERS", "providerSaid", "shortModel", "sessionRuns", "sessionsSection",
                  "POST_QUANTUM", "suiteWords", "whereItWent", "TEE_CLEAR", "REPLY", "TEE_UNPROVEN", "SENT",
                  "chutesTip", "replyTip", "sentChip", "panel") + TREE + """
const about = () => null;
const test = () => {
  const session = { kind: "tee", provider: "nanogpt", models: ["TEE/model"] };
  const page = (last) => text(sessionsSection({ services: { tee: "chutes", private: "tinfoil" }, sessions: [{ ...session, last }] }));
  return [page(null), page({ t: "2026-12-31 16:40:00", sent: "tee", status: 200, model: "TEE/model" })];
};"""
    before, after = node(code)
    assert "Runs on NanoGPT" in before and "privacy unknown" in before
    assert "NanoGPT can read it" in after and "Chutes" not in before + after and "post-quantum" not in before + after
