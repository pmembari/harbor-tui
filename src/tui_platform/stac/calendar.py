"""Single-window STAC acquisition calendar widget."""
from __future__ import annotations
import calendar
from datetime import date
from textual.containers import Horizontal, Vertical
from textual.widgets import Button, Select, Static
from ..stac_calendar_graphic import ChromiumCalendarSurface
from .spatial_search import calendar_date_bounds, parse_calendar_dates

class StacDateCalendar(Vertical):
    """Fixed-size, non-modal acquisition calendar anchored over the STAC pane.

    The browser screenshot occupies the same overlay rectangle as the classic
    fallback; neither child changes the map or search-panel geometry.
    """

    DEFAULT_CSS = """
    StacDateCalendar {
        display: none; position: absolute; layer: popovers; overlay: screen;
        width: 58; max-width: 92%; height: 34; max-height: 90%;
        offset: 0 0; margin: 0; padding: 0;
        overflow: hidden; background: #19242e;
        border: round #405360;
    }
    #date-dialog {
        height: 100%; width: 100%; padding: 1;
        overflow-y: auto; background: #19242e;
    }
    #date-dialog #date-apply, #date-dialog #date-cancel { min-width: 10; }
    #date-dialog Horizontal { height: 3; min-height: 3; width: 100%; }
    #date-dialog Button { width: 1fr; min-width: 4; margin: 0; padding: 0; }
    #date-dialog #date-prev, #date-dialog #date-next { width: 6; min-width: 6; }
    #date-month-select { width: 1fr; }
    #date-year-select { width: 14; min-width: 10; }
    #date-mode-label { height: 1; color: #66d9c8; text-style: bold; }
    #date-coverage { height: 1; color: #9eb0bd; }
    #date-count { height: 1; color: #66d9c8; }
    #date-weekdays { height: 1; color: #9eb0bd; }
    """

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.selected = set()
        self.mode = "range"
        self.bounds = calendar_date_bounds([])
        self.label = "Select a STAC collection"
        today = date.today()
        self.year, self.month = today.year, today.month
        self.days = [0] * 42

    def compose(self):
        yield ChromiumCalendarSurface(self, id="chromium-calendar")
        with Vertical(id="date-dialog"):
            yield Static("Acquisition dates", id="date-mode-label")
            yield Static("Collection temporal coverage", id="date-coverage")
            with Horizontal():
                yield Button("‹", id="date-prev")
                yield Select(
                    [(calendar.month_name[i], str(i)) for i in range(1,13)],
                    value=str(self.month), allow_blank=False, id="date-month-select")
                yield Select(
                    [(str(y), str(y)) for y in range(date.today().year, 1971, -1)],
                    value=str(self.year), allow_blank=False, id="date-year-select")
                yield Button("›", id="date-next")
            yield Static(" Mo   Tu   We   Th   Fr   Sa   Su", id="date-weekdays")
            for week in range(6):
                with Horizontal():
                    for day in range(7):
                        yield Button(" ", id=f"date-cell-{week*7+day}")
            yield Static("", id="date-count")
            with Horizontal():
                yield Button("7 days", id="date-quick-7")
                yield Button("30 days", id="date-quick-30")
                yield Button("Entire extent", id="date-quick-all")
            with Horizontal():
                yield Button("Clear", id="date-clear")
                yield Button("Cancel", id="date-cancel")
                yield Button("Apply", id="date-apply", variant="primary")

    def on_mount(self):
        self.refresh_days()

    def open(self, mode, current=""):
        self.mode = mode if mode in ("single", "range", "multiple") else "range"
        self.selected = set(parse_calendar_dates(self.mode, current))
        focus = date.fromisoformat(sorted(self.selected)[0]) if self.selected else date.today()
        focus = max(date.fromisoformat(self.bounds["min"]),
                    min(date.fromisoformat(self.bounds["max"]), focus))
        self.year, self.month = focus.year, focus.month
        self.display = True
        self.refresh_days()
        self._sync_graphic(view_date=focus.isoformat())
        self.query_one(ChromiumCalendarSurface).ensure_started()

    def set_bounds(self, start, end, label, source):
        low, high = date.fromisoformat(start), date.fromisoformat(end)
        if low > high:
            raise ValueError("Collection temporal start exceeds end")
        self.bounds = {"min": low.isoformat(), "max": high.isoformat(), "source": source}
        self.label = str(label)[:100]
        self.selected = {day for day in self.selected if start <= day <= end}
        month_index = self.year*12+self.month-1
        lo, hi = low.year*12+low.month-1, high.year*12+high.month-1
        month_index = max(lo, min(hi, month_index))
        self.year, zero_month = divmod(month_index, 12)
        self.month = zero_month+1
        if self.is_mounted:
            self.refresh_days()
            surface = self.query_one(ChromiumCalendarSurface)
            if self.display and surface.display:
                # Preserve unsaved Chromium selection while late metadata arrives.
                surface.set_state(min=self.bounds["min"], max=self.bounds["max"],
                                  label=self.label, source=self.bounds["source"])
            else:
                self._sync_graphic(view_date=date(self.year,self.month,1).isoformat())

    def _sync_graphic(self, *, view_date=None):
        state = {"mode": self.mode, "selected": sorted(self.selected),
                 "min": self.bounds["min"], "max": self.bounds["max"],
                 "label": self.label, "source": self.bounds["source"]}
        if view_date:
            state["viewDate"] = view_date
        self.query_one(ChromiumCalendarSurface).set_state(**state)

    def refresh_days(self):
        if not self.is_mounted:
            return
        self.query_one("#date-mode-label", Static).update(
            {"single":"Single date", "range":"Start and end dates",
             "multiple":"Multiple acquisition dates"}[self.mode])
        self.query_one("#date-coverage", Static).update(
            self.bounds["min"]+" — "+self.bounds["max"])
        with self.prevent(Select.Changed):
            self.query_one("#date-month-select", Select).value = str(self.month)
            self.query_one("#date-year-select", Select).value = str(self.year)
        days = [d for week in calendar.Calendar().monthdayscalendar(
            self.year, self.month) for d in week]
        self.days = days + [0]*(42-len(days))
        for index, day in enumerate(self.days):
            button = self.query_one(f"#date-cell-{index}", Button)
            value = date(self.year,self.month,day).isoformat() if day else ""
            button.label = str(day) if day else " "
            button.disabled = not day or not (
                self.bounds["min"] <= value <= self.bounds["max"])
            button.variant = "primary" if value in self.selected else "default"
        self.query_one("#date-count", Static).update(
            f"{len(self.selected)} dates · {self.bounds['source']}")

    def on_select_changed(self, event):
        if event.select.id not in ("date-month-select", "date-year-select"):
            return
        event.stop()
        try:
            if event.select.id == "date-month-select":
                self.month = int(event.value)
            else:
                self.year = int(event.value)
            low = date.fromisoformat(self.bounds["min"])
            high = date.fromisoformat(self.bounds["max"])
            index = max(low.year*12+low.month-1,
                        min(high.year*12+high.month-1,
                            self.year*12+self.month-1))
            self.year, m = divmod(index,12)
            self.month = m+1
        except (ValueError,TypeError):
            return
        self.refresh_days()

    def _apply(self):
        owner = self.parent
        while owner is not None and not isinstance(owner, _browser_type()):
            owner = owner.parent
        if owner is None:
            return
        try:
            days = sorted(self.selected)
            if not days or self.mode == "range" and len(days) != 2:
                raise ValueError("Choose "+("start and end dates" if self.mode == "range" else "at least one date"))
            if any(not self.bounds["min"] <= day <= self.bounds["max"] for day in days):
                raise ValueError("Dates must be within the collection temporal extent")
            owner._apply_calendar_dates(self.mode, days)
        except ValueError as exc:
            self.query_one("#date-count", Static).update(str(exc)[:65])
            return
        self.display = False

    def chromium_event(self, message):
        if message.get("type") == "close":
            self.display = False
        elif message.get("type") == "apply":
            mode = message.get("mode")
            self.mode = mode if mode in ("single","range","multiple") else self.mode
            self.selected = set(message.get("days") or [])
            self._apply()

    def on_button_pressed(self, event):
        event.stop()
        key = event.button.id
        if key == "date-cancel":
            self.display = False
            return
        if key == "date-apply":
            self._apply()
            return
        if key == "date-clear":
            self.selected.clear()
        elif key in ("date-prev","date-next"):
            n = self.year*12+self.month-1+(-1 if key=="date-prev" else 1)
            lo = date.fromisoformat(self.bounds["min"])
            hi = date.fromisoformat(self.bounds["max"])
            n = max(lo.year*12+lo.month-1, min(hi.year*12+hi.month-1, n))
            self.year, m = divmod(n,12)
            self.month = m+1
        elif key.startswith("date-quick-"):
            from datetime import timedelta
            upper = date.fromisoformat(self.bounds["max"])
            lower = date.fromisoformat(self.bounds["min"])
            value = key.rsplit("-",1)[1]
            first = lower if value == "all" else max(lower, upper-timedelta(days=int(value)-1))
            self.mode = "range"
            self.selected = {first.isoformat(), upper.isoformat()}
        elif key.startswith("date-cell-"):
            d = self.days[int(key.rsplit("-",1)[1])]
            if d:
                selected = date(self.year,self.month,d).isoformat()
                if not self.bounds["min"] <= selected <= self.bounds["max"]:
                    return
                if self.mode == "single":
                    self.selected = {selected}
                elif self.mode == "range":
                    self.selected = ({selected} if len(self.selected) != 1
                                     else {selected, *self.selected})
                elif selected in self.selected:
                    self.selected.remove(selected)
                elif len(self.selected) < 31:
                    self.selected.add(selected)
        self.refresh_days()
        self._sync_graphic(view_date=date(self.year,self.month,1).isoformat())

    def on_key(self, event):
        if event.key == "escape":
            event.stop()
            self.display = False


def _browser_type():
    from ..stac_browser import StacBrowser
    return StacBrowser
