import sys

from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication

from lm_companion.ui import APP_STYLE, MainWindow


def main() -> int:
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
