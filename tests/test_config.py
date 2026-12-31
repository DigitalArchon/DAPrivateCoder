"""The settings file, and the https rule for the addresses in it."""

from dataclasses import replace

import pytest

from daprivatecoder import config
from daprivatecoder.config import ConfigError, parse
from daprivatecoder.netpolicy import InsecureURL, check_url, is_local_host, is_secure


def test_the_defaults_are_written_on_first_use_and_read_back():
    cfg = config.load()
    assert cfg.path == config.config_path() and cfg.path.read_text() == config.DEFAULT_TEXT
    private, tee, standard = cfg.profile("private"), cfg.profile("tee"), cfg.profile("standard")
    assert private.private and private.models == ("private/glm-5-3", "private/kimi-k3-1-pro", "private/deepseek-v4-1-flash-1214")
    # a private session reasons at medium (the author, Dec 2026: coding wants medium or high); TEE and standard ones
    # at low: high took about four times as long for the same result (a live test of GLM-5.3, Nov 2026)
    assert private.vision_model == "private/deepseek-v4-1-flash-1214" and private.reasoning == "medium"
    assert {p.reasoning for p in (tee, standard)} == {p.check_effort for p in (private, tee, standard)} == {"low"}
    assert tee.kind == "tee" and tee.models == ("TEE/glm-5.3", "TEE/kimi-k3", "TEE/glm-5.3-flash")
    assert not standard.private and standard.model == "z-ai/glm-5.3" and standard.provider == "nanogpt"
    assert cfg.base_url == "https://nano-gpt.com/api/v1" and cfg.claude == ""


def test_a_private_profile_takes_private_models_only():
    for key in ("model", "opus_model", "fast_model", "vision_model"):
        models = {"model": "private/glm-5-3", key: "z-ai/glm-5.3"}
        text = "[profiles.p]\nprivate = true\n" + "".join(f'{k} = "{v}"\n' for k, v in models.items())
        with pytest.raises(ConfigError, match=f"{key} is 'z-ai/glm-5.3', which isn't a NanoGPT Private Mode model"):
            parse(text)
    p = parse('[profiles.p]\nprivate = true\nmodel = " Private/GLM-5-3 "\n').profile("p")
    assert p.model == p.opus_model == p.fast_model == "private/glm-5-3"     # the others default to the model
    assert p.models == ("private/glm-5-3",)
    # an effort the file doesn't name: its kind's default, a private profile's medium and another's low; one it
    # names is kept (a settings file is never changed for another default)
    assert p.reasoning == "medium" and p.check_effort == "low"
    assert parse('[profiles.s]\nmodel = "z-ai/glm-5.3"\n').profile("s").reasoning == "low"
    assert parse('[profiles.p]\nprivate = true\nmodel = "private/glm-5-3"\nreasoning = "low"\n').profile("p").reasoning == "low"


def test_mistakes_in_the_file_are_said_plainly():
    with pytest.raises(ConfigError, match="isn't valid TOML"):
        parse("[profiles.p\n")
    with pytest.raises(ConfigError, match="model is missing"):
        parse("[profiles.p]\nprivate = true\n")
    with pytest.raises(ConfigError, match="reasoning must be one of"):
        parse('[profiles.p]\nmodel = "x"\nreasoning = "none"\n')
    with pytest.raises(ConfigError, match="private must be true or false"):
        parse('[profiles.p]\nmodel = "x"\nprivate = "yes"\n')
    with pytest.raises(ConfigError, match="lower-case letters"):
        parse('[profiles.Big]\nmodel = "x"\n')
    with pytest.raises(ConfigError, match=r"no profile called 'gone'.*there are: p"):
        parse('[profiles.p]\nmodel = "x"\n').profile("gone")


