"""Tests for per-responsible-group output-piece accounting and the offline
package verifier (release/teams.py + scripts/verify_package.py).

The rules under test:

* one received output file is one charged piece;
* a file jointly owned by two teams charges one FULL copy to each team;
* the same ``(team, file)`` reached through several entries is charged once;
* a contract ``teamCapacity`` cap blocks sealing when any group is over,
  even if the whole-package byte capacity still fits.
"""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile, ZIP_STORED

from intake.fields import DocumentError
from release.planning import PlanRejected
from release.teams import (
    find_misassigned_members,
    parse_roster,
    read_team_capacity,
    reconcile_bases,
    team_occupancy,
)
from service.routes import Router
from service.workbench import Workbench

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "scripts" / "verify_package.py"
MAIN = {"build": "winter-main", "entry": "map"}
GUIDE = {"build": "winter-main", "entry": "guide"}


def rewrite_zip_receipt(src: Path, dst: Path, mutate) -> None:
    """Copy a ZIP, replacing only origin.json through ``mutate(receipt)``."""
    with ZipFile(src) as zin, ZipFile(dst, "w", compression=ZIP_STORED) as zout:
        for info in zin.infolist():
            data = zin.read(info.filename)
            if info.filename == "origin.json":
                receipt = json.loads(data.decode("utf-8"))
                mutate(receipt)
                data = (json.dumps(receipt, ensure_ascii=False, sort_keys=True,
                                  separators=(",", ":")) + "\n").encode("utf-8")
            zout.writestr(info, data)


class TeamAccountUnitTests(unittest.TestCase):
    def test_capacity_reading_accepts_canonical_and_alias_forms(self):
        self.assertEqual(read_team_capacity({"teamCapacity": {"venue": 3}}, "r"),
                         {"venue": 3})
        self.assertEqual(read_team_capacity({"teamLimits": {"visitor": 2}}, "r"),
                         {"visitor": 2})
        self.assertEqual(
            read_team_capacity(
                {"teamQuotas": [
                    {"team": "venue", "max": 4},
                    {"owner": "visitor", "pieces": 1},
                ]},
                "r",
            ),
            {"venue": 4, "visitor": 1},
        )
        self.assertEqual(read_team_capacity({}, "r"), {})
        self.assertEqual(read_team_capacity({"teamCapacity": None}, "r"), {})
        # Unknown but cap-shaped key spelling is accepted via fallback scan.
        self.assertEqual(
            read_team_capacity({"ownerPieceLimits": {"venue": 2}}, "r"),
            {"venue": 2},
        )
        # Nested per-owner limit rows are tolerated.
        self.assertEqual(
            read_team_capacity({"teamCapacity": {"venue": {"pieces": 4}}}, "r"),
            {"venue": 4},
        )
        # A bare byte-capacity integer must not be mistaken for team caps.
        self.assertEqual(read_team_capacity({"capacity": 1700}, "r"), {})

    def test_capacity_reading_rejects_bad_values(self):
        with self.assertRaises(DocumentError):
            read_team_capacity({"teamCapacity": {"venue": -1}}, "r")
        with self.assertRaises(DocumentError):
            read_team_capacity({"teamCapacity": [{"team": "venue"}]}, "r")
        with self.assertRaises(DocumentError):
            read_team_capacity({"teamCapacity": 7}, "r")

    def test_joint_ownership_charges_full_copy_and_duplicate_credits_collapse(self):
        members = [
            {"path": "a.mjs", "bytes": 10,
             "credits": [{"owner": "venue"}]},
            {"path": "b.mjs", "bytes": 20,
             "credits": [{"owner": "visitor"}, {"owner": "venue"}]},
            {"path": "c.mjs", "bytes": 30,
             "credits": [{"owner": "visitor"}, {"owner": "visitor"}]},
        ]
        account = team_occupancy(members, {"venue": 1, "visitor": 1})
        self.assertEqual(account["distinctFiles"], 3)
        self.assertEqual(account["chargePairs"], 4)
        self.assertEqual(account["usage"], {"venue": 2, "visitor": 2})
        venue = account["byOwner"]["venue"]
        visitor = account["byOwner"]["visitor"]
        # Joint file b counts its FULL 20 bytes to venue as well as visitor.
        self.assertEqual(venue["files"], ["a.mjs", "b.mjs"])
        self.assertEqual(venue["bytes"], 30)
        self.assertEqual(visitor["files"], ["b.mjs", "c.mjs"])
        self.assertEqual(visitor["bytes"], 50)
        self.assertEqual([row["path"] for row in account["jointFiles"]], ["b.mjs"])
        self.assertEqual({b["subject"] for b in account["breaches"]},
                         {"venue", "visitor"})
        self.assertTrue(all(b["code"] == "team-capacity" for b in account["breaches"]))
        cross = reconcile_bases(members)
        self.assertTrue(cross["agree"], cross["differences"])

    def test_roster_and_misassignment_detection(self):
        members = [
            {"path": "labels.mjs", "credits": [{"owner": "visitor"}]},
            {"path": "map.mjs", "credits": [{"owner": "venue"}, {"owner": "visitor"}]},
            {"path": "empty.mjs", "credits": []},
        ]
        roster = parse_roster({"assignments": {"labels.mjs": "venue"}})
        findings = find_misassigned_members(members, roster)
        by_path = {item["path"]: item for item in findings}
        self.assertEqual(by_path["labels.mjs"]["reason"], "roster-mismatch")
        self.assertEqual(by_path["labels.mjs"]["actualOwners"], ["visitor"])
        self.assertEqual(by_path["labels.mjs"]["expectedOwners"], ["venue"])
        self.assertEqual(by_path["empty.mjs"]["reason"], "missing-owner")
        # map.mjs has no roster entry -> not reported.
        self.assertNotIn("map.mjs", by_path)

    def test_cli_module_is_self_contained(self):
        import importlib.util

        spec = importlib.util.spec_from_file_location("verify_package_cli", CLI)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertEqual(
            module.read_team_caps({"venue": 2}, "doc"),
            {"venue": 2},
        )
        rid, caps = module.contract_caps(
            {"releases": [{"id": "winter", "teamLimits": {"venue": 3}}]},
            "winter",
        )
        self.assertEqual((rid, caps), ("winter", {"venue": 3}))
        _rid, fallback_caps = module.contract_caps(
            {"release": "winter", "ownerPieceLimits": {"venue": {"max": 2}}},
            None,
        )
        self.assertEqual(fallback_caps, {"venue": 2})
        roster = module.parse_roster({"teams": {"venue": ["a.mjs"]}})
        self.assertEqual(roster, {"a.mjs": ["venue"]})


