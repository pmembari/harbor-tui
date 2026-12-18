"""STAC inline map navigation and footprint rendering controller."""
from __future__ import annotations
import asyncio
import math
import sys
from textual.widgets import Button, Input, Static, TextArea, DataTable
from .calendar import StacDateCalendar
from .profiles import StacProfiles
from .controls import StacZoomSlider, StacMapMenus
from .spatial_search import bbox_feature

class StacMapController:
    """Mixin implemented by the unified STAC browser; no separate app or window."""

    def _map_action(self, action):
        panel = self.query_one("#stac-map")
        if action == "toggle":
            panel.display = not panel.display
            if not panel.display:
                return
            self.call_after_refresh(self._map_action, "fit")
            return
        elif action == "draw":
            if self.aoi_drawing:
                from ..geo_operations import drawn_multipolygon
                try:
                    drawn_multipolygon(self.aoi_polygons + [self.aoi_points])
                except ValueError as exc:
                    self.query_one("#stac-status", Static).update(str(exc))
                    return
                self.aoi_polygons.append(self.aoi_points)
                self.aoi_points = []
            else:
                self.aoi_points = []
            self.aoi_drawing = not self.aoi_drawing
            self.query_one("#stac-map-draw", Button).label = "Finish" if self.aoi_drawing else "Draw AOI"
        elif action == "undo":
            if self.aoi_points:
                self.aoi_points.pop()
            elif self.aoi_polygons and not self.aoi_drawing:
                self.aoi_polygons.pop()
        elif action == "clear":
            self.aoi_points.clear()
            self.aoi_polygons.clear()
        elif action in ("2d","3d"):
            self.map_mode = action.upper()
        elif action == "plus":
            self.map_percent = min(100,self.map_percent+10)
        elif action == "minus":
            self.map_percent = max(1,self.map_percent-10)
        elif action == "pitch":
            self.map_pitch = {30:45,45:55,55:70,70:30}.get(self.map_pitch,55)
        elif action == "height":
            self.map_height = {1:2,2:4,4:1}.get(self.map_height,2)
        elif action == "rotate":
            self.map_bearing = (self.map_bearing+30)%360
        elif action == "fit":
            self.map_center = [0,0]
            self.map_zoom = 1
            self.map_fit = True
            self.map_percent = 100
            box = self.map_doc.get("bbox")
            if not box:
                boxes = self.map_doc.get("extent",{}).get("spatial",{}).get("bbox",[])
                box = boxes[0] if boxes else None
            if box and len(box)==4:
                import math
                a,b,c,d = box
                self.map_center = [(a+c)/2,(b+d)/2]
                self.map_zoom = max(0,min(18,math.log2(180/max(abs(c-a),abs(d-b),0.001))))
        elif action in ("left","right","up","down"):
            step = 60/(2**self.map_zoom)
            if self.map_mode == "2D":
                try:
                    step = float(self.query_one("#stac-pan-step", Input).value)
                    if not 0 < step <= 5:
                        raise ValueError()
                except ValueError:
                    self.query_one("#stac-status", Static).update("Pan step must be greater than 0 and at most 5 degrees.")
                    return
            self.map_center[0] = (self.map_center[0]+step*({"left":-1,"right":1}.get(action,0))+180)%360-180
            self.map_center[1] = max(-85.05112878,min(85.05112878,self.map_center[1]+step*({"down":-1,"up":1}.get(action,0))))
        if action in ("draw", "undo", "clear"):
            self._paint_aoi()
            return
        if action not in ("fit", "plus", "minus", "2d", "3d", "rotate", "pitch", "height", "draw", "undo", "clear"):
            self.map_fit = False
        self.query_one("#stac-zoom-label", StacZoomSlider).sync(self.map_percent)
        if panel.display:
            self._refresh_map_view(navigation=self.map_mode == "3D" and action in ("plus","minus","rotate","pitch","height","left","right","up","down"))

    def on_mouse_scroll_up(self, event):
        self._wheel_zoom(event, 1)

    def on_mouse_scroll_down(self, event):
        self._wheel_zoom(event, -1)

    def _map_controls_contain(self, event):
        # Never route overlay clicks, scrolls or AOI vertices to the map beneath.
        controls = (
            self.query_one("#stac-inspector"),
            self.query_one("#stac-search"),
            self.query_one(StacProfiles),
            self.query_one(StacDateCalendar),
        )
        menus = self.query_one(StacMapMenus)
        if menus.display and menus.visible and menus.contains_pointer(event.screen_x, event.screen_y):
            return True
        return any(
            control.display and control.visible
            and control.region.contains(event.screen_x, event.screen_y)
            for control in controls
        )

    def _wheel_zoom(self, event, steps):
        if (self.map_mode != "2D" and not event.ctrl) or not self.query_one("#stac-map").display:
            return
        widget = self.query_one("#stac-map-image")
        if self._map_controls_contain(event) or self._nav_hit(event):
            return
        if not widget.region.contains(event.screen_x, event.screen_y):
            return
        event.stop()
        self._remember()
        self.map_percent = max(1, min(100, self.map_percent + 10 * steps))
        self.query_one("#stac-zoom-label", StacZoomSlider).sync(self.map_percent)
        if self.map_mode == "3D":
            self.map_fit = False
            self._refresh_map_view(navigation=True)
            return
        timer = getattr(self, "_wheel_timer", None)
        if timer is not None:
            timer.stop()
        self._wheel_timer = self.set_timer(.20, self._refresh_map_view)

    def on_mouse_down(self, event):
        if event.button != 1:
            return
        popup = self.query_one(StacDateCalendar)
        if popup.display:
            if not popup.region.contains(event.screen_x, event.screen_y):
                popup.display = False
            event.stop()
            return
        if self._map_controls_contain(event):
            return
        self.query_one(StacMapMenus).close_menu(restore_focus=False)
        hit = self._nav_hit(event)
        if hit:
            event.stop()
            self._nav_pressed = hit[0]
            if hit[0] == "slider":
                from ..stac_nav_graphic import slider_percent
                self._remember()
                self._nav_dragging = True
                self.capture_mouse()
                self.map_percent = slider_percent(hit[1])
                self._paint_aoi()
            return
        if self.aoi_drawing:
            return
        widget = self.query_one("#stac-map-image")
        if self._map_controls_contain(event):
            return
        if not widget.region.contains(event.screen_x, event.screen_y):
            return
        self._map_drag = (event.screen_x, event.screen_y)
        self._map_drag_last = self._map_drag
        self._map_drag_moved = False
        self.capture_mouse()
        event.stop()

    def on_mouse_up(self, event):
        selected = getattr(self, "_nav_pressed", None)
        if selected and event.button == 1:
            self._nav_pressed = None
            event.stop()
            if selected == "slider":
                self._nav_dragging = False
                self.release_mouse()
                from ..stac_nav_graphic import slider_percent
                y = self._nav_hit_slider_y(event)
                if y is not None:
                    self.map_percent = slider_percent(y)
                self.query_one("#stac-zoom-label", StacZoomSlider).sync(self.map_percent)
                self._refresh_map_view(navigation=self.map_mode == "3D")
            elif self._nav_hit(event) and self._nav_hit(event)[0] == selected:
                self._remember()
                self._map_action(selected)
            return
        start = getattr(self, "_map_drag", None)
        if start is None or event.button != 1:
            return
        self._map_drag = None
        self.release_mouse()
        if self.map_mode == "3D":
            self._drag_3d_to(event.screen_x,event.screen_y)
            if getattr(self,"_map_drag_moved",False):
                self._refresh_map_view()
            event.stop()
            return
        widget = self.query_one("#stac-map-image")
        dx, dy = event.screen_x-start[0], event.screen_y-start[1]
        if not (dx or dy):
            return
        self._remember()
        grid = getattr(self, "aoi_grid", None)
        if grid:
            x = max(0,min(100,round(50-100*dx/max(1,widget.region.width))))
            y = max(0,min(100,round(50-100*dy/max(1,widget.region.height))))
            point = grid[y][x]
            if point:
                self.map_center = list(point)
        else:
            step = 360 / (2**self.map_zoom)
            self.map_center = [(self.map_center[0]-dx*step/max(1,widget.region.width)+180)%360-180,
                               max(-85,min(85,self.map_center[1]+dy*step/max(1,widget.region.height)))]
        self.map_fit = False
        self._refresh_map_view()
        event.stop()

    def _paint_aoi(self):
        base = getattr(self, "_map_base_image", None)
        grid = getattr(self, "aoi_grid", None)
        if base is None:
            return
        from PIL import ImageDraw
        from ..stac_tiles import copy_scene
        image = copy_scene(base)
        for ring in (self.aoi_polygons + [self.aoi_points]) if grid else []:
            pixels = []
            for lon, lat in ring:
                if "projection" in base.info:
                    from ..stac_tiles import mercator
                    cx,cy,c,s,scale = base.info["projection"]
                    x,y = mercator(lon,lat)
                    dx,dy = (x-cx+.5)%1-.5, y-cy
                    pixels.append((image.width/2+(c*dx+s*dy)*scale,
                                   image.height/2+(-s*dx+c*dy)*scale))
                    continue
                def distance(entry):
                    x,y,p = entry
                    return ((p[0]-lon+180)%360-180)**2 + (p[1]-lat)**2
                candidates = ((x,y,p) for y,row in enumerate(grid) for x,p in enumerate(row) if p is not None)
                nearest = min(candidates, key=distance, default=None)
                if nearest:
                    x,y,_ = nearest
                    pixels.append((x*(image.width-1)/100,y*(image.height-1)/100))
            draw = ImageDraw.Draw(image, "RGBA")
            if len(pixels)>=3:
                draw.polygon(pixels, fill=(255,179,71,45), outline=(255,179,71,255), width=3)
            elif len(pixels)==2:
                draw.line(pixels, fill=(255,179,71,255), width=3)
            for x,y in pixels:
                draw.ellipse((x-4,y-4,x+4,y+4), fill=(255,179,71,255))
        from ..stac_nav_graphic import compose as compose_navigation
        self.query_one("#stac-map-image").image = compose_navigation(
            image, self.map_percent)

    def _nav_hit(self, event):
        """Hit-test the exact compass pixels drawn over the map image."""
        widget = self.query_one("#stac-map-image")
        region = widget.region
        image = getattr(self, "_map_base_image", None)
        if (image is None or region.width <= 0 or region.height <= 0 or
                not region.contains(event.screen_x, event.screen_y)):
            return None
        from ..stac_nav_graphic import hit_test
        x = (event.screen_x - region.x + .5)*image.width/region.width
        y = (event.screen_y - region.y + .5)*image.height/region.height
        action = hit_test(x,y)
        return (action, y) if action else None

    def on_mouse_move(self, event):
        if getattr(self,"_nav_dragging",False):
            hit_y = self._nav_hit_slider_y(event)
            if hit_y is not None:
                from ..stac_nav_graphic import slider_percent
                self.map_percent = slider_percent(hit_y)
                self._paint_aoi()
            event.stop()
            return
        if self.map_mode == "3D" and getattr(self,"_map_drag",None) is not None:
            self._drag_3d_to(event.screen_x,event.screen_y)
            event.stop()

    def _drag_3d_to(self, x, y):
        previous = getattr(self,"_map_drag_last",None)
        if previous is None:
            return
        self._map_drag_last = (x,y)
        dx,dy = x-previous[0],y-previous[1]
        if not (dx or dy):
            return
        if not getattr(self,"_map_drag_moved",False):
            self._remember()
            self._map_drag_moved = True
        widget = self.query_one("#stac-map-image")
        camera = getattr(self,"_map_base_image",None)
        frame = camera.info.get("terrain_camera") if camera is not None else None
        from ..aws.terrain_camera import pan_from_frame, pan_center
        nx,ny = dx/max(1,widget.region.width),dy/max(1,widget.region.height)
        if frame and frame.get("viewport"):
            self.map_center = pan_from_frame(self.map_center,frame,nx,ny)
        else:
            self.map_center = pan_center(self.map_center,self.map_zoom,
                (max(1,widget.region.width)*8,max(1,widget.region.height)*16),nx,ny,self.map_bearing)
        self.map_fit = False
        self._refresh_map_view(navigation=True)

    def _nav_hit_slider_y(self, event):
        widget = self.query_one("#stac-map-image")
        image = getattr(self, "_map_base_image", None)
        if image is None or widget.region.height <= 0:
            return None
        return (event.screen_y - widget.region.y + .5)*image.height/widget.region.height

    def on_click(self, event):
        popup = self.query_one(StacDateCalendar)
        if popup.display:
            return
        if not self.aoi_drawing:
            return
        widget = self.query_one("#stac-map-image")
        region = widget.region
        if self._map_controls_contain(event) or self._nav_hit(event):
            return
        if not region.contains(event.screen_x, event.screen_y):
            return
        grid = getattr(self, "aoi_grid", None)
        if not grid:
            self.query_one("#stac-status", Static).update("AOI requires a live 2D satellite map.")
            return
        x = min(100, max(0, round(100*(event.screen_x-region.x+0.5)/region.width)))
        y = min(100, max(0, round(100*(event.screen_y-region.y+0.5)/region.height)))
        point = grid[y][x]
        if point is not None:
            self._remember()
            self.aoi_points.append(point)
            event.stop()
            self._paint_aoi()

    def on_key(self, event):
        if event.key == "escape":
            event.stop()
            if self.query_one(StacMapMenus).close_menu():
                return
            self.action_cancel_workspace()
            return
        if event.key == "ctrl+z" and not isinstance(self.app.focused, (Input, TextArea)):
            event.stop()
            self.action_undo_workspace()
            return
        if not self.query_one("#stac-map").display or isinstance(self.app.focused, (Input, TextArea, DataTable)):
            return
        action = {"left":"left","right":"right","up":"up","down":"down",
                  "plus":"plus","minus":"minus","ctrl+home":"fit"}.get(event.key)
        if action:
            event.stop()
            self._remember()
            self._map_action(action)

    def on_resize(self, event):
        if self.is_mounted and self.display and self.query_one("#stac-map").display:
            timer = getattr(self, "_resize_map_timer", None)
            if timer is not None:
                timer.stop()
            self._resize_map_timer = self.set_timer(.25, self._refresh_map_view)

    def _selection_geometry(self):
        from ..stac_map import footprints
        geometry = footprints(self.map_doc)
        if self._search_area_bbox is not None:
            geometry = {**geometry, "features": [*geometry["features"],
                        bbox_feature(self._search_area_bbox)]}
        return geometry

    def _scene_key(self, size):
        return (id(self.document), tuple(self.map_center), self.map_zoom,
                self.map_bearing, self.map_percent, size)

    def _paint_selection_only(self):
        """Keep raster pixels and camera fixed while selecting footprints."""
        if not self.display or not self.query_one("#stac-map").display:
            return
        self._selection_paint_revision = getattr(self, "_selection_paint_revision", 0) + 1
        timer = getattr(self, "_selection_paint_timer", None)
        if timer is not None:
            timer.stop()
        self._selection_paint_timer = self.set_timer(.035, self._start_selection_paint)

    def _start_selection_paint(self):
        if not getattr(self, "_selection_paint_running", False):
            self._selection_paint_running = True
            self.run_worker(self._flush_selection_paint(), group="stac-selection-paint", exclusive=False)

    async def _flush_selection_paint(self):
        revision = self._selection_paint_revision
        try:
            await self._render_selection_paint(revision)
        finally:
            self._selection_paint_running = False
            if self.is_mounted and revision != self._selection_paint_revision:
                self._start_selection_paint()

    async def _render_selection_paint(self, revision):
        if not self.display or not self.query_one("#stac-map").display:
            return
        scene = getattr(self, "_map_scene", None)
        if (self.map_mode == "2D" and scene is not None and not self.map_fit
                and self._map_scene_key == self._scene_key(scene.size)
                and self._map_scene_generation == getattr(self, "_map_render_generation", 0)
                and "projection" in scene.info):
            from ..stac_tiles import paint_footprints
            geometry = self._selection_geometry()
            painted = await asyncio.to_thread(paint_footprints, scene, geometry)
            if (not self.is_mounted or revision != self._selection_paint_revision
                    or self._map_scene is not scene
                    or self._map_scene_generation != getattr(self, "_map_render_generation", 0)):
                return
            self._map_base_image = painted
            self._paint_aoi()
            self.query_one("#stac-status", Static).update(
                f"STAC footprints: {len(geometry['features'])} · 2D · {self.map_percent}%")
        elif self.map_mode == "2D" and getattr(self, "_map_render_running", False):
            # The pending camera/layer job paints the latest selection on completion.
            return
        else:
            self._refresh_map_view()

    def _refresh_map_view(self, *, navigation=False):
        self._map_needs_refresh = True
        if getattr(self,"_map_paused",False) or not self.display or not self.query_one("#stac-map").display:
            return
        self._map_preview_requested = navigation and self.map_mode == "3D"
        self._map_render_generation = getattr(self,"_map_render_generation",0)+1
        quality = getattr(self,"_map_quality_timer",None)
        if quality is not None:
            quality.stop()
            self._map_quality_timer = None
        if self._map_preview_requested:
            from ..shared.map_frame import SETTLE_SECONDS
            self._map_quality_timer = self.set_timer(SETTLE_SECONDS, self._finish_map_navigation)
        timer = getattr(self,"_map_render_timer",None)
        if timer is not None:
            if navigation:
                return  # throttle, rather than endlessly postponing a moving preview
            timer.stop()
        self._map_render_timer=self.set_timer(.035 if navigation else .08,self._start_latest_map)

    def _finish_map_navigation(self):
        self._map_quality_timer = None
        if not getattr(self,"_map_paused",False):
            self._refresh_map_view()

    def pause_map_rendering(self):
        self._map_paused = True
        self._map_render_generation = getattr(self,"_map_render_generation",0)+1
        for name in ("_map_render_timer","_map_quality_timer","_wheel_timer"):
            timer=getattr(self,name,None)
            if timer is not None:
                timer.stop()
                setattr(self,name,None)
        self._map_preview_requested = False
        self._map_needs_refresh = True

    def resume_map_rendering(self):
        self._map_paused = False
        if getattr(self,"_map_needs_refresh",False) and self.query_one("#stac-map").display:
            self._refresh_map_view()

    def _start_latest_map(self):
        self._map_render_timer = None
        if (getattr(self,"_map_render_running",False) or getattr(self,"_map_paused",False)
                or not self.is_mounted or not self.display):
            return
        if getattr(self,"_map_started_generation",-1) == self._map_render_generation:
            return
        self._map_started_generation = self._map_render_generation
        self._map_render_running=True
        self.run_worker(self._render_latest_map(), group="stac-map", exclusive=False)

    async def _render_latest_map(self):
        generation=self._map_render_generation
        preview=getattr(self,"_map_preview_requested",False)
        try:
            await self._render_map(generation, preview=preview)
        finally:
            self._map_render_running=False
            if (self.is_mounted and self.display and not getattr(self,"_map_paused",False)
                    and generation != self._map_render_generation):
                self._start_latest_map()

    async def _render_map(self,generation=None, *, preview=False):
        widget = self.query_one("#stac-map-image")
        if not hasattr(widget,"image"):
            return
        status = self.query_one("#stac-status", Static)
        status.update("Loading map · local cache first…")
        try:
            from ..stac_map import footprints, render
            frame = self.query_one("#stac-map-frame")
            w, h = frame.content_size.width, frame.content_size.height
            if w < 4 or h < 3:
                return
            ratio = 0.5
            try:
                import fcntl, termios, struct
                rows, cols, pxw, pxh = struct.unpack("HHHH", fcntl.ioctl(sys.stdout.fileno(), termios.TIOCGWINSZ, b"\x00"*8))
                if rows and cols and pxw and pxh:
                    ratio = (pxw/cols)/(pxh/rows)
            except (OSError, ValueError, ImportError):
                pass
            scale = min(16, 1200/max(1,w*ratio), 900/h)
            size = (max(1,round(w*ratio*scale)), max(1,round(h*scale)))
            # Keep the existing graphical compass and zoom slider untouched;
            # place the left action rail below their actual rendered height.
            from .nav_graphic import HEIGHT, OFFSET
            nav_rows = math.ceil((HEIGHT + OFFSET[1]) * h / max(1, size[1]))
            self.query_one(StacMapMenus).styles.offset = (0, max(0, min(nav_rows, h - 12)))
            geometry = self._selection_geometry()
            doc_identity = (id(self.document), id(self.map_doc))
            layers = [layer for layer in self._preview_layers if layer.get("visible", True)]
            scene = None
            if self.map_mode == "2D":
                from ..stac_tiles import render_background, paint_footprints
                from ..stac_map import coordinates
                from ..stac_preview_layer import warp_2d, compose_layers
                key = self._scene_key(size)
                base = getattr(self, "_tile_base", None)
                if self.map_fit or base is None or getattr(self, "_tile_base_key", None) != key:
                    base = await asyncio.to_thread(render_background, geometry, self.map_zoom,
                        self.map_bearing, list(self.map_center), size, self.map_fit,
                        self.map_percent / 100, coordinates(geometry))
                    self._tile_base = base
                    self._tile_base_key = None
                    self._warped_layers = {}
                if "projection" in base.info:
                    warped = getattr(self, "_warped_layers", {})
                    overlays = []
                    for layer in layers:
                        lid = layer["id"]
                        if lid not in warped:
                            warped[lid] = await asyncio.to_thread(warp_2d, base, layer,
                                base.info["camera_center"], base.info["camera_zoom"],
                                self.map_bearing, self.map_percent / 100)
                        overlays.append((warped[lid], layer.get("opacity", .8)))
                    self._warped_layers = {l["id"]: warped[l["id"]] for l in self._preview_layers if l["id"] in warped}
                    scene = await asyncio.to_thread(compose_layers, base, overlays,
                        self._basemap_position, self._basemap_opacity)
                    geometry = self._selection_geometry()
                    image = paint_footprints(scene, geometry)
                else:
                    image = base
            else:
                texture = []
                from ..stac_preview_layer import terrain_texture
                for layer in layers:
                    if "_texture" not in layer:
                        layer["_texture"] = await asyncio.to_thread(terrain_texture, layer)
                    texture.append({**layer["_texture"], "id": layer["id"], "opacity": layer.get("opacity", .8)})
                image = await asyncio.to_thread(render, geometry, self.map_mode, self.map_zoom,
                    self.map_bearing, list(self.map_center), size, self.map_fit,
                    self.map_percent / 100, self.map_pitch, self.map_height, [], texture,
                    self._basemap_position, self._basemap_opacity, preview=preview)
            if getattr(self,"_map_paused",False) or not self.display:
                return
            stale = generation is not None and generation != self._map_render_generation
            if stale:
                if (not preview or self.map_mode != "3D" or not getattr(self,"_map_preview_requested",False)
                        or doc_identity != (id(self.document), id(self.map_doc))
                        or generation <= getattr(self,"_map_painted_generation",-1)
                        or not image.info.get("terrain_camera")):
                    return
            if generation is not None:
                self._map_painted_generation = generation
            aspect = image.width / max(1,image.height)
            fit_w = min(w,max(1,int(h*aspect/ratio)))
            fit_h = min(h,max(1,round(fit_w*ratio/aspect)))
            # The map image always occupies the same viewport.  Re-fitting
            # geographic bounds changes the camera, never the pane geometry.
            widget.styles.width = w
            widget.styles.height = h
            if not stale and image.info.get("camera_center") is not None:
                self.map_center = image.info["camera_center"]
                self.map_zoom = image.info["camera_zoom"]
                if self.map_mode == "3D" and "camera_percent" in image.info:
                    self.map_percent = max(1, min(100, round(image.info["camera_percent"])))
                    self.query_one("#stac-zoom-label", StacZoomSlider).sync(self.map_percent)
                self.map_fit = False
            self._map_scene = scene
            if scene is not None:
                self._map_scene_key = self._scene_key(size)
                self._map_scene_generation = getattr(self, "_map_render_generation", 0)
                self._tile_base_key = self._scene_key(size)
            self._map_base_image = image
            self.aoi_grid = image.info.get("aoi_grid")
            self._paint_aoi()
            self._update_map_render_status(status, image, len(geometry["features"]))
            camera = image.info.get("terrain_camera")
            if not stale and not preview:
                self._map_needs_refresh = False
            if camera and not preview and not stale and not camera["settled"]:
                self.run_worker(self._refine_3d_map(generation, camera, len(geometry["features"])),
                                group="stac-terrain-refine", exclusive=True, exit_on_error=False)
        except Exception as exc:
            if generation is None or generation == self._map_render_generation:
                status.update("Map unavailable: " + type(exc).__name__ + ": " + str(exc)[:160])



    def _update_map_render_status(self, status, image, count):
        camera = image.info.get("terrain_camera")
        if image.info.get("render_error"):
            status.update("Footprint fallback: " + image.info["render_error"])
        elif camera:
            if not camera["terrain"]:
                relief = "Globe overview"
            elif camera["dem_error"]:
                relief = "DEM incomplete"
            elif not camera["ready"]:
                relief = "Loading DEM"
            else:
                relief = "Measured terrain"
                if camera["elevation"] is not None:
                    relief += f" · {camera['elevation']:.0f} m"
            status.update(f"STAC · {count} footprints · 3D · {'preview' if image.info.get('map_preview') else 'full'} · {self.map_percent}% (z{camera['zoom']:.1f}) · {relief}")
        else:
            status.update(f"STAC footprints: {count} · {self.map_mode} · {self.map_percent}%")

    async def _refine_3d_map(self, generation, camera, count):
        from .map import refresh_capture
        def current():
            return (self.is_mounted and self.display and not getattr(self,"_map_paused",False) and self.map_mode == "3D"
                    and self.query_one("#stac-map").display
                    and generation == getattr(self, "_map_render_generation", None))
        for delay in (.25, .6, 1.3, 2.5, 4., 6.):
            if camera["settled"] or not current():
                return
            await asyncio.sleep(delay)
            if not current():
                return
            try:
                newer = await asyncio.to_thread(refresh_capture, camera["frame_id"])
            except Exception:
                return
            if newer is None or not current():
                return
            camera = newer.info["terrain_camera"]
            self._map_base_image = newer
            self._paint_aoi()
            self._update_map_render_status(self.query_one("#stac-status", Static), newer, count)
