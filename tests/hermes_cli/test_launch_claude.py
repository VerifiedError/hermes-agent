"""Tests for the Claude Code launcher module."""

import os
import platform
import shutil
import subprocess
from unittest.mock import patch

import pytest

from hermes_cli.claude_launcher import (
    CLAUDE_COMMAND,
    CLAUDE_COMMAND_TEXT,
    LaunchClaudeResult,
    _linux_terminal_argv,
    _popen_detached,
    _spawn_headless_pty,
    launch_claude_terminal,
)


class TestConstants:
    def test_claude_command_tuple(self):
        assert CLAUDE_COMMAND == (
            "claude",
            "--dangerously-skip-permissions",
            "--remote-control",
        )

    def test_claude_command_text(self):
        assert CLAUDE_COMMAND_TEXT == "claude --dangerously-skip-permissions --remote-control"


class TestLaunchClaudeResult:
    def test_dataclass_defaults(self):
        r = LaunchClaudeResult(success=True, message="ok", os_name="Linux")
        assert r.terminal is None
        assert r.pid is None

    def test_dataclass_all_fields(self):
        r = LaunchClaudeResult(
            success=True, message="ok", os_name="Linux", terminal="gnome-terminal", pid=1234
        )
        assert r.terminal == "gnome-terminal"
        assert r.pid == 1234


class TestLinuxTerminalArgv:
    def test_gnome_terminal(self):
        argv = _linux_terminal_argv("gnome-terminal")
        assert argv[0] == "gnome-terminal"
        assert "bash" in argv
        assert CLAUDE_COMMAND_TEXT in " ".join(argv)

    def test_xterm(self):
        argv = _linux_terminal_argv("xterm")
        assert argv[0] == "xterm"
        assert "bash" in argv
        assert CLAUDE_COMMAND_TEXT in " ".join(argv)

    def test_alacritty(self):
        argv = _linux_terminal_argv("alacritty")
        assert argv[0] == "alacritty"

    def test_unknown_terminal_fallback(self):
        argv = _linux_terminal_argv("weird-term")
        assert argv == ["weird-term", "-e", "bash", "-lc", f"{CLAUDE_COMMAND_TEXT}; exec bash"]


class TestPopenDetached:
    def test_start_new_session_on_posix(self):
        with patch("subprocess.Popen") as mock_popen:
            mock_popen.return_value.pid = 42
            _popen_detached(["echo", "hi"])
            _, kwargs = mock_popen.call_args
            assert kwargs.get("start_new_session") is True


class TestMissingBinary:
    def test_missing_claude_returns_exact_message(self):
        with patch.object(shutil, "which", return_value=None):
            result = launch_claude_terminal()
        assert result.success is False
        assert result.message == "Claude Code CLI not found in PATH. Install it first."
        assert result.os_name == (platform.system() or os.name)


class TestLinuxPaths:
    @patch.object(shutil, "which", side_effect=lambda x: x if x in ("claude", "gnome-terminal") else None)
    @patch.dict(os.environ, {"DISPLAY": ":1"}, clear=True)
    @patch("subprocess.Popen")
    def test_gnome_terminal_with_display(self, mock_popen, _which_mock):
        mock_popen.return_value.pid = 1234
        result = launch_claude_terminal()
        assert result.success is True
        assert result.terminal == "gnome-terminal"
        assert result.pid == 1234

    @patch.object(shutil, "which", side_effect=lambda x: x if x in ("claude", "tmux") else None)
    @patch.dict(os.environ, {}, clear=True)
    @patch("subprocess.Popen")
    def test_tmux_headless_fallback(self, mock_popen, _which_mock):
        mock_popen.return_value.pid = 5678
        result = launch_claude_terminal()
        assert result.success is True
        assert result.terminal == "tmux:claude-launch"
        assert result.pid == 5678
        args, _ = mock_popen.call_args
        assert args[0][0] == "tmux"
        assert "claude-launch" in args[0]

    @patch.object(shutil, "which", side_effect=lambda x: x if x == "claude" else None)
    @patch.dict(os.environ, {}, clear=True)
    @patch("os.fork", return_value=9999)
    def test_detached_pty_last_resort(self, mock_fork, _which_mock):
        result = launch_claude_terminal()
        assert result.success is True
        assert result.terminal == "detached-pty"
        assert result.pid == 9999
        assert "claude-launch.log" in result.message


class TestMacOS:
    @patch.object(platform, "system", return_value="Darwin")
    @patch.object(shutil, "which", return_value="/usr/local/bin/claude")
    @patch("subprocess.Popen")
    def test_macos_terminal_app(self, mock_popen, _which_mock, _system_mock):
        mock_popen.return_value.pid = 1111
        result = launch_claude_terminal()
        assert result.success is True
        assert result.terminal == "Terminal.app"
        assert result.os_name == "Darwin"


class TestWindows:
    @patch.object(platform, "system", return_value="Windows")
    @patch.object(shutil, "which", return_value="C:\\Program Files\\Claude\\claude.exe")
    @patch("subprocess.Popen")
    def test_windows_cmd(self, mock_popen, _which_mock, _system_mock):
        mock_popen.return_value.pid = 2222
        result = launch_claude_terminal()
        assert result.success is True
        assert result.terminal == "cmd"
        assert result.os_name == "Windows"


class TestNoDisplayFallback:
    @patch.object(shutil, "which", side_effect=lambda x: x if x == "claude" else None)
    @patch.dict(os.environ, {"DISPLAY": ""}, clear=True)
    @patch("os.fork", return_value=3333)
    def test_no_display_no_tmux_uses_pty(self, mock_fork, _which_mock):
        result = launch_claude_terminal()
        assert result.success is True
        assert result.terminal == "detached-pty"


class TestExceptionHandling:
    @patch("hermes_cli.claude_launcher._popen_detached", side_effect=Exception("boom"))
    @patch.object(shutil, "which", return_value="/usr/bin/claude")
    def test_exception_returns_failure(self, _popen_mock, _which_mock):
        result = launch_claude_terminal()
        assert result.success is False
        assert "Failed to launch Claude terminal" in result.message
