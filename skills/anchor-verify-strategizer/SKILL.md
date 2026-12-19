---
name: langhuan-anchor-verify-strategizer
version: 1.1.1
description: >
  LangHuan Suite · 产学研排他性合作可行性评估技能（Anchor-Verify-Strategizer v1.1.1）。
  基于 LLM 公开信息锚点 + 人工验证双轨制，经企业锚点画像、机构锚点画像、
  竞争格局扫描、SWOT × 排他性整合四阶段，系统评估企业与研究机构建立排他性
  产学研合作的可行性；含锚点条目八字段标注、GAP/VT/SD/VETO 编号体系、
  七规则合规 lint、外部 Agent 核验任务包/裁决双 JSON 协议与 DeepSeek 合成脚本。
whenToUse: >
  当需要评估企业与高校/科研院所的排他性产学研合作潜力、做技术转移前的
  生态扫描与合作伙伴筛选、产出 SWOT × 排他性分析报告，或对评估报告做
  合规校验、导出外部 Agent 核验任务包并回导裁决（含一票否决）时使用。
triggers:
  - 产学研排他性合作可行性评估
  - 企业与研究机构合作锚点画像
  - SWOT × 排他性分析报告
  - 技术转移 / 合作伙伴筛选与生态扫描
  - AVS 报告合规校验（lint）
  - 导出外部 Agent 核验任务包
  - 回导核验裁决 / 一票否决
category: research-tools
author: LangHuan Suite
license: MIT
---

# Anchor-Verify-Strategizer (AVS) · 技能入口

> 基于 LLM 公开信息锚点 + 人工验证双轨制，系统评估企业与研究机构之间建立排他性产学研合作的可行性，最终输出 SWOT × 排他性分析报告。当前聚焦碳足迹追踪 / 减碳绿碳技术 / 碳金融三大技术方向。

**铁律**：LLM 不做排他性结论，只做排他性线索发现。排他性核心判断必须经过人工验证，LLM 的全部产出均为"锚点 + 可验证假设"。

- **版本**：v1.1.1（本文件为技能唯一入口 `SKILL.md`，位于包根目录）
- **适用场景**：产学研合作排他性潜力评估（当前聚焦碳足迹追踪 / 减碳绿碳技术 / 碳金融三大技术方向）
- **目标用户**：战略规划人员、产学研合作负责人、技术转移办公室
- **设计档案与开发日志**：属开发过程记录，仅在源码开发环境本地留存，不随技能包分发

## 内容目录

本技能为内容驱动型：领域资产在 `anchor-verify-strategizer/` 内容目录内（下表路径相对技能包根目录）——

| 路径 | 内容 |
|---|---|
| `anchor-verify-strategizer/methodology/` | 双轨制工作流、D1-D6 六类数据、八字段标注、信源评级、事实核验 V0-V3/VETO、质量控制 |
| `anchor-verify-strategizer/templates/` | Phase 1-4 报告模板（企业画像 / 机构画像 / 竞争格局 / SWOT 草稿与终稿） |
| `anchor-verify-strategizer/prompts/` | 四个 Agent 角色提示词（Anchor-Searcher ×3 + SWOT-Composer/Gap-Analyzer） |
| `anchor-verify-strategizer/interface/` | 外部 Agent 核验接口规范 + 任务包/裁决 JSON Schema |
| `anchor-verify-strategizer/examples/` | 钢铁 × 碳领域全链路走查案例 |

## 使用流程（四阶段）

| 阶段 | 名称 | 轨道 | 模板（相对技能根） | 提示词（相对技能根） |
|---|---|---|---|---|
| Phase 1 | 企业锚点画像 | LLM 100% | `anchor-verify-strategizer/templates/phase1-enterprise.md` | `anchor-verify-strategizer/prompts/search-enterprise.md` |
| Phase 2 | 机构锚点画像 | LLM 100% | `anchor-verify-strategizer/templates/phase2-institution.md` | `anchor-verify-strategizer/prompts/search-institution.md` |
| Phase 3 | 竞争格局扫描 | LLM 100% | `anchor-verify-strategizer/templates/phase3-landscape.md` | `anchor-verify-strategizer/prompts/search-landscape.md` |
| Phase 4 | SWOT × 排他性整合 | LLM 60% + 人工 40%（两轮迭代） | `anchor-verify-strategizer/templates/phase4-swot-draft.md` / `anchor-verify-strategizer/templates/phase4-swot-final.md` | `anchor-verify-strategizer/prompts/synthesize-swot.md` |

## 前置条件（Step 0）

- 已选定目标企业（至少 1 家），并确认其**曾用名/更名历史**（如有，须一并纳入检索）
- 已选定目标研究机构（至少 1 家），并明确其**组织边界**（下属部门、挂靠平台、需排除的易混淆独立机构）
- 锁定三大技术方向之一或多个：碳足迹追踪 / 减碳绿碳技术 / 碳金融
- 确认可获取的信源范围（是否有企业内部数据库、专家网络等）
- （可选）指定关键学者/决策人的排序优先级

