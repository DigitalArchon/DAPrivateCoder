# DA Private Coder

Claude Code on NanoGPT's end-to-end encrypted private models.

> **Beta.** DA Private Coder is beta software: expect rough edges, and use it at your own risk.

DA Private Coder runs Claude Code, in a terminal or in VSCodium and VS Code, on NanoGPT's Private
Mode models. Every request Claude Code makes is sealed on your computer to a Tinfoil enclave whose
attestation was checked first; NanoGPT only relays ciphertext. Plain `claude` keeps running as
usual, on Anthropic's models.

Its window, one dashboard, sets it up (your NanoGPT key, the switch for your editor and which folders it covers),
chooses the models and how Claude Code searches the web, checks the enclave, opens Claude Code in a
folder, shows each session running on it and where its last request went, and what each request
cost, never what was said. **Claude Code runs on DA Private Coder only while it is open**: once you
quit it, nothing more is sent. Closing its window keeps it open in the tray (see
[While it's open](#while-its-open)).

A private session can also run on **Tinfoil** directly, with your Tinfoil key: the same kind of
attested router, checked with Tinfoil's V3 attestation on your computer, every request sealed
post-quantum on your computer and sent straight to Tinfoil over a connection pinned to the
enclave's attested key (preliminary; see [Tinfoil and Chutes](#tinfoil-and-chutes-preliminary)).
With a Tinfoil Pro or Ultra plan, it can use the plan's allowance instead: you sign in, with no key.

For convenience it also runs Claude Code on models with less privacy, and says so wherever you
choose them: NanoGPT's TEE models, each enclave attested before anything is sent to it; Chutes'
`-TEE` models, end-to-end encrypted to an attested Chutes instance, with partial privacy
(preliminary); and standard models of NanoGPT, Chutes, OpenRouter, Anthropic or another
OpenAI-compatible provider, in the clear (see [TEE and standard sessions](#tee-and-standard-sessions)).
`claude-private` is only ever private.

## What is private, and what isn't

- **Sealed:** everything Claude Code sends to the model: your prompts, the files and command
  output it reads, and images (for a model that can't see, a private model describes them).
- **Checked before anything is sent:** the enclave's hardware report (AMD SEV-SNP or Intel TDX),
  checked against Sigstore's record of Tinfoil's router release, again every five minutes (the time
  the computer slept included), every fetch of it over https only, redirects included. Sealed with
  X25519 (not post-quantum) until NanoGPT's relay offers Tinfoil's newer attestation. A reply
  must come back sealed by the enclave and marked as Private Mode, or it is refused. A private model
  NanoGPT has retired is refused before anything is sent.
- **NanoGPT sees:** your account, which model, when, how much, and how many tokens.
- **The prompt cache is yours:** each session's cache key is a secret of its own, inside the seal,
  so no one else (NanoGPT included) can probe it.
- **Switched off in a session:** Claude Code's telemetry, error reports, auto-updates, `/feedback`,
  `/bug` and `/share`, release notes, claude.ai's connectors, WebFetch's check of each site with
  Anthropic, and Anthropic's web search (DA Private Coder has its own, below).
- **Not covered:** web searches (see [Web search](#web-search)), and what Claude Code's tools do on
  your computer. WebFetch fetches pages itself (the site sees your address; an address that names
  this computer or you, or holds a secret, is refused before it's fetched, as a search is), Bash runs
  what it runs, and MCP servers you've added talk to whoever they talk to.

All of this is a private session's. A TEE session's prompts are read by NanoGPT's gateway, and a
standard session's go in the clear to its provider and the model's host: see
[TEE and standard sessions](#tee-and-standard-sessions).

Every service the app talks to, what each is sent and what never leaves, the keys, what is kept on
your computer and what the app can't protect you from are set out in
[Security and privacy](docs/security-and-privacy.md). To report a vulnerability, see
[SECURITY.md](SECURITY.md).

## Getting started

You need x86-64 Linux with GLib 2.80 or newer (Ubuntu 24.04, Mint 22, Debian 13, current Fedora and
Arch), Claude Code (the CLI, or the Claude Code extension of VSCodium or VS Code, whose own Claude
Code is used), and an API key with credit: NanoGPT's (Private Mode is paid per use), or one of
Tinfoil's, Chutes', Anthropic's or another provider's.

1. Download `DAPrivateCoder-<version>-x86_64.AppImage`, make it executable, and open it.
   The window needs WebKitGTK 4.1 (`sudo apt install gir1.2-webkit2-4.1`, `sudo dnf install
   webkit2gtk4.1`, `sudo pacman -S webkit2gtk-4.1`); without it, it opens in your web browser.
2. In **Setup**: paste your NanoGPT key (or use DA Vibe Manager's). Or choose another **Provider**
   there and paste its key alone: Tinfoil runs Private sessions, Chutes TEE ones (its `-TEE`
   models), Anthropic, OpenRouter or a provider of your own Standard ones. Web search goes through
   NanoGPT, or to Tinfoil if you choose that, so without that one's key sessions start with it off.
3. **Start Claude Code**: choose a folder, and open it in a **Terminal**, **VSCodium** or
   **VS Code**. **Private** is the default. Check **Who can read it** before choosing TEE or Standard.
   To type `claude-private` in a terminal yourself, **Install** the terminal commands (optional).
4. **Running now** shows the provider and models each session started with. Changing the settings
   for future sessions leaves these details alone. The privacy mark comes from the recorded request.
   Local refusals appear separately. A session without a recorded request has no verified privacy mark.

In a session, `/status` shows the base URL as `http://127.0.0.1:…`: that is DA Private Coder.
`/model` offers the profile's models (Sonnet is GLM-5.3, Opus Kimi K3.1 Pro, Haiku DeepSeek V4.1 Flash) and
the other models NanoGPT's Private Mode offers now. The model Claude Code shows is the one that runs:
one a session won't send to (a Claude model in a private session, say) is refused, saying why, and
never swapped for another; Claude Code then keeps the model it had.

**Auto mode** works in every session. Claude Code checks each action that needs it with the session's
default model (GLM-5.3 unless you chose another), on this computer and through DA Private Coder like
every other request of the session, never on Anthropic's servers. A check is a request of its own
(mostly from the prompt cache) and takes a few seconds.

A conversation you began in Claude Code as usual and take up again on DA Private Coder (`--resume`,
or reopening it in the editor) goes on with the session's models. When it summarises itself, Claude
Code first asks for the Claude model it began on: that is refused, nothing is sent, and the summary
is made by the session's own model. **Running now** says so.

## In your editor

In VSCodium and VS Code you choose per folder: some folders' Claude Code uses DA Private Coder, and
the rest stay normal Claude Code, on Anthropic's servers with your own settings. The window's
**Claude Code in VSCodium and VS Code** section has:

- a **Turn on** / **Turn off** switch for each editor;
- the list of **Folders** that use DA Private Coder, each set to Private, TEE or Standard, with the
  folders inside it (**folders inside too**) or on its own. **Add** puts a folder on the list (as
  Private, with the folders inside it), and **×** takes it off;
- **All other folders**: normal Claude Code by default, or one of the three kinds.

Opening a new folder from **Start Claude Code** turns on folder rules in that editor. The rule
covers the folder and its Claude Code worktrees. If the folder already includes its descendants,
the window asks before changing their profile. More specific folder rules still apply. Before
removing a rule, check the preview. The nearest applicable parent takes precedence over
**All other folders**.

The switch is for the whole editor, because the extension reads its process wrapper
(`claudeCode.claudeProcessWrapper`) only from your user settings. When it's on, DA Private Coder's
`claude-editor` starts every Claude Code session in that editor and runs it as its folder's setting
says. A session in a folder set to normal Claude Code is exactly what the editor would have started
on its own, with nothing of DA Private Coder's in it, whether DA Private Coder is open or not.

A conversation that is already open keeps the setting it started with. If its folder's setting
changes, or the editor is turned off, it stops at its next request and says why. Open a new
conversation (a new Claude Code tab) to use the new setting. **Running now** shows which sessions
will stop.

## While it's open

DA Private Coder runs Claude Code only while it is open (its window, or `daprivatecoder --browser`).
Closing the window doesn't close it where your desktop has a tray: it stays there, its sessions keep
working, and the first time a notification says so. Its tray icon opens the window again (as does
launching it again), and **Quit**, in its menu or at the top of the window (clicked twice while
sessions run on it), closes it. Without a
tray (GNOME without the AppIndicator extension, say), closing the window quits. Where the desktop would
show a tray icon but the AppIndicator library it needs isn't installed (KDE on CachyOS, say), a
notification says so once, with the package to install for one.

Once it has quit, every session on it stops at its next request, saying "DA Private Coder is closed,
so nothing was sent", and a reply already under way stops where it is; opened again, each goes on
where it was. **Quit** ends it at once, whatever it is still waiting on.

Nothing in it waits for good: a keyring that hasn't answered in two seconds (locked, its password
prompt unseen) is taken as locked, and asked again once you unlock it. A locked keyring is asked for
its password only when you do something that needs a key (a session's request, a command, a change
in the window), one prompt at a time, never by the window's own look at what is set up; a folder on
a network share that hasn't answered in ten seconds is said to be gone, holding up nothing else; and each check in
**Enclave checks** has a **Stop**. `claude-private` in a terminal doesn't
start at all while it's closed, and the editor's Claude Code in a folder chosen for it says so in the
conversation. Nothing reaches NanoGPT without it open.

A request NanoGPT or the provider refuses is said as it is: an empty balance as "your balance
with NanoGPT is too low for this request", which Claude Code doesn't ask again (it would ten times, calling
it a temporary server-side issue); a busy or failing provider, it does.

## Models and cost

Chosen in the window (**Settings**, Private), or in `~/.config/daprivatecoder/config.toml`:

| Role | Model | Input | Cached input | Output |
|---|---|---|---|---|
| Default, `/model sonnet` | `private/glm-5-3` | $1.89 | $0.47 | $6.04 |
| `/model opus` | `private/kimi-k3-1-pro` | $4.20 | $0.42 | $21.00 |
| `/model haiku`, background tasks, describing images | `private/deepseek-v4-1-flash-1214` | $0.37 | $0.05 | $1.47 |

Prices are per million tokens, in December 2026, with NanoGPT's 5% Private Mode markup; the window
shows today's. Kimi K3.1 Pro and DeepSeek V4.1 Flash see images, while GLM-5.3 has them described.
Kimi K3.1 Pro took the place of Kimi K3 (`private/kimi-k3`), which NanoGPT stopped offering on
November 11 2026. A settings file that names a model keeps it: if yours says `private/kimi-k3`, the
window shows it as no longer listed, and a session refuses it before anything is sent, naming the
models NanoGPT offers. Choose another under **Settings**. The same goes for
`private/deepseek-v4-1-flash`, whose place its December build, `private/deepseek-v4-1-flash-1214`, took
in December 2026.

Claude Code sends the whole conversation with every request; what repeats comes from the prompt
cache, at the cached price. **Usage** in the window shows each request's tokens and cost. Ignore
Claude Code's own `/cost`: it doesn't know these models' prices.

**Effort** in the window (`reasoning` in the file) is how hard the models think as each session
starts: low, medium, high or max; medium by default for Private sessions, low for TEE and Standard
ones. In a test of GLM-5.3 on four coding tasks (November 2026, each twice at each level, scored by
tests the model never saw), low and high passed every test, and high took about four times as long. A
settings file keeps the effort it names. In a session, Claude Code's own effort
changes it: the Effort control of the editor's Claude Code, or `/effort` (and `--effort`) in a
terminal. A private model is given the level Claude Code shows, in the form its family takes, as
NanoGPT's own Private Mode client gives it. A TEE or standard model gets the nearest of the levels its
provider lists for it, the higher of two as near; one that refuses a level, naming those it takes, is
asked again with one.

**Checks** in the window (`check_effort` in the file) is how hard the default model thinks when it
checks an action in auto mode, apart from the session's effort, which doesn't reach those checks:
low by default. (On an Anthropic-compatible provider, Claude Code's requests go as they are, and it
isn't used.)

**Context** in the window (`context` in the file) is where Claude Code compacts the conversation
(summarises it, and goes on): 200K by default, which is what Claude Code assumes for models it
doesn't know, or 400K, or 1M, what NanoGPT lists for GLM-5.3 and DeepSeek V4.1 Flash (Kimi K3.1 Pro:
262K). Claude Code sends the whole conversation with every request, so a bigger one costs more each
time, even from the cache: at 1M, about $0.30 a GLM-5.3 request. The window says so if a model of the
profile holds less than the size chosen.

**Limits** in the window (`requests_at_once` and `requests_per_minute` in the file) is how many
requests go to the provider at once, and in any minute. More wait for their turn on your computer.
Without that, a provider refuses what is over its limits, and Claude Code stops working after about
ten refusals in a row, which a few subagents soon bring on. Left empty (`"auto"`), the limit is the
provider's own where it is known: for a Tinfoil plan, 5 at once and 30 a minute, which is what Tinfoil
allowed on Pro in December 2026 (it publishes no figures; set your own if your plan allows more). For
the other providers none is known, so there is none unless you set one. `0` is no limit. All sessions
on this computer that use the same provider count together, each held to its own profile's limits, and
a change holds for running sessions too. A request the provider refuses for its rate all the same
(another program on the same account, say) is asked again once it may be. After four minutes' wait
Claude Code is told to ask again. **Usage** has a **Wait** column. In a narrow panel, expand a
model to see its time, wait and token counts.

Each model's reasoning shows as Claude Code shows Claude's thinking (collapsed in the editor; Ctrl+O
in a terminal), unless Claude Code's thinking is off. With it off, a private model reasons as little as
it can: GLM-5.3 and Kimi K3.1 Pro, which always reason, at low; DeepSeek V4.1 Flash and Gemma not at
all. A TEE or standard model still reasons then, at its effort. As
with Claude, what Claude Code sends back of it goes to the model with the rest of the conversation.
A provider that won't take it back is asked again without it, from then on (the log says so). It
never goes to a Claude model: Anthropic's API takes only its own thinking.

A model that sees images (Kimi K3.1 Pro, DeepSeek V4.1 Flash) gets them as they are. Only one that
doesn't (GLM-5.3) has them described, by the **Images** model, also a private one. It is the same on
every provider, by the provider's own list of what its models can do; a model newer than the list
the session has is looked up again first, and while the list can't be read, nothing is sent and Claude
Code asks again.

## Tinfoil and Chutes (preliminary)

Both are built after SealedLore's, and labelled preliminary.

- **Tinfoil** (Settings → Private → Provider: Tinfoil, and your Tinfoil key): every model on Tinfoil
  is end-to-end encrypted, with the highest privacy. Before anything is sent, its router is checked
  with Tinfoil's V3 attestation: a document `inference.tinfoil.sh` serves for a fresh number of the
  app's, verified on your computer by Tinfoil's own verifier (in the AppImage; from source, see
  [Running from source](#running-from-source)), with nothing fetched from anywhere else. The
  connection is pinned to the TLS key it proves, and each request is sealed (EHBP) post-quantum, to
  the router's attested ML-KEM-768 with X25519 key. Its list of models and its attestation need no
  key; **Enclave checks** can check it now, and say which key each request is sealed with.
- **Tinfoil on your Pro or Ultra plan** (Settings → Private → Provider: Tinfoil subscription): the same
  models, paid by the plan's allowance instead of API credits. Tinfoil gives that only to a sign-in
  through a program of its own, [Tinfoil's proxy](https://github.com/tinfoilsh/tinfoil-proxy), which
  isn't part of this app. The **Tinfoil proxy** panel sets it up and runs it:
  - **Install** downloads version 0.4.1 from GitHub (33 MB) and keeps it only if its SHA-256 is the one
    the app was checked with. The same file where you installed it yourself is used as it is.
  - **Sign in** opens Tinfoil's page in your browser: choose your plan there. A sign-in that pays with
    API credits isn't used. Signing out signs out a Tinfoil proxy of your own too: they share one
    sign-in.
  - **Start** enables automatic startup while a profile or an open session uses the plan. **Stop**
    disables it and blocks the next request. The proxy also shuts down when the last profile and
    session stop using the plan, or you quit. **Stopping** means exit is still pending.
    **Other programs on this computer can use your plan while the proxy runs.** It listens on
    `127.0.0.1:3301` or the next available port.
  - **Check now** checks the router used by the current proxy. A restart requires a fresh check,
    even at the same port. Switching between Tinfoil billing methods keeps your model choices.

  Each request is still sealed on your computer, to the router the app checks itself through the
  proxy, so the proxy can't read it. Requests keep to the plan's limits, 5 at once and 30 a minute
  on Pro (**Limits**, above). When the allowance is used up, the session says when it resets; nothing
  is charged to API credits.
- **Chutes** (Settings → TEE → Provider: Chutes, and your Chutes key): its `-TEE` models are
  end-to-end encrypted to one Chutes instance, with **partial privacy**: each instance's Intel TDX
  quote, for a number of ours, must bind the key the request is sealed to (ML-KEM-768), NVIDIA must
  vouch for its GPUs, and its VM image must be one Chutes publishes; the reply streams, each piece
  held to its number. Why partial: the program that makes and holds the key (Chutes'
  `chutes-aegis.so`, a closed binary) is admitted by Chutes' signature, not measured. In a standard
  session on Chutes, its other models go in the clear, and its `-TEE` ones are still sealed.
- **Recognised by the address**: a provider of your own typed with Tinfoil's or Chutes' address is
  treated as Tinfoil or Chutes, with the same sealing and the same key rules.
- **Three levels**: highest (NanoGPT's `private/` models, Tinfoil's), partial (NanoGPT's `TEE/`
  models, Chutes' `-TEE` ones), none (every other). A session moves only to a model at its own level
  or higher, whatever asks for it (Claude Code's own background models included): once it has used
  a `private/` model, a Chutes model is refused, in words.
- **Keys**: Tinfoil's key goes to `inference.tinfoil.sh` alone; a Chutes key to Chutes' three hosts
  alone (`llm`, `api` and `claude.chutes.ai`), the one exception to a key going only to the address
  it was stored for.

More in [Security and privacy](docs/security-and-privacy.md#three-levels-of-privacy-and-the-move-rule).

## TEE and standard sessions

Neither is end-to-end encrypted on NanoGPT (a Chutes `-TEE` model's requests are: above). The
window warns of it where you choose one, and **Usage** marks each request: sealed, sealed (Chutes,
partial), TEE (with its reply's check), or clear.

**TEE** sessions run NanoGPT's `TEE/` models (by default GLM-5.3, Kimi K3 for `/model opus`, and
GLM-5.3 Flash for quick tasks and images). Before anything is sent to one, its enclave is attested,
and again every 15 minutes, the time the computer slept included: its Intel TDX quote is verified up
to Intel's root (every certificate in its chain one allowed to issue it), with Intel's revocation
lists and TCB ratings, and its GPUs' evidence by NVIDIA's attestation service, all bound to a nonce
of this session's (DA Toolkit's verifier, which every DA app carries). An enclave that doesn't hold gets nothing, nor does one
whose evidence can't be read or whose attestation isn't done within three minutes. A new NanoGPT key
drops the attestations made with the old one: each model is attested again with it.

Each reply is then checked against the record NanoGPT keeps of it, signed by an attested key: the
record's hash of the reply must be that of the exact bytes that came (since December 2026 NanoGPT
takes the price RedPill charged out of each reply after it was signed: the app works that price out,
asking nobody, and puts it back first, which proves nothing else was changed), and the signed receipt
RedPill's gateway keeps of it must hold too, under the attested keys: for this reply, served after this
request was sent (so not an earlier reply handed back), and the gateway's word that the machine the
reply came from was verified. The receipt's time is held to this computer's clock, give or take five
minutes, so a clock that is far out makes replies fail their check. The check comes once the reply has reached Claude Code: it
never holds a reply up or changes it. A TEE **Images** model's description of an image (for a model
that can't see) is a reply too, checked the same way. **Usage** and **Running now** mark each TEE
request, and each image a TEE model described, with what it found; hovering over a mark says what in
it is the gateway's word, whether the reply's receipt was read, and that what was sent passed NanoGPT
in the clear:

- **reply verified**: the record is of the reply that came, byte for byte, and its receipt holds;
- **reply signed**: signed by the attested key, but NanoGPT rebuilds this model's replies, so the
  text can't be compared;
- **⚠ reply not verified**: no record of the reply could be read (Chutes, which answers some models,
  keeps none), or NanoGPT changed it and whether that was only the price couldn't be told, so nothing
  shows it came from the attested enclave. A record that comes with no receipt the app can read is
  marked so too: only the receipt says when the reply was served, and that the model's own enclave
  answered;
- **⚠ reply check failed**: the reply doesn't match its record, or its receipt doesn't hold (another
  key, another reply, one served before this request was sent). The enclave is attested again before
  anything more is sent to that model.

A request is shown to have reached the attested enclave only by its reply: **Running now** says it
was received by the attested TEE only when its reply is verified or signed, and one with no reply to
check (refused, stopped or cut short) is marked **TEE ⚠ not shown to reach the enclave**. NanoGPT
routes each request, and only a record the attested key signed shows the enclave received it.

Most of NanoGPT's TEE models attest only in part, which **Enclave checks** in the window (and
`daprivatecoder check --profile tee`) says, beginning with what was attested; the ⓘ beside a model
says what was found and what each shortfall costs. For a model RedPill
serves, that is RedPill's gateway (**TEE gateway attested**), which passes each request on to the
machine that runs the model: that machine is the gateway's word, in each reply's receipt, and this app
doesn't check it ("the model's own enclave unchecked"). The GPU evidence in NanoGPT's report is made
for this session's nonce, but the gateway's quote doesn't commit to it, so the GPUs may be another
machine's ("GPUs not tied to the quote"). Beside a model's own attestation, the gateway's own report
is asked for too, where NanoGPT has one (every model the gateway serves, since November 10 2026): its
quote binds all the gateway's keys, those that sign each reply's record and its receipts, to another
nonce of this session's. Where there's none, the receipts' keys aren't in the quote, and **Enclave
checks** says so: the record's tie to the attested enclave holds, but a receipt's word rests on
NanoGPT, not on the hardware. A model whose own attestation NanoGPT can't give for this session's
nonce (relayed from Chutes for another, or too slow) is attested through the gateway alone instead,
and falls short of GPU evidence too. Models Chutes answers (Kimi K3 among them) have each of their
instances attested (**TEE attested**): Chutes signs no replies, so nothing shows which instance
answered, and theirs show as not verified, unless RedPill's gateway answered in its place. Where the
gateway answers some of their requests (GLM 5.1 and 5.2, Kimi K2.6), it is attested too, and they are
partly verified, like the gateway's own models; if NanoGPT couldn't give the gateway's report just
then (an outage, a rate limit, an answer that can't be read), **Enclave checks** says "RedPill's
gateway unchecked". Receipt keys that say no time they expire, or one that isn't a whole number, are
left unused ("receipt keys expired"); only keys past the time they say are refused. The Tinfoil-hosted `TEE/` models are
refused: NanoGPT can't attest them for a fresh nonce.

What an attestation doesn't prove: which software the enclave runs (no measurement is compared with a
published one: it shows genuine, current hardware holding a live key bound to this session's nonce,
not what runs on it), or what was sent (the record hashes the request as NanoGPT forwarded it, which
this app can't reproduce). And either way, **NanoGPT's gateway reads every prompt and reply in the
clear**: the enclave protects them from the host that runs the model, not from NanoGPT. A TEE session
never sends to a model in the clear: a request for one is refused, saying so.

**Name the provider behind each TEE reply** (in **Enclave checks**, off by default) shows who ran
the model beside the reply's mark, "TEE, reply verified · run by Phala" say, from RedPill's public
record of the gateway's session with that machine, which the receipt names by its hash: the record
is believed only if it is that one. It connects to api.redpill.ai directly, not through NanoGPT, so
RedPill sees this computer's internet address and that one of its models was used around then. Only
the session's id is sent, never your messages or your key; it is one small download a model an hour,
and never for models Chutes serves. What it names is RedPill's word. Sessions already running follow
the switch from their next reply. How each check works, and what each leaves to someone's word:
[Security and privacy](docs/security-and-privacy.md#tee-sessions).

**Standard** sessions run any model of their provider, **in the clear** to it and to the host that
runs the model:

- **NanoGPT** (with your NanoGPT key), **Chutes** (with a Chutes key; its `-TEE` models still
  sealed), **OpenRouter** (with an OpenRouter key), **Anthropic** (with
  an Anthropic key: every request goes to api.anthropic.com as Claude Code wrote it, never
  translated, Claude Code's own model names included), or **another provider** with an
  OpenAI-compatible API or an Anthropic-compatible one (its address: https, or http only on this
  computer or your network; for an Anthropic-compatible one, the address you would give Claude Code
  as `ANTHROPIC_BASE_URL`, and Claude Code's requests go to it as they are; a key if it needs one). Each key is in your keyring, set in the window, and goes only
  to the address it was set for: change the address to another server, or from https to http, and
  the key is asked for again. A user name
  and password written into the address (`https://user:password@host/v1`) are kept in your keyring
  too, not in the settings file, and nothing the app shows or logs names them. Over plain http to
  another machine on your network, where anyone on it could read them, neither goes until you say
  yes where the window asks (Settings, Standard; No is the default, and a No is kept): a key that
  went there with an earlier version is held back too, until you do.
- **The host** beside each model (NanoGPT and OpenRouter): **Any host**, the provider's own choice (on
  NanoGPT, what a subscription covers), or the fastest, the cheapest, the quickest to answer, or a host you
  pick from the provider's list, with its precision, price and speed; FP8 or better by default.
  **On NanoGPT a host you choose is paid per use, even for a model your subscription includes.**
- On NanoGPT, every standard model goes to NanoGPT's Anthropic endpoint as Claude Code wrote it, nothing
  translated: less Claude Code's `metadata` and its thinking setting (given one, NanoGPT runs a model
  as its `:thinking` variant, which reasons at length whatever the effort; the effort decides, as
  before), with images described for a model that can't see and the host chosen beside it.
  On OpenRouter or another OpenAI-compatible provider, Claude Code's requests are translated.
- A Claude model (`anthropic/…`) goes to the provider's Anthropic endpoint as Claude Code wrote it.
  A name of Claude Code's own (`claude-opus-…`) is refused, so nothing goes to Claude unless you pick
  it that way; only its quick background work under a Haiku name goes to the profile's quick model.
- A `private/` model you pick with `/model` in a standard session is still sealed, and a `TEE/` one
  on NanoGPT attested; once a private model has been used, nothing more of that session goes in the
  clear.

Both kinds have their own models, effort and web search (**Settings for each kind of session** in
the window, side by side; a tab for each in a narrow one), and start from the window, a folder chosen for them in
the editor, or `daprivatecoder claude --profile tee` (or `standard`) in a terminal.

## Web search

Claude Code's own web search runs on Anthropic's servers, so DA Private Coder gives it one of its
own. **A search company reads every query**, whichever you choose. **Web search**, in **Settings for
each kind of session**, sets it for each kind:

| Choice | Who reads the query | What they keep | Key |
|---|---|---|---|
| Linkup (the default for Private and TEE) | NanoGPT and Linkup | Nothing: zero data retention. It finds less. | NanoGPT |
| Tinfoil and Exa (about $0.05 each) | Exa, which isn't told who asked | Nothing: zero data retention, by Tinfoil's documentation | Tinfoil |
| Perplexity and Kagi | NanoGPT, and Perplexity (to learn things) or Kagi (to find sites) | Up to their own policies: not zero data retention. The best results. | NanoGPT |
| Off | — | — | — |

Without that key stored, a session starts with web search off, and says so. A session keeps the choice
it started with; a change in the settings is for new ones.

**Tinfoil and Exa** is the most private of them. Each query is end-to-end encrypted to Tinfoil's own search
server, an enclave checked on this computer before anything goes to it, so Tinfoil can't read it
either: it sees your account, when you searched and what it cost. The enclave takes out what looks
like personal details, then asks Exa. It needs a Tinfoil **API key**, added in **Setup** once a kind
of session searches there, whatever your sessions run on: signing in to a Pro or Ultra plan doesn't
cover searches, though both include API credits each month that a personal key uses. A search costs
about $0.05, charged even when it fails there. A failed search with Linkup or Tinfoil isn't tried
anywhere else.

Whatever the choice, Claude Code asks you before each search and shows you the query (an earlier
"don't ask again" doesn't skip it); a query that names this computer or you (your login, real name,
host name, home folder, an e-mail, MAC or private IP address) or holds a secret (an API key, a token,
a private key, a password in an address, a long random string) is refused before it goes, read as the
search provider reads it, without characters no one can see; and a session makes at most 40
searches. With Perplexity and Kagi, a provider that fails on NanoGPT's side is replaced by Valyu, and if
your NanoGPT account requires zero data retention, by Linkup; the result tells the model which ran.
Results are untrusted: text in them that looks like instructions to the model is named in the result
(which you see too), and hidden text is taken out before the model reads them. Nor can they speak
for the app: its marker, "[DA Private Coder", is rewritten in them (and in an image's description)
as `[untrusted "DA Private Coder"`, which the model is told is never the app.

The address of every page WebFetch reads is checked the same way before Claude Code fetches it, by
a hook DA Private Coder gives the session: one that carries this computer's names, an e-mail, MAC or
private IP address or a secret in its path, query or subdomains is refused, and Claude Code is told
why.

## Commands

**Install** in the window puts these in `~/.local/bin`, as small scripts that run the AppImage where
it is (they follow it when it moves). They are only for typing in a terminal: the window opens
Claude Code without them, and the editor runs a script of its own (`claude-editor`). Each Claude Code
session needs DA Private Coder open.

| Command | What it does |
|---|---|
| `daprivatecoder` | The window (`--browser`: in your web browser) |
| `claude-private [args]` | Claude Code on the private profile; any of `claude`'s arguments work |
| `daprivatecoder claude [--profile NAME] [args]` | Claude Code on a profile: `tee` and `standard` aren't end-to-end encrypted |
| `daprivatecoder editor on\|off\|status [vscodium\|code] [--profile NAME\|usual]` | The switch for Claude Code in the editor; with `--profile`, how any folder not chosen runs |
| `daprivatecoder editor folder PATH private\|tee\|standard\|usual [--only]` | How Claude Code in the editor runs in a folder and the folders in it, or, with `--only`, in that folder alone |
| `daprivatecoder key set\|clear\|status [--provider chutes\|tinfoil\|openrouter\|anthropic\|custom]` | An API key, in your keyring (GNOME Keyring or KWallet): NanoGPT's unless said |
| `daprivatecoder tinfoil-plan sign-in\|sign-out\|status` | A Tinfoil Pro or Ultra plan's sign-in, for private sessions on it, and whether Tinfoil's proxy runs |
| `daprivatecoder check [--profile NAME]` | Attest the enclaves (a TEE profile's models too); list the models, their prices, and any your profile uses that are gone |
| `daprivatecoder log [-n N]` | The last requests and searches: model, sealed or not, tokens, cost |
| `daprivatecoder status` | What is set up here |
| `daprivatecoder check-telemetry` | What it can see in a running copy that could send telemetry: a switch set, an off switch missing, known telemetry code loaded (see [No telemetry](docs/security-and-privacy.md#no-telemetry)) |

In `claude -p` (no one to ask), the web search tool runs only if you allow it:
`--allowedTools mcp__daprivatecoder__web_search`.

## Limits

- A private profile only takes `private/` models, and a TEE one `TEE/` (or private) ones; a settings
  file that says otherwise doesn't load, and the window won't save one.

## How it works

`claude-private` (with DA Private Coder open) makes the proxy's socket on 127.0.0.1, at a free port, and starts the proxy
(`daprivatecoder serve`) with it and a random token for the session. It then becomes Claude Code,
pointed at the proxy with environment variables and the same values in `--settings`, which outrank
any settings file but the managed ones. With web search on, it also gives Claude Code the search
server (`daprivatecoder search-server`, an MCP server). The proxy goes when Claude Code does. The
editor's switch names `claude-editor` (`~/.local/share/daprivatecoder/editor/`), which does the same
with the extension's own Claude Code in a folder chosen for it, and runs it as usual in any other.

The proxy takes Claude Code's Anthropic requests and, for a private model, turns them into chat
completions. Each is sealed with EHBP (HPKE X25519 and AES-GCM) to the attested enclave's key and
sent through NanoGPT's relay; the replies come back as Anthropic events. A TEE model's are translated
the same way and sent through NanoGPT once its enclave has attested; a standard model's go to its
provider, with the host chosen for it (on NanoGPT, to its Anthropic endpoint, untranslated); a Claude
model's to the provider's Anthropic endpoint as they are, and on Anthropic every request, never
translated. Before each one, the proxy asks whether it may: DA Private Coder holds a lock while it's open,
which ends with it however it ends, and a session the editor started reads the editor's switch and
its folder's choice (`~/.config/daprivatecoder/editor-folders.json`). The session's token is in a
`--settings` file only you can read (`~/.local/state/daprivatecoder/sessions/`, gone with the session),
not on Claude Code's command line, which every user of the computer can see. The Private Mode client, the TEE verifier, the routes and the translation come from DA Vibe
Manager, after DAToolkit and SealedLore.

The window is a small local web page (served on 127.0.0.1 with a token for each launch) shown with
your system's GTK and WebKitGTK, as DA Vibe Manager's is. In a web browser, it's opened on a one-time
code, which the page exchanges for the token once, within two minutes, and only for a program of
yours: the token itself is on no command line, which every user of the computer can read. A link or
file dropped on the window doesn't load in its place.

## Running from source

```sh
uv venv --system-site-packages     # the window uses the system's PyGObject (python3-gi)
uv sync
uv run python tools/install_tinfoil_v3.py   # Tinfoil's V3 verifier, for Tinfoil directly (uses pip)
uv run daprivatecoder              # the window
uv run pytest
```

Tinfoil's V3 verifier (tinfoil 0.16.1) can't share a process with the tinfoil 0.15.0 that NanoGPT's
relay still needs, so the tool installs it, checked by its hash, in a folder of its own
(`~/.local/share/daprivatecoder/tinfoil-v3`), and checks it on a recorded document before putting
it in place. Without it, a session on Tinfoil sends nothing and says so.

## Building the AppImage

Reproducibly, with rootless Podman: `packaging/build-appimage.sh check` builds it twice from the
committed source and compares. See [packaging/README.md](packaging/README.md).

## Uninstall

In the window: **Turn off** each editor, and **Remove** the keys. Then delete the AppImage,
`~/.local/bin/claude-private`, `~/.local/bin/daprivatecoder`, `~/.local/share/daprivatecoder` (the
editor's script), and if you like `~/.config/daprivatecoder` (the settings and the editor's folders)
and `~/.local/state/daprivatecoder`.

Licence: AGPL-3.0-or-later.
