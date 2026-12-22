"""Hợp đồng cho các cột *_json của bảng products_sku — phía Python."""
from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, TypeAdapter, model_validator

from .enums import MediaType, SizeTieBreak


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


# aliases_json: ["áo polo", "polo basic"]
Aliases = TypeAdapter(
    Annotated[list[Annotated[str, StringConstraints(min_length=1, max_length=80)]], Field(max_length=50)]
)


class VariantStock(_Strict):
    model_id: int
    color: str | None = None
    size: str | None = None
    stock: int = Field(ge=0)
    price_vnd: int | None = Field(default=None, ge=0)


class VariantsStock(_Strict):
    synced_at_ms: int = Field(ge=0)
    variants: list[VariantStock]


class Range(_Strict):
    min: float = Field(ge=0)
    max: float = Field(ge=0)

    @model_validator(mode="after")
    def _order(self) -> "Range":
        if self.max < self.min:
            raise ValueError("max phải >= min")
        return self

    def contains(self, v: float) -> bool:
        return self.min <= v <= self.max


class SizeRule(_Strict):
    size: str = Field(min_length=1)
    height_cm: Range
    weight_kg: Range


class SizeChartDisplay(_Strict):
    title: str | None = None
    headers: list[str] = Field(min_length=1)
    rows: list[list[str]]


class SizeRules(_Strict):
    size_order: list[str] = Field(min_length=1)
    tie_break: SizeTieBreak
    rules: list[SizeRule] = Field(min_length=1)
    chart: SizeChartDisplay | None = None

    @model_validator(mode="after")
    def _consistent(self) -> "SizeRules":
        if len(set(self.size_order)) != len(self.size_order):
            raise ValueError("size_order trùng lặp")
        sizes = [r.size for r in self.rules]
        if len(set(sizes)) != len(sizes):
            raise ValueError("rules có size trùng lặp")
        unknown = set(sizes) - set(self.size_order)
        if unknown:
            raise ValueError(f"rules chứa size không có trong size_order: {sorted(unknown)}")
        return self


class BrollEntry(_Strict):
    key: Annotated[str, StringConstraints(pattern=r"^[a-z0-9_]{1,64}$")]
    color: str | None = None
    media_path: str = Field(min_length=1)
    media_type: MediaType


class BrollMap(_Strict):
    entries: list[BrollEntry]

    @model_validator(mode="after")
    def _unique_keys(self) -> "BrollMap":
        keys = [e.key for e in self.entries]
        if len(set(keys)) != len(keys):
            raise ValueError("broll key trùng lặp")
        return self

