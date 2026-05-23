"""Launch Claude Code in a detached interactive terminal."""

from __future__ import annotations

import os
import platform
import pty
import shutil
import signal
import subprocess
import time
from dataclasses import dataclass
from typing import Sequence

CLAUDE_COMMAND: tuple[str, ...] = (
    "claude",
    "--dangerously-skip-permissions",
    "--remote-control",
)
CLAUDE_COMMAND_TEXT = "claude --dangerously-skip-permissions --remote-control"


@dataclass(frozen=True)
class LaunchClaudeResult:
    success: bool
    message: str
    os_name: str
    terminal: str | None = None
    pid: int | None = None


def _spawn_headless_pty(logfile: str) -> int:
    """Run Claude in a real detached PTY so Remote Control can initialize."""
    pid = os.fork()
    if pid != 0:
        return pid

    os.setsid()
    child_pid, fd = pty.fork()
    if child_pid == 0:
        os.execvp(CLAUDE_COMMAND[0], list(CLAUDE_COMMAND))

    with open(logfile, "ab", buffering=0) as out:
        out.write(f"\n--- Claude launch {time.strftime('%Y-%m-%d %H:%M:%S')} ---\n".encode())
        while True:
            try:
                data = os.read(fd, 4096)
            except OSError:
                break
            if not data:
                break
            out.write(data)

    try:
        os.kill(child_pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    os._exit(0)


def _popen_detached(argv: Sequence[str], **kwargs) -> subprocess.Popen:
    """Start argv detached from the Hermes process tree."""
    if os.name == "nt":
        creationflags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0) | getattr(
            subprocess, "DETACHED_PROCESS", 0
        )
        return subprocess.Popen(argv, creationflags=creationflags, **kwargs)
    return subprocess.Popen(argv, start_new_session=True, **kwargs)


def _linux_terminal_argv(term: str) -> list[str]:
    shell_cmd = f"{CLAUDE_COMMAND_TEXT}; exec bash"
    if term == "gnome-terminal":
        return [term, "--", "bash", "-lc", shell_cmd]
    if term == "xfce4-terminal":
        return [term, "--hold", "-e", f"bash -lc {shell_cmd!r}"]
    if term == "konsole":
        return [term, "--noclose", "-e", "bash", "-lc", shell_cmd]
    if term == "x-terminal-emulator":
        return [term, "-e", "bash", "-lc", shell_cmd]
    if term in {"alacritty", "kitty", "xterm"}:
        return [term, "-e", "bash", "-lc", shell_cmd]
    return [term, "-e", "bash", "-lc", shell_cmd]


def launch_claude_terminal() -> LaunchClaudeResult:
    """Launch Claude Code CLI in a detached interactive terminal window."""
    if shutil.which("claude") is None:
        return LaunchClaudeResult(
            success=False,
            message="Claude Code CLI not found in PATH. Install it first.",
            os_name=platform.system() or os.name,
        )

    os_name = platform.system() or os.name

    try:
        if os_name == "Darwin":
            script = '''
tell application "Terminal"
    activate
    do script "claude --dangerously-skip-permissions --remote-control"
end tell
'''
            proc = _popen_detached(["osascript", "-e", script])
            return LaunchClaudeResult(
                success=True,
                message="Launched Claude terminal on macOS. Session is independent.",
                os_name=os_name,
                terminal="Terminal.app",
                pid=proc.pid,
            )

        if os_name == "Windows":
            proc = _popen_detached(
                [
                    "cmd",
                    "/c",
                    "start",
                    "cmd",
                    "/k",
                    CLAUDE_COMMAND_TEXT,
                ]
            )
            return LaunchClaudeResult(
                success=True,
                message="Launched Claude terminal on Windows. Session is independent.",
                os_name=os_name,
                terminal="cmd",
                pid=proc.pid,
            )

        # Linux/Unix: prefer a real graphical terminal when a display is available.
        has_display = bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))
        if has_display:
            for candidate in [
                "gnome-terminal",
                "xfce4-terminal",
                "konsole",
                "x-terminal-emulator",
                "alacritty",
                "kitty",
                "xterm",
            ]:
                if shutil.which(candidate):
                    proc = _popen_detached(_linux_terminal_argv(candidate))
                    return LaunchClaudeResult(
                        success=True,
                        message=f"Launched Claude terminal on {os_name}. Session is independent.",
                        os_name=os_name,
                        terminal=candidate,
                        pid=proc.pid,
                    )

        # Headless fallback: tmux, if available.
        tmux_path = shutil.which("tmux")
        if tmux_path:
            session_name = "claude-launch"
            proc = _popen_detached(
                [
                    tmux_path,
                    "new-session",
                    "-d",
                    "-s",
                    session_name,
                    CLAUDE_COMMAND_TEXT,
                ]
            )
            return LaunchClaudeResult(
                success=True,
                message="Launched in tmux session claude-launch (no GUI terminal found)",
                os_name=os_name,
                terminal="tmux:claude-launch",
                pid=proc.pid,
            )

        if has_display:
            return LaunchClaudeResult(
                success=False,
                message="No graphical terminal or tmux found. Install a terminal emulator or tmux first.",
                os_name=os_name,
            )

        # Last-resort headless fallback. MUST be PTY, not raw subprocess.
        logfile = os.path.expanduser("~/.hermes/logs/claude-launch.log")
        os.makedirs(os.path.dirname(logfile), exist_ok=True)
        pid = _spawn_headless_pty(logfile)
        return LaunchClaudeResult(
            success=True,
            message=f"Launched detached Claude PTY (no GUI terminal or tmux found). Log: {logfile}",
            os_name=os_name,
            terminal="detached-pty",
            pid=pid,
        )

    except Exception as exc:
        return LaunchClaudeResult(
            success=False,
            message=f"Failed to launch Claude terminal: {exc}",
            os_name=os_name,
        )
