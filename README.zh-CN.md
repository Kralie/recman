# recman

[English](README.md) | [简体中文](README.zh-CN.md)

**轻量、零依赖、100% 离线的科研记录与资料版本登记 CLI——同时面向日常研究者与 AI Agent。**

`recman` 用纯文本账本（`registry.json` + 只追加 WAL 事务日志 `history.jsonl`）管理本地科研文档的标题、日期、版本、指纹、引文与证据槽位，无需数据库、无需联网、无需后台服务，且对受管研究文件保持**严格只读**（永不改名、移动、编辑或删除原文件）。

## 核心功能

- **对研究文件严格只读**：绝不修改 `--root` 目录内的任何文件；推荐将账本放在外部 `--state-dir`（默认 `<root>/.recman`），保持研究目录零隐藏文件污染。
- **零依赖、纯离线、单文件可跑**：仅依赖 Python 3.9+ 标准库，无外部包、无网络请求、无遥测。
- **主动登记与版本谱系**：登记标题、日期、版本号、分类、备注、引文键（`--cite`）、证据槽位（`--evidence`）与替代关系（`--supersedes`，自动生成反向 `superseded_by` 旧版提醒）。
- **变更、移动与重复检测**：只读 SHA-256 `scan` 自动识别磁盘内容变更（`modified`）、改名/移动候选（`moved`，自动从 `untracked` 排除防重复登记）、缺失文件与精确重复组。
- **可撤销、可导出、可灾备恢复**：元数据级 `undo`/`redo`、一键导出清单/12列论文证据桥接表/Markdown 履历/JSON 备份包；内置 WAL 同步守卫、二进制损坏 WAL 抢救（`rebuild --salvage`）以及 `--force` 覆盖前自动备份快照。
- **Agent 原生 JSON 接口 + Skill**：全命令支持 `--json` 统一 stdout 信封（含错误）、7 级语义退出码（`0`–`6`）、`--idempotent` 幂等重试、跨平台文件锁（`fcntl` / `msvcrt`）、`schema --json` 自描述契约与精简 [`SKILL.md`](SKILL.md)，无需常驻 MCP 服务。

## 安装方式

### 方式一：安装为 `recman` 命令（推荐）

```bash
# 在本地克隆目录或解压后的源码目录执行
pip install .

# 或使用 pipx / uv 隔离安装
pipx install .
# uv tool install .
```

安装验证：

```bash
recman --version
recman schema --json
```

也支持以模块方式运行：`python -m recman ...`。

### 方式二：免安装单文件运行

直接复制 `recman.py`，使用任意 Python 3.9+ 即可运行：

```bash
python3 recman.py --version
```

## 2 分钟快速上手

建议通过环境变量将账本放在研究目录之外，保持原文件夹零污染：

```bash
export RECMAN_ROOT=./study_docs
export RECMAN_STATE_DIR=./study_ledger

# 1. 初始化账本
recman init --label "Daylight-Study"

# 2. 只读扫描未登记文件
recman scan

# 3. 登记阅读笔记、实验方案或决策备忘
recman register 01_reading/daylight_note.md \
  --title "自然光阅读笔记" --date 2026-12-20 --ver v1.0 \
  --category reading --cite SynthDaylight2025_Han --evidence BG-1

# 4. 原地修改后更新版本，或登记替代旧版的新文件
recman revise 01_reading/daylight_note.md --ver v1.1 --date 2026-12-22 --note "补充第二篇文献"
recman register 02_experiments/protocol_v2.md \
  --title "采样方案修订版" --date 2026-12-24 --ver v2.0 \
  --supersedes 02_experiments/protocol_v1.md --evidence Method-1

# 5. 文件移动/改名后同步路径（保留原 file_id 与引文/证据关联）
recman relocate REC-0002 03_decisions/final/desk_memo.md

# 6. 检索、查看详情卡、预演并撤销误操作
recman lookup Method-1
recman show REC-0001
recman undo --steps 1 --dry-run

# 7. 导出清单 CSV、证据桥接 CSV、Markdown 履历与 JSON 备份包
recman export --out-dir ./study_exports --formats all
```

运行自带纯虚构合成示例（仅操作临时目录，不触碰真实文件）：

```bash
python3 examples/quickstart_demo.py
python3 examples/agent_workflow_example.py
```

## 配合 AI Agent 使用

直接向 Agent 提供 [`SKILL.md`](SKILL.md)，或让其运行 `recman schema --json` 自发现契约：

- 任意子命令前后均可附加 `--json`，无论成功、业务错误还是参数语法错误均在 `stdout` 输出统一 JSON 信封。
- 写操作建议始终加 `--idempotent`，超时重试时返回 `ok: true, changed: false`，避免重复登记。
- 遇到退出码 `5`（账本损坏或 WAL 未同步）时，运行 `verify --json` 并按 `error.recommended_action` 执行 `rebuild`、`rebuild --salvage` 或 `restore-backup`。

## 安全与边界说明

- **账本备份不等同于原文件备份**：`bundle.json` 仅保存登记元数据、SHA-256 指纹与事务履历，不含原始文件内容，请照常备份本地研究文件。
- **防污染与防注入**：`export` 默认禁止导出到 `--root` 内部（需显式 `--allow-inside-root`），CSV 默认转义电子表格公式前缀。
- **跨平台加固**：Windows 入口自动配置 UTF-8 stdio、内核释放式并发锁（Linux/macOS `fcntl.flock`，Windows `msvcrt.locking`）、Windows 杀毒/云盘占用退避重试、以及 macOS APFS NFD 与 Linux/Windows NFC 文件名互通匹配。

## 运行独立测试

```bash
python3 -m unittest discover -s tests -v
```

## 维护者

- **Kralie**（`https://github.com/Kralie/recman`）

## 许可协议

Copyright (c) 2026 Kralie.

- **原创源码**（`recman.py`、`pyproject.toml`、`examples/*.py`、`tests/*.py`）：采用官方 **PolyForm Noncommercial License 1.0.0**（`PolyForm-Noncommercial-1.0.0`），详见 [`LICENSE`](LICENSE)。
- **原创文档与教学材料**（`README.md`、`README.zh-CN.md`、`SKILL.md`、`CHANGELOG.md`）：采用 **CC BY-NC-SA 4.0**（`CC-BY-NC-SA-4.0`），详见 [`LICENSE-DOCS`](LICENSE-DOCS)。
- **第三方许可与署名**：详见 [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md)（当前版本未打包任何第三方代码）。