## 执行流程（Step 1-5）

1. **Step 1**：并行执行 Phase 1 + Phase 2（LLM 轨道，1-2 小时）
2. **Step 2**：执行 Phase 3 竞争格局扫描（LLM 轨道，1-2 小时）
3. **Step 3**：基于 Phase 1-3 全部锚点产出 SWOT 草稿（LLM 轨道，30 分钟）
4. **Step 4**：人工验证——按紧急度排序验证假设，修正 SWOT 各条目（人工轨道，2-5 个工作日）
5. **Step 5**：产出 SWOT 终稿 + 排他性合作模式推荐（1 小时）

详细步骤见 `anchor-verify-strategizer/methodology/dual-track-workflow.md`。

## 文件索引

```text
<技能根>/
├── SKILL.md                        # 本文件：唯一技能入口（包根目录）
├── agentkit/                       # vendor 共享库（构建时自动打入）
├── scripts/                        # agent_run / lint_report / synthesize_swot
│                                   # / export_verification_tasks / import_verdicts / test_deepseek
├── requirements.txt
└── anchor-verify-strategizer/
    ├── methodology/                # six-data-types / dual-track-workflow / swot-exclusivity / quality-control / fact-verification
    ├── templates/                  # phase1-enterprise / phase2-institution / phase3-landscape / phase4-swot-draft / phase4-swot-final
    ├── prompts/                    # search-enterprise / search-institution / search-landscape / synthesize-swot
    ├── interface/                  # agent-verification-api.md 与核验 JSON Schema
    └── examples/                   # steel-carbon-case.md（虚构演示数据走查）
```

## 适用边界

**适合**：排他性合作前的可行性评估；技术转移办公室筛选合作伙伴；战略投资前的产学研生态扫描。

**不适合**：纯学术合作（无排他性诉求）；仅公开信息即可完成的浅层调研（直接用 LLM 即可）；已进入合同谈判阶段的合作（需法务尽调）。

## 局限性声明

1. **排他性结论不可完全由 LLM 产出**：D3/D4/D6 类数据的不可获取性决定第一轮产出必然是"假设驱动"的，必须经人工验证才能形成可靠结论。
2. **信源时效性依赖公开披露**：企业未及时发布 ESG 报告或公告时，锚点质量下降。
3. **领域知识依赖**：碳足迹/碳金融领域的专业性要求人工验证环节必须由具相关背景的人员执行。
4. **地缘与行业差异**：不同国家和行业的公开信息披露要求差异大，框架适用性需按场景校准。

## 宿主 Agent 用法

- **非交互入口**：`scripts/agent_run.py <子命令>`，stdout 仅 JSON 摘要（`ok/subcommand/统计字段/elapsed_s`），退出码 0=成功、1=运行失败、2=参数错误。
  - `lint <报告.md...>` — 七规则合规校验（ERROR/WARN + 编号连续性）
  - `synthesize --enterprise X --institution Y --tech-directions A B --gap-start N --phase1 .. --phase2 .. --phase3 ..` — Phase 4 SWOT 草稿合成（需 .env 的 DeepSeek 凭据）
  - `export-tasks <报告.md>` — 导出外部 Agent 核验任务包 JSON（dry-run 可核）
  - `import-verdicts <报告.md> <裁决.json>` — 回导裁决（dry-run 默认，`--apply` 写回 VETO/核验等级）
  - `selfcheck` — DeepSeek 连通性自检（需 .env 与网络）
- **四阶段主流程**：Phase 1-3 的检索由宿主 Agent 按 `prompts/` 执行（DeepSeek API 无联网能力，检索依赖宿主 WebSearch/FetchURL）；Phase 4 合成走 `synthesize` 子命令。凭据：技能根 `.env`（`DEEPSEEK_API_KEY` / `DEEPSEEK_BASE_URL`）。
- **Phase 3 出口门禁（接入 langhuan-percolation-scout）**：竞争格局扫描进入 Phase 4 前，须用 percolation-scout 的覆盖率门禁判定探索是否"渗流饱和"——覆盖率未达标/盲区登记不完整时，禁止输出"无合作通路/无竞争交集"类结论（那是采样假象）；其桥接候选清单（供应链共现、合作桥边，SD- 编号）可直接喂 Phase 4 合成。详见 langhuan-percolation-scout 技能包内 `percolation-scout/methodology/explore-bridge-workflow.md` §4。

## 安装

要求 Python ≥ 3.14。解压后执行 `./install.sh`（建 venv → 安装依赖 → 生成 .env 占位 → py_compile 自检；pip 源不稳定时可在脚本中改用阿里云镜像 `https://mirrors.aliyun.com/pypi/simple/`）；Windows 下也可手动 `python -m venv .venv` 后用 `.venv\Scripts\python.exe -m pip install -r requirements.txt`。
