from enum import Enum
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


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


class ActivityCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    account_id: int = Field(gt=0)
    activity_type: ActivityType
    activity_name: str = Field(min_length=1, max_length=200)
    start_time: datetime
    expected_duration_seconds: int = Field(gt=0)
    status: ActivityStatus = ActivityStatus.ACTIVE
    notes: str | None = None
