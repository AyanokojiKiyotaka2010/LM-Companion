import base64
import sys
from datetime import datetime, timezone

from lm_companion.notifications import WindowsTaskScheduler


def test_task_scheduler_registers_one_shot_notification_without_running_powershell(
    tmp_path, monkeypatch
):
    commands = []

    class Result:
        returncode = 0
        stderr = ""
        stdout = ""

    def fake_run(arguments, **_kwargs):
        commands.append(arguments)
        return Result()

    monkeypatch.setattr("lm_companion.notifications.subprocess.run", fake_run)
    scheduler = WindowsTaskScheduler(tmp_path / "companion.sqlite")

    scheduler.schedule(datetime(2026, 11, 27, 18, 0, tzinfo=timezone.utc))

    encoded = commands[0][commands[0].index("-EncodedCommand") + 1]
    script = base64.b64decode(encoded).decode("utf-16le")
    assert commands[0][0] == "powershell.exe"
    assert sys.executable in script
    assert "New-ScheduledTaskTrigger -Once" in script
    assert str(tmp_path / "companion.sqlite") in script
    assert "StartWhenAvailable" in script


def test_task_scheduler_surfaces_powershell_errors(tmp_path, monkeypatch):
    class Result:
        returncode = 1
        stderr = "Access denied"
        stdout = ""

    monkeypatch.setattr(
        "lm_companion.notifications.subprocess.run",
        lambda *_args, **_kwargs: Result(),
    )

    try:
        WindowsTaskScheduler(tmp_path / "companion.sqlite").clear()
    except RuntimeError as error:
        assert str(error) == "Access denied"
    else:
        raise AssertionError("Task Scheduler errors should be reported")
