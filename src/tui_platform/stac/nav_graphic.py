"""Compact transparent map navigation painted onto the actual map image.

The navigational hitboxes are defined in the same pixel coordinates as the
drawn controls. No extra Textual image widget, browser, or background panel.
"""
from __future__ import annotations

from PIL import Image, ImageDraw, ImageFont
from functools import lru_cache

WIDTH, HEIGHT = 112, 214
OFFSET = (12, 12)
CENTER = (56, 49)
SLIDER_TOP, SLIDER_BOTTOM = 160, 191
ZOOM_X = 56


def _font(size):
    for path in ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
                 "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf"):
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            pass
    return ImageFont.load_default()


@lru_cache(maxsize=32)
def artwork(percent: int, step: float = 5) -> Image.Image:
    """Render the approved compass, split zoom button and slim zoom slider."""
    image = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    cx, cy = CENTER
    draw.text((cx, 4), "N", fill="#123d49", font=_font(14),
              anchor="mt", stroke_width=1, stroke_fill="#dff9f6")
    draw.ellipse((cx-29,cy-29,cx+29,cy+29), fill=(19,34,44,243),
                 outline=(174,207,218,240), width=2)
    draw.ellipse((cx-10,cy-10,cx+10,cy+10),fill="#2c414b",
                 outline="#658692",width=1)
    for points in [
        [(cx-5,cy-14),(cx,cy-22),(cx+5,cy-14)],
        [(cx-5,cy+14),(cx,cy+22),(cx+5,cy+14)],
        [(cx-14,cy-5),(cx-22,cy),(cx-14,cy+5)],
        [(cx+14,cy-5),(cx+22,cy),(cx+14,cy+5)],
    ]:
        draw.line(points,fill="#f3fbff",width=2,joint="curve")
    draw.ellipse((cx-3,cy-3,cx+3,cy+3),outline="#5eead4",width=2)

    # A single compact pill avoids terminal-cell borders and clipped glyphs.
    draw.rounded_rectangle((36,91,76,151),radius=10,fill=(19,34,44,245),
                           outline=(173,205,217,235),width=2)
    draw.line((38,121,74,121),fill="#617681",width=2)
    draw.line((47,106,65,106),fill="#eaf7f9",width=3)
    draw.line((56,97,56,115),fill="#eaf7f9",width=3)
    draw.line((47,137,65,137),fill="#eaf7f9",width=3)

    draw.line((ZOOM_X,SLIDER_TOP,ZOOM_X,SLIDER_BOTTOM),
              fill="#173440",width=5)
    y = round(SLIDER_BOTTOM - max(1,min(100,percent)) *
              (SLIDER_BOTTOM-SLIDER_TOP) / 100)
    draw.line((ZOOM_X,y,ZOOM_X,SLIDER_BOTTOM),fill="#2dbbb8",width=4)
    draw.ellipse((ZOOM_X-7,y-7,ZOOM_X+7,y+7),
                 fill="#153440",outline="#dff6f7",width=2)
    draw.ellipse((ZOOM_X-4,y-4,ZOOM_X+4,y+4),fill="#5eead4")
    draw.text((cx,204),f"{percent}%",font=_font(11),anchor="mm",
              fill="#123d49",stroke_width=1,stroke_fill="#e4f8fa")
    return image


def compose(image: Image.Image, percent: int, step: float = 5) -> Image.Image:
    """Draw controls in map pixels; keep the geographic image metadata."""
    art = artwork(percent, step)
    if image.width < WIDTH+OFFSET[0] or image.height < HEIGHT+OFFSET[1]:
        return image
    result = Image.new("RGB", image.size)
    result.paste(image)
    result.paste(art, OFFSET, art.getchannel("A"))
    result.info = image.info.copy()
    return result


def hit_test(x: float, y: float):
    """Return one navigation action, or None for transparent map pixels."""
    x-=OFFSET[0]
    y-=OFFSET[1]
    cx,cy=CENTER
    dx,dy=x-cx,y-cy
    radius=(dx*dx+dy*dy)**.5
    if radius <= 29:
        if radius < 10:
            return "fit"
        if abs(dx)>abs(dy):
            return "right" if dx>0 else "left"
        return "down" if dy>0 else "up"
    if 36 <= x <= 76 and 91 <= y <= 151:
        return "plus" if y < 121 else "minus"
    if 42 <= x <= 70 and SLIDER_TOP-6 <= y <= SLIDER_BOTTOM+6:
        return "slider"
    return None


def slider_percent(y: float) -> int:
    local = max(SLIDER_TOP,min(SLIDER_BOTTOM,y-OFFSET[1]))
    return max(1,min(100,round(
        (SLIDER_BOTTOM-local)*100/(SLIDER_BOTTOM-SLIDER_TOP))))
