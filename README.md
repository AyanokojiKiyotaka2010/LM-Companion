# LM Companion

An offline-first Windows desktop companion for tracking Lords Mobile accounts, timers, and resource
balances. Game information is entered manually and stored locally; the application does not connect
to or automate the game.

## Run from source

Requires Python 3.11 or newer.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[test]"
.\.venv\Scripts\python.exe -m lm_companion.main
```

The local database is created in `%LOCALAPPDATA%\LM Companion\companion.sqlite`.

## Current features

- Multiple accounts, including primary and resource-bank accounts.
- Account detail view covering active timers, resources, daily tasks, and events.
- Activity timers for training, construction, research, pact merging, gathering, and custom activities.
- Gathering march details with resource-per-hour efficiency ranking.
- An activity timeline with account and activity-type filters, overdue indicators, manual completion/cancellation, and history.
- Per-account food, wood, stone, ore, and gold balances with protected reserve amounts.
- Suggested resource-bank allocations that respect linked account relationships and reserves.
- Per-account daily tasks with configurable reset times and completion status per reset cycle.
- Manually scheduled events with confirmed free-attempt status.
- Validated local SQLite backup and restore.
- Editable activity timers with rescheduled completion reminders.
- Windows tray notifications with configurable lead time, snoozing and acknowledgement, plus optional Task Scheduler reminders while the app is closed.
- A persistent compact layout option.
- UTC timestamp storage and local-time display.

The application works from local data and does not require game access, network connectivity, or an
emulator. Notification reminders are opt-in from the Notifications page. Windows may require Task
Scheduler permissions; tray notifications also depend on a working Windows notification area.

## Build a Windows application

Install the optional packaging dependency and build:

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[packaging]"
.\scripts\build_windows.ps1
```

The distributable folder is `dist\LMCompanion`. Keep that folder intact when sharing or moving the
application. User data remains in `%LOCALAPPDATA%\LM Companion` and is not included in the build.
