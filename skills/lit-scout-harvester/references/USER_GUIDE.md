# Lit-Scout-Harvester 用户使用手册

> 版本：0.3.0  
> 适用对象：需要在 WOS、CNKI 等文献数据库中进行结构化信息抽取的研究人员。

---

## 1. 工具能做什么

Lit-Scout-Harvester 是一套面向文献题录的模块化抽取工具，当前已支持：

| 能力 | 说明 |
|------|------|
| **WOS 题录解析** | 读取 WOS 导出的纯文本题录（`.txt`），解析字段如标题、摘要、作者、地址、DOI、来源期刊等。 |
| **CNKI 题录解析** | 读取 CNKI 导出的 Refworks / 自定义格式，解析中文文献并保留基金、中图分类号等特有字段。 |
| **Schema 驱动的术语抽取** | 通过 JSON schema 定义任意抽取字段，由 LLM 从标题/摘要中提取结构化内容。 |
| **领域预筛选** | 可配置分类器先判断文献是否属于目标领域，再决定是否抽取。 |
| **作者地址解析** | 从 C1 字段解析作者机构、城市、国家，用于后续空间分析。 |
| **地理编码** | 对采样地点/机构地址进行地理编码（需本地 microservice 或 LLM fallback）。 |
| **GDP 加权** | 根据国家 GDP 为记录附加经济权重。 |
| **合作网络构建** | 构建国家/机构/作者合作网络。 |
| **多 LLM 供应商** | 支持 DeepSeek / OpenAI / Kimi / Qwen / MiniMax / Gemini / Claude，支持 fallback 与按模块选模型。 |
| **Loop Engineering** | 反馈 → 问题确认 → 规划 → 执行 → 评估的半自动迭代闭环。 |
| **人工复核队列** | 低置信度记录自动进入复核队列，提供交互式 CLI。 |
| **交互式 Schema 构建器** | 无需手写 JSON，通过命令行问答即可生成自定义抽取 schema。 |

---

## 2. 环境准备

### 2.1 创建虚拟环境并安装依赖

```bash
# 在项目根目录执行
python -m venv .venv

# Windows (Git Bash / PowerShell)
.venv\Scripts\activate

# Linux / macOS
source .venv/bin/activate

# 安装依赖
pip install -r requirements.txt
```

当前运行基线：Python 3.14+；Windows、macOS、Linux 均使用 venv 隔离环境。核心依赖不强制安装 fastText，缺失时自动回退 langdetect。

### 2.2 技能安装包（推荐）

项目已打包为技能安装包 `dist/lit-scout-harvester-skill.zip`，可直接分发到其他 Agent：

```bash
python -m zipfile -e dist/lit-scout-harvester-skill.zip lit-scout-harvester
cd lit-scout-harvester
python -m pip install -r requirements.txt
python -m pytest tests/unit -q
```

该包包含完整源码、配置、脚本以及预构建的 wheel。安装后通过 `import lit_scout_harvester` 调用库。

### 2.3 配置 API 密钥

工具默认使用 DeepSeek API 进行 LLM 抽取。请在项目根目录创建 `.env`：

```dotenv
DEEPSEEK_API_KEY=your-deepseek-api-key
DEEPSEEK_BASE_URL=https://api.deepseek.com/v1
```

如果使用其他 OpenAI 兼容接口，可在 `config/default.yaml` 中修改 `llm` 配置。

### 2.4 下载 fastText 语种模型（可选增强）

```bash
# 仅当平台提供 wheel 或已具备 C 工具链时安装；失败可跳过并自动使用 langdetect
python -m pip install fasttext-wheel
python scripts/download_fasttext_model.py --verify --update-config config/default.yaml
```

该命令会下载 `lid.176.ftz`（约 1 MB）到 `data/cache/`，验证模型可加载，并把路径写入 `config/default.yaml` 的 `skeleton.language_model_path`。下载器仅接受 HTTPS，限制文件大小并校验内置 SHA-256；断流、超限或哈希错配不会覆盖已有模型，配置写入也采用原子替换。网络不稳定时，可手动下载模型后放到 `data/cache/lid.176.ftz`，主程序会在复用前校验其哈希。

---

## 3. 目录结构速览

```
Lit-Scout-Harvester/
├── config/                 # 配置文件
│   ├── default.yaml        # 默认配置（只启用基础解析）
│   ├── sci_edu.yaml        # 科学教育场景
│   ├── paleoclimate.yaml   # 古气候场景
│   ├── paleoclimate_sample_rst.yaml  # 古气候 + sample_rst schema
│   ├── sample_rst.yaml     # 基于标注数据调优的 6 字段抽取
│   └── policy_analysis.yaml
├── data/                   # 缓存与外部数据
│   ├── cache/              # SQLite 缓存
│   └── alias_mappings/     # 机构/城市映射
├── references/             # 文档
│   ├── MODULE_DEV.md       # 模块/schema/测试开发指南
│   ├── LOOP_ENGINEERING.md # Loop Engineering 框架
│   ├── MULTI_MODEL_SETUP.md# 多模型配置
│   ├── MIGRATION_v0.1_to_v0.2.md  # 迁移指南
│   ├── BENCHMARK.md        # 性能基准
│   └── USER_GUIDE.md       # 本手册
├── scripts/                # 可执行脚本
│   ├── run_pipeline.py     # 主入口
│   ├── schema_builder.py   # 交互式 schema 构建器
│   ├── tune_schema.py      # schema F1 调优
│   ├── evaluate_schema.py  # 评估脚本
│   ├── review_cli.py       # 复核队列 CLI
│   ├── benchmark.py        # 性能基准
│   ├── loop_engineering/   # Loop Engineering 脚本
│   ├── update_gdp.py
│   └── update_inst_city.py
├── lit_scout_harvester/    # 主 Python 包
│   ├── core/               # 配置、缓存、LLM、pipeline、复核队列
│   │   └── llm_providers/  # 多模型 Provider 工厂
│   ├── modules/            # 抽取模块
│   ├── parsers/            # WOS / CNKI 解析器
│   ├── lang/               # 语种检测、翻译、摘要切分
│   └── schemas/            # JSON schema
├── tests/                  # 测试
└── output/                 # 默认输出目录
```

