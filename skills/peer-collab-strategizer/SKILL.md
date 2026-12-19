---
name: langhuan-peer-collab-strategizer
version: 0.1.0
description: >
  LangHuan Suite · 高校/科研团队非排他性学术合作可行性评估技能
  （Peer-Collab-Strategizer v0.1.0）。基于 LLM 公开信息锚点 + 人工验证双轨制，
  经本团队画像、目标团队画像（ORCID 优先）、学术生态位扫描、SWOT × 合作模式
  整合四阶段，系统评估 PI 课题组之间建立非排他性学术合作（联合发表/数据方法
  共享/联合申报/人员互访）的可行性；含锚点条目八字段标注（互补性贡献星级 +
  独立性影响）、GAP/VT/SD/VETO 编号体系、多规则合规 lint（八字段锚点、双技能回执、来源覆盖、
  消歧与独立性保障条款等）、外部 Agent 核验任务包/裁决双 JSON 协议与 DeepSeek 合成脚本。
whenToUse: >
  当需要评估两个高校/科研团队（PI 课题组）之间的非排他性学术合作前景、
  基于 ORCID 公开数据做目标团队成果画像与生态位扫描、产出 SWOT × 合作模式
  分析报告（附独立性保障条款），或对合作评估报告做合规校验、导出外部 Agent
  核验任务包并回导裁决时使用。排他性产学研合作请改用 Anchor-Verify-Strategizer。
triggers:
  - 高校/科研团队学术合作可行性评估
  - 课题组（PI 团队）合作前景分析
  - 联合发表 / 联合项目申报可行性
  - ORCID 团队成果画像
  - SWOT × 合作模式分析报告
  - 合作报告合规校验（lint）
  - 导出 / 回导外部 Agent 核验任务包
  - 独立性保障条款检查
category: research-tools
author: LangHuan Suite
license: MIT
---

# Peer-Collab-Strategizer (PCS)

> 基于 LLM 公开信息锚点 + 人工验证双轨制，评估高校/科研团队（PI 课题组）之间建立**非排他性学术合作**的可行性，输出 SWOT × 合作模式分析报告（附独立性保障条款）；核心是保持双方团队独立性、最大化互补杠杆。

**铁律**：LLM 不做团队适配度结论与独立性裁决，只做合作线索发现。团队适配判断、独立性边界划定必须经人工验证，LLM 的全部产出均为"锚点 + 可验证假设"。

- **版本**：v0.1.0（本文件为技能唯一入口 `SKILL.md`，位于包根目录）
- **设计规格与开发日志**：属开发过程记录，仅在源码开发环境本地留存，不随技能包分发

## 适用场景与用户

- **适用场景**：联合发表、数据/方法共享、联合项目申报、人员互访、长期学术伙伴关系等**非排他性**合作的可行性评估
- **目标用户**：PI、课题组合作联络人、院系科研管理人员
- **姊妹技能**：Anchor-Verify-Strategizer（AVS）——企业 × 机构的**排他性**产学研合作评估，分工见适用边界
- **协同技能**：langhuan-lit-scout-harvester（LSH）——题录解析与文献字段抽取；涉及文献计量、中文文献覆盖或批量题录证据时须协同运行（或在首页明确记录未运行原因）

## 双技能协同与运行回执（强制约定）

1. **不漏跑、不伪造**：任务涉及文献产出清单、中文文献覆盖、题录计量或引用指标时，默认须同时运行 `langhuan-lit-scout-harvester` 与本技能。若宿主未安装 LSH、输入材料不是题录文件、或用户显式限制只跑单技能，必须在报告首页「实际使用/未使用技能」表把 LSH 标为「未运行」并写明具体原因，不得静默略过，也不得把干跑（`--dry-run`）或仅 `collect` 未完成的运行写成「已运行」。
2. **LSH 标准零 key 解析命令**（产出 CSV 与机器回执 `<workdir>/receipts/langhuan-lit-scout-harvester.json`，并按 `--source-db` 另存按源回执）：

```bash
python <LSH技能目录>/scripts/agent_run.py --input <CNKI或万方或维普官方导出文件> \
  --config <LSH技能目录>/config/cnki.yaml --parse-only --source-db CNKI \
  --workdir <本任务workdir>
```

   `--parse-only` 关闭翻译/摘要切分与 LLM 抽取预筛模块，无需 API key；支持 WOS plaintext、CNKI Refworks/自定义（含全角冒号标签）、万方/维普中文标签及 RIS 导出；`--source-db` 可填 `CNKI` / `万方` / `维普` / `WOS`。任务要求双技能验收时追加 `--require-skill langhuan-lit-scout-harvester` 做 lint 硬门禁。
