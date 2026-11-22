"""读取并校验 data 目录下的 JSON Lines 资料。

资料缺失值写作 null；编号按原表保留。本模块只做结构与引用完整性校验，
业务核算在 engine 中完成。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class Group:
    group: str
    students: int
    access: str
    splittable: bool


@dataclass(frozen=True)
class Period:
    period: str
    weekday: str
    start: int
    end: int

    @property
    def minutes(self) -> int:
        return self.end - self.start


@dataclass(frozen=True)
class Venue:
    venue: str
    capacity: int
    access: tuple[str, ...]
    turnover: int
    categories: tuple[str, ...]


@dataclass(frozen=True)
class Staff:
    staff: str
    qualifications: tuple[str, ...]
    periods: tuple[str, ...]


@dataclass(frozen=True)
class Booking:
    event: str
    period: str
    groups: tuple[str, ...]
    venue: str
    category: str
    staff: str
    locked: bool


@dataclass(frozen=True)
class Observation:
    observation: str
    event: str
    group: str
    students: int
    minutes: int


@dataclass(frozen=True)
class ScenarioRow:
    scenario: str
    row: str
    unavailable_kind: str
    unavailable: str
    periods: tuple[str, ...]


@dataclass(frozen=True)
class Alternative:
    plan: str
    event: str
    period: str
    venue: str
    category: str
    staff: str


@dataclass(frozen=True)
class Rule:
    rule: str
    group: str
    category: str
    weekly_minimum: int
    minimum_session: int
    substitute_for: tuple[str, ...]


@dataclass
class Dataset:
    groups: dict[str, Group]
    periods: dict[str, Period]
    venues: dict[str, Venue]
    staff: dict[str, Staff]
    bookings: dict[str, Booking]
    observations: list[Observation]
    scenarios: dict[str, list[ScenarioRow]]
    alternatives: dict[str, list[Alternative]]
    rules: list[Rule]
    manifest: dict[str, list[str]] = field(default_factory=dict)


def _read_jsonl(path: Path) -> list[dict]:
    records: list[dict] = []
    with path.open(encoding="utf-8") as stream:
        for number, line in enumerate(stream, 1):
            line = line.strip()
            if not line:
                continue
            record = json.loads(line)
            if not isinstance(record, dict):
                raise ValueError(f"{path.name} 第 {number} 行不是对象记录")
            records.append(record)
    return records


def load_dataset(directory: str | Path) -> Dataset:
    directory = Path(directory)
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    raw: dict[str, list[dict]] = {}
    for name, columns in manifest.items():
        path = directory / f"{name}.jsonl"
        records = _read_jsonl(path)
        for number, record in enumerate(records, 1):
            if set(record.keys()) != set(columns):
                raise ValueError(f"{name} 第 {number} 行的字段与登记格式不符")
        raw[name] = records

    groups = {
        r["group"]: Group(r["group"], int(r["students"]), r["access"], bool(r["splittable"]))
        for r in raw["groups"]
    }
    periods = {
        r["period"]: Period(r["period"], r["weekday"], int(r["start"]), int(r["end"]))
        for r in raw["periods"]
    }
    venues = {
        r["venue"]: Venue(
            r["venue"], int(r["capacity"]), tuple(r["access"]),
            int(r["turnover"]), tuple(r["categories"]),
        )
        for r in raw["venues"]
    }
    staff = {
        r["staff"]: Staff(
            r["staff"], tuple(r["qualifications"]), tuple(r["periods"])
        )
        for r in raw["staff"]
    }
    bookings = {
        r["event"]: Booking(
            r["event"], r["period"], tuple(r["groups"]), r["venue"],
            r["category"], r["staff"], bool(r["locked"]),
        )
        for r in raw["bookings"]
    }
    observations = [
        Observation(r["observation"], r["event"], r["group"], int(r["students"]), int(r["minutes"]))
        for r in raw["observations"]
    ]
    scenarios: dict[str, list[ScenarioRow]] = {}
    for r in raw["scenarios"]:
        row = ScenarioRow(
            r["scenario"], r["row"], r["unavailable_kind"], r["unavailable"], tuple(r["periods"])
        )
        scenarios.setdefault(r["scenario"], []).append(row)
    alternatives: dict[str, list[Alternative]] = {}
    for r in raw["alternatives"]:
        alt = Alternative(
            r["plan"], r["event"], r["period"], r["venue"], r["category"], r["staff"]
        )
        alternatives.setdefault(r["plan"], []).append(alt)
    rules = [
        Rule(
            r["rule"], r["group"], r["category"], int(r["weekly_minimum"]),
            int(r["minimum_session"]), tuple(r["substitute_for"]),
        )
        for r in raw["opportunity"]
    ]

    data = Dataset(groups, periods, venues, staff, bookings, observations,
                   scenarios, alternatives, rules, manifest)
    _validate_references(data)
    return data


def _validate_references(data: Dataset) -> None:
    for booking in data.bookings.values():
        if booking.period not in data.periods:
            raise ValueError(f"bookings {booking.event} 引用未知时段 {booking.period}")
        for group in booking.groups:
            if group not in data.groups:
                raise ValueError(f"bookings {booking.event} 引用未知群组 {group}")
        if booking.venue not in data.venues:
            raise ValueError(f"bookings {booking.event} 引用未知场地 {booking.venue}")
        if booking.staff not in data.staff:
            raise ValueError(f"bookings {booking.event} 引用未知人员 {booking.staff}")
    for observation in data.observations:
        if observation.event not in data.bookings:
            raise ValueError(f"observations {observation.observation} 引用未知活动 {observation.event}")
        if observation.group not in data.groups:
            raise ValueError(f"observations {observation.observation} 引用未知群组 {observation.group}")
    for rows in data.scenarios.values():
        for row in rows:
            for period in row.periods:
                if period not in data.periods:
                    raise ValueError(f"scenarios {row.row} 引用未知时段 {period}")
            if row.unavailable_kind == "venue" and row.unavailable not in data.venues:
                raise ValueError(f"scenarios {row.row} 引用未知场地 {row.unavailable}")
            if row.unavailable_kind == "staff" and row.unavailable not in data.staff:
                raise ValueError(f"scenarios {row.row} 引用未知人员 {row.unavailable}")
    for plan, rows in data.alternatives.items():
        for alt in rows:
            if alt.event not in data.bookings:
                raise ValueError(f"alternatives {plan}/{alt.event} 引用未知活动")
            if alt.period not in data.periods:
                raise ValueError(f"alternatives {plan}/{alt.event} 引用未知时段 {alt.period}")
            if alt.venue not in data.venues:
                raise ValueError(f"alternatives {plan}/{alt.event} 引用未知场地 {alt.venue}")
            if alt.staff not in data.staff:
                raise ValueError(f"alternatives {plan}/{alt.event} 引用未知人员 {alt.staff}")
    for rule in data.rules:
        if rule.group not in data.groups:
            raise ValueError(f"opportunity {rule.rule} 引用未知群组 {rule.group}")
