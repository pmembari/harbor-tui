"""Authenticated, bounded Jira Server/Data Center Agile REST operations."""
from __future__ import annotations

import json
import re
import time
from collections import OrderedDict
from dataclasses import dataclass
from urllib.parse import parse_qs, quote, urlsplit

import httpx

from .jira_auth import JiraCredentials

PAGE_SIZE = 200
BATCH_SIZE = 200
MAX_RESPONSE = 8 * 1024 * 1024
ISSUE_FIELDS = "summary,status,assignee,priority,issuetype,project,labels,updated,epic,flagged,description"


class JiraBoardError(Exception):
    """User-safe error: never include request headers, credentials or response body."""


class JiraResponseTooLarge(JiraBoardError):
    pass


def _dict(value):
    return value if isinstance(value, dict) else {}


def _list(value):
    return value if isinstance(value, list) else []


def _text(value):
    return value if isinstance(value, str) else str(value) if isinstance(value, (int, float)) else ""


def parse_board_id(value: str) -> int:
    value = value.strip()
    if not value.isdecimal():
        try:
            url = urlsplit(value)
            if url.scheme not in ("http", "https"):
                raise ValueError
            value = parse_qs(url.query).get("rapidView", [""])[0]
        except ValueError:
            raise JiraBoardError("Enter a board ID or a Jira board URL containing rapidView.") from None
    if not value.isdecimal() or len(value) > 10 or int(value) <= 0:
        raise JiraBoardError("Enter a positive Jira board ID.")
    return int(value)


def issue_path(key: str) -> str:
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*-[0-9]+", key):
        raise JiraBoardError("Invalid Jira issue key.")
    return "rest/api/2/issue/" + quote(key, safe="")


@dataclass(frozen=True)
class BoardRef:
    id: int
    name: str
    type: str


@dataclass(frozen=True)
class Column:
    name: str
    statuses: tuple[str, ...]


@dataclass(frozen=True)
class IssueCard:
    key: str
    summary: str
    status_id: str
    status_name: str
    assignee: str = ""
    project: str = ""
    priority: str = ""
    issue_type: str = ""
    epic: str = ""
    flagged: bool = False
    description: str = ""
    updated: str = ""

    @classmethod
    def from_json(cls, issue):
        fields = _dict(issue.get("fields"))
        status = _dict(fields.get("status"))
        assignee = _dict(fields.get("assignee"))
        epic = _dict(fields.get("epic"))
        return cls(
            _text(issue.get("key")), _text(fields.get("summary")) or "(No summary)",
            _text(status.get("id")), _text(status.get("name")),
            _text(assignee.get("displayName") or assignee.get("name") or "Unassigned"),
            _text(_dict(fields.get("project")).get("key")),
            _text(_dict(fields.get("priority")).get("name")),
            _text(_dict(fields.get("issuetype")).get("name")),
            _text(epic.get("summary") or epic.get("name") or epic.get("key")),
            bool(fields.get("flagged")),
            _text(fields.get("description")), _text(fields.get("updated")),
        )


@dataclass(frozen=True)
class IssueBatch:
    issues: tuple[IssueCard, ...]
    next_start: int
    total: int | None
    more: bool


@dataclass(frozen=True)
class Transition:
    id: str
    name: str
    status_id: str
    status_name: str


@dataclass(frozen=True)
class IssueDetails:
    card: IssueCard
    description: str
    comments: tuple[dict, ...]
    comment_total: int
    history: tuple[dict, ...]
    history_total: int
    transitions: tuple[Transition, ...] | None


class IssueDetailCache:
    """Bounded, in-memory cache for a single authenticated session."""
    def __init__(self, capacity=128, ttl=120, clock=time.monotonic):
        self.capacity, self.ttl, self.clock = capacity, ttl, clock
        self.entries = OrderedDict()

    def get(self, card):
        entry = self.entries.get(card.key)
        if entry is None:
            return None
        timestamp, version, detail = entry
        if self.clock() - timestamp >= self.ttl or (card.updated and version != card.updated):
            self.invalidate(card.key)
            return None
        self.entries.move_to_end(card.key)
        return detail

    def put(self, detail, card=None):
        self.entries[detail.card.key] = (self.clock(), card.updated if card else detail.card.updated, detail)
        self.entries.move_to_end(detail.card.key)
        while len(self.entries) > self.capacity:
            self.entries.popitem(last=False)

    def invalidate(self, key):
        self.entries.pop(key, None)

    def clear(self):
        self.entries.clear()


