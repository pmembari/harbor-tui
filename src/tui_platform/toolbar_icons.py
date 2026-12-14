"""Small original raster icons for native terminal graphics."""
from PIL import Image, ImageDraw

def toolbar_icon(name):
    im = Image.new("RGB", (96,96), "#263238")
    d = ImageDraw.Draw(im)
    c = "#a5f3fc"
    b = "#38bdf8"
    if name == "view":
        d.ellipse((18,18,78,78),outline=c,width=6)
        d.ellipse((35,18,61,78),outline=b,width=4)
        d.line((19,48,77,48),fill=c,width=4)
    elif name == "aoi":
        p=[(48,13),(81,38),(69,77),(27,77),(15,38),(48,13)]
        d.line(p,fill=c,width=6,joint="curve")
        for x,y in p[:-1]:
            d.ellipse((x-5,y-5,x+5,y+5),fill=b)
    elif name == "items":
        for y in (58,43,28):
            d.line([(14,y),(48,y-15),(82,y),(48,y+15),(14,y)],fill=c if y==28 else b,width=5,joint="curve")
    elif name == "tools":
        d.line((23,75,68,30),fill=c,width=13)
        d.arc((48,10,84,46),20,300,fill=c,width=9)
        d.ellipse((15,67,31,83),outline=b,width=4)
    elif name == "stac":
        d.polygon([(38,26),(70,58),(58,70),(26,38)],fill=c)
        d.polygon([(12,17),(25,4),(43,22),(30,35)],fill=b)
        d.polygon([(61,66),(74,53),(92,71),(79,84)],fill=b)
        d.arc((8,38,58,88),90,180,fill=c,width=5)
        d.arc((17,38,58,79),90,180,fill=b,width=4)
    return im
