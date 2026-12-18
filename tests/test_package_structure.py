"""The Harbor and AWS providers share a single Python package tree."""
import importlib

from tui_platform import cli as cli_platform
from tui_platform.harbor import cli as harbor_cli
from tui_platform.aws import Cloud, check_endpoint
from tui_platform.aws.app import AwsBrowser, AwsLogin
from tui_platform.app import WorkspaceMenu


def test_provider_package_layout():
    for name in (
        "tui_platform",
        "tui_platform.aws",
        "tui_platform.aws.service",
        "tui_platform.aws.preview",
        "tui_platform.harbor",
        "tui_platform.harbor.cli",
        "tui_platform.harbor.app",
        "tui_platform.harbor.support",
    ):
        assert importlib.import_module(name)


def test_cli_entrypoints_are_compatible():
    assert callable(cli_platform.main)
    assert callable(harbor_cli.main)
    assert callable(check_endpoint)
    assert Cloud is not None
    assert WorkspaceMenu is not None
    assert AwsBrowser is not None
    assert AwsLogin is not None