---

## 4. 快速开始

### 4.1 运行内置场景

```bash
# 默认配置（仅解析题录，不调用 LLM）
python scripts/run_pipeline.py tests/fixtures/sample.wos --config config/default.yaml

# 科学教育场景
python scripts/run_pipeline.py tests/fixtures/sample.wos --config config/sci_edu.yaml

# 古气候场景
python scripts/run_pipeline.py tests/fixtures/sample.wos --config config/paleoclimate.yaml

# 古气候 + sample_rst 调优 schema
python scripts/run_pipeline.py tests/fixtures/sample.wos --config config/paleoclimate_sample_rst.yaml

# 仅 sample_rst 6 字段抽取
python scripts/run_pipeline.py tests/fixtures/sample.wos --config config/sample_rst.yaml
```

### 4.2 只处理前 N 条记录（测试/预览）

```bash
python scripts/run_pipeline.py your_data.wos --config config/sample_rst.yaml --limit 10 --run-name preview
```

输出将写入 `output/preview.csv`。

### 4.3 输出文件说明

运行完成后，`output/` 目录会生成：

| 文件 | 说明 |
|------|------|
| `<run_name>.csv` | 主结果表，包含抽取字段、置信度、作者地址、flags 等。 |
| `CITATION.md` | 数据血缘声明，记录输入文件、配置、运行时间。 |
| `review_queue.db` | 复核队列数据库（低置信度/异常记录）。 |

CSV 中每个抽取字段都会伴随一个 `<field>_confidence` 列（取值 0.0–1.0，当前由模块统一填充为 0.8，后续可细化）。

---

## 5. CNKI 中文文献

### 5.1 导出数据

在 CNKI 检索结果页面：
1. 选择需要导出的文献；
2. 点击“导出/参考文献”；
3. 选择 **Refworks** 格式（推荐）或自定义格式；
4. 下载 `.txt` 文件。

### 5.2 运行抽取

```bash
python scripts/run_pipeline.py your_cnki.txt --config config/cnki.yaml
```

首次运行会交互式确认输出语言：
- 中文输出（默认）
- 英文输出
- 中英双语
- 保持原始

非交互环境（如批量脚本）可在配置中设置：
```yaml
skeleton:
  output_language: "zh"
cnki:
  confirm_language: false
```

CNKI 特有字段（基金、中图分类号等）会以 `raw_*` 列保留在输出中。

---

## 6. 多模型供应商（可选）

默认使用 DeepSeek。如需切换或配置 fallback，请参考 [`MULTI_MODEL_SETUP.md`](MULTI_MODEL_SETUP.md)。

典型用例：
- 术语抽取用 DeepSeek / Claude；
- 翻译用 Kimi / Qwen；
- 主模型失败时自动回退到 Qwen。

---

## 7. Loop Engineering（可选）

Loop Engineering 帮助把运行中的问题自动沉淀为 schema/配置改进。流程：

```bash
# 启用 loop_engineering 后运行流水线
python scripts/run_pipeline.py your_data.wos --config config/sample_rst.yaml

# 人工确认系统自动提议的 issues
python scripts/loop_engineering/issue_manager.py review

# 生成并审批更新计划
python scripts/loop_engineering/plan_update.py
python scripts/loop_engineering/review_update_plan.py review

# 执行已批准计划
python scripts/loop_engineering/execute_update.py
```

详见 [`LOOP_ENGINEERING.md`](LOOP_ENGINEERING.md)。

自定义验证默认按参数数组执行、不调用 shell，可用 `--validate-timeout` 限制时长：

```bash
python scripts/loop_engineering/execute_update.py \
  --validate-command "python -m pytest tests/unit/test_loop_engineering.py -q" \
  --validate-timeout 180
```

只有确需管道等 shell 语法且命令完全可信时才加 `--validate-shell`。计划只能修改 `update_plan` 同级工作根目录内的 schema；`plan_id` 不能含路径分隔符。更新、备份和验证失败恢复均为原子写，验证命令超时会终止其进程树。

---

## 8. 自定义抽取字段

### 5.1 使用交互式构建器

```bash
python scripts/schema_builder.py --output my_schema.json
```

按提示输入：
1. Schema 名称与描述
2. 字段名、字段类型、字段含义
3. 进一步解释 / 约束（guidelines）
4. 示例值
5. 是否继续添加字段
6. 是否立即对 WOS 文件运行抽取

生成后可直接运行：

```bash
python scripts/run_pipeline.py your_data.wos --config config/default.yaml
# 需要临时修改配置，让 term_extractor 指向 my_schema.json
```

### 5.2 手动编写 schema

schema 是标准 JSON，例如：

