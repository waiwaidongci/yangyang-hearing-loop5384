from pydantic import BaseModel, ConfigDict, Field
from typing import Annotated

from pydantic import constr


class MergeCreate(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    left_label: Annotated[str, constr(strip_whitespace=True, min_length=1, max_length=64)]
    right_label: Annotated[str, constr(strip_whitespace=True, min_length=1, max_length=64)]
    note: str = Field(min_length=4, max_length=1000)


class MergeRetract(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    note: str = Field(min_length=4, max_length=1000)


class MergeInfo(BaseModel):
    id: int
    left_label: str
    right_label: str
    note: str
    retracts_id: int | None
    created_at: str
    active: bool


class ConflictInfo(BaseModel):
    merge_id: int
    kind: str
    dataset_id: int
    detail: str
    created_at: str


class MergeStatus(BaseModel):
    merge_revision: int
    active_pairs: list[list[str]]
    partition_version: int
    record_count: int
    pending_conflicts: list[ConflictInfo]