def test_the_base_url_must_be_https_unless_local_or_an_onion():
    with pytest.raises(ConfigError, match="plain http to nano-gpt.com"):
        parse('base_url = "http://nano-gpt.com/api/v1"\n')
    assert parse('base_url = "http://127.0.0.1:8000/v1/"\n').base_url == "http://127.0.0.1:8000/v1"
    onion = "http://" + "a" * 56 + ".onion/api/v1"
    assert parse(f'base_url = "{onion}"\n').base_url == onion
    with pytest.raises(ConfigError, match="full https:// URL"):
        parse('base_url = "nano-gpt.com"\n')


def test_the_https_rule():
    for ok in ("https://nano-gpt.com/api/v1", "http://localhost:8080", "http://192.168.1.5/v1", "http://[::1]:9/x",
               "http://box.local/v1", "http://10.0.0.2", "http://" + "b" * 56 + ".onion/"):
        assert is_secure(ok), ok
        assert check_url(ok) == ok
    for bad in ("http://nano-gpt.com", "http://8.8.8.8", "http://192.168.1.50./v1", "ftp://nano-gpt.com", "http://.onion",
                "http://evil.example/x.onion"):
        assert not is_secure(bad), bad
        with pytest.raises(InsecureURL):
            check_url(bad)


def test_an_address_is_judged_as_it_will_be_sent():
    """A space, a backslash or a control character, on which Python's parser and the HTTP library's don't agree where
    a host ends, and a .local, .localhost or .onion name that a resolver wouldn't read as written, are refused (DA
    Toolkit's and DA Assistant's netguard)."""
    for bad in ("http://evil\\.local/v1", "http://evil.example\\@localhost/v1", "https://nano-gpt.com /api/v1",
                "http://box\t.local/v1", "https://nano-gpt.com/api\x00/v1", "http://a\u2028b.local/", "http://a%2f.local/v1",
                "http://a%2e.localhost/v1", "http://x%2fy.onion/", "http://evil.example%2f.local/v1"):
        assert not is_secure(bad), bad
        with pytest.raises(InsecureURL):
            check_url(bad)
    for host in ("a%2f.local", "evil\\.local", "x/y.local", "a b.localhost"):
        assert not is_local_host(host), host
    for good in ("http://box.local/v1", "http://my-box_2.local:8080/v1", "http://api.localhost/v1",
                 "http://[fe80::1%25eth0]:8080/v1", "https://nano-gpt.com/api/v1"):
        assert is_secure(good) and check_url(good) == good, good
    with pytest.raises(ConfigError, match="a backslash or a control character"):
        parse('base_url = "https://nano-gpt.com\\\\@127.0.0.1/api/v1"\n')


def test_web_search_is_linkup_in_a_private_profile_unless_chosen_otherwise():
    cfg = config.load()
    assert cfg.profile("private").web_search == "zero-retention" and cfg.profile("standard").web_search == "best"
    assert parse('[profiles.p]\nprivate = true\nmodel = "private/glm-5-3"\n').profile("p").web_search == "zero-retention"
    assert parse('[profiles.p]\nmodel = "z-ai/glm-5.3"\n').profile("p").web_search == "best"
    p = parse('[profiles.p]\nprivate = true\nmodel = "private/glm-5-3"\nweb_search = "best"\n').profile("p")
    assert p.private and p.web_search == "best"
    p = parse('[profiles.p]\nprivate = true\nmodel = "private/glm-5-3"\nweb_search = "tinfoil"\n').profile("p")
    assert p.private and p.web_search == "tinfoil"
    with pytest.raises(ConfigError, match="web_search must be one of zero-retention, tinfoil, best, off"):
        parse('[profiles.p]\nmodel = "x"\nweb_search = "kagi"\n')