```json
{
  "name": "my_schema",
  "description": "自定义抽取",
  "version": "1.0",
  "prompt_hints": [
    "Only extract information explicitly stated or directly inferable from the title and abstract."
  ],
  "fields": [
    {
      "name": "sampleType",
      "type": "list[str]",
      "description": "Type of archive or sample material.",
      "guidelines": [
        "Use broad categories.",
        "Do not return specific minerals."
      ],
      "examples": ["lake sediments", "stalagmites"],
      "max_items": 5
    }
  ]
}
```

字段说明：

| 字段 | 必填 | 说明 |
|------|------|------|
| `name` | 是 | 字段名，会作为输出列名。 |
| `type` | 是 | `list[str]` 或 `str`。 |
| `description` | 是 | 字段含义，直接写入 LLM prompt。 |
| `guidelines` | 否 | 进一步解释 / 约束，可写多条。 |
| `examples` | 否 | 示例值，帮助 LLM 理解输出格式。 |
| `max_items` | 否 | 列表字段最大条目数。 |
| `multiLabel` | 否 | 多标签选择字段（decision 路径）：阶段 B 对概率排序按 N* 截断，而不是问模型「几个标签」。 |
| `modeN` | 否 | 多标签字段的众数标签数 N*，由 `label_scheme` 从 gold/历史标注统计后回填。 |

---

## 9. 使用自己的标注数据调优 schema

如果你有一批已标注的记录（CSV），可用 `scripts/tune_schema.py` 自动选择最佳提示词策略。

### 6.1 标注文件格式

CSV 至少需要包含：
- `title`：文章标题
- `DOI` 或可用于匹配 WOS 题录的字段
- 各抽取字段列，多值用英文分号 `;` 分隔

示例 `my_labels.csv`：

```csv
title,DOI,sampleType,indicator,sciQuestion
"Lake sediment records of climate","10.xxx/1","lake sediments","pollen/spores;grain size","paleoclimate reconstruction"
```

同时需要准备对应的 WOS 题录文件 `my_records.wos`。

### 6.2 运行调优

```bash
python scripts/tune_schema.py \
  --annotations my_labels.csv \
  --wos my_records.wos \
  --schema lit_scout_harvester/schemas/my_schema.json \
  --n 100 \
  --seed 42 \
  --output-dir output/tuning_my_schema
```

脚本会：
1. 按 DOI/title 匹配标注与 WOS 记录；
2. 随机抽取 100 条；
3. 运行 baseline / strict / fewshot / guided / cot_fewshot_guided 等变体；
4. 计算每个字段的 F1，选择 macro_f1 最高的 schema；
5. 写回 `--schema` 指定路径。

### 6.3 指定变体与历史对比

```bash
# 只运行 targeted 变体，并与上一轮报告对比
python scripts/tune_schema.py \
  --n 100 \
  --variants targeted \
  --compare-report output/tuning_my_schema/tuning_report.json
```

### 6.4 评估已有预测

```bash
python scripts/evaluate_schema.py \
  --gold my_labels.jsonl \
  --pred predictions.jsonl \
  --list-fields sampleType indicator sampleSource timeScale sciQuestion contribution
```

---

## 10. 复核队列

### 7.1 自动入队条件

Pipeline 在以下情况会把记录加入复核队列：
- 字段置信度低于阈值（`postprocess.min_confidence`）
- WOS 解析异常
- 模块执行报错

### 7.2 复核 CLI

```bash
# 列出待复核项
python scripts/review_cli.py list

# 查看某条记录详情
python scripts/review_cli.py show 1

# 人工复核
python scripts/review_cli.py review 1

# 统计
python scripts/review_cli.py stats
```

---

## 11. 更新外部数据

### 8.1 fastText 语种模型

```bash
python scripts/download_fasttext_model.py --verify --update-config config/default.yaml
```

### 8.2 GDP 缓存

```bash
python scripts/update_gdp.py --start-year 2000 --end-year 2024
```

### 8.3 机构-城市映射

```bash
python scripts/update_inst_city.py --from-json data/alias_mappings/institutions.json
```

### 8.4 离线地名库（gazetteer，两阶段地理编码）

地理编码模块（`modules/geocoder.py`）支持两阶段模式（`mode: two_stage`，C10
「抽取 ≠ 选择」）：阶段 1 用 gazetteer 别名词典 + 可选 LLM 在摘要/地址字段中
**抽取**地名实例，阶段 2 由 `external/gazetteer.py` 的 `lookup` **确定性映射**
到国家码（大小写/标点/重音不敏感）。输出每条记录三列：`place_raw`（原始地名
实例）、`country_mapped`（ISO3，未命中为空）、`mapping_method`
（`gazetteer_hit` / `llm_extracted` / `unmatched`）；未命中实例进「无法定位」
清单（`unmatched_report()`），零命中的记录挂 `geo_unlocated` flag——不静默丢弃。
**不要用「LLM 抽出的地名是否逐字出现在摘要中」当失败判据**（实测 83.1% 逐字
命中且这是下限：LLM 会泛化，如 Iberian Peninsula → Spain）。

配置项（模块 YAML 的 `modules.geocoder` 段）：

```yaml
geocoder:
  enabled: true
  mode: two_stage            # 缺省 legacy = 旧 Nominatim 坐标地理编码
  gazetteer_path: data/gazetteer/sample_gazetteer.json
  text_fields: [AB, C1]      # 阶段 1 扫描的 raw 字段
  use_llm: true              # 是否启用注入的 LLM 抽取器（默认开，未注入则跳过）
```

