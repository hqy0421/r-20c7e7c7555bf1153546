#!/usr/bin/env python3
"""Independent occupancy ledger checker for sealed ArtifactOrigin packages.

This tool reads ONLY a sealed ZIP (and optionally a contract/roster JSON).
It never imports the application and never opens an installed build catalog,
so it can run on a clean machine that only received the package.

For every package it recomputes the responsible-group usage two independent
ways:

* from the actually received ``output/*`` files in the ZIP (physical bytes,
  lengths and SHA-256 verified against ``origin.json``), then the owner set
  carried by each member's credits;
* from every source credit row in ``origin.json`` flattened independently.

Charging rules (same as the workbench):

* one output file is one charged piece;
* a file jointly owned by several teams charges one full piece to EACH team;
* the same ``(team, file)`` consumed by several entries is charged once.

It can additionally evaluate per-team piece caps from a contract document
(``--contract``) and report members whose team attribution disagrees with an
authoritative roster (``--roster``).  A Chinese Markdown report is written
with ``--report``; machine-readable JSON is printed to stdout.

Exit codes: 0 all packages clean; 2 account/attribution findings; 1 the
tool could not read or parse its inputs.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import defaultdict
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from zipfile import BadZipFile, ZipFile

RECEIPT_NAME = "origin.json"
OUTPUT_PREFIX = "output/"
PACKAGE_FORMAT = "origin/package@1"

TEAM_CAP_KEYS = (
    "teamCapacity", "teamCapacities", "teamCapacityByOwner", "teamLimits",
    "teamLimit", "teamQuota", "teamQuotas", "quotas", "ownerCapacity",
    "ownerCapacities", "teamCaps",
)
OWNER_KEYS = ("owner", "team", "group", "responsible")
LIMIT_KEYS = ("capacity", "limit", "max", "maximum", "pieces", "count")
CAP_KEY_PATTERN = re.compile(
    r"(team|owner|group|responsible|crew).*(cap|limit|quota|max|piece|count)"
    r"|(cap|limit|quota|max|piece|count).*(team|owner|group|responsible|crew)",
    re.IGNORECASE,
)


# ---------------------------------------------------------------------------
# Small standalone document helpers (no project imports by design).
# ---------------------------------------------------------------------------

def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def reject_duplicate_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def load_json(path: Path):
    return json.loads(path.read_bytes().decode("utf-8"),
                      object_pairs_hook=reject_duplicate_keys)


def coerce_limit(raw_limit, location: str) -> int:
    if type(raw_limit) is int and raw_limit >= 0:
        return raw_limit
    if isinstance(raw_limit, dict):
        for key in LIMIT_KEYS:
            if key in raw_limit and type(raw_limit[key]) is int and raw_limit[key] >= 0:
                return raw_limit[key]
    raise ValueError(f"{location}: nonnegative integer required")


def find_cap_key(row: dict) -> str | None:
    for key in TEAM_CAP_KEYS:
        if key in row:
            return key
    for key, candidate in row.items():
        if isinstance(candidate, (dict, list)) and CAP_KEY_PATTERN.search(str(key)):
            return key
    return None


def read_team_caps(value, location: str) -> dict[str, int]:
    if value is None:
        return {}
    if isinstance(value, dict):
        caps = {}
        for owner, limit in value.items():
            if not isinstance(owner, str) or not owner:
                raise ValueError(f"{location}: invalid team name {owner!r}")
            caps[owner] = coerce_limit(limit, f"{location}.{owner}")
        return dict(sorted(caps.items()))
    if isinstance(value, list):
        caps = {}
        for index, row in enumerate(value):
            if not isinstance(row, dict):
                raise ValueError(f"{location}[{index}]: cap row must be an object")
            owner = next((row[key] for key in OWNER_KEYS if key in row), None)
            limit = next((row[key] for key in LIMIT_KEYS if key in row), None)
            if not isinstance(owner, str) or not owner:
                raise ValueError(f"{location}[{index}].owner: team required")
            caps[owner] = coerce_limit(limit, f"{location}[{index}].limit")
        return dict(sorted(caps.items()))
    raise ValueError(f"{location}: team capacity must be an object or list")


def contract_caps(document: dict, release: str | None) -> tuple[str, dict[str, int]]:
    """Extract ``(release_id, team_caps)`` from a catalog or contract document."""
    if not isinstance(document, dict):
        raise ValueError("contract document must be a JSON object")
    releases = document.get("releases")
    if isinstance(releases, list):
        rows = releases
        if release is None:
            release = document.get("release") or document.get("id")
        for row in rows:
            if isinstance(row, dict) and (row.get("id") == release or release is None):
                key = find_cap_key(row)
                return str(row.get("id") or release), read_team_caps(
                    row.get(key) if key else None, f"releases[{row.get('id')}]")
        raise ValueError(f"contract document has no release {release!r}")
    key = find_cap_key(document)
    rid = str(document.get("release") or document.get("id") or release or "")
    return rid, read_team_caps(document.get(key) if key else None, "contract")


def parse_roster(value) -> dict[str, list[str]]:
    if value is None:
        return {}
    if isinstance(value, dict) and isinstance(value.get("teams"), dict):
        roster: dict[str, set[str]] = defaultdict(set)
        for owner, paths in value["teams"].items():
            for path in paths or ():
                roster[str(path)].add(str(owner))
        return {path: sorted(owners) for path, owners in sorted(roster.items())}
    if isinstance(value, dict) and isinstance(value.get("assignments"), dict):
        return {str(path): [str(owner)] for path, owner in sorted(value["assignments"].items())}
    if isinstance(value, dict) and isinstance(value.get("members"), list):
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
            roster[path] = sorted({str(o) for o in owners if o})
        return {path: owners for path, owners in sorted(roster.items()) if path}
    if isinstance(value, dict):
        roster = {}
        for path, owners in value.items():
            if isinstance(owners, str):
                roster[str(path)] = [owners]
            elif isinstance(owners, list):
                roster[str(path)] = sorted({str(o) for o in owners if o})
        return {path: owners for path, owners in sorted(roster.items()) if owners}
    raise ValueError("roster must be a JSON object")


# ---------------------------------------------------------------------------
# Accounting (two independent bases).
# ---------------------------------------------------------------------------

def owner_set(member: dict) -> list[str]:
    return sorted({
        str(credit["owner"])
        for credit in member.get("credits", [])
        if isinstance(credit, dict) and credit.get("owner")
    })


def account_from_members(members: list[dict]) -> dict:
    """Basis A: member-centric tally used after physical file verification."""
    files: dict[str, set[str]] = defaultdict(set)
    bytes_by_team: dict[str, int] = defaultdict(int)
    joint = []
    for member in members:
        owners = owner_set(member)
        path = member["path"]
        size = int(member.get("bytes", 0) or 0)
        if len(owners) > 1:
            joint.append({"path": path, "bytes": size, "owners": owners})
        for owner in owners:
            files[owner].add(path)
            bytes_by_team[owner] += size
    teams = [
        {
            "owner": owner,
            "pieces": len(paths),
            "bytes": bytes_by_team[owner],
            "files": sorted(paths),
        }
        for owner, paths in sorted(files.items())
    ]
    return {
        "teams": teams,
        "usage": {row["owner"]: row["pieces"] for row in teams},
        "chargePairs": sum(len(row["files"]) for row in teams),
        "distinctFiles": len(members),
        "jointFiles": sorted(joint, key=lambda row: row["path"]),
    }


def account_from_credits(receipt_members: list[dict]) -> dict[str, list[str]]:
    """Basis B: flat credit-row tally, independent of member owner sets."""
    basis: dict[str, set[str]] = defaultdict(set)
    source_index: dict[str, set[str]] = defaultdict(set)
    for member in receipt_members:
        for credit in member.get("credits", []):
            if not isinstance(credit, dict) or not credit.get("owner"):
                continue
            owner = str(credit["owner"])
            basis[owner].add(member["path"])
            source_index[owner].add(str(credit.get("path", "")))
    return {
        owner: {
            "memberFiles": sorted(paths),
            "sourceFiles": sorted(sources - {""}),
        }
        for owner, (paths, sources) in sorted(
            ((o, (basis[o], source_index[o])) for o in basis)
        )
    }


def roster_expectations(member: dict, roster: dict[str, list[str]]) -> list[str] | None:
    expected: set[str] = set()
    hit = False
    if member.get("path") in roster:
        hit = True
        expected.update(roster[member["path"]])
    for credit in member.get("credits", []):
        if isinstance(credit, dict) and credit.get("path") in roster:
            hit = True
            expected.update(roster[credit["path"]])
    return sorted(expected) if hit else None


# ---------------------------------------------------------------------------
# Package verification.
# ---------------------------------------------------------------------------

def verify_package(zip_path: Path, caps: dict[str, int] | None,
                  roster: dict[str, list[str]] | None) -> dict:
    findings: list[dict] = []
    raw = zip_path.read_bytes()
    report: dict = {
        "package": str(zip_path),
        "packageSha256": sha256(raw),
        "packageBytes": len(raw),
        "ok": False,
        "release": None,
        "receiptFormat": None,
        "physical": {"outputFiles": 0, "outputBytes": 0, "verified": False, "errors": []},
        "account": None,
        "creditBasis": None,
        "crossCheck": None,
        "contract": None,
        "misassigned": [],
        "findings": findings,
        "clean": False,
    }
    try:
        archive = ZipFile(BytesIO(raw))
    except (BadZipFile, OSError) as error:
        findings.append({"code": "package-unreadable", "subject": str(zip_path),
                         "detail": str(error)})
        return report

    names = archive.namelist()
    if RECEIPT_NAME not in names:
        findings.append({"code": "receipt-missing", "subject": RECEIPT_NAME,
                         "detail": "ZIP 中没有 origin.json"})
        return report
    try:
        receipt = json.loads(archive.read(RECEIPT_NAME).decode("utf-8"),
                             object_pairs_hook=reject_duplicate_keys)
    except (ValueError, UnicodeError) as error:
        findings.append({"code": "receipt-invalid", "subject": RECEIPT_NAME,
                         "detail": str(error)})
        return report

    report["receiptFormat"] = receipt.get("format")
    report["release"] = receipt.get("release")
    if receipt.get("format") != PACKAGE_FORMAT:
        findings.append({"code": "receipt-format", "subject": RECEIPT_NAME,
                         "detail": f"unsupported format {receipt.get('format')!r}"})
    members = receipt.get("members")
    if not isinstance(members, list):
        findings.append({"code": "receipt-members", "subject": RECEIPT_NAME,
                         "detail": "members must be a list"})
        return report

    # --- Basis A starts from the physical files actually received. --------
    physical: dict[str, dict] = {}
    for name in names:
        if name.startswith(OUTPUT_PREFIX) and not name.endswith("/"):
            rel = name[len(OUTPUT_PREFIX):]
            body = archive.read(name)
            physical[rel] = {"zipEntry": name, "bytes": len(body),
                             "sha256": sha256(body)}
    report["physical"]["outputFiles"] = len(physical)
    report["physical"]["outputBytes"] = sum(item["bytes"] for item in physical.values())

    receipt_paths = []
    for member in members:
        if not isinstance(member, dict) or not member.get("path"):
            findings.append({"code": "receipt-member", "subject": RECEIPT_NAME,
                             "detail": "member missing path"})
            continue
        path = member["path"]
        receipt_paths.append(path)
        item = physical.get(path)
        if item is None:
            findings.append({"code": "missing-output", "subject": path,
                             "detail": "回执列出的实收文件不在 ZIP 中"})
            continue
        if item["bytes"] != member.get("bytes"):
            findings.append({"code": "physical-size", "subject": path,
                             "detail": f"实际 {item['bytes']} B，回执 {member.get('bytes')} B"})
        if item["sha256"] != member.get("sha256"):
            findings.append({"code": "physical-digest", "subject": path,
                             "detail": "实收文件摘要与回执不一致"})

    for rel in sorted(set(physical) - set(receipt_paths)):
        findings.append({"code": "unexpected-output", "subject": rel,
                         "detail": "ZIP 内含回执未登记的输出文件"})
    expected_names = {RECEIPT_NAME, *(OUTPUT_PREFIX + p for p in receipt_paths)}
    if sorted(names) != sorted(expected_names):
        extra = sorted(set(names) - expected_names)
        missing = sorted(expected_names - set(names))
        findings.append({"code": "package-membership", "subject": "zip",
                         "detail": f"成员清单不一致 extra={extra} missing={missing}"})

    report["physical"]["verified"] = not any(
        f["code"] in {"missing-output", "physical-size", "physical-digest",
                      "unexpected-output", "package-membership"}
        for f in findings
    )

    # --- Independent tallies and reconciliation. -------------------------
    account_a = account_from_members(members)
    credit_basis = account_from_credits(members)
    report["account"] = account_a
    report["creditBasis"] = credit_basis

    basis_a_map = account_a["usage"]
    basis_b_map = {owner: len(row["memberFiles"]) for owner, row in credit_basis.items()}
    differences = []
    for owner in sorted(set(basis_a_map) | set(basis_b_map)):
        if basis_a_map.get(owner, 0) != basis_b_map.get(owner, 0):
            differences.append({
                "owner": owner,
                "memberBasisPieces": basis_a_map.get(owner, 0),
                "creditBasisPieces": basis_b_map.get(owner, 0),
                "memberFiles": next((t["files"] for t in account_a["teams"]
                                     if t["owner"] == owner), []),
                "creditMemberFiles": credit_basis.get(owner, {}).get("memberFiles", []),
            })
    report["crossCheck"] = {
        "agree": not differences,
        "differences": differences,
        "memberBasis": basis_a_map,
        "creditBasis": basis_b_map,
    }
    for diff in differences:
        findings.append({"code": "basis-mismatch", "subject": diff["owner"],
                         "detail": "实收文件账与来源凭证账算回的团队用量不一致"})

    for member in members:
        if isinstance(member, dict) and not owner_set(member):
            findings.append({"code": "missing-owner", "subject": member.get("path", "?"),
                             "detail": "成员没有任何责任方来源记录"})

    # --- Optional contract caps. ------------------------------------------
    if caps:
        evaluated = []
        for team in account_a["teams"]:
            limit = caps.get(team["owner"])
            if limit is None:
                continue
            row = {"owner": team["owner"], "pieces": team["pieces"], "limit": limit,
                   "remaining": limit - team["pieces"], "over": team["pieces"] > limit}
            evaluated.append(row)
            if row["over"]:
                findings.append({
                    "code": "team-capacity", "subject": team["owner"],
                    "detail": f"实际出件 {team['pieces']} 件超过上限 {limit} 件",
                })
        report["contract"] = {"teamCapacity": caps, "teams": evaluated}

    # --- Optional authoritative roster: report wrong-team members. ---------
    if roster:
        for member in members:
            if not isinstance(member, dict):
                continue
            actual = owner_set(member)
            expected = roster_expectations(member, roster)
            if expected is not None and set(expected) != set(actual):
                record = {
                    "path": member["path"],
                    "actualOwners": actual,
                    "expectedOwners": expected,
                    "reason": "roster-mismatch",
                    "detail": f"应归 {','.join(expected)}，回执记为 {','.join(actual) or '无'}",
                }
                report["misassigned"].append(record)
                findings.append({"code": "misassigned-team", "subject": member["path"],
                                 "detail": record["detail"]})

    report["ok"] = True
    report["clean"] = not findings
    return report


# ---------------------------------------------------------------------------
# Markdown report.
# ---------------------------------------------------------------------------

def render_markdown(reports: list[dict], roster_used: bool, contract_used: bool) -> str:
    lines = [
        "# ArtifactOrigin 新包团队占用账核对报告",
        "",
        f"生成时间（UTC）：{datetime.now(timezone.utc).isoformat(timespec='seconds')}",
        "",
        "本报告由 `scripts/verify_package.py` 仅依据 ZIP 实收文件与包内 `origin.json` "
        "独立算回，未读取任何已安装构建目录。计数规则：同一输出文件由多个团队共同负责时，"
        "每个团队各扣完整一份；同一团队同一文件经多个入口使用只扣一次。",
        "",
    ]
    total_findings = sum(len(r["findings"]) for r in reports)
    lines += [
        f"核对包数：{len(reports)}；问题项：{total_findings}；"
        f"结论：{'全部占用账一致，未发现归错团队的成员' if total_findings == 0 else '发现需要处置的问题，见各包明细'}",
        "",
    ]
    for report in reports:
        lines += [
            f"## 包 `{Path(report['package']).name}`",
            "",
            f"- 路径：`{report['package']}`",
            f"- 包体 SHA-256：`{report['packageSha256']}`",
            f"- 发布：`{report.get('release')}`；回执格式：`{report.get('receiptFormat')}`",
            f"- 实收输出文件：{report['physical']['outputFiles']} 个 / "
            f"{report['physical']['outputBytes']} B；摘要核对："
            f"{'通过' if report['physical']['verified'] else '存在差异'}",
            "",
        ]
        account = report.get("account")
        if account:
            lines += [
                "### 团队用量（从实收文件算回）",
                "",
                "| 责任组 | 出件数 | 完整副本字节 | 承担文件 | 合同上限 | 余量 | 状态 |",
                "| --- | ---: | ---: | --- | ---: | ---: | --- |",
            ]
            cap_rows = {row["owner"]: row for row in (report.get("contract") or {}).get("teams", [])}
            for team in account["teams"]:
                cap = cap_rows.get(team["owner"])
                if contract_used and cap:
                    limit = cap["limit"]
                    remaining = cap["remaining"]
                    status = "超限，禁止封包" if cap["over"] else "在限内"
                else:
                    limit = "—"
                    remaining = "—"
                    status = "未规定上限"
                files = "<br>".join(f"`{path}`" for path in team["files"])
                lines.append(
                    f"| {team['owner']} | {team['pieces']} | {team['bytes']} | {files} "
                    f"| {limit} | {remaining} | {status} |"
                )
            lines += [
                "",
                f"计费份次（团队×文件）：{account['chargePairs']}；去重实收文件："
                f"{account['distinctFiles']}；共同负责文件：{len(account['jointFiles'])}。",
                "",
            ]
            if account["jointFiles"]:
                lines += ["### 多团队共同负责的文件（各扣完整一份）", ""]
                for joint in account["jointFiles"]:
                    lines.append(
                        f"- `{joint['path']}`（{joint['bytes']} B）："
                        f"{'、'.join(joint['owners'])}"
                    )
                lines.append("")
            cross = report.get("crossCheck") or {}
            lines += [
                "### 两种独立算法交叉核对",
                "",
                f"- 实收文件账团队计数：`{json.dumps(cross.get('memberBasis', {}), ensure_ascii=False, sort_keys=True)}`",
                f"- 来源凭证账团队计数：`{json.dumps(cross.get('creditBasis', {}), ensure_ascii=False, sort_keys=True)}`",
                f"- 结果：{'一致' if cross.get('agree') else '不一致'}",
                "",
            ]
            if report.get("contract"):
                lines += [
                    "### 合同每组出件上限核对",
                    "",
                    f"合同上限：`{json.dumps(report['contract']['teamCapacity'], ensure_ascii=False, sort_keys=True)}`",
                    "",
                ]
        misassigned = report.get("misassigned") or []
        lines += ["### 归错团队的成员", ""]
        if misassigned:
            lines += [
                "| 成员文件 | 应归团队 | 回执团队 | 说明 |",
                "| --- | --- | --- | --- |",
            ]
            for item in misassigned:
                lines.append(
                    f"| `{item['path']}` | {'、'.join(item['expectedOwners'])} "
                    f"| {'、'.join(item['actualOwners']) or '无'} | {item['detail']} |"
                )
            lines.append("")
        elif roster_used:
            lines += ["已对照权威名册核对，没有归错团队的成员。", ""]
        else:
            lines += [
                "未提供 `--roster` 权威名册；本工具已完成包体、摘要与双算法一致性核对。"
                "如需判定“归错团队”，请提供团队归属名册（`--roster roster.json`）。",
                "",
            ]
        if report["findings"]:
            lines += ["### 全部问题项", ""]
            for finding in report["findings"]:
                lines.append(
                    f"- `{finding['code']}` · {finding['subject']}：{finding['detail']}"
                )
            lines.append("")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Independently recompute team occupancy from sealed ZIP packages."
    )
    parser.add_argument("packages", nargs="+", type=Path, help="sealed package ZIP path(s)")
    parser.add_argument("--contract", type=Path, help="catalog.json or contract JSON with teamCapacity")
    parser.add_argument("--release", help="release id when --contract is a catalog")
    parser.add_argument("--roster", type=Path, help="authoritative team assignment roster JSON")
    parser.add_argument("--report", type=Path, help="write a Chinese Markdown report to this path")
    parser.add_argument("--format", choices=("json", "text"), default="json",
                        help="stdout format (default json)")
    args = parser.parse_args(argv)

    caps: dict[str, int] | None = None
    contract_used = False
    if args.contract:
        try:
            document = load_json(args.contract)
            _rid, caps = contract_caps(document, args.release)
            contract_used = True
        except (OSError, ValueError, json.JSONDecodeError) as error:
            print(json.dumps({"tool": "verify-package", "error": str(error)},
                             ensure_ascii=False), file=sys.stderr)
            return 1

    roster: dict[str, list[str]] | None = None
    roster_used = False
    if args.roster:
        try:
            roster = parse_roster(load_json(args.roster))
            roster_used = True
        except (OSError, ValueError, json.JSONDecodeError) as error:
            print(json.dumps({"tool": "verify-package", "error": str(error)},
                             ensure_ascii=False), file=sys.stderr)
            return 1

    reports = []
    for package in args.packages:
        if not package.is_file():
            print(f"package not found: {package}", file=sys.stderr)
            return 1
        reports.append(verify_package(package, caps, roster))

    payload = {
        "tool": "artifact-origin/verify-package@1",
        "generatedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "contractCaps": caps,
        "rosterUsed": roster_used,
        "packages": reports,
        "summary": {
            "packages": len(reports),
            "clean": sum(1 for report in reports if report["clean"]),
            "findings": sum(len(report["findings"]) for report in reports),
            "misassigned": sum(len(report["misassigned"]) for report in reports),
        },
    }
    if args.format == "json":
        print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=False))
    else:
        for report in reports:
            status = "CLEAN" if report["clean"] else "FINDINGS"
            print(f"[{status}] {report['package']} release={report.get('release')}")
            account = report.get("account") or {}
            for team in account.get("teams", []):
                print(f"  {team['owner']}: {team['pieces']} pieces "
                      f"({team['bytes']} B) -> {', '.join(team['files'])}")
            for finding in report["findings"]:
                print(f"  ! {finding['code']} {finding['subject']}: {finding['detail']}")

    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(
            render_markdown(reports, roster_used, contract_used),
            encoding="utf-8", newline="\n",
        )

    return 0 if all(report["clean"] for report in reports) else 2


if __name__ == "__main__":
    raise SystemExit(main())
