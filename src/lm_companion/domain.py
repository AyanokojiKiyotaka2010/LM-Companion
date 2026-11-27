from dataclasses import dataclass
from datetime import datetime, timedelta, timezone


@dataclass(frozen=True)
class BankAvailability:
    account_id: int
    account_name: str
    quantity: int
    reserve_quantity: int = 0


@dataclass(frozen=True)
class BankAllocation:
    account_id: int
    account_name: str
    quantity: int


def calculate_completion(start_time: datetime, duration_seconds: int) -> datetime:
    if duration_seconds <= 0:
        raise ValueError("Duration must be greater than zero")
    start_utc = start_time.astimezone(timezone.utc)
    return start_utc + timedelta(seconds=duration_seconds)


def calculate_remaining(expected_completion: datetime, now: datetime) -> timedelta:
    completion_utc = expected_completion.astimezone(timezone.utc)
    now_utc = now.astimezone(timezone.utc)
    return completion_utc - now_utc


def suggest_bank_allocations(
    required_quantity: int,
    current_quantity: int,
    banks: list[BankAvailability],
) -> tuple[list[BankAllocation], int]:
    if required_quantity < 0 or current_quantity < 0:
        raise ValueError("Resource quantities cannot be negative")

    deficit = max(0, required_quantity - current_quantity)
    allocations: list[BankAllocation] = []
    for bank in banks:
        if bank.quantity < 0 or bank.reserve_quantity < 0:
            raise ValueError("Bank balances and reserves cannot be negative")
        available = max(0, bank.quantity - bank.reserve_quantity)
        amount = min(deficit, available)
        if amount:
            allocations.append(
                BankAllocation(bank.account_id, bank.account_name, amount)
            )
            deficit -= amount
        if not deficit:
            break
    return allocations, deficit
