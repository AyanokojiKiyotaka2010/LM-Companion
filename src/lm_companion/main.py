import sys
from pathlib import Path

from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication

from lm_companion.notifications import run_notification_worker
from lm_companion.ui import APP_STYLE, MainWindow


def main() -> int:
    if len(sys.argv) > 1 and sys.argv[1] == "--notify-once":
        if len(sys.argv) != 3:
            print("Usage: lm-companion --notify-once <database-path>", file=sys.stderr)
            return 2
        return run_notification_worker(Path(sys.argv[2]))

    app = QApplication(sys.argv)
    app.setApplicationName("LM Companion")
    app.setOrganizationName("LM Companion")
    app.setFont(QFont("Segoe UI", 10))
    app.setStyleSheet(APP_STYLE)
    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