数据文件格式（JSON 或 CSV，按扩展名区分）：

```json
{
  "version": "2026-10-13",
  "places": [
    {"name": "Beijing", "country_code": "CHN", "country_name": "China",
     "type": "city", "aliases": ["北京", "Peking"]}
  ]
}
```

```csv
name,country_code,country_name,type,aliases
Beijing,CHN,China,city,北京;Peking
```

仓库内置样例库 `data/gazetteer/sample_gazetteer.json`（约 120 个常见国家/首都/
地区别名，含中英文），供测试与开箱即用；生产使用请换 GeoNames 全量导出
（约 1,200 万条含别名），同名别名先注册者优先。

使用 `scripts/dataset_pack.py` 生成或从可信来源取得的 OpenDataLab 包，可将
`gazetteer_path` 替换为 `gazetteer_package: /path/to/package`。加载前会核验
`MANIFEST.sha256`、`preflight.json`、实际文件哈希及 metafile/preflight 的许可证一致性；
许可未确认、路径越界或内容被修改都会中止加载。校验用于发现损坏和篡改，**不等于
发布者身份认证**，仍需自行信任下载来源并遵守数据许可证。

国家别名也可在 Python API 中复用同一个已验证包：

```python
from lit_scout_harvester.utils.country import CountryNormalizer
normalizer = CountryNormalizer(package_path="/path/to/package")
```

`data_path`/`alias_path` 与 `package_path` 互斥，避免静默混用来源；国家别名包仍会在
内置别名之后加载，同名外部别名按既有规则覆盖内置映射。

国别统计口径见 `config/caliber.json` 的 `counting` 段（默认主口径
**fractional**：按作者数加权，每国得 作者数/n；备选 `whole_count` 每国计 1；
`first_author` 仅作历史对照、显式开启才输出）。`network_builder` 产出
`network_country_weights.csv`（`country_frac` / `country_whole` 两列 + 主口径
`weight` 列）与 `network_country_weights_summary.json`（守恒校验：fractional
列之和 == 可定位记录数；无法定位的记录单列，不静默丢弃）。

---

## 12. 在正式数据集上使用建议

1. **先小批量测试**  
   使用 `--limit 10` 或 `--limit 50` 预览输出，确认 schema 对正式数据有效。

2. **注意 API 费用**  
   每条记录会调用一次 LLM（在缓存命中的情况下除外）。432 条约需 5–10 元（以 DeepSeek 当前价格估算）。

3. **启用缓存**  
   默认缓存已启用，相同单记录实际 prompt + 请求模型身份 + prompt_version 不会重复调用 API。Schema 内容、额外提示、输出语言、全文证据或 provider/model 变化会自动生成新缓存键，无需手工删除缓存库；`prompt_version` 仍可用于显式实验分组。启用 fallback 时，外层结果缓存自动停用，改由底层按实际 provider/model/endpoint 缓存，避免备用模型结果被归到主模型。

4. **观察复核队列**  
   正式数据跑完后，先 review 低置信度记录，再决定是否调整 schema 或 gold labels。

5. **批量调优**  
   如果正式数据有 200+ 条标注，建议：
   - 先用 `tune_schema.py` 在 100 条上挑选提示词策略；
   - 再用选定的 schema 跑全量；
   - 最后抽样人工复核并迭代。

---

## 13. 当前已知限制

| 限制 | 说明 | 规避/解决方式 |
|------|------|---------------|
| **asyncio 关闭警告** | Windows ProactorEventLoop 在多次 `asyncio.run` 结束后会报 `Event loop is closed`，不影响结果。 | 可忽略，或在 Linux/macOS 上运行。 |
| **fastText 语种检测** | `lid.176.ftz` 模型因网络原因未下载，当前 fallback 为 `langdetect`。 | 运行 `python scripts/download_fasttext_model.py --verify --update-config config/default.yaml`。 |
| **地理编码** | 默认启用本地 microservice（端口 8000）。若未启动，可配置 `use_llm_fallback: true`。 | 启动 `microservices/geodisambiguation/` 服务或关闭 geocoder。 |
| **sampleSource 准确性** | 地点层级偏好与 gold labels 存在差异，需人工复核边界案例。 | 继续迭代 guidelines / few-shot 示例。 |

---

## 14. 常用命令速查

```bash
# 安装与配置
pip install -r requirements.txt
# 创建 .env 文件

# 下载 fastText 模型
python scripts/download_fasttext_model.py --verify --update-config config/default.yaml

# 内置场景
python scripts/run_pipeline.py data.wos --config config/sample_rst.yaml

# 小批量预览
python scripts/run_pipeline.py data.wos --config config/sample_rst.yaml --limit 20

# 自定义 schema
python scripts/schema_builder.py --output my_schema.json

# 调优
python scripts/tune_schema.py --annotations labels.csv --wos data.wos --schema my_schema.json --n 100

# 复核
python scripts/review_cli.py list

# 测试
python -m pytest tests/unit -q
```

---

## 15. 两段式决策架构与多标签协议

「开放式标注」拆成两段：用生成式模型构造候选空间（阶段 A），用决策模型在
冻结的选项集内做选择（阶段 B）。中间用「选项集」这个离散接口隔开——选项集
是并集构造，召回率按构造就是 100%，不需要任何模型自评兜底。

