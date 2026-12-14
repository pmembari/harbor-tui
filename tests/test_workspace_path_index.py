"""Code Space startup prewarming never caches or interferes with file contents."""
import os
from pathlib import Path

from tui_platform.workspace_path_index import WorkspacePathIndex


def test_index_warms_metadata_once_and_refreshes_only_changed_directories(tmp_path):
    root = tmp_path / "workspace"
    root.mkdir()
    folder = root / "scripts"
    folder.mkdir()
    (folder / "main.cwl").write_text("class: CommandLineTool\n")
    index = WorkspacePathIndex(root)
    result = index.warm()
    assert result["directories"] >= 2
    assert result["entries"] >= 2
    names = {item.name for item in index.directory(folder)}
    assert names == {"main.cwl"}

    # Adding a file changes the directory mtime. The directory listing must
    # rescan on demand, while the actual file bytes remain VS Code's concern.
    (folder / "new.cwl").write_text("class: Workflow\n")
    old_stamp = folder.stat().st_mtime_ns
    os.utime(folder, ns=(old_stamp + 2_000_000_000, old_stamp + 2_000_000_000))
    assert {item.name for item in index.directory(folder)} == {"main.cwl", "new.cwl"}
    (folder / "main.cwl").unlink()
    old_stamp = folder.stat().st_mtime_ns
    os.utime(folder, ns=(old_stamp + 2_000_000_000, old_stamp + 2_000_000_000))
    assert [item.name for item in index.directory(folder)] == ["new.cwl"]


def test_workspace_index_does_not_follow_symlinks_or_generated_trees(tmp_path):
    root = tmp_path / "workspace"
    root.mkdir()
    (root / ".git").mkdir()
    (root / ".git" / "objects").mkdir()
    (root / ".git" / "objects" / "data").write_text("secret")
    (root / "node_modules").mkdir()
    (root / "node_modules" / "deps").mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "external.txt").write_text("not indexed")
    (root / "external").symlink_to(outside, target_is_directory=True)
    index = WorkspacePathIndex(root)
    index.warm()
    assert {item.name for item in index.directory(root)} == {
        ".git", "external", "node_modules",
    }
    # Excluded directories stay visible and accessible when opened explicitly,
    # but their descendants aren't scanned during background prewarming.
    assert index.totals["directories"] == 1
    assert [item.name for item in index.directory(root / ".git")] == ["objects"]
    try:
        index.directory(outside)
    except ValueError:
        pass
    else:
        raise AssertionError("Outside-workspace paths cannot be indexed")


def test_workspace_index_work_bound(tmp_path):
    root = tmp_path / "workspace"
    root.mkdir()
    for i in range(120):
        (root / f"item-{i:03}.txt").write_text(str(i))
    index = WorkspacePathIndex(root, max_entries=30)
    stats = index.warm()
    assert stats["directories"] == 1
    assert stats["entries"] == 120  # A single scandir is atomic.
    assert index.directory(root)[0].name == "item-000.txt"


def test_vscode_owns_authoritative_reads_and_watches():
    root = Path(__file__).parents[1]
    server = (root / "src/tui_platform/code_server_view.py").read_text()
    setup = (root / "src/tui_platform/code_space_setup.py").read_text()
    assert "await asyncio.to_thread(self.path_index.warm)" in server
    assert "self.call_after_refresh(views.first().request_capture)" in (
        root / "src/tui_platform/workspace.py").read_text()
    assert '"files.watcherExclude"' in setup
    assert '"files.exclude"' not in setup
    assert "git clone" not in setup
