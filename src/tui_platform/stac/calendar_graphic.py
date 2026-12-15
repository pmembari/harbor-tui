"""Floating Chromium-rendered STAC acquisition calendar for Kitty/Sixel.

The widget is not a Textual Screen or modal. It is an image-backed child of
the existing calendar popover and never requests a map redraw. JavaScript
receives only public collection coverage and local calendar selection state.
The original Textual calendar remains available as a non-graphical fallback.
"""
from __future__ import annotations

import asyncio
import hashlib
import io
import time

from PIL import Image
from textual import events
from textual.containers import Vertical
from textual.widgets import Static

from ..chromium_controls import svg_icon

HTML = r"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<style>
*{box-sizing:border-box}
html,body{margin:0;width:100%;height:100%;overflow:hidden}
body{background:#19242e;color:#e9f1f5;font:12px system-ui,Arial,sans-serif;min-height:0}
#panel{width:100%;height:100%;padding:9px 12px;display:flex;flex-direction:column;gap:5px;min-height:0;
  border:1px solid #465866;border-radius:10px;background:#19242e}
header{display:flex;align-items:center;gap:8px;font-size:15px;font-weight:650}
header svg{color:#66d9c8;flex:none}
header .grow{flex:1}
#close{background:transparent;border:0;padding:4px;width:26px;height:26px}
#coverage{font-size:10px;line-height:1.35;color:#9eb0bd;overflow:hidden;text-overflow:ellipsis;
  white-space:nowrap;margin-top:-3px}
#bounds{font-size:10px;color:#75cabe}
button{color:#dfe9ef;background:#263542;border:1px solid #405360;border-radius:7px;
  font:500 12px system-ui,Arial,sans-serif;cursor:pointer;min-height:28px;padding:4px 10px}
button:hover{background:#344a59;border-color:#7893a2}
button:focus-visible{outline:2px solid #66d9c8;outline-offset:1px}
button:disabled{opacity:.34;cursor:default}
button svg{width:15px;height:15px;vertical-align:middle}
#mode{display:grid;grid-template-columns:repeat(3,1fr);gap:5px}
#mode button{font-size:11px;padding:5px}
#mode button.active{border-color:#66d9c8;background:#235453;color:#f2fffc}
#navigation{display:flex;align-items:center;gap:5px;position:relative;flex:0 0 auto}
#navigation .step{width:29px;min-width:29px;padding:4px}
#month-selector{width:42%}
#year-selector{flex:1;min-width:70px}
.choice{position:relative}
.choice>button{display:flex;align-items:center;justify-content:space-between;width:100%;gap:8px}
.menu{position:absolute;top:31px;left:0;right:0;z-index:20;background:#22313d;
 border:1px solid #617986;border-radius:8px;max-height:207px;overflow-y:auto;box-shadow:0 6px 16px #090e14}
.menu[hidden]{display:none}
.menu button{display:block;width:100%;text-align:left;border:0;background:transparent;
 border-radius:0;font-size:11px;min-height:28px;padding:5px 9px}
.menu button:hover,.menu button.selected{background:#29585a}
#weekday,#grid{display:grid;grid-template-columns:repeat(7,minmax(0,1fr));gap:3px}
#weekday span{text-align:center;color:#8da2af;font-size:10px}
#grid{flex:1 1 auto;min-height:102px;grid-template-rows:repeat(6,minmax(16px,1fr));overflow:hidden}
#grid button{width:100%;height:100%;min-height:0;border:1px solid transparent;
 border-radius:6px;padding:0;background:transparent}
#grid button:hover:enabled{background:#38515d}
#grid button.in-range{background:#214b50}
#grid button.selected{background:#27746f;border-color:#66d9c8;color:#fff;font-weight:700}
#grid button.outside{opacity:.25}
#quick{display:flex;gap:5px;flex:0 0 auto}
#quick button{flex:1;font-size:10px;padding:4px 2px}
#selection{min-height:20px;flex:0 0 auto;display:flex;align-items:center;justify-content:space-between;
 font-size:11px;gap:5px;color:#b1c2cd;border-top:1px solid #405360;padding-top:7px}
#summary{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
#footer{display:flex;align-items:center;gap:7px;flex:0 0 34px;min-height:34px;margin-top:auto;position:relative;z-index:5;background:#19242e}
#footer button{flex:1;min-height:31px}
#footer #apply{background:#235b58;border-color:#66d9c8;color:#eafff8;font-weight:700}
#footer #apply:hover{background:#2d7470}
#message{font-size:10px;color:#f4b77a;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;min-height:12px;flex:0 0 12px}
::-webkit-scrollbar{width:6px}
::-webkit-scrollbar-thumb{background:#587180;border-radius:8px}
</style></head><body>
<div id="panel" role="dialog" aria-label="Satellite acquisition date calendar" aria-modal="false">
<header><span id="calendar-symbol"></span><span>Acquisition dates</span><span class="grow"></span>
<button id="close" title="Close calendar" aria-label="Close calendar"></button></header>
<div id="coverage"></div><div id="bounds"></div>
<div id="mode">
<button data-mode="single">Single</button>
<button data-mode="range">Date range</button>
<button data-mode="multiple">Multiple</button>
</div>
<div id="navigation">
<button id="prev" class="step" title="Previous month" aria-label="Previous month"></button>
<div id="month-selector" class="choice"><button id="month-button"></button><div id="month-menu" class="menu" hidden></div></div>
<div id="year-selector" class="choice"><button id="year-button"></button><div id="year-menu" class="menu" hidden></div></div>
<button id="next" class="step" title="Next month" aria-label="Next month"></button>
</div>
<div id="weekday"><span>Mo</span><span>Tu</span><span>We</span><span>Th</span><span>Fr</span><span>Sa</span><span>Su</span></div>
<div id="grid" role="grid" aria-label="Acquisition calendar days"></div>
<div id="quick"><button data-quick="7">7 days</button><button data-quick="30">30 days</button>
<button data-quick="90">90 days</button><button data-quick="all">Entire extent</button></div>
<div id="selection"><span id="summary">No dates selected</span></div>
<div id="message" aria-live="polite"></div>
<div id="footer"><button id="clear">Clear</button><button id="cancel">Cancel</button><button id="apply" aria-label="Apply selected acquisition dates">✓ Apply dates</button></div>
</div>
<script>
"use strict";
const $=id=>document.getElementById(id);
const months=["January","February","March","April","May","June","July","August",
              "September","October","November","December"];
const icons=__ICONS__;
$("calendar-symbol").innerHTML=icons.calendar;
$("close").innerHTML=icons.close;
$("prev").innerHTML=icons.prev;
$("next").innerHTML=icons.next;
window.calendarEvents=[];
window.calendarDirty=true;
const today=()=>new Date().toISOString().slice(0,10);
let state={min:"1972-07-23",max:today(),label:"No selected collection",
  source:"No collection extent available",mode:"range",selected:[],
  year:Number(today().slice(0,4)),month:Number(today().slice(5,7))};
function iso(y,m,d){return String(y).padStart(4,"0")+"-"+String(m).padStart(2,"0")+"-"+String(d).padStart(2,"0")}
function dateFromDay(d){return new Date(d+"T00:00:00Z")}
function shiftDays(day,delta){let d=dateFromDay(day);d.setUTCDate(d.getUTCDate()+delta);return d.toISOString().slice(0,10)}
function allowed(d){return d>=state.min&&d<=state.max}
function monthValue(y,m){return y*12+m-1}
function closeMenus(){$("month-menu").hidden=true;$("year-menu").hidden=true}
function emit(type,data){window.calendarEvents.push({type,...(data||{})})}
function draw(){
 const view=monthValue(state.year,state.month);
 const minMonth=monthValue(+state.min.slice(0,4),+state.min.slice(5,7));
 const maxMonth=monthValue(+state.max.slice(0,4),+state.max.slice(5,7));
 $("coverage").textContent=state.label+" · "+state.source;
 $("bounds").textContent="Available: "+state.min+" — "+state.max;
 $("month-button").textContent=months[state.month-1]+"  ▾";
 $("year-button").textContent=state.year+"  ▾";
 $("prev").disabled=view<=minMonth;$("next").disabled=view>=maxMonth;
 for(const b of document.querySelectorAll("[data-mode]"))
  b.classList.toggle("active",b.dataset.mode===state.mode);
 const grid=$("grid");grid.replaceChildren();
 const first=(new Date(Date.UTC(state.year,state.month-1,1)).getUTCDay()+6)%7;
 const total=new Date(Date.UTC(state.year,state.month,0)).getUTCDate();
 const range=state.mode==="range"&&state.selected.length===2?state.selected:[];
 for(let i=0;i<42;i++){
  const day=i-first+1;
  const btn=document.createElement("button");
  const inMonth=day>0&&day<=total;
  const value=inMonth?iso(state.year,state.month,day):"";
  btn.textContent=inMonth?String(day):"";
  btn.className=!inMonth?"outside":"";
  btn.disabled=!inMonth||!allowed(value);
  if(inMonth){
   if(range.length===2&&value>range[0]&&value<range[1])btn.classList.add("in-range");
   if(state.selected.includes(value))btn.classList.add("selected");
   btn.setAttribute("aria-label",value);
   btn.setAttribute("aria-pressed",String(state.selected.includes(value)));
   btn.onclick=()=>choose(value);
  }
  grid.appendChild(btn);
 }
 let summary="No dates selected";
 if(state.selected.length){
  summary=state.mode==="range"?state.selected.join("  →  "):
     state.mode==="multiple"?state.selected.length+" dates · "+state.selected.slice(0,2).join(", "):
     state.selected[0];
 }
 $("summary").textContent=summary;
 $("apply").disabled=!(state.selected.length&&
   (state.mode!=="range"||state.selected.length===2));
 window.calendarDirty=true;
}
function choose(day){
 $("message").textContent="";
 if(state.mode==="single")state.selected=[day];
 else if(state.mode==="range"){
  if(state.selected.length!==1||state.selected[0]===day)state.selected=[day];
  else state.selected=[state.selected[0],day].sort();
 }else{
  if(state.selected.includes(day))state.selected=state.selected.filter(d=>d!==day);
  else if(state.selected.length<31)state.selected.push(day);
  else $("message").textContent="Maximum 31 separate acquisition dates";
  state.selected.sort();
 }
 draw();
}
function updateMonth(delta){
 let n=monthValue(state.year,state.month)+delta;
 let lo=monthValue(+state.min.slice(0,4),+state.min.slice(5,7));
 let hi=monthValue(+state.max.slice(0,4),+state.max.slice(5,7));
 if(n<lo||n>hi)return;
 state.year=Math.floor(n/12);state.month=n%12+1;closeMenus();draw();
}
$("prev").onclick=()=>updateMonth(-1);
$("next").onclick=()=>updateMonth(1);
window.calendarShiftMonth=updateMonth;
function menu(which){
 const chosen=which==="year"?$("year-menu"):$("month-menu");
 const other=which==="year"?$("month-menu"):$("year-menu");
 other.hidden=true;
 if(!chosen.hidden){chosen.hidden=true;window.calendarDirty=true;return}
 chosen.replaceChildren();
 const minYear=+state.min.slice(0,4),maxYear=+state.max.slice(0,4);
 const values=which==="year"?Array.from({length:maxYear-minYear+1},(_,i)=>maxYear-i):
                                  Array.from({length:12},(_,i)=>i+1);
 for(const value of values){
  const button=document.createElement("button");button.type="button";
  button.textContent=which==="year"?String(value):months[value-1];
  button.className=value===state[which]?"selected":"";
  button.onclick=()=>{
   state[which]=value;
   let current=monthValue(state.year,state.month);
   let lo=monthValue(minYear,+state.min.slice(5,7));
   let hi=monthValue(maxYear,+state.max.slice(5,7));
   if(current<lo){state.year=minYear;state.month=+state.min.slice(5,7)}
   if(current>hi){state.year=maxYear;state.month=+state.max.slice(5,7)}
   closeMenus();draw();
  };
  chosen.appendChild(button);
 }
 chosen.hidden=false;window.calendarDirty=true;
 const selected=chosen.querySelector(".selected");
 if(selected)selected.scrollIntoView({block:"nearest"});
}
$("year-button").onclick=()=>menu("year");
$("month-button").onclick=()=>menu("month");
for(const b of document.querySelectorAll("[data-mode]"))b.onclick=()=>{
 state.mode=b.dataset.mode;state.selected=[];closeMenus();draw();
};
for(const b of document.querySelectorAll("[data-quick]"))b.onclick=()=>{
 let first=b.dataset.quick==="all"?state.min:shiftDays(state.max,-Number(b.dataset.quick)+1);
 if(first<state.min)first=state.min;
 state.mode="range";state.selected=[first,state.max];
 state.year=+state.max.slice(0,4);state.month=+state.max.slice(5,7);
 closeMenus();$("message").textContent="";draw();
};
$("clear").onclick=()=>{state.selected=[];$("message").textContent="";draw()};
$("cancel").onclick=$("close").onclick=()=>emit("close");
$("apply").onclick=()=>{
 if(!state.selected.length||state.mode==="range"&&state.selected.length!==2){
  $("message").textContent="Select "+(state.mode==="range"?"start and end dates":"at least one date");
  window.calendarDirty=true;return;
 }
 if(state.selected.some(d=>!allowed(d))){
  $("message").textContent="Dates are outside collection temporal coverage";window.calendarDirty=true;return;
 }
 emit("apply",{mode:state.mode,days:state.selected.slice()});
};
document.addEventListener("keydown",event=>{
 if(event.key==="Escape"){
  if(!$("month-menu").hidden||!$("year-menu").hidden){closeMenus();draw()}
  else emit("close");
 }
});
document.addEventListener("click",event=>{
 if(!event.target.closest(".choice")&&
    (!$("month-menu").hidden||!$("year-menu").hidden)){closeMenus();draw()}
});
window.calendarSet=next=>{
 const oldMax=state.max;
 state={...state,...next};
 if(!state.min||!state.max||state.min>state.max)state.min=state.max;
 state.selected=Array.from(new Set((state.selected||[]).filter(allowed))).sort().slice(0,31);
 if(next.viewDate){
  const focus=next.viewDate;
  state.year=+focus.slice(0,4);state.month=+focus.slice(5,7);
 }else if(next.max&&oldMax!==next.max&&!next.selected){
  state.year=+state.max.slice(0,4);state.month=+state.max.slice(5,7);
 }
 const n=Math.max(monthValue(+state.min.slice(0,4),+state.min.slice(5,7)),
   Math.min(monthValue(+state.max.slice(0,4),+state.max.slice(5,7)),monthValue(state.year,state.month)));
 state.year=Math.floor(n/12);state.month=n%12+1;
 closeMenus();draw();
};
window.calendarSet(state);
</script></body></html>"""


def render_calendar_html():
    import json
    icons = {"calendar": svg_icon("calendar"), "close": svg_icon("close"),
             "prev": svg_icon("arrow-left"), "next": svg_icon("chevron")}
    # No external fonts, scripts, images, or CDNs are loaded.
    return HTML.replace("__ICONS__", json.dumps(icons))


class ChromiumCalendarSurface(Vertical, can_focus=True):
    """Screenshot-backed browser page with bounded mouse and keyboard events."""

    DEFAULT_CSS = """
    ChromiumCalendarSurface { display: none; width: 100%; height: 100%; }
    ChromiumCalendarSurface > #stac-calendar-image { width: 100%; height: 100%; }
    """

    def __init__(self, owner, **kwargs):
        super().__init__(**kwargs)
        self.owner = owner
        self.page = None
        self.browser = None
        self._runtime = None
        self._started = False
        self._busy = False
        self._last_capture = 0.0
        self._image_hash = None
        self.viewport = (380, 420)
        self._pressed = None
        self._hover_point = None
        self._pending_state = None

    def compose(self):
        from ..aws.app import TGPImage, SixelImage, native_backend
        backend = native_backend()
        kind = TGPImage if backend == "kitty" else SixelImage if backend == "sixel" else None
        if kind is not None:
            yield kind(Image.new("RGB", self.viewport, "#19242e"), id="stac-calendar-image")
        else:
            yield Static("Use the accessible calendar controls below.", id="stac-calendar-image")

    def on_mount(self):
        self.set_interval(.20, self.capture)

    def ensure_started(self):
        from ..aws.app import native_backend
        if self._started or native_backend() not in ("kitty", "sixel"):
            return
        self._started = True
        self.run_worker(self.start(), group="stac-calendar-browser", exclusive=True)

    def set_state(self, **state):
        self._pending_state = {**(self._pending_state or {}), **state}
        if self.owner.display:
            self.call_after_refresh(self.capture)

    async def start(self):
        try:
            runtime = getattr(self.app, "_chromium_controls_runtime", None)
            if runtime is None:
                runtime = {"lock": asyncio.Lock(), "driver": None,
                           "browser": None, "pages": 0, "error": False}
                self.app._chromium_controls_runtime = runtime
            self._runtime = runtime
            async with runtime["lock"]:
                if runtime["error"]:
                    raise RuntimeError("Chromium controls unavailable")
                if runtime["browser"] is None:
                    from playwright.async_api import async_playwright
                    driver = await async_playwright().start()
                    try:
                        browser = await driver.chromium.launch(headless=True)
                    except Exception:
                        await driver.stop()
                        runtime["error"] = True
                        raise
                    runtime["driver"], runtime["browser"] = driver, browser
                self.browser = runtime["browser"]
                self.page = await self.browser.new_page(
                    viewport={"width": self.viewport[0], "height": self.viewport[1]},
                    device_scale_factor=1)
                runtime["pages"] += 1
            await self.page.set_content(render_calendar_html(), wait_until="domcontentloaded")
            if not self.is_mounted:
                return
            self.owner.query_one("#date-dialog").display = False
            self.display = True
            await self.capture()
        except Exception:
            self.display = False
            if self.is_mounted:
                self.owner.query_one("#date-dialog").display = True
            await self._close_browser()

    async def capture(self):
        if self._busy or self.page is None or not self.owner.display:
            return
        self._busy = True
        try:
            frame = self.query_one("#stac-calendar-image")
            area = frame.content_region
            if area.width < 5 or area.height < 6:
                return
            # Pixel dimensions follow the actual Kitty cell geometry.
            size = (max(330,min(620,area.width*7)),
                    max(410,min(700,area.height*14)))
            resized = size != self.viewport
            if resized:
                await self.page.set_viewport_size({"width":size[0],"height":size[1]})
                self.viewport = size
            if self._pending_state is not None:
                await self.page.evaluate("(s)=>window.calendarSet(s)", self._pending_state)
                self._pending_state = None
            if not resized and not await self.page.evaluate("window.calendarDirty"):
                return
            await self.page.evaluate("window.calendarDirty=false")
            raw = await self.page.screenshot(type="png", timeout=4500)
            digest = hashlib.blake2b(raw, digest_size=16).digest()
            if digest != self._image_hash:
                frame.image = Image.open(io.BytesIO(raw)).convert("RGB")
                self._image_hash = digest
            self._last_capture = time.monotonic()
        except Exception:
            # Textual fallback remains available if a Chromium frame fails.
            pass
        finally:
            self._busy = False

    def _point(self, event):
        frame = self.query_one("#stac-calendar-image")
        region = frame.content_region
        if not region.width or not region.height or not region.contains(event.screen_x,event.screen_y):
            return None
        return ((event.screen_x-region.x+.5)*self.viewport[0]/region.width,
                (event.screen_y-region.y+.5)*self.viewport[1]/region.height)

    def on_mouse_down(self, event: events.MouseDown):
        pos = self._point(event)
        if pos and self.page and event.button == 1:
            self._pressed = pos
            self.focus()
            event.stop()

    def on_mouse_move(self, event: events.MouseMove):
        pos = self._point(event)
        if pos is None or self.page is None:
            return
        rounded = (round(pos[0]/7), round(pos[1]/7))
        if rounded == self._hover_point:
            return
        self._hover_point = rounded
        self.run_worker(self._hover(*pos), group="stac-calendar-hover", exclusive=True)

    async def _hover(self, x, y):
        try:
            await self.page.mouse.move(x, y)
            await self.page.evaluate("window.calendarDirty=true")
        except Exception:
            pass

    async def on_mouse_up(self, event: events.MouseUp):
        pos, previous = self._point(event), self._pressed
        self._pressed = None
        if not (pos and previous and self.page and event.button == 1):
            return
        event.stop()
        if abs(pos[0]-previous[0])+abs(pos[1]-previous[1]) > 50:
            return
        try:
            await self.page.mouse.click(*pos)
            await self._drain_events()
            await self.page.evaluate("window.calendarDirty=true")
            await self.capture()
        except Exception:
            pass

    async def _drain_events(self):
        if self.page is None:
            return
        events_ = await self.page.evaluate("window.calendarEvents.splice(0)")
        for item in events_:
            self.owner.chromium_event(item)

    def on_mouse_scroll_up(self, event):
        self._scroll(event, -115)

    def on_mouse_scroll_down(self, event):
        self._scroll(event, 115)

    def _scroll(self, event, delta):
        if self.page is None:
            return
        pos = self._point(event)
        if pos is None:
            return
        event.stop()
        self.run_worker(self._wheel(*pos, delta), group="calendar-wheel", exclusive=True)

    async def _wheel(self, x, y, amount):
        try:
            await self.page.mouse.move(x, y)
            await self.page.mouse.wheel(0, amount)
            await self.page.evaluate("window.calendarDirty=true")
        except Exception:
            pass

    async def on_key(self, event):
        if event.key == "escape":
            event.stop()
            self.owner.display = False
            return
        if self.page is None:
            return
        if event.key in ("left", "right"):
            event.stop()
            await self.page.evaluate("(d)=>{window.calendarShiftMonth?.(d)}",
                                     -1 if event.key=="left" else 1)
        elif event.key in ("tab", "shift+tab", "enter", "space"):
            event.stop()
            keys = {"tab":"Tab", "shift+tab":"Shift+Tab",
                    "enter":"Enter", "space":"Space"}
            await self.page.keyboard.press(keys[event.key])
            await self._drain_events()
        await self.page.evaluate("window.calendarDirty=true")

    async def _close_browser(self):
        runtime = self._runtime
        if self.page is not None:
            try:
                await self.page.close()
            except Exception:
                pass
            self.page = None
            if runtime is not None:
                async with runtime["lock"]:
                    runtime["pages"] = max(0, runtime["pages"]-1)
                    if runtime["pages"] == 0:
                        browser, driver = runtime["browser"], runtime["driver"]
                        runtime["browser"] = runtime["driver"] = None
                        if browser is not None:
                            try:
                                await browser.close()
                            except Exception:
                                pass
                        if driver is not None:
                            try:
                                await driver.stop()
                            except Exception:
                                pass
        self.browser = None

    async def on_unmount(self):
        await self._close_browser()
