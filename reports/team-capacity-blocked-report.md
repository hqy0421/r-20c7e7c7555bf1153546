# ArtifactOrigin 新包团队占用账核对报告

生成时间（UTC）：2026-12-09T22:58:04+00:00

本报告由 `scripts/verify_package.py` 仅依据 ZIP 实收文件与包内 `origin.json` 独立算回，未读取任何已安装构建目录。计数规则：同一输出文件由多个团队共同负责时，每个团队各扣完整一份；同一团队同一文件经多个入口使用只扣一次。

核对包数：1；问题项：1；结论：发现需要处置的问题，见各包明细

## 包 `winter-map-guide.zip`

- 路径：`/workspace/reports/winter-map-guide.zip`
- 包体 SHA-256：`c6847fb17b9ee05fcc4118a019bee238b94d9abe0bcfa19e60c2207048d96fd6`
- 发布：`winter`；回执格式：`origin/package@1`
- 实收输出文件：4 个 / 868 B；摘要核对：通过

### 团队用量（从实收文件算回）

| 责任组 | 出件数 | 完整副本字节 | 承担文件 | 合同上限 | 余量 | 状态 |
| --- | ---: | ---: | --- | ---: | ---: | --- |
| venue | 2 | 477 | `exhibit/map.mjs`<br>`exhibit/palette.mjs` | 1 | -1 | 超限，禁止封包 |
| visitor | 2 | 391 | `exhibit/guide.mjs`<br>`exhibit/labels.mjs` | 3 | 1 | 在限内 |

计费份次（团队×文件）：4；去重实收文件：4；共同负责文件：0。

### 两种独立算法交叉核对

- 实收文件账团队计数：`{"venue": 2, "visitor": 2}`
- 来源凭证账团队计数：`{"venue": 2, "visitor": 2}`
- 结果：一致

### 合同每组出件上限核对

合同上限：`{"venue": 1, "visitor": 3}`

### 归错团队的成员

未提供 `--roster` 权威名册；本工具已完成包体、摘要与双算法一致性核对。如需判定“归错团队”，请提供团队归属名册（`--roster roster.json`）。

### 全部问题项

- `team-capacity` · venue：实际出件 2 件超过上限 1 件

