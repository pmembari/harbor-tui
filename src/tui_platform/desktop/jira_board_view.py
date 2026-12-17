"""A native Kanban board inside the existing Jira AppView."""
from __future__ import annotations

import asyncio
from dataclasses import replace

from rich.text import Text
from textual import events
from textual.containers import Horizontal, HorizontalScroll, Vertical, VerticalScroll
from textual.widgets import Button, Input, Select, Static, TextArea

NO_SELECTION = getattr(Select, "NULL", getattr(Select, "BLANK", None))

from ..chromium_controls import ChromiumControlStrip
from ..shared import runtime_logs
from .jira_board_api import (
    JiraBoardAPI, JiraBoardError, IssueCard, IssueDetailCache, Column, allowed_transitions,
    columns_from_config, group_cards, parse_board_id,
)


class KanbanCard(Static, can_focus=True):
    """Textual card with pointer drag and keyboard activation."""
    ALLOW_SELECT = False

    def __init__(self, board, issue: IssueCard, column: Column):
        self.board = board
        self.issue = issue
        self.column = column
        self._pressed = None
        text = Text(issue.key, style="bold #75c4d9")
        text.append("  " + issue.priority, style="#eabf86")
        text.append("\n" + issue.summary, style="#e2e8f0")
        text.append("\n" + (issue.assignee or "Unassigned"), style="#a4bdc7")
        if issue.epic:
            text.append("  •  " + issue.epic, style="#c4b5fd")
        super().__init__(text, classes="jira-card flagged" if issue.flagged else "jira-card", markup=False)

    def on_mouse_down(self, event: events.MouseDown):
        if event.button != 1:
            return
        self.focus()
        self._pressed = (event.screen_x, event.screen_y)
        self.capture_mouse()
        event.stop()

    def on_mouse_move(self, event: events.MouseMove):
        if self._pressed:
            x, y = self._pressed
            if abs(x-event.screen_x) + abs(y-event.screen_y) >= 2:
                self.board.highlight_column(event.screen_x, event.screen_y, self.column)
                event.stop()

    def on_mouse_up(self, event: events.MouseUp):
        if self._pressed is None:
            return
        x, y = self._pressed
        self._pressed = None
        self.release_mouse()
        self.board.clear_highlight()
        if event.button != 1:
            return
        if abs(x-event.screen_x) + abs(y-event.screen_y) >= 2:
            target = self.board.column_at(event.screen_x, event.screen_y)
            if target and target != self.column and target.statuses:
                self.board.open_issue(self.issue.key, target)
        else:
            self.board.open_issue(self.issue.key)
        event.stop()

    def on_key(self, event):
        if event.key in ("enter", "space"):
            event.stop()
            self.board.open_issue(self.issue.key)


class KanbanColumn(Vertical):
    def __init__(self, board, column, cards):
        super().__init__(classes="jira-board-column")
        self.board = board
        self.column = column
        self.cards = cards

    def compose(self):
        yield Static(Text(f"{self.column.name}  ·  {len(self.cards)}", style="bold #a7e4dc"),
                     classes="jira-column-heading", markup=False)
        with VerticalScroll(classes="jira-column-scroll"):
            for issue in self.cards:
                yield KanbanCard(self.board, issue, self.column)


