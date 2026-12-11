"""The Harbor and AWS providers share a single Python package tree."""
import importlib

from platform_tui import cli as platform_cli
from platform_tui.harbor import cli as harbor_cli
from platform_tui.aws import Cloud, check_endpoint
from platform_tui.aws.app import AwsBrowser, AwsLogin
from platform_tui.app import WorkspaceMenu


def test_provider_package_layout():
    for name in (
        "platform_tui",
        "platform_tui.aws",
        "platform_tui.aws.service",
        "platform_tui.aws.preview",
        "platform_tui.harbor",
        "platform_tui.harbor.cli",
        "platform_tui.harbor.app",
        "platform_tui.harbor.support",
    ):
        assert importlib.import_module(name)


def test_cli_entrypoints_are_compatible():
    assert callable(platform_cli.main)
    assert callable(harbor_cli.main)
    assert callable(check_endpoint)
    assert Cloud is not None
    assert WorkspaceMenu is not None
    assert AwsBrowser is not None
    assert AwsLogin is not None