def test_settings_saved_from_the_window_keep_their_notes_and_read_back_the_same():
    cfg = config.load()
    changed = cfg.with_profile(replace(cfg.profile("private"), model="private/kimi-k3", web_search="best"))
    saved = config.save(changed)
    assert saved.profile("private").model == "private/kimi-k3" and saved.profile("private").web_search == "best"
    text = config.config_path().read_text()
    assert "# Web search. A search company reads every query" in text and 'model = "private/kimi-k3"' in text
    assert config.load().profiles == saved.profiles
    with pytest.raises(ConfigError, match="isn't a NanoGPT Private Mode model"):
        config.save(cfg.with_profile(replace(cfg.profile("private"), opus_model="z-ai/glm-5.3")))
    assert config.load().profiles == saved.profiles                     # nothing written


def test_a_tee_profile_takes_tee_or_private_models_and_only_nanogpts():
    tee = '[profiles.t]\nkind = "tee"\nmodel = "TEE/kimi-k3"\n'
    p = parse(tee + 'fast_model = "private/deepseek-v4-1-flash"\n').profile("t")
    assert p.kind == "tee" and p.models == ("TEE/kimi-k3", "private/deepseek-v4-1-flash")
    for key in ("model", "opus_model", "fast_model", "vision_model"):
        models = {"model": "TEE/kimi-k3", key: "z-ai/glm-5.3"}
        with pytest.raises(ConfigError, match=f"{key} is 'z-ai/glm-5.3', which isn't one of NanoGPT's TEE models"):
            parse('[profiles.t]\nkind = "tee"\n' + "".join(f'{k} = "{v}"\n' for k, v in models.items()))
    with pytest.raises(ConfigError, match="a tee profile's models are NanoGPT's"):
        parse(tee + 'provider = "openrouter"\n')
    with pytest.raises(ConfigError, match="kind must be one of private, tee, standard"):
        parse('[profiles.t]\nkind = "secret"\nmodel = "x"\n')


def test_a_standard_profile_takes_any_provider_and_another_only_over_https():
    p = parse('[profiles.s]\nkind = "standard"\nprovider = "openrouter"\nmodel = "z-ai/glm-5.3"\n')
    cfg = parse('[profiles.s]\nkind = "standard"\nprovider = "openrouter"\nmodel = "z-ai/glm-5.3"\n')
    assert p.profile("s").provider == "openrouter" and cfg.provider_url(cfg.profile("s")) == "https://openrouter.ai/api/v1"
    custom = '[profiles.s]\nkind = "standard"\nprovider = "custom"\nmodel = "m"\n'
    with pytest.raises(ConfigError, match="base_url is missing"):
        parse(custom)
    with pytest.raises(ConfigError, match="https"):
        parse(custom + 'base_url = "http://llm.example.com/v1"\n')         # not local: refused, never rewritten
    for ok in ("https://llm.example.com/v1/", "http://127.0.0.1:8080/v1", "http://192.168.1.20:11434/v1"):
        cfg = parse(custom + f'base_url = "{ok}"\n')
        assert cfg.provider_url(cfg.profile("s")) == ok.rstrip("/")
    with pytest.raises(ConfigError, match="provider must be one of"):
        parse('[profiles.s]\nprovider = "acme"\nmodel = "m"\n')


def test_routes_are_kept_for_models_they_apply_to_and_saved_with_their_notes():
    text = '[profiles.s]\nkind = "standard"\nmodel = "z-ai/glm-5.3"\n[profiles.s.routes]\n' \
           '"z-ai/glm-5.3" = { priority = "host", host = "parasail", host_name = "Parasail", fp8 = true }\n' \
           '"moonshotai/kimi-k3" = { priority = "auto" }\n"TEE/kimi-k3" = { priority = "speed" }\n'
    p = parse(text).profile("s")
    assert p.routes == {"z-ai/glm-5.3": {"priority": "host", "fp8": True, "host": "parasail", "host_name": "Parasail"}}
    cfg = config.load()
    saved = config.save(cfg.with_profile(p))
    assert saved.profile("s").routes == p.routes and "[profiles.s.routes]" in config.config_path().read_text()
    with pytest.raises(ConfigError, match="the route for z-ai/glm-5.3: A route here is one of"):
        parse(text.replace('"host", host', '"speed", host').replace("speed", "fastest", 1))
    with pytest.raises(ConfigError, match="one of: auto, latency"):                        # OpenRouter has no speed
        parse('[profiles.s]\nprovider = "openrouter"\nmodel = "z-ai/glm-5.3"\n[profiles.s.routes]\n'
              '"z-ai/glm-5.3" = { priority = "speed" }\n')


