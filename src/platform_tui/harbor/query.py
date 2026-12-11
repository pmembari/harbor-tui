"""Read-only inventory queries over Harbor metadata."""
from fnmatch import fnmatchcase
from .client import artifact_kind

def query(api, scope, project="*", path="*", kind="Any", severity="Any", limit=100, budget=100):
    from .cli import segment, repository_path
    if not 1 <= limit <= 10000 or not 1 <= budget <= 1000:
        raise ValueError("Invalid query limit or request budget")
    if scope not in ("projects","repositories","artifacts","tags"):
        raise ValueError("Invalid scope")
    if scope in ("projects","repositories") and (kind != "Any" or severity != "Any"):
        raise ValueError("Artifact filters require artifacts or tags scope")
    rows = []
    calls = 0
    truncated = False
    def listing(route):
        nonlocal calls
        page = 1
        while True:
            if calls >= budget:
                raise StopIteration
            calls += 1
            batch = api.request("GET", route, params={"page":page,"page_size":100})
            if not isinstance(batch,list):
                raise ValueError("Unexpected inventory response")
            yield from batch
            if len(batch)<100:
                return
            page += 1
    # Use a private exception rather than StopIteration inside generators.
    class BudgetReached(Exception):
        pass
    def pages(route, extra=None):
        nonlocal calls
        page = 1
        while True:
            if calls >= budget:
                raise BudgetReached
            calls += 1
            batch = api.request("GET",route,params={"page":page,"page_size":100, **(extra or {})})
            if not isinstance(batch,list):
                raise ValueError("Unexpected inventory response")
            yield from batch
            if len(batch)<100:
                break
            page += 1
    def add(row):
        if len(rows)>=limit:
            raise BudgetReached
        rows.append(row)
    try:
        for p in pages("projects"):
            name=p["name"]
            if not fnmatchcase(name,project):
                continue
            if scope=="projects":
                add({"path":name,"metadata":p})
                continue
            for repo in pages("projects/"+segment(name)+"/repositories"):
                full=repo["name"]
                if not fnmatchcase(full.removeprefix(name+"/"),path):
                    continue
                if scope=="repositories":
                    add({"path":full,"metadata":repo})
                    continue
                for a in pages(repository_path(name,full)+"/artifacts", {"with_tag":"true","with_label":"true","with_scan_overview":"true"}):
                    typ=artifact_kind(a)
                    if kind!="Any" and typ.casefold()!=kind.casefold():
                        continue
                    scans=a.get("scan_overview") or {}
                    levels={str(v.get("severity","")).casefold() for v in scans.values() if isinstance(v,dict)}
                    if severity=="Unknown" and not levels:
                        pass
                    elif severity!="Any" and severity.casefold() not in levels:
                        continue
                    ref=full+"@"+a.get("digest","")
                    if scope=="artifacts":
                        add({"path":ref,"type":typ,"metadata":a})
                    else:
                        for tag in a.get("tags") or []:
                            add({"path":full+":"+tag["name"],"type":typ,"metadata":tag})
    except BudgetReached:
        truncated=True
    return {"items":rows,"requests":calls,"truncated":truncated}

def path_tree(result):
    root={}
    for row in result["items"]:
        current=root
        for part in row["path"].split("/"):
            current=current.setdefault(part,{})
    return {"tree":root,"requests":result["requests"],"truncated":result["truncated"]}
