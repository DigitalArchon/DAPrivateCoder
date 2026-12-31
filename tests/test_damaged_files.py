"""A file that isn't as DA Private Coder (or the editor) writes it is said so, or read as far as it is: never a
Python error in the commands, nor a window that shows nothing or doesn't open (until Dec 2026)."""

import json

import pytest

from daprivatecoder import cli, config, editor, launcher, manager
from daprivatecoder.config import ConfigError

LATIN_1 = "# café\n".encode("latin-1")            # a note typed in an editor that saved the file as Latin-1


def test_a_settings_file_that_isnt_utf8_is_said_so(capsys):
    config.load()
    path = config.config_path()
    path.write_bytes(LATIN_1 + path.read_bytes())
    with pytest.raises(ConfigError, match="isn't UTF-8 text") as e:
        config.load()
    assert str(path) in str(e.value)
    assert config.names_upstreams() is False                       # read afresh by a session: no, on a file unread
    # the commands say it as any other mistake in the file, and the window shows the rest of what is set up
    assert cli.main(["status"]) == 1 and "isn't UTF-8 text" in capsys.readouterr().err
    state = manager.Manager().state()
    assert "isn't UTF-8 text" in state["config_error"] and state["config"] is None


def test_the_settings_file_is_read_as_utf8_whatever_the_locale_says():
    """In a Python of its own whose locale's encoding is ASCII (UTF-8 mode off, as under a locale that isn't UTF-8):
    the file's own notes have characters past ASCII in them, so the defaults it had just written couldn't be read."""
    import os
    import subprocess
    import sys
    assert not config.DEFAULT_TEXT.isascii()
    config.load()
    code = ("import locale; from daprivatecoder import config; "
            "assert locale.getencoding().lower() not in ('utf-8', 'utf8'), locale.getencoding(); "
            "print(config.load().profile('private').model, config.names_upstreams())")
    done = subprocess.run([sys.executable, "-X", "utf8=0", "-c", code], capture_output=True, text=True, timeout=60,
                          env={**os.environ, "LC_ALL": "C", "PYTHONCOERCECLOCALE": "0", "PYTHONPATH": os.pathsep.join(sys.path)})
    assert done.returncode == 0, done.stderr
    assert done.stdout.split() == ["private/glm-5-3", "False"]


@pytest.mark.parametrize("text", ["[]", '"dark"', "7", "null", '{"recent": null}', '{"recent": 5}',
                                  '{"recent": "/home/u/code"}', '{"recent": {"a": 1}}', '{"theme": ["dark"]}'])
def test_window_preferences_not_as_written_are_read_as_far_as_they_are(text):
    m = manager.Manager()
    path = manager.prefs_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    prefs = m.prefs()
    assert prefs == {"theme": "dark", "recent": [], "start": "private", "setup": "nanogpt", "told_tray_library": False,
                     "tinfoil_proxy": True}
    assert m.state()["theme"] == "dark"                            # the window's look at what is set up goes on
    m.set_theme("light")                                           # and a change writes the file as it should be
    assert json.loads(path.read_text()) == {**prefs, "theme": "light"}


def test_what_the_window_preferences_do_hold_is_kept():
    m = manager.Manager()
    path = manager.prefs_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"theme": "light", "recent": ["/a", 3, "/b"], "start": "tee"}))
    assert m.prefs()["recent"] == ["/a", "/b"] and m.prefs()["theme"] == "light" and m.prefs()["start"] == "tee"


def test_an_editors_settings_that_arent_utf8_are_no_switch_of_ours_and_never_an_error(tmp_path):
    path = tmp_path / "settings.json"
    path.write_bytes(b'{"editor.fontFamily": "caf\xe9", "' + editor.KEY.encode() + b'": "/x/claude-private"}')
    assert editor.current(path) is None
    with pytest.raises(editor.EditorError, match="couldn't be read"):      # and it is left as it is
        editor.switch(path, None)
    path.write_text('{"editor.fontFamily": "café", "' + editor.KEY + '": "/x/claude-private"}', encoding="utf-8")
    assert editor.current(path) == "/x/claude-private"


def test_a_settings_file_given_to_claude_code_that_isnt_utf8_is_said_so(tmp_path):
    path = tmp_path / "given.json"
    path.write_bytes(b'{"env": {"A": "caf\xe9"}}')
    with pytest.raises(launcher.LaunchError, match="couldn't be read"):
        launcher._settings_value(str(path))
    path.write_text('{"env": {"A": "café"}}', encoding="utf-8")
    assert launcher._settings_value(str(path)) == {"env": {"A": "café"}}
