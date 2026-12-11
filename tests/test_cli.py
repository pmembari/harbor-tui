"""CLI contract tests: offline, no registry credentials or external clients needed."""
import json

import httpx
import pytest

from harbor_tui import cli


def test_nested_repository_encoding():
    assert cli.repository_path("demo", "demo/app-packages/example") == (
        "projects/demo/repositories/app-packages%252Fexample"
    )


def test_dry_run_never_contacts_registry(monkeypatch, capsys):
    def fail(*args, **kwargs):
        pytest.fail("Dry run tried to resolve credentials or contact Harbor")
    monkeypatch.setattr(cli, "resolve_auth", fail)
    monkeypatch.setattr(cli, "HarborAPI", fail)
    assert cli.main([
        "--registry", "registry.example.org", "--output", "json", "--dry-run",
        "project", "create", "engineering",
    ]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["dry_run"] is True
    assert data["plan"]["payload"]["metadata"]["public"] == "false"


def test_public_project_requires_explicit_opt_in(capsys):
    assert cli.main([
        "--registry", "registry.example.org", "--dry-run",
        "project", "create", "engineering", "--public",
    ]) == 0
    assert '"public": "true"' in capsys.readouterr().out


def test_write_without_yes_does_not_authenticate(monkeypatch, capsys):
    monkeypatch.setattr(cli, "resolve_auth", lambda *_: pytest.fail("Unexpected auth"))
    assert cli.main([
        "--registry", "registry.example.org",
        "artifact", "delete", "demo", "demo/repo", "sha256:" + "a" * 64
    ]) == 1
    assert "--yes" in capsys.readouterr().err


def test_tag_create_dry_run_is_encoded(capsys):
    assert cli.main([
        "--registry", "registry.example.org", "--output", "json", "--dry-run",
        "tag", "create", "demo", "nested/repo", "sha256:" + "a" * 64, "stable"
    ]) == 0
    plan = json.loads(capsys.readouterr().out)["plan"]
    assert plan["method"] == "POST"
    assert "nested%252Frepo/artifacts/sha256%3A" in plan["path"]
    assert plan["payload"] == {"name": "stable"}


def test_project_create_http_payload(monkeypatch):
    captured = []
    real_client = httpx.Client
    def handler(request):
        captured.append(request)
        return httpx.Response(201, json={"project_id": 8})
    monkeypatch.setattr(cli.httpx, "Client", lambda **kwargs: real_client(transport=httpx.MockTransport(handler), **kwargs))
    monkeypatch.setattr(cli, "resolve_auth", lambda *_: ("robot", "not-a-real-secret"))
    _, args = cli.parse(["--registry", "registry.example.org", "--yes", "project", "create", "engineering"])
    response = cli.run(args, "https://registry.example.org")
    assert response["project_id"] == 8
    assert captured[0].method == "POST"
    assert captured[0].url.path == "/api/v2.0/projects"
    assert json.loads(captured[0].content)["metadata"]["public"] == "false"


def test_tag_list_uses_api(monkeypatch):
    captured = []
    real_client = httpx.Client
    def handler(request):
        captured.append(str(request.url))
        return httpx.Response(200, json=[{"name": "v1"}])
    monkeypatch.setattr(cli.httpx, "Client", lambda **kwargs: real_client(transport=httpx.MockTransport(handler), **kwargs))
    monkeypatch.setattr(cli, "resolve_auth", lambda *_: ("robot", "secret"))
    _, args = cli.parse(["--registry", "registry.example.org", "tag", "list", "demo", "nested/repo", "v1"])
    assert cli.run(args, "https://registry.example.org") == [{"name": "v1"}]
    assert "nested%252Frepo" in captured[0]


def test_tui_mode_passes_arguments(monkeypatch):
    from harbor_tui import app
    received = []
    monkeypatch.setattr(app, "main", lambda argv=None: received.extend(argv) or 0)
    assert cli.main(["--registry", "registry.example.org", "--download-dir", "./downloads"]) == 0
    assert received[:2] == ["--registry", "https://registry.example.org"]
    assert "--download-dir" in received


def test_bad_registry_rejected():
    with pytest.raises(SystemExit):
        cli.main(["--registry", "http://registry.example.org", "project", "list"])


def test_copy_dry_run_no_registry(monkeypatch, capsys):
    monkeypatch.setattr(cli, "resolve_auth", lambda *_: pytest.fail("No network credentials in a dry-run"))
    code = cli.main([
        "--registry", "registry.example.org", "--output", "json", "--dry-run",
        "artifact", "copy", "production", "worker", "--from", "staging/worker:2.4.0"
    ])
    assert code == 0
    plan = json.loads(capsys.readouterr().out)["plan"]
    assert plan["method"] == "POST"
    assert plan["params"] == {"from": "staging/worker:2.4.0"}


def test_helm_push_uses_chart_namespace(tmp_path, monkeypatch):
    archive = tmp_path / "worker-0.8.0.tgz"
    archive.write_bytes(b"fixture")
    _, args = cli.parse([
        "--registry", "registry.example.org", "--yes", "chart", "push",
        "platform", str(archive), "--namespace", "charts"
    ])
    monkeypatch.setattr(cli, "require_client", lambda kind: "/usr/bin/helm")
    commands = []
    monkeypatch.setattr(cli, "execute_client", lambda command: commands.append(command) or {"ok": True})
    assert cli.run(args, "https://registry.example.org") == {"ok": True}
    assert commands == [[
        "/usr/bin/helm", "push", str(archive), "oci://registry.example.org/platform/charts"
    ]]


def test_artifact_delete_is_different_from_tag_delete(capsys):
    digest = "sha256:" + "a" * 64
    for group in ("artifact", "tag"):
        arguments = [
            "--registry", "registry.example.org", "--output", "json", "--dry-run",
            group, "delete", "demo", "worker", digest,
        ]
        if group == "tag":
            arguments.append("stable")
        assert cli.main(arguments) == 0
        plan = json.loads(capsys.readouterr().out)["plan"]
        assert plan["method"] == "DELETE"
        assert plan["path"].endswith("/tags/stable") == (group == "tag")
