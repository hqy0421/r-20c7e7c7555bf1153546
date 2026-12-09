# ArtifactOrigin 新包团队占用账核对报告

生成时间（UTC）：2026-12-09T22:58:04+00:00

本报告由 `scripts/verify_package.py` 仅依据 ZIP 实收文件与包内 `origin.json` 独立算回，未读取任何已安装构建目录。计数规则：同一输出文件由多个团队共同负责时，每个团队各扣完整一份；同一团队同一文件经多个入口使用只扣一次。

核对包数：1；问题项：1；结论：发现需要处置的问题，见各包明细

## 包 `winter-map-guide-misassigned.zip`

- 路径：`/workspace/reports/winter-map-guide-misassigned.zip`
- 包体 SHA-256：`0f8c2f15215142766b4cabb072006b410cb03661ca912b42c91bf4d93b9c3e9f`
- 发布：`winter`；回执格式：`origin/package@1`
- 实收输出文件：4 个 / 868 B；摘要核对：通过

### 团队用量（从实收文件算回）

| 责任组 | 出件数 | 完整副本字节 | 承担文件 | 合同上限 | 余量 | 状态 |
| --- | ---: | ---: | --- | ---: | ---: | --- |
| venue | 3 | 626 | `exhibit/labels.mjs`<br>`exhibit/map.mjs`<br>`exhibit/palette.mjs` | — | — | 未规定上限 |
| visitor | 1 | 242 | `exhibit/guide.mjs` | — | — | 未规定上限 |

计费份次（团队×文件）：4；去重实收文件：4；共同负责文件：0。

### 两种独立算法交叉核对

- 实收文件账团队计数：`{"venue": 3, "visitor": 1}`
- 来源凭证账团队计数：`{"venue": 3, "visitor": 1}`
- 结果：一致

### 归错团队的成员

| 成员文件 | 应归团队 | 回执团队 | 说明 |
| --- | --- | --- | --- |
| `exhibit/labels.mjs` | visitor | venue | 应归 visitor，回执记为 venue |

### 全部问题项

- `misassigned-team` · exhibit/labels.mjs：应归 visitor，回执记为 venue