3. **首页证据区块**：`phase2-peer.md` / `phase4-swot-draft.md` / `phase4-swot-final.md` 第 0 节已内置 `LANGHUAN:EVIDENCE-SUMMARY` 标记区块（技能回执表 + 来源覆盖矩阵）。运行 `agent_run.py coverage --source-json <采集JSON> --report <报告.md>` 可从真实 LSH 回执与采集结果 JSON 生成并幂等写入；未运行/失败/无权限源须写明原因，中文源少于 2 个时脚本自动生成不与现有编号冲突的 `SD-XX` 中文代检草稿。禁止把覆盖矩阵里的记录数手工改大（lint 会核对 LSH 回执计数）。
4. **报告硬校验**：终稿交付前运行：

```bash
python scripts/agent_run.py --workdir <任务workdir> lint <报告.md> \
  --require-skill langhuan-lit-scout-harvester --require-coverage --json-out output/lint.json
```

   或在只核查回执时运行 `agent_run.py verify-receipts`（缺省同时核验 PCS 与 LSH 的 `success` 回执）。
5. **ResearchGate 与付费墙边界**：ResearchGate 无官方 API，覆盖矩阵中固定为「仅人工核验」，不自动化抓取；CNKI/万方/维普只导入用户通过机构权限官方导出的文件，不爬网页、不绕登录墙。

## 内容目录

本技能为内容驱动型：领域资产在 `peer-collab-strategizer/` 内容目录内（下表路径相对技能包根目录）——

| 路径 | 内容 |
|---|---|
| `peer-collab-strategizer/methodology/` | 双轨制工作流、D1-D6 六类数据、八字段标注（互补性贡献/独立性影响）、合作模式谱系五档、独立性保障条款清单、信源评级与质量控制 |
| `peer-collab-strategizer/templates/` | Phase 1-4 报告模板（S-/P-/L-/SWOT- 前缀条目） |
| `peer-collab-strategizer/prompts/` | 四个 Agent 角色提示词（含 ORCID 检索式与 ResearchGate 人工核验引导） |
| `peer-collab-strategizer/interface/` | 外部 Agent 核验接口规范 + 任务包/裁决 JSON Schema |
| `peer-collab-strategizer/examples/` | 走查案例 |

## 使用流程（四阶段）

| 阶段 | 名称 | 轨道 | 模板（相对技能根） | 提示词（相对技能根） |
|---|---|---|---|---|
| Phase 1 | 本团队画像 (Self) | LLM 100%（内部材料由人工喂入） | `peer-collab-strategizer/templates/phase1-self.md` | `peer-collab-strategizer/prompts/search-self.md` |
| Phase 2 | 目标团队画像 (Peer) | LLM 100%（ORCID 优先、公开源锚点） | `peer-collab-strategizer/templates/phase2-peer.md` | `peer-collab-strategizer/prompts/search-peer.md` |
| Phase 3 | 学术生态位扫描 (Landscape) | LLM 100% + SD 委托单 | `peer-collab-strategizer/templates/phase3-landscape.md` | `peer-collab-strategizer/prompts/search-landscape.md` |
| Phase 4 | SWOT × 合作模式整合 | LLM 草稿 → 人工两轮迭代 | `peer-collab-strategizer/templates/phase4-swot-draft.md` / `peer-collab-strategizer/templates/phase4-swot-final.md` | `peer-collab-strategizer/prompts/synthesize-collab.md` |

四象限定位：**X=互补强度 × Y=独立性风险**（高互补低风险=优先推进；高互补高风险=模式降档+保障条款；低互补低风险=弱连接维护；低互补高风险=不推荐）。合作模式谱系五档：成果引用与思路借鉴 / 数据方法共享 / 联合发表 / 联合项目申报 / 人员互访·共建平台，档位 ≥3 必须附独立性保障条款（数据主权、署名权、后续独立申报权、学生培养归属、退出与成果延续规则）。

## 前置条件（Step 0）

