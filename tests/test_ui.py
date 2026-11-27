import os
from datetime import datetime, time, timedelta, timezone

import pytest
from PySide6.QtWidgets import QApplication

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
from lm_companion.ui import ActivityDialog, MainWindow


@pytest.fixture(scope="module")
def qapp():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    return QApplication.instance() or QApplication([])


def test_gathering_daily_task_and_event_views(qapp, tmp_path):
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
    window.show_page(5)
    assert window.daily_tasks_table.rowCount() == 1
    assert window.daily_tasks_table.item(0, 0).text() == "Daily quests"
    assert window.events_table.rowCount() == 1
    assert window.events_table.item(0, 0).text() == "Guild event"

    window.daily_tasks_table.selectRow(0)
    window.mark_selected_task_complete()
    assert window.daily_tasks_table.item(0, 3).text() == "Done"
    window.close()
