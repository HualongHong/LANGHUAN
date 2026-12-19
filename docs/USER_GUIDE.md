# LangHuan 用户说明书

> 适用版本：套件 `0.1.0-dev`（成员版本见 `suite.yaml`）｜ 许可证：MIT
> 本文件面向使用者，介绍安装、配置、五个技能的用法与常见问题排查。

## 1. LangHuan 是什么

LangHuan（琅嬛）是一套面向 Agent 宿主的科研证据处理技能套件，可安装在 DSH、Kimi、TRAE、WorkBuddy、Codex 等宿主中使用，也可以作为命令行工具独立运行。五个成员技能既能单独调用，也能串联成「文献收割 → 探索覆盖 → 合作评估」工作流：

| 技能分发名 | 适合什么时候用 | 主要输入 | 主要产出 |
|---|---|---|---|
| `langhuan-lit-scout-harvester`（LSH） | 解析 WOS / CNKI 题录、按自定义字段抽取文献信息、翻译与地理/GDP 分析 | WOS plaintext（`savedrecs.txt` / `*.wos`）、CNKI Refworks 等题录文件 | 结构化 CSV/JSON、`CITATION.md` 血缘声明、复核队列 |
| `langhuan-archive-plate-assembler`（APA） | 扫描图鉴数字化、图文混排物种条目与图片提取 | 图鉴 PDF（一个或多个分卷） | `species.json`、图版裁切图片、双模型分歧报告、人工复核界面 |
| `langhuan-anchor-verify-strategizer`（AVS） | 评估企业与高校/科研院所建立**排他性**产学研合作的可行性 | 企业、目标机构与技术方向说明（含公开检索与人工核验） | SWOT × 排他性分析报告、核验任务包与裁决记录 |
| `langhuan-peer-collab-strategizer`（PCS） | 评估两个科研团队（PI 课题组）之间**非排他性**学术合作的可行性 | 双方团队背景、ORCID / OpenAlex 公开成果与研究方向 | SWOT × 合作模式报告（附独立性保障条款） |
| `langhuan-percolation-scout` | 文献综述饱和度判断、选题/技术路线探索是否充分、桥接路径检索 | LSH 结构化题录 CSV 或采样清单 | 四维覆盖率报告、门禁判定与桥接候选清单 |

## 2. 运行环境

- **操作系统**：Windows 10/11、macOS、Linux（含 UOS 统信 V20/V25，amd64 / arm64）。
- **Python**：**3.14 或更高版本**（安装、构建、运行各 Python 流水线统一要求）。
- **Node.js**：仅在使用或构建 DSH / TRAE / WorkBuddy 宿主插件时需要（推荐 Node 22）；只用技能形态不需要 Node。
- 各 Python 技能请使用**各自的独立虚拟环境（venv）**安装依赖，不要装进系统全局 Python。

## 3. 安装与升级

### 3.1 一键安装技能到宿主目录（推荐）

在仓库根目录执行（Windows 可用 `py -3` 替代 `python`）：

```bash
git clone https://github.com/HualongHong/LANGHUAN.git
cd LangHuan

# --build 确保先用当前源码重新构建 dist/ 下的技能 zip 再安装
python scripts/install_plugin.py install --build
```

默认安装到 `~/.agents/skills/langhuan-*`（Windows 为 `C:\Users\<用户名>\.agents\skills\`）。如需指定目录：

```bash
python scripts/install_plugin.py install --build --target /你的/技能目录
```

安装器只做标准库文件操作，行为边界如下：

- **先预检、后落盘**：5 个 zip 全部通过安全检查后才写入；拦截路径穿越、反斜杠/盘符异常路径、符号链接与特殊文件、跨平台重名及超限归档。
- **保留你的数据**：不覆盖中央密钥 `langhuan.env`、LSH 用户版 `config/providers.json` 与清单之外的未知数据文件。
- **可回退的升级**：内容未变的文件跳过；新版移除的旧包文件移到 `<技能目录>/.langhuan-backups/<批次>/`，不会静默删除。
- **凭据硬链接分发**：中央 `~/.agents/skills/langhuan.env` 优先通过硬链接分发为各技能的 `.env`；不支持硬链接的环境会自动退化为文件复制（权限设为 `0600`）。改中央文件即全部生效（退化为复制时需重跑 `python scripts/install_plugin.py sync-env` 同步）。
- **安装后请完全退出并重启宿主 Agent**，让新技能与触发词生效。

### 3.2 安装各技能的 Python 依赖

安装器负责技能文件与密钥通道，**不代替 pip 安装第三方依赖**。直接命令行运行某个技能的 Python 脚本前，在该技能目录创建并激活 venv：

```bash
cd skills/lit-scout-harvester        # 或 skills/archive-plate-assembler 等
python -m venv .venv