def columns_from_config(config: dict) -> tuple[Column, ...]:
    columns = []
    for raw in _list(_dict(config.get("columnConfig")).get("columns")):
        raw = _dict(raw)
        name = _text(raw.get("name"))
        if name:
            columns.append(Column(name, tuple(
                str(s["id"]) for s in _list(raw.get("statuses"))
                if isinstance(s, dict) and s.get("id") is not None
            )))
    if not columns:
        raise JiraBoardError("Jira did not return this board's column configuration.")
    return tuple(columns)


def group_cards(columns, cards):
    """Preserve server rank and the real many-to-one status mapping."""
    groups = [[] for _ in columns]
    unassigned = []
    for card in cards:
        for index, col in enumerate(columns):
            if card.status_id and card.status_id in col.statuses:
                groups[index].append(card)
                break
        else:
            unassigned.append(card)
    result = list(zip(columns, groups))
    if unassigned:
        result.append((Column("Other statuses", ()), unassigned))
    return result


def allowed_transitions(transitions, column=None):
    if column is None:
        return list(transitions or ())
    return [transition for transition in (transitions or ()) if transition.status_id in column.statuses]


class JiraBoardAPI:
    def __init__(self, credentials: JiraCredentials, *, transport=None):
        self.client = httpx.AsyncClient(
            base_url=credentials.base_url.rstrip("/") + "/",
            auth=httpx.BasicAuth(credentials.username, credentials.password),
            headers={"Accept": "application/json"},
            timeout=httpx.Timeout(20, connect=5),
            follow_redirects=False,
            transport=transport,
        )

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        await self.client.aclose()

    async def request(self, method, path, *, params=None, payload=None):
        try:
            async with self.client.stream(method, path, params=params, json=payload) as response:
                code = response.status_code
                if code == 401:
                    raise JiraBoardError("Jira authentication expired or was rejected. Sign in again.")
                if code == 403:
                    raise JiraBoardError("Jira denied this operation. Check your permissions.")
                if 300 <= code < 400:
                    raise JiraBoardError("Jira redirected the API request; no credentials were forwarded.")
                if code == 404:
                    raise JiraBoardError("Jira resource or Agile API not found. Check the board ID and server version.")
                if code >= 400:
                    if method != "GET" and code == 400:
                        raise JiraBoardError("Jira rejected the changes (HTTP 400). Required workflow or custom fields may apply; try JiraTUI for advanced editing.")
                    raise JiraBoardError(f"Jira returned HTTP {code}.")
                if code == 204:
                    return {}
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > MAX_RESPONSE:
                        raise JiraResponseTooLarge("Jira response exceeded the safety limit. Try a narrower filter.")
                if not body and method != "GET":
                    return {}
                if "json" not in response.headers.get("content-type", "").lower():
                    raise JiraBoardError("Jira returned a web page instead of API JSON.")
                try:
                    value = json.loads(body)
                except (ValueError, UnicodeError):
                    raise JiraBoardError("Jira returned invalid JSON.") from None
                if not isinstance(value, dict):
                    raise JiraBoardError("Unexpected Jira API response.")
                return value
        except httpx.TimeoutException:
            raise JiraBoardError("Jira request timed out. Check VPN connectivity; refresh before retrying a change.") from None
        except httpx.HTTPError:
            raise JiraBoardError("Cannot reach Jira. Check VPN, DNS and TLS certificates; refresh before retrying a change.") from None

    async def boards(self):
        result = []
        start = 0
        for _ in range(10):
            data = await self.request("GET", "rest/agile/1.0/board",
                                      params={"startAt": start, "maxResults": PAGE_SIZE})
            values = _list(data.get("values"))
            for item in values:
                item = _dict(item)
                if isinstance(item.get("id"), int):
                    result.append(BoardRef(item["id"], _text(item.get("name")) or f"Board {item['id']}",
                                           _text(item.get("type"))))
            start += len(values)
            total = data.get("total")
            if not values or data.get("isLast") is True or (isinstance(total, int) and start >= total):
                break
            if total is None and data.get("isLast") is None and len(values) < int(data.get("maxResults") or PAGE_SIZE):
                break
        return result

    async def configuration(self, board_id):
        return await self.request("GET", f"rest/agile/1.0/board/{int(board_id)}/configuration")

    async def issues(self, board_id, *, start=0, scope="all", limit=BATCH_SIZE):
        query = {"mine": "assignee = currentUser()", "recent": "updated >= -7d"}.get(scope)
        cards = []
        count = 0
        more = True
        total = None
        page_size = PAGE_SIZE
        while count < limit and more:
            params = {"startAt": start, "maxResults": min(page_size, limit-count), "fields": ISSUE_FIELDS}
            if query:
                params["jql"] = query
            try:
                data = await self.request("GET", f"rest/agile/1.0/board/{int(board_id)}/issue", params=params)
            except JiraResponseTooLarge:
                if params["maxResults"] <= 1:
                    raise
                page_size = max(1, params["maxResults"] // 2)
                continue
            batch = _list(data.get("issues"))
            for item in batch:
                if isinstance(item, dict):
                    card = IssueCard.from_json(item)
                    if card.key:
                        cards.append(card)
            actual_total = data.get("total")
            total = actual_total if isinstance(actual_total, int) else total
            start += len(batch)
            count += len(batch)
            # If Jira caps page size below our request, use its actual result size.
            more = bool(batch) and data.get("isLast") is not True and (
                start < total if total is not None else
                len(batch) >= int(data.get("maxResults") or params["maxResults"])
            )
        return IssueBatch(tuple(cards), start, total, more)

    async def transitions(self, key):
        data = await self.request("GET", issue_path(key) + "/transitions")
        return self._parse_transitions(data)

    @staticmethod
    def _parse_transitions(data):
        result = []
        for raw in _list(data.get("transitions")):
            raw = _dict(raw)
            target = _dict(raw.get("to"))
            if raw.get("id") is not None and target.get("id") is not None:
                result.append(Transition(str(raw["id"]), _text(raw.get("name")), str(target["id"]), _text(target.get("name"))))
        return tuple(result)

    async def detail(self, key):
        data = await self.request("GET", issue_path(key), params={
            "fields": ISSUE_FIELDS + ",comment", "expand": "changelog,transitions", "updateHistory": "false"})
        fields = _dict(data.get("fields"))
        comments = _dict(fields.get("comment"))
        history = _dict(data.get("changelog"))
        return IssueDetails(IssueCard.from_json(data), _text(fields.get("description")),
                            tuple(_list(comments.get("comments"))[-20:]),
                            int(comments.get("total") or 0),
                            tuple(_list(history.get("histories"))[-20:]),
                            int(history.get("total") or 0),
                            self._parse_transitions(data) if isinstance(data.get("transitions"), list) else None)

    async def move(self, key, transition_id, *, destination_ids=()):
        # Revalidate immediately before writing. A stale board must never invent a
        # workflow transition or move to a status outside the chosen column.
        transitions = await self.transitions(key)
        allowed = [t for t in transitions if t.id == transition_id and
                   (not destination_ids or t.status_id in destination_ids)]
        if len(allowed) != 1:
            raise JiraBoardError("That workflow transition is no longer available. Refresh the issue.")
        await self.request("POST", issue_path(key) + "/transitions", payload={"transition": {"id": transition_id}})

    async def save(self, key, summary, description):
        if not summary.strip():
            raise JiraBoardError("Issue summary is required.")
        await self.request("PUT", issue_path(key), payload={"fields": {
            "summary": summary.strip(), "description": description}})

    async def comment(self, key, text):
        if not text.strip():
            raise JiraBoardError("Enter a comment first.")
        await self.request("POST", issue_path(key) + "/comment", payload={"body": text})

    async def create(self, project, issue_type, summary, description):
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", project.strip()) or not issue_type.strip() or not summary.strip():
            raise JiraBoardError("Project key, issue type and summary are required.")
        data = await self.request("POST", "rest/api/2/issue", payload={"fields": {
            "project": {"key": project.strip().upper()}, "issuetype": {"name": issue_type.strip()},
            "summary": summary.strip(), "description": description}})
        key = _text(data.get("key"))
        if not key:
            raise JiraBoardError("Jira accepted the create request but did not return the issue key. Refresh before retrying.")
        return key