### 15.1 两条路径的分工：decision vs extraction

| | decision 路径（两段式） | extraction 路径（term_extractor） |
|---|---|---|
| 任务类型 | 封闭域**选择**：标签体系可预先构造、冻结 | 开放式**抽取**：候选空间无法预先列举 |
| 典型字段 | 分类/标签字段（如研究问题类别、SDG 目标） | 地名、自由文本（如采样地点原文） |
| 输出 | 离散选项 + 概率排序 + `selection_method="decision"` | 开放术语列表（extraction 标记由 core 层统一挂列） |
| 入口模块 | `option_set_builder` + `decision_select` + `label_scheme` | `term_extractor` |

判断标准：**候选空间能不能在标注前列举冻结**。能 → decision；不能 → extraction。
抽取 ≠ 选择，两者不能用同一套评测（抽取看端到端一致率，选择看选项内准确率）。

### 15.2 用法

```python
import asyncio
from lit_scout_harvester.modules.option_set_builder import OptionSetBuilder
from lit_scout_harvester.modules.decision_select import DecisionSelectModule
from lit_scout_harvester.modules.label_scheme import LabelSchemeAnalyzer

# 阶段 A：生成式 LLM 遍历【全语料】，产出带版本的选项集并落盘。
# sample= 仅供单元测试，生产禁用（抽样会破坏召回率保证）；
# 不提供 Other/「以上皆非」选项。
builder = OptionSetBuilder(llm_client)   # llm_client 依赖注入
artifact = asyncio.run(builder.build(
    records, field="sciQuestion",
    out_path="output/option_set.sciQuestion.json"))
assert artifact["saturation"]["second_half_new_options"] == 0  # 饱和度达标才可冻结

# C7 配套：从 gold/历史标注统计众数 N*，三档建议 mode/degraded/unfit。
analyzer = LabelSchemeAnalyzer()          # 阈值默认 0.60 / 0.45，可传参覆盖
report = analyzer.analyze(gold_records, "sciQuestion")
print(report["mode_n"], report["mode_share"], report["tier"])  # 例如 2 0.662 mode
analyzer.fill_mode_n(schema, gold_records)  # 把 modeN 回填进 schema 字段

# 阶段 B：决策 LLM 一次调用求值单条记录的全部字段。
module = DecisionSelectModule(llm_client,
                              option_sets={"sciQuestion": artifact},
                              cache=cache)
config = {"mode_n": {"sciQuestion": report["mode_n"]}}
results = asyncio.run(module.process_batch(contexts, config))
row = results[0]
row["selection_method"]                 # "decision"，进输出表新增列
row["sciQuestion"]["value"]             # 按 N* 截断的选项列表
row["sciQuestion"]["probabilities"]     # 全选项概率分布（可审计）
```

选项集变更后必须 bump `version`、重跑饱和度分析，并**重算众数 N\***。

### 15.3 多标签协议：三要三不要

| 要 ✅ | 不要 ❌ |
|------|--------|
| **一次调用取全选项概率分布**：每条记录 1 次请求并行求值全部字段 | **不要问模型标签个数**：实测模型报的 N 与真相无相关（按模型 N 截断 F1 仅 0.647 vs 固定众数 0.765 vs 上界 0.813） |
| **固定 N\* 截断**：N\* 是语料标签数分布的众数，零模型调用 | **不要用 score 连续值**当档位：实测 score 返回 0.21–1.83 的连续数，不是离散概率 |
| **去掉「0 个标签」出口**：46% 的记录曾把 0 当逃跑出口，去掉后 F1 +0.152 | **不要置信度闸门**：答错时模型自评仍 0.727，校准差仅 0.173，无法区分对错 |

选项集外的模型回答默认忽略并计数（`unknown_options_ignored`），也可配置
`unknown_option_policy: "nearest"` 归并到最近选项（`unknown_options_mapped`）。

### 15.4 多标签字段的反例与正确做法

以下反例全部来自实测（JEV 标注流程定稿数据），逐条写明「做法 → 实测证据 →
结论」，防止下游换字段、换模型时重新踩坑：

| 做法 | 实测证据 | 结论 |
|------|----------|------|
| 用 score 类型让模型给标签打分 | 返回 0.21–1.83 的连续值，不是离散档位 | **不可用**：连续值当不了档位，也没有可比性 |
| 用 noul 类型「先问是不是某标签」前置提问 | 恒返回 ~0.28，AUC 0.498（≈随机抛硬币） | **不可用**：前置提问不产生任何区分度 |
| 问模型「这条记录有几个标签」并按模型报的 N 截断 | 模型报的 N 与真相无相关；按模型 N 截断 F1 仅 0.647（固定众数 N\* 0.765、上界 0.813） | **不要问 N**：标签个数必须由语料统计决定 |
| 堆砌少样本示例（few-shot） | 反而损害：准确率 71.2% → 63.7% | **不要示例堆砌**：示例引入的方差大于收益 |
| 用模型自评置信度当闸门 | 答错时自评仍 0.727，校准差仅 0.173，无法区分对错 | **不要置信度闸门**：置信度只能作排序参考，不能作通过/拒绝判据 |

正确做法三条（与 15.3 的「三要」对应，决策路径已内置）：

1. **一次调用取全分布**：每条记录 1 次请求并行求值全部字段，拿到全选项的
   概率排序，不要按字段拆多次调用；
2. **固定 N\* 截断**：多标签字段按标签数分布的众数 N\* 取概率前 N（`label_scheme`
   从 gold/历史标注统计后回填 `modeN`），零模型调用；