class TeamAccountWorkbenchTests(unittest.TestCase):
    def setUp(self):
        (ROOT / ".local").mkdir(exist_ok=True)
        self.scratch = tempfile.TemporaryDirectory(dir=ROOT / ".local")
        self.addCleanup(self.scratch.cleanup)
        root = Path(self.scratch.name)
        self.library = root / "samples"
        shutil.copytree(ROOT / "samples", self.library)
        self.db = root / "workbench.sqlite"
        self.desk = Workbench(self.library, self.db)
        self.clean_dir = root / "clean-machine"
        self.clean_dir.mkdir()

    def replace(self, *entries, desk=None, release="winter"):
        desk = desk or self.desk
        current = desk.current(release)
        return desk.selection(release, {
            "revision": current["basket"]["revision"],
            "selection": list(entries),
        })

    def seal_state(self, state, desk=None, release="winter"):
        desk = desk or self.desk
        return desk.seal(release, {
            "revision": state["basket"]["revision"],
            "stamp": state["plan"]["stamp"],
        })

    def seal_main_guide_zip(self, desk=None):
        desk = desk or self.desk
        state = self.replace(MAIN, GUIDE, desk=desk)
        edition = self.seal_state(state, desk=desk)
        package = desk.editions.deliver("winter", edition["edition"])
        zip_path = self.clean_dir / f"winter-{edition['edition']}.zip"
        zip_path.write_bytes(package.data)
        return state, edition, zip_path

    def tighten_winter_caps(self, venue_limit, visitor_limit=3):
        catalog_path = self.library / "catalog.json"
        document = json.loads(catalog_path.read_text(encoding="utf-8"))
        document["releases"][0]["teamCapacity"] = {
            "venue": venue_limit, "visitor": visitor_limit,
        }
        catalog_path.write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")
        return Workbench(self.library, self.db)

    def run_verifier(self, *args):
        env = {"PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin")}
        command = [sys.executable, "-I", "-B", str(CLI), *map(str, args)]
        proc = subprocess.run(command, capture_output=True, cwd=self.clean_dir, env=env)
        return proc

    def test_generous_caps_seal_and_counts_match_ledger(self):
        state, edition, _zip = self.seal_main_guide_zip()
        account = state["plan"]["teamUsage"]
        self.assertEqual(state["plan"]["teamCounts"], {"venue": 2, "visitor": 2})
        self.assertEqual(state["plan"]["teamOccupancy"]["usage"],
                         {"venue": 2, "visitor": 2})
        self.assertEqual(account["chargePairs"], 4)
        self.assertEqual(account["distinctFiles"], 4)
        self.assertEqual(account["breaches"], [])
        row = self.desk.occupancy("winter", edition["edition"])
        self.assertEqual(row["usage"], {"venue": 2, "visitor": 2})
        self.assertTrue(row["crossCheck"]["agree"])
        self.assertEqual(row["contract"]["teamCapacity"],
                         {"venue": 3, "visitor": 3})
        router = Router(self.desk)
        for path in ("/api/occupancy", "/api/team-usage", "/api/team-occupancy",
                     "/api/team-capacity", "/api/team-accounts"):
            response = router.dispatch(
                "GET", f"{path}?release=winter&edition={edition['edition']}")
            self.assertEqual(response.status, 200, path)
            payload = json.loads(response.body)
            self.assertEqual(payload["usage"], {"venue": 2, "visitor": 2}, path)
            self.assertEqual(payload["teamOccupancy"]["usage"],
                             {"venue": 2, "visitor": 2}, path)

    def test_team_cap_blocks_even_when_byte_capacity_fits(self):
        tight = self.tighten_winter_caps(venue_limit=1)
        state = self.replace(MAIN, GUIDE, desk=tight)
        codes = {finding["code"] for finding in state["plan"]["findings"]}
        self.assertIn("team-capacity", codes)
        self.assertNotIn("capacity", codes)  # 868 B << 1700 B
        self.assertFalse(state["plan"]["ready"])
        breach = next(b for b in state["plan"]["teamUsage"]["breaches"]
                      if b["subject"] == "venue")
        self.assertEqual(breach["pieces"], 2)
        self.assertEqual(breach["limit"], 1)
        with self.assertRaises(PlanRejected):
            self.seal_state(state, desk=tight)
        self.assertEqual(tight.history("winter")["editions"], [])

        router = Router(tight)
        response = router.dispatch(
            "POST", "/api/seal?release=winter",
            {"revision": state["basket"]["revision"], "stamp": state["plan"]["stamp"]},
        )
        self.assertEqual(response.status, 422)
        body = json.loads(response.body)
        self.assertEqual(body["error"], "release-blocked")
        self.assertIn("team-capacity",
                      {f["code"] for f in body["plan"]["findings"]})

    def test_joint_owner_member_charges_full_copy_to_both_teams(self):
        def add_map_input_to_labels(row):
            map_module = next(m for m in row["modules"] if m["id"] == "map-module")
            labels_module = next(m for m in row["modules"] if m["id"] == "labels-module")
            ref = dict(map_module["inputs"][0])
            if not any(item["path"] == ref["path"] for item in labels_module["inputs"]):
                labels_module["inputs"].append(ref)

        edit_json(self.library / "winter-main" / "exports.json", add_map_input_to_labels)
        state, edition, zip_path = self.seal_main_guide_zip()
        account = state["plan"]["teamUsage"]
        labels = next(row for row in account["jointFiles"]
                      if row["path"] == "exhibit/labels.mjs")
        self.assertEqual(labels["owners"], ["venue", "visitor"])
        self.assertEqual(account["usage"], {"venue": 3, "visitor": 2})
        venue = account["byOwner"]["venue"]
        visitor = account["byOwner"]["visitor"]
        # labels.mjs (149 B) is charged in FULL to venue on top of map+palette.
        self.assertEqual(venue["files"],
                         ["exhibit/labels.mjs", "exhibit/map.mjs", "exhibit/palette.mjs"])
        self.assertEqual(venue["bytes"], 337 + 140 + 149)
        self.assertEqual(visitor["files"], ["exhibit/guide.mjs", "exhibit/labels.mjs"])
        self.assertEqual(visitor["bytes"], 242 + 149)
        # Caps 3/3 leave venue exactly at the limit and still allow sealing.
        self.assertEqual(venue["remaining"], 0)
        self.assertTrue(state["plan"]["ready"])

        # The standalone checker recomputes the same joint ledger from the ZIP.
        contract = self.clean_dir / "contract.json"
        contract.write_text(json.dumps({
            "release": "winter",
            "teamCapacity": {"venue": 3, "visitor": 3},
        }, ensure_ascii=False), encoding="utf-8")
        report_json = self.clean_dir / "joint.json"
        proc = self.run_verifier(zip_path, "--contract", contract,
                                  "--format", "json")
        self.assertEqual(proc.returncode, 0, proc.stderr.decode())
        payload = json.loads(proc.stdout.decode("utf-8"))
        self.assertTrue(payload["summary"]["clean"])
        package = payload["packages"][0]
        self.assertEqual(package["account"]["usage"], {"venue": 3, "visitor": 2})
        self.assertTrue(package["crossCheck"]["agree"])
        self.assertTrue(package["physical"]["verified"])
        joint = package["account"]["jointFiles"]
        self.assertEqual([row["path"] for row in joint], ["exhibit/labels.mjs"])
        report_json.write_bytes(proc.stdout)

    def test_offline_checker_reconciles_clean_package_and_writes_report(self):
        _state, edition, zip_path = self.seal_main_guide_zip()
        contract = self.clean_dir / "contract-catalog.json"
        contract.write_text(
            (self.library / "catalog.json").read_text(encoding="utf-8"),
            encoding="utf-8",
        )
        roster = self.clean_dir / "roster.json"
        roster.write_text(json.dumps({
            "teams": {
                "venue": ["exhibit/map.mjs", "exhibit/palette.mjs"],
                "visitor": ["exhibit/guide.mjs", "exhibit/labels.mjs"],
            },
        }, ensure_ascii=False), encoding="utf-8")
        report = self.clean_dir / "team-occupancy-report.md"
        proc = self.run_verifier(
            zip_path, "--contract", contract, "--release", "winter",
            "--roster", roster, "--report", report,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr.decode())
        payload = json.loads(proc.stdout.decode("utf-8"))
        self.assertEqual(payload["summary"]["findings"], 0)
        package = payload["packages"][0]
        self.assertEqual(package["account"]["usage"], {"venue": 2, "visitor": 2})
        self.assertTrue(package["crossCheck"]["agree"])
        self.assertEqual(package["misassigned"], [])
        markdown = report.read_text(encoding="utf-8")
        self.assertIn("团队用量", markdown)
        self.assertIn("exhibit/labels.mjs", markdown)
        self.assertIn("没有归错团队的成员", markdown)

    def test_offline_checker_reports_wrong_team_member_from_tampered_receipt(self):
        _state, _edition, zip_path = self.seal_main_guide_zip()
        tampered = self.clean_dir / "winter-tampered.zip"

        def assign_labels_to_venue(receipt):
            for member in receipt["members"]:
                if member["path"] == "exhibit/labels.mjs":
                    for credit in member["credits"]:
                        credit["owner"] = "venue"

        rewrite_zip_receipt(zip_path, tampered, assign_labels_to_venue)
        roster = self.clean_dir / "authoritative-roster.json"
        roster.write_text(json.dumps({
            "assignments": {"exhibit/labels.mjs": "visitor"},
        }, ensure_ascii=False), encoding="utf-8")
        report = self.clean_dir / "misassigned-report.md"
        proc = self.run_verifier(
            tampered, "--roster", roster, "--report", report)
        self.assertEqual(proc.returncode, 2)
        payload = json.loads(proc.stdout.decode("utf-8"))
        self.assertEqual(payload["summary"]["misassigned"], 1)
        package = payload["packages"][0]
        misassigned = package["misassigned"][0]
        self.assertEqual(misassigned["path"], "exhibit/labels.mjs")
        self.assertEqual(misassigned["actualOwners"], ["venue"])
        self.assertEqual(misassigned["expectedOwners"], ["visitor"])
        codes = {f["code"] for f in package["findings"]}
        self.assertIn("misassigned-team", codes)
        # Physical files still match their digests: the defect is attribution,
        # not the received bytes.
        self.assertTrue(package["physical"]["verified"])
        markdown = report.read_text(encoding="utf-8")
        self.assertIn("归错团队的成员", markdown)
        self.assertIn("exhibit/labels.mjs", markdown)
        self.assertIn("应归 visitor", markdown)

    def test_offline_checker_flags_cap_breach_without_app_code(self):
        _state, _edition, zip_path = self.seal_main_guide_zip()
        contract = self.clean_dir / "tight-contract.json"
        contract.write_text(json.dumps({
            "release": "winter",
            "teamCapacity": {"venue": 1, "visitor": 3},
        }, ensure_ascii=False), encoding="utf-8")
        proc = self.run_verifier(zip_path, "--contract", contract)
        self.assertEqual(proc.returncode, 2)
        payload = json.loads(proc.stdout.decode("utf-8"))
        codes = {f["code"] for f in payload["packages"][0]["findings"]}
        self.assertIn("team-capacity", codes)


def edit_json(path: Path, transform) -> None:
    value = json.loads(path.read_bytes())
    transform(value)
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    unittest.main()
