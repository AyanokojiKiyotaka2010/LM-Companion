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
- Activity timers for training, construction, research, pact merging, gathering, and custom activities.
- A unified completion timeline with overdue indicators and manual completion.
- Per-account food, wood, stone, ore, and gold balances with protected reserve amounts.
- Suggested resource-bank allocations that respect linked account relationships and reserves.
- UTC timestamp storage and local-time display.

The application works from local data and does not require game access, network connectivity, or an
emulator.
