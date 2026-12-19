# 琅嬛 LangHuan Suite

> 面向 Agent 的文献与科研证据处理技能套件。名称取自「琅嬛福地」典故——典藏珍宝之地。
>
> 使用说明书见 [docs/USER_GUIDE.md](docs/USER_GUIDE.md)（安装、密钥配置、五个技能上手与故障排查）。

[![suite](https://img.shields.io/badge/suite-0.1.0--dev-blue)](suite.yaml)
[![python](https://img.shields.io/badge/python-%3E%3D3.14-3776AB?logo=python&logoColor=white)](suite.yaml)
[![license](https://img.shields.io/badge/license-MIT-green)](LICENSE)
[![members](https://img.shields.io/badge/skills-5-orange)](#成员技能)
[![tests](https://img.shields.io/badge/tests-LSH%20590%20%C2%B7%20agentkit%20153-brightgreen)](#开发)
[![agent-bridge](https://img.shields.io/badge/API%20key-%E5%8F%AF%E9%9B%B6key%E8%BF%90%E8%A1%8C%20(agent__bridge)-inactive)](#共享层agentkit)

LangHuan 是一套面向公共数据库、文献信息与战略情报的**模块化 Agent 技能套件**，面向 DSH、Kimi、TRAE、Codex 等宿主 Agent 调用。套件采用功能导向的组件化设计：各技能组件可独立运行、独立复用，也可协同构成完整工作流；共享代码沉淀在 `libs/agentkit/`，构建时 vendor 进各技能 zip，运行时自包含、不依赖包索引。

## 成员技能

| 技能 | 版本 | 状态 | 功能 |
|---|---|---|---|
| **langhuan-lit-scout-harvester** | 0.3.0 | ✅ released | 从 Web of Science / CNKI / OpenAlex 智能收割题录与摘要，schema 驱动结构化抽取（作者-地址恢复、语种检测、批量翻译、术语抽取、GDP 加权、地理编码、合作网络） |
| **langhuan-archive-plate-assembler** | 0.1.0-dev | 🔧 in-development | 从野外图鉴类书籍（图文混排）提取物种名称/描述，识别裁切物种图片，组装结构化物种鉴别数据库 |
| **langhuan-anchor-verify-strategizer** | 1.1.1 | ✅ released | 基于 LLM 公开信息锚点 + 人工验证双轨制，评估企业与研究机构建立排他性产学研合作的可行性，输出 SWOT × 排他性分析报告（聚焦碳足迹/减碳绿碳/碳金融） |
| **langhuan-peer-collab-strategizer** | 0.1.0 | 🔧 in-development | 面向高校团队间非排他性学术合作的策略分析：ORCID/ResearchGate 成果聚合、独立性保持与互补性评估（与 AVS 方法论对位） |
| **langhuan-percolation-scout** | 0.1.0 | 🔧 in-development | 两阶段方法论与覆盖率门禁，用于评估选题探索覆盖并衔接合作评估流程 |

所有技能的分发名统一带 `langhuan-` 前缀，保持套件整齐可识别。

## 共享层：agentkit

`libs/agentkit/` 是四技能共用的底座，构建时 vendor 进每个技能 zip：

- **bridge / agent_entry**：agent_bridge 工单队列——技能以 collect/apply 两段式运行，**零 API key 也能干活**（模型调用由宿主 Agent 满足），支持断点续跑；
- **quota / fetch**：在线源额度治理（credits 预算、X-RateLimit 追踪、游标落盘、429 长退避）与通用 HTTP 抓取层（跨域重定向、内容协商）；
- **credentials**：可选凭据接缝——宿主提供密钥 broker 时经其解析，没有则 fail-open 回落 `.env`（非硬依赖，适配 DSH Capsule 类宿主）；
- **cache / citation / config**：LLM 缓存、CITATION.md 血缘（输入/配置/日期/LLM 来源/工具版本全记录）、统一配置加载（Pydantic 校验）。

## 方法学亮点

Lit-Scout-Harvester 的标注方法学来自万级文献真实标注项目的经验固化：

- **两段式决策架构**：LLM 遍历全语料构造候选选项集（召回率按构造为 100%）→ 决策模型在选项内选择并输出概率排序，多标签按语料众数 N* 截断——不依赖模型自评；
- **确定性优先**：词典/正则标注在前（命中词可追溯、逐字节可复现），LLM 只处理剩余部分；
- **模型外验收**：固定种子随机抽检 + 难点字段全检替代置信度闸门（实证：置信度答错时仍 0.727，不可作闸门）；
- **口径唯一化 + 守恒不变量**：阈值/口径集中 `caliber.json`，记录数不守恒时 pipeline 直接抛错；
- **评测带基线**：每字段强制 majority baseline / net_gain / verdict 四列判定，不给总分。

## 安装

### 方式一：一键安装整个套件（推荐）

`scripts/install_plugin.py` 把 LangHuan 作为**一个整体**安装：安全解压全部 5 个技能 + 创建统一密钥配置（key 只需填一处）。仅依赖 Python 标准库，Windows、macOS、Linux 使用同一入口；`scripts/install_plugin.sh` 保留为兼容包装。

```bash
git clone git@github.com:HualongHong/LANGHUAN.git && cd LANGHuan

# 安装全部技能到宿主技能目录（默认 ~/.agents/skills，可用 --target 指定）
# Windows 可用 python 或 py -3；macOS / Linux 通常用 python3
python scripts/install_plugin.py install

# 只需在这一个文件里填 API key（DeepSeek / MiniMax / Qwen / OpenAlex 邮件占位）
vim ~/.agents/skills/langhuan.env

# 重启宿主 Agent（DSH / Kimi / TRAE / Codex）即可按 triggers 唤起 5 个技能
```

key 管理是**单入口**的：中央文件 `~/.agents/skills/langhuan.env` 经**硬链接**分发给各 `langhuan-*/.env`——改中央文件即实时改全部，无需同步操作；若硬链接失效（跨卷/文件被复制），或文件系统不支持硬链接而自动退化为复制，跑一次 `python scripts/install_plugin.py sync-env` 重建同步。不填 key 也能运行：技能自动走 agent_bridge 零 key 模式（模型调用由宿主 Agent 完成）。升级会保留中央密钥、LSH 用户版 `config/providers.json` 和未知数据文件；安装器拒绝路径穿越、链接/junction、特殊文件、Windows/macOS 路径冲突及超限归档；全部包解压校验成功后才开始安装，重复安装会跳过内容未变的文件。上一版清单中有、但新版已删除的包文件会移至 `.langhuan-backups/<安装批次>/`，不会静默删除；损坏或越界的旧清单会在写入前中止升级。

### UOS（统信）支持

UOS V20/V25（amd64/arm64）按 Linux 兼容路径支持：统一 Python 安装器、硬链接凭据分发、无头 OpenCV 与三平台相同的测试矩阵。要求 Python **3.14+**；UOS 仓库若只提供旧版 Python，请先通过 python.org、uv 或源码安装 3.14，再执行：

```bash
python3.14 scripts/install_plugin.py install
python3.14 scripts/doctor.py --offline
```

APA 使用 `opencv-python-headless`，不依赖桌面 libGL；fastText 仍为可选增强。拥有 UOS 机器时可注册 GitHub self-hosted runner（标签 `uos`），手动运行 `.github/workflows/uos-selfhosted.yml` 执行同一套测试与构建；主 CI 不引入第三方 UOS 容器镜像。

### 方式二补充：宿主插件形态（设置卡片 / 配置同步）

除技能形态外，LangHuan 还以各宿主的**原生插件形态**接入，把模型运营商注册表、标注/决策角色槽与密钥环境变量名纳入宿主的设置体系，统一落盘为 lit-scout-harvester 的 `providers.json`。技能形态管「怎么干活」，宿主插件形态管「用哪个模型入口、key 叫什么名字」；两者经 `providers.json` + 中央 `langhuan.env` 只读耦合，互不依赖。

共享核心为 [`plugin-core/`](plugin-core/)（`@langhuan/plugin-core`：11 家运营商预置 + 配置解析校验 + providers.json 原子落盘，宿主无关、零依赖）。

#### DSH（DeepSeek Harness）—— 原生设置卡片

[`dsh-plugin/`](dsh-plugin/README.zh.md)（`@langhuan/dsh-plugin`）：schemastery Config + 图形设置卡片（0.1.x/0.2.x 双版本探测）。接入步骤见 [`dsh-plugin/INSTALL.zh.md`](dsh-plugin/INSTALL.zh.md)。

#### TRAE —— VS Code 扩展设置卡片

[`trae-plugin/`](trae-plugin/README.zh.md)：标准 VS Code 扩展（纯 JS 无构建），`contributes.configuration` 在 TRAE 设置里生成 LangHuan 配置区（标注/决策角色下拉 + 进阶覆盖），变更自动同步 providers.json。

```bash
cd trae-plugin && npx @vscode/vsce package     # 打出 langhuan-provider-card-0.1.0.vsix
# TRAE: Ctrl+Shift+P → Extensions: Install from VSIX… → 选该文件
# 设置里搜 "LangHuan" 即见配置卡片；详见 trae-plugin/INSTALL.zh.md
```

另有 **Agent 插件形态**（5 个技能直接进 Trae Agent，`trae-user-upload` 个人插件）：
`python scripts/build_host_plugin.py --host trae` 后按 [`trae-plugin/agent-plugin-INSTALL.zh.md`](trae-plugin/agent-plugin-INSTALL.zh.md) 部署。

#### Kimi Work 桌面端 —— 插件 + 供应商配置同步

[`kimi-plugin/`](kimi-plugin/README.zh.md)：Kimi 插件（`kimi.plugin.json` + 字段手册 Skill + 命令；经 **Plugin Builder** 登记为 Kimi Work 个人插件，Kimi Code CLI 也可直接 `/plugins install`），配套同步脚本把卡片配置翻译为供应商配置（`api_key_env` 语义与卡片一致）。

```bash
# Kimi Work：插件中心 → Plugin Builder → 创建个人插件 → 选 D:/opt/dev/LangHuan/kimi-plugin
# （kimi-plugin/.claude-plugin/plugin.json 源清单已按 Kimi "./" 路径规范修复，转换零修复通过；
#  也可把 kimi-plugin/ 打 zip 再喂，或直接把 GitHub 仓库链接发给 Plugin Builder 并说明"只转 kimi-plugin 子目录"）
# Kimi Code CLI 备选：/plugins install D:/opt/dev/LangHuan/kimi-plugin
# 同步脚本（两宿主通用）：
python kimi-plugin/scripts/sync_kimi_providers.py        # --dry-run 先预览
```

#### WorkBuddy —— models.json 同步脚本

[`workbuddy-plugin/`](workbuddy-plugin/README.zh.md)：WorkBuddy 无第三方设置卡片 API，用同步脚本把启用的运营商注入 `models.json`（⚠️ 该宿主只支持 key 明文存储，脚本会显著标注这一红线偏离，请勿分发 models.json）。除 models.json 同步外，还可用**个人插件市场**形态一次装入全部 6 个技能（`python scripts/build_host_plugin.py --host workbuddy` → 官方 CLI `plugin marketplace add` + `plugin install --scope user`，详见 [`workbuddy-plugin/INSTALL.zh.md`](workbuddy-plugin/INSTALL.zh.md)，内含 CLI 配置目录/端口两个坑的解法）。

```bash
python workbuddy-plugin/scripts/sync_workbuddy_models.py --dry-run   # 预览
python workbuddy-plugin/scripts/sync_workbuddy_models.py             # 实跑后完全退出并重启 WorkBuddy
```

各宿主的接入契约与配置细节见对应插件目录的 `README.zh.md` 与 `INSTALL.zh.md`（宿主契约调研笔记属开发过程记录，本地留存不随仓库发布）。

### 方式二：从源码构建

```bash
git clone git@github.com:HualongHong/LANGHUAN.git && cd LANGHUAN
python build_plugin.py build                      # 按 suite.yaml 构建全部技能 zip 到 dist/
python build_plugin.py freeze --version 0.1.0     # 冻结：MANIFEST.sha256 + FROZEN.md
python build_plugin.py verify                     # 零回归比对
python scripts/build_host_plugin.py               # 构建 WorkBuddy/Trae 宿主插件包到 dist/
```

运行基线：Python **>= 3.14**（各技能统一 Python 3.14 基线，见 `suite.yaml`）。

### 技能形态 vs 插件形态（避免重复命中）

同一技能可能以两种形态同时存在于一个宿主：

| 形态 | 安装方式 | 出现位置 |
|---|---|---|
| 技能形态 | `python scripts/install_plugin.py install` → `~/.agents/skills/langhuan-*` | 所有读该目录的宿主（DSH、Kimi Code…） |
| 插件形态 | 各宿主个人插件（上文 Trae/WorkBuddy/Kimi Work 三节） | 仅该宿主 |

两者并存时触发词会**重复命中**（2026-11-08 三端实装均遇到）。取舍原则：

- 某宿主若已装插件形态，就在该宿主停用技能形态那份（Trae 可列入
  `skill-config.json` 的 `disabledSkills`；WorkBuddy 在插件/技能页开关）；
- **绝不要删除** `~/.agents/skills/langhuan-lit-scout-harvester/`——中央
  `langhuan.env` 与各技能 `.env` 的硬链接、`config/providers.json` 都在这棵树里，
  删了所有宿主的 key 通道一起断（可用 `python scripts/install_plugin.py sync-env` 修复，但没必要走这一遭）。

运行 `python3 scripts/doctor.py --offline` 的 `origins` 组可只读检查 WorkBuddy/TRAE 的共享技能、
宿主技能和插件技能是否同名重叠，并识别 TRAE `skill-config.json` 的 `disabledSkills`。
WARN 表示可能重复命中，仍需用户在宿主 UI 中确认和停用；doctor 不会自动修改活部署。
自定义目录可用 `LANGHUAN_SKILLS_DIR`、`LANGHUAN_WORKBUDDY_HOME`、`LANGHUAN_TRAE_HOME`。
`--offline` 跳过 MinerU/Sciverse/Dianshi 网络探测但保留本地配额看板；追加 `--json`
可得到仅含 ok/fail/warn/offline/findings 的机器可读摘要，FAIL 时进程退出码仍为 1。

## 使用

技能安装后由宿主 Agent 按 SKILL.md 的 `triggers` 自动唤起，典型触发：

- 「解析 WOS / CNKI 题录」「批量提取文献元数据」「按自定义 schema 抽取领域字段」→ lit-scout-harvester
- 「识别图鉴图片」「提取物种描述」→ archive-plate-assembler
- 「评估与某高校/企业排他性合作可行性」→ anchor-verify-strategizer
- 「分析两个团队的合作前景」「ORCID 团队成果对比」→ peer-collab-strategizer

LSH 另提供非交互入口 `scripts/agent_run.py`（collect/apply 两段式，`--resume` 断点续抓），适合流水线与长任务。

## 开发

```bash
# 在隔离 venv 安装依赖与共享库（Windows 可用 py -3，macOS/Linux 通常用 python3）
python -m pip install -r skills/lit-scout-harvester/requirements-agent.txt
python -m pip install ./libs/agentkit

# 以下命令三平台一致，分别在本目录、libs、技能目录执行
python -B -m pytest scripts/tests workbuddy-plugin/tests kimi-plugin/tests -q
cd libs && python -B -m pytest agentkit/tests -q
cd ../skills/lit-scout-harvester && python -B -m pytest tests -q
```

[CI 工作流](.github/workflows/ci.yml)在 Windows、macOS、Linux 上分别运行主套件与 APA 测试、Node 宿主测试、全量构建、密钥扫描和真实安装冒烟；不读取任何仓库密钥。

```
LangHuan/
├── skills/            # 五个成员技能（各自 SKILL.md + 源码 + tests）
├── libs/agentkit/     # 共享层（构建时 vendor 进各 zip）
├── docs/              # 公开用户文档（用户说明书等，随仓库上传 git）
├── dev-docs/          # 开发过程文档（本地维护，已被 .gitignore 排除，不上传 git）
├── dist/              # 构建产物（skill zip，本地生成不入库）
├── scripts/           # 仓库工具脚本
├── build_plugin.py    # 统一构建 + freeze/verify
└── suite.yaml         # 成员清单与构建参数（事实来源）
```

## 路线图

- archive-plate-assembler：图版裁切完善与打包；
- 两段式架构与候选收窄在真实语料上的基准评测；
- 宿主凭据 broker（DSH Capsule 类）对接；
- 真实 Windows/macOS 宿主 UI 与外部服务凭据流程实机验收。

## 许可

MIT（见 [LICENSE](LICENSE)）。
