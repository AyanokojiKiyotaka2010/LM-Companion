import sqlite3
from datetime import datetime, time, timedelta, timezone

import pytest

from lm_companion.database import (
    AccountRepository,
    ActivityRepository,
    DailyTaskRepository,
    EventRepository,
    NotificationRepository,
    backup_database,
    connect_database,
    initialize_database,
    restore_database,
)
from lm_companion.domain import (
    BankAvailability,
    GatheringOption,
    calculate_completion,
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


def test_completion_calculation_is_utc_based():
    start = datetime(2026, 11, 27, 18, 0, tzinfo=timezone.utc)

    completion = calculate_completion(start, 3600)

    assert completion == start + timedelta(hours=1)


def test_remaining_time_can_be_overdue():
    now = datetime(2026, 11, 27, 20, 0, tzinfo=timezone.utc)
    completion = datetime(2026, 11, 27, 19, 0, tzinfo=timezone.utc)

    assert calculate_remaining(completion, now) == timedelta(hours=-1)


def test_create_and_list_activity(tmp_path):
    connection = connect_database(tmp_path / "companion.sqlite")
    initialize_database(connection)
    accounts = AccountRepository(connection)
    account_id = accounts.create(
        AccountCreate(name="Main", account_type=AccountType.MAIN, is_primary=True)
    )
    activities = ActivityRepository(connection)

    activity_id = activities.create(
        ActivityCreate(
            account_id=account_id,
            activity_type=ActivityType.CONSTRUCTION,
            activity_name="Castle level 25",
            start_time=datetime(2026, 11, 27, 18, 0, tzinfo=timezone.utc),
            expected_duration_seconds=7200,
        )
    )
    active = activities.list_active()

    assert activity_id > 0
    assert len(active) == 1
    assert active[0]["activity_name"] == "Castle level 25"
    assert active[0]["expected_completion"].startswith("2026-11-27")


def test_mark_completed_removes_activity_from_active_timeline(tmp_path):
    connection = connect_database(tmp_path / "companion.sqlite")
    initialize_database(connection)
    account_id = AccountRepository(connection).create(
        AccountCreate(name="Main", account_type=AccountType.MAIN)
    )
    repository = ActivityRepository(connection)
    activity_id = repository.create(
        ActivityCreate(
            account_id=account_id,
            activity_type=ActivityType.RESEARCH,
            activity_name="Military research",
            start_time=datetime(2026, 11, 27, 18, 0, tzinfo=timezone.utc),
            expected_duration_seconds=3600,
        )
    )

    repository.mark_completed(activity_id)

    assert repository.list_active() == []
    assert repository.list_all()[0]["status"] == "completed"


def test_cancelled_activity_is_retained_in_history(tmp_path):
    connection = connect_database(tmp_path / "companion.sqlite")
    initialize_database(connection)
    account_id = AccountRepository(connection).create(
        AccountCreate(name="Main", account_type=AccountType.MAIN)
    )
    repository = ActivityRepository(connection)
    activity_id = repository.create(
        ActivityCreate(
            account_id=account_id,
            activity_type=ActivityType.TRAINING,
            activity_name="Infantry training",
            start_time=datetime(2026, 11, 27, 18, 0, tzinfo=timezone.utc),
            expected_duration_seconds=3600,
        )
    )

    repository.cancel(activity_id)

    assert repository.list_active() == []
    assert repository.list_all()[0]["status"] == "cancelled"


def test_editing_activity_recalculates_completion_and_notification(tmp_path):
    connection = connect_database(tmp_path / "companion.sqlite")
    initialize_database(connection)
    account_id = AccountRepository(connection).create(
        AccountCreate(name="Main", account_type=AccountType.MAIN)
    )
    repository = ActivityRepository(connection)
    activity_id = repository.create(
        ActivityCreate(
            account_id=account_id,
            activity_type=ActivityType.CONSTRUCTION,
            activity_name="Castle",
            start_time=datetime(2026, 11, 27, 18, 0, tzinfo=timezone.utc),
            expected_duration_seconds=3600,
        )
    )
    repository.update(
        activity_id,
        ActivityCreate(
            account_id=account_id,
            activity_type=ActivityType.CONSTRUCTION,
            activity_name="Castle level 25",
            start_time=datetime(2026, 11, 27, 18, 30, tzinfo=timezone.utc),
            expected_duration_seconds=7200,
        ),
    )

    updated = repository.get(activity_id)
    notification = NotificationRepository(connection).list_recent()[0]
    assert updated["activity_name"] == "Castle level 25"
    assert updated["expected_completion"] == "2026-11-27T20:30:00+00:00"
    assert notification["scheduled_at"] == updated["expected_completion"]


def test_due_notification_is_delivered_once_and_can_be_acknowledged(tmp_path):
    connection = connect_database(tmp_path / "companion.sqlite")
    initialize_database(connection)
    account_id = AccountRepository(connection).create(
        AccountCreate(name="Main", account_type=AccountType.MAIN)
    )
    start = datetime(2026, 11, 27, 18, 0, tzinfo=timezone.utc)
    ActivityRepository(connection).create(
        ActivityCreate(
            account_id=account_id,
            activity_type=ActivityType.RESEARCH,
            activity_name="Military research",
            start_time=start,
            expected_duration_seconds=3600,
        )
    )
    repository = NotificationRepository(connection)

    delivered = repository.deliver_due(start + timedelta(hours=1))

    assert len(delivered) == 1
    assert repository.deliver_due(start + timedelta(hours=1)) == []
    assert repository.acknowledge(delivered[0]["id"]) is True
    assert repository.acknowledge(delivered[0]["id"]) is False
    assert repository.list_recent()[0]["status"] == "acknowledged"


def test_notification_lead_time_schedules_and_reschedules_pending_activity(tmp_path):
    connection = connect_database(tmp_path / "companion.sqlite")
    initialize_database(connection)
    account_id = AccountRepository(connection).create(
        AccountCreate(name="Main", account_type=AccountType.MAIN)
    )
    notifications = NotificationRepository(connection)
    notifications.set_lead_time_minutes(30)
    start = datetime.now(timezone.utc)
    ActivityRepository(connection).create(
        ActivityCreate(
            account_id=account_id,
            activity_type=ActivityType.RESEARCH,
            activity_name="Military research",
            start_time=start,
            expected_duration_seconds=3600,
        )
    )

    scheduled = notifications.list_recent()[0]["scheduled_at"]
    assert datetime.fromisoformat(scheduled) == start + timedelta(minutes=30)

    notifications.set_lead_time_minutes(45)

    assert notifications.lead_time_minutes() == 45
    assert datetime.fromisoformat(notifications.list_recent()[0]["scheduled_at"]) == (
        start + timedelta(minutes=15)
    )


def test_notification_lead_time_rejects_out_of_range_values(tmp_path):
    connection = connect_database(tmp_path / "companion.sqlite")
    initialize_database(connection)
    repository = NotificationRepository(connection)

    with pytest.raises(ValueError, match="between 0 and 1440"):
        repository.set_lead_time_minutes(1441)


def test_snoozed_notification_waits_until_its_new_due_time(tmp_path):
    connection = connect_database(tmp_path / "companion.sqlite")
    initialize_database(connection)
    account_id = AccountRepository(connection).create(
        AccountCreate(name="Main", account_type=AccountType.MAIN)
    )
    start = datetime.now(timezone.utc) - timedelta(minutes=1)
    ActivityRepository(connection).create(
        ActivityCreate(
            account_id=account_id,
            activity_type=ActivityType.CONSTRUCTION,
            activity_name="Castle",
            start_time=start,
            expected_duration_seconds=30,
        )
    )
    repository = NotificationRepository(connection)
    notification = repository.deliver_due()[0]

    assert repository.snooze(notification["id"], 60) is True
    assert repository.deliver_due() == []
    assert len(repository.deliver_due(datetime.now(timezone.utc) + timedelta(minutes=2))) == 1


def test_completing_activity_cancels_pending_notification(tmp_path):
    connection = connect_database(tmp_path / "companion.sqlite")
    initialize_database(connection)
    account_id = AccountRepository(connection).create(
        AccountCreate(name="Main", account_type=AccountType.MAIN)
    )
    activity_id = ActivityRepository(connection).create(
        ActivityCreate(
            account_id=account_id,
            activity_type=ActivityType.TRAINING,
            activity_name="Training",
            start_time=datetime.now(timezone.utc),
            expected_duration_seconds=3600,
        )
    )
    ActivityRepository(connection).mark_completed(activity_id)

    assert NotificationRepository(connection).next_due_at() is None


def test_primary_account_is_replaced_atomically(tmp_path):
    connection = connect_database(tmp_path / "companion.sqlite")
    initialize_database(connection)
    repository = AccountRepository(connection)
    repository.create(
        AccountCreate(name="Main", account_type=AccountType.MAIN, is_primary=True)
    )

    repository.create(
        AccountCreate(name="New main", account_type=AccountType.MAIN, is_primary=True)
    )

    accounts = repository.list_all()
    assert [row["name"] for row in accounts if row["is_primary"]] == ["New main"]


def test_failed_primary_account_creation_keeps_previous_primary(tmp_path):
    connection = connect_database(tmp_path / "companion.sqlite")
    initialize_database(connection)
    repository = AccountRepository(connection)
    repository.create(
        AccountCreate(name="Main", account_type=AccountType.MAIN, is_primary=True)
    )

    with pytest.raises(sqlite3.IntegrityError):
        repository.create(
            AccountCreate(
                name="Invalid bank",
                account_type=AccountType.RESOURCE_BANK,
                is_primary=True,
                parent_account_id=999,
            )
        )

    accounts = repository.list_all()
    assert [row["name"] for row in accounts if row["is_primary"]] == ["Main"]


def test_resource_balance_updates_in_place_and_preserves_reserve(tmp_path):
    from lm_companion.database import ResourceRepository

    connection = connect_database(tmp_path / "companion.sqlite")
    initialize_database(connection)
    account_id = AccountRepository(connection).create(
        AccountCreate(name="Bank", account_type=AccountType.RESOURCE_BANK)
    )
    repository = ResourceRepository(connection)

    repository.update_balance(
        ResourceBalanceUpdate(
            account_id=account_id,
            resource_type=ResourceType.WOOD,
            quantity=18_000_000,
            reserve_quantity=2_000_000,
        )
    )
    repository.update_balance(
        ResourceBalanceUpdate(
            account_id=account_id,
            resource_type=ResourceType.WOOD,
            quantity=19_000_000,
            reserve_quantity=3_000_000,
        )
    )
    balances = repository.list_for_account(account_id)

    assert len(balances) == 1
    assert balances[0]["quantity"] == 19_000_000
    assert balances[0]["reserve_quantity"] == 3_000_000


def test_database_initialization_is_safe_to_repeat(tmp_path):
    connection = connect_database(tmp_path / "companion.sqlite")

    initialize_database(connection)
    initialize_database(connection)

    versions = connection.execute(
        "SELECT version FROM schema_migrations ORDER BY version"
    ).fetchall()
    assert versions == [(4,)]


def test_bank_allocation_respects_each_reserve_and_reports_shortfall():
    allocations, shortfall = suggest_bank_allocations(
        required_quantity=20,
        current_quantity=5,
        banks=[
            BankAvailability(1, "Bank A", quantity=12, reserve_quantity=4),
            BankAvailability(2, "Bank B", quantity=8, reserve_quantity=0),
        ],
    )

    assert [(allocation.account_name, allocation.quantity) for allocation in allocations] == [
        ("Bank A", 8),
        ("Bank B", 7),
    ]
    assert shortfall == 0


def test_bank_allocation_returns_unfilled_amount():
    allocations, shortfall = suggest_bank_allocations(
        required_quantity=40,
        current_quantity=10,
        banks=[BankAvailability(1, "Bank A", quantity=25, reserve_quantity=5)],
    )

    assert allocations[0].quantity == 20
    assert shortfall == 10


def test_gathering_efficiency_and_resource_filtering():
    options = [
        GatheringOption(
            1, "Wood march", ResourceType.WOOD, 4, 6000, 600, 1800, 600
        ),
        GatheringOption(
            2, "Ore march", ResourceType.ORE, 4, 3000, 300, 900, 300
        ),
    ]

    ranked = rank_gathering_options(options, ResourceType.WOOD)

    assert [option.activity_id for option in ranked] == [1]
    assert gathering_efficiency(6000, 3000) == 2


def test_gathering_activity_requires_consistent_march_details(tmp_path):
    connection = connect_database(tmp_path / "companion.sqlite")
    initialize_database(connection)
    account_id = AccountRepository(connection).create(
        AccountCreate(name="Main", account_type=AccountType.MAIN)
    )
    repository = ActivityRepository(connection)
    start = datetime(2026, 11, 27, 18, 0, tzinfo=timezone.utc)
    details = GatheringDetails(
        resource_type=ResourceType.WOOD,
        tile_level=4,
        expected_quantity=6000,
        outbound_travel_seconds=600,
        gathering_duration_seconds=1800,
        return_travel_seconds=600,
    )

    activity_id = repository.create(
        ActivityCreate(
            account_id=account_id,
            activity_type=ActivityType.GATHERING,
            activity_name="Wood march",
            start_time=start,
            expected_duration_seconds=details.total_duration_seconds,
            gathering_details=details,
        )
    )

    assert repository.list_gathering_active()[0]["id"] == activity_id
    with pytest.raises(ValueError, match="duration must equal"):
        ActivityCreate(
            account_id=account_id,
            activity_type=ActivityType.GATHERING,
            activity_name="Invalid march",
            start_time=start,
            expected_duration_seconds=3600,
            gathering_details=details,
        )


def test_daily_task_completion_is_unique_per_reset_cycle(tmp_path):
    connection = connect_database(tmp_path / "companion.sqlite")
    initialize_database(connection)
    account_id = AccountRepository(connection).create(
        AccountCreate(name="Main", account_type=AccountType.MAIN)
    )
    repository = DailyTaskRepository(connection)
    task_id = repository.create(
        DailyTaskCreate(account_id=account_id, task_name="Daily quests")
    )

    assert repository.mark_completed(task_id, "2026-11-27") is True
    assert repository.mark_completed(task_id, "2026-11-27") is False
    assert repository.mark_completed(task_id, "2026-11-28") is True
    task = repository.list_all()[0]
    assert task["completion_date"] == "2026-11-28"


def test_reset_cycle_uses_configured_reset_time():
    before_reset = datetime(2026, 11, 27, 4, 59, tzinfo=timezone.utc)
    after_reset = datetime(2026, 11, 27, 5, 1, tzinfo=timezone.utc)

    assert (
        reset_cycle_date(before_reset, time(5, 0), timezone.utc).isoformat()
        == "2026-11-26"
    )
    assert (
        reset_cycle_date(after_reset, time(5, 0), timezone.utc).isoformat()
        == "2026-11-27"
    )


def test_event_times_are_stored_as_utc(tmp_path):
    connection = connect_database(tmp_path / "companion.sqlite")
    initialize_database(connection)
    account_id = AccountRepository(connection).create(
        AccountCreate(name="Main", account_type=AccountType.MAIN)
    )
    repository = EventRepository(connection)
    repository.create(
        EventCreate(
            account_id=account_id,
            event_name="Guild event",
            start_time=datetime(2026, 11, 27, 18, 0, tzinfo=timezone.utc),
            end_time=datetime(2026, 11, 27, 20, 0, tzinfo=timezone.utc),
            free_attempt_confirmed=True,
        )
    )

    event = repository.list_all()[0]
    assert event["start_time"].endswith("+00:00")
    assert event["free_attempt_confirmed"] == 1


def test_event_rejects_end_before_start():
    with pytest.raises(ValueError, match="end time must be after"):
        EventCreate(
            account_id=1,
            event_name="Invalid event",
            start_time=datetime(2026, 11, 27, 20, 0, tzinfo=timezone.utc),
            end_time=datetime(2026, 11, 27, 19, 0, tzinfo=timezone.utc),
        )


def test_backup_restore_preserves_database_and_reinitializes_schema(tmp_path):
    database_path = tmp_path / "companion.sqlite"
    backup_path = tmp_path / "backup.sqlite"
    connection = connect_database(database_path)
    initialize_database(connection)
    accounts = AccountRepository(connection)
    accounts.create(AccountCreate(name="Main", account_type=AccountType.MAIN))

    backup_database(connection, backup_path)
    accounts.create(AccountCreate(name="Temporary", account_type=AccountType.SECONDARY))
    restore_database(connection, backup_path)

    assert [row["name"] for row in AccountRepository(connection).list_all()] == ["Main"]
    assert connection.execute(
        "SELECT MAX(version) FROM schema_migrations"
    ).fetchone()[0] == 4


def test_backup_cannot_overwrite_the_active_database(tmp_path):
    database_path = tmp_path / "companion.sqlite"
    connection = connect_database(database_path)
    initialize_database(connection)

    with pytest.raises(ValueError, match="different from the active database"):
        backup_database(connection, database_path)


def test_restore_rejects_a_non_database_file(tmp_path):
    connection = connect_database(tmp_path / "companion.sqlite")
    initialize_database(connection)
    invalid_backup = tmp_path / "not-a-backup.sqlite"
    invalid_backup.write_text("not a database")

    with pytest.raises(sqlite3.DatabaseError):
        restore_database(connection, invalid_backup)
