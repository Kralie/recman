# recman（中文说明）

**轻量、100% 离线、零第三方依赖的科研记录与资料版本账本 CLI——为研究者与 AI Agent 共同设计。**

如果你已经习惯由 AI 帮你维护项目目录、分区 `AGENTS.md` 与 `项目说明.md`，`recman` **不会要求你改习惯或重复记两套账**。它以严格只读方式核对显式文件引用、SHA-256 指纹漂移与重复副本，并在需要写论文或留档时导出可审计、可撤销的版本履历与 PaperRigor 证据桥接表。

> **核心承诺：** `recman` 对受管研究目录（`--root`）**严格只读**——绝不改名、移动、编辑或删除你的研究文件和说明文档。

---

## 核心能力与边界

- **一键日常体检（`recman checkup`）——不建账本也能直接用**：
  - 自动发现根目录与各子目录中的 `AGENTS.md` / `agents.md` / `项目说明.md`（也可 `--docs` 指定），**只检查显式文件引用**（Markdown 链接与明确相对路径反引号），跳过代码块、URL、占位符、命令片段和概念性文件名。
  - 一次性报告 4 类高信噪比文档问题：断链（附只读迁移候选路径）、SHA-256 内容已改、仍指向已替代/归档旧版、指向重复副本；若已初始化账本，同时输出账本校验与磁盘漂移汇总。**绝不自动修改用户文档**；`unlisted_files` 默认关闭（按需 `--include-unlisted` 开启）。
- **老项目可预览基线补录（`recman baseline-draft`）**：
  - 只读扫描磁盘快照并生成可预览草稿 CSV（支持 `--dry-run` 纯预览或 `--out` 输出到目录外）。
  - 对完全相同内容的重复文件按确定性优先级折叠（说明文档引用 > 非备份/归档路径 > 更浅路径 > 字典序），标注日期来源（`filename` / `mtime_inferred`）并将推断日期标为 `needs_review=true`。
  - **默认绝不猜测 `supersedes` 替代链**（列留空，避免误把平行参数文件连成替代关系）；`register-batch` 对未核对行默认 fail-closed 拦截（`DRAFT_NEEDS_REVIEW`），需人工/AI 核对后改标或显式附加 `--accept-reviewed`。
- **可撤销版本账本与证据关联**：
  - 记录里程碑版本（`register` / `revise` / `relocate` / `update`）、挂接引文键与证据 ID（`link` / `unlink`）、显式声明替代关系（`--supersedes`）、软归档旧版（`archive`）、元数据撤销与重做（`undo` / `redo`）及 WAL 损坏抢救（`verify` / `rebuild --salvage`）。
- **与 PaperRigor 对齐的证据桥接表（`export --formats bridge`）**：
  - 完整保留旧版 12 列，向后兼容追加 5 列：`bridge_ref`（`recman:<evidence_id>` 或 `recman:<file_id>`）、`file_ref`（`file:<rel_path>`）、`manuscript_scope`、`exported_at`（UTC ISO-8601）与完整 64 位 `sha256`（便于下游只读核验快照新鲜度）。
  - 支持 `--manuscript-scope`、`--evidence-only`、`--evidence-filter` 及 `--from-ledger <evidence_ledger.csv>`（只读解析 PaperRigor 的 `source_ref`，自动跳过 `bib:` 文献引用并回报 `unmatched_ledger_refs`），避免同目录多篇论文互相误阻塞。
- **诚实边界**：`recman` 仅维护元数据与 SHA-256 指纹，无法找回历史上已覆盖的文件旧版，也不能替代 Git 或原文件备份（`bundle.json` 仅备份账本与指纹，不含原始文件内容）。

---

## 安装方式

仅需 **Python 3.9+**（纯标准库，零外部依赖）。

```bash
# 方式 A：离线本地安装为命令行工具
pip install --no-deps --no-build-isolation .
recman --version

# 方式 B：单文件直接运行（免安装）
python3 recman.py --version
```

---

## 快速上手

### 1. 零侵入体验：直接体检现有项目（无需 `init`）
```bash
recman checkup --root ./my_project
recman checkup --root ./my_project --json
```

### 2. 最小 4 步闭环（推荐把账本放在 `--root` 之外）
```bash
export RECMAN_ROOT=./my_project
export RECMAN_STATE_DIR=./my_project_ledger   # 保持研究目录零隐藏文件污染

# 第 1 步：初始化账本
recman init --label "My-Study" --idempotent

# 第 2 步：只登记关键里程碑成果
recman register results/table1_v1.csv --title "主实验汇总表" \
  --category table --evidence P1-EV-01 --idempotent

# 第 3 步：日常一键体检（账本 + 磁盘指纹 + AGENTS.md/项目说明.md 显式引用）
recman checkup

# 第 4 步：导出面向 PaperRigor 的作用域桥接表与备份包
recman export --out-dir ./exports_paper1 --formats all \
  --manuscript-scope paper-1 --evidence-only
```

### 3. 老项目平滑接入（先预览，再核对，再原子提交）
```bash
recman baseline-draft --root ./legacy_project --dry-run
recman baseline-draft --root ./legacy_project --out ./legacy_draft.csv
recman register-batch ./legacy_draft.csv --dry-run
recman register-batch ./legacy_draft.csv --accept-reviewed
```

### 4. 按 PaperRigor 稿件的 `evidence_ledger.csv` 精准反筛桥接表
```bash
recman export --out-dir ./paper1_bridge --formats bridge,json \
  --manuscript-scope paper-1 \
  --from-ledger ./paper1_manuscript/evidence_ledger.csv --json
```

---

## AI Agent 直接调用

无需部署 MCP 服务或常驻进程：将 `SKILL.md` 提供给任意支持终端的 Agent，并统一附加 `--json`（可置于子命令前或后）。运行 `recman schema --json` 可随时获取完整自描述命令与错误码契约。

---

## 可复现测试与实跑基准

以下测试与基准脚本全部使用临时目录中的纯虚构合成文件：

```bash
# 全量单元与集成测试
python3 -m unittest discover -s tests -v

# 有/无工具增益与误报率对比实跑基准
python3 examples/ai_managed_project_benchmark.py

# 快速入门与 Agent 工作流演示
python3 examples/quickstart_demo.py
python3 examples/agent_workflow_example.py
```

---

## 许可证

- **原创代码**（`recman.py`、`examples/*.py`、`tests/*.py` 及打包配置）：采用官方 [PolyForm Noncommercial License 1.0.0](LICENSE)（`PolyForm-Noncommercial-1.0.0`）。
- **原创文档与教学材料**（`README.md`、`README.zh-CN.md`、`SKILL.md`、`CHANGELOG.md`）：采用官方 [CC BY-NC-SA 4.0](LICENSE-DOCS)。
- **声明与第三方说明**：详见 [NOTICE](NOTICE) 与 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

维护者：**Kralie**（`https://github.com/Kralie/recman`）
