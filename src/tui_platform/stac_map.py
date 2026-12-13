"""Optional footprint map using the existing GeoKit browser runtime."""
import math
from .aws import maplibre_view


def footprints(doc):
    features = doc.get("features", [doc])
    result = []
    for item in features[:150]:
        geometry = item.get("geometry")
        if geometry:
            result.append({"type": "Feature", "geometry": geometry, "properties": {}})
            continue
        boxes = item.get("extent", {}).get("spatial", {}).get("bbox", [])
        if item.get("bbox"):
            boxes = [item["bbox"]]
        for box in boxes:
            if len(box) not in (4, 6):
                continue
            a,b,c,d = box[0],box[1],box[len(box)//2],box[len(box)//2+1]
            if not all(isinstance(v,(int,float)) and math.isfinite(v) for v in (a,b,c,d)):
                continue
            for west,east in ([(a,c)] if a<=c else [(a,180),(-180,c)]):
                result.append({"type":"Feature","properties":{},"geometry":{"type":"Polygon","coordinates":[[[west,b],[east,b],[east,d],[west,d],[west,b]]]}})
    return {"type":"FeatureCollection","features":result}


def render(data, mode, zoom, bearing, center, size, fit=False):
    return maplibre_view._executor.submit(_render,data,mode,zoom,bearing,center,size,fit).result()


def _render(data, mode, zoom, bearing, center, size, fit=False):
    # A separate page avoids modifying the S3 raster camera or layers.
    maplibre_view.ensure_runtime()
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--enable-webgl","--ignore-gpu-blocklist"])
        try:
            page = browser.new_page(viewport={"width":size[0],"height":size[1]})
            page.set_content('<style>body{margin:0}#map{width:100vw;height:100vh}</style><div id="map"></div>')
            page.add_script_tag(url="https://unpkg.com/maplibre-gl@5.16.0/dist/maplibre-gl.js")
            page.evaluate("""a => {
              window.map = new maplibregl.Map({container:'map',center:a.center,zoom:a.zoom,bearing:a.bearing,pitch:a.mode==='3D'?55:0,style:{version:8,sources:{sat:{type:'raster',tiles:['https://tiles.maps.eox.at/wmts/1.0.0/s2cloudless-2020_3857/default/g/{z}/{y}/{x}.jpg'],tileSize:256,maxzoom:14,attribution:'EOX Sentinel-2 cloudless'},foot:{type:'geojson',data:a.data}},layers:[{id:'sat',type:'raster',source:'sat'},{id:'fill',type:'fill',source:'foot',filter:['==','$type','Polygon'],paint:{'fill-color':'#00d9ff','fill-opacity':0.25}},{id:'line',type:'line',source:'foot',filter:['in','$type','Polygon','LineString'],paint:{'line-color':'#00d9ff','line-width':2}},{id:'point',type:'circle',source:'foot',filter:['==','$type','Point'],paint:{'circle-color':'#ffce54','circle-radius':5}}]}});
              map.on('load',()=>{
                if(a.mode==='3D')map.setProjection({type:'globe'});
                if(a.fit && a.data.features.length){
                  const bounds=new maplibregl.LngLatBounds();
                  function walk(c){if(!Array.isArray(c))return;if(typeof c[0]==='number'&&typeof c[1]==='number')bounds.extend([c[0],c[1]]);else c.forEach(walk);}
                  a.data.features.forEach(f=>walk(f.geometry.coordinates));
                  if(!bounds.isEmpty())map.fitBounds(bounds,{padding:24,maxZoom:17,duration:0});
                }
                window.stacReady=true;
              });
            }""",{"data":data,"mode":mode,"zoom":zoom,"bearing":bearing,"center":center,"fit":fit})
            page.wait_for_function("window.stacReady && map.loaded()",timeout=45000)
            from PIL import Image
            from io import BytesIO
            return Image.open(BytesIO(page.screenshot())).convert("RGB")
        finally:
            browser.close()