3. **去掉「0 个标签」出口**：实测 46% 的记录曾把 0 当逃跑出口，去掉后
   F1 +0.152——选择器只决定「选哪些」，不决定「选不选」。

---

## 16. 模型运营商设置页

两段式标注架构（见上一节）需要分别指定「标注模型」（阶段 A/B 生成式）与
「选项决策模型」（阶段 B 选择，要求 logprobs 概率输出）的运营商。
`scripts/settings_app.py` 是一个 Streamlit 设置页，集中维护运营商入口、
角色分配与 API key（key 只经环境变量名引用，永不写入仓库文件）。

> **架构定位一句话**：驱动本技能（脚本编排、工具调用）的是**宿主 Agent 的大
> 模型**（见 §17 零 key 模式）；本页配置的模型只服务于标注流水线**内部**的
> LLM 数据提取（term_extractor 等）与 System One 式决策选择（decision_select），
> 不影响技能的编排层。

启动（cwd = 技能根目录，需装有 streamlit 的 venv；`-m streamlit` 等价于 `streamlit`）：

```bash
# 技能自带 venv（若已安装 streamlit）
C:/Users/hongh/.agents/skills/langhuan-lit-scout-harvester/.venv/Scripts/python.exe \
  -m streamlit run scripts/settings_app.py

# 或套件内 APA 技能的 venv（Py3.14，已装 streamlit 1.59+）
D:/opt/dev/LangHuan/skills/archive-plate-assembler/.venv/Scripts/python.exe \
  -m streamlit run scripts/settings_app.py
```

页面三块：

1. **运营商入口**：增删改 `config/providers.json` 中的条目。预置 11 个运营商
   （DeepSeek / MiniMax / 阿里云百炼 / 腾讯混元 / JEV 原厂 / 上海超算云平台·LLM /
   上海超算·类JEV决策模型 / 自建服务器（SSH 隧道）/ 阿里云百炼·模型部署 /
   scnet.cn 超算·模型部署 / InternVL 本地视觉）；reserved 条目（腾讯混元、JEV 原厂）标灰并注
   「预留·不可访问」，只能禁用不可删除。上海超算两个入口为占位地址
   （`https://llm.shsc.cn/v1`），实际接入后填真实 base_url 与模型名。
2. **角色分配**：两个角色槽各选一个 **已启用** 入口。决策模型选中不支持
   logprobs 的入口会红字警告并禁止保存。角色选中结果可一键写入既有
   pipeline YAML 的 llm 段（标注 → 主段；决策 → `llm.models.decision`
   命名 profile，模块侧用 `model_profile: "decision"` 引用），未选则不改动文件。
3. **API key 管理**：每个运营商一个 password 框，「保存 key」以读-改-写方式
   追加/更新到中央 env 文件，其它行保留；密码框留空表示不改动。

保存统一执行 `INVALID_INPUT` 写前校验：enabled 条目的 base_url 必须是合法
http(s) URL；ssh_port 限 1–65535 整数，remote_port/local_port 可用 0 表示未配置；
stdio 禁止非零端口。校验失败不会创建或覆盖既有 providers.json，disabled 预置的
占位 URL 不影响保存。

### 16.1 两种接入新模式

除直连 OpenAI 兼容端点外，出厂预置还支持两种新模式（都可指派给标注与决策
两个角色，HTTP 层面均按 openai_compatible 驱动，type 区分仅供隧道生命周期
管理与 UI 分组）：

- **SSH 隧道访问自建服务器（`ssh_selfhost`，type = ssh_tunnel）**：本地
  `ssh -L` 端口转发到远端服务器上的 OpenAI 兼容端点。设置页为该类型展开
  SSH 字段编辑框（ssh_host / ssh_port / ssh_user / ssh_key_path /
  remote_host / remote_port / local_port），base_url 指向转发后的本地地址
  （占位 `http://127.0.0.1:8377/v1`，与 local_port 对应）。启用要求
  ssh_host + ssh_user + local_port 已填写（保存前校验）。隧道进程用
  `scripts/model_tunnel.py` 管理（纯标准库，不做真实连接测试）：

  ```bash
  python -B scripts/model_tunnel.py status            # 隧道是否在跑
  python -B scripts/model_tunnel.py start             # 拉起全部已启用 ssh_tunnel 条目
  python -B scripts/model_tunnel.py start --id ssh_selfhost
  python -B scripts/model_tunnel.py stop [--id ...]   # 终止并清理 pid 文件
  ```

  start 以 `ssh -N -o BatchMode=yes -o ExitOnForwardFailure=yes -L
  127.0.0.1:<local_port>:<remote_host>:<remote_port> <ssh_user>@<ssh_host> -p
  <ssh_port> [-i <ssh_key_path>]` 拉起进程（BatchMode 免密失败会立即退出，
  start 宽限期会捕获并提示日志尾部）；pid 写在 `<workdir>/tunnels/<id>.pid`、
  日志写在 `<workdir>/tunnels/<id>.log`，重复 start 幂等跳过。
- **模型部署服务（`aliyun_model_deploy` / `scnet_model_deploy`，type =
  model_deployment）**：专用部署端点，各自 base_url + API key。阿里云百炼
  模型部署（帮助文档：help.aliyun.com/zh/model-studio/model-deployment-quick-start）
  的 base_url 形如
  `https://<deployment-id>.<region>.aliyuncs.com/compatible-mode/v1`，按部署
  实例替换；scnet.cn 超算 model-deploy 的地址与 key 按平台分配填写。两个预置
  出厂均 enabled=False、supports_logprobs=True（可指派决策角色）。