# Windows PowerShell:
.venv\Scripts\Activate.ps1
# macOS / Linux / UOS:
source .venv/bin/activate

python -m pip install -r requirements-agent.txt   # LSH；APA 用 requirements.txt
```

补充说明：

- **LSH 的 fastText 为可选增强**：Python 3.14 上若无预编译 wheel 可不装，系统会自动回退到 `langdetect` 做语种检测。
- **APA 默认使用无头 OpenCV**：`opencv-python-headless` 不依赖桌面 `libGL`，适合服务器与 UOS 等精简环境。
- 在技能 zip 解压后的安装目录中，也可按同样方式在 `~/.agents/skills/langhuan-<技能名>/` 下建 `.venv` 运行脚本。

### 3.3 UOS（统信）系统说明

UOS V20/V25 按 Linux 兼容路径运行：统一 Python 安装器、硬链接凭据分发、无头 OpenCV 均适用。

- 若 UOS 自带仓库的 Python 低于 3.14，请先通过 python.org 官方安装包、`uv` 或源码安装 Python 3.14+，再用对应解释器（如 `python3.14`）执行安装与自检命令。
- 自检脚本会通过 `/etc/os-release` 识别 UOS / UnionTech / Deepin，并给出对应运行路径提示。

### 3.4 宿主原生插件形态（可选）

除「技能目录」形态外，部分宿主还提供原生插件形态（设置卡片 / 配置同步 / 插件市场）：

| 宿主 | 形态与安装说明 |
|---|---|
| DSH（DeepSeek Harness） | 原生设置卡片插件，见 [dsh-plugin/INSTALL.zh.md](../dsh-plugin/INSTALL.zh.md) 与 [README](../dsh-plugin/README.zh.md) |
| TRAE | VS Code 扩展设置卡片见 [trae-plugin/INSTALL.zh.md](../trae-plugin/INSTALL.zh.md)；Agent 插件包见 [agent-plugin-INSTALL.zh.md](../trae-plugin/agent-plugin-INSTALL.zh.md) |
| Kimi Work / Kimi Code | 插件 + 供应商配置同步，见 [kimi-plugin/README.zh.md](../kimi-plugin/README.zh.md) |
| WorkBuddy | `models.json` 同步脚本与个人插件市场，见 [workbuddy-plugin/INSTALL.zh.md](../workbuddy-plugin/INSTALL.zh.md) |

> **避免重复命中**：同一技能若同时以「技能目录」和「宿主插件」安装到同一宿主，触发词可能重复命中。请在宿主设置中停用其中一份（保留目录形态那份更安全，因为中央 `.env` 硬链接在目录树内），可用 `python scripts/doctor.py --offline` 的 `origins` 检查组查看提示。

## 4. 密钥与模型配置

### 4.1 单入口密钥文件

中央凭据文件是 `~/.agents/skills/langhuan.env`（安装时自动创建模板）。只需在这一个文件里填入你实际使用的模型/API key，各技能 `.env` 经硬链接自动同步。

- **零 key 也能用**：不填 API key 时，支持宿主桥接的技能可走 `agent_bridge` / `collect` → `apply` 模式——模型请求以工单形式交给当前宿主 Agent 的模型完成，不产生外部模型 API 调用。
- **不要把 key 写进代码、配置文件模板或截图**：`langhuan.env` 与 `.env` 已被 Git 和打包器双重排除。
- **WorkBuddy 特别注意**：WorkBuddy 的 `models.json` 只支持明文保存 key，同步脚本会明确提示；请勿分享或分发该文件。

### 4.2 设置卡片与密钥槽位核对

若使用 DSH 设置卡片生成 `config/providers.json`，可运行以下脚本核对卡片引用的环境变量名在中央 `langhuan.env` 中是否都有槽位（只补空变量名，不填值、不打印明文）：

```bash
python scripts/sync_card_env.py
```

## 5. 各技能快速上手

安装完成后，日常最简单的方式是直接在宿主 Agent 对话框里用自然语言描述任务（宿主按 `triggers` 唤起技能）。需要手动跑脚本时参考下面入口；以下命令若在技能目录内执行，请将路径前缀对应调整为当前目录。

### 5.1 文献处理（LSH）

```bash
cd skills/lit-scout-harvester

