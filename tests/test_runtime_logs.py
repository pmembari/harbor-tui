"""Real runtime streams, not sanitized UI events, power Information > Logs."""
import io
import logging
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from tui_platform import runtime_logs
from tui_platform.information_panel import InformationPanel


def test_runtime_streams_capture_printable_output_and_redact_secrets():
    stdout, stderr = io.StringIO(), io.StringIO()
    with patch.object(runtime_logs.sys, "stdout", stdout), patch.object(runtime_logs.sys, "stderr", stderr):
        try:
            runtime_logs.install()
            print("workflow complete")
            print("password=topsecret", file=runtime_logs.sys.stderr)
            print(chr(27) + "[2J", end="")
            logging.getLogger("tui-test").warning("GNOME dock failed")
            items = runtime_logs.snapshot()
            assert any(e["source"] == "stdout" and "workflow complete" in e["message"] for e in items)
            assert any(e["source"] == "stderr" and "password=[REDACTED]" in e["message"] for e in items)
            assert all("topsecret" not in e["message"] for e in items)
            assert any(e["source"] == "logging:tui-test" and "GNOME dock failed" in e["message"] for e in items)
            assert not any("[2J" in e["message"] for e in items)
        finally:
            runtime_logs.uninstall()


def test_information_logs_come_from_runtime_capture():
    panel = InformationPanel(SimpleNamespace(activity=[{"action": "button"}],
        _diagnostic_snapshot=lambda: {}, _diagnostic_events=[]))
    with patch.object(runtime_logs, "snapshot", return_value=[
        {"time": "2026-12-14T16:00:00+00:00", "source": "stderr", "message": "dock unavailable"}]):
        report = panel.report()
    assert report["logs"][0]["source"] == "stderr"
    assert report["logs"][0]["message"] == "dock unavailable"
    assert all(e.get("action") != "button" for e in report["logs"])


def test_runtime_capture_is_bounded():
    for i in range(520):
        runtime_logs.record("stderr", "line " + str(i))
    assert len(runtime_logs.snapshot()) <= 500


def test_shared_log_sources_levels_clipboard_export_and_clear():
    runtime_logs.clear()
    runtime_logs.record("harbor", "Registry connected", level="INFO")
    runtime_logs.record("s3", "Bucket read failed", level="ERROR")
    runtime_logs.record("stac", "Search completed", level="INFO")
    runtime_logs.record("stderr:code-server", "Editor timeout", level="WARNING")
    assert len(runtime_logs.snapshot()) == 4
    assert len(runtime_logs.snapshot(source="STAC")) == 1
    assert runtime_logs.snapshot(source="S3", level="ERROR")[0]["message"] == "Bucket read failed"
    assert runtime_logs.snapshot(source="Code Space")[0]["level"] == "WARNING"
    report = runtime_logs.format_logs(runtime_logs.snapshot())
    assert "[Harbor]" in report and "[STAC]" in report
    assert "Bucket read failed" in report
    runtime_logs.clear()
    assert runtime_logs.snapshot() == []


def test_runtime_logs_redact_endpoint_urls_and_sensitive_values():
    runtime_logs.clear()
    runtime_logs.record("stderr:code-server", (
        "https://user:password@example.org?token=hidden "
        "authorization: Bearer abc123 "
        "aws_secret_access_key=private-key "
        "session_token=temporary-key "
        "password=hunter2"
    ))
    exported = runtime_logs.format_logs(runtime_logs.snapshot())
    assert "[URL REDACTED]" in exported
    assert "abc123" not in exported
    assert "private-key" not in exported
    assert "temporary-key" not in exported
    assert "hunter2" not in exported
    assert "password=[REDACTED]" in exported
    runtime_logs.clear()


def test_shared_information_panel_exposes_consistent_log_controls():
    source = (Path(__file__).parents[1] / "src/tui_platform/shared/information_panel.py").read_text()
    for control in ("information-log-source", "information-log-level",
                    "information-log-autoscroll", "information-clear"):
        assert control in source
    assert 'runtime_logs.format_logs(self._filtered_logs())' in source
    assert "from ..clipboard import copy_text" in source
    workspace = (Path(__file__).parents[1] / "src/tui_platform/workspace.py").read_text()
    assert 'yield Button("Logs", id="workspace-logs")' in workspace
    assert 'Binding("ctrl+alt+l", "show_logs", "Logs")' in workspace
    assert 'Binding("ctrl+alt+shift+l", "copy_logs", "Copy logs")' in workspace


def test_fragmented_textual_print_and_subprocess_streams():
    import asyncio
    runtime_logs.clear()
    runtime_logs.capture_print("stdout", "workflow ")
    runtime_logs.capture_print("stdout", "finished\n")
    runtime_logs.capture_print("stderr", 'password="two ')
    runtime_logs.capture_print("stderr", 'words"\n')
    async def child():
        import sys
        proc = await asyncio.create_subprocess_exec(
            sys.executable, "-c", "import sys; print('native out'); print('native error', file=sys.stderr)",
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        await asyncio.gather(
            runtime_logs.capture_pipe(proc.stdout, "stdout:vscode-native:Code"),
            runtime_logs.capture_pipe(proc.stderr, "stderr:vscode-native:Code"))
        assert await proc.wait() == 0
    asyncio.run(child())
    assert runtime_logs.snapshot(source="Stdout")[0]["message"] == "workflow finished"
    assert runtime_logs.snapshot(source="Stderr")[0]["message"] == "password=[REDACTED]"
    native = runtime_logs.format_logs(runtime_logs.snapshot(source="Microsoft VS Code"))
    assert "native out" in native and "native error" in native
    assert "stdout:vscode-native:Code" in native and "stderr:vscode-native:Code" in native
    assert "two words" not in runtime_logs.format_logs(runtime_logs.snapshot())
    runtime_logs.clear()


def test_workspace_captures_textual_print_events_not_button_history():
    import asyncio
    import sys
    from tui_platform.workspace import PlatformWorkspace

    async def scenario():
        runtime_logs.clear()
        app = PlatformWorkspace()
        async with app.run_test(size=(120, 40)) as pilot:
            print("actual workspace stdout")
            print("actual workspace stderr", file=sys.stderr)
            app.log_event("button", "clicked")
            await pilot.pause()
            logs = runtime_logs.snapshot()
            assert any(item["source"] == "stdout" and item["message"] == "actual workspace stdout" for item in logs)
            assert any(item["source"] == "stderr" and item["message"] == "actual workspace stderr" for item in logs)
            assert not any(item["message"] == "clicked button" for item in logs)
        runtime_logs.clear()
    asyncio.run(scenario())