`providers.json` 与中央 env 的关系：providers.json 只存 **环境变量名**
（如 `DEEPSEEK_API_KEY`）与元数据，不存 key 本体；key 值集中放在中央 env 文件，
自动探测顺序为 `~/.agents/skills/langhuan.env`（install_plugin.sh 的中央文件，
存在即优先）→ 技能根 `.env` → 页面侧栏指定的兜底路径。页面上的 key 状态灯
只查存在性，永不回显 key 值。不设 key 可改用宿主 Agent 驱动（见下一节）。

数据底座是纯标准库模块 `lit_scout_harvester/core/provider_registry.py`
（JSON 驱动，不依赖 pyyaml/streamlit），所有写操作均为可单测的纯函数。

---

## 17. 由宿主 Agent 模型驱动（零 API 成本）

如果你是在一个 Agent（Kimi / Codex / TRAE 等）里使用本工具，可以**不接任何 LLM
API key**：流水线把每个 LLM 请求写成工单，由当前 Agent 自己的模型读工单、写答案，
第二遍运行产出成品。入口是 `scripts/agent_run.py`（非交互，stdout 只输出 JSON 摘要）：

```bash
# 第 1 遍：收集工单
python -B scripts/agent_run.py --mode collect --input your_data.wos \
  --config config/default.yaml --language zh --limit 50 \
  --extract-schema my_schema.json --workdir .lit

# 查看待答工单（kind + 期望答案形状）
python -B scripts/agent_run.py --list-jobs --workdir .lit

# Agent 将答案写入 .lit/.lit_scout/llm/answers.jsonl（每行一个 JSON：
# {"job_id": "...", "response": {...}}），然后第 2 遍套用答案
python -B scripts/agent_run.py --mode apply --input your_data.wos \
  --config config/default.yaml --language zh --limit 50 \
  --extract-schema my_schema.json --workdir .lit
```

要点：两次运行参数必须完全一致（工单 ID 由请求内容哈希决定）；`llm.pending > 0`
表示还有未答工单，补齐后重跑 apply 即可；答案会进入正式缓存，重复运行结果一致；
CITATION.md 会把 LLM 来源标注为宿主模型。实现见
`lit_scout_harvester/core/llm_providers/agent_bridge.py`，完整参数表见 SKILL.md。

---

## 18. 在线数据源与额度治理

OpenAlex 在线抓取走 `parsers/openalex.py`（`skeleton.datasource: openalex`），纪律是
**先算预算再动手、已知 DOI 一律走免费单条端点、search 检索端点 10 credits/次默认禁用**
（`filter` 列表 1 credit/页，`per_page=200`）。抓取前用
`agentkit.quota.QuotaBudget(n).plan(需求量, per_page, credits_per_request)` 把
「需求量 → credits → 天数」算清（无密钥 1,000 credits/天、午夜 UTC 重置），算不平先申请
API key；运行中加 `--resume` 会把游标和已收 ID 持久化在 `<workdir>/quota_state/`，中断后
从断点续抓且不重复请求已收记录。抓取层（`agentkit.fetch`）按响应头
`X-RateLimit-Remaining` 低阈值主动停、429 退避 ≥900 秒、403 退避 600 秒，并显式跟随
跨域重定向；**不伪造 UA、不并发、不代理绕过**。参考文献核对用
`scripts/verify_references.py --input refs.ris --output-dir out/`，逐条走免费单条端点
核对 DOI 可解析性与标题/作者/期刊一致性（宽松匹配），输出清单 CSV、汇总 JSON，并把核对
汇总写入 `out/CITATION.md`。设置 `AGENTKIT_OPENALEX_MAILTO=你的邮箱` 可进入礼貌池。

### 18.1 Sciverse 科研证据层（OpenDataLab 体系，可选增强）

Sciverse（5.46 亿文献/专利元数据、3071 万解析全文）是第二在线数据源，**fail-soft：
未配置 key / 限频 / 不可达时全部功能自动停用，pipeline 行为与未接入时一致**。

- **题录补全**（默认关）：`config/caliber.json` 设 `sciverse.enabled: true` 后，
  WOS/CNKI 解析后的记录在 pipeline 入口经 Sciverse 元数据**补缺**（默认字段
  `AB`/`DI`，CNKI 题录缺摘要的场景收益最大）；**只补缺、不覆盖**，题名匹配需
  归一化相等防误补，补不到保持原样。统计写入运行日志（`enriched/candidates`）。
- **新数据源**：`skeleton.datasource: sciverse`，job 文件 JSON 两种形态：
  `{"mode": "doi_list", "dois": [...]}`（已知 DOI 取题录）或
  `{"mode": "search", "query": "...", "filters": [...], "max_records": N,
  "page_size": N}`（结构化检索发现）；命中映射为 WOS 字段码，pipeline 无感。
  `datasource: auto_detect` 对上述 job 文件自动识别。
- **同论文全文证据增强 term_extractor**（默认关）：配置
  `modules.term_extractor.sciverse_semantic.enabled: true` 后，以当前题名/摘要做
  agentic-search，只有 DOI 或归一化题名一致的 chunks 才进入抽取 prompt，杜绝相邻
  论文证据串扰；默认再经 read_content 扩展命中位置前后文，失败时保留原 chunk。
  `top_k` / `max_chunks` / `max_context_chars` 控制请求与 prompt 成本，增强文本参与
  LLM 缓存键；未配置 key、限频或无同论文命中时自动使用原题名/摘要抽取。
