"""Offline Jira API authentication and unified toolbar regressions."""
import asyncio
import base64

import httpx
import pytest

from tui_platform.desktop.jira_auth import JiraCredentials, SessionConfig, test_connection as check_connection


def credentials():
    return JiraCredentials.from_fields("https://jira.example.test/login.jsp", "dev", "test-password")


def test_login_url_normalized_and_password_hidden():
    auth = credentials()
    assert auth.base_url == "https://jira.example.test"
    assert "test-password" not in repr(auth)
    assert JiraCredentials.from_fields("https://jira.example.test/jira/login.jsp", "dev", "pw").base_url.endswith("/jira")
    for url in ("http://jira.example.test", "https://dev:pass@jira.example.test",
                "https://jira.example.test/?token=secret", "https://jira.example.test:invalid"):
        with pytest.raises(ValueError):
            JiraCredentials.from_fields(url, "dev", "pw")


def test_authentication_uses_basic_and_never_follows_redirects():
    async def scenario():
        requests = []
        def handler(request):
            requests.append(request)
            assert str(request.url) == "https://jira.example.test/rest/api/2/myself"
            assert request.headers["authorization"] == "Basic " + base64.b64encode(b"dev:test-password").decode()
            return httpx.Response(200, json={"name": "dev"})
        result = await check_connection(credentials(), transport=httpx.MockTransport(handler))
        assert result.ok
        assert len(requests) == 1

        def redirected(request):
            requests.append(request)
            return httpx.Response(302, headers={"location": "https://unrelated.example.test/"})
        result = await check_connection(credentials(), transport=httpx.MockTransport(redirected))
        assert not result.ok and "redirected" in result.message
        assert len(requests) == 2

        for status in (401, 403, 404):
            result = await check_connection(credentials(), transport=httpx.MockTransport(lambda r: httpx.Response(status)))
            assert not result.ok and str(status) in result.message
        result = await check_connection(credentials(), transport=httpx.MockTransport(lambda r: httpx.Response(200, text="<html>Login</html>")))
        assert not result.ok
    asyncio.run(scenario())


def test_session_config_does_not_store_username_or_password():
    config = SessionConfig()
    path = config.path
    try:
        env = config.environment(credentials())
        assert env["JIRA_API_TOKEN"] == "test-password"
        assert env["JIRA_API_USERNAME"] == "dev"
        assert env["JIRA_TUI_CONFIG_FILE"] == str(path)
        assert "test-password" not in path.read_text()
        assert "dev" not in path.read_text()
        assert path.stat().st_mode & 0o777 == 0o600
        assert "use_bearer_authentication: false" in path.read_text()
    finally:
        config.close()
    assert not path.exists()


def test_top_authentication_opens_jira_inline_and_clears_password(monkeypatch, tmp_path):
    from textual.widgets import Button, Input
    from tui_platform.desktop.jira_auth_panel import JiraAuthPanel
    from tui_platform.desktop.jira_view import JiraPane
    from tui_platform.desktop.jira_board_view import JiraBoard
    from tui_platform.desktop import jira_auth_panel
    from tui_platform.desktop.jira_auth import ConnectionResult
    from tui_platform.workspace import PlatformWorkspace

    async def successful(_):
        return ConnectionResult(True, "Jira API authentication successful.")

    async def no_network(self, api):
        self.status("Test board catalog loaded.")
    monkeypatch.setattr(JiraBoard, "_load_boards", no_network)
    monkeypatch.setattr(jira_auth_panel, "test_connection", successful)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    async def scenario():
        app = PlatformWorkspace()
        async with app.run_test(size=(150, 48)) as pilot:
            app.switch_platform("jira")
            await pilot.pause()
            assert not app.query_one("#auth-toggle", Button).disabled
            screen = app.screen
            app.action_toggle_auth()
            await pilot.pause()
            panel = app.query_one(JiraAuthPanel)
            assert panel.display and app.screen is screen
            password = panel.query_one("#jira-auth-password", Input)
            assert password.password
            password.value = "test-password"
            app.switch_platform("aws")
            await pilot.pause()
            assert not panel.display and not password.value
            app.switch_platform("jira")
            app.action_toggle_auth()
            await pilot.pause()
            panel.query_one("#jira-auth-url", Input).value = "https://jira.example.test/login.jsp"
            panel.query_one("#jira-auth-username", Input).value = "dev"
            password.value = "test-password"
            await pilot.click("#jira-auth-connect")
            await pilot.pause()
            pane = app.query_one(JiraPane)
            assert pane.credentials and pane.credentials.username == "dev"
            assert not panel.display and not password.value
            assert not pane.terminal_running
            app.action_toggle_auth()
            await pilot.pause()
            await pilot.click("#jira-auth-disconnect")
            await pilot.pause()
            assert pane.credentials is None
            assert app.screen is screen
    asyncio.run(scenario())

