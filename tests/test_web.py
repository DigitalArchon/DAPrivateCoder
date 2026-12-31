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
        [["nanogpt", "tinfoil", "tinfoil-plan"], "end-to-end encrypted (Tinfoil, post-quantum)"],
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
    assert said.startswith("Last checked 2026-12-21 22:01. It holds until 2026-12-26 20:19 UTC. ")
    assert "Tinfoil's V3 attestation" in said and "checked on this computer" in said and "bundle" not in said
    assert older.startswith("Last checked 2026-12-01 10:00. A session on Tinfoil")


def test_setup_asks_for_its_providers_key_alone_and_says_web_search_needs_nanogpts():
    code = script("PROVIDERS", "providerSaid", "needsSetup", "setupWhat", "searchNeedsNanogpt") + """
const test = (st) => st.what ? setupWhat(st.what) : st.search ? searchNeedsNanogpt() : needsSetup(st);"""
    base = {"config_error": "", "claude": {"path": "/usr/bin/claude"}, "key": {"stored": False}}
    assert run(code, [{**base, "setup_ready": True}, {**base, "setup_ready": False}, base,
                      {**base, "key": {"stored": True}}]) == [False, True, True, False]
    tinfoil, chutes, anthropic, own, search = run(code, [{"what": w} for w in ("tinfoil", "chutes", "anthropic", "custom")]
                                                  + [{"search": True}])
    assert "end-to-end encrypted straight to Tinfoil" in tinfoil and "partial privacy" in chutes
    assert "Standard sessions run on Anthropic, not private" in anthropic and "Only if your provider needs a key" in own
    assert "without one, sessions start with web search off" in search


def test_setup_stays_where_the_window_opened_it_and_usage_comes_last():
    """Choosing a provider in Setup whose key isn't stored yet (Tinfoil) made setup needed again, and the whole
    section moved to the top of the window; choosing NanoGPT put it back near the end. Where it goes is settled as the
    window opens, and Usage, whose list grows long, is last."""
    stubs = """
const S = { setupFirst: null };
const drawn = [];
const page = { scrollTop: 0, replaceChildren: (...c) => drawn.push(c) };
const $ = () => page;
const applyTheme = () => {}, renderTop = () => {};
const [setupSection, startSection, sessionsSection, editorSection, modelsSection, verifySection, appSection,
  usageSection] = ["setup", "start", "sessions", "editor", "models", "verify", "app", "usage"].map((n) => () => n);
"""
    code = script("needsSetup", "pageOrder", "render", "FIELDS", "fieldAt", "fieldBack") + stubs + """
const document = { activeElement: null };
const ready = { config_error: "", claude: { path: "/usr/bin/claude" }, setup_ready: true };
const test = (opened) => {
  S.setupFirst = null; drawn.length = 0;
  for (const st of opened) { S.state = st; render(); }
  return drawn.slice();
};"""
    done = {"config_error": "", "claude": {"path": "/usr/bin/claude"}, "setup_ready": True}
    tinfoil = {**done, "setup_ready": False}       # Setup's provider changed to one with no key stored
    opened_done, opened_new = run(code, [[done, tinfoil, done], [tinfoil, done, tinfoil]])
    later = ["start", "sessions", "editor", "models", "verify", "setup", "app", "usage"]
    assert opened_done == [later] * 3
    assert opened_new == [["setup", "start", "sessions", "editor", "models", "verify", "app", "usage"]] * 3


def test_usage_folded_says_what_today_and_this_month_cost():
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
    assert plain == ["", ""]


