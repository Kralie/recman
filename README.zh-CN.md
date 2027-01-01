# recman（`v1.0.0rc5`）

**轻量、零依赖、100% 离线的本地项目记录与文件版本管理工具——原文件不搬家，历史可追溯，人机都能用。**

[English README (README.md)](README.md) · [Agent 技能说明 (SKILL.md)](SKILL.md) · [更新日志 (CHANGELOG.md)](CHANGELOG.md)

`recman` 是一款静默附着在你现有文件夹旁的本地记录与版本台账工具，面向**软件开发、写作、学习、设计、个人项目**（以及可选的**科研资料管理**），在不要求你迁移文件、不绑定云端软件的前提下，解决四个日常痛点：

1. **“哪个才是最终定稿？”** —— 基于 SHA-256 内容指纹区分 `draft`（草稿）、`official`（正式版）与 `milestone`（里程碑）。定稿文件一旦被继续修改，绝不静默沿用旧定稿状态或旧引用标识，而是自动回退为草稿，等你复核后用一条 `promote` 显式确认。
2. **“上周二改了什么、当时为什么这么定？”** —— 一条 `recman log "做了什么" --why "为什么" --attach-changed` 记录进度并锁定关联文件当时的不可变快照。日后回查某一天或某一周的摘要，始终清楚区分**当时版本与当前状态**，不会被后续修改覆盖历史。
3. **“不想把文件搬进 Notion 或 RecallLeaf，也不想给 Word/PPT/设计稿折腾复杂 Git。”** —— 原目录**严格只读**、原文件不重命名不搬家；把台账放到项目目录外即可保持原目录**零隐藏文件**，支持任意常见本地文件（`.md`、`.docx`、`.xlsx`、`.pptx`、`.pdf`、`.fig`、`.psd`、`.py`、`.ts`、`.png` 等）。
4. **“我自己和 AI Agent 都在改这个项目目录。”** —— 无需部署 MCP 服务。人类可直接看离线 HTML 看板或敲几条极简命令；AI Agent 通过同一套 CLI + `--json` 完成幂等记录、原子回滚，并自动体检 `AGENTS.md`、`CLAUDE.md`、`项目说明.md` 中失效或过期的文件链接。

> **产品定位**：`recman` 是现有工作流的**低摩擦本地记录与版本层**，不是另一个臃肿的云端协作知识库（Notion），也不是导入式闪卡/PDF 学习软件（RecallLeaf）。继续用你顺手的编辑器、文件夹和 Git 即可。

---

## 适用场景

| 使用场景 | `recman` 解决什么问题 | 常用命令 |
| :--- | :--- | :--- |
| **软件开发与个人项目** | 记录架构决策、发版里程碑、非 Git 二进制资产（需求稿/架构图/PDF），以及与 AI 编程助手的 `CLAUDE.md` / `AGENTS.md` 交接 | `status`、`log --kind dev --attach-changed`、`promote`、`checkup` |
| **写作与内容创作** | 区分草稿章与定稿章，记录每次结构调整的原因，按 SHA-256 精确追溯发给编辑/客户的交付版本 | `log --kind writing --attach-changed`、`promote`、`digest` |
| **学习与课程整理** | 笔记、课件、作业和习题集留在原文件夹不搬家，零负担生成阶段复习摘要与离线搜索看板 | `baseline-draft --scope ...`、`log --kind study`、`view` |
| **设计与视觉交付** | 管理 `.fig`/`.psd`/`.ai`/`.png`/`.svg`/`.pdf` 的版本演进与客户定稿标识（`--ref`），不再靠 `最终版_v3_真的最终版` | `log --kind design --attach-changed`、`promote`、`export --ref-only` |
| **科研与实验（可选场景）** | 100% 保留 `v1.0.0rc1`–`v1.0.0rc4` 全部能力：实验/文献日志、17 列 `evidence_bridge.csv` v1.1 与可选 PaperRigor 桥接（`--from-ledger`） | `log --kind experiment`、`export --formats bridge --official-only` |

---

## 核心特性

