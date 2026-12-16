"""Inline Jira authentication, using the same Chromium control strip as the workspace."""
from __future__ import annotations

from textual.containers import Horizontal, VerticalScroll
from textual.widgets import Button, Input, Static

from ..chromium_controls import ChromiumControlStrip
from ..harbor.support import CopyableInput
from ..shared import runtime_logs
from .jira_auth import JiraCredentials, test_connection


class JiraAuthPanel(VerticalScroll):
    DEFAULT_CSS = """
    JiraAuthPanel { display: none; height: auto; max-height: 65%; overflow-y: auto;
        background: #202b36; border: round #5eead4; padding: 0 2 1 2; }
    JiraAuthPanel #jira-auth-title { color: #5eead4; text-style: bold; height: 1; }
    JiraAuthPanel .jira-auth-row { height: 3; margin: 0; }
    JiraAuthPanel .jira-auth-label { width: 20; height: 3; content-align: left middle; }
    JiraAuthPanel Input { width: 1fr; }
    JiraAuthPanel .jira-auth-actions { height: 3; overflow-x: auto; }
    JiraAuthPanel .jira-auth-actions Button { width: auto; min-width: 10; margin-right: 1; }
    JiraAuthPanel #jira-auth-feedback { height: auto; min-height: 1; color: #fbbf24; }
    """
    def __init__(self, owner):
        super().__init__(id="jira-auth-panel")
        self.owner = owner
        self._request = None
        self._generation = 0
        self._disconnecting = False

    @property
    def pane(self):
        from .jira_view import JiraPane
        return self.owner.query_one(JiraPane)

    def compose(self):
        yield Static("Jira authentication | username and password (session only)", id="jira-auth-title")
        with Horizontal(classes="jira-auth-row"):
            yield Static("Jira server", classes="jira-auth-label")
            yield CopyableInput(placeholder="https://jira.example.org (or login.jsp URL)", id="jira-auth-url")
        with Horizontal(classes="jira-auth-row"):
            yield Static("Username", classes="jira-auth-label")
            yield CopyableInput(placeholder="Your Jira username", id="jira-auth-username")
        with Horizontal(classes="jira-auth-row"):
            yield Static("Password", classes="jira-auth-label")
            yield Input(password=True, id="jira-auth-password", placeholder="Your Jira password")
        with Horizontal(classes="jira-auth-actions"):
            yield ChromiumControlStrip(self, group="jira_auth", id="chromium-jira-auth")
            yield Button("Test connection", id="jira-auth-test")
            yield Button("Connect", id="jira-auth-connect", variant="primary")
            yield Button("Disconnect", id="jira-auth-disconnect")
            yield Button("Close", id="jira-auth-close")
        yield Static("For Jira Server / Data Center. Connect your VPN before signing in.", id="jira-auth-feedback", markup=False)

    def show(self):
        self.display = True
        credentials = self.pane.credentials
        if credentials:
            self.query_one("#jira-auth-url", Input).value = credentials.base_url
            self.query_one("#jira-auth-username", Input).value = credentials.username
            self.status("Authenticated for this TUI session. Disconnect to clear credentials.")
        self._buttons()
        self.query_one("#jira-auth-url", Input).focus()

    def hide(self, *, cancel=True):
        self._generation += 1
        if not self._disconnecting:
            if cancel and self._request is not None:
                self._request.cancel()
            self._request = None
        self.query_one("#jira-auth-password", Input).value = ""
        self.display = False

    def status(self, value):
        self.query_one("#jira-auth-feedback", Static).update(value)

    def _buttons(self):
        busy = self._request is not None
        self.query_one("#jira-auth-test", Button).disabled = busy
        self.query_one("#jira-auth-connect", Button).disabled = busy or self.pane.terminal_running or self.pane.busy or self.pane.board_busy
        self.query_one("#jira-auth-disconnect", Button).disabled = busy or self.pane.busy or self.pane.board_busy or (
            not self.pane.credentials and not self.pane.terminal_running
        )
        for field in self.query(Input):
            field.disabled = busy

    def on_button_pressed(self, event):
        key = event.button.id
        if key not in {"jira-auth-test", "jira-auth-connect", "jira-auth-disconnect", "jira-auth-close"}:
            return
        event.stop()
        if key == "jira-auth-close":
            self.owner.close_jira_auth()
            return
        if self._request is not None:
            return
        if key == "jira-auth-disconnect":
            if self.pane.busy or self.pane.board_busy:
                self.status("Wait for the current Jira operation to finish.")
                return
            self._disconnecting = True
            self.query_one("#jira-auth-password", Input).value = ""
            self._request = self.run_worker(self._disconnect(), group="jira-auth", exit_on_error=False)
            self._buttons()
            return
        if key == "jira-auth-connect" and (self.pane.busy or self.pane.terminal_running or self.pane.board_busy):
            self.status("Wait for the current Jira operation or stop JiraTUI before changing credentials.")
            return
        try:
            credentials = JiraCredentials.from_fields(
                self.query_one("#jira-auth-url", Input).value,
                self.query_one("#jira-auth-username", Input).value,
                self.query_one("#jira-auth-password", Input).value,
            )
        except ValueError as exc:
            self.status(str(exc))
            return
        self.status("Checking Jira API over HTTPS…")
        self._request = self.run_worker(
            self._verify(credentials, key == "jira-auth-connect", self._generation),
            group="jira-auth", exit_on_error=False,
        )
        self._buttons()

    async def _verify(self, credentials, connect, generation):
        try:
            result = await test_connection(credentials)
            if generation != self._generation or not self.display:
                return
            self.status(result.message)
            runtime_logs.record("Jira", "Jira API authentication check succeeded" if result.ok else "Jira API authentication check failed",
                                level="INFO" if result.ok else "WARNING")
            if result.ok and connect:
                if not self.pane.accept_credentials(credentials):
                    self.status("Wait for the board operation or stop the running JiraTUI session, then connect again.")
                    return
                self.query_one("#jira-auth-password", Input).value = ""
                self._request = None
                self.owner.close_jira_auth(cancel=False)
                # Connect opens the native board without installing or launching JiraTUI.
                self.pane.open_authenticated()
        finally:
            if generation == self._generation:
                self._request = None
                if self.is_attached:
                    self._buttons()

    async def _disconnect(self):
        try:
            await self.pane.disconnect()
            self.status("Disconnected. Session credentials cleared.")
            self.owner._render_platform()
        finally:
            self._disconnecting = False
            self._request = None
            if self.is_attached:
                self._buttons()

