"""Server-reported RBAC preflight; Harbor remains the enforcement authority."""
RULES = {
    "project create": ("project","create"),
    "project delete": ("project","delete"),
    "repo delete": ("repository","delete"),
    "artifact delete": ("artifact","delete"),
    "artifact scan": ("scan","create"),
    "artifact copy": ("artifact","create"),
    "artifact push": ("repository","push"),
    "image push": ("repository","push"),
    "chart push": ("repository","push"),
    "tag create": ("tag","create"),
    "tag delete": ("tag","delete"),
    "artifact pull": ("repository","pull"),
}
def grants(api, project=None):
    from .cli import segment
    scope = "/"
    if project:
        data = api.request("GET", "projects/"+segment(project), headers={"X-Is-Resource-Name":"true"})
        scope = "/project/"+str(int(data["project_id"]))
    rows = api.request("GET","users/current/permissions",params={"scope":scope,"relative":"true"})
    if not isinstance(rows,list):
        raise ValueError("Permission response unavailable")
    return {(str(x.get("resource","")).strip("/"),str(x.get("action",""))) for x in rows if isinstance(x,dict)}

def check(api, operation, project=None):
    rule = RULES.get(operation)
    if not rule:
        return
    if operation != "project create" and not project:
        raise ValueError("Select a project to verify permissions")
    permissions = grants(api,project)
    if rule not in permissions:
        raise ValueError("Operation disabled: required Harbor permission "+"/".join(rule)+" not verified")
    if operation.endswith(" push") and ("repository","pull") not in permissions:
        raise ValueError("Operation disabled: repository pull permission not verified")
    if operation == "artifact copy":
        raise ValueError("Copy disabled until source permissions can be verified")
