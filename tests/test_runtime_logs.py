"""Real runtime streams, not sanitized UI events, power Information > Logs."""
import io
import logging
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
