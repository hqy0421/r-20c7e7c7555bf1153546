# ArtifactOrigin · 构建来源台

ArtifactOrigin 审查本仓自制、可再分发的展馆前端构建。它读取本地安装目录的 manifest、模块导出与源文件引用，按发布合同决定收录范围，并将结果封为含来源清单的 ZIP。样本模块作为构建字节核对，工作台不执行这些模块。

## Windows 本机

需要 CPython 3.12（可通过 Windows Python Launcher 的 `py -3.12` 调用）、Node.js 22.4 或以上、npm，以及 Chrome 或 Edge。运行时只使用 Python 标准库和浏览器原生模块。没有 npm 安装依赖，空依赖树锁在 `package-lock.json`。

```powershell
npm run build
npm test
py -3.12 -B -m service.httpd
```

访问 [http://127.0.0.1:8120](http://127.0.0.1:8120)。可通过 `--port` 指定端口、用 `--db` 指定 SQLite 库。默认将工作篮、版次及包体放在 `.local/editions.sqlite`。停止后用原命令可继续查看留档。构建命令生成独立的 `dist/artifact-origin`，切换到该目录后使用相同的 Python 启动命令。

`npm test` 运行原生 Python 单测和独立 Chrome/Edge 进程。可用 `ORIGIN_CHROME` 指定浏览器可执行文件，用 `ORIGIN_BROWSER_REPORT` 指定时序和资源明细 JSON 文件，用 `ORIGIN_STAGE` 让浏览器测试启动独立的构建目录。浏览器探针使用临时本地数据库及独立浏览器配置目录。

## 样本操作

1. 在「构建档案」打开冬季主构建的展厅地图。跟踪地图、调色及展品名称块。展开块或点击源文件可看责任、修订、导出和反向消费关系。
2. 将主构建地图选入工作篮。放行后点击「合入发布包」，在「发布留档」下载 ZIP。加入主构建语音导览再生成一版，查看两版差异。展品名称只收录一次，同时保留两条消费关系。
3. 工作篮中改选「冬季构建 · 缺修订证据」的地图，保存预检后会显示调色输入修订不符。主馆和附馆地图同时收录会出现同路径冲突。
4. 点击源文件的「查此修订」可找到已经封包的实际使用。目标发布切换为春季后可处理独立的大厅自助台。

`samples/inputs` 是可维护的原始小模块。用 `py -3.12 -B scripts/make_samples.py` 重建三类证据和产物，原始及输出样本均随基线提供。应用安装清单只指向这些合成构建。

## 入口与持久化

- `service.httpd` 提供回环 UI 与 JSON API。读档从 `/api/library`、`/api/build`、`/api/trace`、`/api/chunk` 和 `/api/source` 进入。
- 工作篮使用 `/api/basket`。选择保存时携带当前修订，封包通过 `/api/seal` 绑定同一修订及预检指纹。已成功的同一批准可幂等重试。
- `/api/history`、`/api/receipt`、`/api/package`、`/api/usage` 和 `/api/compare` 读取实际留档。`/api/audit` 核对包体、回执与成员索引，`/api/footprint` 区分入口的独占和共享输出，`/api/occupancy`（别名 `/api/team-usage`、`/api/team-occupancy`）返回每个责任组的实际出件账、合同上限、共同负责文件与双算法交叉核对，`/api/reconcile` 将已封存来源与现场构建进行只读复查。ZIP 中的 `origin.json` 记录合同、构建指纹和每个输出的责任来源。

## 责任组出件上限与离线占用账

合同的每个发布可在 `catalog.json` 的发布行上用 `teamCapacity`（兼容 `teamLimits`、`teamQuotas`、`ownerCapacity` 等别名，值为 `{责任组: 每件上限}` 或 `[{team/owner, capacity/limit/max}]` 行列表）规定**每个责任组实际出件数上限**。字节容量 `capacity` 仍按整包去重字节判定；团队上限按下面的计账规则独立判定，任一责任组超限都会产生 `team-capacity` 阻断 finding，预检显示「暂缓合入」且封包返回 422——即使整包字节量远低于 `capacity`。当前冬季合同为 `venue ≤ 3`、`visitor ≤ 3`，春季为 `venue ≤ 2`、`visitor ≤ 2`。

计账单位是**一份实收输出文件**（回执 `members[].path`，即 ZIP 内 `output/...`），键为 `(责任组, 文件路径)`：

- 同一文件由两个团队共同负责（成员凭据含两个不同 owner）时，每个团队各扣**完整一份**（件数 +1，字节按完整大小计入各组）；
- 同一 `(团队, 文件)` 被多个入口使用（如 `exhibit/labels.mjs` 同时服务 `map` 与 `guide`）只扣一次：计划成员本就按输出路径去重，团队账再以 `(owner, path)` 集合收敛；
- 因此选 `winter-main:map` + `winter-main:guide` 时，`venue` 计 `exhibit/map.mjs`、`exhibit/palette.mjs` 共 2 件（477 B），`visitor` 计 `exhibit/guide.mjs`、`exhibit/labels.mjs` 共 2 件（391 B），计费份次 4、去重文件 4。

预检页「责任组实际出件与合同上限」面板实时展示该账；留档回执的「查看团队占用账」按钮打开 `/api/occupancy` 视图，包含每组件数/字节/余量、共同负责文件和「实收成员账 vs 扁平来源凭证账」交叉核对。

### 离线核对新包（无需构建目录）

`scripts/verify_package.py` 只用 Python 3.12 标准库，**不导入应用、不读取 `samples/<build>/`**，在只拿到 ZIP 的干净机器上即可运行。它先核验 ZIP 物理 `output/*` 的长度与 SHA-256、成员清单与 `origin.json` 一致性，再用两条独立路径算回团队用量（从实收文件 + 成员 owner 集合；从全部扁平 credit 行），交叉比对后可选评估合同上限与权威名册归属：

```sh
python3 scripts/verify_package.py pkg.zip \
  --contract samples/catalog.json --release winter \
  --roster roster.json \
  --report report.md
```

stdout 输出机器可读 JSON；`--report` 写中文 Markdown（含「团队用量」「两种独立算法交叉核对」「合同上限核对」「归错团队的成员」等节）；`--format text` 可改人类摘要。退出码：`0` 全部干净，`2` 存在账实/上限/归属问题，`1` 输入无法读取。也可用 `npm run verify-package -- pkg.zip`。

`reports/` 收录了可复现的示例产物（生成器为 `scripts/make_team_reports.py`）：真实双入口包的 `team-occupancy-report.md`（两组各 2 件、双账一致）、收紧到 `venue ≤ 1` 的 `team-capacity-blocked-report.md`（离线即报超限），以及故意篡改 `origin.json` 中 `exhibit/labels.mjs` 归属（`visitor→venue`，实收字节未动）后由 `misassigned-member-report.md` 报告的「归错团队的成员」。

项目代码及本仓编写的合成样本采用 [MIT 许可](LICENSE)。
