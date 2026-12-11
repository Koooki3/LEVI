"""Read-only, bounded review documents; never imports or executes a policy."""

from __future__ import annotations

import json
import os
import re
import stat
from datetime import datetime, timedelta
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .reset_harness import HarnessError

REVIEW_ID = re.compile(r"[A-Za-z0-9_-]{1,80}\Z")
MAX_REVIEW_BYTES = 1024 * 1024
MAX_REVIEWS = 100
MAX_CATALOG_BYTES = 8 * MAX_REVIEW_BYTES
Text = Annotated[str, Field(min_length=1, max_length=1000)]
Count = Annotated[int, Field(ge=0, le=2**53 - 1)]
Duration = Annotated[float, Field(ge=0, le=2**53 - 1, allow_inf_nan=False)]
Texts = Annotated[list[Text], Field(max_length=1000)]
Status = Literal["pass", "fail", "unknown"]


class _Closed(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class _Gap(_Closed):
    after_frame: Count
    before_frame: Count
    delta_ms: Duration
    source: Text


class _Breakpoint(_Closed):
    frame: Count
    stage: Text
    reason: Text
    source: Text


class _Hash(_Closed):
    name: Text
    sha256: Annotated[
        str, Field(min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$")
    ]


class _Episode(_Closed):
    episode_id: Text
    frames: Annotated[int, Field(ge=1, le=2**53 - 1)]
    clock_gaps: Annotated[list[_Gap], Field(max_length=1000)]
    breakpoints: Annotated[list[_Breakpoint], Field(max_length=1000)]
    unknown: Texts
    source_hashes: Annotated[list[_Hash], Field(min_length=1, max_length=100)]

    @model_validator(mode="after")
    def bounds(self):
        if any(
            not 1 <= gap.after_frame < gap.before_frame <= self.frames
            for gap in self.clock_gaps
        ) or any(not 1 <= point.frame <= self.frames for point in self.breakpoints):
            raise ValueError("frame outside episode")
        if len({item.name for item in self.source_hashes}) != len(self.source_hashes):
            raise ValueError("duplicate source hash")
        return self


class _Recorded(_Closed):
    source: Literal["recorded_data"]
    frames: Count
    episodes: Annotated[list[_Episode], Field(max_length=100)]
    unknown: Texts

    @model_validator(mode="after")
    def totals(self):
        if self.frames != sum(item.frames for item in self.episodes):
            raise ValueError("frame total mismatch")
        if len({item.episode_id for item in self.episodes}) != len(self.episodes):
            raise ValueError("duplicate episode")
        return self


class _Check(_Closed):
    id: Text
    status: Status
    source: Text
    reason: Text


class _Contract(_Closed):
    source: Literal["production_injected_io", "fixture"]
    status: Status
    production_contract_used: bool
    checks: Annotated[list[_Check], Field(max_length=1000)]

    @model_validator(mode="after")
    def claims(self):
        if self.production_contract_used != (self.source == "production_injected_io"):
            raise ValueError("production source mismatch")
        if len({item.id for item in self.checks}) != len(self.checks):
            raise ValueError("duplicate check")
        if self.status == "pass" and (
            not self.production_contract_used
            or not self.checks
            or any(item.status != "pass" for item in self.checks)
        ):
            raise ValueError("unsupported contract pass")
        return self


class _Calls(_Closed):
    count: Count
    total_elapsed_ms: Duration
    source: Text


class ReviewDocument(_Closed):
    schema_: Literal["levi.reset_harness.review.v1"] = Field(alias="schema")
    review_id: Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,80}$")]
    execution_mode: Literal["offline"]
    physical_execution: Literal[False]
    created_at: Text
    recorded: _Recorded
    contract: _Contract
    policy_calls: _Calls
    limits: Annotated[list[Text], Field(min_length=1, max_length=1000)]

    @model_validator(mode="before")
    @classmethod
    def offline_only(cls, value):
        if not isinstance(value, dict) or value.get("physical_execution") is not False:
            raise ValueError("physical execution must be false")
        if (
            not isinstance(value.get("review_id"), str)
            or REVIEW_ID.fullmatch(value["review_id"]) is None
        ):
            raise ValueError("invalid review ID")
        return value

    @model_validator(mode="after")
    def timestamp(self):
        when = datetime.fromisoformat(self.created_at)
        if "T" not in self.created_at or when.utcoffset() != timedelta(0):
            raise ValueError("timestamp must be UTC")
        return self


def validate_review(value: object) -> dict:
    """Validate a producer's summary, without authenticating its provenance."""
    encoded = json.dumps(value, allow_nan=False, ensure_ascii=False).encode("utf-8")
    if len(encoded) > MAX_REVIEW_BYTES:
        raise ValueError("review too large")
    return ReviewDocument.model_validate(value).model_dump(by_alias=True)


def _pairs(items):
    value = {}
    for key, item in items:
        if key in value:
            raise ValueError("duplicate JSON key")
        value[key] = item
    return value


class ReviewStore:
    """Only fixed review IDs under the configured harness workspace are readable."""

    def __init__(self, harness_root: Path):
        self.harness_root = harness_root

    def _root(self) -> int:
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        parent = os.open(self.harness_root, flags)
        try:
            return os.open("reviews", flags, dir_fd=parent)
        finally:
            os.close(parent)

    def _get(self, root: int, review_id: str) -> tuple[dict, int]:
        directory = os.open(
            review_id, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=root
        )
        try:
            descriptor = os.open(
                "review.json",
                os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                dir_fd=directory,
            )
            try:
                info = os.fstat(descriptor)
                if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_REVIEW_BYTES:
                    raise ValueError("invalid review file")
                with os.fdopen(descriptor, "rb", closefd=False) as stream:
                    data = stream.read(MAX_REVIEW_BYTES + 1)
                if len(data) > MAX_REVIEW_BYTES:
                    raise ValueError("review too large")
            finally:
                os.close(descriptor)
        finally:
            os.close(directory)
        value = validate_review(json.loads(data, object_pairs_hook=_pairs))
        if value["review_id"] != review_id:
            raise ValueError("review ID mismatch")
        return value, len(data)

    def get(self, review_id: str) -> dict:
        if REVIEW_ID.fullmatch(review_id) is None:
            raise HarnessError(422, "invalid_review_id")
        try:
            root = self._root()
            try:
                return self._get(root, review_id)[0]
            finally:
                os.close(root)
        except FileNotFoundError:
            raise HarnessError(404, "review_not_found") from None
        except (OSError, ValueError, RecursionError):
            raise HarnessError(422, "invalid_review") from None

    def catalog(self) -> dict:
        result = {
            "schema": "levi.reset_harness.reviews.v1",
            "reviews": [],
            "issues": [],
        }
        try:
            root = self._root()
        except FileNotFoundError:
            return result
        except OSError:
            raise HarnessError(422, "invalid_review_store") from None
        try:
            with os.scandir(root) as entries:
                names = []
                for entry in entries:
                    # Names that are not review IDs are ignored below, so they
                    # must not use up the limit either.
                    if REVIEW_ID.fullmatch(entry.name) is None:
                        continue
                    if len(names) >= MAX_REVIEWS:
                        raise HarnessError(422, "review_store_limit")
                    names.append(entry.name)
            size = 0
            for name in sorted(names, reverse=True):
                if REVIEW_ID.fullmatch(name) is None:
                    continue
                try:
                    value, length = self._get(root, name)
                    size += length
                    if size > MAX_CATALOG_BYTES:
                        raise ValueError("catalog limit")
                    result["reviews"].append(value)
                except (OSError, ValueError, RecursionError):
                    result["issues"].append(
                        {"review_id": name, "code": "invalid_review"}
                    )
        finally:
            os.close(root)
        return result