- **零配置先看一眼（`recman status`）**：在任意文件夹执行 `recman status --root ./my_project`——**甚至无需先 `init`**——即可只读查看文件统计、类别分布、AI 指南文档（`AGENTS.md` / `CLAUDE.md` / `项目说明.md`）与字节级重复文件，零写入、零污染。
- **原件严格只读，零隐藏文件**：永远不修改、不移动、不上传原文件；将 `--state-dir` 放在项目目录外部时，原目录不会出现任何隐藏目录。
- **低摩擦日常工作日志（`recman log`）**：
  - 支持极简位置参数（`recman log "完成首页文案初稿" --attach-changed`）、4 步问答引导（`recman log -i`）以及 12 种通用日志类型（`note`、`decision`、`dev`、`writing`、`design`、`study`、`meeting`、`review`、`release`、`experiment`、`reading`、`analysis`）。
  - `--attach-changed` 只读扫描 SHA-256 变化，将新增文件安全记为**草稿（`draft`）**、将已纳管文件的修改记为新修订，全部写入**同一笔原子 WAL 事务**（`undo --steps 1` 一键完整撤销）。
- **草稿 / 正式版防静默漂移（`promote`）**：
  - 已定稿（`official` / `milestone`）文件被继续编辑后，新修订自动降回 `draft`，旧引用/证据编号自动暂挂至 `pending_evidence_ids`，最近一次已核定快照保留在 `approved_snapshot`。
  - 人工核对完成后，一条 `recman promote <ID> --stage official` 即可重新定稿并恢复暂挂标识（或加 `--drop-pending-refs` / `--drop-pending-evidence` 主动放弃旧绑定）。
- **历史当时状态与时间窗摘要严格准确（`logs` / `lookup` / `digest`）**：
  - 每条 `LOG-XXXX` 均保存不可变 `file_snapshots`。回查任意一天或过去时间段（`recman digest --since ... --until ...`），日志与摘要统计均严格还原**窗口当时的版本与阶段**并对比当前状态（修复了 `v1.0.0rc4` 历史时间窗摘要汇总数按当前状态统计的已知局限）。
  - 支持用当前或历史 SHA-256 前缀直接反查：`recman lookup --hash <旧哈希>`。
- **100% 离线双语单文件 HTML 看板（`recman view`）**：
  - 生成无需联网、无需本地服务器的单文件 `workbench.html`，内置 **中文 / English** 一键切换、浅色/深色模式、全文检索、修订时间线、体检预警与一键复制周期 Markdown 进度摘要。
- **通用友好参数别名与完全向后兼容**：
  - 新增日常通用别名：`--tag`（同 `--cite`）、`--ref`（同 `--evidence`）、`--scope-label`（同 `--manuscript-scope`）、`--ref-only`（同 `--evidence-only`）、`--ref-filter`（同 `--evidence-filter`）、`--drop-pending-refs`（同 `--drop-pending-evidence`）。
  - 完全兼容 `v1.0.0rc1`–`v1.0.0rc4` 已生成的全部台账数据、JSON 输出字段与 CLI 参数。

---

## 安装（零第三方依赖，Python >= 3.9）

```bash
# 本地离线安装
pip install --no-deps --no-build-isolation .

# 或直接运行单文件脚本（免安装）
python3 recman.py --version
```

---

## 3 分钟快速上手

### macOS / Linux（bash / zsh）

```bash
# 0. 先看一眼现有目录（不初始化、零写入）
recman status --root ./my_project

# 1. 在项目目录外初始化台账（保持原目录零隐藏文件）
export RECMAN_ROOT="./my_project"
export RECMAN_STATE_DIR="./my_project_ledger"
recman init --label "My-Project" --idempotent

# 2. 记录今天做了什么，并自动附着目录内变更/新建文件为草稿
recman log "完成产品介绍页初稿与配图" \
  --kind writing \
  --why "精简首屏卖点为 3 条核心价值" \
  --next "复核排版并导出终版 PDF" \
  --tag "Q1发布" \
  --attach-changed

# 或使用 4 步问答引导模式：
recman log -i

# 3. 核对无误后显式晋升为正式版
recman promote REC-0001 --stage official --note "已确认可对外发布"

# 4. 生成阶段 Markdown 摘要与 100% 离线 HTML 看板
recman digest --days 7 --out ./exports/weekly_summary.md
recman view --out ./exports/workbench.html

# 5. 一键只读体检（台账完整性 + SHA-256 漂移 + AGENTS.md/CLAUDE.md 链接）
recman checkup
```

