"""Generate the concrete team-occupancy report artifacts under ``reports/``.

This is a reproducible demonstration driver for the offline requirement:

1. seal the canonical two-entry winter basket (``winter-main:map`` +
   ``winter-main:guide``) through the real workbench in a throwaway copy of
   the sample catalog;
2. drive ``scripts/verify_package.py`` as a **standalone** checker against
   the resulting ZIP only (isolated interpreter, contract and roster are
   plain JSON files next to the report);
3. build a deliberately attribution-tampered package whose
   ``exhibit/labels.mjs`` receipt credit names ``venue`` while the authoritative
   roster says ``visitor``, and let the checker emit the
   "归错团队的成员" report;
4. evaluate a tightened per-team cap (``venue <= 1``) offline to show the
   team-capacity block is observable from the package alone.

The generated Markdown/JSON reports and the two ZIP fixtures are committed to
``reports/`` as examples.  The checker itself never imports this application.
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import shutil
from pathlib import Path
from zipfile import ZipFile, ZIP_STORED

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from service.workbench import Workbench  # noqa: E402

REPORTS = ROOT / "reports"
CLI = ROOT / "scripts" / "verify_package.py"
MAIN = {"build": "winter-main", "entry": "map"}
GUIDE = {"build": "winter-main", "entry": "guide"}


def write_json(path: Path, value) -> None:
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=False) + "\n",
        encoding="utf-8", newline="\n",
    )


def rewrite_receipt(src: Path, dst: Path, mutate) -> None:
    with ZipFile(src) as zin, ZipFile(dst, "w", compression=ZIP_STORED) as zout:
        for info in zin.infolist():
            data = zin.read(info.filename)
            if info.filename == "origin.json":
                receipt = json.loads(data.decode("utf-8"))
                mutate(receipt)
                data = (json.dumps(receipt, ensure_ascii=False, sort_keys=True,
                                  separators=(",", ":")) + "\n").encode("utf-8")
            zout.writestr(info, data)


def run_checker(zip_path: Path, *extra: Path, report: Path) -> tuple[int, dict]:
    command = [
        sys.executable, "-I", "-B", str(CLI), str(zip_path),
        *[str(item) for item in extra],
        "--report", str(report),
    ]
    proc = subprocess.run(command, capture_output=True, cwd=REPORTS)
    stdout = proc.stdout.decode("utf-8")
    payload = json.loads(stdout)
    json_path = report.with_suffix(".json")
    write_json(json_path, payload)
    if proc.returncode not in (0, 2):
        raise RuntimeError(
            f"verifier failed for {zip_path}: rc={proc.returncode}\n"
            f"stderr={proc.stderr.decode('utf-8')}\nstdout={stdout}"
        )
    return proc.returncode, payload


def main() -> int:
    REPORTS.mkdir(parents=True, exist_ok=True)
    (ROOT / ".local").mkdir(exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="team-reports-", dir=ROOT / ".local"))
    try:
        library = work / "samples"
        shutil.copytree(ROOT / "samples", library)
        desk = Workbench(library, work / "reports.sqlite")
        current = desk.current("winter")
        state = desk.selection("winter", {
            "revision": current["basket"]["revision"],
            "selection": [MAIN, GUIDE],
        })
        edition = desk.seal("winter", {
            "revision": state["basket"]["revision"],
            "stamp": state["plan"]["stamp"],
        })
        package = desk.editions.deliver("winter", edition["edition"])
        genuine_zip = REPORTS / "winter-map-guide.zip"
        genuine_zip.write_bytes(package.data)
        print(f"sealed winter edition {edition['edition']} -> {genuine_zip} "
              f"({len(package.data)} bytes, checksum {package.checksum[:16]}…)")

        contract = REPORTS / "team-contract.json"
        write_json(contract, {
            "format": "origin/team-contract@1",
            "release": "winter",
            "title": "冬季展馆 · 每组实际出件上限（示例摘录）",
            "capacity": 1700,
            "teamCapacity": {"venue": 3, "visitor": 3},
        })
        roster = REPORTS / "team-roster.json"
        write_json(roster, {
            "format": "origin/team-roster@1",
            "teams": {
                "venue": ["exhibit/map.mjs", "exhibit/palette.mjs"],
                "visitor": ["exhibit/guide.mjs", "exhibit/labels.mjs"],
            },
        })

        rc, clean = run_checker(
            genuine_zip,
            "--contract", contract,
            "--roster", roster,
            report=REPORTS / "team-occupancy-report.md",
        )
        assert rc == 0, clean["summary"]
        pkg = clean["packages"][0]
        print("clean account:", pkg["account"]["usage"],
              "crossCheck:", pkg["crossCheck"]["agree"])

        tight = REPORTS / "team-contract-tight.json"
        write_json(tight, {
            "format": "origin/team-contract@1",
            "release": "winter",
            "title": "冬季展馆 · 收紧后的每组出件上限（演示）",
            "capacity": 1700,
            "teamCapacity": {"venue": 1, "visitor": 3},
        })
        rc, blocked = run_checker(
            genuine_zip,
            "--contract", tight,
            report=REPORTS / "team-capacity-blocked-report.md",
        )
        assert rc == 2
        codes = {f["code"] for f in blocked["packages"][0]["findings"]}
        assert "team-capacity" in codes, codes
        print("tight cap findings:", codes)

        tampered_zip = REPORTS / "winter-map-guide-misassigned.zip"

        def misassign_labels(receipt: dict) -> None:
            for member in receipt["members"]:
                if member["path"] == "exhibit/labels.mjs":
                    for credit in member["credits"]:
                        credit["owner"] = "venue"

        rewrite_receipt(genuine_zip, tampered_zip, misassign_labels)
        rc, wrong = run_checker(
            tampered_zip,
            "--roster", roster,
            report=REPORTS / "misassigned-member-report.md",
        )
        assert rc == 2
        assert wrong["summary"]["misassigned"] == 1
        item = wrong["packages"][0]["misassigned"][0]
        assert item["path"] == "exhibit/labels.mjs", item
        print("misassigned member:", item["path"], item["actualOwners"],
              "!=", item["expectedOwners"])
    finally:
        shutil.rmtree(work, ignore_errors=True)

    (REPORTS / "README.md").write_text(
        """# 团队占用账核对报告（示例产物）

