import os
import sqlite3
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from lm_companion.models import (
    AccountCreate,
    ActivityCreate,
    DailyTaskCreate,
    EventCreate,
    ResourceBalanceUpdate,
)


SCHEMA_VERSION = 4


def _notification_lead_time_minutes(connection: sqlite3.Connection) -> int:
    row = connection.execute(
        "SELECT value FROM settings WHERE key = 'notification_lead_time_minutes'"
    ).fetchone()
    minutes = int(row[0]) if row else 0
    if not 0 <= minutes <= 1440:
        raise ValueError("Notification lead time must be between 0 and 1440 minutes")
    return minutes


def connect_database(database_path: str | Path) -> sqlite3.Connection:
    path = Path(database_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def initialize_database(connection: sqlite3.Connection) -> None:
    connection.executescript(
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version INTEGER PRIMARY KEY,
            applied_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS accounts (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            account_type TEXT NOT NULL,
            kingdom TEXT,
            player_id TEXT,
            is_primary BOOLEAN NOT NULL DEFAULT 0,
            parent_account_id INTEGER REFERENCES accounts(id),
            is_active BOOLEAN NOT NULL DEFAULT 1,
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE UNIQUE INDEX IF NOT EXISTS idx_accounts_single_primary
            ON accounts(is_primary)
            WHERE is_primary = 1;

        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS activities (
            id INTEGER PRIMARY KEY,
            account_id INTEGER NOT NULL REFERENCES accounts(id),
            activity_type TEXT NOT NULL,
            activity_name TEXT NOT NULL,
            start_time DATETIME NOT NULL,
            expected_duration_seconds INTEGER NOT NULL,
            expected_completion DATETIME NOT NULL,
            status TEXT NOT NULL,
            notes TEXT,
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
        );

        CREATE INDEX IF NOT EXISTS idx_activities_account_completion
            ON activities(account_id, expected_completion);
        CREATE INDEX IF NOT EXISTS idx_activities_status
            ON activities(status);

        CREATE TABLE IF NOT EXISTS resource_balances (
            id INTEGER PRIMARY KEY,
            account_id INTEGER NOT NULL REFERENCES accounts(id),
            resource_type TEXT NOT NULL,
            quantity INTEGER NOT NULL CHECK(quantity >= 0),
            reserve_quantity INTEGER NOT NULL DEFAULT 0 CHECK(reserve_quantity >= 0),
            recorded_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(account_id, resource_type)
        );

        CREATE TABLE IF NOT EXISTS gathering_details (
            activity_id INTEGER PRIMARY KEY REFERENCES activities(id),
            resource_type TEXT NOT NULL,
            tile_level INTEGER NOT NULL CHECK(tile_level BETWEEN 1 AND 5),
            expected_quantity INTEGER NOT NULL CHECK(expected_quantity > 0),
            outbound_travel_seconds INTEGER NOT NULL CHECK(outbound_travel_seconds > 0),
            gathering_duration_seconds INTEGER NOT NULL CHECK(gathering_duration_seconds > 0),
            return_travel_seconds INTEGER NOT NULL CHECK(return_travel_seconds > 0)
        );

        CREATE TABLE IF NOT EXISTS daily_tasks (
            id INTEGER PRIMARY KEY,
            account_id INTEGER NOT NULL REFERENCES accounts(id),
            task_name TEXT NOT NULL,
            reset_time TEXT NOT NULL DEFAULT '00:00',
            is_enabled BOOLEAN NOT NULL DEFAULT 1,
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE INDEX IF NOT EXISTS idx_daily_tasks_account
            ON daily_tasks(account_id, is_enabled);

        CREATE TABLE IF NOT EXISTS daily_task_completions (
            id INTEGER PRIMARY KEY,
            task_id INTEGER NOT NULL REFERENCES daily_tasks(id),
            completion_date DATE NOT NULL,
            completed_at DATETIME NOT NULL,
            UNIQUE(task_id, completion_date)
        );

        CREATE TABLE IF NOT EXISTS events (
            id INTEGER PRIMARY KEY,
            account_id INTEGER NOT NULL REFERENCES accounts(id),
            event_name TEXT NOT NULL,
            start_time DATETIME NOT NULL,
            end_time DATETIME NOT NULL,
            free_attempt_confirmed BOOLEAN NOT NULL DEFAULT 0,
            notes TEXT,
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            CHECK(end_time > start_time)
        );
        CREATE INDEX IF NOT EXISTS idx_events_start_end
            ON events(start_time, end_time);

        CREATE TABLE IF NOT EXISTS notifications (
            id INTEGER PRIMARY KEY,
            account_id INTEGER NOT NULL REFERENCES accounts(id),
            activity_id INTEGER NOT NULL REFERENCES activities(id),
            notification_type TEXT NOT NULL,
            scheduled_at DATETIME NOT NULL,
            delivered_at DATETIME,
            acknowledged_at DATETIME,
            snoozed_until DATETIME,
            status TEXT NOT NULL DEFAULT 'scheduled'
                CHECK(status IN ('scheduled', 'delivered', 'snoozed', 'acknowledged', 'cancelled')),
            UNIQUE(activity_id, notification_type)
        );
        CREATE INDEX IF NOT EXISTS idx_notifications_due
            ON notifications(status, scheduled_at);

        INSERT OR IGNORE INTO notifications (
            account_id, activity_id, notification_type, scheduled_at, status
        )
        SELECT account_id, id, 'completion', expected_completion, 'scheduled'
        FROM activities
        WHERE status = 'active';

        """
    )
    connection.execute(
        "INSERT OR IGNORE INTO schema_migrations(version) VALUES (?)",
        (SCHEMA_VERSION,),
    )
    connection.commit()


def _validate_database_backup(connection: sqlite3.Connection) -> None:
    integrity = connection.execute("PRAGMA integrity_check").fetchone()
    if integrity is None or integrity[0] != "ok":
        raise ValueError("Selected backup failed SQLite integrity validation")

    tables = {
        row[0]
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        )
    }
    if not {"schema_migrations", "accounts", "activities"}.issubset(tables):
        raise ValueError("Selected file is not an LM Companion database backup")
    if connection.execute("PRAGMA foreign_key_check").fetchone() is not None:
        raise ValueError("Selected backup contains invalid account or activity references")

    version = connection.execute(
        "SELECT MAX(version) FROM schema_migrations"
    ).fetchone()[0]
    if version is None or version > SCHEMA_VERSION:
        raise ValueError("Backup schema version is missing or newer than this application")


def backup_database(
    connection: sqlite3.Connection,
    destination: str | Path,
) -> Path:
    destination_path = Path(destination).resolve()
    active_path = Path(connection.execute("PRAGMA database_list").fetchone()[2]).resolve()
    if destination_path == active_path:
        raise ValueError("Backup destination must be different from the active database")
    destination_path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f"{destination_path.name}.",
        suffix=".tmp",
        dir=destination_path.parent,
    )
    os.close(descriptor)
    temporary_path = Path(temporary_name)
    try:
        target = sqlite3.connect(temporary_path)
        try:
            connection.backup(target)
        finally:
            target.close()
        os.replace(temporary_path, destination_path)
    finally:
        if temporary_path.exists():
            temporary_path.unlink()
    return destination_path


def restore_database(
    connection: sqlite3.Connection,
    source: str | Path,
) -> None:
    source_path = Path(source).resolve()
    active_path = Path(connection.execute("PRAGMA database_list").fetchone()[2]).resolve()
    if source_path == active_path:
        raise ValueError("Choose a backup file, not the database currently in use")
    if not source_path.is_file():
        raise FileNotFoundError(source_path)

    backup = sqlite3.connect(source_path)
    try:
        _validate_database_backup(backup)
        backup.backup(connection)
    finally:
        backup.close()
    initialize_database(connection)


class AccountRepository:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self.connection = connection

    def create(self, account: AccountCreate) -> int:
        with self.connection:
            if account.is_primary:
                self.connection.execute("UPDATE accounts SET is_primary = 0")
            cursor = self.connection.execute(
                """
                INSERT INTO accounts (
                    name, account_type, kingdom, player_id, is_primary, parent_account_id
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    account.name,
                    account.account_type.value,
                    account.kingdom,
                    account.player_id,
                    account.is_primary,
                    account.parent_account_id,
                ),
            )
        return int(cursor.lastrowid)

    def list_all(self) -> list[sqlite3.Row]:
        self.connection.row_factory = sqlite3.Row
        return self.connection.execute(
            """
            SELECT a.*, parent.name AS parent_name
            FROM accounts a
            LEFT JOIN accounts parent ON parent.id = a.parent_account_id
            WHERE a.is_active = 1
            ORDER BY a.is_primary DESC, a.name COLLATE NOCASE
            """
        ).fetchall()


class ActivityRepository:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self.connection = connection

    def create(self, activity: ActivityCreate) -> int:
        from lm_companion.domain import calculate_completion

        start_time = activity.start_time.astimezone(timezone.utc)
        expected_completion = calculate_completion(
            start_time, activity.expected_duration_seconds
        )
        notification_time = expected_completion - timedelta(
            minutes=_notification_lead_time_minutes(self.connection)
        )
        with self.connection:
            cursor = self.connection.execute(
                """
                INSERT INTO activities (
                    account_id, activity_type, activity_name, start_time,
                    expected_duration_seconds, expected_completion, status, notes
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    activity.account_id,
                    activity.activity_type.value,
                    activity.activity_name,
                    start_time.isoformat(),
                    activity.expected_duration_seconds,
                    expected_completion.isoformat(),
                    activity.status.value,
                    activity.notes,
                ),
            )
            if activity.gathering_details is not None:
                details = activity.gathering_details
                self.connection.execute(
                    """
                    INSERT INTO gathering_details (
                        activity_id, resource_type, tile_level, expected_quantity,
                        outbound_travel_seconds, gathering_duration_seconds,
                        return_travel_seconds
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        cursor.lastrowid,
                        details.resource_type.value,
                        details.tile_level,
                        details.expected_quantity,
                        details.outbound_travel_seconds,
                        details.gathering_duration_seconds,
                        details.return_travel_seconds,
                    ),
                )
            if activity.status.value == "active":
                self.connection.execute(
                    """
                    INSERT INTO notifications (
                        account_id, activity_id, notification_type, scheduled_at
                    ) VALUES (?, ?, 'completion', ?)
                    """,
                    (
                        activity.account_id,
                        cursor.lastrowid,
                        notification_time.isoformat(),
                    ),
                )
        return int(cursor.lastrowid)

    def get(self, activity_id: int) -> sqlite3.Row:
        self.connection.row_factory = sqlite3.Row
        row = self.connection.execute(
            """
            SELECT activities.*, accounts.name AS account_name,
                gathering_details.resource_type, gathering_details.tile_level,
                gathering_details.expected_quantity,
                gathering_details.outbound_travel_seconds,
                gathering_details.gathering_duration_seconds,
                gathering_details.return_travel_seconds
            FROM activities
            JOIN accounts ON accounts.id = activities.account_id
            LEFT JOIN gathering_details ON gathering_details.activity_id = activities.id
            WHERE activities.id = ?
            """,
            (activity_id,),
        ).fetchone()
        if row is None:
            raise ValueError("Activity was not found")
        return row

    def update(self, activity_id: int, activity: ActivityCreate) -> None:
        if activity.status.value != "active":
            raise ValueError("Only active activities can be edited")
        start_time = activity.start_time.astimezone(timezone.utc)
        expected_completion = start_time + timedelta(
            seconds=activity.expected_duration_seconds
        )
        notification_time = expected_completion - timedelta(
            minutes=_notification_lead_time_minutes(self.connection)
        )
        with self.connection:
            cursor = self.connection.execute(
                """
                UPDATE activities
                SET account_id = ?, activity_type = ?, activity_name = ?,
                    start_time = ?, expected_duration_seconds = ?,
                    expected_completion = ?, notes = ?, updated_at = CURRENT_TIMESTAMP
                WHERE id = ? AND status = 'active'
                """,
                (
                    activity.account_id,
                    activity.activity_type.value,
                    activity.activity_name,
                    start_time.isoformat(),
                    activity.expected_duration_seconds,
                    expected_completion.isoformat(),
                    activity.notes,
                    activity_id,
                ),
            )
            if cursor.rowcount == 0:
                raise ValueError("Activity was not found or is no longer active")
            self.connection.execute(
                "DELETE FROM gathering_details WHERE activity_id = ?",
                (activity_id,),
            )
            if activity.gathering_details is not None:
                details = activity.gathering_details
                self.connection.execute(
                    """
                    INSERT INTO gathering_details (
                        activity_id, resource_type, tile_level, expected_quantity,
                        outbound_travel_seconds, gathering_duration_seconds,
                        return_travel_seconds
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        activity_id,
                        details.resource_type.value,
                        details.tile_level,
                        details.expected_quantity,
                        details.outbound_travel_seconds,
                        details.gathering_duration_seconds,
                        details.return_travel_seconds,
                    ),
                )
            self.connection.execute(
                """
                INSERT INTO notifications (
                    account_id, activity_id, notification_type, scheduled_at
                ) VALUES (?, ?, 'completion', ?)
                ON CONFLICT(activity_id, notification_type) DO UPDATE SET
                    account_id = excluded.account_id,
                    scheduled_at = excluded.scheduled_at,
                    status = 'scheduled',
                    delivered_at = NULL,
                    acknowledged_at = NULL,
                    snoozed_until = NULL
                """,
                (activity.account_id, activity_id, notification_time.isoformat()),
            )

    def list_active(self) -> list[sqlite3.Row]:
        self.connection.row_factory = sqlite3.Row
        return self.connection.execute(
            """
            SELECT activities.*, accounts.name AS account_name
            FROM activities
            JOIN accounts ON accounts.id = activities.account_id
            WHERE activities.status = 'active'
            ORDER BY activities.expected_completion
            """
        ).fetchall()

    def list_all(self) -> list[sqlite3.Row]:
        self.connection.row_factory = sqlite3.Row
        return self.connection.execute(
            """
            SELECT activities.*, accounts.name AS account_name
            FROM activities
            JOIN accounts ON accounts.id = activities.account_id
            ORDER BY
                CASE activities.status WHEN 'active' THEN 0 ELSE 1 END,
                activities.expected_completion
            """
        ).fetchall()

    def mark_completed(self, activity_id: int) -> None:
        with self.connection:
            cursor = self.connection.execute(
                """
                UPDATE activities
                SET status = 'completed', updated_at = CURRENT_TIMESTAMP
                WHERE id = ? AND status = 'active'
                """,
                (activity_id,),
            )
            if cursor.rowcount == 0:
                raise ValueError("Activity was not found or is no longer active")
            self.connection.execute(
                """
                UPDATE notifications SET status = 'cancelled'
                WHERE activity_id = ? AND status IN ('scheduled', 'snoozed')
                """,
                (activity_id,),
            )

    def cancel(self, activity_id: int) -> None:
        with self.connection:
            cursor = self.connection.execute(
                """
                UPDATE activities
                SET status = 'cancelled', updated_at = CURRENT_TIMESTAMP
                WHERE id = ? AND status = 'active'
                """,
                (activity_id,),
            )
            if cursor.rowcount == 0:
                raise ValueError("Activity was not found or is no longer active")
            self.connection.execute(
                """
                UPDATE notifications SET status = 'cancelled'
                WHERE activity_id = ? AND status IN ('scheduled', 'snoozed')
                """,
                (activity_id,),
            )

    def list_gathering_active(self) -> list[sqlite3.Row]:
        self.connection.row_factory = sqlite3.Row
        return self.connection.execute(
            """
            SELECT activities.*, accounts.name AS account_name,
                gathering_details.resource_type, gathering_details.tile_level,
                gathering_details.expected_quantity,
                gathering_details.outbound_travel_seconds,
                gathering_details.gathering_duration_seconds,
                gathering_details.return_travel_seconds
            FROM activities
            JOIN accounts ON accounts.id = activities.account_id
            JOIN gathering_details ON gathering_details.activity_id = activities.id
            WHERE activities.activity_type = 'gathering'
                AND activities.status = 'active'
            ORDER BY activities.expected_completion
            """
        ).fetchall()


class DailyTaskRepository:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self.connection = connection

    def create(self, task: DailyTaskCreate) -> int:
        cursor = self.connection.execute(
            """
            INSERT INTO daily_tasks (account_id, task_name, reset_time)
            VALUES (?, ?, ?)
            """,
            (
                task.account_id,
                task.task_name,
                task.reset_time.strftime("%H:%M"),
            ),
        )
        self.connection.commit()
        return int(cursor.lastrowid)

    def list_all(self, account_id: int | None = None) -> list[sqlite3.Row]:
        self.connection.row_factory = sqlite3.Row
        return self.connection.execute(
            """
            SELECT daily_tasks.*, accounts.name AS account_name,
                latest_completion.completion_date,
                latest_completion.completed_at
            FROM daily_tasks
            JOIN accounts ON accounts.id = daily_tasks.account_id
            LEFT JOIN daily_task_completions AS latest_completion
                ON latest_completion.id = (
                    SELECT completion.id
                    FROM daily_task_completions AS completion
                    WHERE completion.task_id = daily_tasks.id
                    ORDER BY completion.completion_date DESC, completion.id DESC
                    LIMIT 1
                )
            WHERE daily_tasks.is_enabled = 1
                AND (? IS NULL OR daily_tasks.account_id = ?)
            ORDER BY accounts.name COLLATE NOCASE, daily_tasks.task_name COLLATE NOCASE
            """,
            (account_id, account_id),
        ).fetchall()

    def mark_completed(self, task_id: int, completion_date: str) -> bool:
        completed_at = datetime.now(timezone.utc).isoformat()
        cursor = self.connection.execute(
            """
            INSERT OR IGNORE INTO daily_task_completions (
                task_id, completion_date, completed_at
            ) VALUES (?, ?, ?)
            """,
            (task_id, completion_date, completed_at),
        )
        self.connection.commit()
        return cursor.rowcount > 0


class EventRepository:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self.connection = connection

    def create(self, event: EventCreate) -> int:
        cursor = self.connection.execute(
            """
            INSERT INTO events (
                account_id, event_name, start_time, end_time,
                free_attempt_confirmed, notes
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                event.account_id,
                event.event_name,
                event.start_time.astimezone(timezone.utc).isoformat(),
                event.end_time.astimezone(timezone.utc).isoformat(),
                event.free_attempt_confirmed,
                event.notes,
            ),
        )
        self.connection.commit()
        return int(cursor.lastrowid)

    def list_all(self) -> list[sqlite3.Row]:
        self.connection.row_factory = sqlite3.Row
        return self.connection.execute(
            """
            SELECT events.*, accounts.name AS account_name
            FROM events
            JOIN accounts ON accounts.id = events.account_id
            ORDER BY events.start_time
            """
        ).fetchall()


class NotificationRepository:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self.connection = connection

    def lead_time_minutes(self) -> int:
        return _notification_lead_time_minutes(self.connection)

    def set_lead_time_minutes(self, minutes: int) -> None:
        if not 0 <= minutes <= 1440:
            raise ValueError("Notification lead time must be between 0 and 1440 minutes")
        with self.connection:
            self.connection.execute(
                """
                INSERT INTO settings (key, value)
                VALUES ('notification_lead_time_minutes', ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (str(minutes),),
            )
            pending = self.connection.execute(
                """
                SELECT notifications.id, activities.expected_completion
                FROM notifications
                JOIN activities ON activities.id = notifications.activity_id
                WHERE activities.status = 'active'
                    AND notifications.status IN ('scheduled', 'snoozed')
                """
            ).fetchall()
            for notification_id, expected_completion in pending:
                scheduled_at = datetime.fromisoformat(
                    expected_completion
                ) - timedelta(minutes=minutes)
                self.connection.execute(
                    """
                    UPDATE notifications
                    SET scheduled_at = ?, status = 'scheduled', snoozed_until = NULL
                    WHERE id = ?
                    """,
                    (scheduled_at.isoformat(), notification_id),
                )

    def next_due_at(self) -> datetime | None:
        row = self.connection.execute(
            """
            SELECT MIN(
                CASE WHEN notifications.status = 'snoozed'
                    THEN notifications.snoozed_until
                    ELSE notifications.scheduled_at
                END
            )
            FROM notifications
            JOIN activities ON activities.id = notifications.activity_id
            WHERE notifications.status IN ('scheduled', 'snoozed')
                AND activities.status = 'active'
            """
        ).fetchone()
        return datetime.fromisoformat(row[0]) if row and row[0] else None

    def deliver_due(self, now: datetime | None = None) -> list[sqlite3.Row]:
        due_at = (now or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat()
        self.connection.row_factory = sqlite3.Row
        with self.connection:
            rows = self.connection.execute(
                """
                SELECT notifications.*, accounts.name AS account_name,
                    activities.activity_name
                FROM notifications
                JOIN accounts ON accounts.id = notifications.account_id
                JOIN activities ON activities.id = notifications.activity_id
                WHERE notifications.status IN ('scheduled', 'snoozed')
                    AND activities.status = 'active'
                    AND CASE
                        WHEN notifications.status = 'snoozed'
                            THEN notifications.snoozed_until
                        ELSE notifications.scheduled_at
                    END <= ?
                ORDER BY notifications.scheduled_at
                """,
                (due_at,),
            ).fetchall()
            if rows:
                ids = [row["id"] for row in rows]
                placeholders = ",".join("?" for _ in ids)
                self.connection.execute(
                    f"""
                    UPDATE notifications
                    SET status = 'delivered', delivered_at = ?, snoozed_until = NULL
                    WHERE id IN ({placeholders})
                    """,
                    (due_at, *ids),
                )
        return rows

    def list_recent(self, limit: int = 100) -> list[sqlite3.Row]:
        self.connection.row_factory = sqlite3.Row
        return self.connection.execute(
            """
            SELECT notifications.*, accounts.name AS account_name,
                activities.activity_name
            FROM notifications
            JOIN accounts ON accounts.id = notifications.account_id
            JOIN activities ON activities.id = notifications.activity_id
            ORDER BY
                CASE notifications.status
                    WHEN 'scheduled' THEN 0
                    WHEN 'snoozed' THEN 1
                    ELSE 2
                END,
                COALESCE(notifications.snoozed_until, notifications.scheduled_at),
                notifications.id DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()

    def acknowledge(self, notification_id: int) -> bool:
        cursor = self.connection.execute(
            """
            UPDATE notifications
            SET status = 'acknowledged', acknowledged_at = ?
            WHERE id = ? AND status = 'delivered'
            """,
            (datetime.now(timezone.utc).isoformat(), notification_id),
        )
        self.connection.commit()
        return cursor.rowcount > 0

    def snooze(self, notification_id: int, duration_seconds: int) -> bool:
        if duration_seconds <= 0:
            raise ValueError("Snooze duration must be greater than zero")
        until = datetime.now(timezone.utc) + timedelta(seconds=duration_seconds)
        cursor = self.connection.execute(
            """
            UPDATE notifications
            SET status = 'snoozed', snoozed_until = ?
            WHERE id = ? AND status = 'delivered'
            """,
            (until.isoformat(), notification_id),
        )
        self.connection.commit()
        return cursor.rowcount > 0


class ResourceRepository:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self.connection = connection

    def update_balance(self, balance: ResourceBalanceUpdate) -> None:
        self.connection.execute(
            """
            INSERT INTO resource_balances (
                account_id, resource_type, quantity, reserve_quantity, recorded_at
            ) VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(account_id, resource_type) DO UPDATE SET
                quantity = excluded.quantity,
                reserve_quantity = excluded.reserve_quantity,
                recorded_at = CURRENT_TIMESTAMP
            """,
            (
                balance.account_id,
                balance.resource_type.value,
                balance.quantity,
                balance.reserve_quantity,
            ),
        )
        self.connection.commit()

    def list_for_account(self, account_id: int) -> list[sqlite3.Row]:
        self.connection.row_factory = sqlite3.Row
        return self.connection.execute(
            """
            SELECT * FROM resource_balances
            WHERE account_id = ?
            ORDER BY resource_type
            """,
            (account_id,),
        ).fetchall()
