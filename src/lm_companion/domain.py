from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone, tzinfo

from lm_companion.models import ResourceType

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


@dataclass(frozen=True)
class GatheringOption:
    activity_id: int
    activity_name: str
    resource_type: ResourceType
    tile_level: int
    expected_quantity: int
    outbound_travel_seconds: int
    gathering_duration_seconds: int
    return_travel_seconds: int

    @property
    def total_duration_seconds(self) -> int:
        return (
            self.outbound_travel_seconds
            + self.gathering_duration_seconds
            + self.return_travel_seconds
        )


def calculate_completion(start_time: datetime, duration_seconds: int) -> datetime:
    if duration_seconds <= 0:
        raise ValueError("Duration must be greater than zero")
    start_utc = start_time.astimezone(timezone.utc)
    return start_utc + timedelta(seconds=duration_seconds)


def calculate_remaining(expected_completion: datetime, now: datetime) -> timedelta:
    completion_utc = expected_completion.astimezone(timezone.utc)
    now_utc = now.astimezone(timezone.utc)
    return completion_utc - now_utc


def gathering_efficiency(expected_quantity: int, total_duration_seconds: int) -> float:
    if expected_quantity < 0:
        raise ValueError("Expected quantity cannot be negative")
    if total_duration_seconds <= 0:
        raise ValueError("Total march duration must be greater than zero")
    return expected_quantity / total_duration_seconds


def rank_gathering_options(
    options: list[GatheringOption],
    required_resource: ResourceType | None = None,
) -> list[GatheringOption]:
    candidates = [
        option for option in options
        if required_resource is None or option.resource_type == required_resource
    ]
    return sorted(
        candidates,
        key=lambda option: gathering_efficiency(
            option.expected_quantity, option.total_duration_seconds
        ),
        reverse=True,
    )


def reset_cycle_date(
    now: datetime,
    reset_time: time,
    local_timezone: tzinfo | None = None,
) -> date:
    local_now = now.astimezone(local_timezone)
    if local_now.timetz().replace(tzinfo=None) < reset_time:
        return local_now.date() - timedelta(days=1)
    return local_now.date()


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
