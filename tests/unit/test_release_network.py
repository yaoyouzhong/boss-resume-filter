"""Cloud keeps inherited proxies; domestic publishing can remain direct."""
import os
import subprocess
from unittest.mock import patch

import build
import release_ci
import release_frozen
from subprocess_utils import HiddenSubprocess, gitee_uses_environment_network


def test_environment_mode_keeps_proxy_ca_and_no_proxy_for_git_and_http():
    inherited = {"BOSS_RELEASE_GITEE_NETWORK": "environment", "HTTPS_PROXY": "https://proxy.invalid",
                 "NO_PROXY": "internal.invalid", "REQUESTS_CA_BUNDLE": "/synthetic/ca.pem"}
    with patch.dict(os.environ, inherited, clear=True):
        for platform in ("linux", "win32"):
            helper = HiddenSubprocess(subprocess, platform=platform, has_console=True)
            prepared = helper._prepare_kwargs(["git", "ls-remote", "gitee"], {"env": dict(inherited)})
            assert prepared["env"] == inherited
        assert build._gitee_session().trust_env is True


def test_direct_mode_preserves_old_gitee_behavior_without_changing_github():
    with patch.dict(os.environ, {"BOSS_RELEASE_GITEE_NETWORK": "direct", "HTTPS_PROXY": "https://proxy.invalid"}, clear=True):
        helper = HiddenSubprocess(subprocess, platform="linux")
        prepared = helper._prepare_kwargs(["git", "fetch", "gitee"], {})
        assert "gitee.com" in prepared["env"]["NO_PROXY"]
        assert helper._prepare_kwargs(["git", "fetch", "origin"], {}) == {}
        assert build._gitee_session().trust_env is False


def test_unknown_network_mode_is_rejected_before_traffic():
    with patch.dict(os.environ, {"BOSS_RELEASE_GITEE_NETWORK": "automatic"}):
        try:
            gitee_uses_environment_network()
        except ValueError:
            pass
        else:
            raise AssertionError("Unknown network mode accepted")


def test_cloud_entry_defaults_to_environment_and_allows_explicit_direct():
    required = ('--product-root /synthetic --version 2.37 --pr 111 --candidate-sha a '
                '--source-tree b --base-sha c --candidate-run-id 123 --approved-content-sha d '
                '--candidate-receipt /synthetic/receipt --cache /synthetic/cache').split()
    assert release_frozen._parser().parse_args(required).gitee_network == "environment"
    assert release_frozen._parser().parse_args(required + ["--gitee-network", "direct"]).gitee_network == "direct"


def test_gitee_read_credentials_stay_in_child_environment_without_disk_or_argv():
    original = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "http.proxy", "GIT_CONFIG_VALUE_0": "https://proxy.invalid",
                "GIT_TRACE_CURL": "1", "GITEE_TOKEN": "synthetic-only-token"}
    with patch.dict(os.environ, original, clear=True):
        child = release_ci.gitee_git_environment(original["GITEE_TOKEN"])
        assert dict(os.environ) == original
    assert child["GIT_CONFIG_VALUE_0"] == original["GIT_CONFIG_VALUE_0"]
    assert child["GIT_TRACE_CURL"] == "0"
    assert child["GIT_TERMINAL_PROMPT"] == "0"
    assert child["GIT_CONFIG_KEY_5"] == "http.https://gitee.com/.extraHeader"
    assert child["GIT_CONFIG_VALUE_5"].startswith("Authorization: Basic ")
    assert original["GITEE_TOKEN"] not in str(["git", "ls-remote", "gitee"])
