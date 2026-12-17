"""Offline Jira Kanban data, workflow and in-window rendering regressions."""
import asyncio
import json
from dataclasses import replace

import httpx
import pytest

from tui_platform.desktop.jira_auth import JiraCredentials
from tui_platform.desktop.jira_board_api import (
    Column, JiraBoardAPI, JiraBoardError, IssueCard, IssueDetailCache, allowed_transitions, columns_from_config, group_cards, parse_board_id,
)

CONFIG = {"id": 77, "name": "Development", "columnConfig": {"columns": [
    {"name": "Ready", "statuses": [{"id": "1"}, {"id": "2"}]},
    {"name": "Under review", "statuses": [{"id": "3"}]},
    {"name": "Complete", "statuses": [{"id": "4"}]},
]}}


def issue(index, status="1"):
    return {"key": f"DEV-{index}", "fields": {
        "summary": f"Issue {index}", "status": {"id": status, "name": "Ready"},
        "project": {"key": "DEV"}, "assignee": {"displayName": "Developer"},
        "priority": {"name": "High"}, "description": "Example description",
    }}


def credentials():
    return JiraCredentials.from_fields("https://jira.example.test/jira/login.jsp", "dev", "password")


def test_board_mapping_preserves_rank_and_multiple_statuses():
    columns = columns_from_config(CONFIG)
    cards = [IssueCard.from_json(issue(1, "2")), IssueCard.from_json(issue(2, "1")),
             IssueCard.from_json(issue(3, "3")), IssueCard.from_json(issue(4, "99"))]
    grouped = group_cards(columns, cards)
    assert [c.name for c, _ in grouped] == ["Ready", "Under review", "Complete", "Other statuses"]
    assert [c.key for c in grouped[0][1]] == ["DEV-1", "DEV-2"]
    assert grouped[-1][1][0].key == "DEV-4"
    assert parse_board_id("77") == 77
    assert parse_board_id("https://jira.example.test/secure/RapidBoard.jsp?rapidView=77&selectedIssue=DEV-1") == 77
    with pytest.raises(JiraBoardError):
        parse_board_id("https://jira.example.test/other")


def test_paginated_board_data_and_server_scope():
    async def scenario():
        requests = []
        def handler(request):
            requests.append(request)
            assert request.headers["authorization"].startswith("Basic ")
            path = request.url.path
            assert path.startswith("/jira/rest/agile/1.0/board")
            if path.endswith("/configuration"):
                return httpx.Response(200, json=CONFIG)
            if path.endswith("/issue"):
                assert request.url.params["jql"] == "assignee = currentUser()"
                offset = int(request.url.params["startAt"])
                assert int(request.url.params["maxResults"]) <= 200
                # Server imposes a page size smaller than requested.
                values = [issue(i) for i in range(offset, min(offset + min(2, int(request.url.params["maxResults"])), 5))]
                return httpx.Response(200, json={"issues": values, "total": 5, "maxResults": 2})
            return httpx.Response(200, json={"values": [{"id": 77, "name": "Development", "type": "kanban"}],
                                             "isLast": True})
        async with JiraBoardAPI(credentials(), transport=httpx.MockTransport(handler)) as api:
            assert (await api.boards())[0].id == 77
            assert (await api.configuration(77))["name"] == "Development"
            first = await api.issues(77, scope="mine", limit=3)
            assert first.more and first.next_start == 3 and first.total == 5
            assert [i.key for i in first.issues] == ["DEV-0", "DEV-1", "DEV-2"]
            second = await api.issues(77, scope="mine", start=first.next_start)
            assert not second.more and second.next_start == 5
            assert [i.key for i in second.issues] == ["DEV-3", "DEV-4"]
    asyncio.run(scenario())


