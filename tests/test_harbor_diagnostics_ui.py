"""Harbor errors must remain inside the TUI and never expose credentials."""
import httpx
import pytest

from tui_platform.harbor.diagnostics import describe_error, report_error, require_connection
from tui_platform.harbor.explorer import RegistryExplorer, QueryScreen


@pytest.mark.parametrize("status,expected", [
    (400, "HTTP 400"),
    (401, "HTTP 401"),
    (403, "HTTP 403"),
    (404, "HTTP 404"),
    (408, "HTTP 408"),
    (409, "HTTP 409"),
    (429, "HTTP 429"),
    (500, "HTTP 500"),
    (502, "HTTP 502"),
    (503, "HTTP 503"),
    (504, "HTTP 504"),
])
def test_http_error_is_actionable_without_response_body(status, expected):
    request = httpx.Request("GET", "https://harbor.example.test/api/v2.0/projects",
                            headers={"Authorization": "Bearer forbidden-secret"})
    response = httpx.Response(status, request=request, text="forbidden-secret")
    message = report_error(httpx.HTTPStatusError(
        "response body forbidden-secret", request=request, response=response))
    assert expected in message
    assert "forbidden-secret" not in message
    assert "harbor.example.test" not in message


def test_transport_errors_have_human_readable_guidance():
    request = httpx.Request("GET", "https://harbor.example.test/api/v2.0/projects")
    assert "timed out" in describe_error(httpx.ConnectTimeout("timeout", request=request))
    assert "Cannot connect" in describe_error(httpx.ConnectError("network", request=request))
    assert "network connection" in describe_error(httpx.ReadError("broken", request=request))


def test_disconnected_registry_explorer_renders_connect_instead_of_crashing():
    import asyncio
    from textual.app import App

    async def scenario():
        app = App()
        async with app.run_test() as pilot:
            app.push_screen(RegistryExplorer(None))
            await pilot.pause()
            modal = app.screen
            assert isinstance(modal, RegistryExplorer)
            assert "Not connected" in str(modal.query_one("#registry-tree").root.label)
            assert modal.query_one("#advanced-query").disabled
            assert not modal.query_one("#explorer-connect").disabled
            assert "not connected" in str(modal.query_one("#explorer-status").render()).lower()

    asyncio.run(scenario())


def test_explorer_and_commands_guard_missing_client():
    from pathlib import Path
    root = Path(__file__).parents[1]
    explorer = (root / "src/tui_platform/harbor/explorer.py").read_text()
    browser = (root / "src/tui_platform/harbor/app.py").read_text()
    workspace = (root / "src/tui_platform/workspace.py").read_text()
    assert 'self.harbor.url if self.harbor is not None else "Harbor / Not connected"' in explorer
    assert 'if self.harbor is None:' in browser
    assert "report_error(exc)" in workspace
    assert "self.notify(message, severity=\"error\"" in workspace


def test_connection_guard():
    with pytest.raises(RuntimeError, match="not connected"):
        require_connection(None)