- 凭据：`SCIVERSE_API_KEY`（中央 langhuan.env，经 `agentkit.credentials` 接缝）。
  客户端 `agentkit.sciverse.SciverseClient` 六端点（meta-search / agentic-search /
  meta-catalog / meta-paper-relations / content / resource），`read_content` 与
  资源读取带 7 天磁盘缓存；429/5xx 返回 None 不抛穿。429 默认最多补试一次，
  仅在 `Retry-After ≤ 5 秒` 时等待；更长窗口直接降级并冷却，未给响应头时冷却
  60 秒。可用 `SciverseClient(max_429_retries=0)` 关闭补试，或用
  `max_retry_wait` 调整本地等待上限（不会提前于服务端窗口重试）。
- `scripts/doctor.py` 的 platforms 组可体检可达性与 key 有效性。

### 18.2 本地 PDF 全文摄取（MinerU，可选增强）

`modules.term_extractor.local_pdf.enabled: true` 后，term_extractor 可将本地 PDF 的
MinerU Markdown 加入抽取 prompt。记录用 `PDF` 字段给出库内相对路径；未提供时按
DOI（其次 UT）清洗后的 `{safe_id}.pdf` 在 `root` 查找，例如 DOI `10.1000/example`
对应 `10.1000_example.pdf`。绝对路径只允许位于 root 内，`..` 越界、非 PDF、缺失
文件与解析失败均跳过增强，不影响原题名/摘要抽取。

`mode` 支持 auto/flash/token/local；Markdown 以路径、文件大小、mtime 和 mode 生成
缓存键，重复运行不重复解析，文件变化自动失效。`max_context_chars` 默认 12000，
`state_dir` 可持久化 MinerU 配额账本。本地 PDF 与 Sciverse 语义证据可叠加，二者
都进入 LLM 缓存键，任一增强层失败不会撤销另一层。

### 18.3 Sciverse 可访问全文分页摄取（可选增强）

`modules.term_extractor.sciverse_fulltext.enabled: true` 后，先按 DOI（其次精确题名）
定位同一论文，仅当元数据明确返回 `is_content_accessible: true` 时才按 doc_id 调用
read_content，无需再经 MinerU 解析。`page_chars` / `max_pages` / `max_context_chars`
分别限制单页、页数和注入总量，默认 4096 / 3 / 12000；分页只在 next_offset 严格
前进时继续，后续页失败保留已读取文本，首页失败则不添加全文证据。

全文、语义 chunks 和本地 PDF 可独立启用并叠加，均进入 LLM 缓存键；无 key、无访问
权限、身份不匹配或网络失败都回落原抽取路径。read_content 各页沿用 7 天磁盘缓存。

---

## 19. 人工标注复核页

当需要人工产出 gold 标准集（校验 AI 抽取可靠性、或给 `evaluate_schema.py` 提供
`--gold`）时，用 `scripts/manual_label.py` 生成一个**单文件 HTML 标注页**
（内联 CSS/JS、零外部 CDN、离线双击可用）：

```bash
python scripts/manual_label.py \
    --records output/extracted.jsonl \        # JSONL 或 CSV，自动识别 title/AB/abstract 等列名变体
    --schema lit_scout_harvester/schemas/sample_rst.json \
    --option-set output/option_set/sampleType.json \  # 可传多份，每份对应一个字段
    --pred output/extracted.jsonl \           # 可选：AI 预测，进入 AI 核对模式
    --output label_page.html --limit 100      # --limit 抽样前 N 条
```

控件按字段类型自适应：字段命中 option_set 走**单选/多选选择题**（multiLabel 字段
限选 modeN 或 max_items，带计数器）；布尔/判断语义字段走**判断题**；开放
`list[str]` 字段走**多值标签输入**（回车逐条添加）；其余标量走单行文本。
guidelines 渲染为折叠提示，examples 是可点击填入的 Chips。

页面操作：左侧记录列表带状态点（未标/部分完成/完成）与 n/total 进度；标注态按
内容哈希存 localStorage，**刷新自动续标**；「导出 gold JSONL」下载
`gold.jsonl`（record_id + 各字段值，list 字段一律数组，未标字段空数组并提示
未完成条数）；「导出进度备份」可把标注态交给他人或跨机续标。传 `--pred` 时为
**AI 核对模式**：控件预填 AI 预测，人工改后与 AI 不同的字段亮「与 AI 不同」角标。

验证闭环（gold 集跑四列评估报告）：

```bash
python scripts/evaluate_schema.py --gold gold.jsonl --pred <AI输出.jsonl> \
    --fields a,b,c --list-fields a,b,c
```

`majority_baseline` = 全猜多数类的基准，`model_accuracy` = 模型实际得分，
`net_gain` = 两者之差（百分点），`verdict` = 逐字段建议
（`use_model` 用模型 / `weak` 勉强 / `use_rules` 退回规则 / `manual` 人工）——
一句话：**net_gain 为正且过阈值的字段才交给模型，否则按 verdict 降级**。

---

**祝使用顺利！** 如在正式数据集上遇到 schema 效果不理想的情况，可回到 `scripts/tune_schema.py` 继续迭代。