def test_start_says_what_its_kind_runs_and_settings_are_tabs_not_its_toggle():
    """Start said "Any model from NanoGPT. Choose them under Models, below.", and Models had a Private / TEE / Standard
    toggle drawn as Start's, which only chose the settings shown. Start says what the kind runs; Settings has tabs."""
    code = script("KINDS", "PROVIDERS", "providerSaid", "providerName", "shortModel", "EFFORTS", "SEARCHES",
                  "kindSummary", "SESSIONS", "seg", "tabs", "sealedInUse") + """
const h = (tag, attrs, ...children) => ({ tag, attrs, children });
const profiles = {
  standard: { provider: "nanogpt", model: "z-ai/glm-5.3", opus_model: "moonshotai/kimi-k3", fast_model: "z-ai/glm-5.3-flash",
    reasoning: "high", web_search: "best" },
  private: { provider: "nanogpt", model: "private/glm-5-3", opus_model: "private/kimi-k3-1-pro",
    fast_model: "private/deepseek-v4-1-flash", reasoning: "low", web_search: "zero-retention" } };
const test = (c) => c.summary ? kindSummary({ config: { profiles } }, c.summary)
  : c.drawn ? [seg("tee", () => {}).attrs.class, tabs("tee", () => {}).attrs.class, tabs("tee", () => {}).children[0][1].attrs]
  : sealedInUse(c.st);"""
    standard, private, drawn, *use = run(code, [
        {"summary": "standard"}, {"summary": "private"}, {"drawn": True},
        {"st": {"start": "standard", "folders": {"other": "", "list": [{"profile": "standard"}]}, "sessions": []}},
        {"st": {"start": "standard", "folders": {"other": "", "list": [{"profile": "tee"}]}, "sessions": []}},
        {"st": {"start": "standard", "folders": {}, "sessions": [{"kind": "private"}]}},
        {"st": {"start": "private"}}])
    assert standard == ("NanoGPT · z-ai/glm-5.3 · Opus: moonshotai/kimi-k3 · Quick: z-ai/glm-5.3-flash · effort high, "
                        "checks low · web search Perplexity and Kagi")      # a profile without check_effort: low
    assert private.startswith("NanoGPT · glm-5-3 · Opus: kimi-k3-1-pro · Quick: deepseek-v4-1-flash · effort low")
    assert drawn[0] == "seg" and drawn[1] == "tabs" and drawn[2]["role"] == "tab" and drawn[2]["aria-selected"] == "true"
    assert use == [False, True, True, True]


def test_a_field_keeps_the_focus_and_its_cursor_when_the_page_is_drawn_again():
    """The page is drawn anew whenever something arrives: the list of models, as the window opened, took the focus
    from the project folder being typed, and the rest of the path went nowhere; a list changed with the keyboard lost
    it too (until Nov 2026). The field drawn in the same place is given the focus back, and the cursor where it was."""
    code = script("FIELDS", "fieldAt", "fieldBack") + """
class El {
  constructor(tag, kids = [], type = "") {
    Object.assign(this, { tagName: tag, children: kids, type, focused: false });
    if (tag === "INPUT") Object.assign(this, { selectionStart: 0, selectionEnd: 0 });
  }
  matches() { return ["INPUT", "SELECT", "TEXTAREA"].includes(this.tagName); }
  contains(el) { return el === this || this.children.some((c) => c.contains(el)); }
  all() { return this.children.flatMap((c) => [c, ...c.all()]); }
  querySelectorAll() { return this.all().filter((e) => e.matches()); }
  focus() { this.focused = true; }
  setSelectionRange(a, b) { Object.assign(this, { selectionStart: a, selectionEnd: b }); }
}
// Start (a folder field, a button), then Settings (its lists); drawn again, Settings may have gained a row
const draw = (extra) => new El("MAIN", [new El("DIV", [new El("INPUT", [], "text"), new El("BUTTON")]),
  new El("DIV", [new El("SELECT"), ...(extra ? [new El("SELECT")] : []), new El("SELECT"), new El("INPUT", [], "radio")])]);
const test = ([section, index, extra]) => {
  const before = draw(false), after = draw(extra);
  const el = before.children[section].querySelectorAll()[index];
  if (el.tagName === "INPUT") el.setSelectionRange(9, 9);
  fieldBack(after, fieldAt(before, el));
  const got = after.all().filter((e) => e.focused);
  return got.map((e) => [after.children.indexOf(after.children.find((s) => s.contains(e))),
    after.children.find((s) => s.contains(e)).querySelectorAll().indexOf(e), e.selectionStart ?? null]);
};"""
    folder, effort, shifted, first = run(code, [[0, 0, False], [1, 1, False], [1, 2, True], [1, 0, False]])
    assert folder == [[0, 0, 9]]                    # the folder being typed, the cursor where it was
    assert effort == [[1, 1, None]]                 # a list changed with the keyboard
    assert shifted == []                            # a row came before it: no other kind of field is given it
    assert first == [[1, 0, None]]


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


