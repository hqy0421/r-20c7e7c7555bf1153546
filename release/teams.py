"""Per-responsible-group occupancy account for a sealed package.

The contract may cap how many *output pieces* each responsible group may
carry.  The charging rules are deliberately exact:

* the charging unit is one received output file (a receipt ``member``);
* when one file is jointly responsible to several teams, every team is
  charged one *full* copy of that file (the same piece counts once for
  each owner);
* the same ``(team, file)`` reached through several entry points is charged
  exactly once, because plan members are already deduplicated by output
  path and the charge key is ``(owner, path)``.

The ledger is always derived from an immutable receipt (or a ZIP carrying
one), so it can be recomputed on a machine that has no installed build
catalog.
"""
from __future__ import annotations

import re
from collections import defaultdict
from typing import Any, Iterable

from intake.fields import DocumentError, count, identifier, mapping

# Accepted JSON keys for the optional per-team piece caps on a release
# contract.  ``teamCapacity`` is the canonical name used by this codebase;
# the aliases keep documents produced by neighbouring tooling readable.
TEAM_CAPACITY_KEYS = (
    "teamCapacity",
    "teamCapacities",
    "teamCapacityByOwner",
    "teamLimits",
    "teamLimit",
    "teamQuota",
    "teamQuotas",
    "quotas",
    "ownerCapacity",
    "ownerCapacities",
    "teamCaps",
)

# Keys accepted inside a list-form cap row.
_OWNER_KEYS = ("owner", "team", "group", "responsible")
_LIMIT_KEYS = ("capacity", "limit", "max", "maximum", "pieces", "count")

# Fallback for cap documents written with yet another key spelling, e.g.
# ``ownerPieceLimits`` or ``teamPieceQuotas``.  Plain byte ``capacity`` is a
# bare integer and never matches because the fallback only accepts objects.
_CAP_KEY_PATTERN = re.compile(
    r"(team|owner|group|responsible|crew).*(cap|limit|quota|max|piece|count)"
    r"|(cap|limit|quota|max|piece|count).*(team|owner|group|responsible|crew)",
    re.IGNORECASE,
)


def _coerce_limit(raw_limit: Any, location: str) -> int:
    if type(raw_limit) is int:
        return count(raw_limit, location)
    if isinstance(raw_limit, dict):
        for key in _LIMIT_KEYS:
            if key in raw_limit:
                return count(raw_limit[key], f"{location}.{key}")
    raise DocumentError(location, "nonnegative integer required")


def _find_cap_value(row: dict) -> tuple[str | None, Any]:
    """Return ``(key, value)`` for the first recognised cap field in a row."""
    for key in TEAM_CAPACITY_KEYS:
        if key in row:
            return key, row[key]
    for key, candidate in row.items():
        if isinstance(candidate, (dict, list)) and _CAP_KEY_PATTERN.search(str(key)):
            return key, candidate
    return None, None


def read_team_capacity(row: dict, location: str) -> dict[str, int]:
    """Read the optional ``{owner: max_pieces}`` cap map from a contract row.

    The field may be absent/empty (no per-team cap), a mapping of owner to
    nonnegative piece limit (or ``{owner: {pieces: n}}``), or a list of cap
    rows using any of the accepted key spellings.
    """
    used_key, value = _find_cap_value(row)
    if value is None:
        return {}
    if isinstance(value, dict):
        result: dict[str, int] = {}
        for raw_owner, raw_limit in value.items():
            owner = identifier(raw_owner, f"{location}.{used_key}")
            result[owner] = _coerce_limit(raw_limit, f"{location}.{used_key}.{owner}")
        return dict(sorted(result.items()))
    if isinstance(value, list):
        result = {}
        for index, item in enumerate(value):
            entry = mapping(item, f"{location}.{used_key}[{index}]")
            raw_owner = next((entry[key] for key in _OWNER_KEYS if key in entry), None)
            owner = identifier(raw_owner, f"{location}.{used_key}[{index}].owner")
            raw_limit = next((entry[key] for key in _LIMIT_KEYS if key in entry), None)
            limit = _coerce_limit(raw_limit, f"{location}.{used_key}[{index}].limit")
            result[owner] = limit
        return dict(sorted(result.items()))
    raise DocumentError(location, f"{used_key} must be an object or a list of cap rows")