def test_transitions_revalidated_and_writes_only_explicit():
    async def scenario():
        writes = []
        reads = []
        def handler(request):
            path = request.url.path
            if request.method == "GET":
                reads.append(path)
                if path.endswith("/transitions"):
                    return httpx.Response(200, json={"transitions": [
                        {"id": "11", "name": "Review", "to": {"id": "3", "name": "Under review"}},
                        {"id": "22", "name": "Finish", "to": {"id": "4", "name": "Complete"}},
                    ]})
                assert "transitions" in request.url.params["expand"]
                return httpx.Response(200, json={**issue(1), "transitions": [
                    {"id": "11", "name": "Review", "to": {"id": "3", "name": "Under review"}},
                ]})
            payload = json.loads(request.content)
            writes.append((request.method, path, payload))
            return httpx.Response(201, json={"key": "DEV-8"}) if path.endswith("/issue") else httpx.Response(204)
        async with JiraBoardAPI(credentials(), transport=httpx.MockTransport(handler)) as api:
            detail = await api.detail("DEV-1")
            assert detail.description == "Example description"
            assert len(reads) == 1
            assert [t.id for t in allowed_transitions(detail.transitions, Column("Review", ("3",)))] == ["11"]
            assert not writes
            with pytest.raises(JiraBoardError):
                await api.move("DEV-1", "22", destination_ids=("3",))
            assert not writes
            await api.move("DEV-1", "11", destination_ids=("3",))
            assert writes[-1][2] == {"transition": {"id": "11"}}
            await api.save("DEV-1", "Updated", "new body")
            assert writes[-1][0] == "PUT"
            await api.comment("DEV-1", "Comment")
            assert writes[-1][2] == {"body": "Comment"}
            assert await api.create("DEV", "Task", "New", "body") == "DEV-8"
            assert writes[-1][2]["fields"]["project"]["key"] == "DEV"
    asyncio.run(scenario())


def test_api_does_not_follow_redirect_or_expose_error_body():
    async def scenario():
        requests = []
        def handler(request):
            requests.append(request)
            return httpx.Response(302, headers={"location": "https://other.example.test"})
        async with JiraBoardAPI(credentials(), transport=httpx.MockTransport(handler)) as api:
            with pytest.raises(JiraBoardError, match="redirected"):
                await api.boards()
        assert len(requests) == 1
        async with JiraBoardAPI(credentials(), transport=httpx.MockTransport(
                lambda _: httpx.Response(403, text="SECRET server body"))) as api:
            with pytest.raises(JiraBoardError) as exc:
                await api.boards()
            assert "SECRET" not in str(exc.value)
    asyncio.run(scenario())


def test_large_board_prefetches_descriptions_in_one_page():
    async def scenario():
        reads = []
        def handler(request):
            reads.append(request)
            assert int(request.url.params["maxResults"]) == 200
            assert "description" in request.url.params["fields"].split(",")
            assert "comment" not in request.url.params["fields"].split(",")
            return httpx.Response(200, json={"issues": [issue(i) for i in range(137)], "total": 137})
        async with JiraBoardAPI(credentials(), transport=httpx.MockTransport(handler)) as api:
            batch = await api.issues(77)
        assert len(reads) == 1
        assert len(batch.issues) == 137 and not batch.more
        assert batch.issues[-1].description == "Example description"
    asyncio.run(scenario())


def test_detail_cache_bounded_versioned_and_expires():
    from tui_platform.desktop.jira_board_api import IssueDetails
    now = [0]
    cache = IssueDetailCache(capacity=2, ttl=120, clock=lambda: now[0])
    cards = [replace(IssueCard.from_json(issue(i)), updated="v1") for i in range(3)]
    def detail(card):
        return IssueDetails(card, card.description, (), 0, (), 0, None)
    cache.put(detail(cards[0]))
    cache.put(detail(cards[1]))
    assert cache.get(cards[0]) is not None
    cache.put(detail(cards[2]))
    assert cache.get(cards[1]) is None
    assert cache.get(replace(cards[0], updated="v2")) is None
    now[0] = 120
    assert cache.get(cards[2]) is None
    cache.put(detail(cards[0]))
    cache.clear()
    assert cache.get(cards[0]) is None


