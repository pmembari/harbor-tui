"""Measure live Code Space delivery without assuming 100 FPS hardware capacity."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

from tui_platform.code_server_view import (
    EmbeddedCodeServer, observed_fps, target_frame_rate,
)


def test_target_is_a_delivery_ceiling_not_an_fps_claim():
    assert target_frame_rate({}) == 120
    assert target_frame_rate({"TUI_PLATFORM_CODE_SPACE_TARGET_FPS": "144"}) == 144
    assert target_frame_rate({"TUI_PLATFORM_CODE_SPACE_TARGET_FPS": "999"}) == 144
    assert target_frame_rate({"TUI_PLATFORM_CODE_SPACE_TARGET_FPS": "0"}) == 1
    assert target_frame_rate({"TUI_PLATFORM_CODE_SPACE_TARGET_FPS": "invalid"}) == 120


def test_observed_fps_counts_only_frames_delivered_during_last_second():
    assert observed_fps([7.8, 8.6, 9.0, 9.4, 9.8], 10.0) == 2
    assert observed_fps([], 10.0) == 0


def test_burst_capture_overwrites_only_pending_frame():
    source = SimpleNamespace(
        _editor_visible=lambda: True, _latest_frame=None,
        _source_frames=0, _dropped_frames=0,
        _frame_ready=asyncio.Event(), _last_stream_frame=0,
    )
    EmbeddedCodeServer._queue_frame(source, "frame-1")
    EmbeddedCodeServer._queue_frame(source, "frame-2")
    assert source._source_frames == 2
    assert source._dropped_frames == 1
    assert source._latest_frame == "frame-2"
    assert source._frame_ready.is_set()


def test_code_space_does_not_claim_measured_fps_before_frames_arrive():
    from pathlib import Path
    root = Path(__file__).parents[1]
    editor = (root / "src/tui_platform/code_server_view.py").read_text()
    assert 'FPS: — / target ' in editor
    assert 'shown = observed_fps(self._displayed_frames, now)' in editor
    assert 'interval = 1.0 / self._target_fps' in editor
    assert 'elapsed < .065' not in editor