def test_the_tab_shown_asks_for_its_list_of_models_once():
    """Settings' tab follows Start's kind until one is picked, and choosing that kind showed its tab without asking for
    its list: "Loading NanoGPT's TEE models…" stayed for good (until Nov 2026)."""
    text = APP_JS.read_text(encoding="utf-8")
    models_section = re.search(r"^function modelsSection\(.*?^}$", text, re.M | re.S).group(0)
    assert "wantModels(tab);" in models_section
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
    code = script("KINDS", "SESSIONS", "PROVIDERS", "providerSaid", "providerName", "SETUP_KINDS", "setupDone") + """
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
                       "sessions on Anthropic: change that in Settings, in each kind's tab.") and back[1] == []
    assert alone[0] == "NanoGPT is set up."
    assert own[:2] == ["Your provider is set up for Standard sessions.", [["standard", True]]]


def test_setups_own_provider_address_is_saved_by_enter_and_then_put_away():
    """Setup's address of a provider of your own, once saved, stayed with its Save, and a second Save sent no provider
    ("There's no provider called ''"); Enter in the field did nothing (until Nov 2026)."""
    code = script("KINDS", "SESSIONS", "PROVIDERS", "providerSaid", "keyName", "SETUP_KINDS", "needsSetup", "setupWhat",
                  "searchNeedsNanogpt", "check", "keyControls", "setupSection") + """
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
    code = script("KINDS", "SESSIONS", "PROVIDERS", "providerSaid", "providerName", "onPlan", "unlisted", "renderTop",
                  "notReady") + """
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
    [plan] = run(code, [{**ok, "config": {"profiles": {"private": {"provider": "tinfoil-plan"}}}, "start": "private",
                         "provider_keys": {"private": {"signs_in": True}},
                         "ready": {"private": False, "tee": False, "standard": True}}])
    assert plan == ["Private sessions need you to sign in to Tinfoil",
                    "Can't start yet: sign in to your Tinfoil plan under Settings (the Private tab)."]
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
                  "check", "editorSection") + TREE + """
const S = { drafts: {}, state: null };
const kindModels = (k) => `${k} models`;
const chipOf = (k) => h("span", {}, k);
const warningOf = () => null;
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
    code = script("listsAgain", "wantModels", "keyControls") + TREE + """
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
    code = script("ROUTES", "price", "routeRow") + labels + TREE + """
const S = { models: { standard: [{ id: "z-ai/glm-5.3", routable: true }] }, hosts: { "z-ai/glm-5.3": { hosts: [] } },
  routeHost: {}, routeFp8: {} };
const p = { provider: "nanogpt", routes: {} };
const saved = [];
let drawnAs = null;
const draw = () => { drawnAs = chosen(all(routeRow({}, "standard", p, "z-ai/glm-5.3"), "select")[0])[0][0]; };
const render = draw;
// the server's part: the route kept, and the page drawn with it before the action's promise is answered (act)
const act = (method, path, body) => { saved.push(body.route); p.routes = body.route ? { [body.model]: body.route } : {};
  draw(); return Promise.resolve(true); };
const loadHosts = () => {};
const pick = (v) => all(routeRow({}, "standard", p, "z-ai/glm-5.3"), "select")[0].attrs.onchange({ target: { value: v } });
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
  return out;
};"""
    assert node(code) == [1, 1, 1, 1, 2, 3]


def test_the_model_chosen_is_shown_as_chosen_also_where_its_choices_leave_it_out():
    """A model its provider lists, but without what the choice asks of it (tool calls; for Images, that it sees, which
    a provider of your own doesn't say): the list showed its first choice as if that were the one chosen."""
    code = script("KINDS", "SESSIONS", "PROVIDERS", "ROLES", "providerSaid", "modelsSection") + TREE + """
const S = { tab: "standard", models: { standard: [{ id: "stub/alpha", tools: true, vision: null },
  { id: "stub/eyes", tools: true, vision: null }, { id: "stub/talks", tools: false, vision: null }] }, modelsError: {},
  modelsLoading: {}, hosts: {}, customUrl: "" };
const wantModels = () => {}, routeRow = () => null, providerRows = () => [], contextRows = () => [], searchPart = () => null;
const chipOf = () => null, warningOf = () => null, serviceOf = () => "", tabs = () => null, providerName = () => "your provider";
const modelLabel = (m) => m.id, act = () => Promise.resolve(true), render = () => {}, loadModels = () => {};
const profile = (fields) => ({ kind: "standard", provider: "custom", model: "stub/alpha", opus_model: "stub/alpha",
  fast_model: "stub/alpha", vision_model: "", reasoning: "low", web_search: "off", context: 200000, ...fields });
const test = () => [{ vision_model: "stub/eyes" }, { model: "stub/talks" }, { opus_model: "stub/gone" }, {}].map((fields) =>
  all(modelsSection({ start: "standard", config: { profiles: { standard: profile(fields) } } }), "select").slice(0, 4).map(chosen));"""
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


def test_one_folder_chooser_at_a_time_and_a_fold_is_kept_only_as_the_user_leaves_it():
    text = APP_JS.read_text(encoding="utf-8")
    assert text.count('once("choose", () => guarded(async () => {') == 2 == text.count('api("POST", "/api/choose-folder"')
    assert "if (e.target.open !== open) S.verifyOpen = e.target.open;" in text