def test_detail_does_not_make_transition_request_if_expansion_missing():
    async def scenario():
        reads = []
        def handler(request):
            reads.append(request.url.path)
            return httpx.Response(200, json=issue(1))
        async with JiraBoardAPI(credentials(), transport=httpx.MockTransport(handler)) as api:
            detail = await api.detail("DEV-1")
            assert detail.transitions is None
            assert len(reads) == 1
    asyncio.run(scenario())


def test_board_view_loads_in_same_app_and_switch_retains_cards(monkeypatch, tmp_path):
    from textual.widgets import Input, Button
    from tui_platform.desktop.jira_board_view import JiraBoard, KanbanCard, KanbanColumn
    from tui_platform.desktop.jira_board_api import IssueBatch, IssueDetails, Transition
    from tui_platform.desktop.jira_view import JiraPane
    from tui_platform.workspace import PlatformWorkspace
    from tui_platform.desktop.app_view import AppView

    async def boards(self):
        return []
    async def config(self, board_id):
        assert board_id == 77
        return CONFIG
    async def issues(self, board_id, **kwargs):
        return IssueBatch((IssueCard.from_json(issue(1)), IssueCard.from_json(issue(2, "3"))), 2, 2, False)
    writes = []
    reads = []
    async def detail(self, key):
        reads.append(key)
        await asyncio.sleep(.05)
        return IssueDetails(IssueCard.from_json(issue(int(key.split("-")[-1]))), "Details", (), 0, (), 0,
                            (Transition("11", "Review", "3", "Under review"),))
    async def move(self, key, transition_id, *, destination_ids=()):
        writes.append((key, transition_id, destination_ids))
    monkeypatch.setattr(JiraBoardAPI, "boards", boards)
    monkeypatch.setattr(JiraBoardAPI, "detail", detail)
    monkeypatch.setattr(JiraBoardAPI, "move", move)
    monkeypatch.setattr(JiraBoardAPI, "configuration", config)
    monkeypatch.setattr(JiraBoardAPI, "issues", issues)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    async def scenario():
        app = PlatformWorkspace()
        async with app.run_test(size=(160, 50)) as pilot:
            app.switch_platform("jira")
            await pilot.pause()
            pane = app.query_one(JiraPane)
            board = pane.query_one(JiraBoard)
            assert pane.accept_credentials(credentials())
            pane._show_view("board")
            board.query_one("#jira-board-id", Input).value = "77"
            board._buttons()
            await pilot.click("#jira-board-load")
            await pilot.pause()
            assert board.board_id == 77
            assert len(board.query(KanbanColumn)) == 3
            assert len(board.query(KanbanCard)) == 2
            assert app.query_one(AppView).app_widget("jira") is pane
            cards = list(board.query(KanbanCard))
            board.query_one("#jira-board-search", Input).value = "DEV-1"
            await pilot.pause(.2)
            assert list(board.query(KanbanCard)) == cards
            assert sum(card.display for card in cards) == 1
            board.query_one("#jira-board-search", Input).value = ""
            await pilot.pause(.2)
            board.open_issue("DEV-1")
            assert board.query_one("#jira-detail-summary", Input).value == "Issue 1"
            assert not board.busy
            board.open_issue("DEV-2")
            assert board.query_one("#jira-detail-summary", Input).value == "Issue 2"
            await pilot.pause(.15)
            assert board._detail_key == "DEV-2"
            requests = len(reads)
            await pilot.click("#jira-detail-close")
            board.open_issue("DEV-2")
            assert not board._detail_loading
            assert len(reads) == requests
            board.open_issue("DEV-1", board.columns[1])
            await pilot.pause(.15)
            assert board.query_one("#jira-board-detail").display
            assert not writes  # a drag/drop only selects a permitted transition
            await pilot.click("#jira-detail-move")
            await pilot.pause()
            assert writes == [("DEV-1", "11", ("3",))]
            app.switch_platform("aws")
            await pilot.pause()
            app.switch_platform("jira")
            await pilot.pause()
            assert board.display and len(board.query(KanbanCard)) == 2
            await pane.disconnect()
            await pilot.pause()
            assert not board.issues and not board.query(KanbanCard)
    asyncio.run(scenario())