### Windows PowerShell

```powershell
# 建议开启 UTF-8 输出，避免中文显示乱码（PowerShell 5.1 / 7+ 通用）
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$env:PYTHONUTF8 = "1"

# 指定待管理目录与外部台账目录
$env:RECMAN_ROOT = "D:\Projects\MyApp"
$env:RECMAN_STATE_DIR = "D:\ProjectLedgers\MyApp_recman"

# 零配置先查看项目状态（init 前后均可用）
recman status

# 初始化并记录今日工作（PowerShell 使用反引号 ` 换行）
recman init --label "MyApp" --idempotent
recman log "重构本地缓存并导出新版演示文稿" `
  --kind dev `
  --why "冷启动耗时降低 40%" `
  --next "完成发版前检查清单" `
  --attach-changed

# 确认定稿并生成、用默认浏览器直接打开离线 HTML 看板
recman promote REC-0001 --stage official --note "v1.2 发版交付件"
recman view --out "D:\ProjectExports\workbench.html"
Start-Process "D:\ProjectExports\workbench.html"

# 在 PowerShell 中直接解析 JSON 输出
$res = recman status --json | ConvertFrom-Json
$res.data.summary
```

### 已有老项目按范围安全接入（先预览，再提交）

```bash
# 仅扫描授权子目录，自动只读提取 Office/Markdown/BibTeX/ipynb 原生元数据
recman baseline-draft --root ./existing_folder --scope docs --scope designs \
  --out ./draft_index.csv --md-out ./draft_index_preview.md

# 核对 needs_review=true 行后，先干跑预览再原子入账
recman register-batch ./draft_index.csv --accept-reviewed --dry-run
recman register-batch ./draft_index.csv --accept-reviewed
```

---

## AI Agent 直接协作（`SKILL.md` + `--json`）

无需部署 MCP 服务或常驻进程：将 `SKILL.md` 提供给任意支持终端的 Agent（Claude Code、Codex、Cursor 等），统一附加 `--json`（可置于子命令前或后）：

- 全部 31 条子命令均可通过 `recman schema --json` 自描述发现，返回统一 JSON 包装与退出码（0–6）。
- 支持 `log --entry-key <key> --idempotent` 幂等重试、`undo --to <TX-XXXX> --idempotent` 原子回滚、跨平台文件锁（`fcntl` / `msvcrt`）与 `rebuild --salvage` 故障自愈。
- `checkup` 自动只读审计 `AGENTS.md`、`CLAUDE.md` 与 `项目说明.md` 中的显式文件链接，绝不擅自修改用户文档。

---

## 可复现测试与多场景演示

所有测试与示例脚本全部在临时目录中使用纯虚构合成文件运行，不接触任何真实个人资料：

```bash
# 运行全量单元与集成测试（含 v1.0.0rc5 通用体验与 v1.0.0rc1-rc4 向后兼容回归）
python3 -m unittest discover -s tests -v

# 通用多领域端到端验收（软件开发 / 写作 / 学习 / 设计）
python3 examples/general_projects_showcase.py

# 快速入门与 AI Agent JSON 协作示例
python3 examples/quickstart_demo.py
python3 examples/agent_workflow_example.py

# 可选科研场景对照基准（保留自 v1.0.0rc2-rc4）
python3 examples/grad_student_multiweek_benchmark.py
python3 examples/ai_managed_project_benchmark.py
```

---

## 许可证

- **原创代码**（`recman.py`、`examples/*.py`、`tests/*.py` 及打包配置）：采用官方 [PolyForm Noncommercial License 1.0.0](LICENSE)（`PolyForm-Noncommercial-1.0.0`）。
- **原创文档与教学材料**（`README.md`、`README.zh-CN.md`、`SKILL.md`、`CHANGELOG.md`）：采用官方 [CC BY-NC-SA 4.0](LICENSE-DOCS)。
- **声明与第三方说明**：详见 [NOTICE](NOTICE) 与 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

维护者：**Kralie**（`https://github.com/Kralie/recman`）