# 纯解析预览（不调 LLM，不需要 key）
python scripts/run_pipeline.py tests/fixtures/sample.wos --config config/default.yaml --limit 10 --run-name preview

# 零 key 宿主桥接：第 1 遍收工单
python -B scripts/agent_run.py --mode collect \
  --input your_data.wos --config config/default.yaml \
  --language zh --limit 50 --workdir .lit
python -B scripts/agent_run.py --list-jobs --workdir .lit
# 由宿主 Agent 把答案写入工单目录的 answers.jsonl 后，第 2 遍用完全相同的参数套用答案：
python -B scripts/agent_run.py --mode apply \
  --input your_data.wos --config config/default.yaml \
  --language zh --limit 50 --workdir .lit
```

- **零 key 纯题录解析与来源库回执（推荐接入合作评估前使用）**：

  ```bash
  python scripts/agent_run.py --input your_cnki_or_wanfang.txt --config config/cnki.yaml \
    --parse-only --source-db CNKI --workdir ./lsh_run
  ```

  `--parse-only` 关闭翻译/摘要切分与 LLM 抽取模块，无需 API key；支持 WOS、CNKI Refworks/中文标签（含全角冒号）、万方/维普中文标签及 RIS 导出。运行后在 `./lsh_run` 产出 CSV 与运行回执 `./lsh_run/receipts/langhuan-lit-scout-harvester.json`（按 `--source-db` 另存一份按源回执），供 PCS 等下游技能核验。

- 自定义字段抽取、多模型 fallback、调优与复核详见 [LSH 用户使用手册](../skills/lit-scout-harvester/references/USER_GUIDE.md)、[多模型配置](../skills/lit-scout-harvester/references/MULTI_MODEL_SETUP.md) 与 [配置指南](../skills/lit-scout-harvester/config/CONFIG_GUIDE.md)。

### 5.2 扫描图鉴数字化（APA）

```bash
cd skills/archive-plate-assembler

# 干跑：只校验输入与参数，不调用外部模型
python -B scripts/agent_run.py --input book.pdf --workdir ./apa_work --dry-run

# 真实运行（默认角色 A=MiniMax、角色 B=Qwen，需在 .env / 环境中配置对应 key）
python -B scripts/agent_run.py --input part1.pdf part2.pdf --workdir ./apa_work \
  --pages 20-60 --taxon-hint "海洋贝类"

