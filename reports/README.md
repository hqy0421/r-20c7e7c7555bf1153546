# 团队占用账核对报告（示例产物）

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
python3 scripts/verify_package.py   reports/winter-map-guide.zip   --contract reports/team-contract.json   --roster reports/team-roster.json   --report reports/team-occupancy-report.md

python3 scripts/verify_package.py   reports/winter-map-guide-misassigned.zip   --roster reports/team-roster.json   --report reports/misassigned-member-report.md
# 第二条命令退出码为 2，表示检出归错团队/账实不符。
```

退出码约定：`0` 全部干净；`2` 存在占用账、上限或归属问题；`1` 工具自身
无法读取输入。stdout 始终输出机器可读 JSON。