class JiraBoard(Vertical):
    DEFAULT_CSS = """
    JiraBoard { height: 1fr; width: 100%; min-height: 0; background: #151d25; }
    JiraBoard #jira-board-picker-row { height: 3; }
    JiraBoard #jira-board-picker { width: 2fr; min-width: 20; }
    JiraBoard #jira-board-id { width: 1fr; min-width: 16; }
    JiraBoard #jira-board-actions { height: 3; overflow-x: auto; }
    JiraBoard #jira-board-filters { height: 3; overflow-x: auto; }
    JiraBoard #jira-board-search { width: 2fr; min-width: 16; }
    JiraBoard #jira-board-scope, JiraBoard #jira-board-project-filter,
    JiraBoard #jira-board-assignee-filter, JiraBoard #jira-board-priority-filter,
    JiraBoard #jira-board-epic-filter { width: 1fr; min-width: 16; }
    JiraBoard #jira-board-status { height: auto; min-height: 1; color: #a4bdc7; padding: 0 1; }
    JiraBoard #jira-board-body { height: 1fr; min-height: 0; }
    JiraBoard #jira-board-columns { height: 1fr; width: 1fr; min-width: 0; overflow-x: auto; }
    JiraBoard .jira-board-column { height: 100%; width: 1fr; min-width: 28;
        margin: 0 1 0 0; background: #1a242e; border: round #334155; }
    JiraBoard .jira-board-column.drop-target { border: round #5eead4; }
    JiraBoard .jira-column-heading { height: auto; min-height: 1; background: #202b35; padding: 0 1; }
    JiraBoard .jira-column-scroll { height: 1fr; padding: 0 1; }
    JiraBoard .jira-card { width: 100%; height: auto; min-height: 5; margin: 0 0 1 0;
        padding: 0 1; border: round #405360; background: #202b35; }
    JiraBoard .jira-card.flagged { border-left: thick #f87171; }
    JiraBoard .jira-card:hover, JiraBoard .jira-card:focus { border: round #5eead4; background: #173a40; }
    JiraBoard #jira-board-detail { width: 52; max-width: 65%; height: 1fr; display: none;
        background: #202b35; border: round #405360; padding: 0 1; }
    JiraBoard #jira-detail-title { height: auto; color: #5eead4; text-style: bold; }
    JiraBoard #jira-detail-summary, JiraBoard #jira-detail-project, JiraBoard #jira-detail-type { height: 3; }
    JiraBoard #jira-detail-description { height: 8; }
    JiraBoard #jira-detail-comment { height: 5; }
    JiraBoard #jira-detail-history { height: auto; min-height: 1; }
    JiraBoard .jira-detail-label { height: 1; color: #a4bdc7; }
    JiraBoard #jira-detail-feedback { height: auto; color: #fbbf24; }
    JiraBoard #jira-detail-actions, JiraBoard #jira-detail-move-actions { height: 3; overflow-x: auto; }
    JiraBoard #jira-detail-transition { width: 1fr; min-width: 14; }
    JiraBoard Button { min-width: 10; width: auto; margin-right: 1; }
    """

    def __init__(self):
        super().__init__(id="jira-kanban")
        self.board_id = None
        self.board_name = ""
        self.columns = ()
        self.issues = []
        self.next_start = 0
        self.total = None
        self.more = False
        self.scope = "all"
        self.busy = False
        self._worker = None
        self._generation = 0
        self._api = None
        self._closing_apis = set()
        self._detail_cache = IssueDetailCache()
        self._detail_worker = None
        self._detail_generation = 0
        self._detail_loading = False
        self._detail_key = None
        self._target = None
        self._detail = None
        self._creating = False
        self._render_timer = None
        self._render_lock = asyncio.Lock()
        self._refreshing_filters = False

    @property
    def credentials(self):
        return self.parent.credentials if self.parent is not None else None

    def compose(self):
        with Horizontal(id="jira-board-picker-row"):
            yield Select([], prompt="Choose a Jira board", id="jira-board-picker")
            yield Input(placeholder="Board ID or URL (e.g. 77)", id="jira-board-id")
        with Horizontal(id="jira-board-actions"):
            yield ChromiumControlStrip(self, group="jira_board", id="chromium-jira-board")
            yield Button("Boards", id="jira-board-list")
            yield Button("Load board", id="jira-board-load", variant="primary")
            yield Button("Refresh", id="jira-board-refresh")
            yield Button("Load more", id="jira-board-more")
            yield Button("Create issue", id="jira-board-create")
        with Horizontal(id="jira-board-filters"):
            yield Input(placeholder="Filter loaded issues…", id="jira-board-search")
            yield Select([("All issues", "all"), ("Only my issues", "mine"), ("Recently updated", "recent")],
                         value="all", allow_blank=False, id="jira-board-scope")
            yield Select([], prompt="Project", id="jira-board-project-filter")
            yield Select([], prompt="Assignee", id="jira-board-assignee-filter")
            yield Select([], prompt="Priority", id="jira-board-priority-filter")
            yield Select([], prompt="Epic", id="jira-board-epic-filter")
        yield Static("Use Authentication to connect to Jira, then select a board.", id="jira-board-status", markup=False)
        with Horizontal(id="jira-board-body"):
            yield HorizontalScroll(id="jira-board-columns")
            with VerticalScroll(id="jira-board-detail"):
                yield Static("Issue", id="jira-detail-title", markup=False)
                yield Static("Project key", id="jira-detail-project-label", classes="jira-detail-label")
                yield Input(placeholder="Project key", id="jira-detail-project")
                yield Static("Issue type", id="jira-detail-type-label", classes="jira-detail-label")
                yield Input(value="Task", id="jira-detail-type")
                yield Static("Summary", classes="jira-detail-label")
                yield Input(id="jira-detail-summary")
                yield Static("Description", classes="jira-detail-label")
                yield TextArea(id="jira-detail-description")
                with Horizontal(id="jira-detail-actions"):
                    yield ChromiumControlStrip(self, group="jira_detail", id="chromium-jira-detail")
                    yield Button("Save", id="jira-detail-save", variant="primary")
                    yield Button("Close", id="jira-detail-close")
                with Horizontal(id="jira-detail-move-actions"):
                    yield Select([], prompt="Workflow transition", id="jira-detail-transition")
                    yield Button("Move", id="jira-detail-move")
                yield Button("Load transitions", id="jira-detail-transitions")
                yield Static("Add comment", id="jira-detail-comment-label", classes="jira-detail-label")
                yield TextArea(id="jira-detail-comment")
                yield Button("Post comment", id="jira-detail-post")
                yield Static("", id="jira-detail-feedback", markup=False)
                yield Static("", id="jira-detail-history", markup=False)

    def on_mount(self):
        self._buttons()

    def status(self, value):
        self.query_one("#jira-board-status", Static).update(value)

    def detail_status(self, value):
        self.query_one("#jira-detail-feedback", Static).update(value)

    def _buttons(self):
        ready = bool(self.credentials) and not self.busy
        for key, enabled in (("list", ready), ("load", ready),
                             ("refresh", ready and self.board_id is not None),
                             ("more", ready and self.more), ("create", ready)):
            self.query_one("#jira-board-" + key, Button).disabled = not enabled
        editable = ready and not self._detail_loading and bool(self._creating or self._detail)
        self.query_one("#jira-detail-summary", Input).disabled = not editable
        self.query_one("#jira-detail-description", TextArea).read_only = not editable
        self.query_one("#jira-detail-comment", TextArea).read_only = not (editable and self._detail)
        self.query_one("#jira-detail-save", Button).disabled = not editable
        transitions_button = self.query_one("#jira-detail-transitions", Button)
        transitions_button.display = bool(self._detail and self._detail.transitions is None and not self._creating)
        transitions_button.disabled = not (ready and not self._detail_loading)
        self.query_one("#jira-detail-move", Button).disabled = not (ready and not self._detail_loading and self._detail and
            self.query_one("#jira-detail-transition", Select).value is not NO_SELECTION)
        self.query_one("#jira-detail-post", Button).disabled = not (ready and not self._detail_loading and self._detail)
        self.query_one("#jira-detail-close", Button).disabled = self.busy
        if self.parent is not None and self.is_mounted:
            panels = self.app.query("#jira-auth-panel")
            if panels and panels.first().is_mounted and panels.first().display:
                panels.first()._buttons()

    def _session_api(self, credentials):
        if self._api is None:
            self._api = JiraBoardAPI(credentials)
        return self._api

    def _close_api(self):
        api, self._api = self._api, None
        if api is not None:
            task = asyncio.create_task(api.client.aclose())
            self._closing_apis.add(task)
            task.add_done_callback(self._api_closed)

    def _api_closed(self, task):
        self._closing_apis.discard(task)
        if not task.cancelled():
            task.exception()

    def _cancel_detail(self):
        self._detail_generation += 1
        if self._detail_worker:
            self._detail_worker.cancel()
        self._detail_worker = None
        self._detail_loading = False

    async def on_unmount(self):
        self._generation += 1
        self._cancel_detail()
        self._detail_cache.clear()
        if self._worker:
            self._worker.cancel()
        self._close_api()
        if self._closing_apis:
            await asyncio.gather(*self._closing_apis, return_exceptions=True)

    def reset(self):
        self._generation += 1
        self._cancel_detail()
        self._detail_cache.clear()

        if self._render_timer:
            self._render_timer.stop()
            self._render_timer = None
        if self._worker:
            self._worker.cancel()
        self._worker = None
        self._close_api()
        self.busy = False
        self.board_id = None
        self.board_name = ""
        self.columns = ()
        self.issues = []
        self.next_start = 0
        self.total = None
        self.more = False
        self._detail_key = None
        self._detail = None
        self._target = None
        self._creating = False
        self.query_one("#jira-board-columns").display = False
        self.query_one("#jira-board-picker", Select).set_options([])
        self.query_one("#jira-board-picker", Select).value = NO_SELECTION
        self.query_one("#jira-board-id", Input).value = ""
        self.query_one("#jira-board-search", Input).value = ""
        self.query_one("#jira-board-scope", Select).value = "all"
        self.scope = "all"
        self._clear_detail_fields()
        self.query_one("#jira-board-detail").display = False
        self._filter_options()
        self.status("Use Authentication to connect to Jira, then select a board.")
        self._buttons()

    def start_session(self):
        self.reset()
        self._start(self._load_boards)

    def _start(self, function, *args):
        if self.busy:
            return
        if self.credentials is None:
            self.status("Use Authentication to sign in.")
            return
        self.busy = True
        self._buttons()
        self._worker = self.run_worker(
            self._execute(function, self.credentials, self._generation, *args),
            group="jira-kanban", exit_on_error=False,
        )

    async def _execute(self, function, credentials, generation, *args):
        try:
            await function(self._session_api(credentials), *args)
        except JiraBoardError as exc:
            if generation == self._generation:
                self.status(str(exc))
                if self.query_one("#jira-board-detail").display:
                    self.detail_status(str(exc))
                runtime_logs.record("Jira", "Kanban API operation unsuccessful", level="WARNING")
        except Exception as exc:
            if generation == self._generation:
                self.status(f"Kanban operation failed ({type(exc).__name__}).")
                if self.query_one("#jira-board-detail").display:
                    self.detail_status("Operation failed. Refresh Jira before retrying.")
                runtime_logs.record("Jira", "Kanban operation failed", level="ERROR")
        finally:
            if generation == self._generation:
                self.busy = False
                self._worker = None
                if self.is_attached:
                    self._buttons()

    async def _load_boards(self, api):
        if self.board_id is None:
            await self.query_one("#jira-board-columns").remove_children()
        self.status("Loading available Jira boards…")
        boards = await api.boards()
        self.query_one("#jira-board-picker", Select).set_options(
            [(f"{board.name} ({board.type or 'board'})", str(board.id)) for board in boards])
        self.status(f"{len(boards)} boards loaded. Choose a board or enter its ID/URL.")

    async def _load_board(self, api, board_id, append=False):
        self.status("Loading Jira board issues…" if not append else "Loading more issues…")
        if not append:
            configuration, batch = await asyncio.gather(
                api.configuration(board_id), api.issues(board_id, scope=self.scope))
            columns = columns_from_config(configuration)
        else:
            configuration, columns = {}, self.columns
            batch = await api.issues(board_id, start=self.next_start, scope=self.scope)
        if not append:
            self.board_id = board_id
            self.board_name = str(configuration.get("name") or f"Board {board_id}")
            self.columns = columns
            self.issues = []
        seen = {card.key for card in self.issues}
        for issue in batch.issues:
            if issue.key not in seen:
                self.issues.append(issue)
                seen.add(issue.key)
        self.next_start, self.total, self.more = batch.next_start, batch.total, batch.more
        self._filter_options()
        await self._rebuild()

    def _filter_options(self):
        self._refreshing_filters = True
        try:
            for field in ("project", "assignee", "priority", "epic"):
                select = self.query_one(f"#jira-board-{field}-filter", Select)
                value = select.value
                values = sorted({getattr(issue, field) for issue in self.issues if getattr(issue, field)})
                select.set_options([(item, item) for item in values])
                select.value = value if value in values else NO_SELECTION
        finally:
            self._refreshing_filters = False

    def _filtered(self):
        query = self.query_one("#jira-board-search", Input).value.casefold().strip()
        filters = {
            field: self.query_one(f"#jira-board-{field}-filter", Select).value
            for field in ("project", "assignee", "priority", "epic")
        }
        return [issue for issue in self.issues if
                all(value is NO_SELECTION or getattr(issue, field) == value for field, value in filters.items()) and
                (not query or query in " ".join((issue.key, issue.summary, issue.assignee, issue.project,
                                                issue.priority, issue.epic, issue.status_name)).casefold())]

    async def _rebuild(self):
        async with self._render_lock:
            if not self.columns or not self.credentials:
                return
            generation = self._generation
            groups = group_cards(self.columns, self.issues)
            holder = self.query_one("#jira-board-columns", HorizontalScroll)
            await holder.remove_children()
            if generation != self._generation:
                return
            await holder.mount(*(KanbanColumn(self, column, issues) for column, issues in groups))
            if generation != self._generation:
                await holder.remove_children()
                return
            holder.display = True
            self._apply_filters()

    def _apply_filters(self):
        if not self.credentials or not self.columns:
            return
        visible = {card.key for card in self._filtered()}
        for column in self.query(KanbanColumn):
            count = 0
            for card in column.query(KanbanCard):
                show = card.issue.key in visible
                if card.display != show:
                    card.display = show
                count += int(show)
            column.query_one(".jira-column-heading", Static).update(
                Text(f"{column.column.name}  ·  {count}", style="bold #a7e4dc"))
        total = f" / {self.total}" if self.total is not None else ""
        note = " · Load more for remaining issues" if self.more else ""
        self.status(f"{self.board_name} · {len(visible)} visible · {len(self.issues)}{total} loaded{note}")

    def _schedule_filter(self):
        if self.board_id is not None and not self._refreshing_filters and not self.busy:
            if self._render_timer:
                self._render_timer.stop()
            self._render_timer = self.set_timer(.12, self._apply_filters)

    def on_input_changed(self, event):
        if event.input.id == "jira-board-search":
            self._schedule_filter()

    def on_select_changed(self, event):
        key = event.select.id
        if key == "jira-detail-transition":
            self._buttons()
        elif key == "jira-board-picker" and event.value is not NO_SELECTION and not self.busy:
            self.query_one("#jira-board-id", Input).value = ""
        elif key == "jira-board-scope" and event.value in ("all", "mine", "recent") and event.value != self.scope:
            if self.busy:
                event.select.value = self.scope
                return
            self.scope = event.value
            if self.board_id is not None:
                self._start(self._load_board, self.board_id)
        elif key and key.endswith("-filter") and key.startswith("jira-board-"):
            self._schedule_filter()

    def column_at(self, x, y):
        viewport = self.query_one("#jira-board-columns").region
        if not viewport.contains(x, y):
            return None
        for widget in self.query(KanbanColumn):
            if widget.region.contains(x, y):
                return widget.column
        return None

    def highlight_column(self, x, y, source):
        target = self.column_at(x, y)
        for widget in self.query(KanbanColumn):
            widget.set_class(widget.column == target and target != source and bool(target.statuses), "drop-target")

    def clear_highlight(self):
        for widget in self.query(KanbanColumn):
            widget.remove_class("drop-target")

    def _clear_detail_fields(self):
        self.query_one("#jira-detail-summary", Input).value = ""
        self.query_one("#jira-detail-description", TextArea).load_text("")
        self.query_one("#jira-detail-comment", TextArea).load_text("")
        self.query_one("#jira-detail-transition", Select).set_options([])
        self.query_one("#jira-detail-transition", Select).value = NO_SELECTION
        self.query_one("#jira-detail-history", Static).update("")
        self.detail_status("")

    def _detail_mode(self, creating):
        self._creating = creating
        for name in ("project", "project-label", "type", "type-label"):
            self.query_one("#jira-detail-" + name).display = creating
        for name in ("move-actions", "transitions", "comment-label", "comment", "post", "history"):
            self.query_one("#jira-detail-" + name).display = not creating
        self.query_one("#jira-detail-save", Button).label = "Create" if creating else "Save"
        self.query_one("#jira-board-detail").display = True

    def open_issue(self, key, target=None):
        if self.busy or not self.credentials:
            return
        if key == self._detail_key and target == self._target and (self._detail or self._detail_loading):
            return
        self._cancel_detail()
        self._detail_key = key
        self._detail = None
        self._target = target
        self._clear_detail_fields()
        self._detail_mode(False)
        card = next((card for card in self.issues if card.key == key), None)
        self.query_one("#jira-detail-title", Static).update(f"{key} · {card.status_name}" if card else key)
        if card is not None:
            self.query_one("#jira-detail-summary", Input).value = card.summary
            self.query_one("#jira-detail-description", TextArea).load_text(card.description)
            cached = self._detail_cache.get(card)
            if cached is not None:
                self._render_detail(cached, key)
                if target is not None and cached.transitions is None:
                    self._start_detail(key, transitions_only=True)
                self._buttons()
                return
        self._start_detail(key)

    def _start_detail(self, key, transitions_only=False):
        self._cancel_detail()
        self._detail_loading = True
        self.detail_status("Loading workflow transitions…" if transitions_only else
                           "Showing loaded issue · fetching comments and history…")
        self._buttons()
        self._detail_worker = self.run_worker(
            self._fetch_detail(self._session_api(self.credentials), key, self._detail_generation,
                               transitions_only, self._detail, self._target),
            group="jira-kanban-detail", exit_on_error=False)

    async def _fetch_detail(self, api, key, generation, transitions_only, existing, target):
        try:
            detail = existing if transitions_only else await api.detail(key)
            if detail.transitions is None and (transitions_only or target is not None):
                detail = replace(detail, transitions=await api.transitions(key))
            if generation == self._detail_generation and self.is_attached:
                card = next((card for card in self.issues if card.key == key), None)
                self._detail_cache.put(detail, card)
                if transitions_only:
                    # Do not replace edited fields or a draft comment while loading transitions.
                    self._detail = detail
                    self._render_transitions(detail)
                else:
                    self._render_detail(detail, key)
        except JiraBoardError as exc:
            if generation == self._detail_generation and self.is_attached:
                self.detail_status(str(exc) + " Close and reopen the issue to retry.")
        except Exception as exc:
            if generation == self._detail_generation and self.is_attached:
                self.detail_status(f"Could not load issue ({type(exc).__name__}). Close and reopen to retry.")
                runtime_logs.record("Jira", "Kanban detail operation failed", level="WARNING")
        finally:
            if generation == self._detail_generation:
                self._detail_loading = False
                self._detail_worker = None
                if self.is_attached:
                    self._buttons()

    async def _load_detail(self, api, key):
        detail = await api.detail(key)
        self._detail_cache.put(detail)
        self._render_detail(detail, key)

    def _render_detail(self, detail, key):
        self._detail = detail
        self._detail_key = key
        self.query_one("#jira-detail-title", Static).update(f"{key} · {detail.card.status_name}")
        self.query_one("#jira-detail-summary", Input).value = detail.card.summary
        self.query_one("#jira-detail-description", TextArea).load_text(detail.description)
        self._render_transitions(detail)
        lines = [f"Comments ({len(detail.comments)} of {detail.comment_total})"]
        for comment in detail.comments[-20:]:
            if isinstance(comment, dict):
                author = comment.get("author") or {}
                lines.append(f"{author.get('displayName', '')} · {comment.get('created', '')}\n{str(comment.get('body', ''))[:4000]}")
        lines.append(f"\nHistory ({len(detail.history)} of {detail.history_total})")
        for entry in detail.history[-20:]:
            if isinstance(entry, dict):
                author = entry.get("author") or {}
                lines.append(f"{author.get('displayName', '')} · {entry.get('created', '')}")
                for item in (entry.get("items") or [])[:12]:
                    if isinstance(item, dict):
                        lines.append(f"  {item.get('field', '')}: {item.get('fromString', '') or '—'} → {item.get('toString', '') or '—'}")
        self.query_one("#jira-detail-history", Static).update("\n\n".join(lines))

    def _render_transitions(self, detail):
        transitions = allowed_transitions(detail.transitions, self._target)
        self.query_one("#jira-detail-transition", Select).set_options(
            [(f"{t.name} → {t.status_name}", t.id) for t in transitions])
        self.query_one("#jira-detail-transition", Select).value = NO_SELECTION
        if len(transitions) == 1:
            self.query_one("#jira-detail-transition", Select).value = transitions[0].id
        if detail.transitions is None:
            self.detail_status("Load transitions when you want to move this issue.")
        elif self._target:
            self.detail_status(f"Move to {self._target.name}: choose a permitted transition and press Move."
                               if transitions else f"No permitted transition to {self._target.name}.")
        else:
            self.detail_status("Select a transition to move this issue.")

    async def _write(self, api, action, values):
        key = self._detail_key
        self._detail_cache.invalidate(key)
        if action == "move":
            await api.move(key, values[0], destination_ids=self._target.statuses if self._target else ())
        elif action == "save":
            await api.save(key, *values)
        elif action == "comment":
            await api.comment(key, values[0])
            self.query_one("#jira-detail-comment", TextArea).load_text("")
        elif action == "create":
            key = await api.create(*values)
            self._detail_mode(False)
        self._target = None
        self.detail_status("Jira accepted the change. Refreshing…")
        # Never retry a mutation automatically if the follow-up read fails.
        try:
            await self._load_detail(api, key)
            if self.board_id is not None and action != "comment":
                await self._load_board(api, self.board_id)
            self.detail_status("Jira change saved.")
        except Exception:
            self._detail = None
            self.detail_status("Jira accepted the change, but refresh failed. Reload the issue before another edit.")
            self.status("Change accepted; refresh the board to see the latest state.")

    def _create(self):
        self._cancel_detail()
        self._detail_key = None
        self._detail = None
        self._target = None
        self._clear_detail_fields()
        self._detail_mode(True)
        self.query_one("#jira-detail-title", Static).update("Create Jira issue")
        projects = sorted({issue.project for issue in self.issues if issue.project})
        self.query_one("#jira-detail-project", Input).value = projects[0] if len(projects) == 1 else ""
        self.detail_status("Enter project key, issue type and required summary.")
        self._buttons()

    def on_button_pressed(self, event):
        key = event.button.id or ""
        if not (key.startswith("jira-board-") or key.startswith("jira-detail-")):
            return
        event.stop()
        if self.busy:
            return
        if key == "jira-board-list":
            self._start(self._load_boards)
        elif key == "jira-board-load":
            raw = self.query_one("#jira-board-id", Input).value.strip()
            selected = self.query_one("#jira-board-picker", Select).value
            try:
                board_id = parse_board_id(raw or (str(selected) if selected is not NO_SELECTION else ""))
            except JiraBoardError as exc:
                self.status(str(exc))
                return
            self._start(self._load_board, board_id)
        elif key == "jira-board-refresh" and self.board_id is not None:
            self._cancel_detail()
            self._detail_cache.clear()
            self._detail = None
            if self.query_one("#jira-board-detail").display and not self._creating:
                self.detail_status("Refresh requested. Select the issue again for current details.")
            self._start(self._load_board, self.board_id)
        elif key == "jira-board-more" and self.board_id is not None and self.more:
            self._start(self._load_board, self.board_id, True)
        elif key == "jira-board-create" and self.credentials:
            self._create()
        elif key == "jira-detail-close":
            self._cancel_detail()
            self._clear_detail_fields()
            self._detail = None
            self._detail_key = None
            self._target = None
            self._creating = False
            self.query_one("#jira-board-detail").display = False
            self.query_one("#jira-board-search", Input).focus()
            self._buttons()
        elif key == "jira-detail-transitions" and self._detail and not self._detail_loading:
            self._start_detail(self._detail_key, transitions_only=True)
        elif key == "jira-detail-save" and not self._detail_loading:
            summary = self.query_one("#jira-detail-summary", Input).value
            description = self.query_one("#jira-detail-description", TextArea).text
            if self._creating:
                self._start(self._write, "create", (self.query_one("#jira-detail-project", Input).value,
                    self.query_one("#jira-detail-type", Input).value, summary, description))
            elif self._detail:
                self._start(self._write, "save", (summary, description))
        elif key == "jira-detail-post" and self._detail and not self._detail_loading:
            self._start(self._write, "comment", (self.query_one("#jira-detail-comment", TextArea).text,))
        elif key == "jira-detail-move" and self._detail and not self._detail_loading:
            selected = self.query_one("#jira-detail-transition", Select).value
            if selected is not NO_SELECTION:
                self._start(self._write, "move", (str(selected),))
