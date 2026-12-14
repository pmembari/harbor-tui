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

def platform_button(name, active=False):
    from PIL import ImageFont
    labels = {"harbor":"Harbor","aws":"S3 Storage","stac":"STAC","code":"Code"}
    im = Image.new("RGB",(360,96),"#171d25")
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((3,3,356,92),radius=12,fill="#10434a" if active else "#202e37",outline="#5eead4" if active else "#526e7c",width=5 if active else 3)
    if name == "stac":
        icon = toolbar_icon("stac")
        im.paste(icon.resize((65,65)),(18,15))
    elif name == "code":
        d.line([(37,29),(19,48),(37,67)],fill="#a5f3fc",width=6,joint="curve")
        d.line([(66,29),(84,48),(66,67)],fill="#a5f3fc",width=6,joint="curve")
        d.line((58,21,45,75),fill="#38bdf8",width=6)
    elif name == "harbor":
        d.ellipse((42,16,56,30),outline="#a5f3fc",width=4)
        d.line((49,30,49,72),fill="#a5f3fc",width=5)
        d.line((32,42,66,42),fill="#a5f3fc",width=4)
        d.arc((20,30,78,78),0,180,fill="#a5f3fc",width=5)
    else:
        d.ellipse((20,24,78,48),fill="#164e63",outline="#a5f3fc",width=4)
        d.line([(20,36),(29,73),(69,73),(78,36)],fill="#a5f3fc",width=4)
        d.arc((29,62,69,82),0,180,fill="#a5f3fc",width=4)
    try:
        font=ImageFont.truetype("DejaVuSans-Bold.ttf",32)
    except OSError:
        font=ImageFont.load_default()
    d.text((98,48),labels[name],font=font,fill="#f1f5f9",anchor="lm")
    return im