# 零 key 宿主桥接：collect → 宿主答工单 → apply（两遍参数保持一致）
python -B scripts/agent_run.py --mode collect --input book.pdf --workdir ./apa_work
python -B scripts/agent_run.py --mode apply --input book.pdf --workdir ./apa_work
```

产物位于 `<workdir>/output/<书名>_<时间戳>/`。双模型分歧与裁切结果需经人工复核界面确认：

```bash
APA_JOB_DIR=<job_dir> streamlit run archive_plate_assembler/review_ui/app.py
```

完整参数与本地 API 服务说明见 [APA SKILL.md](../skills/archive-plate-assembler/SKILL.md)。

### 5.3 排他性产学研合作评估（AVS）

- 在宿主中提出例如「评估某企业与某高校在减碳技术上的排他性合作可行性」。
- 流程分四阶段（企业画像 → 机构画像 → 竞争格局 → SWOT 整合），**LLM 只提出锚点与假设，排他性结论须经人工核验**。
- 报告写完后可用零依赖校验脚本检查格式与规则（也可用统一入口 `scripts/agent_run.py`）：

```bash
cd skills/anchor-verify-strategizer
python -B scripts/lint_report.py output/你的报告.md
python -B scripts/agent_run.py --help
```

详见 [AVS SKILL.md](../skills/anchor-verify-strategizer/SKILL.md)。

### 5.4 团队间非排他性合作评估（PCS）

- 在宿主中提出例如「分析我们课题组与某团队的合作前景，重点看互补性和独立性边界」。
- 数据以 ORCID / OpenAlex 公开成果为优先来源；ResearchGate 无官方公开 API，只作人工核验渠道，不自动抓取（覆盖矩阵固定列出「仅人工核验」状态）。
- **双技能协同与防漏跑**：涉及文献产出清单、中文文献覆盖或题录计量时，先运行 LSH `--parse-only` 产出真实回执，再运行 PCS 覆盖汇总与强校验；若 LSH 未跑，报告首页必须如实标「未运行」与原因，不能静默略过。
- **采集、过滤与取证工具链**（全部在 PCS 技能目录下运行，输出放在统一 `--workdir` 内）：

  ```bash
  cd skills/peer-collab-strategizer

  # 1) 检索式模板：MCP 用短查询组，结果先用相关性过滤器筛掉不相关论文（如仅姓名沾边的跨领域论文）
  python scripts/build_search_queries.py --name "谭芳林" --affiliation "福建省林业科学研究院" --topic "互花米草"
  python scripts/filter_candidates.py --input candidates.json --name "谭芳林" \
    --affiliation "福建省林业科学研究院" --topic "互花米草" --out work/filtered.json

  # 2) OpenAlex 已测采集（ORCID works=0 空壳自动降级、候选消歧表；429 超预算写失败源报告）
  python scripts/fetch_openalex.py --author-id A5112741499 --out work/oa.json --workdir work
  # 多源 DOI/题录补全降级（单源失败不阻断，ResearchGate 固定入表）
  python scripts/enrich_works.py --doi 10.1/example --out work/enrich.json --workdir work

  # 3) PDF/长文先出目录再按关键词取证（保留页码、不超字符预算）
  python scripts/agent_run.py --workdir work extract-sections --input award.txt --toc
  python scripts/agent_run.py --workdir work extract-sections --input award.txt --query 互花米草 --max-chars 3000

  # 4) 生成首页证据区块（技能回执表 + 来源覆盖矩阵，含中文缺口与 SD 代检草稿）
  python scripts/agent_run.py --workdir work coverage --source-json work/oa.json \
    --report output/phase4-swot-final.md

  # 5) 强制双回执 + 覆盖矩阵 lint；生成三件套（一页摘要 + 完整报告 + JSON 证据包）
  python scripts/agent_run.py --workdir work lint output/phase4-swot-final.md \
    --require-skill langhuan-lit-scout-harvester --require-coverage --json-out output/lint.json
  python scripts/agent_run.py --workdir work bundle output/phase4-swot-final.md --max-summary-chars 1800
  ```

- **lint 直跑增强**：`python scripts/lint_report.py 报告.md --json --max-findings 20 --json-out lint-full.json` 输出带行号与修复建议的 JSON（`--json-out` 始终完整不截断）；`--fix` 默认只打印 diff 预览，加 `--apply` 才在自动备份后写回安全结构脚手架（绝不自动编造 URL、日期或置信度）。
- **三件套与指标边界**：一页摘要为从锚点抽取的草稿（标「待人工确认」），供快速决策；`evidence.json` 里的 `with_url_ratio` 是可追溯标注完整度而非事实准确率，真实准确率请按随附 `audit_sample.json` 固定种子清单做人工/交叉抽检回填。

### 5.5 探索饱和度与桥接门禁（Percolation-Scout）

```bash
cd skills/percolation-scout

