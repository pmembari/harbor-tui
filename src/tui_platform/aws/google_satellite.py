"""Google Map Tiles API satellite imagery; no persistent tile storage."""
import os
import json
from urllib.request import Request, urlopen
from urllib.parse import urlencode
from urllib.error import HTTPError, URLError
from PIL import Image
import io

class GoogleSatellite:
    def __init__(self):
        self.key = os.environ.get("GOOGLE_MAPS_API_KEY", "").strip()
        if not self.key:
            raise ValueError("Set GOOGLE_MAPS_API_KEY to enable Google Satellite")
        self.session = self.request("createSession", body={
            "mapType":"satellite","language":"en-US","region":"US"} )["session"]

    def request(self, path, params=None, body=None, raw=False):
        query = dict(params or {}, key=self.key)
        url = "https://tile.googleapis.com/v1/" + path + "?" + urlencode(query)
        req = Request(url, data=json.dumps(body).encode() if body is not None else None,
                      headers={"Content-Type":"application/json"})
        try:
            with urlopen(req, timeout=15) as response:
                data = response.read(4*1024*1024+1)
        except HTTPError as exc:
            raise ValueError(f"Google Maps API HTTP {exc.code}") from None
        except URLError:
            raise ValueError("Google Maps API connection failed") from None
        if len(data)>4*1024*1024:
            raise ValueError("Google Maps response too large")
        return data if raw else json.loads(data)

    def tile(self,z,x,y):
        data=self.request(f"2dtiles/{z}/{x}/{y}",{"session":self.session},raw=True)
        with Image.open(io.BytesIO(data)) as im:
            return im.convert("RGB").resize((256,256))

    def attribution(self,z,bounds):
        west,south,east,north=bounds
        result=self.request("viewport",dict(session=self.session,zoom=z,
                            north=north,south=south,east=east,west=west))
        return result.get("copyright","")
