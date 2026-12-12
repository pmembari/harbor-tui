from urllib.parse import quote
import httpx
from .retry import async_request

class Harbor:
    def __init__(self, url, username, secret):
        self.url = url.rstrip("/")
        self.client = httpx.AsyncClient(base_url=self.url + "/api/v2.0/", auth=(username, secret), timeout=30)

    async def list(self, path):
        rows = []
        page = 1
        while True:
            response = await async_request(self.client, "GET", path, params={"page": page, "page_size": 100})
            response.raise_for_status()
            batch = response.json()
            rows.extend(batch)
            if len(batch) < 100:
                return rows
            page += 1

    async def projects(self):
        return await self.list("projects")

    async def repositories(self, project):
        return await self.list(f"projects/{quote(project, safe='')}/repositories")

    async def artifacts(self, project, repo):
        name = repo.removeprefix(project + "/")
        encoded = quote(quote(name, safe=""), safe="")
        return await self.list(f"projects/{quote(project, safe='')}/repositories/{encoded}/artifacts")

def artifact_kind(item):
    media = " ".join(str(item.get(k) or "") for k in ("artifact_type", "media_type", "manifest_media_type", "type")).lower()
    if "helm" in media or "chart" in media:
        return "Helm"
    if "cwl" in media:
        return "CWL"
    if "container.image" in media or "image.config" in media or item.get("type") == "IMAGE":
        return "Image"
    return "OCI"
