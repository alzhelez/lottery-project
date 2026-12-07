from __future__ import annotations

import errno
import os

from lottery import process_utils


def test_pid_is_alive_uses_windows_api_on_windows(monkeypatch):
    calls = []
    monkeypatch.setattr(process_utils.sys, "platform", "win32")
    monkeypatch.setattr(
        process_utils, "_windows_pid_is_alive",
        lambda pid: calls.append(pid) or True,
    )

    assert process_utils.pid_is_alive(4321) is True
    assert calls == [4321]


def test_pid_is_alive_returns_false_for_missing_process(monkeypatch):
    def missing_process(pid, signal):
        raise ProcessLookupError(errno.ESRCH, "process not found")

    monkeypatch.setattr(process_utils.sys, "platform", "linux")
    monkeypatch.setattr(process_utils.os, "kill", missing_process)

    assert process_utils.pid_is_alive(4321) is False


def test_pid_is_alive_treats_permission_error_as_existing_process(monkeypatch):
    def inaccessible_process(pid, signal):
        raise PermissionError(errno.EPERM, "operation not permitted")

    monkeypatch.setattr(process_utils.sys, "platform", "linux")
    monkeypatch.setattr(process_utils.os, "kill", inaccessible_process)

    assert process_utils.pid_is_alive(4321) is True


def test_non_positive_pid_is_not_alive():
    assert process_utils.pid_is_alive(0) is False
    assert process_utils.pid_is_alive(-1) is False
