# recman（中文说明）

> **当前预览版：v1.0.0-rc.4** · [版本更新与下载](https://github.com/Kralie/recman/releases/tag/v1.0.0-rc.4) · [English](README.md)
>
> 此版修复两个证据完整性问题：修改已核定文件后自动暂回草稿，确认后才重新绑定证据；工作日志保存记录时的文件状态。独立 Windows 验收 29/29 项通过（测试进程采用 UTF-8 模式），离线安装、合成证据工作流、Edge 历史视图检查通过。其他系统未独立实测复验。历史摘要顶部计数目前仍按当前文件登记日期筛选；回顾旧时间段时请参考正文的历史快照。

**轻量、100% 离线、零第三方依赖的科研工作日志与资料版本附着层——顺着研究生和 AI Agent 的现有工作流自然工作。**

不管你平时是用文件夹 + Word/Excel/PPT/图片、Zotero/BibTeX、Markdown/Jupyter，还是用 AI Agent 托管项目目录、`AGENTS.md` 与 `项目说明.md`，`recman` **都不强迫你改目录结构、迁移笔记或每天手工登记所有文件**。它在原件之外附着一层严格只读的 SHA-256 索引、低摩擦工作日志（做了什么 / 为什么 / 改了哪些文件 / 下一步）、按周组会摘要、离线单文件交互视图以及 PaperRigor 证据桥接表。

> **核心承诺：** `recman` 对受管研究目录（`--root`）**严格只读**——绝不移动、改名、覆盖、编辑或上传你的原件。

---

## 面向 3 类真实使用场景

| 使用者类型 | 常见痛点 | `recman v1.0.0rc4` 怎么解决 |
|---|---|---|
| **不想改习惯的普通研究生**（Word/Excel/PPT、图、文件夹） | `终版_final_v2.xlsx` 混乱、三周后忘了当时为什么改参数、回查旧日志分不清当时版本、组会前临时翻文件夹 | 一句话 `recman log "做了什么" --why "为什么" --next "下一步" --attach-changed`（或 4 步问答 `recman log -i`）；日志锁定“当时版本”并与“当前状态”区分展示；`recman digest` 一键出周报；`recman view` 双击浏览器离线查 |
| **已有凌乱老项目的研究者** | 文件太多没法手动补录；怕工具改乱目录或把草稿当成正式成果 | `recman baseline-draft --scope <授权目录> --out ... --md-out ...` 只读提取 `.md`/`.docx`/`.xlsx`/`.pptx`/`.bib`/`.ipynb` 原生元数据，折叠完全重复副本，自动区隔 `draft` 与 `official`，绝不乱猜 `supersedes` |
| **AI 托管科研工作流用户**（`AGENTS.md` / `项目说明.md`） | 说明文档与磁盘文件脱节；Agent 重试导致重复写日志；修改正式图表后旧证据静默指向未经核定的新哈希 | 免建账本 `recman checkup --json`、幂等 `--entry-key` 日志、正式版修改自动降回 `draft` 并暂挂旧证据（核验后一条 `promote` 恢复）、单事务 WAL `undo`/`redo`、`export --official-only --evidence-only --from-ledger` 精准交接 PaperRigor |

---

## 核心能力与边界

- **低摩擦科研工作日志与历史快照（`recman log` / `recman logs`）**：
  - 记录 **做了什么（`--what`）**、**为什么这么做（`--why`）**、**下一步（`--next`）**；终端普通用户可用 `recman log -i` 走 4 步中文问答。
  - 附加 `--attach-changed` 时，只读扫描目录 SHA-256：已登记且修改的文件自动记录新修订版本，新出现的文件自动登记为 **`stage=draft`（草稿态）**，绝不静默当成正式成果。
  - 每条 `LOG-XXXX` 创建时锁定不可变文件快照（`file_snapshots`）：日后文件继续修订、晋升定稿或改名移动后，在 `logs`、`lookup`、`digest`、`research_log.md` 和离线 `workbench.html` 回查当天日志，始终清楚区分 **当时版本（哈希/版本/阶段）** 与 **当前状态**，并可直接用旧哈希 `recman lookup --hash <旧哈希>` 反查。
  - 日志与附着的文件变更打包在**同一个 WAL 原子事务**里，误操作后 `recman undo --steps 1` 即可整步撤销。
- **草稿/正式版保护与旧证据防静默继承（`recman promote`）**：
  - 明确区分进行中草稿（`draft`）、正式记录（`official`）与论文/答辩里程碑（`milestone`）。
  - **已定稿文件防静默漂移**：当一个已定稿（`official`/`milestone`）且挂接了论文证据 ID 的文件被普通修改后，执行 `log --attach-changed`（或未显式指定 `--stage official|milestone` 的 `revise`、`relocate --accept-hash-change`）**无需中断日常记录**，但新修订会自动降回 `draft`，原有 `evidence_ids` 自动暂挂到 `pending_evidence_ids`，同时保留上次已核定版本指纹（`approved_snapshot`）。因此 `export --formats bridge --official-only`、`--evidence-only` 与 `--from-ledger` **绝不会把未经核定的新哈希静默导出为已核定证据**。
  - **一步复核定稿**：人工/Agent 核验新版本无误后，执行一条 `recman promote <ID> --stage official`（或 `milestone`）即可一步定稿并恢复暂挂的旧证据 ID；若旧证据不再适用，可加 `--drop-pending-evidence` 清空。
- **按周组会摘要（`recman digest`）与人类可读日志台账（`export --formats log`）**：
  - 一键生成可直接发给导师或粘贴进组会文档的 Markdown 摘要（进展与决策原因、正式产出 SHA-256 表、进行中草稿与待复核证据提示、待办下一步、目录健康提示），无需 CLI 也能随时阅读和长期归档。
- **100% 离线单文件交互工作台（`recman view --out ...`）**：
  - 生成单个零依赖、零联网、零后端服务的 HTML 文件，本地浏览器（Edge/Chrome/Firefox/Safari）双击打开即可全文搜索文件与工作日志（含历史旧哈希）、查看“当时 -> 当前”版本变化与待复核证据告警、按阶段筛选并一键复制周报。
- **范围可控的老项目接入（`recman baseline-draft --scope ... --md-out ...`）**：
  - 仅索引显式授权子目录（`--scope`），只读解析 Markdown/YAML frontmatter、Office（`.docx`/`.xlsx`/`.pptx`）、BibTeX（`.bib`）与 Jupyter（`.ipynb`）原生元数据，同时生成可审核 CSV 与可读 Markdown 预览清单。
- **一键体检（`recman checkup`）与 PaperRigor 桥接表（`evidence_bridge.csv` v1.1）**：
  - 不建账本即可检查 `AGENTS.md` / `项目说明.md` 显式文件引用断链、内容变更、旧版引用、重复副本以及待复核暂挂证据。
  - 完整保留 17 列 `evidence_bridge.csv` v1.1（含 `bridge_ref`、`file_ref`、`manuscript_scope`、`exported_at` 与 64 位完整 `sha256`），支持 `--official-only`、`--evidence-only` 与 `--from-ledger`。
- **诚实边界**：`recman` 是附着在现有目录上的轻量记录与版本索引层，不试图替代 Obsidian/Notion 做重型笔记软件，也不能替代 Git 或原文件备份（`bundle.json` 仅备份账本元数据、工作日志与指纹，不含原始文件二进制内容）。

---

## 安装方式

仅需 **Python 3.9+**（纯标准库，零外部依赖）。

```bash
# macOS / Linux：离线本地安装为命令行工具
pip install --no-deps --no-build-isolation .
recman --version

# 单文件直接运行（免安装）
python3 recman.py --version
```

```powershell
# Windows PowerShell：离线本地安装（推荐启用 UTF-8 控制台避免中文乱码）
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
py -3 -m pip install --no-deps --no-build-isolation .
recman --version
# 或免安装单文件运行：py -3 .\recman.py --version
```

---

## 3 分钟快速上手（macOS / Linux）

```bash
export RECMAN_ROOT=./my_research
export RECMAN_STATE_DIR=./my_research_ledger   # 账本放目录外，研究目录零污染

# 1. 初始化账本（也可免初始化直接跑 `recman checkup --root ./my_research`）
recman init --label "硕士课题-实验记录" --idempotent

# 2. 记一条日常工作日志，只读自动附着变更与新建文件（新文件默认 draft 草稿态）
recman log "完成批次2数据清洗并更新图1" \
  --why "剔除饱和对照孔 (#4, #9) 后基线漂移消除" \
  --next "周五组会向导师确认剔除阈值" \
  --kind experiment --attach-changed

# 3. 核对无误后显式定稿并挂接论文证据 ID
recman promote results/table1_summary.xlsx --stage official --ver v1.0
recman link results/table1_summary.xlsx --evidence P1-EV-01 --cite Smith2025

# 4. 若日后普通编辑了该正式图表，记日志时自动降回 draft 并暂挂 P1-EV-01（不会误导出新哈希）；
#    核验新图无误后，一条命令即可重新定稿并恢复 P1-EV-01：
recman log "微调图1坐标轴字号" --attach-changed
recman promote results/table1_summary.xlsx --stage official

# 5. 生成本周组会摘要 & 打开离线交互工作台
recman digest --days 7 --out ./exports/weekly_digest.md
recman view --out ./exports/recman_workbench.html

# 6. 向 PaperRigor 导出仅含已核定正式成果的证据桥接表与完整备份包
recman export --out-dir ./exports/paper1_handoff --formats all \
  --manuscript-scope paper-1 --evidence-only --official-only
```

### Windows PowerShell 快速上手

```powershell
# 建议开启 UTF-8 输出（Windows PowerShell 5.1 / PowerShell 7 通用）
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$env:PYTHONUTF8 = "1"
$env:RECMAN_ROOT = "$PWD\my_research"
$env:RECMAN_STATE_DIR = "$PWD\my_research_ledger"   # 账本放目录外，原件零改动

# 1. 初始化并记一条日常工作日志（PowerShell 用反引号 ` 换行）
recman init --label "硕士课题-实验记录" --idempotent
recman log "完成批次2数据清洗并更新图1" `
  --why "剔除饱和对照孔 (#4, #9) 后基线漂移消除" `
  --next "周五组会向导师确认剔除阈值" `
  --kind experiment --attach-changed

# 2. 定稿并挂接证据 ID（Windows 路径正反斜杠均可，建议双引号包裹含空格路径）
recman promote "results\table1_summary.xlsx" --stage official --ver v1.0
recman link "results\table1_summary.xlsx" --evidence P1-EV-01 --cite Smith2025

# 3. 回查过去某天日志（清晰区分“当时版本”与“当前状态”）与反查旧哈希
recman logs --since 2026-12-20 --until 2026-12-25
recman lookup --hash <旧哈希前缀>

# 4. 生成周报、离线 HTML 工作台（直接用默认浏览器打开）及 PaperRigor 桥接导出
recman digest --days 7 --out ".\exports\weekly_digest.md"
recman view --out ".\exports\recman_workbench.html"
Start-Process ".\exports\recman_workbench.html"
recman export --out-dir ".\exports\paper1_handoff" --formats all `
  --manuscript-scope paper-1 --evidence-only --official-only --utf8-bom
```

> 提示：若在 PowerShell 中解析 JSON，可直接通过管道交给 `ConvertFrom-Json`：
> `$res = recman checkup --json | ConvertFrom-Json; $res.data.overall_status`

### 已有老项目按范围接入（先预览，再提交）
```bash
recman baseline-draft --root ./existing_project --scope experiments --scope lit \
  --out ./draft_index.csv --md-out ./draft_index_preview.md
recman register-batch ./draft_index.csv --accept-reviewed --dry-run
recman register-batch ./draft_index.csv --accept-reviewed
```

---

## AI Agent 直接调用

无需部署 MCP 服务或常驻进程：将 `SKILL.md` 提供给任意支持终端的 Agent，并统一附加 `--json`（可置于子命令前或后）。`recman schema --json` 提供完整自描述契约；`log --entry-key <key> --idempotent` 与 `undo --to <TX-XXXX> --idempotent` 保障重试与中断恢复安全。

---

## 可复现测试与对照基准

所有测试与基准脚本全部在临时目录中使用纯虚构合成文件运行：

```bash
# 全量单元与集成测试（含 v1.0.0rc4 证据防静默漂移与日志历史快照回归）
python3 -m unittest discover -s tests -v

# v1.0.0rc3/rc4 与 v1.0.0rc2 跨周研究生工作流对照基准
python3 examples/grad_student_multiweek_benchmark.py

# AI 托管项目体检/桥接基准、快速入门与 Agent 工作流演示
python3 examples/ai_managed_project_benchmark.py
python3 examples/quickstart_demo.py
python3 examples/agent_workflow_example.py
```

---

## 许可证

- **原创代码**（`recman.py`、`examples/*.py`、`tests/*.py` 及打包配置）：采用官方 [PolyForm Noncommercial License 1.0.0](LICENSE)（`PolyForm-Noncommercial-1.0.0`）。
- **原创文档与教学材料**（`README.md`、`README.zh-CN.md`、`SKILL.md`、`CHANGELOG.md`）：采用官方 [CC BY-NC-SA 4.0](LICENSE-DOCS)。
- **声明与第三方说明**：详见 [NOTICE](NOTICE) 与 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

维护者：**Kralie**（`https://github.com/Kralie/recman`）
