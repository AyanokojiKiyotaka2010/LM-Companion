import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from lm_companion.database import (
    AccountRepository,
    ActivityRepository,
    connect_database,
    initialize_database,
)
from lm_companion.domain import (
    BankAvailability,
    calculate_completion,
    calculate_remaining,
    suggest_bank_allocations,
)
from lm_companion.models import (
    AccountCreate,
    AccountType,
    ActivityCreate,
    ActivityType,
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
    assert versions == [(2,)]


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