def test_the_three_kinds_of_session_are_always_there_and_the_first_files_still_load():
    cfg = parse('[profiles.private]\nprivate = true\nmodel = "private/kimi-k3"\n'
                '[profiles.nano]\nprivate = false\nmodel = "z-ai/glm-5.3"\n')
    assert cfg.profile("private").model == "private/kimi-k3" and cfg.profile("nano").kind == "standard"
    assert cfg.profile("tee") == config.DEFAULTS.profile("tee") and cfg.profile("standard").kind == "standard"


def test_the_private_and_tee_profiles_are_those_kinds_whatever_a_hand_written_file_leaves_out():
    """claude-private, the window's Private session and the editor's choices run [profiles.private] by
    name: one written without a kind is private (its models then must be), never standard in the clear."""
    with pytest.raises(ConfigError, match="A private profile only uses those"):
        parse('[profiles.private]\nmodel = "private/glm-5-3"\nfast_model = "z-ai/glm-5.3"\n')
    assert parse('[profiles.private]\nmodel = "private/glm-5-3"\n').profile("private").kind == "private"
    assert parse('[profiles.tee]\nmodel = "TEE/glm-5.3"\n').profile("tee").kind == "tee"
    for name, kind in (("private", "standard"), ("tee", "private")):
        with pytest.raises(ConfigError, match=f"the {name} profile is what {name} sessions run on"):
            parse(f'[profiles.{name}]\nkind = "{kind}"\nmodel = "private/glm-5-3"\n')
    with pytest.raises(ConfigError, match="a profile's name"):
        parse('[profiles."dev\\n"]\nmodel = "z-ai/glm-5.3"\n')


def test_the_context_window_is_200k_unless_said_and_read_back_as_written():
    assert config.DEFAULTS.profile("private").context == 200_000
    cfg = parse('[profiles.private]\nmodel = "private/glm-5-3"\ncontext = 1000000\n')
    assert cfg.profile("private").context == 1_000_000
    assert parse(config.render(cfg)).profile("private").context == 1_000_000
    assert "where Claude Code compacts it" in config.render(cfg)
    for wrong in ("50000", '"1M"', "true", "2000000"):
        with pytest.raises(ConfigError, match="context must be a number of tokens"):
            parse(f'[profiles.private]\nmodel = "private/glm-5-3"\ncontext = {wrong}\n')


def test_naming_a_tee_replys_provider_is_a_setting_off_by_default_that_says_where_it_goes():
    """The author, Nov 11 2026, of SealedLore's "Name the provider behind each TEE reply": "Port it, off by default,
    include the warning to the user about what it does". The window says the same note (config.TEE_UPSTREAMS_NOTE)."""
    cfg = config.load()
    assert cfg.tee_name_upstreams is False and "tee_name_upstreams = false" in cfg.path.read_text()
    note = config.TEE_UPSTREAMS_NOTE
    for said in ("connects to api.redpill.ai directly, not through NanoGPT", "RedPill sees this computer's internet address",
                 "that one of its models was used around then", "Only the session's id is sent, never your messages or your key",
                 "one small download a model an hour", "never for models Chutes serves, whose records are megabytes each",
                 "What it names is RedPill's word, matched to the receipt the attested gateway signed"):
        assert said in note, said
    assert " ".join(line.removeprefix("# ") for line in cfg.path.read_text().splitlines()
                    if line.startswith("# ")).count("connects to api.redpill.ai directly") == 1
    saved = config.save(replace(cfg, tee_name_upstreams=True))
    assert saved.tee_name_upstreams is True and config.load().tee_name_upstreams is True
    assert "tee_name_upstreams = true" in cfg.path.read_text()
    with pytest.raises(ConfigError, match="tee_name_upstreams must be true or false"):
        parse('tee_name_upstreams = "yes"\n')


