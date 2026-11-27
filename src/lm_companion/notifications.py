import base64
import ctypes
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path


class WindowsTaskScheduler:
    task_name = "LM Companion - Next Notification"

    def __init__(self, database_path: str | Path) -> None:
        self.database_path = Path(database_path).resolve()

    def schedule(self, run_at: datetime) -> None:
        local_time = run_at.astimezone().replace(tzinfo=None)
        now = datetime.now().astimezone().replace(tzinfo=None)
        if local_time <= now:
            local_time = now + timedelta(seconds=15)
        python_path = self._powershell_quote(sys.executable)
        command = (
            f'--notify-once "{self.database_path}"'
            if getattr(sys, "frozen", False)
            else f'-m lm_companion.main --notify-once "{self.database_path}"'
        )
        arguments = self._powershell_quote(command)
        task_name = self._powershell_quote(self.task_name)
        start_time = self._powershell_quote(local_time.isoformat(timespec="seconds"))
        script = f"""
$ErrorActionPreference = 'Stop'
$taskName = {task_name}
$action = New-ScheduledTaskAction -Execute {python_path} -Argument {arguments}
$trigger = New-ScheduledTaskTrigger -Once -At ([datetime]::Parse({start_time}))
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -WakeToRun `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger `
    -Settings $settings -Force | Out-Null
"""
        self._run(script)

    def clear(self) -> None:
        task_name = self._powershell_quote(self.task_name)
        script = f"""
$ErrorActionPreference = 'Stop'
Unregister-ScheduledTask -TaskName {task_name} -Confirm:$false -ErrorAction SilentlyContinue
"""
        self._run(script)

    @staticmethod
    def _powershell_quote(value: str) -> str:
        return "'" + value.replace("'", "''") + "'"

    @staticmethod
    def _run(script: str) -> None:
        encoded = base64.b64encode(script.encode("utf-16le")).decode("ascii")
        result = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-EncodedCommand",
                encoded,
            ],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        if result.returncode != 0:
            message = result.stderr.strip() or result.stdout.strip()
            raise RuntimeError(message or "Windows Task Scheduler command failed")


def run_notification_worker(database_path: str | Path) -> int:
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication, QStyle, QSystemTrayIcon

    from lm_companion.database import (
        NotificationRepository,
        connect_database,
        initialize_database,
    )

    app = QApplication([])
    app.setApplicationName("LM Companion")
    connection = connect_database(database_path)
    tray_icon = None
    try:
        initialize_database(connection)
        repository = NotificationRepository(connection)
        setting = connection.execute(
            "SELECT value FROM settings WHERE key = 'background_notifications_enabled'"
        ).fetchone()
        if setting is None or setting[0] != "1":
            try:
                WindowsTaskScheduler(database_path).clear()
            except (OSError, RuntimeError, subprocess.TimeoutExpired) as error:
                ctypes.windll.user32.MessageBoxW(
                    None,
                    str(error),
                    "LM Companion background reminders",
                    0x10,
                )
            return 0

        due = repository.deliver_due()
        scheduler_error = None
        try:
            next_due = repository.next_due_at()
            scheduler = WindowsTaskScheduler(database_path)
            if next_due is None:
                scheduler.clear()
            else:
                scheduler.schedule(next_due)
        except (OSError, RuntimeError, subprocess.TimeoutExpired) as error:
            scheduler_error = str(error)
        if not due:
            if scheduler_error:
                ctypes.windll.user32.MessageBoxW(
                    None,
                    scheduler_error,
                    "LM Companion background reminders",
                    0x10,
                )
            return 0

        message = "\n".join(
            f"{item['account_name']}: {item['activity_name']}" for item in due
        )
        if scheduler_error:
            message += f"\n\nCould not update background reminders: {scheduler_error}"
        if QSystemTrayIcon.isSystemTrayAvailable():
            tray_icon = QSystemTrayIcon()
            tray_icon.setIcon(
                app.style().standardIcon(QStyle.StandardPixmap.SP_MessageBoxInformation)
            )
            tray_icon.show()
            tray_icon.showMessage(
                "Lords Mobile Companion",
                message,
                QSystemTrayIcon.MessageIcon.Information,
                10000,
            )
            QTimer.singleShot(10000, app.quit)
            app.exec()
        else:
            ctypes.windll.user32.MessageBoxW(
                None,
                message,
                "Lords Mobile Companion",
                0x40,
            )
        return 0
    finally:
        if tray_icon is not None:
            tray_icon.hide()
        connection.close()
