from __future__ import annotations

from dataclasses import dataclass, field

from intake.fields import (
    DocumentError, canonical, count, identifier, label, mapping, sha256,
    unique, unique_names,
)
from lineage.origin import Credit, Finding
from release.teams import read_team_capacity


@dataclass(frozen=True, order=True)
class Pick:
    build: str
    entry: str

    @classmethod
    def read(cls, value, location):
        row = mapping(value, location)
        return cls(
            identifier(row.get("build"), location),
            identifier(row.get("entry"), location),
        )

    def record(self):
        return {"build": self.build, "entry": self.entry}

    @property
    def key(self):
        return f"{self.build}:{self.entry}"


@dataclass(frozen=True)
class Contract:
    release: str
    title: str
    owners: frozenset[str]
    capacity: int
    sequence: int
    team_capacity: dict[str, int] = field(default_factory=dict)

    @classmethod
    def read(cls, value, location):
        row = mapping(value, location)
        return cls(
            release=identifier(row.get("id"), location),
            title=label(row.get("title"), location),
            owners=frozenset(unique_names(row, "owners", location)),
            capacity=count(row.get("capacity"), location),
            sequence=count(row.get("sequence"), location),
            team_capacity=read_team_capacity(row, location),
        )

    def check_credit(self, credit: Credit) -> set[Finding]:
        issues = set()
        if credit.owner not in self.owners:
            issues.add(Finding("owner-outside-contract", credit.path, credit.owner))
        if credit.release != self.release:
            issues.add(Finding("source-release", credit.path, credit.release))
        return issues

    @property
    def teamCapacity(self) -> dict[str, int]:
        """Camel-case view of the per-team piece caps."""
        return dict(self.team_capacity)

    @property
    def teamLimits(self) -> dict[str, int]:
        return dict(self.team_capacity)

    def record(self):
        return {
            "release": self.release,
            "title": self.title,
            "owners": sorted(self.owners),
            "capacity": self.capacity,
            "sequence": self.sequence,
            "teamCapacity": dict(sorted(self.team_capacity.items())),
            "teamLimits": dict(sorted(self.team_capacity.items())),
        }

    @property
    def stamp(self):
        return sha256(canonical(self.record()))


class Contracts:
    def __init__(self, rows):
        contracts = [
            Contract.read(row, f"releases[{index}]")
            for index, row in enumerate(rows)
        ]
        self.by_key = unique(contracts, lambda item: item.release, "releases")

    def get(self, key: str) -> Contract:
        if key not in self.by_key:
            raise DocumentError("release", f"unknown release {key}")
        return self.by_key[key]

    def list(self):
        return [
            contract.record()
            for contract in sorted(self.by_key.values(), key=lambda item: item.sequence)
        ]
