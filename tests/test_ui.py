import os
from datetime import datetime, time, timedelta, timezone

import pytest
from PySide6.QtWidgets import QApplication, QDialog, QLabel

from lm_companion.database import AccountRepository, ActivityRepository
from lm_companion.database import DailyTaskRepository, EventRepository
from lm_companion.models import (
    AccountCreate,
    AccountType,
    ActivityCreate,
    ActivityType,
    DailyTaskCreate,
    EventCreate,
    GatheringDetails,
    ResourceType,
)
from lm_companion.ui import AccountDetailsDialog, ActivityDialog, MainWindow


@pytest.fixture(scope="module")
def qapp():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    return QApplication.instance() or QApplication([])


def test_gathering_daily_task_and_event_views(qapp, tmp_path, monkeypatch):
    window = MainWindow(tmp_path / "companion.sqlite")
    account_id = AccountRepository(window.connection).create(
        AccountCreate(name="Main", account_type=AccountType.MAIN, is_primary=True)
    )
    details = GatheringDetails(
        resource_type=ResourceType.WOOD,
        tile_level=4,
        expected_quantity=6000,
        outbound_travel_seconds=600,
        gathering_duration_seconds=1800,
        return_travel_seconds=600,
    )
    ActivityRepository(window.connection).create(
        ActivityCreate(
            account_id=account_id,
            activity_type=ActivityType.GATHERING,
            activity_name="Wood march",
            start_time=datetime.now(timezone.utc),
            expected_duration_seconds=details.total_duration_seconds,
            gathering_details=details,
        )
    )
    DailyTaskRepository(window.connection).create(
        DailyTaskCreate(
            account_id=account_id,
            task_name="Daily quests",
            reset_time=time(5, 0),
        )
    )
    EventRepository(window.connection).create(
        EventCreate(
            account_id=account_id,
            event_name="Guild event",
            start_time=datetime.now(timezone.utc) + timedelta(hours=1),
            end_time=datetime.now(timezone.utc) + timedelta(hours=2),
        )
    )

    window.refresh()
    account_dialogs = []
    monkeypatch.setattr(
        AccountDetailsDialog,
        "exec",
        lambda dialog: account_dialogs.append(dialog) or QDialog.DialogCode.Accepted,
    )
    window.show_page(2)
    window.accounts_table.selectRow(0)
    window.view_selected_account()
    account_detail_text = [
        label.text() for label in account_dialogs[0].findChildren(QLabel)
    ]
    assert any("Wood march" in text for text in account_detail_text)
    assert any("Daily quests" in text for text in account_detail_text)
    assert any("Guild event" in text for text in account_detail_text)

    window.show_page(4)
    assert window.gathering_table.rowCount() == 1
    assert window.gathering_table.item(0, 0).text() == "Wood march"
    activity_dialog = ActivityDialog(
        AccountRepository(window.connection).list_all(), window
    )
    activity_dialog.type_input.setCurrentIndex(
        activity_dialog.activity_types.index(ActivityType.GATHERING)
    )
    assert activity_dialog.gathering_details_widget.isHidden() is False
    assert activity_dialog.duration_widget.isHidden() is True
    activity_dialog.close()
    window.show_page(1)
    window.timeline_table.selectRow(0)
    window.cancel_selected_activity()
    window.activity_status_filter.setCurrentIndex(1)
    assert window.timeline_table.rowCount() == 1
    assert window.timeline_table.item(0, 4).text() == "Cancelled"
    window.show_page(5)
    assert window.daily_tasks_table.rowCount() == 1
    assert window.daily_tasks_table.item(0, 0).text() == "Daily quests"
    assert window.events_table.rowCount() == 1
    assert window.events_table.item(0, 0).text() == "Guild event"

    window.daily_tasks_table.selectRow(0)
    window.mark_selected_task_complete()
    assert window.daily_tasks_table.item(0, 3).text() == "Done"
    window.close()


def test_activity_edit_and_notification_controls(qapp, tmp_path, monkeypatch):
    window = MainWindow(tmp_path / "companion.sqlite")
    account_id = AccountRepository(window.connection).create(
        AccountCreate(name="Main", account_type=AccountType.MAIN, is_primary=True)
    )
    activity_id = ActivityRepository(window.connection).create(
        ActivityCreate(
            account_id=account_id,
            activity_type=ActivityType.RESEARCH,
            activity_name="Old research",
            start_time=datetime.now(timezone.utc),
            expected_duration_seconds=3600,
        )
    )

    def accept_edit(dialog):
        dialog.name_input.setText("Updated research")
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(ActivityDialog, "exec", accept_edit)
    window.show_page(1)
    window.timeline_table.selectRow(0)
    window.edit_selected_activity()
    assert ActivityRepository(window.connection).get(activity_id)["activity_name"] == (
        "Updated research"
    )

    ActivityRepository(window.connection).create(
        ActivityCreate(
            account_id=account_id,
            activity_type=ActivityType.TRAINING,
            activity_name="Troop training",
            start_time=datetime.now(timezone.utc),
            expected_duration_seconds=7200,
        )
    )
    window.activity_type_filter.setCurrentIndex(
        window.activity_type_filter.findData(ActivityType.TRAINING.value)
    )
    assert window.timeline_table.rowCount() == 1
    assert window.timeline_table.item(0, 0).text() == "Troop training"
    window.activity_type_filter.setCurrentIndex(0)

    window.show_page(7)
    assert window.notifications_table.rowCount() == 2
    assert window.notifications_table.item(0, 0).text() == "Updated research"
    window.notification_lead_time_input.setValue(30)
    window.save_notification_lead_time()
    assert window.notification_repository.lead_time_minutes() == 30
    assert datetime.fromisoformat(
        ActivityRepository(window.connection).get(activity_id)["expected_completion"]
    ) > datetime.fromisoformat(
        window.notification_repository.list_recent()[0]["scheduled_at"]
    )

    scheduled = []
    cleared = []
    monkeypatch.setattr(window.task_scheduler, "schedule", scheduled.append)
    monkeypatch.setattr(window.task_scheduler, "clear", lambda: cleared.append(True))
    window.toggle_background_notifications()
    assert scheduled
    window.toggle_background_notifications()
    assert cleared

    window.compact_layout_checkbox.setChecked(True)
    assert window.compact_mode is True
    assert window.connection.execute(
        "SELECT value FROM settings WHERE key = 'compact_mode'"
    ).fetchone()[0] == "1"
    window.close()