这些文件由 `scripts/make_team_reports.py` 生成，演示
`scripts/verify_package.py` 在**没有安装构建目录**的机器上，仅凭 ZIP 与
可选 JSON 独立算回责任组用量并报告归错团队的成员。

## 产物

| 文件 | 说明 |
| --- | --- |
| `winter-map-guide.zip` | 真实封包：选择 `winter-main:map` 与 `winter-main:guide` 两个入口，整包 868 B（合同字节容量 1700 B）。 |
| `team-contract.json` | 合同中的每组出件上限摘录：`venue ≤ 3`、`visitor ≤ 3`。 |
| `team-roster.json` | 权威团队归属名册（按团队列出成员文件）。 |
| `team-occupancy-report.md` / `.json` | 干净包核对结果：`venue=2` 件（`map`、`palette`），`visitor=2` 件（`guide`、`labels`）；实收文件账与来源凭证账一致；名册无错配。 |
| `team-contract-tight.json` | 收紧上限：`venue ≤ 1`（实际 2 件）。 |
| `team-capacity-blocked-report.md` / `.json` | 即使整包字节量远低于容量，离线核对仍报 `team-capacity` 并以退出码 2 结束。 |
| `winter-map-guide-misassigned.zip` | **故意篡改的自检夹具**：只把 `origin.json` 中 `exhibit/labels.mjs` 的责任方从 `visitor` 改成 `venue`；ZIP 内 `output/*` 实收字节与摘要均未改动。 |
| `misassigned-member-report.md` / `.json` | 对照 `team-roster.json` 检出的归错团队成员：`exhibit/labels.mjs`（回执记为 `venue`，名册应为 `visitor`），退出码 2。 |

## 在干净机器上复现

只需 Python 3.12 标准库与这些文件，不需要 `samples/<build>/` 构建目录：

```sh
python3 scripts/verify_package.py \
  reports/winter-map-guide.zip \
  --contract reports/team-contract.json \
  --roster reports/team-roster.json \
  --report reports/team-occupancy-report.md

python3 scripts/verify_package.py \
  reports/winter-map-guide-misassigned.zip \
  --roster reports/team-roster.json \
  --report reports/misassigned-member-report.md
# 第二条命令退出码为 2，表示检出归错团队/账实不符。
```

退出码约定：`0` 全部干净；`2` 存在占用账、上限或归属问题；`1` 工具自身
无法读取输入。stdout 始终输出机器可读 JSON。
""",
        encoding="utf-8", newline="\n",
    )
    print(f"reports written to {REPORTS}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