- 已明确**我方团队**：合作动机、可供给项（数据/方法/平台/人力）、独立性底线清单
- 已锁定**目标团队**（至少 1 个）：PI 及核心成员名单，尽量收集其 ORCID iD 列表；确认团队边界（PI 个人成果 vs 团队成果，大团队/小团队归属）
- 锁定 1 个或多个技术方向
- 确认信源范围（ORCID 公共 API 首选、OpenAlex 团队级聚合补充；涉及中文文献覆盖时联动 LSH 导入 CNKI/万方/维普官方导出；ResearchGate 仅人工核验辅助，抓取违反 ToS 不进自动化管线）
- （可选）指定关键合作诉求的优先级（先联合发表还是先共享数据）

## 执行流程（Step 1-5）

1. **Step 1**：并行执行 Phase 1 + Phase 2（LLM 轨道，目标侧以 ORCID 公开接口为锚点底稿、OpenAlex 交叉验证；文献题录批量解析交给 LSH）
2. **Step 2**：执行 Phase 3 学术生态位扫描（同领域团队地图、生态位重叠/空白、多线并行空间与并行冲突登记）
3. **Step 3**：基于 Phase 1-3 全部锚点产出 SWOT × 合作模式草稿（走 `agent_run.py synthesize`）
4. **Step 4**：人工验证——D3/D4/D5/D6 类条目强制人工（在研方向、团队内部情况、PI 隐性诉求、第三方优先承诺），修正 SWOT 各条目
5. **Step 5**：产出终稿 + 合作模式候选与独立性保障条款清单，并通过 `lint` 合规校验

## 文件索引

```text
<技能根>/
├── SKILL.md                        # 本文件：唯一技能入口（包根目录）
├── agentkit/                       # vendor 共享库（构建时自动打入）
├── scripts/                        # agent_run / lint_report / synthesize_collab / fetch_team_orcid
│                                   # / export_verification_tasks / import_verdicts 等工具脚本
├── requirements.txt
└── peer-collab-strategizer/
    ├── methodology/                # 双轨制工作流、D1-D6、谱系五档、独立性边界、质量控制
    ├── templates/                  # phase1-self / phase2-peer / phase3-landscape / phase4-swot-draft / phase4-swot-final
    ├── prompts/                    # search-self / search-peer / search-landscape / synthesize-collab
    ├── interface/                  # 外部 Agent 核验接口规范 + JSON Schema
    └── examples/                   # 走查案例
```

## 适用边界

**适合**：联合发表前的互补性与署名规则评估；数据/方法共享的使用边界设计；联合项目申报前的分工与 IP 框架预研；长期学术伙伴关系的生态位匹配。

**不适合**：企业委托课题（属横向合作谈判）；**排他性**联合实验室/独家许可谈判（那是 AVS 场景）；已进入合同或协议签署阶段的合作（需法务尽调）。

## 局限性声明

1. **适配度结论不可完全由 LLM 产出**：D3/D4/D5/D6 类数据的不可获取性决定第一轮产出必然是"假设驱动"的，必须经人工验证。
2. **ORCID 覆盖不全**：部分学者无 iD 或成果未挂 iD（ORCID `works=0` 空壳不能单独作为主成果底稿）→ 以 OpenAlex 聚合交叉验证，差异项标人工。
3. **ResearchGate 合规风险**：无官方公开 API，坚持"人工核验辅助"定位，不做自动化抓取。
4. **非排他性的度**：多线并行≠无冲突（如同一成果的合作署名撞车），Phase 3 需登记并行冲突。

## 宿主 Agent 用法