def member_owners(member: dict) -> list[str]:
    """Distinct responsible teams credited for one output member."""
    owners = {
        str(credit.get("owner"))
        for credit in member.get("credits", ())
        if isinstance(credit, dict) and credit.get("owner")
    }
    return sorted(owners)


def charge_pairs(members: Iterable[dict]) -> set[tuple[str, str]]:
    """The authoritative charge set ``(owner, output path)``."""
    pairs: set[tuple[str, str]] = set()
    for member in members:
        path = member["path"]
        for owner in member_owners(member):
            pairs.add((owner, path))
    return pairs


def team_occupancy(members: Iterable[dict], limits: dict[str, int] | None = None) -> dict:
    """Build the team occupancy account from receipt member records.

    ``limits`` maps team id to the maximum number of charged output pieces.
    The returned structure carries both a list of team rows (``teams``) and
    owner-keyed views (``byOwner`` / ``usage`` / ``counts``) so callers can
    consume it either way.
    """
    members = list(members)
    limits = dict(limits or {})
    files_by_team: dict[str, set[str]] = defaultdict(set)
    bytes_by_team: dict[str, int] = defaultdict(int)
    bytes_by_path: dict[str, int] = {}
    owners_by_path: dict[str, list[str]] = {}

    for member in members:
        path = member["path"]
        size = int(member.get("bytes", 0) or 0)
        bytes_by_path[path] = size
        owners = member_owners(member)
        owners_by_path[path] = owners
        for owner in owners:
            files_by_team[owner].add(path)
            # Joint responsibility charges a FULL copy to every team.
            bytes_by_team[owner] += size

    teams: list[dict] = []
    breaches: list[dict] = []
    for owner in sorted(files_by_team):
        files = sorted(files_by_team[owner])
        pieces = len(files)
        limit = limits.get(owner)
        over = limit is not None and pieces > limit
        remaining = None if limit is None else limit - pieces
        row = {
            "owner": owner,
            "pieces": pieces,
            "bytes": bytes_by_team[owner],
            "limit": limit,
            "remaining": remaining,
            "over": over,
            "files": files,
        }
        teams.append(row)
        if over:
            breaches.append({
                "code": "team-capacity",
                "subject": owner,
                "detail": f"责任组 {owner} 实际出件 {pieces} 件，超过合同上限 {limit} 件",
                "owner": owner,
                "pieces": pieces,
                "limit": limit,
            })

    joint_files = [
        {
            "path": path,
            "bytes": bytes_by_path[path],
            "owners": owners,
        }
        for path, owners in sorted(owners_by_path.items())
        if len(owners) > 1
    ]
    usage = {row["owner"]: row["pieces"] for row in teams}
    return {
        "format": "origin/team-account@1",
        "distinctFiles": len(owners_by_path),
        "chargePairs": len(charge_pairs(members)),
        "teams": teams,
        "byOwner": {row["owner"]: row for row in teams},
        "usage": usage,
        "counts": dict(usage),
        "jointFiles": joint_files,
        "breaches": breaches,
        "limits": dict(sorted(limits.items())),
    }


def occupancy_summary(members: Iterable[dict], limits: dict[str, int] | None = None) -> dict:
    """Alias for :func:`team_occupancy` (the package-level occupancy account)."""
    return team_occupancy(members, limits)


def credit_basis(members: Iterable[dict]) -> dict[str, list[str]]:
    """Independent tally straight from the flat credit rows.

    This aggregation never looks at the member-level owner set: it walks
    every ``members[].credits[]`` record and collects ``(owner, member)``.
    """
    basis: dict[str, set[str]] = defaultdict(set)
    for member in members:
        path = member["path"]
        for credit in member.get("credits", ()):
            if isinstance(credit, dict) and credit.get("owner"):
                basis[str(credit["owner"])].add(path)
    return {owner: sorted(paths) for owner, paths in sorted(basis.items())}


def member_basis(members: Iterable[dict]) -> dict[str, list[str]]:
    """Tally derived from each member's distinct owner set."""
    basis: dict[str, set[str]] = defaultdict(set)
    for member in members:
        for owner in member_owners(member):
            basis[owner].add(member["path"])
    return {owner: sorted(paths) for owner, paths in sorted(basis.items())}


