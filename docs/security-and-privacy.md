# Security and privacy

How DA Private Coder handles your security and privacy: what leaves your computer and who gets it,
what is checked and how, what is kept on your computer, and what the app can't protect you from.
It describes the app as it is now (December 2026). The [README](../README.md) says how to use each
part; this says what each part does, and what it doesn't. To report a vulnerability, see
[SECURITY.md](../SECURITY.md).

## Contents

- [In short](#in-short)
- [Who the app talks to](#who-the-app-talks-to)
- [The network rules](#the-network-rules)
- [Keys and passwords](#keys-and-passwords)
- [How a session runs: the proxy](#how-a-session-runs-the-proxy)
- [Three levels of privacy, and the move rule](#three-levels-of-privacy-and-the-move-rule)
- [Private sessions](#private-sessions)
  - [On Tinfoil, directly (preliminary)](#on-tinfoil-directly-preliminary)
  - [On a Tinfoil Pro or Ultra plan (preliminary)](#on-a-tinfoil-pro-or-ultra-plan-preliminary)
- [TEE sessions](#tee-sessions)
  - [On Chutes (preliminary)](#on-chutes-preliminary)
  - [What is attested](#what-is-attested)
  - [Each reply's check, and its mark](#each-replys-check-and-its-mark)
  - [Naming the provider behind a reply](#naming-the-provider-behind-a-reply)
- [Standard sessions](#standard-sessions)
- [In your editor](#in-your-editor)
- [Web searches and the pages Claude Code reads](#web-searches-and-the-pages-claude-code-reads)
- [The window](#the-window)
- [No telemetry](#no-telemetry)
- [What is kept on this computer](#what-is-kept-on-this-computer)
- [What the app can't protect you from](#what-the-app-cant-protect-you-from)
- [Reporting a vulnerability](#reporting-a-vulnerability)

## In short

**What leaves your computer:**

- **What Claude Code sends its model**: your prompts, the files and command output it reads, and
  images. In a **private** session it is sealed on this computer for an attested enclave: NanoGPT
  relays what it can't read, or, on Tinfoil, it goes straight to Tinfoil. In a **TEE** session on
  NanoGPT it goes to NanoGPT in the clear, and on to an attested enclave; on Chutes it is sealed on
  this computer to an attested Chutes instance (partial privacy). In a **standard** session it goes
  in the clear to your provider and the company that runs the model (on Chutes, a `-TEE` model's
  is sealed all the same).
- **Web searches**, whatever the session: through NanoGPT to a search provider, in the clear, or, if
  you choose Tinfoil's, sealed to its attested search server, which asks a search company.
- **The app's checks of an enclave**, before anything is sent to it: to NanoGPT, Intel, NVIDIA,
  Tinfoil and Sigstore, and to RedPill only if you turn that on. On Tinfoil directly, only to
  Tinfoil's own address: its attestation document carries what checking it needs.
- **What Claude Code does itself**: the pages WebFetch reads, what Bash runs, and the MCP servers
  you added. The app checks WebFetch's addresses; the rest is Claude Code's, as usual.

**What never does:**

- **Your API keys**, except each to its own provider with your requests. They are kept in your
  keyring, never in a file, a log or a message. Claude Code never holds them: it has a token for
  its session's proxy, which adds the key on the way out.
- **A password written into an address**, except to that address. It is kept in your keyring, and
  the address is shown and logged without it.
- **What was said**, in the app's own records: its request log keeps models, tokens, costs and how
  each request went, never a prompt, a reply, a file, an image or a search's query.
- **Anything of a private session in the clear**: a private model is sent sealed or not at all,
  and once a session has used one, nothing more of it goes in the clear.
- **Anything of a session's while DA Private Coder is closed**: a session on it stops at its next
  request, and its web search at its next search.
- **Your computer's names or a secret in a web search**, or in an address WebFetch reads: the app
  refuses such a search or address in code.

## Who the app talks to

Every connection the app makes, and why. **Usage** in the window lists each request to a model and
each search, with how it left this computer; the connections that check an enclave or a reply,
below, aren't listed there: what each reply's check found is shown as its mark.

### NanoGPT (nano-gpt.com)

Your AI provider for private and TEE sessions, and for a standard session on NanoGPT; always over
HTTPS. With your NanoGPT key, the app sends it:

- Claude Code's requests to its model, translated or forwarded by the session's proxy
  ([below](#how-a-session-runs-the-proxy)). A standard model's go to NanoGPT's Anthropic endpoint
  (`https://nano-gpt.com/api/v1/messages`) as Claude Code wrote them, less its `metadata` (this
  computer's device id and the session's id) and its thinking setting, with images described first
  for a model that can't see them;
- for a private model: the Private Mode preflight before each request (NanoGPT checks your balance
  and reserves the charge), and the sealed request itself ([Private sessions](#private-sessions));
- for a TEE model: the request for its attestation, and, after each reply, for the record NanoGPT
  keeps of it ([TEE sessions](#tee-sessions));
- the web searches, except where you chose Tinfoil's
  ([below](#web-searches-and-the-pages-claude-code-reads)).

Without a key: its list of models, with their prices and what each can do; the list of Private Mode
models; a private model's attestation, which comes through NanoGPT's relay; and the list of hosts
that run an open model, when you choose its host yourself (**A host I choose…**, beside the model).

The window shows the settings of the three kinds of session side by side. As it opens it asks for a
kind's list of models only if new sessions start as that kind, or its provider's key is stored (or
you are signed in to it, or it needs no key); any other's, when you click **Show …'s models** in its
column, or its tab in a narrow window. This holds for every provider below too.

NanoGPT can read everything sent to a TEE or standard model. Of a private model's requests it sees
your account, the model, when, how much and what it costs, not what was said.

### OpenRouter, Anthropic, or a provider of your own (standard sessions)

Only for a **standard** profile set to it. Claude Code's requests go there in the clear, with that
provider's key, as does a request for its list of models (OpenRouter's and its list of hosts need
no key; Anthropic's list needs your Anthropic key; a provider of your own gets its key with the
request for its list, if you stored one).

**Anthropic** (api.anthropic.com) gets every request of such a session as Claude Code wrote it:
nothing is translated, and the model is the one Claude Code asked for, its own names
(`claude-haiku-…` for its background work) included. The key goes in Anthropic's `x-api-key`
header. Two things are taken out on the way, as for a Claude model on any provider: Claude Code's
`metadata` (this computer's device id and the session's id; Anthropic knows your account by its
key), and the reasoning blocks of another model this app ran, which Anthropic's API would refuse.
Claude Code's billing block (the first line of its system prompt: its version, how it was started, and
a short fingerprint of the conversation) goes to Anthropic as plain Claude Code sends it: Anthropic
refuses a request it knows as Claude Code's without it. Every other provider gets Claude Code's
requests without that block.
A provider of your own that speaks Anthropic's API (**Another provider (Anthropic-compatible)**)
gets the same: every request as Claude Code wrote it, less those two, its key (if you stored one)
in `x-api-key`. One that speaks OpenAI's gets Claude Code's requests translated, as OpenRouter does
(and NanoGPT, for its private and TEE models). Either way its key is its server's, by host and port: the same key whichever API
you choose for that server, and no other server's.

### Tinfoil (inference.tinfoil.sh), directly: private sessions on Tinfoil (preliminary)

Only for a private profile set to Tinfoil, or a provider of your own whose address is Tinfoil's
(the app recognises Tinfoil's host however its address was entered, and treats it as Tinfoil's,
whatever the provider is called). Every request is sealed on this computer to Tinfoil's attested
router and sent to `https://inference.tinfoil.sh/v1/chat/completions` with your Tinfoil key, over a
connection pinned to the TLS key the attestation proved ([below](#on-tinfoil-directly-preliminary)).
Without a key, and to the same host alone: its list of models (`/v1/models`: prices, context
windows, reasoning efforts), and the router's attestation, Tinfoil's V3 document for a fresh random
number of the app's (`/.well-known/tinfoil-attestation`), which carries its own collateral and is
checked on this computer. Nothing else is asked for on this path: not Tinfoil's attestation service
(atc.tinfoil.sh), GitHub, AMD, Intel or Sigstore's trust root, and no "latest release" is looked up.
Tinfoil sees your account, the model, when, how much and what it costs, never what was said.

**On a Pro or Ultra plan** (the provider "Tinfoil subscription") the same sealed requests go to
Tinfoil's own proxy, which the window runs on this computer, and which adds your sign-in and passes them on
([below](#on-a-tinfoil-pro-or-ultra-plan-preliminary)). That program makes connections of its own: to
Tinfoil, for the sign-in, its choice of router and that router's attestation, each time it starts. It
is downloaded from GitHub (`https://github.com/tinfoilsh/tinfoil-proxy`), only when you press Install
(or sign in with the command and don't have it), and signing in opens Tinfoil's page in your browser. The list of models still comes from
`inference.tinfoil.sh`, without a sign-in.

### Chutes (llm.chutes.ai, api.chutes.ai, claude.chutes.ai): sessions on Chutes (preliminary)

Only for a TEE or standard profile set to Chutes, or a provider of your own whose address is one of
Chutes' (recognised by its host, as Tinfoil's is). Without a key: its list of models
(`https://llm.chutes.ai/v1/models`: which run in a TEE, their prices), the VM images it publishes
as measured (`api.chutes.ai/servers/tdx/measurements`), and a model's evidence for the whole chute,
for a number of ours (`api.chutes.ai/chutes/…/evidence`). With your Chutes key:

- for a **`-TEE` model**, always sealed whatever the session: the list of its instances and their
  keys and one-time numbers (`api.chutes.ai/e2e/instances/…`), an instance's own evidence when it is
  new since the chute's, and the sealed request itself (`api.chutes.ai/e2e/invoke`)
  ([On Chutes](#on-chutes-preliminary));
- for **any other model**, in a standard session only: the request in the clear, translated, to
  `https://llm.chutes.ai/v1`, or as Claude Code wrote it to Chutes' proxy of Anthropic's API
  (`https://claude.chutes.ai`, a provider of your own with that address), where the key goes as a
  bearer token, the one way it takes it.

Chutes reads what is sent to its other models; of a `-TEE` model's it sees your account, the model,
when, how much and what it costs, and the instance's operator only ciphertext.

### The companies that run the models

Each provider passes a request on to whoever runs the model: one of many hosts for an open model
(the provider's choice, or the one you choose beside the model), Anthropic for a Claude model, the
TEE provider for a TEE model, Tinfoil's enclave for a private one. The app never talks to them
itself. Each reads what it is sent, except a private model's requests, which only the attested
enclave can open.

### Tinfoil, Sigstore and GitHub (private models)

When a NanoGPT `private/` model's enclave is attested (before a session's first private request,
and again once that attestation is five minutes old), Tinfoil's own software, pinned to an exact
version (tinfoil 0.15.0), checks the attestation that comes through NanoGPT's relay, in Tinfoil's
older format, the only one the relay serves until NanoGPT moves it to the newer one: against AMD's or Intel's roots for its
hardware, and against Sigstore's public record of the release of Tinfoil's router it runs. For
that it fetches Sigstore's trust root (tuf-repo-cdn.sigstore.dev), the router's latest release and
its record through Tinfoil's proxy of GitHub (github-proxy.tinfoil.sh), and for AMD hardware the
processor's certificate through Tinfoil's proxy (kds-proxy.tinfoil.sh) or, for Intel, Intel's
records ([below](#intel-tee-models)). These are public records: nothing of yours goes, and no key.
Tinfoil reached directly is checked without any of these
([On Tinfoil, directly](#on-tinfoil-directly-preliminary)).

### Intel (TEE models, and Chutes' instances)

When a TEE model is attested: Intel's public certificates, revocation lists and its ratings of the
platform's firmware (api.trustedservices.intel.com, certificates.trustedservices.intel.com), to
check the enclave's quote up to Intel's root. The request names the platform family the quote is
from; nothing of yours goes, and no key. What comes back is kept for an hour once it has been read
and its signatures checked (an answer that isn't Intel's is asked for again the next time).

### NVIDIA (TEE models, and Chutes' instances)

When a TEE model is attested: the GPU evidence in its attestation, made for the app's fresh random
number, goes to NVIDIA's attestation service (nras.attestation.nvidia.com), and its signed verdict
is checked with the keys NVIDIA publishes there. Nothing of yours goes, and no key.

### RedPill (api.redpill.ai): only with Name the provider behind each TEE reply

Off unless you turn it on (**Enclave checks** in the window). With it on, after a TEE reply whose
signed receipt holds, the app fetches RedPill's public record of the session that served it, to
name the provider that ran the model ([below](#naming-the-provider-behind-a-reply)). The request
is the session's id in the record's address, and nothing else: no key, none of your messages.
RedPill then sees your computer's internet address, and that one of its models was used around
then. It goes over HTTPS, by the same rules as the app's other checks.

### Search providers (through NanoGPT or Tinfoil)

The app never talks to a search company itself. NanoGPT passes a search on to Linkup (the default
for private and TEE sessions), or to Perplexity and Kagi, and then to Valyu when the chosen one fails
on NanoGPT's side, or to Linkup when your NanoGPT account requires zero data retention. NanoGPT and
the provider read the query; what the provider keeps is its own policy, except Linkup's, which keeps
nothing. Tinfoil's search server passes a search on to Exa ([next](#tinfoils-search-server-websearchtinfoilsh)).

### Tinfoil's search server (websearch.tinfoil.sh)

Only for a kind of session whose **Web search** is **Tinfoil and Exa**. Each query goes to
`https://websearch.tinfoil.sh/mcp` with your Tinfoil key, sealed on this computer to that server's
attested enclave, over a connection pinned to the TLS key the attestation proved. Without the key, and
to the same host: its attestation, Tinfoil's V3 document for a fresh random number of the app's.
It is checked as Tinfoil's router is ([below](#on-tinfoil-directly-preliminary)), against the
search server's own published code (`tinfoilsh/confidential-websearch`): another of Tinfoil's enclaves
in its place is refused. An answer the enclave didn't seal isn't used.

- **Exa**, the search company the enclave asks, reads the query. It comes from the enclave, with the
  enclave's key, so Exa isn't told who asked. By Tinfoil's documentation Exa keeps nothing (zero data
  retention). The app can't check what happens at Exa.
- **Tinfoil** sees your account, your internet address, when you searched, sizes and what it cost,
  not the query.
- The app asks for both of the server's filters: one takes what looks like personal details out of a
  query before Exa gets it, the other withholds results that hold instructions to the model. The
  result says when either did something.

### Anthropic

The app never sends anything to Anthropic but the requests of a standard session whose provider is
Anthropic ([above](#openrouter-anthropic-or-a-provider-of-your-own-standard-sessions)), and its
list of models, once your Anthropic key is stored or when you ask for the list. A Claude model you choose in a standard
session on NanoGPT or OpenRouter goes to that provider's Anthropic endpoint, not to Anthropic
directly. In a session, Claude Code's own traffic to Anthropic is switched off: its
telemetry, error reports, auto-updates, release notes, `/feedback`, `/bug` and `/share`, the
feedback survey, claude.ai's connectors, the official plugin marketplace's automatic install,
WebFetch's check of each site with Anthropic, and Anthropic's own web search. Claude Code you start
as usual (plain `claude`, or a folder not chosen for DA Private Coder) is Anthropic's, untouched.

## The network rules

- **HTTPS only.** Every address the app sends anything to is HTTPS, except an address on this
  computer or your local network (localhost, the loopback and private ranges 10.0.0.0/8,
  172.16.0.0/12, 192.168.0.0/16 and fc00::/7, link-local addresses and `.local` names) or a Tor
  onion service (`.onion`, which Tor itself encrypts and authenticates end to end), where plain
  `http://` is allowed. An address that is neither is refused, saying why, in the settings file and
  in the window alike: it is never used, and never quietly rewritten. So is one with a space, a
  backslash or a control character in it, which the libraries reading it may not agree on, and a
  `.local` or `.onion` name that isn't a plain one (`a%2f.local`), which could reach the name
  service as another.
- **Redirects.** A provider's redirect is never followed, since the request, your words in it and
  the key would go wherever it points: the request fails, and Claude Code is told so. Nor is a
  redirect followed in a TEE model's checks, for RedPill's record, or for Tinfoil's V3 document.
  Tinfoil's checks of a NanoGPT private model follow one only to HTTPS, never from a server on the internet into this computer or your
  network, and never to an address the app wouldn't use itself, Sigstore's trust root included,
  which Sigstore's own library fetches for them: a redirect it may not follow fails the check,
  saying where it pointed, and nothing is sent. What they fetch is asked for as gzip or deflate
  only and read to 32 MB at most (an error's or a redirect's text to 64 KB).
- **Proxies.** The app has no proxy setting of its own: its requests use your system's proxy
  settings (`HTTPS_PROXY` and the like, with `NO_PROXY` honoured), as most programs do, a private
  model's encrypted request included, except a request to a model server on this computer or your
  network (a provider of your own), which never goes through a proxy. It
  doesn't run Tor or send anything through it itself.
- **Nothing else from your environment.** A model provider gets the key you gave the app and
  nothing that OpenAI's library would take from your environment (`OPENAI_ORG_ID`,
  `OPENAI_PROJECT_ID`, `OPENAI_CUSTOM_HEADERS`). A model server that takes no connection fails in
  ten seconds, not after the minutes a reply may take; a reply whose stream stops before the
  provider says it's complete is an error, and nothing in it (a half-written command) is used. Nor
  is a reply read on past 32 MB without a line's end (a private model's included): it is an error,
  and nothing more of it is read.
- **An answer is read only so far.** Every client that reads what a provider, NanoGPT's relay or an
  attestation service sends (Claude's own requests through the proxy included) asks for gzip or
  deflate compression alone (never br or zstd, which can unpack without bound) and refuses an answer
  sent any other way, unread; a reply read whole, a model list or an attestation is read to 32 MB at
  most, and an error's text to 64 KB, the rest left unread (both counted as unpacked). JSON nested
  more than 200 levels deep is refused as unreadable, never left to crash what reads it: a reply,
  Claude Code's requests to the proxy and to the search tool, the window's own requests, and the
  event the WebFetch check is given (which then refuses the fetch).
- **Its own servers** listen on 127.0.0.1 only: the window's, and one proxy for each session. Each
  does what it is asked only with its own random token ([below](#the-window)).

## Keys and passwords

- **Your API keys** (NanoGPT's, Chutes', Tinfoil's, OpenRouter's, Anthropic's, a provider of your own's, each
  server its own) are
  kept in your system's keyring (GNOME Keyring or KWallet), never in a file. Without a secure
  keyring the app keeps no key at all, rather than one in a plain file, and says what to install.
  Once read, a key is kept in memory while that part of the app runs, so that a keyring that locks
  itself again doesn't stop a session. A keyring that hasn't answered in two seconds (locked, its
  password prompt shown to no one) is taken as locked: nothing waits on it, what needs a key says
  so, and once you unlock it, it is asked again. Whether it is locked is found without unlocking it,
  and it is asked for its password only for something you did (a session's request, a command, a
  change in the window), one prompt at a time: a prompt stays on the screen until it is answered,
  after the app has gone too, so the window's own look at what is set up never raises one. A key goes only to its own provider, with your requests:
  the session's proxy adds it on the way out, and Claude Code never has it. And only to the address
  it was stored for: beside each key the keyring keeps the scheme, host and port it was stored for,
  and an address edited since to another (NanoGPT's `base_url` changed in the settings file, a
  provider of your own's moved from `https://` to `http://`) gets no key; the window, the commands
  and Claude Code are told why, and to store the key again for the new address if that is where it
  should go. A key stored before this rule takes the address it is first used with. OpenRouter's,
  Anthropic's and Tinfoil's keys go to their own addresses alone (`https://openrouter.ai`,
  `https://api.anthropic.com`, and `https://inference.tinfoil.sh` with, for web search,
  `https://websearch.tinfoil.sh`), whatever is stored beside them. A
  Chutes key goes to Chutes' three hosts alone (`llm.chutes.ai`, `api.chutes.ai`, `claude.chutes.ai`),
  over https, since Chutes' end-to-end encryption is api.chutes.ai's. A Chutes key stored for a provider of your own
  goes there only if it was stored for one of those three. The checks of an attestation (Tinfoil's
  bundle and V3 document, Sigstore, Intel, NVIDIA, Chutes' chute-wide evidence) carry no key. No key is deleted for
  it. It isn't in any log,
  message or error: a provider's refusal that quotes it is passed on and logged without it. A key with a space, a line break or a character no key has in it is refused
  when it is stored and whenever it is read, without being repeated back.
- **A password written into an address** (`https://user:password@host/v1`, for a provider of your
  own behind a password, or in NanoGPT's address) goes to your keyring with the address as typed;
  the settings file has the address without it. It is put back only while the file's address is
  that very one without it, so it goes to no address but the one it was typed for. Wherever an
  address is shown, logged or said to Claude Code, the user name and password are left out. If the
  keyring can't take it, nothing is saved. One you wrote into the settings file by hand is moved to
  the keyring when the file is next read, and stays in the file only while the keyring can't take
  it.
- **The tokens** that let Claude Code use its session's proxy, and the window use its server, are
  random, made for each run, and never on a command line, which anyone logged in to the computer can
  read. A session's token is in a settings file only you can read, gone with the session.

- **Nothing secret goes over plain `http://` to another machine on your network without your
  say.** A provider of your own may have such an address; its key, and a password written into its
  address, would then go unencrypted, where anyone on that network (a café's or a hotel's Wi-Fi too)
  can read them. The window asks first, where its address and key are (Settings, Standard), No the
  default: until you say yes nothing is sent there, and a No is kept for that address, not asked
  again (Ask me again takes it back); `daprivatecoder key set --provider custom` asks in a terminal.
  A key that was already going there before this version is held back too, until you say yes. To this computer
  (`localhost`, `127.0.0.1`), or to an onion service, nothing is asked: it doesn't cross a network
  in the clear. Use the server's `https://` address where it has one.

## How a session runs: the proxy

Every Claude Code session on DA Private Coder (from the window, from `claude-private` or
`daprivatecoder claude`, or from your editor) talks only to a proxy of its own, which the app
starts with it on 127.0.0.1 and which ends with it:

- **Its own token.** Claude Code is pointed at the proxy with a random token for that session, in
  `--settings`, which outrank any settings file but your managed ones. The proxy answers nothing
  without it. Claude Code's own ways to reach a model otherwise (an Anthropic API key, Bedrock,
  Vertex, Foundry) are emptied for the session.
- **Only what Claude Code needs**: its messages, counting their tokens, and its list of models.
  Nothing else is passed on.
- **Only the session's kind of model.** A request for a model below the session's kind (a model in
  the clear in a private or TEE session) is refused, saying why; nothing is ever swapped for
  another model you didn't choose. Only Claude Code's own quick background work, under a Haiku
  name of Claude's, goes to the profile's quick model, of the same kind.
- **Only while DA Private Coder is open.** Before each request the proxy asks whether it may: the
  app holds a lock while it is open, which ends with it however it ends, and a session your editor
  started also reads the editor's switch and its folder's choice. Closed, or switched off, the next
  request is refused. Queued requests check permission and the client connection again when
  admitted and before sending, including image descriptions and retries. A reply already under way is asked about
  again, every second as it passes, and stopped there once the app is closed or the switch is off,
  its request to the model with it, saying why. The session's web search asks the same before each
  search ([below](#web-searches-and-the-pages-claude-code-reads)).
- **Nothing waits for good.** A reply is given an hour in all (a provider's timeouts are each
  read's, which a stream's keep-alives would start again), NanoGPT Private Mode's attestation three
  minutes, and the keyring two seconds; once its Claude Code has gone, the proxy ends at once,
  whatever it still waits on, and its session's files go with it.
- **Nothing kept of what was said.** Each request is logged with its model, how it was sent,
  status, tokens, cost and timing, and for a TEE model what its reply's check found; never its
  content.

## Three levels of privacy, and the move rule

How private a model is follows from the address its requests go to, never from what its provider
is called: whichever way Tinfoil's or Chutes' address got into the settings (chosen, typed as a
provider of your own's, or in an old settings file), the same sealing, keys and marks follow. When
in doubt, sealed: every model at Tinfoil's address is Tinfoil's, a model whose name ends `-TEE` (in
any case, before a `:variant`) at Chutes' is sealed, and a `private/` model goes through NanoGPT's
Private Mode on any provider. A `TEE/` model is attested only on NanoGPT, whose enclaves the app
checks; elsewhere a model so named is sent like any other.

- **Highest privacy**: end-to-end encrypted to an attested enclave whose software is measured.
  NanoGPT's `private/` models, and every model on Tinfoil. A private session's.
- **Partial privacy**: attested, with a gap in what is proved. NanoGPT's `TEE/` models (the text
  passes NanoGPT's gateway in the clear), and Chutes' `-TEE` models (encrypted all the way, to a
  key that rests on software Chutes signs: [below](#on-chutes-preliminary)). A TEE session's.
- **Not private**: every other model, Chutes' others included. A standard session's.

A session moves only to a model at its own level or higher, whatever asks for it: the profile's
models, one you pick with `/model`, and the models Claude Code asks for of its own accord (its quick
work under a Haiku name goes to the profile's quick model, of the profile's level; any other name
of Claude's is refused). Every request carries what was said so far, so once a session has used a
model with the highest privacy, a request for one with less (Chutes' `-TEE` models included) is
refused, saying why, and nothing is sent; once it has used one with partial privacy, nothing more
goes in the clear. A private session never sends anything below the highest privacy, nor a TEE
session below partial: what a profile names is checked when the settings are read. The window marks
each model and request with what it is.

## Private sessions

NanoGPT's `private/` models (Private GLM-5.3, Kimi K3.1 Pro, DeepSeek V4.1 Flash) run in Tinfoil's
enclaves, and are end-to-end encrypted:

- **Attested before anything is sent.** Before a session's first private request, and before any
  request once the attestation is five minutes old (on a clock that counts while the computer
  sleeps), or when the enclave says its key changed, the app checks the enclave's attestation
  ([Tinfoil, Sigstore and GitHub](#tinfoil-sigstore-and-github-private-models)). One that doesn't
  hold refuses the request: nothing is sent, nor is anything sent while one isn't done within three
  minutes (asking again may work). The app says when the enclave runs an older release than the
  latest (it is still verified).
- **Sealed on this computer.** Each request is sealed (EHBP: HPKE X25519 and AES-GCM) to the key the
  attestation proved only the enclave holds, and the reply comes back sealed the same way. NanoGPT
  relays what it can't read: your account, the model, when, how much and what it costs. The key is
  X25519 alone, not post-quantum: the older attestation the relay serves offers no other. The window
  says so (**Enclave checks**, each sealed request's mark in **Usage**), and so does the request log.
- **Sealed, or not at all.** A private model is never sent anything any other way: a reply that
  isn't sealed, isn't marked as Private Mode, or ends before its last part is refused, and nothing
  falls back to a plain request. A model NanoGPT no longer offers is refused before anything is
  sent.
- **The whole session.** In a private session, everything goes sealed: Claude Code's background
  tasks, and the images it reads, which a private model describes for one that can't see them.
- **The prompt cache** is the session's own: its key is made on this computer, sealed with each
  request, and kept in memory only, so nobody else, NanoGPT included, can probe it.

### On Tinfoil, directly (preliminary)

A private profile can be set to **Tinfoil** instead: the same router NanoGPT's `private/` models
go through, reached directly, with your Tinfoil key. Built after SealedLore's, and preliminary.

- **Attested before anything is sent, with Tinfoil's V3 attestation.** The app asks
  `inference.tinfoil.sh` itself, without the key, for its attestation document, bound to a fresh
  random number of the app's (32 bytes, new each time): https only, no redirect followed, gzip or
  deflate at most, 4 MB and a minute at most. Tinfoil's own verifier (tinfoil 0.16.1, pinned by
  hash) checks it on this computer, in a short-lived process of its own that opens no connection,
  is given 30 seconds and is then ended: the document's signatures and the hardware's report (AMD's
  or Intel's certificates, which the document carries), the router's build against its release's
  Sigstore record (which it carries too), pinned to the router's repository
  (`tinfoilsh/confidential-model-router`), and that it answers the app's number. What it says is
  checked again before it is used. Nothing else is fetched: not Tinfoil's attestation service,
  GitHub, AMD or Intel, and no "latest release" is looked up. It is made again once it is five
  minutes old, or sooner once the time the document says it holds until has passed.
- **The verifier, or nothing.** The AppImage carries the verifier; from source it is installed
  with `tools/install_tinfoil_v3.py` ([README](../README.md#running-from-source)). Without it nothing
  is sent to Tinfoil, and nothing falls back to the older attestation.
- **The key goes to the host whose document was checked.** The document comes from the host the key
  and the requests go to, and binds that host's TLS key. The connection is pinned to it: as the
  handshake completes, before a byte of the request leaves, the certificate's key must be the
  attested one, behind a proxy too, or nothing is sent and the router is attested again.
- **Sealed on this computer, post-quantum** (EHBP): to the document's ML-KEM-768 with X25519 key,
  which it offers, else to its X25519 key only where this computer's cryptography has no ML-KEM (the
  AppImage's has); a post-quantum key that fails its check refuses the request rather than being
  passed over. A reply counts only sealed and complete. The window says which (**Enclave checks**,
  each sealed request's mark in **Usage**), and so does the request log. The listing is the one
  request to Tinfoil's host besides the document that isn't sealed, and it goes without the key. A
  reasoning effort is sent only as one the model lists.
- **The prompt cache's secret** is the session's own, kept in memory only.

What isn't proved here: that the router hands a request only to attested model enclaves (that is
its published code, whose build the attestation checks). **Enclave checks** in the window can
check Tinfoil's router now, without a key, as can `daprivatecoder check` for such a profile.

### On a Tinfoil Pro or Ultra plan (preliminary)

A private profile can also use a Tinfoil plan's allowance, with no API key. Tinfoil gives the
allowance only to a sign-in through a program of its own, so the app runs **Tinfoil's proxy**
(tinfoil-proxy, open source) for the sign-in, and for nothing else it would have to be trusted with:

- **The proxy can't read a request.** Each is sealed on this computer before the proxy gets it, as on
  Tinfoil directly, to the router's attested key. The proxy chooses the router, so the app asks for
  that router's V3 document through the proxy, for its own fresh number, and verifies it itself: a
  proxy that changed it would have to forge the hardware's signature. If the proxy moves to another
  router, the request is refused and the new router is checked first.
- **What the proxy is trusted with**: your sign-in, and the TLS connection to Tinfoil, which it pins
  itself. It sees when and how much, and which router. The hop from the app to it is plain http on
  `127.0.0.1` alone, carrying sealed text.
- **Only the program the app was checked with.** Version 0.4.1, by its SHA-256: the published files
  for both processors were rebuilt from the release's source and came out identical (Dec 31 2026).
  Any other file, one you installed included, isn't run.
- **The sign-in** is made in your browser and kept by the proxy in `~/.tinfoil/proxy_auth.json`,
  readable by you alone, not in your keyring: that is the proxy's own way, and a proxy you run
  yourself shares it. The app reads from it only whether it is a plan's or pays with API credits, and
  refuses the second. Signing out revokes it at Tinfoil.
- **Other programs could use your plan while the proxy runs.** It listens on a port of this computer
  (3301, or the next free one) and asks who is there of no one, so another program running here could
  send requests on your plan. It couldn't read yours. The window shows the local address and
  how many requests from Private Coder are active or waiting. These counts exclude other programs.
- **Stop** disables automatic startup, and the window revokes session access while the helper
  exits. The window shows **Stopping** until exit is confirmed. Sign-out waits for shutdown.
  The proxy also stops when no profile or live session uses the plan.
- **Router checks** apply to one run of the proxy. The app checks the address and run identifier
  after verification and before dispatch. It discards results from an earlier run even if the proxy
  reuses its port. **Check now** follows the selected route. A failed check supersedes an earlier
  success on that route.
- **Nothing falls back to API credits.** When the allowance is used up, the request is refused, with
  the time it resets, and isn't tried again.

## TEE sessions

NanoGPT's `TEE/` models run in trusted execution environments, but aren't end-to-end encrypted:
what you send them passes NanoGPT's servers in the clear, and NanoGPT can read it. The enclave is
there to keep it from whoever runs the machine, as far as the attestation shows (below). A TEE
session takes only TEE (or private) models: a request for any other is refused. A TEE model picked
in a standard session is attested the same way.

### What is attested

**Before anything is sent** to a TEE model, and again before a request once its attestation is 15
minutes old (on a clock that counts while the computer sleeps), and again after a new NanoGPT key
is saved (each reply's record is looked up with the key the attestation was made with), the app asks
for the enclave's attestation, with a fresh random number of its own, and checks:

- that the Intel TDX quote, read from its own signed bytes, binds the enclave's signing key to that
  number; where NanoGPT has it, RedPill's gateway's own report too, for another fresh number, whose
  quote binds all the gateway's keys, those that sign each reply's record and its receipts;
- that each quote verifies up to Intel's root (every certificate in its chain one allowed to issue
  it), isn't revoked or a debug enclave, and what Intel says of the platform's firmware;
- that NVIDIA's signed verdict on the GPUs is for the app's number, and passes.

Anything forged, revoked or made for another number is refused, and nothing is sent; so is evidence
the app can't read, and an attestation not done within three minutes (it may pass if tried again).
What couldn't be checked, or isn't current, makes the attestation **partial**: requests still go. **Enclave
checks** in the window (and `daprivatecoder check --profile tee`) says what was attested, first
what that leaves to someone's word, and each shortfall:

- **TEE gateway attested**: most of NanoGPT's TEE models are served by RedPill, and what is attested
  is RedPill's gateway, which NanoGPT sends their requests through and which passes them on to the
  machine that runs the model (in November 2026 Phala's, Fortanix's, NEAR AI's, 0G's, Tinfoil's
  router or Chutes'). The app doesn't attest that machine: that it is a verified TEE is the
  gateway's word, in each reply's signed receipt ("the model's own enclave unchecked"). The GPU
  evidence in NanoGPT's report is made for the app's number, but the gateway's quote doesn't commit
  to it, so the GPUs may be another machine's ("GPUs not tied to the quote"). A model whose own
  attestation can't be had for the app's number (relayed for another, or too slow) is attested
  through the gateway alone, with "no GPU evidence" too.
- **Each instance**, for a model Chutes serves itself: each instance's quote binds its own key and
  GPU evidence. Chutes signs no replies, so nothing shows which instance answered: NanoGPT routes
  each request, and a model may be served elsewhere when its provider is busy. Where RedPill's
  gateway answers some of these models' requests instead, it is attested too ("RedPill's gateway
  unchecked" when NanoGPT couldn't give its report just then).
- Where the receipts' keys aren't bound by any quote, "receipt keys not in the quote": a receipt
  then rests on NanoGPT's word, not on the hardware.

A model offering no attestation the app can check for its own number (the Tinfoil-hosted `TEE/`
models) is refused. The app has no setting that refuses a partial attestation: a partial one is
sent to, and said.

### Each reply's check, and its mark

**After each reply**, once it has reached Claude Code (it is never held up or changed), the app
fetches the record NanoGPT keeps of it, signed by an attested key, and checks it against the exact
bytes that came back; and the gateway's signed receipt for the reply too, under
the attested keys: for the same exchange, served after this request was sent (so not an earlier reply
handed back by whoever relays it), saying the machine the reply came from was verified, which is the
gateway's word. The receipt's time is held to this computer's clock, give or take five minutes, so a
clock that is far out makes replies fail their check. A TEE **Images** model's description of an image is a reply too,
checked the same way. **Usage** and **Running now** mark each TEE request with what its reply's
check found:

- **TEE, reply verified**: the attested key signed this reply's record, for the exact text that
  came back, and its receipt holds.
- **TEE, reply signed**: signed by the attested key, but NanoGPT rebuilds this model's replies, so
  the text can't be compared with the record.
- **TEE ⚠ reply not verified**: no record of the reply could be read (Chutes keeps none, or the
  check couldn't be made), or NanoGPT said it changed the reply and whether that was only the price
  (below) couldn't be told, so nothing shows it came from the attested enclave. A record that
  comes with no receipt the app can read is marked so too: only the receipt says when the reply was
  served, and that the model's own enclave answered.
- **TEE ⚠ reply check failed**: the reply doesn't match its record, or its receipt doesn't hold
  (another key, another reply, one served before this request was sent). The app attests the model
  again before anything more is sent to it.

Since December 2026 NanoGPT takes one thing out of each reply of a model RedPill serves, after it was
signed: the price RedPill charged. The app works that price out on this computer, asking nobody, and
puts it back in the bytes that came before comparing them. A price that gives them the signed hash
proves that nothing else was changed, since the hash covers every byte. A reply changed in any other
way never reads as verified: the check fails, or, where not every price could be tried in three seconds
(most replies but the shortest), it reads as not verified.

Hovering over a mark says what it means, what in it is the gateway's word, whether the reply's receipt
was read (one logged by an earlier version may be verified without: nothing then says when it was
served, or that the machine running the model was verified), and that what was
sent passed NanoGPT in the clear. The request itself is marked only as far as its reply shows: **Running
now** says it was received by the attested TEE (its gateway, for a model RedPill serves) only when
its reply is verified or signed. A request with no reply to check, because it was refused, stopped
or cut short, is marked **TEE ⚠ not shown to reach the enclave**: it went while the model's
attestation held, but NanoGPT routes each request, and only a record the attested key signed shows
the enclave received it.

What a TEE attestation doesn't prove: which software the enclave runs (no measurement of it is
compared with a published one), what was sent (the record holds the request as NanoGPT forwarded
it, which the app can't reproduce), and, for a model RedPill serves, which machine ran the model.
For prompts nobody else can read, use a private session.

### Naming the provider behind a reply

**Enclave checks → Name the provider behind each TEE reply** (off by default; `tee_name_upstreams`
in the settings file) shows who ran the model beside the reply's mark: "TEE, reply verified · run
by Phala", say. Each receipt names the gateway's session with the machine that answered by a hash
of RedPill's public record of that session, which says which provider it is. With the option on,
after a reply whose receipt holds, the app fetches that record from api.redpill.ai and believes it
only if it is exactly the record the receipt names, and the reply was served within the session's
time. The cost to your privacy:

- it connects to api.redpill.ai directly, not through NanoGPT, so RedPill sees your computer's
  internet address and that one of its models was used around then;
- only the session's id is sent, never your messages or your key;
- each of RedPill's records is fetched at most once by each Claude Code session's proxy (one of its
  sessions serves a provider for about an hour), and is a few kilobytes to a few hundred: one over
  1 MB isn't read;
- it is never fetched for a model Chutes serves: each Chutes instance has a session of its own,
  megabytes each, and replies are spread across them.

Sessions already running follow the switch from their next reply: switched off, nothing more is
asked of RedPill. What the record says is RedPill's word: the app doesn't check the machine it
names. A record that can't be fetched or believed names nobody, and the mark's tooltip says why;
the reply's mark never changes.

### On Chutes (preliminary)

A TEE profile can be set to **Chutes** instead, for its `-TEE` models, which are end-to-end
encrypted, with **partial privacy**. Built after SealedLore's, with a client of the app's own
(Chutes' own `chutes-e2ee` package checks nothing), and preliminary.

- **Each instance attested before anything is sealed to it**: its Intel TDX quote, for a number of
  ours, checked as a TEE model's is (Intel's certificate chain, no debug TD, NVIDIA's verdict on its
  GPUs for that number); the quote's report data must begin with sha256(our number + the instance's
  key), so the hardware vouches for the very key a request is sealed to; and its measurements must
  be a set Chutes publishes. An instance whose GPUs NVIDIA didn't vouch for, or that fails any of
  this, is left out, said, and never sealed to; with none left, nothing is sent. Each is attested
  again after 15 minutes, or when a reply's seal doesn't hold.
- **Sealed on this computer** with ML-KEM-768 and ChaCha20-Poly1305, from the cryptography library the app
  already uses; where that library has no ML-KEM-768, nothing is sent, in words. Each one-time
  number is used once.
- **Every request streams, each piece held to its number**: a piece that is out of order, missing
  or repeated, or a stream that ends before its sealed end, is refused in words, and nothing of the
  refused piece is shown.
- **Why partial**: that only the model can read your text rests on software Chutes signs. The
  program that makes and holds the key (Chutes' `chutes-aegis.so`, a closed binary) is admitted by
  Chutes' signature, not measured, and the list of measured images is Chutes' own. Beside NanoGPT's
  `TEE/` models: your text is encrypted all the way here, where theirs passes NanoGPT's gateway in
  the clear, but what they attest is the enclave as measured, where here the program holding the
  key is outside the measurement. The order of a reply's pieces is numbered by that same closed
  library.

A Chutes `-TEE` model is never sent any other way, in a standard session on Chutes too, nor ever
taken for one of NanoGPT's `TEE/` models (it isn't attested through NanoGPT). **Enclave checks** in
the window, and `daprivatecoder check`, can check a Chutes model's instances without a key, from
Chutes' public evidence; each instance's key binding is checked by a session, which has the key.

## Standard sessions

A standard session runs any model of its provider (NanoGPT, Chutes, OpenRouter, Anthropic, or an
OpenAI-compatible or Anthropic-compatible provider of your own), **in the clear**, but a Chutes
`-TEE` model's, which is sealed as in a TEE session on Chutes: the provider and the company that runs the model read every
prompt, file and reply, and keep them under their own policies. A provider's host you choose
beside the model is asked for by name; NanoGPT and OpenRouter may still fall back to another host if
it's down.

- **A Claude model** you choose (`anthropic/…`) goes to the provider's Anthropic endpoint as
  Claude Code wrote the request, with the provider's key, less Claude Code's metadata (this
  computer's device id and the session's id) and the reasoning blocks of other models. A name of
  Claude Code's own (`claude-opus-…`) is refused, so nothing goes to Claude unless you pick it that
  way.
- **On Anthropic**, or an Anthropic-compatible provider of your own, every request goes to it as
  Claude Code wrote it, less the same two things, never translated: Claude Code's own model names
  go as asked.
- **A `private/` or `TEE/` model** you pick in a standard session is still sealed, or attested, as
  in those sessions. Once a private model has been used, nothing more of that session goes in the
  clear: everything said so far is in every request.
- **Images** go as they are to a model that sees them, by its provider's list. A model the list
  doesn't have is looked up again; while the list can't be read, nothing is sent. For one that can't see,
  they are described by the profile's **Images** model, but only by one that sees, and that is at
  least as protected as the request they are in (a private one for a private model's): without one,
  the model is told it can't see them.

## In your editor

The window's switch for VSCodium or VS Code sets Claude Code's process wrapper in your user
settings (`claudeCode.claudeProcessWrapper`) to DA Private Coder's `claude-editor`, after keeping a
copy of the settings file beside it. A folder you chose then runs its Claude Code on DA Private
Coder; any other folder's Claude Code is started exactly as the editor would start it, with nothing
of DA Private Coder's in it, whether DA Private Coder is open or not. Each folder is chosen with the
folders inside it or on its own; one you open from the window is chosen on its own, and Claude Code's
worktrees in it (`.claude/worktrees`) run as it does. A conversation keeps the kind
it started with: if its folder's choice changes, or the switch is turned off, it stops at its next
request, saying why. **Running now** lists each session on DA Private Coder, what it runs on, where its
last answer came from and how, the requests refused on this computer since (nothing sent), and which
will stop.

In auto mode, Claude Code checks each action that needs it by sending the conversation so far, and the
action, to a model. DA Private Coder has every session make that check on this computer, with the
session's default model, through its proxy: it is sealed, attested or in the clear exactly as the
session's other requests are, and Anthropic's servers never see it. (Logged in to claude.ai, Claude
Code would otherwise wait for Anthropic's server to check each action, which no other provider does,
and refuse every one.)

## Web searches and the pages Claude Code reads

Claude Code's own web search runs on Anthropic's servers, so it is switched off in a session, and
DA Private Coder gives it one of its own: a small server Claude Code starts, which searches through
NanoGPT, or on Tinfoil, with your key there. **A search company reads each search**, whichever you
choose and whichever session it is in: through NanoGPT, which reads it too, or from Tinfoil's enclave,
which doesn't say who asked ([above](#tinfoils-search-server-websearchtinfoilsh)). Without that key
stored, a session starts with web search off: no search server, and nothing searched. A search with
Linkup or Tinfoil that fails is never tried with another provider.

- **Asked first.** Claude Code asks you before each search, showing the query; an earlier "don't
  ask again" doesn't skip it. With no one to ask (`claude -p`), a search runs only where you allowed
  the tool by name.
- **Refused in code.** A query that names this computer or you (your login, real name, host name,
  home folder, an e-mail, MAC or private IP address) or holds a secret (an API key, a token, a
  private key, a password in an address, a long random string) is refused before it goes, saying
  what it found, a secret only by its first characters. It is read as the search provider reads
  it: characters no one can see are taken out first, so they can't hide anything from the check,
  and the query checked is the one sent.
- **Only while DA Private Coder is open.** Before each search, and again as it is about to go (a
  second try too), the search server asks what the session's proxy asks before each request: the app open, and for a session your editor started,
  its switch and its folder's choice still naming the session's kind. If not, nothing is sent, and
  Claude Code is told why.
- **Limited.** A session makes at most 40 searches. Each is logged with its provider, status, the
  number of results and the cost (Tinfoil's by its listed price), never the query. One that fails is
  told and logged in the app's own words: the provider's might repeat the query, or your key.
- **Where the session said.** It searches with what was chosen when the session started, whatever the
  settings say later.
- **Results are untrusted.** Text in them that looks like instructions to the model is named in the
  result, which you see too, and text no one can see is taken out before the model reads them.
- **They can't speak for the app.** DA Private Coder's own notes to the model begin
  "[DA Private Coder". In search results, and in an **Images** model's description of an image,
  that marker is rewritten as `[untrusted "DA Private Coder"`, however it is disguised (other
  brackets, fullwidth letters, invisible characters inside), and the model is told, in the
  search tool's description and in the system prompt sent to a model other than Claude, that text
  marked so is never the app speaking. An imitation in search results is also named in the
  result.

**WebFetch** fetches pages itself, from this computer: the site sees your internet address. Before
Claude Code reads a page, a check DA Private Coder gives the session (a hook Claude Code runs,
whatever its permission mode) reads its address the same way: one that carries this computer's
names, an e-mail, MAC or private IP address or a secret in its path, query, fragment or the start of
its host name is refused, and Claude Code is told why. The site itself is what is read, so its own
name isn't checked.

## The window

The window is a small web page served by the app on 127.0.0.1 (a dashboard: everything it has to
show is in sight at once on a 1920x1080 screen; a kind of session that isn't private says so there in
the open, and an ⓘ holds only the longer explanations), shown in a window of your system's
GTK and WebKitGTK, which keeps nothing between runs, or in your web browser. Its server does what
the page asks only with a random token made for that run. The token is never on a command line,
where anyone else logged in could read it: the app's window gets it in its address's fragment, and
a web browser is opened on a one-time code instead, which the page exchanges for the token once,
within two minutes, and only for a program of yours. The page then takes it out of the address bar.
The window's answers are never cached. A link or file dropped on the window doesn't load in its
place.

Nothing the window does waits for good, nor holds up the rest: a folder you give it (to open, or to
choose for your editor, or the one the folder chooser starts in) is looked at by a process of its
own, and one on a network share that hasn't answered in ten seconds is said to be gone; a keyring
that hasn't answered in two is taken as locked; each check in **Enclave checks** has a **Stop** and
is given three and a half minutes; and **Quit** ends the app at once, whatever it is still waiting
on, its sessions stopping at their next request, or where their reply is.

## No telemetry

DA Private Coder contains no telemetry, analytics or crash reporting of its own, and has never sent
any. Some of the libraries it uses have reporting built in, which stays off unless something outside
the app switches it on, and the app never does; its own Claude Code sessions run with Claude Code's
reporting switched off. It closes the known ways a setting or code from outside could switch any of
it on, removes identifying headers from its requests, refuses to start when known telemetry code was loaded into it first, and its build checks
that no known reporting package ships. What that covers, and how far it goes:

- **The known switches are turned off.** As it starts, before anything else, the app takes out of
  its environment the variables it knows can turn telemetry on (`OTEL_*`, `SENTRY_*`, `DD_*`,
  `NEW_RELIC_*`, `LOGFIRE_*`, `CLAUDE_CODE_ENABLE_TELEMETRY`, a `NODE_OPTIONS` that loads a tracer,
  `SSLKEYLOGFILE`), and sets the off switches libraries and programs honour (`OTEL_SDK_DISABLED`,
  `DO_NOT_TRACK`, `DISABLE_TELEMETRY`, `DISABLE_ERROR_REPORTING`,
  `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC` and others). What it runs as part of its work, Claude
  Code's sessions, their proxies, its helpers, gets that environment, and a session's Claude Code
  settings get the same treatment.
- **Managed Claude Code settings that switch telemetry on stop a session.** Settings your
  organisation manages (`/etc/claude-code/managed-settings.json` and its folder) outrank the app's;
  where they switch telemetry on, a session of DA Private Coder's isn't started, and the app names
  the file and the setting.
- **Known telemetry code loaded first stops the start.** Should something on this computer add a
  known tracer or crash reporter to every Python program (a `sitecustomize`, a `.pth` file,
  `PYTHONPATH`), the app says so and doesn't start. A distribution's crash reporter installed as
  Python's exception hook (Ubuntu's apport, Fedora's ABRT) is taken off it.
- **Identifying headers are taken off its requests.** Every request it makes, to a provider, an
  attestation service or a search, calls the app `DAPrivateCoder`, the same on every computer, and
  carries none of the SDKs' `X-Stainless-*` headers (operating system, processor, Python and their
  versions). A session's proxy passes on neither Claude Code's own `User-Agent` nor its retry count.
- **Your own programs stay yours.** What the app only opens for you, your editor, your terminal,
  your browser, and your ordinary Claude Code run as usual in a folder not chosen for DA Private
  Coder, gets your environment as it was, your own settings (an `OTEL_*` one for your own tools
  included) and their updates as you have them.
- **The build checks what ships.** No known reporting package is in the AppImage or any of its
  locks: its build stops if one would be.

To check: `daprivatecoder check-telemetry` (or the AppImage with `check-telemetry`) reports what it
can see in a running copy: a switch still set, an off switch missing, known telemetry code loaded.
It can't prove that nothing else on the computer reports.

## What is kept on this computer

- **Settings**: `~/.config/daprivatecoder/config.toml`, with no key in it, and no password but one
  written into it by hand while the keyring couldn't take it ([above](#keys-and-passwords)); the
  folders chosen for your editor (`editor-folders.json`) and the window's own choices
  (`window.json`) beside it, in a folder only you can open. These files, a session's, the
  commands the app installs and an editor's settings it changes are each written whole or not at
  all (a file of its own, readable only by you from the start, put in place once it is on the
  disk), so a crash or a full disk never leaves half of one.
- **The request log**: `~/.local/state/daprivatecoder/requests.log` (and one older file once it
  passes 5 MB), readable only by you, in a folder only you can open: each session's start (its profile, models, provider address
  without a password, folder and editor), each request (model, how it was sent and, sealed, with
  which suite, status, tokens, cost, seconds, how long it waited for its turn, and errors without an address's password), each
  enclave's attestation and what was attested (with the suite its key seals with), each TEE reply's check (and with the setting on, who ran its model, as RedPill's record
  said), each image described and each search. Never what was said.
- **Running sessions** keep private files in `~/.local/state/daprivatecoder/sessions/`. Each
  session has its settings and token, launch provider, service, models, folder and editor. Plan
  sessions also report active and waiting counts. The files go away with the session.
  The app holds `window.lock` while open. The `limits/` folder holds timestamps for rate limits.
  The window shares the local port, status and run identifier in `tinfoil-proxy.json`.
  The empty `tinfoil-sign-in.lock` file coordinates sign-out with the command line.
  The proxies write errors to `proxy-errors.log`.
- **The editor's script** in `~/.local/share/daprivatecoder/editor/`, in a folder only you can open
  (set so as the window starts, where an earlier version left it open to your group or to everyone),
  and, if you installed them, `claude-private` and `daprivatecoder` in `~/.local/bin`. With the editor's switch on, its user
  settings name the script, and a copy of them from before is kept beside them
  (`*.daprivatecoder-backup`). From source, Tinfoil's V3 verifier in
  `~/.local/share/daprivatecoder/tinfoil-v3/`, where `tools/install_tinfoil_v3.py` puts it.
- **For a Tinfoil plan**: Tinfoil's proxy, once you install it, in
  `~/.local/share/daprivatecoder/tinfoil-proxy/`, and once you sign in, its sign-in, in
  `~/.tinfoil/proxy_auth.json`.
- **Your keyring**: your API keys, and an address typed with a password.
- **Public records the private models' checks fetched**: Sigstore's library keeps its public trust
  root in its own folders (`~/.local/share/sigstore-python` and `~/.cache/sigstore-python`).
  Tinfoil's software would cache what it fetches (a processor's certificate, which names the chip,
  among them) in `~/.cache/tinfoil`; the app keeps it from writing anything there.
- **Claude Code's own files**: Claude Code keeps its conversations, settings and history in
  `~/.claude`, as it always does, in the clear on this computer, whichever kind of session they
  were. DA Private Coder doesn't change that.

Kept only in memory, and gone when the part of the app that holds them stops: your keys once read
from the keyring, the window's token, the private sessions' cache keys (Tinfoil's too), the enclaves'
attestations themselves, Chutes' instances' and their one-time numbers (the log keeps what was found), Intel's records and NVIDIA's keys the checks fetched, and
RedPill's session records.

A crash writes none of it to disk: each of the app's own processes (the window, the commands, a
session's proxy and search server, and the check of the pages Claude Code reads) turns core dumps off
as it starts: the system may not take a core of it, the core size limit is 1 (which the kernel
refuses outright, where a limit of 0 is ignored by systemd's crash collector), and the core's memory
filter is empty. Claude Code, which `claude-private` starts, and what the window opens for you (your
editor, a terminal) begin with that limit and filter too, and may raise the limit again (`ulimit -c`).
The desktop's file-dialog service (xdg-desktop-portal) won't serve a process set this way, so
where your desktop asks programs for its dialogs (`GTK_USE_PORTAL=1`), the folder chooser is GTK's
own; what the app starts for you, the web browser it opens included, still gets your desktop's choice.

The folder chooser leaves your recent files list as it was: GTK's chooser adds the folder you choose
to the desktop's recent files list (`~/.local/share/recently-used.xbel`) and rewrites the whole list
as it does, dropping entries older than 30 days, then again as the app quits, and the app puts the
list back as it was, byte for byte, after each of those writes, and after one that comes before your
choice reaches the app (as a place typed into its location bar can). A change another program makes
to the list in the quarter of a second around your choice, or as the app quits, is lost, as GTK's own
write would lose it.

## What the app can't protect you from

- **What isn't sealed is read.** NanoGPT reads everything sent to a TEE model, and NanoGPT or your
  other provider, and the company running the model, everything sent to a standard one. Even a
  private model's requests show NanoGPT when, how much and what they cost.
- **Chutes' `-TEE` models rest on Chutes' word for the program that holds the key**, and Tinfoil's
  router on its published code for where it hands a request; both are preliminary here
  ([Private sessions](#on-tinfoil-directly-preliminary), [TEE sessions](#on-chutes-preliminary)).
- **A TEE attestation shows hardware, not software.** It shows genuine, current hardware holding a
  live key, bound to the app's fresh number; not which software that machine runs, and for a model
  RedPill serves, the machine that runs the model is RedPill's word. (A private model's attestation
  checks its software too, against Tinfoil's signed release.)
- **Search companies read your searches, and keep what they keep.** Only Linkup, and Exa behind
  Tinfoil's search, keep nothing, by what they and Tinfoil say.
- **Claude Code acts on your computer.** It reads your files, runs commands and talks to the MCP
  servers you added, by its own permission rules: DA Private Coder sees only what it sends its
  model, its searches and the addresses WebFetch reads. A page WebFetch reads sees your internet
  address, and text in a page or a file can try to steer the model: read what Claude Code asks to
  run before you allow it.
- **A key over plain http** to another machine on your network, once you have said yes, is readable
  by anyone on that network ([above](#keys-and-passwords)).
- **Your computer itself.** Anyone, or anything, that already controls your account or your
  computer can read what the app and Claude Code keep there.

## Reporting a vulnerability

Please report it privately, as [SECURITY.md](../SECURITY.md) says, not in a public issue or pull
request. It lists what is in scope: anything that breaks one of the promises above.
