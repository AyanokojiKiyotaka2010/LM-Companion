from enum import Enum
from datetime import datetime, time, timezone

from pydantic import BaseModel, ConfigDict, Field, model_validator


class AccountType(str, Enum):
    MAIN = "main"
    RESOURCE_BANK = "resource_bank"
    SECONDARY = "secondary"
    CUSTOM = "custom"


class AccountCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=100)
    account_type: AccountType
    kingdom: str | None = Field(default=None, max_length=100)
    player_id: str | None = Field(default=None, max_length=100)
    is_primary: bool = False
    parent_account_id: int | None = None


class ActivityType(str, Enum):
    TRAINING = "training"
    CONSTRUCTION = "construction"
    RESEARCH = "research"
    PACT_MERGING = "pact_merging"
    GATHERING = "gathering"
    CUSTOM = "custom"


class ActivityStatus(str, Enum):
    ACTIVE = "active"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


class ResourceType(str, Enum):
    FOOD = "food"
    WOOD = "wood"
    STONE = "stone"
    ORE = "ore"
    GOLD = "gold"


class ResourceBalanceUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    account_id: int = Field(gt=0)
    resource_type: ResourceType
    quantity: int = Field(ge=0)
    reserve_quantity: int = Field(default=0, ge=0)


class GatheringDetails(BaseModel):
    model_config = ConfigDict(extra="forbid")

    resource_type: ResourceType
    tile_level: int = Field(ge=1, le=5)
    expected_quantity: int = Field(gt=0)
    outbound_travel_seconds: int = Field(gt=0)
    gathering_duration_seconds: int = Field(gt=0)
    return_travel_seconds: int = Field(gt=0)

    @property
    def total_duration_seconds(self) -> int:
        return (
            self.outbound_travel_seconds
            + self.gathering_duration_seconds
            + self.return_travel_seconds
        )


class ActivityCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    account_id: int = Field(gt=0)
    activity_type: ActivityType
    activity_name: str = Field(min_length=1, max_length=200)
    start_time: datetime
    expected_duration_seconds: int = Field(gt=0)
    status: ActivityStatus = ActivityStatus.ACTIVE
    notes: str | None = None
    gathering_details: GatheringDetails | None = None

    @model_validator(mode="after")
    def validate_gathering_details(self) -> "ActivityCreate":
        if self.activity_type == ActivityType.GATHERING:
            if self.gathering_details is None:
                raise ValueError("Gathering activities require march details")
            if self.expected_duration_seconds != self.gathering_details.total_duration_seconds:
                raise ValueError("Gathering duration must equal the march duration total")
        elif self.gathering_details is not None:
            raise ValueError("March details are only valid for gathering activities")
        return self


class DailyTaskCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    account_id: int = Field(gt=0)
    task_name: str = Field(min_length=1, max_length=120)
    reset_time: time = time(0, 0)


class EventCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    account_id: int = Field(gt=0)
    event_name: str = Field(min_length=1, max_length=160)
    start_time: datetime
    end_time: datetime
    free_attempt_confirmed: bool = False
    notes: str | None = None

    @model_validator(mode="after")
    def validate_event_times(self) -> "EventCreate":
        if self.start_time.tzinfo is None or self.end_time.tzinfo is None:
            raise ValueError("Event start and end times must include a timezone")
        if self.end_time.astimezone(timezone.utc) <= self.start_time.astimezone(timezone.utc):
            raise ValueError("Event end time must be after its start time")
        return self