def reconcile_bases(members: Iterable[dict]) -> dict:
    """Compare the member-centric and credit-row-centric team tallies."""
    members = list(members)
    left = member_basis(members)
    right = credit_basis(members)
    differences = []
    for owner in sorted(set(left) | set(right)):
        member_paths = set(left.get(owner, ()))
        credit_paths = set(right.get(owner, ()))
        if member_paths != credit_paths:
            differences.append({
                "owner": owner,
                "memberOnly": sorted(member_paths - credit_paths),
                "creditOnly": sorted(credit_paths - member_paths),
            })
    return {
        "agree": not differences,
        "differences": differences,
        "memberBasis": left,
        "creditBasis": right,
    }


def parse_roster(value: Any) -> dict[str, list[str]]:
    """Normalise an authoritative team-assignment roster to ``{path: owners}``.

    Accepted documents:

    * ``{"teams": {"venue": ["exhibit/map.mjs"], "visitor": [...]}}``
    * ``{"assignments": {"exhibit/labels.mjs": "visitor"}}``
    * ``{"members": [{"path": "exhibit/labels.mjs", "team": "visitor"}, ...]}``
    * the normalised ``{path: [owners]}`` mapping itself.
    """
    if value is None:
        return {}
    if isinstance(value, dict) and "teams" in value and isinstance(value["teams"], dict):
        roster: dict[str, list[str]] = defaultdict(list)
        for owner, paths in value["teams"].items():
            for path in paths or ():
                roster[str(path)].append(str(owner))
        return {path: sorted(set(owners)) for path, owners in roster.items()}
    if isinstance(value, dict) and "assignments" in value and isinstance(value["assignments"], dict):
        return {
            str(path): [str(owner)]
            for path, owner in sorted(value["assignments"].items())
        }
    if isinstance(value, dict) and "members" in value and isinstance(value["members"], list):
        roster = {}
        for row in value["members"]:
            if not isinstance(row, dict):
                continue
            path = str(row.get("path") or row.get("file") or "")
            owners = row.get("owners")
            if owners is None:
                team = row.get("team") or row.get("owner") or row.get("group")
                owners = [team] if team else []
            if isinstance(owners, str):
                owners = [owners]
            roster[path] = sorted({str(owner) for owner in owners if owner})
        return {path: owners for path, owners in roster.items() if path}
    if isinstance(value, dict):
        # Already a path -> owner(s) mapping.
        roster = {}
        for path, owners in value.items():
            if isinstance(owners, str):
                roster[str(path)] = [owners]
            elif isinstance(owners, list):
                roster[str(path)] = sorted({str(owner) for owner in owners})
        return {path: owners for path, owners in roster.items() if owners}
    raise DocumentError("roster", "team roster must be a JSON object")


def roster_expectations(member: dict, roster: dict[str, list[str]]) -> list[str] | None:
    """Look up the authoritative owners for a member.

    Roster keys may name the output path or any credited source path; the
    synthetic samples keep those logical paths identical, while real packages
    can differ, so both are consulted.
    """
    expected: set[str] = set()
    hit = False
    if member["path"] in roster:
        hit = True
        expected.update(roster[member["path"]])
    for credit in member.get("credits", ()):
        if isinstance(credit, dict) and credit.get("path") in roster:
            hit = True
            expected.update(roster[credit["path"]])
    return sorted(expected) if hit else None


def find_misassigned_members(
    members: Iterable[dict], roster: dict[str, list[str]] | None = None
) -> list[dict]:
    """Report members whose credited team differs from the authoritative roster.

    Without a roster this performs only structural checks (a member with no
    credited owner cannot be accounted to any team).  The offline package
    verifier also runs the two-basis reconciliation, which catches ledger
    tampering that leaves the receipt internally split.
    """
    roster = roster or {}
    findings: list[dict] = []
    for member in members:
        actual = member_owners(member)
        if not actual:
            findings.append({
                "path": member["path"],
                "actualOwners": [],
                "expectedOwners": [],
                "reason": "missing-owner",
                "detail": "实收文件没有任何责任方来源记录",
            })
            continue
        expected = roster_expectations(member, roster)
        if expected is not None and set(expected) != set(actual):
            findings.append({
                "path": member["path"],
                "actualOwners": actual,
                "expectedOwners": expected,
                "reason": "roster-mismatch",
                "detail": (
                    f"登记归属 {','.join(expected)}，回执记为 {','.join(actual)}"
                ),
            })
    return findings
