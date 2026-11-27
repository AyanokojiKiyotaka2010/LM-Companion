import math
import sqlite3
import subprocess
from datetime import datetime, time, timezone
from pathlib import Path

from PySide6.QtCore import QDateTime, QTime, QTimer, Qt
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDateTimeEdit,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QStackedWidget,
    QStyle,
    QTableWidget,
    QTableWidgetItem,
    QSystemTrayIcon,
    QTimeEdit,
    QVBoxLayout,
    QWidget,
)
from lm_companion.notifications import WindowsTaskScheduler
from pydantic import ValidationError

from lm_companion.database import (
    AccountRepository,
    ActivityRepository,
    DailyTaskRepository,
    EventRepository,
    NotificationRepository,
    ResourceRepository,
    backup_database,
    connect_database,
    initialize_database,
    restore_database,
)
from lm_companion.domain import (
    BankAvailability,
    GatheringOption,
    calculate_remaining,
    gathering_efficiency,
    rank_gathering_options,
    reset_cycle_date,
    suggest_bank_allocations,
)
from lm_companion.models import (
    AccountCreate,
    AccountType,
    ActivityCreate,
    ActivityType,
    DailyTaskCreate,
    EventCreate,
    GatheringDetails,
    ResourceBalanceUpdate,
    ResourceType,
)


COLORS = {
    "background": "#F4F6F8",
    "surface": "#FFFFFF",
    "sidebar": "#17232D",
    "sidebar_hover": "#263744",
    "text": "#17232D",
    "muted": "#71808D",
    "border": "#E2E8ED",
    "accent": "#36A57A",
    "accent_hover": "#2C8F68",
    "warning": "#C4832E",
    "danger": "#C65B5B",
}

APP_STYLE = f"""
QWidget {{
    color: {COLORS['text']};
    font-family: "Segoe UI";
    font-size: 10pt;
}}
QMainWindow, QDialog {{ background: {COLORS['background']}; }}
QLabel#pageTitle {{ font-size: 23pt; font-weight: 700; }}
QLabel#pageSubtitle {{ color: {COLORS['muted']}; font-size: 10pt; }}
QLabel#cardValue {{ font-size: 23pt; font-weight: 700; }}
QLabel#cardLabel {{ color: {COLORS['muted']}; font-size: 9pt; }}
QLabel#emptyState {{ color: {COLORS['muted']}; padding: 28px; }}
QFrame#card, QFrame#panel {{
    background: {COLORS['surface']};
    border: 1px solid {COLORS['border']};
    border-radius: 12px;
}}
QPushButton {{
    background: {COLORS['surface']};
    border: 1px solid {COLORS['border']};
    border-radius: 7px;
    padding: 9px 14px;
    font-weight: 600;
}}
QPushButton:hover {{ background: #F7FAF8; border-color: #B8D7C8; }}
QPushButton#primaryButton {{
    background: {COLORS['accent']};
    color: white;
    border: none;
}}
QPushButton#primaryButton:hover {{ background: {COLORS['accent_hover']}; }}
QPushButton#navButton {{
    background: transparent;
    border: none;
    color: #D1DCE3;
    text-align: left;
    padding: 12px 14px;
    font-weight: 500;
}}
QPushButton#navButton:hover, QPushButton#navButton[active="true"] {{
    background: {COLORS['sidebar_hover']};
    color: white;
}}
QLineEdit, QComboBox, QDateTimeEdit, QSpinBox {{
    background: white;
    border: 1px solid {COLORS['border']};
    border-radius: 6px;
    padding: 8px;
    min-height: 20px;
}}
QTableWidget {{
    background: white;
    border: 1px solid {COLORS['border']};
    border-radius: 9px;
    gridline-color: {COLORS['border']};
    selection-background-color: #E5F4ED;
    selection-color: {COLORS['text']};
}}
QHeaderView::section {{
    background: #F8FAFB;
    color: {COLORS['muted']};
    padding: 10px 8px;
    border: none;
    border-bottom: 1px solid {COLORS['border']};
    font-weight: 600;
}}
"""

ACTIVITY_LABELS = {
    ActivityType.TRAINING: "Troop training",
    ActivityType.CONSTRUCTION: "Construction",
    ActivityType.RESEARCH: "Research",
    ActivityType.PACT_MERGING: "Pact merging",
    ActivityType.GATHERING: "Gathering",
    ActivityType.CUSTOM: "Custom timer",
}

ACCOUNT_LABELS = {
    AccountType.MAIN: "Main account",
    AccountType.RESOURCE_BANK: "Resource bank",
    AccountType.SECONDARY: "Secondary account",
    AccountType.CUSTOM: "Custom",
}


def application_database_path() -> Path:
    app_data = Path.home() / "AppData" / "Local" / "LM Companion"
    app_data.mkdir(parents=True, exist_ok=True)
    return app_data / "companion.sqlite"


class MetricCard(QFrame):
    def __init__(self, label: str, value: str = "0") -> None:
        super().__init__()
        self.setObjectName("card")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 15, 18, 15)
        layout.setSpacing(5)
        self.value_label = QLabel(value)
        self.value_label.setObjectName("cardValue")
        caption = QLabel(label.upper())
        caption.setObjectName("cardLabel")
        layout.addWidget(self.value_label)
        layout.addWidget(caption)

    def set_value(self, value: str) -> None:
        self.value_label.setText(value)