# 只出覆盖率报告
python scripts/coverage_report.py --input works.csv --out report.json

# 门禁模式：退出码 0 = 可进入桥接期，1 = 覆盖率不足需继续探索
python scripts/coverage_report.py --input works.csv --gate --thresholds thresholds.json
```

覆盖率阈值需按领域校准，不要把默认记忆锚点当成通用常数。详见 [Percolation-Scout SKILL.md](../skills/percolation-scout/SKILL.md)。

## 6. 环境自检与常见问题

### 6.1 运行体检脚本

```bash
# 离线体检（不探测外部平台网络，推荐先跑这个）
python scripts/doctor.py --offline

# 机器可读摘要（ok 布尔值、fail / warn 计数、offline 标志与 findings 列表）
python scripts/doctor.py --offline --json
```

`doctor.py` 不会回显密钥明文；存在 FAIL 项时进程退出码为 1。检查范围包括操作系统识别（含 UOS）、Python 版本、技能 venv、凭据配置状态、卡片设置一致性、宿主安装目录与同名技能重叠（`origins`）等。

### 6.2 常见问题速查

| 现象 | 处理办法 |
|---|---|
| 安装后宿主没出现新技能 | 完全退出并重启宿主；确认技能装在宿主读取的目录（默认 `~/.agents/skills`），必要时安装时加 `--target` 指定 |
| 提示缺少 `dist/<name>-skill.zip` | 源码安装时加 `--build`，或先运行 `python build_plugin.py build` |
| `ModuleNotFoundError`（如缺 pandas / streamlit） | 未在该技能运行环境安装依赖；按 3.2 节在对应 venv 中 `pip install -r requirements*.txt` |
| 提示 Python 版本过低 | 统一使用 Python 3.14+；UOS 等系统自带 Python 偏旧时，单独安装 3.14 并用 `python3.14` 调用 |
| 没填 API key 跑流水线失败 | 命令行直连模式需要 key；改用宿主对话唤起，或用 `agent_run.py --mode collect/apply` 零 key 模式 |
| 同一个技能被触发两次 | 技能目录与宿主插件重复安装，按 3.4 节停用其中一份；用 `doctor.py --offline` 查看 `origins` 警告 |
| `langhuan.env` 修改后某个技能没生效 | 硬链接可能因编辑器「另存为新文件」断开，运行 `python scripts/install_plugin.py sync-env` 重建 |
| 外部源限流（如 429）或超时 | 稍后重试；LSH / agentkit 已内置缓存、退避与额度治理，优先复用缓存并缩小批量测试规模 |

## 7. 数据安全与隐私须知

1. **本地优先**：题录、PDF、抽取中间产物和输出默认写入你的本地目录（非交互入口集中在 `--workdir` 内），不会自动上传数据集到套件服务器（套件本身无中心服务器）。
2. **外部模型调用边界**：直连模式（`direct`）下，发给 LLM 的题录摘要、PDF 页面图像或报告草稿会传输给你配置的模型运营商；涉及未公开或敏感材料时，请确认运营商合规要求，或改用本地自托管端点 / 零 key 宿主桥接模式。
3. **密钥隔离**：真实 key 只放中央 `langhuan.env` 或各技能本地 `.env`；这两个位置均被 `.gitignore` 与打包排除规则拦截，分发包内置密钥扫描门禁。
4. **不静默丢数据**：升级退役文件进备份目录，低置信度文献进复核队列，未命中地名进「无法定位」清单——处理异常数据时优先查看对应复核/清单产物。

## 8. 公开文档索引

- 项目总览与宿主插件入口：[根 README](../README.md)
- 各技能自带手册：安装后在对应技能目录查看 `SKILL.md`，LSH 另有 [references/USER_GUIDE.md](../skills/lit-scout-harvester/references/USER_GUIDE.md)
- 许可证：[LICENSE](../LICENSE)