def test_a_running_session_reads_whether_to_name_providers_afresh_and_no_when_it_cant(tmp_path):
    """A session's proxy asks before each TEE reply's check (proxy.Proxy name_upstreams): switched off, nothing more
    goes to api.redpill.ai, as closing the window stops the next request. A file that can't be read says no."""
    path = tmp_path / "config.toml"
    assert config.names_upstreams(path) is False                     # none there
    config.save(replace(config.load(path), tee_name_upstreams=True), path)
    assert config.names_upstreams(path) is True
    config.save(replace(config.load(path), tee_name_upstreams=False), path)
    assert config.names_upstreams(path) is False
    for broken in ("tee_name_upstreams = [true\n", "tee_name_upstreams = \"true\"\n", "\udcff"):
        path.write_text(broken, errors="surrogateescape")
        assert config.names_upstreams(path) is False, broken


def test_a_saved_model_is_kept_when_the_default_changes():
    """NanoGPT stopped offering private/kimi-k3 on Nov 11 2026, and the private profile's Opus is Kimi K3.1 Pro now.
    The settings file is written with every setting on first use, so one written before names private/kimi-k3
    itself: it is kept, never swapped for the new default (the window, `daprivatecoder check` and a session's
    refusal say it's no longer offered). Only a new settings file has the new one."""
    assert config.load().profile("private").opus_model == "private/kimi-k3-1-pro"        # a new file
    before = config.DEFAULT_TEXT.replace('opus_model = "private/kimi-k3-1-pro"', 'opus_model = "private/kimi-k3"')
    assert before != config.DEFAULT_TEXT
    config.config_path().write_text(before)
    cfg = config.load()
    assert cfg.profile("private").opus_model == "private/kimi-k3"
    config.save(cfg)                                    # saved again, from the window: still the user's choice
    assert config.load().profile("private").opus_model == "private/kimi-k3"
    assert 'opus_model = "private/kimi-k3"\n' in config.config_path().read_text()


def test_the_settings_and_state_folders_are_this_users_alone(tmp_path, monkeypatch):
    """The request log, each session's token and what it runs where, the window's lock and the settings were in folders
    made as the umask said, which lets every user of the computer list them (0755): this user's alone now, made so
    or set so if they were there already. A --config file's folder elsewhere is left as it is."""
    import os
    import stat

    from daprivatecoder import gate, launcher
    from daprivatecoder.usagelog import UsageLog

    def mode(path) -> int:
        return stat.S_IMODE(os.stat(path).st_mode)
    old = os.umask(0o022)
    try:
        config.load()                                       # made now
        assert mode(config.config_dir()) == 0o700
        UsageLog(config.state_dir() / "requests.log", "s").write("session")
        assert mode(config.state_dir()) == 0o700
        # there already, as an earlier version made them
        for folder in (config.config_dir(), config.state_dir()):
            os.chmod(folder, 0o755)
        config.load()
        assert mode(config.config_dir()) == 0o700
        monkeypatch.setattr(gate, "_held", None)
        gate.hold()
        assert mode(config.state_dir()) == 0o700
        os.chmod(config.state_dir(), 0o755)
        launcher.write_settings(["--settings", "{}"], 4242)
        assert mode(config.state_dir()) == 0o700 and mode(launcher.sessions_dir()) == 0o700
        # a settings file of the user's choosing elsewhere: its folder isn't the app's to change
        elsewhere = tmp_path / "mine"
        elsewhere.mkdir(mode=0o755)
        config.load(elsewhere / "config.toml")
        assert mode(elsewhere) == 0o755
    finally:
        os.umask(old)
        if gate._held is not None:
            os.close(gate._held)