class AccountDialog(QDialog):
    def __init__(
        self, accounts: list[sqlite3.Row], parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Add account")
        self.setMinimumWidth(390)
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.name_input = QLineEdit()
        self.name_input.setPlaceholderText("e.g. Main account")
        self.kind_input = QComboBox()
        self.account_types = list(AccountType)
        for account_type in self.account_types:
            self.kind_input.addItem(ACCOUNT_LABELS[account_type])
        self.kingdom_input = QLineEdit()
        self.kingdom_input.setPlaceholderText("Optional")
        self.player_id_input = QLineEdit()
        self.player_id_input.setPlaceholderText("Optional")
        self.parent_account_input = QComboBox()
        self.parent_account_input.addItem("No parent account", None)
        for account in accounts:
            self.parent_account_input.addItem(account["name"], account["id"])
        self.primary_input = QCheckBox("Set as primary account")
        form.addRow("Account name", self.name_input)
        form.addRow("Account type", self.kind_input)
        form.addRow("Kingdom", self.kingdom_input)
        form.addRow("Player ID", self.player_id_input)
        form.addRow("Linked to", self.parent_account_input)
        form.addRow("", self.primary_input)
        layout.addLayout(form)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Save
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def account(self) -> AccountCreate:
        return AccountCreate(
            name=self.name_input.text().strip(),
            account_type=self.account_types[self.kind_input.currentIndex()],
            kingdom=self.kingdom_input.text().strip() or None,
            player_id=self.player_id_input.text().strip() or None,
            is_primary=self.primary_input.isChecked(),
            parent_account_id=self.parent_account_input.currentData(),
        )


class AccountDetailsDialog(QDialog):
    def __init__(
        self,
        account: sqlite3.Row,
        resources: list[sqlite3.Row],
        activities: list[sqlite3.Row],
        daily_tasks: list[sqlite3.Row],
        events: list[sqlite3.Row],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"{account['name']} — Account details")
        self.setMinimumSize(520, 600)
        layout = QVBoxLayout(self)
        title = QLabel(account["name"])
        title.setTextFormat(Qt.TextFormat.PlainText)
        title.setStyleSheet("font-size: 19pt; font-weight: 700;")
        layout.addWidget(title)

        content = QWidget()
        content_layout = QVBoxLayout(content)
        info = QFormLayout()
        details = [
            ("Account type", ACCOUNT_LABELS.get(AccountType(account["account_type"]), "Custom")),
            ("Kingdom", account["kingdom"] or "—"),
            ("Player ID", account["player_id"] or "—"),
            ("Linked to", account["parent_name"] or "—"),
            ("Primary", "Yes" if account["is_primary"] else "No"),
        ]
        for label, value in details:
            cell = QLabel(value)
            cell.setTextFormat(Qt.TextFormat.PlainText)
            info.addRow(label, cell)
        content_layout.addLayout(info)

        now = datetime.now(timezone.utc).astimezone()
        activity_lines = []
        for activity in activities:
            completion = datetime.fromisoformat(
                activity["expected_completion"]
            ).astimezone()
            activity_lines.append(
                f"{activity['activity_name']} — {completion.strftime('%b %d, %I:%M %p')}"
            )
        resource_lines = [
            f"{resource['resource_type'].title()}: {resource['quantity']:,} "
            f"(reserve {resource['reserve_quantity']:,})"
            for resource in resources
        ]
        task_lines = []
        for task in daily_tasks:
            cycle_date = reset_cycle_date(
                now, time.fromisoformat(task["reset_time"])
            ).isoformat()
            status = "Done" if task["completion_date"] == cycle_date else "Pending"
            task_lines.append(
                f"{task['task_name']} — {status} (resets {task['reset_time']})"
            )
        event_lines = []
        for event in events:
            starts = datetime.fromisoformat(event["start_time"]).astimezone()
            event_lines.append(
                f"{event['event_name']} — {starts.strftime('%b %d, %I:%M %p')}"
            )
        self._add_section(content_layout, "Active timers", activity_lines)
        self._add_section(content_layout, "Resources", resource_lines)
        self._add_section(content_layout, "Daily tasks", task_lines)
        self._add_section(content_layout, "Events", event_lines)
        content_layout.addStretch()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(content)
        layout.addWidget(scroll, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    @staticmethod
    def _add_section(layout: QVBoxLayout, title: str, values: list[str]) -> None:
        text = f"{title}\n" + ("\n".join(values) if values else "None")
        label = QLabel(text)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        label.setStyleSheet(
            f"background: white; border: 1px solid {COLORS['border']}; "
            "border-radius: 8px; padding: 10px;"
        )
        layout.addWidget(label)


class ActivityDialog(QDialog):
    def __init__(
        self,
        accounts: list[sqlite3.Row],
        parent: QWidget | None = None,
        existing_activity: sqlite3.Row | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Add activity")
        self.setMinimumWidth(430)
        self.accounts = accounts
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.account_input = QComboBox()
        for account in accounts:
            self.account_input.addItem(account["name"], account["id"])
        self.type_input = QComboBox()
        self.activity_types = list(ActivityType)
        for activity_type in self.activity_types:
            self.type_input.addItem(ACTIVITY_LABELS[activity_type])
        self.name_input = QLineEdit()
        self.name_input.setPlaceholderText("e.g. Castle level 25")
        self.start_input = QDateTimeEdit(QDateTime.currentDateTime())
        self.start_input.setCalendarPopup(True)
        self.start_input.setDisplayFormat("MMM d, yyyy  h:mm AP")
        self.hours_input = QSpinBox()
        self.hours_input.setRange(0, 9999)
        self.hours_input.setSuffix(" hr")
        self.minutes_input = QSpinBox()
        self.minutes_input.setRange(0, 59)
        self.minutes_input.setSuffix(" min")
        duration_layout = QHBoxLayout()
        duration_layout.addWidget(self.hours_input)
        duration_layout.addWidget(self.minutes_input)
        duration_widget = QWidget()
        duration_widget.setLayout(duration_layout)
        self.duration_widget = duration_widget
        self.notes_input = QLineEdit()
        self.notes_input.setPlaceholderText("Optional")
        self.duration_label = QLabel("Duration")
        self.gathering_label = QLabel("March details")
        form.addRow("Account", self.account_input)
        form.addRow("Activity type", self.type_input)
        form.addRow("Name", self.name_input)
        form.addRow("Started", self.start_input)
        form.addRow(self.duration_label, duration_widget)
        self.gathering_details_widget = QWidget()
        gathering_form = QFormLayout(self.gathering_details_widget)
        self.gather_resource_input = QComboBox()
        for resource_type in ResourceType:
            self.gather_resource_input.addItem(resource_type.value.title())
        self.tile_level_input = QSpinBox()
        self.tile_level_input.setRange(1, 5)
        self.expected_quantity_input = QSpinBox()
        self.expected_quantity_input.setRange(1, 2_000_000_000)
        self.expected_quantity_input.setGroupSeparatorShown(True)
        self.outbound_minutes_input = QSpinBox()
        self.gathering_minutes_input = QSpinBox()
        self.return_minutes_input = QSpinBox()
        for minutes_input in (
            self.outbound_minutes_input,
            self.gathering_minutes_input,
            self.return_minutes_input,
        ):
            minutes_input.setRange(1, 10080)
            minutes_input.setSuffix(" min")
        gathering_form.addRow("Resource", self.gather_resource_input)
        gathering_form.addRow("Tile level", self.tile_level_input)
        gathering_form.addRow("Expected yield", self.expected_quantity_input)
        gathering_form.addRow("Outbound travel", self.outbound_minutes_input)
        gathering_form.addRow("Gathering time", self.gathering_minutes_input)
        gathering_form.addRow("Return travel", self.return_minutes_input)
        form.addRow(self.gathering_label, self.gathering_details_widget)
        form.addRow("Notes", self.notes_input)
        layout.addLayout(form)
        if existing_activity is not None:
            self.name_input.setText(existing_activity["activity_name"])
            self.account_input.setCurrentIndex(
                self.account_input.findData(existing_activity["account_id"])
            )
            self.type_input.setCurrentIndex(
                self.activity_types.index(
                    ActivityType(existing_activity["activity_type"])
                )
            )
            start_time = datetime.fromisoformat(existing_activity["start_time"])
            self.start_input.setDateTime(
                QDateTime.fromSecsSinceEpoch(int(start_time.timestamp()))
            )
            self.notes_input.setText(existing_activity["notes"] or "")
            if existing_activity["activity_type"] == ActivityType.GATHERING.value:
                self.gather_resource_input.setCurrentIndex(
                    list(ResourceType).index(
                        ResourceType(existing_activity["resource_type"])
                    )
                )
                self.tile_level_input.setValue(existing_activity["tile_level"])
                self.expected_quantity_input.setValue(
                    existing_activity["expected_quantity"]
                )
                self.outbound_minutes_input.setValue(
                    max(1, round(existing_activity["outbound_travel_seconds"] / 60))
                )
                self.gathering_minutes_input.setValue(
                    max(1, round(existing_activity["gathering_duration_seconds"] / 60))
                )
                self.return_minutes_input.setValue(
                    max(1, round(existing_activity["return_travel_seconds"] / 60))
                )
            else:
                duration = existing_activity["expected_duration_seconds"]
                self.hours_input.setValue(duration // 3600)
                self.minutes_input.setValue((duration % 3600) // 60)
        self.type_input.currentIndexChanged.connect(self._update_type_fields)
        self._update_type_fields()
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Save
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def activity(self) -> ActivityCreate:
        activity_type = self.activity_types[self.type_input.currentIndex()]
        gathering_details = None
        if activity_type == ActivityType.GATHERING:
            gathering_details = GatheringDetails(
                resource_type=list(ResourceType)[self.gather_resource_input.currentIndex()],
                tile_level=self.tile_level_input.value(),
                expected_quantity=self.expected_quantity_input.value(),
                outbound_travel_seconds=self.outbound_minutes_input.value() * 60,
                gathering_duration_seconds=self.gathering_minutes_input.value() * 60,
                return_travel_seconds=self.return_minutes_input.value() * 60,
            )
            duration = gathering_details.total_duration_seconds
        else:
            duration = self.hours_input.value() * 3600 + self.minutes_input.value() * 60
        return ActivityCreate(
            account_id=self.account_input.currentData(),
            activity_type=activity_type,
            activity_name=self.name_input.text().strip(),
            start_time=datetime.fromtimestamp(
                self.start_input.dateTime().toSecsSinceEpoch(),
                tz=timezone.utc,
            ),
            expected_duration_seconds=duration,
            notes=self.notes_input.text().strip() or None,
            gathering_details=gathering_details,
        )

    def _update_type_fields(self, *_args: object) -> None:
        is_gathering = (
            self.activity_types[self.type_input.currentIndex()] == ActivityType.GATHERING
        )
        self.duration_label.setVisible(not is_gathering)
        self.duration_widget.setVisible(not is_gathering)
        self.gathering_label.setVisible(is_gathering)
        self.gathering_details_widget.setVisible(is_gathering)


class ResourceDialog(QDialog):
    def __init__(
        self,
        accounts: list[sqlite3.Row],
        repository: ResourceRepository,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Update resource balance")
        self.setMinimumWidth(390)
        self.repository = repository
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.account_input = QComboBox()
        for account in accounts:
            self.account_input.addItem(account["name"], account["id"])
        self.resource_input = QComboBox()
        self.resources = list(ResourceType)
        for resource in self.resources:
            self.resource_input.addItem(resource.value.title())
        self.quantity_input = QSpinBox()
        self.quantity_input.setRange(0, 2_000_000_000)
        self.quantity_input.setGroupSeparatorShown(True)
        self.reserve_input = QSpinBox()
        self.reserve_input.setRange(0, 2_000_000_000)
        self.reserve_input.setGroupSeparatorShown(True)
        form.addRow("Account", self.account_input)
        form.addRow("Resource", self.resource_input)
        form.addRow("Current balance", self.quantity_input)
        form.addRow("Keep in reserve", self.reserve_input)
        layout.addLayout(form)
        self.account_input.currentIndexChanged.connect(self._load_existing)
        self.resource_input.currentIndexChanged.connect(self._load_existing)
        self._load_existing()
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Save
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def balance(self) -> ResourceBalanceUpdate:
        return ResourceBalanceUpdate(
            account_id=self.account_input.currentData(),
            resource_type=self.resources[self.resource_input.currentIndex()],
            quantity=self.quantity_input.value(),
            reserve_quantity=self.reserve_input.value(),
        )

    def _load_existing(self, *_args) -> None:
        account_id = self.account_input.currentData()
        if account_id is None:
            return
        resource_type = self.resources[self.resource_input.currentIndex()]
        existing = {
            row["resource_type"]: row
            for row in self.repository.list_for_account(account_id)
        }.get(resource_type.value)
        self.quantity_input.setValue(existing["quantity"] if existing else 0)
        self.reserve_input.setValue(existing["reserve_quantity"] if existing else 0)


class AllocationDialog(QDialog):
    def __init__(
        self,
        accounts: list[sqlite3.Row],
        repository: ResourceRepository,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Plan resource allocation")
        self.setMinimumWidth(470)
        self.accounts = accounts
        self.repository = repository
        self.destinations = [
            account
            for account in accounts
            if account["account_type"] != AccountType.RESOURCE_BANK.value
        ]
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.destination_input = QComboBox()
        for account in self.destinations:
            self.destination_input.addItem(account["name"], account["id"])
        self.resource_input = QComboBox()
        self.resources = list(ResourceType)
        for resource in self.resources:
            self.resource_input.addItem(resource.value.title())
        self.required_input = QSpinBox()
        self.required_input.setRange(0, 2_000_000_000)
        self.required_input.setGroupSeparatorShown(True)
        form.addRow("Destination account", self.destination_input)
        form.addRow("Resource", self.resource_input)
        form.addRow("Required total", self.required_input)
        layout.addLayout(form)
        calculate_button = QPushButton("Calculate plan")
        calculate_button.setObjectName("primaryButton")
        calculate_button.clicked.connect(self._calculate)
        layout.addWidget(calculate_button)
        self.result = QLabel("A suggested plan will appear here. No in-game transfers are made.")
        self.result.setWordWrap(True)
        self.result.setStyleSheet(
            f"background: white; border: 1px solid {COLORS['border']}; "
            "border-radius: 8px; padding: 14px;"
        )
        layout.addWidget(self.result)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _calculate(self) -> None:
        destination_id = self.destination_input.currentData()
        resource_type = self.resources[self.resource_input.currentIndex()]
        destination_balances = self.repository.list_for_account(destination_id)
        current_quantity = next(
            (
                row["quantity"]
                for row in destination_balances
                if row["resource_type"] == resource_type.value
            ),
            0,
        )
        banks: list[BankAvailability] = []
        for account in self.accounts:
            if (
                account["account_type"] == AccountType.RESOURCE_BANK.value
                and account["parent_account_id"] == destination_id
            ):
                bank_balances = self.repository.list_for_account(account["id"])
                balance = next(
                    (
                        row
                        for row in bank_balances
                        if row["resource_type"] == resource_type.value
                    ),
                    None,
                )
                if balance is not None:
                    banks.append(
                        BankAvailability(
                            account_id=account["id"],
                            account_name=account["name"],
                            quantity=balance["quantity"],
                            reserve_quantity=balance["reserve_quantity"],
                        )
                    )

        allocations, shortfall = suggest_bank_allocations(
            self.required_input.value(),
            current_quantity,
            banks,
        )
        if not allocations and not shortfall:
            summary = "The destination already meets this requirement."
        elif not allocations:
            summary = "No linked bank has available balance for this resource."
        else:
            summary = "\n".join(
                f"• {allocation.account_name}: {allocation.quantity:,}"
                for allocation in allocations
            )
        if shortfall:
            summary += f"\n\nStill needed: {shortfall:,}"
        summary += "\n\nThis is a manual transfer plan only."
        self.result.setText(summary)


class DailyTaskDialog(QDialog):
    def __init__(
        self, accounts: list[sqlite3.Row], parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Add daily task")
        self.setMinimumWidth(390)
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.account_input = QComboBox()
        for account in accounts:
            self.account_input.addItem(account["name"], account["id"])
        self.name_input = QLineEdit()
        self.name_input.setPlaceholderText("e.g. Complete daily quests")
        self.reset_input = QTimeEdit(QTime(0, 0))
        self.reset_input.setDisplayFormat("HH:mm")
        form.addRow("Account", self.account_input)
        form.addRow("Task", self.name_input)
        form.addRow("Daily reset time", self.reset_input)
        layout.addLayout(form)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Save
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def task(self) -> DailyTaskCreate:
        reset = self.reset_input.time()
        return DailyTaskCreate(
            account_id=self.account_input.currentData(),
            task_name=self.name_input.text().strip(),
            reset_time=time(reset.hour(), reset.minute()),
        )


class EventDialog(QDialog):
    def __init__(
        self, accounts: list[sqlite3.Row], parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Add event")
        self.setMinimumWidth(430)
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.account_input = QComboBox()
        for account in accounts:
            self.account_input.addItem(account["name"], account["id"])
        self.name_input = QLineEdit()
        self.name_input.setPlaceholderText("e.g. Labyrinth event")
        self.start_input = QDateTimeEdit(QDateTime.currentDateTime())
        self.start_input.setCalendarPopup(True)
        self.start_input.setDisplayFormat("MMM d, yyyy  h:mm AP")
        self.end_input = QDateTimeEdit(QDateTime.currentDateTime().addSecs(3600))
        self.end_input.setCalendarPopup(True)
        self.end_input.setDisplayFormat("MMM d, yyyy  h:mm AP")
        self.free_attempt_input = QCheckBox("I confirmed a free attempt is available")
        self.notes_input = QLineEdit()
        self.notes_input.setPlaceholderText("Optional")
        form.addRow("Account", self.account_input)
        form.addRow("Event", self.name_input)
        form.addRow("Starts", self.start_input)
        form.addRow("Ends", self.end_input)
        form.addRow("", self.free_attempt_input)
        form.addRow("Notes", self.notes_input)
        layout.addLayout(form)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Save
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def event(self) -> EventCreate:
        return EventCreate(
            account_id=self.account_input.currentData(),
            event_name=self.name_input.text().strip(),
            start_time=datetime.fromtimestamp(
                self.start_input.dateTime().toSecsSinceEpoch(), tz=timezone.utc
            ),
            end_time=datetime.fromtimestamp(
                self.end_input.dateTime().toSecsSinceEpoch(), tz=timezone.utc
            ),
            free_attempt_confirmed=self.free_attempt_input.isChecked(),
            notes=self.notes_input.text().strip() or None,
        )


class MainWindow(QMainWindow):
    def __init__(self, database_path: Path | None = None) -> None:
        super().__init__()
        self.setWindowTitle("Lords Mobile Companion")
        self.resize(1240, 800)
        self.setMinimumSize(980, 650)
        self.database_path = database_path or application_database_path()
        self.connection = connect_database(self.database_path)
        initialize_database(self.connection)
        compact_setting = self.connection.execute(
            "SELECT value FROM settings WHERE key = 'compact_mode'"
        ).fetchone()
        self.compact_mode = compact_setting is not None and compact_setting[0] == "1"
        self.account_repository = AccountRepository(self.connection)
        self.activity_repository = ActivityRepository(self.connection)
        self.resource_repository = ResourceRepository(self.connection)
        self.daily_task_repository = DailyTaskRepository(self.connection)
        self.event_repository = EventRepository(self.connection)
        self.notification_repository = NotificationRepository(self.connection)
        self.task_scheduler = WindowsTaskScheduler(self.database_path)
        self._build_shell()
        self._apply_compact_mode()
        self.statusBar().showMessage("Offline mode  ·  Your data is stored locally")
        self.notification_timer = QTimer(self)
        self.notification_timer.setSingleShot(True)
        self.notification_timer.timeout.connect(self.deliver_due_notifications)
        self.tray_icon = QSystemTrayIcon(self)
        self.tray_icon.setIcon(
            self.style().standardIcon(QStyle.StandardPixmap.SP_MessageBoxInformation)
        )
        self.tray_icon.setToolTip("Lords Mobile Companion")
        self.tray_icon.messageClicked.connect(lambda: self.show_page(7))
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray_icon.show()
        self.refresh_timer = QTimer(self)
        self.refresh_timer.setInterval(60_000)
        self.refresh_timer.timeout.connect(self.refresh)
        self.refresh_timer.start()
        self.show_page(0)
        self._update_notification_schedule()
        if self._background_notifications_enabled():
            try:
                self._sync_task_scheduler()
            except (OSError, RuntimeError, subprocess.TimeoutExpired) as error:
                self.statusBar().showMessage(
                    f"Background notifications unavailable: {error}",
                    15000,
                )

    def _build_shell(self) -> None:
        root = QWidget()
        root_layout = QHBoxLayout(root)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)
        self.setCentralWidget(root)

        sidebar = QWidget()
        sidebar.setFixedWidth(220)
        sidebar.setStyleSheet(f"background-color: {COLORS['sidebar']};")
        side_layout = QVBoxLayout(sidebar)
        side_layout.setContentsMargins(14, 22, 14, 18)
        side_layout.setSpacing(8)
        brand = QLabel("LM  COMPANION")
        brand.setStyleSheet("color: white; font-size: 14pt; font-weight: 700; padding: 8px 10px 22px;")
        side_layout.addWidget(brand)
        self.nav_buttons: list[QPushButton] = []
        for index, label in enumerate(
            [
                "Dashboard",
                "Activity timeline",
                "Accounts",
                "Resources",
                "Gathering",
                "Daily & events",
                "Data & backups",
                "Notifications",
            ]
        ):
            button = QPushButton(label)
            button.setObjectName("navButton")
            button.setProperty("active", index == 0)
            button.clicked.connect(lambda checked=False, i=index: self.show_page(i))
            self.nav_buttons.append(button)
            side_layout.addWidget(button)
        side_layout.addStretch()
        offline = QLabel("LOCAL & OFFLINE")
        offline.setStyleSheet("color: #91A5B2; font-size: 8pt; font-weight: 700; padding: 8px 10px;")
        side_layout.addWidget(offline)
        root_layout.addWidget(sidebar)

        content = QWidget()
        content.setStyleSheet(f"background-color: {COLORS['background']};")
        content_layout = QVBoxLayout(content)
        self.content_layout = content_layout
        content_layout.setContentsMargins(32, 24, 32, 28)
        content_layout.setSpacing(18)
        topbar = QHBoxLayout()
        self.page_title = QLabel("Dashboard")
        self.page_title.setObjectName("pageTitle")
        topbar.addWidget(self.page_title)
        topbar.addStretch()
        self.add_activity_button = QPushButton("＋  Add activity")
        self.add_activity_button.setObjectName("primaryButton")
        self.add_activity_button.clicked.connect(self.add_activity)
        self.add_account_button = QPushButton("＋  Add account")
        self.add_account_button.clicked.connect(self.add_account)
        self.add_resource_button = QPushButton("＋  Update balance")
        self.add_resource_button.clicked.connect(self.update_resource_balance)
        self.plan_allocation_button = QPushButton("Plan allocation")
        self.plan_allocation_button.clicked.connect(self.plan_resource_allocation)
        self.add_task_button = QPushButton("＋  Add task")
        self.add_task_button.clicked.connect(self.add_daily_task)
        self.add_event_button = QPushButton("＋  Add event")
        self.add_event_button.clicked.connect(self.add_event)
        topbar.addWidget(self.add_activity_button)
        topbar.addWidget(self.add_account_button)
        topbar.addWidget(self.add_resource_button)
        topbar.addWidget(self.plan_allocation_button)
        topbar.addWidget(self.add_task_button)
        topbar.addWidget(self.add_event_button)
        content_layout.addLayout(topbar)
        self.pages = QStackedWidget()
        self.pages.addWidget(self._build_dashboard_page())
        self.pages.addWidget(self._build_timeline_page())
        self.pages.addWidget(self._build_accounts_page())
        self.pages.addWidget(self._build_resources_page())
        self.pages.addWidget(self._build_gathering_page())
        self.pages.addWidget(self._build_schedule_page())
        self.pages.addWidget(self._build_data_page())
        self.pages.addWidget(self._build_notifications_page())
        content_layout.addWidget(self.pages, 1)
        root_layout.addWidget(content, 1)
        self.add_activity_button.setEnabled(False)
        self.add_resource_button.setEnabled(False)
        self.plan_allocation_button.setEnabled(False)
        self.add_task_button.setVisible(False)
        self.add_event_button.setVisible(False)

    def _build_dashboard_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(16)
        self.subtitle = QLabel("")
        self.subtitle.setObjectName("pageSubtitle")
        layout.addWidget(self.subtitle)
        metrics = QHBoxLayout()
        metrics.setSpacing(14)
        self.account_metric = MetricCard("Accounts")
        self.active_metric = MetricCard("Active timers")
        self.overdue_metric = MetricCard("Need attention")
        metrics.addWidget(self.account_metric)
        metrics.addWidget(self.active_metric)
        metrics.addWidget(self.overdue_metric)
        layout.addLayout(metrics)
        panel = QFrame()
        panel.setObjectName("panel")
        panel_layout = QVBoxLayout(panel)
        panel_layout.setContentsMargins(18, 16, 18, 18)
        header = QHBoxLayout()
        title = QLabel("Coming up")
        title.setStyleSheet("font-size: 13pt; font-weight: 700;")
        header.addWidget(title)
        header.addStretch()
        all_button = QPushButton("View timeline")
        all_button.clicked.connect(lambda: self.show_page(1))
        header.addWidget(all_button)
        panel_layout.addLayout(header)
        self.dashboard_table = self._make_activity_table()
        self.dashboard_empty = self._empty_state(
            "Nothing scheduled yet",
            "Add an activity to see its completion time and countdown here.",
        )
        panel_layout.addWidget(self.dashboard_empty)
        panel_layout.addWidget(self.dashboard_table)
        layout.addWidget(panel, 1)
        return page

    def _build_timeline_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        header = QHBoxLayout()
        description = QLabel("All active timers across your accounts, ordered by expected completion.")
        description.setObjectName("pageSubtitle")
        header.addWidget(description)
        header.addStretch()
        self.account_filter = QComboBox()
        self.account_filter.addItem("All accounts", None)
        self.account_filter.currentIndexChanged.connect(self.refresh)
        header.addWidget(self.account_filter)
        self.activity_status_filter = QComboBox()
        self.activity_status_filter.addItem("Active", "active")
        self.activity_status_filter.addItem("History", "history")
        self.activity_status_filter.currentIndexChanged.connect(self.refresh)
        header.addWidget(self.activity_status_filter)
        self.activity_type_filter = QComboBox()
        self.activity_type_filter.addItem("All types", None)
        for activity_type in ActivityType:
            self.activity_type_filter.addItem(
                ACTIVITY_LABELS[activity_type], activity_type.value
            )
        self.activity_type_filter.currentIndexChanged.connect(self.refresh)
        header.addWidget(self.activity_type_filter)
        self.complete_button = QPushButton("Mark complete")
        self.complete_button.clicked.connect(self.mark_selected_complete)
        header.addWidget(self.complete_button)
        self.edit_activity_button = QPushButton("Edit timer")
        self.edit_activity_button.clicked.connect(self.edit_selected_activity)
        header.addWidget(self.edit_activity_button)
        self.cancel_activity_button = QPushButton("Cancel timer")
        self.cancel_activity_button.clicked.connect(self.cancel_selected_activity)
        header.addWidget(self.cancel_activity_button)
        layout.addLayout(header)
        panel = QFrame()
        panel.setObjectName("panel")
        panel_layout = QVBoxLayout(panel)
        panel_layout.setContentsMargins(14, 14, 14, 14)
        self.timeline_table = self._make_activity_table()
        self.timeline_empty = self._empty_state(
            "No active timers",
            "Add a timer to track activity across your accounts.",
        )
        panel_layout.addWidget(self.timeline_empty)
        panel_layout.addWidget(self.timeline_table)
        layout.addWidget(panel, 1)
        return page

    def _build_accounts_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        description = QLabel("Keep each game account organized independently on this device.")
        description.setObjectName("pageSubtitle")
        layout.addWidget(description)
        panel = QFrame()
        panel.setObjectName("panel")
        panel_layout = QVBoxLayout(panel)
        panel_layout.setContentsMargins(14, 14, 14, 14)
        self.view_account_button = QPushButton("View selected account")
        self.view_account_button.setEnabled(False)
        self.view_account_button.clicked.connect(self.view_selected_account)
        panel_layout.addWidget(
            self.view_account_button, alignment=Qt.AlignmentFlag.AlignLeft
        )
        self.accounts_table = QTableWidget(0, 5)
        self.accounts_table.setHorizontalHeaderLabels(
            ["Account", "Type", "Kingdom", "Player ID", "Linked to"]
        )
        self._configure_table(self.accounts_table)
        self.accounts_table.horizontalHeader().setStretchLastSection(True)
        self.accounts_table.itemSelectionChanged.connect(
            lambda: self.view_account_button.setEnabled(
                bool(self.accounts_table.selectedItems())
            )
        )
        self.accounts_table.itemDoubleClicked.connect(
            lambda _item: self.view_selected_account()
        )
        self.accounts_empty = self._empty_state(
            "No accounts yet",
            "Add your main account or a resource bank to get started.",
        )
        panel_layout.addWidget(self.accounts_empty)
        panel_layout.addWidget(self.accounts_table)
        layout.addWidget(panel, 1)
        return page

    def _build_resources_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        header = QHBoxLayout()
        description = QLabel(
            "Track balances and protected reserves for each account. Values stay on this device."
        )
        description.setObjectName("pageSubtitle")
        header.addWidget(description)
        header.addStretch()
        self.resource_filter = QComboBox()
        self.resource_filter.currentIndexChanged.connect(self.refresh)
        header.addWidget(self.resource_filter)
        layout.addLayout(header)
        panel = QFrame()
        panel.setObjectName("panel")
        panel_layout = QVBoxLayout(panel)
        panel_layout.setContentsMargins(14, 14, 14, 14)
        self.resources_table = QTableWidget(0, 5)
        self.resources_table.setHorizontalHeaderLabels(
            ["Resource", "Current balance", "Reserve", "Available", "Last updated"]
        )
        self._configure_table(self.resources_table)
        self.resources_table.horizontalHeader().setStretchLastSection(True)
        self.resources_empty = self._empty_state(
            "Choose an account",
            "Select an account above to view or record its resource balances.",
        )
        panel_layout.addWidget(self.resources_empty)
        panel_layout.addWidget(self.resources_table)
        layout.addWidget(panel, 1)
        return page

    def _build_gathering_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        header = QHBoxLayout()
        description = QLabel(
            "Compare recorded marches by estimated resources gathered per hour."
        )
        description.setObjectName("pageSubtitle")
        header.addWidget(description)
        header.addStretch()
        self.gathering_filter = QComboBox()
        self.gathering_filter.addItem("All resources", None)
        for resource_type in ResourceType:
            self.gathering_filter.addItem(resource_type.value.title(), resource_type.value)
        self.gathering_filter.currentIndexChanged.connect(self.refresh)
        header.addWidget(self.gathering_filter)
        layout.addLayout(header)
        panel = QFrame()
        panel.setObjectName("panel")
        panel_layout = QVBoxLayout(panel)
        panel_layout.setContentsMargins(14, 14, 14, 14)
        self.gathering_table = QTableWidget(0, 8)
        self.gathering_table.setHorizontalHeaderLabels(
            [
                "March",
                "Account",
                "Resource",
                "Tile",
                "Expected yield",
                "Total time",
                "Efficiency / hour",
                "Return",
            ]
        )
        self._configure_table(self.gathering_table)
        self.gathering_table.horizontalHeader().setStretchLastSection(True)
        self.gathering_empty = self._empty_state(
            "No active gathering marches",
            "Add a gathering activity with its travel, gather, and yield details to compare marches.",
        )
        panel_layout.addWidget(self.gathering_empty)
        panel_layout.addWidget(self.gathering_table)
        layout.addWidget(panel, 1)
        return page

    def _build_schedule_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        header = QHBoxLayout()
        description = QLabel(
            "Track manually configured recurring tasks and event windows for each account."
        )
        description.setObjectName("pageSubtitle")
        header.addWidget(description)
        header.addStretch()
        self.schedule_account_filter = QComboBox()
        self.schedule_account_filter.addItem("All accounts", None)
        self.schedule_account_filter.currentIndexChanged.connect(self.refresh)
        header.addWidget(self.schedule_account_filter)
        layout.addLayout(header)

        task_panel = QFrame()
        task_panel.setObjectName("panel")
        task_layout = QVBoxLayout(task_panel)
        task_layout.setContentsMargins(14, 12, 14, 14)
        task_header = QHBoxLayout()
        task_title = QLabel("Daily tasks")
        task_title.setStyleSheet("font-size: 13pt; font-weight: 700;")
        task_header.addWidget(task_title)
        task_header.addStretch()
        self.complete_task_button = QPushButton("Mark complete")
        self.complete_task_button.clicked.connect(self.mark_selected_task_complete)
        task_header.addWidget(self.complete_task_button)
        task_layout.addLayout(task_header)
        self.daily_tasks_table = QTableWidget(0, 4)
        self.daily_tasks_table.setHorizontalHeaderLabels(
            ["Task", "Account", "Reset time", "Today's status"]
        )
        self._configure_table(self.daily_tasks_table)
        self.daily_tasks_table.setMinimumHeight(190)
        self.daily_tasks_table.horizontalHeader().setStretchLastSection(True)
        self.daily_tasks_empty = self._empty_state(
            "No daily tasks yet", "Add recurring tasks with an account-specific reset time."
        )
        self.daily_tasks_empty.setMinimumHeight(90)
        task_layout.addWidget(self.daily_tasks_empty)
        task_layout.addWidget(self.daily_tasks_table)
        layout.addWidget(task_panel, 1)

        event_panel = QFrame()
        event_panel.setObjectName("panel")
        event_layout = QVBoxLayout(event_panel)
        event_layout.setContentsMargins(14, 12, 14, 14)
        event_header = QHBoxLayout()
        event_title = QLabel("Events")
        event_title.setStyleSheet("font-size: 13pt; font-weight: 700;")
        event_header.addWidget(event_title)
        event_header.addStretch()
        event_layout.addLayout(event_header)
        self.events_table = QTableWidget(0, 6)
        self.events_table.setHorizontalHeaderLabels(
            ["Event", "Account", "Starts", "Ends", "Status", "Free attempt"]
        )
        self._configure_table(self.events_table)
        self.events_table.setMinimumHeight(190)
        self.events_table.horizontalHeader().setStretchLastSection(True)
        self.events_empty = self._empty_state(
            "No events scheduled", "Add an event to keep its start and end times visible."
        )
        self.events_empty.setMinimumHeight(90)
        event_layout.addWidget(self.events_empty)
        event_layout.addWidget(self.events_table)
        layout.addWidget(event_panel, 1)
        return page

    def _build_data_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        description = QLabel(
            "Create a local database backup or restore a previously saved companion database."
        )
        description.setObjectName("pageSubtitle")
        layout.addWidget(description)
        panel = QFrame()
        panel.setObjectName("panel")
        panel_layout = QVBoxLayout(panel)
        panel_layout.setContentsMargins(24, 22, 24, 24)
        panel_layout.setSpacing(14)
        title = QLabel("Local data")
        title.setStyleSheet("font-size: 15pt; font-weight: 700;")
        panel_layout.addWidget(title)
        self.database_location_label = QLabel(str(self.database_path))
        self.database_location_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self.database_location_label.setWordWrap(True)
        self.database_location_label.setStyleSheet(f"color: {COLORS['muted']};")
        panel_layout.addWidget(self.database_location_label)
        backup_button = QPushButton("Create backup")
        backup_button.clicked.connect(self.create_backup)
        panel_layout.addWidget(backup_button, alignment=Qt.AlignmentFlag.AlignLeft)
        restore_button = QPushButton("Restore from backup")
        restore_button.clicked.connect(self.restore_backup)
        panel_layout.addWidget(restore_button, alignment=Qt.AlignmentFlag.AlignLeft)
        self.compact_layout_checkbox = QCheckBox("Use compact layout")
        self.compact_layout_checkbox.setChecked(self.compact_mode)
        self.compact_layout_checkbox.stateChanged.connect(self.set_compact_mode)
        panel_layout.addWidget(
            self.compact_layout_checkbox, alignment=Qt.AlignmentFlag.AlignLeft
        )
        panel_layout.addStretch()
        layout.addWidget(panel, 1)
        return page

    def _build_notifications_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        description = QLabel(
            "Choose how early to be reminded. Snooze or acknowledge delivered alerts here."
        )
        description.setObjectName("pageSubtitle")
        layout.addWidget(description)
        panel = QFrame()
        panel.setObjectName("panel")
        panel_layout = QVBoxLayout(panel)
        panel_layout.setContentsMargins(14, 14, 14, 14)
        controls = QHBoxLayout()
        self.acknowledge_notification_button = QPushButton("Acknowledge")
        self.acknowledge_notification_button.clicked.connect(
            self.acknowledge_selected_notification
        )
        self.snooze_notification_button = QPushButton("Snooze 10 minutes")
        self.snooze_notification_button.clicked.connect(
            self.snooze_selected_notification
        )
        self.background_notifications_button = QPushButton()
        self.background_notifications_button.clicked.connect(
            self.toggle_background_notifications
        )
        controls.addWidget(self.acknowledge_notification_button)
        controls.addWidget(self.snooze_notification_button)
        controls.addWidget(QLabel("Lead time"))
        self.notification_lead_time_input = QSpinBox()
        self.notification_lead_time_input.setRange(0, 1440)
        self.notification_lead_time_input.setSingleStep(5)
        self.notification_lead_time_input.setSuffix(" min")
        self.notification_lead_time_input.setValue(
            self.notification_repository.lead_time_minutes()
        )
        controls.addWidget(self.notification_lead_time_input)
        self.save_lead_time_button = QPushButton("Save")
        self.save_lead_time_button.clicked.connect(self.save_notification_lead_time)
        controls.addWidget(self.save_lead_time_button)
        controls.addStretch()
        controls.addWidget(self.background_notifications_button)
        panel_layout.addLayout(controls)
        self.notifications_table = QTableWidget(0, 5)
        self.notifications_table.setHorizontalHeaderLabels(
            ["Activity", "Account", "Scheduled", "Status", "Last delivered"]
        )
        self._configure_table(self.notifications_table)
        self.notifications_table.horizontalHeader().setStretchLastSection(True)
        self.notifications_empty = self._empty_state(
            "No notifications scheduled",
            "Add an activity to create a completion reminder.",
        )
        panel_layout.addWidget(self.notifications_empty)
        panel_layout.addWidget(self.notifications_table)
        layout.addWidget(panel, 1)
        return page

    def _make_activity_table(self) -> QTableWidget:
        table = QTableWidget(0, 5)
        table.setHorizontalHeaderLabels(
            ["Activity", "Account", "Type", "Completes", "Time left / status"]
        )
        self._configure_table(table)
        table.horizontalHeader().setStretchLastSection(True)
        return table

    @staticmethod
    def _empty_state(title: str, message: str) -> QLabel:
        label = QLabel(f"{title}\n{message}")
        label.setObjectName("emptyState")
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        label.setMinimumHeight(140)
        return label

    @staticmethod
    def _configure_table(table: QTableWidget) -> None:
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        table.verticalHeader().setVisible(False)
        table.setAlternatingRowColors(False)
        table.setShowGrid(False)
        table.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignLeft)
        table.setMinimumHeight(300)

    def show_page(self, index: int) -> None:
        self.pages.setCurrentIndex(index)
        titles = [
            "Dashboard",
            "Activity timeline",
            "Accounts",
            "Resources",
            "Gathering",
            "Daily & events",
            "Data & backups",
            "Notifications",
        ]
        self.page_title.setText(titles[index])
        for button_index, button in enumerate(self.nav_buttons):
            button.setProperty("active", button_index == index)
            button.style().unpolish(button)
            button.style().polish(button)
        self.add_activity_button.setVisible(index in (0, 1, 4))
        self.add_account_button.setVisible(index == 2 or not self.account_repository.list_all())
        self.add_resource_button.setVisible(index == 3)
        self.plan_allocation_button.setVisible(index == 3)
        self.add_task_button.setVisible(index == 5)
        self.add_event_button.setVisible(index == 5)
        self.refresh()

    def refresh(self, *_args: object) -> None:
        accounts = self.account_repository.list_all()
        all_activities = self.activity_repository.list_active()
        now = datetime.now(timezone.utc)
        overdue = sum(
            datetime.fromisoformat(row["expected_completion"]) <= now
            for row in all_activities
        )
        self.account_metric.set_value(str(len(accounts)))
        self.active_metric.set_value(str(len(all_activities)))
        self.overdue_metric.set_value(str(overdue))
        self.subtitle.setText(datetime.now().astimezone().strftime("%A, %B %d, %Y"))
        upcoming = all_activities[:7]
        self._populate_activity_table(self.dashboard_table, upcoming, now)
        self.dashboard_empty.setVisible(not upcoming)
        self.dashboard_table.setVisible(bool(upcoming))

        selected_account_id = self.account_filter.currentData() if hasattr(self, "account_filter") else None
        self.account_filter.blockSignals(True)
        self.account_filter.clear()
        self.account_filter.addItem("All accounts", None)
        for account in accounts:
            self.account_filter.addItem(account["name"], account["id"])
        selected_index = self.account_filter.findData(selected_account_id)
        if selected_index >= 0:
            self.account_filter.setCurrentIndex(selected_index)
        self.account_filter.blockSignals(False)
        filter_id = self.account_filter.currentData()
        status_filter = self.activity_status_filter.currentData()
        activity_type = self.activity_type_filter.currentData()
        timeline_rows = (
            all_activities
            if status_filter == "active"
            else [
                row
                for row in self.activity_repository.list_all()
                if row["status"] != "active"
            ]
        )
        filtered = [
            row for row in timeline_rows
            if (filter_id is None or row["account_id"] == filter_id)
            and (activity_type is None or row["activity_type"] == activity_type)
        ]
        self._populate_activity_table(self.timeline_table, filtered, now)
        self.timeline_empty.setVisible(not filtered)
        self.timeline_table.setVisible(bool(filtered))
        self._populate_accounts_table(accounts)
        self.accounts_empty.setVisible(not accounts)
        self.accounts_table.setVisible(bool(accounts))
        if not accounts:
            self.view_account_button.setEnabled(False)
        self._refresh_resource_filter(accounts)
        self._refresh_schedule_account_filter(accounts)
        self.add_activity_button.setEnabled(bool(accounts))
        self.add_resource_button.setEnabled(bool(accounts))
        self.plan_allocation_button.setEnabled(
            any(account["account_type"] != AccountType.RESOURCE_BANK.value for account in accounts)
        )
        active_timeline = (
            self.pages.currentIndex() == 1
            and self.activity_status_filter.currentData() == "active"
        )
        self.complete_button.setEnabled(active_timeline)
        self.edit_activity_button.setEnabled(active_timeline)
        self.cancel_activity_button.setEnabled(
            active_timeline
        )
        self.complete_task_button.setEnabled(self.pages.currentIndex() == 5)
        gathering_resource_value = self.gathering_filter.currentData()
        self._populate_gathering_table(
            self.activity_repository.list_gathering_active(),
            ResourceType(gathering_resource_value) if gathering_resource_value else None,
        )
        selected_schedule_account = self.schedule_account_filter.currentData()
        task_rows = self.daily_task_repository.list_all(selected_schedule_account)
        self._populate_daily_tasks(task_rows, now)
        event_rows = self.event_repository.list_all()
        if selected_schedule_account is not None:
            event_rows = [
                event
                for event in event_rows
                if event["account_id"] == selected_schedule_account
            ]
        self._populate_events(event_rows, now)
        notifications = self.notification_repository.list_recent()
        self._populate_notifications(notifications)
        self.background_notifications_button.setText(
            "Disable background reminders"
            if self._background_notifications_enabled()
            else "Enable background reminders"
        )
        if not accounts:
            self.dashboard_table.setRowCount(0)
            self.resources_table.setRowCount(0)
            self.resources_empty.setText(
                "No accounts yet\nAdd an account before recording resources."
            )
            self.resources_empty.show()
            self.resources_table.hide()
        else:
            resource_account_id = self.resource_filter.currentData()
            if resource_account_id is not None:
                balances = self.resource_repository.list_for_account(resource_account_id)
                self._populate_resources_table(balances)
                self.resources_empty.setText(
                    "No balances recorded\nUpdate a balance to start tracking this account's resources."
                )
                self.resources_empty.setVisible(not balances)
                self.resources_table.setVisible(bool(balances))
            else:
                self.resources_table.setRowCount(0)
                self.resources_empty.setText(
                    "Choose an account\nSelect an account above to view or record its resource balances."
                )
                self.resources_empty.show()
                self.resources_table.hide()

    def _refresh_schedule_account_filter(self, accounts: list[sqlite3.Row]) -> None:
        selected_id = self.schedule_account_filter.currentData()
        self.schedule_account_filter.blockSignals(True)
        self.schedule_account_filter.clear()
        self.schedule_account_filter.addItem("All accounts", None)
        for account in accounts:
            self.schedule_account_filter.addItem(account["name"], account["id"])
        selected_index = self.schedule_account_filter.findData(selected_id)
        if selected_index >= 0:
            self.schedule_account_filter.setCurrentIndex(selected_index)
        self.schedule_account_filter.blockSignals(False)

    def _refresh_resource_filter(self, accounts: list[sqlite3.Row]) -> None:
        selected_id = self.resource_filter.currentData()
        self.resource_filter.blockSignals(True)
        self.resource_filter.clear()
        self.resource_filter.addItem("Select account", None)
        for account in accounts:
            self.resource_filter.addItem(account["name"], account["id"])
        selected_index = self.resource_filter.findData(selected_id)
        if selected_index >= 0:
            self.resource_filter.setCurrentIndex(selected_index)
        elif accounts:
            self.resource_filter.setCurrentIndex(0)
        self.resource_filter.blockSignals(False)

    def _populate_resources_table(self, balances: list[sqlite3.Row]) -> None:
        self.resources_table.setRowCount(len(balances))
        for row_index, balance in enumerate(balances):
            quantity = balance["quantity"]
            reserve = balance["reserve_quantity"]
            values = [
                balance["resource_type"].title(),
                f"{quantity:,}",
                f"{reserve:,}",
                f"{max(0, quantity - reserve):,}",
                datetime.fromisoformat(balance["recorded_at"])
                .replace(tzinfo=timezone.utc)
                .astimezone()
                .strftime("%b %d, %I:%M %p"),
            ]
            for column, value in enumerate(values):
                self.resources_table.setItem(
                    row_index, column, QTableWidgetItem(value)
                )
        self.resources_table.resizeColumnsToContents()

    def _populate_activity_table(
        self,
        table: QTableWidget,
        activities: list[sqlite3.Row],
        now: datetime,
    ) -> None:
        table.setRowCount(len(activities))
        for row_index, activity in enumerate(activities):
            completion = datetime.fromisoformat(activity["expected_completion"])
            remaining = calculate_remaining(completion, now)
            status = activity["status"]
            is_overdue = status == "active" and remaining.total_seconds() <= 0
            time_or_status = (
                "Completed"
                if status == "completed"
                else "Cancelled"
                if status == "cancelled"
                else "Overdue"
                if is_overdue
                else self._format_duration(remaining.total_seconds())
            )
            values = [
                activity["activity_name"],
                activity["account_name"],
                ACTIVITY_LABELS.get(ActivityType(activity["activity_type"]), "Activity"),
                completion.astimezone().strftime("%b %d, %I:%M %p"),
                time_or_status,
            ]
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                if column == 4 and is_overdue:
                    item.setForeground(Qt.GlobalColor.darkRed)
                if column == 0:
                    item.setData(Qt.ItemDataRole.UserRole, activity["id"])
                table.setItem(row_index, column, item)
        table.resizeColumnsToContents()

    def _populate_accounts_table(self, accounts: list[sqlite3.Row]) -> None:
        self.accounts_table.setRowCount(len(accounts))
        for row_index, account in enumerate(accounts):
            account_name = account["name"]
            if account["is_primary"]:
                account_name += "  ·  Primary"
            values = [
                account_name,
                ACCOUNT_LABELS.get(AccountType(account["account_type"]), "Custom"),
                account["kingdom"] or "—",
                account["player_id"] or "—",
                account["parent_name"] or "—",
            ]
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                if column == 0:
                    item.setData(Qt.ItemDataRole.UserRole, account["id"])
                self.accounts_table.setItem(row_index, column, item)
        self.accounts_table.resizeColumnsToContents()

    def _populate_gathering_table(
        self,
        marches: list[sqlite3.Row],
        required_resource: ResourceType | None,
    ) -> None:
        options = [
            GatheringOption(
                activity_id=march["id"],
                activity_name=march["activity_name"],
                resource_type=ResourceType(march["resource_type"]),
                tile_level=march["tile_level"],
                expected_quantity=march["expected_quantity"],
                outbound_travel_seconds=march["outbound_travel_seconds"],
                gathering_duration_seconds=march["gathering_duration_seconds"],
                return_travel_seconds=march["return_travel_seconds"],
            )
            for march in marches
        ]
        ranked = rank_gathering_options(options, required_resource)
        self.gathering_table.setRowCount(len(ranked))
        by_id = {march["id"]: march for march in marches}
        for row_index, option in enumerate(ranked):
            march = by_id[option.activity_id]
            completion = datetime.fromisoformat(march["expected_completion"])
            values = [
                option.activity_name,
                march["account_name"],
                option.resource_type.value.title(),
                str(option.tile_level),
                f"{option.expected_quantity:,}",
                self._format_duration(option.total_duration_seconds),
                f"{gathering_efficiency(option.expected_quantity, option.total_duration_seconds) * 3600:,.0f}",
                completion.astimezone().strftime("%b %d, %I:%M %p"),
            ]
            for column, value in enumerate(values):
                self.gathering_table.setItem(
                    row_index, column, QTableWidgetItem(value)
                )
        self.gathering_empty.setVisible(not ranked)
        self.gathering_table.setVisible(bool(ranked))
        self.gathering_table.resizeColumnsToContents()

    def _populate_daily_tasks(
        self,
        tasks: list[sqlite3.Row],
        now: datetime,
    ) -> None:
        self.daily_tasks_table.setRowCount(len(tasks))
        local_now = now.astimezone()
        for row_index, task in enumerate(tasks):
            cycle_date = reset_cycle_date(
                local_now,
                time.fromisoformat(task["reset_time"]),
            ).isoformat()
            completed = task["completion_date"] == cycle_date
            values = [
                task["task_name"],
                task["account_name"],
                task["reset_time"],
                "Done" if completed else "Pending",
            ]
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                if column == 0:
                    item.setData(Qt.ItemDataRole.UserRole, task["id"])
                    item.setData(Qt.ItemDataRole.UserRole + 1, cycle_date)
                if column == 3 and not completed:
                    item.setForeground(Qt.GlobalColor.darkRed)
                self.daily_tasks_table.setItem(row_index, column, item)
        self.daily_tasks_empty.setVisible(not tasks)
        self.daily_tasks_table.setVisible(bool(tasks))
        self.daily_tasks_table.resizeColumnsToContents()

    def _populate_events(self, events: list[sqlite3.Row], now: datetime) -> None:
        self.events_table.setRowCount(len(events))
        for row_index, event in enumerate(events):
            starts = datetime.fromisoformat(event["start_time"])
            ends = datetime.fromisoformat(event["end_time"])
            if now < starts:
                status = "Upcoming"
            elif now < ends:
                status = "In progress"
            else:
                status = "Ended"
            values = [
                event["event_name"],
                event["account_name"],
                starts.astimezone().strftime("%b %d, %I:%M %p"),
                ends.astimezone().strftime("%b %d, %I:%M %p"),
                status,
                "Confirmed" if event["free_attempt_confirmed"] else "Not confirmed",
            ]
            for column, value in enumerate(values):
                self.events_table.setItem(
                    row_index, column, QTableWidgetItem(value)
                )
        self.events_empty.setVisible(not events)
        self.events_table.setVisible(bool(events))
        self.events_table.resizeColumnsToContents()

    def _populate_notifications(self, notifications: list[sqlite3.Row]) -> None:
        self.notifications_table.setRowCount(len(notifications))
        for row_index, notification in enumerate(notifications):
            scheduled = datetime.fromisoformat(notification["scheduled_at"])
            delivered_at = notification["delivered_at"]
            values = [
                notification["activity_name"],
                notification["account_name"],
                scheduled.astimezone().strftime("%b %d, %I:%M %p"),
                notification["status"].title(),
                (
                    datetime.fromisoformat(delivered_at)
                    .astimezone()
                    .strftime("%b %d, %I:%M %p")
                    if delivered_at
                    else "—"
                ),
            ]
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                if column == 0:
                    item.setData(Qt.ItemDataRole.UserRole, notification["id"])
                self.notifications_table.setItem(row_index, column, item)
        self.notifications_empty.setVisible(not notifications)
        self.notifications_table.setVisible(bool(notifications))
        self.notifications_table.resizeColumnsToContents()

    @staticmethod
    def _format_duration(seconds: float) -> str:
        total_minutes = max(0, math.ceil(seconds / 60))
        days, remainder = divmod(total_minutes, 1440)
        hours, minutes = divmod(remainder, 60)
        if days:
            return f"{days}d {hours}h"
        if hours:
            return f"{hours}h {minutes}m"
        return f"{minutes}m"

    def add_account(self) -> None:
        dialog = AccountDialog(self.account_repository.list_all(), self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            account = dialog.account()
            if not account.name:
                raise ValueError("Enter an account name.")
            self.account_repository.create(account)
            self.refresh()
        except (ValidationError, sqlite3.Error, ValueError) as error:
            QMessageBox.warning(self, "Couldn't add account", str(error))

    def view_selected_account(self) -> None:
        selected = self.accounts_table.selectedItems()
        if not selected:
            QMessageBox.information(
                self, "Select an account", "Choose an account to view its details."
            )
            return
        account_id = self.accounts_table.item(selected[0].row(), 0).data(
            Qt.ItemDataRole.UserRole
        )
        try:
            account = next(
                item
                for item in self.account_repository.list_all()
                if item["id"] == account_id
            )
            activities = [
                item
                for item in self.activity_repository.list_active()
                if item["account_id"] == account_id
            ]
            resources = self.resource_repository.list_for_account(account_id)
            daily_tasks = self.daily_task_repository.list_all(account_id)
            events = [
                item
                for item in self.event_repository.list_all()
                if item["account_id"] == account_id
            ]
            AccountDetailsDialog(
                account,
                resources,
                activities,
                daily_tasks,
                events,
                self,
            ).exec()
        except (StopIteration, sqlite3.Error, ValueError) as error:
            QMessageBox.warning(self, "Couldn't load account details", str(error))

    def add_activity(self) -> None:
        accounts = self.account_repository.list_all()
        if not accounts:
            QMessageBox.information(
                self,
                "Add an account first",
                "Create an account before adding an activity.",
            )
            self.show_page(2)
            return
        dialog = ActivityDialog(accounts, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            activity = dialog.activity()
            if not activity.activity_name:
                raise ValueError("Enter an activity name.")
            self.activity_repository.create(activity)
            self.refresh()
            self._notification_schedule_changed()
        except (ValidationError, sqlite3.Error, ValueError) as error:
            QMessageBox.warning(self, "Couldn't add activity", str(error))

    def edit_selected_activity(self) -> None:
        selected = self.timeline_table.selectedItems()
        if not selected:
            QMessageBox.information(self, "Select an activity", "Choose a timer to edit.")
            return
        activity_id = self.timeline_table.item(selected[0].row(), 0).data(
            Qt.ItemDataRole.UserRole
        )
        try:
            existing = self.activity_repository.get(activity_id)
            dialog = ActivityDialog(
                self.account_repository.list_all(),
                self,
                existing_activity=existing,
            )
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return
            self.activity_repository.update(activity_id, dialog.activity())
            self.refresh()
            self._notification_schedule_changed()
        except (ValidationError, sqlite3.Error, ValueError) as error:
            QMessageBox.warning(self, "Couldn't edit activity", str(error))

    def update_resource_balance(self) -> None:
        accounts = self.account_repository.list_all()
        if not accounts:
            QMessageBox.information(
                self, "Add an account first", "Create an account before recording resources."
            )
            return
        dialog = ResourceDialog(accounts, self.resource_repository, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            self.resource_repository.update_balance(dialog.balance())
            self.refresh()
        except (ValidationError, sqlite3.Error, ValueError) as error:
            QMessageBox.warning(self, "Couldn't update balance", str(error))

    def plan_resource_allocation(self) -> None:
        accounts = self.account_repository.list_all()
        destinations = [
            account
            for account in accounts
            if account["account_type"] != AccountType.RESOURCE_BANK.value
        ]
        if not destinations:
            QMessageBox.information(
                self, "Add a destination account", "Add a main or secondary account first."
            )
            return
        dialog = AllocationDialog(accounts, self.resource_repository, self)
        dialog.exec()

    def add_daily_task(self) -> None:
        accounts = self.account_repository.list_all()
        if not accounts:
            QMessageBox.information(
                self, "Add an account first", "Create an account before adding daily tasks."
            )
            return
        dialog = DailyTaskDialog(accounts, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            task = dialog.task()
            self.daily_task_repository.create(task)
            self.refresh()
        except (ValidationError, sqlite3.Error, ValueError) as error:
            QMessageBox.warning(self, "Couldn't add daily task", str(error))

    def add_event(self) -> None:
        accounts = self.account_repository.list_all()
        if not accounts:
            QMessageBox.information(
                self, "Add an account first", "Create an account before scheduling events."
            )
            return
        dialog = EventDialog(accounts, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            event = dialog.event()
            self.event_repository.create(event)
            self.refresh()
        except (ValidationError, sqlite3.Error, ValueError) as error:
            QMessageBox.warning(self, "Couldn't add event", str(error))

    def create_backup(self) -> None:
        default_name = f"lm-companion-{datetime.now():%Y%m%d-%H%M}.sqlite"
        destination, _ = QFileDialog.getSaveFileName(
            self,
            "Save database backup",
            str(Path.home() / default_name),
            "SQLite database (*.sqlite *.db)",
        )
        if not destination:
            return
        try:
            backup_database(self.connection, destination)
            QMessageBox.information(self, "Backup created", "Your local backup was saved.")
        except (OSError, sqlite3.Error, ValueError) as error:
            QMessageBox.warning(self, "Couldn't create backup", str(error))

    def restore_backup(self) -> None:
        source, _ = QFileDialog.getOpenFileName(
            self,
            "Choose database backup",
            str(Path.home()),
            "SQLite database (*.sqlite *.db)",
        )
        if not source:
            return
        answer = QMessageBox.question(
            self,
            "Restore database backup",
            "Restoring replaces the current local data. Continue?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            restore_database(self.connection, source)
            self.notification_lead_time_input.setValue(
                self.notification_repository.lead_time_minutes()
            )
            self.refresh()
            self._notification_schedule_changed(sync_when_disabled=True)
            QMessageBox.information(self, "Backup restored", "Local data was restored.")
        except (OSError, sqlite3.Error, ValueError) as error:
            QMessageBox.warning(self, "Couldn't restore backup", str(error))

    def mark_selected_complete(self) -> None:
        selected = self.timeline_table.selectedItems()
        if not selected:
            QMessageBox.information(self, "Select an activity", "Choose a timer to mark complete.")
            return
        activity_id = self.timeline_table.item(selected[0].row(), 0).data(
            Qt.ItemDataRole.UserRole
        )
        try:
            self.activity_repository.mark_completed(activity_id)
            self.refresh()
            self._notification_schedule_changed()
        except (ValueError, sqlite3.Error) as error:
            QMessageBox.warning(self, "Couldn't update activity", str(error))

    def cancel_selected_activity(self) -> None:
        selected = self.timeline_table.selectedItems()
        if not selected:
            QMessageBox.information(self, "Select an activity", "Choose a timer to cancel.")
            return
        activity_id = self.timeline_table.item(selected[0].row(), 0).data(
            Qt.ItemDataRole.UserRole
        )
        try:
            self.activity_repository.cancel(activity_id)
            self.refresh()
            self._notification_schedule_changed()
        except (ValueError, sqlite3.Error) as error:
            QMessageBox.warning(self, "Couldn't cancel activity", str(error))

    def mark_selected_task_complete(self) -> None:
        selected = self.daily_tasks_table.selectedItems()
        if not selected:
            QMessageBox.information(
                self, "Select a task", "Choose a daily task to mark complete."
            )
            return
        first_cell = self.daily_tasks_table.item(selected[0].row(), 0)
        task_id = first_cell.data(Qt.ItemDataRole.UserRole)
        cycle_date = first_cell.data(Qt.ItemDataRole.UserRole + 1)
        try:
            changed = self.daily_task_repository.mark_completed(task_id, cycle_date)
            if not changed:
                QMessageBox.information(
                    self, "Already complete", "This task is already completed for this reset cycle."
                )
            self.refresh()
        except (sqlite3.Error, ValueError) as error:
            QMessageBox.warning(self, "Couldn't update task", str(error))

    def _background_notifications_enabled(self) -> bool:
        row = self.connection.execute(
            "SELECT value FROM settings WHERE key = 'background_notifications_enabled'"
        ).fetchone()
        return row is not None and row[0] == "1"

    def save_notification_lead_time(self) -> None:
        try:
            self.notification_repository.set_lead_time_minutes(
                self.notification_lead_time_input.value()
            )
            self._notification_schedule_changed()
            self.refresh()
            self.statusBar().showMessage("Notification lead time saved", 5000)
        except (sqlite3.Error, ValueError) as error:
            QMessageBox.warning(self, "Couldn't save notification preference", str(error))

    def set_compact_mode(self, state: int) -> None:
        self.compact_mode = state == Qt.CheckState.Checked.value
        self.connection.execute(
            """
            INSERT INTO settings (key, value)
            VALUES ('compact_mode', ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            ("1" if self.compact_mode else "0",),
        )
        self.connection.commit()
        self._apply_compact_mode()

    def _apply_compact_mode(self) -> None:
        if self.compact_mode:
            self.content_layout.setContentsMargins(20, 14, 20, 16)
            self.content_layout.setSpacing(10)
            self.setMinimumSize(860, 560)
            table_height = 220
        else:
            self.content_layout.setContentsMargins(32, 24, 32, 28)
            self.content_layout.setSpacing(18)
            self.setMinimumSize(980, 650)
            table_height = 300
        for table in self.findChildren(QTableWidget):
            table.setMinimumHeight(table_height)

    def _update_notification_schedule(self) -> None:
        next_due = self.notification_repository.next_due_at()
        if next_due is None:
            self.notification_timer.stop()
            return
        milliseconds = int(
            (next_due.astimezone(timezone.utc) - datetime.now(timezone.utc)).total_seconds()
            * 1000
        )
        self.notification_timer.start(max(0, min(milliseconds, 2_147_000_000)))

    def _sync_task_scheduler(self) -> None:
        next_due = self.notification_repository.next_due_at()
        if self._background_notifications_enabled() and next_due is not None:
            self.task_scheduler.schedule(next_due)
        else:
            self.task_scheduler.clear()

    def _notification_schedule_changed(
        self, *, sync_when_disabled: bool = False
    ) -> None:
        self._update_notification_schedule()
        if self._background_notifications_enabled() or sync_when_disabled:
            try:
                self._sync_task_scheduler()
            except (OSError, RuntimeError, subprocess.TimeoutExpired) as error:
                self.statusBar().showMessage(
                    f"Background notification schedule failed: {error}", 15000
                )

    def deliver_due_notifications(self) -> None:
        due = self.notification_repository.deliver_due()
        if due:
            message = "\n".join(
                f"{item['account_name']}: {item['activity_name']}" for item in due
            )
            if QSystemTrayIcon.isSystemTrayAvailable():
                self.tray_icon.showMessage(
                    "Lords Mobile Companion",
                    message,
                    QSystemTrayIcon.MessageIcon.Information,
                    10000,
                )
            else:
                self.statusBar().showMessage(
                    f"Activity reminder: {message.replace(chr(10), '; ')}", 30000
                )
            self.refresh()
            if self._background_notifications_enabled():
                try:
                    self._sync_task_scheduler()
                except (OSError, RuntimeError, subprocess.TimeoutExpired) as error:
                    self.statusBar().showMessage(
                        f"Background notification schedule failed: {error}", 15000
                    )
        self._update_notification_schedule()

    def toggle_background_notifications(self) -> None:
        enabled = not self._background_notifications_enabled()
        self.connection.execute(
            """
            INSERT INTO settings (key, value)
            VALUES ('background_notifications_enabled', ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            ("1" if enabled else "0",),
        )
        self.connection.commit()
        try:
            self._sync_task_scheduler()
        except (OSError, RuntimeError, subprocess.TimeoutExpired) as error:
            self.connection.execute(
                """
                INSERT INTO settings (key, value)
                VALUES ('background_notifications_enabled', ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                ("0" if enabled else "1",),
            )
            self.connection.commit()
            self.refresh()
            QMessageBox.warning(self, "Couldn't update background reminders", str(error))
            return
        self.refresh()

    def acknowledge_selected_notification(self) -> None:
        selected = self.notifications_table.selectedItems()
        if not selected:
            QMessageBox.information(
                self, "Select a notification", "Choose a delivered notification to acknowledge."
            )
            return
        notification_id = self.notifications_table.item(selected[0].row(), 0).data(
            Qt.ItemDataRole.UserRole
        )
        try:
            changed = self.notification_repository.acknowledge(notification_id)
            self.refresh()
            self._notification_schedule_changed()
            if not changed:
                QMessageBox.information(
                    self,
                    "Notification not delivered",
                    "Only delivered notifications can be acknowledged.",
                )
        except sqlite3.Error as error:
            QMessageBox.warning(self, "Couldn't acknowledge notification", str(error))

    def snooze_selected_notification(self) -> None:
        selected = self.notifications_table.selectedItems()
        if not selected:
            QMessageBox.information(
                self, "Select a notification", "Choose a delivered notification to snooze."
            )
            return
        notification_id = self.notifications_table.item(selected[0].row(), 0).data(
            Qt.ItemDataRole.UserRole
        )
        try:
            changed = self.notification_repository.snooze(notification_id, 10 * 60)
            self.refresh()
            self._notification_schedule_changed()
            if not changed:
                QMessageBox.information(
                    self,
                    "Notification not delivered",
                    "Only delivered notifications can be snoozed.",
                )
        except (sqlite3.Error, ValueError) as error:
            QMessageBox.warning(self, "Couldn't snooze notification", str(error))

    def closeEvent(self, event: QCloseEvent) -> None:
        self.refresh_timer.stop()
        self.notification_timer.stop()
        self.tray_icon.hide()
        self.connection.close()
        super().closeEvent(event)