- **非交互入口**：`scripts/agent_run.py <子命令>`，stdout 仅 JSON 摘要（`ok/subcommand/统计字段/elapsed_s`），退出码 0=成功、1=运行失败、2=参数错误。
  - `lint <报告.md...> [--require-skill 技能名] [--require-coverage] [--strict-receipt] [--json-out 路径]` — 合规校验（八字段 + 回执 + 覆盖 + 消歧），stdout JSON 摘要内联 `issues`（可用 `--max-findings` 控制，`--json-out` 写完整清单防截断）
  - `synthesize --self-team X --peer-team Y --tech-directions A B --gap-start N --phase1 .. --phase2 .. --phase3 ..` — Phase 4 SWOT × 合作模式草稿合成（需 .env 的 DeepSeek 凭据）
  - `export-tasks <报告.md>` — 导出外部 Agent 核验任务包 JSON
  - `import-verdicts <报告.md> <裁决.json>` — 回导裁决（dry-run 默认，`--apply` 写回 VETO/核验等级）
  - `selfcheck [--iid ORCID]` — ORCID 公共 API 连通性自检（免 key，需网络）
  - `verify-receipts [--require-skill 技能名]` — 校验 workdir 内必需技能的 success 回执（缺省核验 PCS + LSH）
  - `coverage [--source-json 采集.json] [--report 报告.md] [--strict]` — 生成来源覆盖矩阵、中文 SD 代检草稿并回写首页证据区块
  - `bundle <报告.md> [--out-dir 目录] [--max-summary-chars 1800]` — 产出「1 页摘要（抽取式草稿待确认）+ 完整报告副本 + JSON 证据包」三件套，另附固定种子抽检表 `audit_sample.json` 与哈希清单 `bundle_manifest.json`
  - `extract-sections --input <文件> [--toc] [--query 词] [--max-chars 3000]` — 长 PDF/网页先出目录或按关键词抽取带页码/节标题的证据片段，严格受字符预算约束（无命中返回空清单，不拿首段凑数）

**辅助工具脚本（`scripts/` 下，均可独立命令行运行）**：

| 脚本 | 作用 |
|---|---|
| `fetch_openalex.py` | OpenAlex 作者/作品已测采集：ORCID `works=0` 空壳自动降级转 OpenAlex、候选消歧打分与 `candidate_table`、filter 白名单与 `author.id` 规范化、缓存与退避预算、失败也写 `source_reports` |
| `fetch_team_orcid.py` | 团队 ORCID 成果聚合（走共享预算 HTTP 层，单成员失败隔离、`source_reports` 状态输出） |
| `enrich_works.py` | OpenAlex/Crossref/PubMed/Semantic Scholar 多源元数据补全与降级：单源 429/超时隔离不阻断，总时间预算封顶，RG 固定「仅人工核验」入表 |
| `build_search_queries.py` | 中文姓名+机构别名+主题 → WebSearch 精确短语、MCP 短查询组、OpenAlex/CNKI/万方/维普/WoS/PubMed 检索式 |
| `filter_candidates.py` | 候选文献相关性门槛过滤：主题零命中或明确非目标作者即拒绝，被拒项带理由进 `rejected_low_relevance`，无达标明确「无可靠结果」 |
| `lint_report.py` | 除 `agent_run.py lint` 外，另支持 `--json`、`--json-out`（完整不截断）、`--max-findings`、`--fix`（默认 dry-run diff，`--apply` 写回前自动备份，只修安全结构绝不编造 URL/日期/置信度/事实） |
- **四阶段主流程**：Phase 1-3 检索由宿主 Agent 按 `prompts/` 执行（DeepSeek API 无联网，ORCID/OpenAlex 等公开接口检索依赖宿主 WebSearch/FetchURL；ResearchGate 仅人工核验，不做自动化抓取）；Phase 4 合成走 `synthesize` 子命令。凭据：技能根 `.env`（`DEEPSEEK_API_KEY` / `DEEPSEEK_BASE_URL`）。
- **Phase 3 出口门禁（接入 langhuan-percolation-scout）**：生态位扫描进入 Phase 4 前，须用 percolation-scout 的覆盖率门禁判定探索是否"渗流饱和"——覆盖率未达标/盲区登记不完整时，禁止输出"无合作通路"类结论（那是采样假象）；其桥接候选清单（SD- 编号）可直接喂 Phase 4 合成。详见 `percolation-scout/methodology/explore-bridge-workflow.md`（在 langhuan-percolation-scout 技能包内）。

## 安装

Python ≥ 3.14（与套件 `suite.yaml` 基线一致）。开发态在技能目录建独立 venv：

```bash
python -m venv .venv
# Windows: .venv\Scripts\python.exe -m pip install -r requirements.txt
# macOS/Linux/UOS:
.venv/bin/python -m pip install -r requirements.txt
```

依赖主要为 `aiohttp`（Phase 4 合成路径；离线 lint/解析脚本均为标准库），pip 源不稳定时可加 `-i https://mirrors.aliyun.com/pypi/simple/`。随后复制 `.env.example` 为 `.env`（或依赖套件中央 `langhuan.env` 硬链接分发）填入凭据。打包分发由套件根 `build_plugin.py` 统一产出 skill zip（vendor `agentkit`，自包含）。