def test_the_data_folder_of_the_editors_script_is_this_users_alone(tmp_path, monkeypatch):
    """~/.local/share/daprivatecoder, which holds the editor's script (editor/claude-editor), was made as the umask said
    (0775 where it is 002, as on Mint and Ubuntu), as the settings and state folders were: this user's alone now, made
    so, and set so as the window starts where an earlier version left it open. Never made where nothing was written,
    and ~/.local/bin, which isn't the app's, is left as it is."""
    import os
    import stat

    from daprivatecoder import commands

    def mode(path) -> int:
        return stat.S_IMODE(os.stat(path).st_mode)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))   # never the user's, whatever their environment says
    data = tmp_path / "data" / "daprivatecoder"
    assert config.data_dir() == data and commands.wrapper_dir() == data / "editor"
    old = os.umask(0o002)
    try:
        commands.refresh()                                  # the window starting before anything was written
        assert not data.exists()
        script = commands.write_editor_script()
        assert script.parent == data / "editor"
        assert mode(data) == 0o700 and mode(data / "editor") == 0o700
        assert mode(script) == 0o755                        # the script itself still runs
        # there already, as an earlier version made them: set so as the window starts
        for folder in (data, data / "editor"):
            os.chmod(folder, 0o775)
        commands.refresh()
        assert mode(data) == 0o700 and mode(data / "editor") == 0o700
        os.chmod(data, 0o775)
        (data / "editor" / "claude-editor").unlink()
        os.rmdir(data / "editor")
        commands.refresh()                                  # the folder alone, no script in it any more
        assert mode(data) == 0o700
        # the terminal commands' folder is the user's PATH, not the app's: made as the umask says, never set
        commands.install()
        assert mode(commands.bin_dir()) == 0o775
    finally:
        os.umask(old)


def test_webkit_keeps_nothing_of_the_window_on_disk():
    """WebKit, given a context of its own, keeps an app's HSTS list, storage salts and caches in folders named after
    the program under the data and cache folders, made as the umask says (DA Assistant's found 0775). The window is
    started in pywebview's private mode, whose GTK backend gives WebKit an ephemeral context: nothing of the window's
    is written there, and no such folder is made (checked from the AppImage under Xvfb, Nov 15 2026)."""
    import inspect
    import re
    from pathlib import Path

    gtk = pytest.importorskip("webview.platforms.gtk")
    app = (Path(config.__file__).parent / "app.py").read_text(encoding="utf-8")
    assert re.search(r"webview\.start\([^)]*private_mode=True", app)
    backend = inspect.getsource(gtk)
    assert re.search(r"if _state\['private_mode'\]:\s+(#[^\n]*\n\s+)?web_context = webkit\.WebContext\.new_ephemeral\(\)",
                     backend)


def test_auto_modes_checks_have_an_effort_of_their_own(tmp_path):
    """check_effort: how hard the model reasons when it checks an action in auto mode, apart from the session's;
    written out with the rest, low unless the file says otherwise, and only one of the four levels."""
    cfg = config.load()
    cfg = cfg.with_profile(replace(cfg.profile("standard"), reasoning="high", check_effort="medium"))
    config.save(cfg)
    text = cfg.path.read_text()
    assert 'check_effort = "medium"' in text and "how hard the model reasons when it checks an action in auto mode" in text
    standard = config.load().profile("standard")
    assert (standard.reasoning, standard.check_effort) == ("high", "medium")
    cfg.path.write_text(text.replace('check_effort = "medium"', 'check_effort = "turbo"'))
    with pytest.raises(config.ConfigError, match="check_effort must be one of low, medium, high, max"):
        config.load()
    cfg.path.write_text(text.replace('check_effort = "medium"\n', ""))
    assert config.load().profile("standard").check_effort == "low"
