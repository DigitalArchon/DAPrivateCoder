"""DA Private Coder isn't dumpable, and xdg-desktop-portal refuses a process that isn't: where the
desktop asks GTK for the portal's dialogs, the app's own process asks for GTK's, and what it starts
keeps the desktop's choice."""

from daprivatecoder import app, hostenv


def test_the_portal_is_asked_for_by_nothing_of_the_apps_own(monkeypatch):
    monkeypatch.setattr(hostenv, "ORIGINAL", {})
    monkeypatch.setenv("GTK_USE_PORTAL", "1")
    app.own_dialogs()
    assert app.os.environ["GTK_USE_PORTAL"] == "0"
    assert hostenv.host_env()["GTK_USE_PORTAL"] == "1"


def test_a_desktop_that_asks_for_no_portal_is_left_as_it_is(monkeypatch):
    monkeypatch.setattr(hostenv, "ORIGINAL", {})
    monkeypatch.delenv("GTK_USE_PORTAL", raising=False)
    app.own_dialogs()
    assert "GTK_USE_PORTAL" not in app.os.environ
    assert "GTK_USE_PORTAL" not in hostenv.host_env()


def test_the_browser_the_app_opens_gets_the_desktops_choice_and_the_app_keeps_its_own(monkeypatch):
    """The browser was started with this process's environment, GTK_USE_PORTAL=0 among it, which the browser's own
    dialogs would then follow: it is started with the user's own (hostenv.open_url, hostenv.user_env), where what the
    desktop asked for stands, and this process's 0 is never touched. The cross-app standard, Nov 2026."""
    monkeypatch.setattr(hostenv, "ORIGINAL", {})
    monkeypatch.setenv("GTK_USE_PORTAL", "1")
    app.own_dialogs()
    seen = []

    class Popen:
        def __init__(self, argv, env=None, **kw):
            seen.append((argv[-1], env.get("GTK_USE_PORTAL")))
    monkeypatch.setattr(hostenv.subprocess, "Popen", Popen)
    monkeypatch.setattr(hostenv, "_browsers", lambda url, env: [["xdg-open", url]])
    opener = app.browser_opener(4321, type("L", (), {"new": staticmethod(lambda: "code")})())
    assert opener() is True
    assert seen == [("http://127.0.0.1:4321/#c=code", "1")]
    assert app.os.environ["GTK_USE_PORTAL"] == "0"
    # one that fails to start is said so (False), and leaves this process's as it was
    def fails(argv, **kw):
        raise OSError("no browser")
    monkeypatch.setattr(hostenv.subprocess, "Popen", fails)
    assert hostenv.open_url("http://127.0.0.1:1/") is False
    assert app.os.environ["GTK_USE_PORTAL"] == "0"
