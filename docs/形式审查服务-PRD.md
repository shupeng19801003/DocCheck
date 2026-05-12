# 国家重点研发计划项目申报——形式审查后端服务 PRD（v1.2.2）

> 迭代范围：后端服务 + LLM（OpenAI 兼容）+ PDF 申报材料；不立业务库留存。  
> **规则来源（并读）**  
> 1）**政策/口径基线**：`形式审查要点【2026】.xlsx`（条件要求与工作方案文本，偏「官方表述」）。  
> 2）**操作与管理基线**：`2026 年项目形式审查规则及管理表.xlsx`（含 **SR 规则编号**、审查标准拆分、**审查记录表**表头、**要点汇总**统计口径——偏「落地执行」）。  
> 申报模板参考：`国家重点研发计划 任务申报书.pdf`（语义章节用于定位，非随附交付文件）。

---

## 修订记录

| 版本 | 日期 | 说明 |
|------|------|------|
| v1.0 | 初稿 | 异步任务、TTL、提纲、`formal-review-rules-2026.json` 由「形式审查要点」导出。 |
| v1.1 | 2026-05 | **对齐《形式审查规则及管理表》**：SR 编号体系、三工作表职责、汇总统计；补充 **内容类**审查项（SR-025～027）与处置分层说明。 |
| v1.1.1 | 2026-05 | **交付**：`formal-review-rules-SR-2026.json`、`review-rules-ui-list.json`（SR 对齐）；更新附录 C。 |
| v1.2.2 | 2026-05 | **统一响应 JSON**：凡抽取与审查产生的可展示数据**全部**放入 `GET` 完成态正文，供业务界面直接绑定展示（§9.3）。 |
| v1.2.1 | 2026-05 | **申报书固定板块页码定位**：项目基本信息、研究内容、团队、进度、协议、承诺书、配套证明、推荐函等，以 JSON 返回（§8.2）。 |

---

## 1 背景与目标

### 1.1 痛点

申报材料页数长、正文与附件混排，人工对照「形式审查」与单位内「管理表」两条线时，易出现**漏项、口径不一致、统计口径难复盘**。需要后端提供：**逐条可溯源结论** + **提纲定位** + **与 SR 规则编号一致**的输出，便于与人工作业（记录表、汇总表）对齐。

### 1.2 产品目标（MVP）

1. **按条输出审查结论**：对每条**启用**的规则产出 `通过` / `不通过` / `疑似有问题`。
2. **规则编号对齐管理表**：默认以 **`SR-xxx`**（与管理表「审查规则清单」一致）作为对外规则主键；若请求中携带历史 `FR2026-*` 规则集，服务应能**映射或并列返回**（实现阶段定义兼容策略，见 §7.4）。
3. **申报书各板块页码定位（必选清单）**：按 §8.2 **固定分类**输出每部分在 PDF 中的**页码范围**，随 `document_outline` / `section_page_index` **JSON 返回**，支撑审查员与系统「按块跳转」（与 `proposal-section-catalog.json` 对齐）。
4. **可按「管理汇总」视角产出统计**：响应中可选携带 **按审查类别的规则计数、关键/一般项分布**（对齐管理表中「审查要点汇总」的统计维度，见 §10.3）。
5. **全局一套** OpenAI 兼容模型配置；**任务结果**内存 TTL **30 分钟**内可重复 `GET`。
6. **申报书关键信息抽取**：从 PDF 中抽取项目类型、牵头/参与单位、各级人员（含单位、年龄、是否外籍）、课题设置、项目与各课题经费分列等（见 §5.2），供审查与对账共用。
7. **配套经费承诺书对账**：从承诺书中抽取分课题配套并与申报书核对、汇总（见 §5.3）。
8. **同一响应供界面消费**：审查结论、结构化抽取、八块页码、提纲、配套对账、统计与元数据，**均须在一次 `GET` 的 `completed` JSON 中返回**，见 §9.3，**禁止**仅服务端内部持有而前端不可得。

---

## 2 规则来源分层：「条件要点」与「规则管理表」

| 层级 | 文件 | 用途 |
|------|------|------|
| L1 政策口径 | `形式审查要点【2026】.xlsx` | 指南「形式审查条件要求」与「工作方案核对」原文；用于**对齐国家政策表述**、生成/校验长文本规则。 |
| L2 操作规则 | `2026 年项目形式审查规则及管理表.xlsx` | **SR-001～SR-033** 拆条、**审查标准 / 具体要求 / 处置方案 / 审查要点**；用于**系统默认规则包、界面列表、与人工作业表对齐**。 |

**产品原则（实现约束）**：

- **对外主显示与统计**：以 **L2 管理表的 SR 编号**为准（与内部培训、纸质《审查记录表》一致）。
- **文本歧义或政策更新**：以 **L1** 为准修订 L2 条目文本；版本变更同时升位 `ruleset_version`。
- **占位日期**：管理表内 `xxxx年xx月xx日` 等占位（如注册截止、推荐函上传截止）**不得写死**在代码；须由 **规则参数** `ruleset_parameters` 或发布配置文件注入（与 L1/L2 正式印发日期一致）。

---

## 3 `2026 年项目形式审查规则及管理表.xlsx` 结构（需求固化）

工作簿含 **3 个工作表**，后端与 PRD 的需求分工如下。

### 3.1 工作表「审查规则清单」→ **机器审查规则主数据**

列语义（与实现侧 JSON 字段建议对照）：

| Excel 列 | JSON 字段建议 | 说明 |
|----------|----------------|------|
| 规则编号 | `rule_code`（主键，如 `SR-001`） | 全表唯一，跨系统引用。 |
| 审查类别 | `category` | 如：申报单位、申报人、课题设置、推荐申报、申报材料、项目内容、经费配套、承担年限。 |
| 审查事项 | `review_type` | 细分类，如「主体资格审查」「材料完整性审查」。 |
| 审查标准 | `review_standard` | 该条审查维度的标准陈述（偏概括）。 |
| 具体要求 | `specific_requirements` | 分项编号条款（1. 2. 3.），供规则引擎与 Prompt 直接引用。 |
| 处置方案 | `excel_disposition` | 典型取值为 **`形式审查不通过`** 或 **`补充/修改相关材料`**（实现侧映射到 severity，见 §10）。 |
| 审查要点 | `review_focus` | 给人看的操作提示（「核心审查项」「逐项核对」等）；可进入 `operator_hint` 字段供前端展示。 |
| 审查结果 | （通常离线填写） | **系统不留存业务结果时可为空**；若将来接人工回填，可作为扩展。 |

**规则条数（v1.1 基线）**：**33 条**（SR-001～SR-033）。其中相较「仅有形式要点 Excel」拆细之处包括：指南编制/公务人员 **PI 与骨干分列**（SR-007/008）、限项 **负责人与骨干分列**（SR-009/010）、诚信 **负责人与参与人员分列**（SR-011/012）、**新增「项目内容」类 3 条**（SR-025～027：指南符合性、创新性、可行性）。

### 3.2 工作表「审查记录表」→ **线下/人工流程对齐（可选导出）**

表头字段：**项目名称、申报单位、项目负责人、联系电话、审查日期、审查人员、通过规则数、未通过规则数、需补充材料数、审查结论、备注**。

**对本后端的需求**（非必选 MVP）：

- 在一次 `GET` 完成后，可 **衍生**一份与上表兼容的 **统计摘要**（不需持久化）：如 `通过/不通过/需补充材料` 的条数，写入响应 `summary.record_table_compat`（见 §10.3），便于调用方导出 Excel 或填报单位内部台账。

> 说明：本服务默认 **不落库**；「记录表」整行填报仍可由业务系统在前端保存。后端只保证 **计数与结论结构** 可对齐。

### 3.3 工作表「审查要点汇总」→ **仪表盘 / 报表维度**

按 **审查类别** 汇总：

- **规则数量**；
- **核心审查项（形式审查不通过）**条数；
- **一般审查项（需补充）**条数；
- **关键注意事项**（叙述性清单）。

后端应在 `summary.by_category[]` 中给出**可机读**的同类统计（条数可由当前启用规则子集实时计算，**不必**与 Excel 手填数强行一致，但**分类边界**须与上表一致）。

---

## 4 范围与非目标

### 4.1 范围内

| 序号 | 能力 |
|-----|-----|
| F1 | 接收 **PDF**，同一文件内可含正文与附件版面 |
| F2 | 接收 **审查规则 JSON**（与界面勾选一致）；**默认规则包**与 **SR-001～SR-033** 对齐 |
| F3 | 接收 **可选提示词** + **可选规则参数**（日期阈值、替换占位符） |
| F4 | **A+B**：可抽取/核对项程序化处理；复杂条款与「项目内容」类走 LLM，并显式给出 `confidence_level` |
| F5 | **异步任务**：`POST` 受理 → `GET` 查询 |
| F6 | 返回 **结构化审查报告 JSON**（附录 A） |
| F7 | 返回 **`document_outline` + `section_page_index`**：对申报书 **§8.2 必选板块** 逐块给出 PDF **页码范围**（JSON，见附录 B） |
| F8 | 返回 **汇总统计**（附录 A `summary`：含可选 `by_category`、可选 `record_table_compat`） |
| F9 | **申报书关键信息抽取**（§5.2）：项目类型、牵头/参与单位、负责人/课题负责人/骨干/一般参与人员（**单位、年龄、是否外籍**）、课题设置、项目与各课题经费 |
| F10 | **配套经费承诺书**（§5.3）：抽取**分课题配套**；与申报书各课题配套**逐条核对**；**分课题加总**与**项目配套总额**核对 |

**说明**：**F7** 中的 `section_page_index` 为面向界面与审查流程的**固化板块清单**（§8.2）；`document_outline.sections[]` 可保留更细粒度的语义节点（与 `proposal-section-catalog.json` 一致），二者可同时返回。

### 4.2 范围外（本阶段不做）

| 序号 | 非目标 |
|-----|-------|
| N1 | 业务数据库持久化申报材料与审查书原件；工单流转 |
| N2 | 商用级 OCR + 版式还原（扫描件可先大量 `疑似有问题` + `meta.limitations`） |
| N3 | 与国科管在线对账「限项」实时核验（可在 rationale 中提示人工对表） |
| N4 | **代替专家评审**：SR-025～027 属「内容」向度，自动结论仅供形式审查辅助，必须可被配置关闭或降级为「仅提示」 |

---

## 5 申报书关键信息抽取与配套经费核对（结构化数据层）

### 5.1 目标

在 SR 逐条形式审查执行前或与之并行，基于**整包 PDF**（正文 + 附件混排），将申报材料中的**可机读基本信息**抽取为结构化对象，作为：

- 规则判定（尤其 SR-001～014、SR-018～024、SR-028～030）的共同事实基础；  
- 界面「一页看清项目骨架」的数据源；  
- **配套经费**数值交叉核对（§5.3）的输入。

抽取不完整或不可靠时，须在 `extraction_status` 与字段级 `confidence` 上显式标识，**禁止静默填空**。

### 5.2 申报书侧必须抽取的字段（`extracted_application_profile`）

以下信息须从**项目申报书**（及申报书中内嵌的预算/人员表等）抽取，统一进入响应中的 **`extracted_application_profile`**（详见附录 A 草案）。

**组织与项目身份**

| 字段 | 说明 |
|------|------|
| **申报项目类型** | 与指南/专项下达的类型或方向一致的可枚举值；无法可靠分类时标 `unknown` 并降置信度。 |
| **牵头申报单位** | 规范全称字符串。 |
| **参与单位列表** | 多个独立法人单位名称列表（可含牵头与课题承担单位等，实现时须定义「是否与牵头去重」规则并在元数据中说明）。 |

**人员（每条人员记录均须包含：`所在单位`、`年龄`、`人员类别标识`）**

| 角色 | 抽取要求 |
|------|----------|
| **项目负责人** | 所在单位；年龄（或出生年月换算周岁，**全任务统一一种口径**）；**是否外籍**。港澳台人员建议单独标注 `region`（`内地` / `港澳` / `台湾` / `外籍`），并与 SR-006 材料口径一致。 |
| **课题负责人** | **按课题**列出：课题标识（名称或编号）、所在单位、年龄、是否外籍（及港澳台标注）。 |
| **项目骨干** | 人员名单；每人所在单位、年龄、是否外籍（及港澳台标注）。 |
| **一般参与人员** | 人员名单；每人所在单位、年龄、是否外籍（及港澳台标注）。 |

**课题设置**

| 字段 | 说明 |
|------|------|
| **课题设置** | 课题列表（与 SR-013、SR-014 对应）：课题数量、课题名称/编号、负责人归属等结构中可抽取项。 |

**经费（项目级与各课题级）**

| 字段 | 说明 |
|------|------|
| **项目** | **总经费**、**中央财政经费（国拨）**、**自筹经费**（及与表格脚注「其他来源」的映射关系须在 `funds_note` 说明）。金额单位统一（建议**万元**），保留小数规则由实现约定。 |
| **各课题** | 每一课题：**课题总经费**、**国拨**、**自筹**；若申报书未分列而仅能读到合计，允许 `null` 但必须 `confidence: low` 并触发相关 SR 的 **疑似有问题** 路径。 |

> **配套经费（项目/课题在申报书中的列示）**：凡在申请书预算表或说明中单独列示的 **「配套经费」**（或明确计入自筹中的配套子项），须与 §5.3 承诺书金额可对账；若仅能说「自筹总额」而无法拆出配套，须在 `extracted_application_profile.funds.ambiguities` 说明。

### 5.3 配套经费：从「配套经费承诺书」抽取并交叉核对

在识别到 **《配套经费承诺书》**（或等价标题、签章页）的前提下，须完成三类校验（结论进入 **`matching_funds_consistency`**，见附录 A；并可反哺 SR-028～030 / 材料完整性相关条目）：

1. **分课题承诺额抽取**  
   从承诺书中抽取**承诺落实到各课题的配套经费**（课题粒度与申请书课题列表对齐；无法对齐时列出 `unmatched_topic`）。

2. **与申报书逐课题比对**  
   对每个课题 **K**：比较 `承诺书.K.配套` 与 **`extracted_application_profile` 中申请书所载课题 K 的配套经费**（或已映射的自筹子项）。  
   - 一致（在容差与单位换算内） → 记录 `match`；  
   - 不一致 → **必须输出差异**（差额、页码/引用），结论倾向 **不通过** 或 **疑似有问题**（视证据完整度）。

3. **项目级汇总比对**  
   将承诺书中 **各课题配套经费** 做**算术加总**，与申报书中 **项目级配套经费总额**（或已约定的「项目自筹中配套合计」同一口径）比较。  
   - 加总与项目总额不一致 → **汇总不一致**项，结论同上。

**边界**

- 若承诺书与申请书对「配套」的统计口径（含税、币种、分期到位、后补助等）**无法建立一一映射**，整体标 `疑似有问题`，并在 `rationale` 中写清**无法对账原因**。  
- 扫描件无数值文本层时，本块整体 `confidence: low`，并写入 `meta.limitations`。

### 5.4 与审查流水线、`GET` 响应的关系

- 抽取与 SR 规则审查可为**流水线**：但 **`GET` 返回 `status=completed` 时**，响应须**同时包含** `items[]`（审查结果）与 **`extracted_application_profile`**（允许 `partial`）；**`matching_funds_consistency`** 在无承诺书或未触发核对时可为 `null` 或 `skipped_reason`。  
- **与 §9.3 对齐**：上述对象及 **`section_page_index`、`document_outline`、`summary`** 等凡可展示内容，**须全部在同一 `completed` 响应 JSON 中给出**，不得另藏私有通道。  
- 抽取结果应带 **`source_page` / `section_id` 引用**（与 `document_outline` 一致），便于人工跳转复核。

---

## 6 术语

| 名词 | 说明 |
|------|------|
| ruleset | 单次任务使用的规则集合（含 `ruleset_id`、`ruleset_version`、`items[]`） |
| `rule_code` / SR | 管理表编号 **SR-xxx**，跨系统一致引用 |
| 「疑似有问题」 | 自动判定可信度不足，需人工复核；**不等于**「补充材料」处置本身 |
| outline | 对 PDF 语义章节的页级定位，服务快速导航 |
| 核心审查项 | 对应 Excel 中处置列为 **形式审查不通过** 的规则（汇总表中「不通过」计数来源） |
| 一般审查项 | 对应处置列为 **补充/修改相关材料** 的规则（汇总表中「需补充」计数来源） |
| `extracted_application_profile` | 单次任务内从申报书抽取的结构化「项目骨架」（§5.2），随 `GET` 返回。 |
| `matching_funds_consistency` | 配套经费承诺书与申请书的分课题比对及加总校验结果（§5.3）。 |

---

## 7 审查规则 JSON 与仓库交付物（更新说明）

### 7.1 界面规则列表 `review-rules-ui-list.json`

- **已完成对齐全 SR**：由 `_tools/extract_sr_mgmt_rules.py` 自「审查规则清单」生成。
- 每条包含 `rule_id`（=`SR-xxx`）、`sort_order`、`enabled_default`、`category`、**`review_type`（审查事项）**、`display_title`/`display_subtitle`、`severity`（`hard_fail` / `supplement`）、`excel_disposition`、`review_focus`、`operator_note`。

### 7.2 机器规则 **`formal-review-rules-SR-2026.json`（默认包）**

- **来源**：`2026 年项目形式审查规则及管理表.xlsx` → 工作表「审查规则清单」。  
- **条数**：**SR-001～SR-033**。字段含 `rule_code`、`review_standard`、`specific_requirements`、`excel_disposition`、`severity`、`review_focus`、`source.row` 等。  
- **重生成**：`python _tools/extract_sr_mgmt_rules.py`（依赖管理表路径与本地环境一致）。

### 7.3 政策对照（可选）`formal-review-rules-2026.json`

- **来源**：`形式审查要点【2026】.xlsx`（**FR2026-*** 条目，偏政策原文结构）。  
- **关系**：已标注 **`superseded_by`: `formal-review-rules-SR-2026.json`**，用于与 L1 要点表交叉核对，**默认服务实现以 SR 包为准**。  
- **重生成**：`python _tools/extract_rules_from_xlsx.py`。

### 7.4 兼容策略（建议）

| 请求携带规则集 | 服务行为 |
|-----------------|----------|
| 仅 `items[].rule_code`（SR） | 正常路径。 |
| 仅旧版 `FR2026-*` | 服务端映射到 SR（维护映射表）或返回 `422` 提示升级规则包。 |
| 同时携带 | 以 SR 为准去重。 |

---

## 8 申报书大纲与章节定位（核心体验）

### 8.1 目标与词表

- **目标**：在整包 PDF 中标定**业务关心的固定板块**所在页面，与审查条目证据、抽取结果共用同一套 **`section_id`**，支撑**按块跳转**与材料核对。  
- **词表维护**：`docs/proposal-section-catalog.json`（增量扩展 `section_id`、别名与关键词）。

- **SR-018～024（材料类）** 应优先把证据锚定到 **`JOINT_APPLICATION_AGREEMENT`**、**`INTEL_COMMITMENT_LETTERS`**、**`MATCHING_*`**、**`FUNDS_TOTAL_AND_MATCHING`** 等 `section_id`。  
- **配套经费承诺书**须可定位到 **`MATCHING_FUNDS_COMMITMENT`**（含于下述「配套证明」板块或单独成段），以支撑 §5.3 的 `commitment_source_pages`。

### 8.2 **必选板块**与 `section_page_index`（JSON 契约）

`GET` 响应 **`completed`** 时，除 `document_outline.sections[]`（可选的细粒度语义节点）外，**必须**返回顶层 **`section_page_index`**，对下列 **8 类固定板块**逐一给出定位结果（缺失、多段、跨页均须如实反映）：

| 稳定键名 `key` | 中文名称（界面） | 默认绑定 `catalog_section_id` | 说明 |
|----------------|------------------|--------------------------------|------|
| `project_basic_info` | 项目基本信息 | `COVER_AND_META` | 封面、基本情况表、项目与单位元信息等 |
| `project_research_content` | 项目研究内容 | `RESEARCH_CONTENT_ROUTES` | 研究内容、技术路线等（若与「目标指标」同册连续可合并为一个 `page_range`，须在 `notes` 说明） |
| `research_team` | 研究团队 | `TASK_DIVISION_TEAM` | 研究团队、任务分工、主要人员等 |
| `progress_schedule` | 进度安排 | `SCHEDULE_AND_PROGRESS` | 计划进度、里程碑、年度/阶段安排等 |
| `cooperation_agreement` | 合作协议 | `JOINT_APPLICATION_AGREEMENT` | 联合申报协议、单位间任务与资金约定等 |
| `commitment_letters` | 承诺书 | `INTEL_COMMITMENT_LETTERS` | 诚信与作风学风等承诺书（各单位/负责人签章页） |
| `matching_support_proof` | 配套证明 | `MATCHING_SUPPORT_PROOF` | **广义**配套证明材料：**含**配套经费承诺书、配套资金来源说明、银行或法人主体出具的落实证明等（允许多段 `spans`） |
| `recommendation_letter` | 推荐函 | `RECOMM_LETTER` | 主管部门/推荐单位推荐函；日常口语「**推荐信**」与本项**同义映射** |

**字段要求（每块一条记录，放在 `section_page_index.blocks[]`）**：

| 字段 | 说明 |
|------|------|
| `key` | 上表稳定键名 |
| `label_zh` | 与上表中文名一致或可本地化 |
| `catalog_section_id` | 与词表一致，便于溯源 |
| `page_range` | 主范围 `{ "start": int, "end": int }`（PDF 页码，1 起算；与全卷页码基准 `pdf_page_base` 若不为 1 须在响应 `meta` 声明） |
| `spans` | 可选；**非连续版面**时列出多段 `{ "start", "end" }` |
| `matched_title_text` | 文档内识别到的标题/附件名近似 |
| `confidence` | `high` / `medium` / `low` |
| `status` | `located` / `not_found` / `ambiguous`（无法区分多块时） |
| `notes` | 无法定位原因、合并/拆分范围说明 |

> **硬约束**：上述 8 个 `key` **每条任务响应中均应出现**；若未找到对应版面，`status` 置 `not_found` 或 `ambiguous`，**禁止省略键**。

### 8.3 与 `document_outline` 的关系

- **`section_page_index`**：产品级 **必选八块**，固定键，便于前端渲染「导航条」。  
- **`document_outline.sections[]`**：可包含更细子节（如单独经费表、附件清单），与词表 **全表**一致；二者 **`catalog_section_id` 可重复引用**，但页码以**实际解析**为准，若不一致须在 `meta.warnings` 列出。

---

## 9 HTTP API（拟定草案）

### 9.1 `POST /v1/formal-review/jobs`

- **multipart/form-data**  
  - `document`：PDF  
  - `rules`：JSON（**推荐**含 `rule_code` SR-xxx）  
  - `prompt`：可选  
  - `ruleset_parameters`：可选 JSON 字符串，如 `{ "registration_deadline": "2024-09-30", "recommend_upload_deadline": "2025-11-18T16:00:00+08:00" }` **用于替换规则文本中占位日期**

### 9.2 `GET /v1/formal-review/jobs/{job_id}`

- `completed` 时返回 **附录 A**（含 `items[]`、`section_page_index`、`document_outline`、`extracted_application_profile`、`matching_funds_consistency`、`summary` 等）；**TTL 1800 s** 幂等。  
- **完整键清单与界面约束**见 **§9.3**。

### 9.3 业务界面可读：**单一 JSON** 承载全部可展示信息

**刚性原则**：凡本服务从 PDF / 规则引擎 / 大模型**产生**、且业务界面**可能需要展示**的数据（含抽取、核对、定位、审查结论与统计），**必须**出现在 **`GET` 响应体**中——**同一** `completed` 负载内、**顶层或约定子对象**下可寻址；**禁止**仅存于 Worker 内存、日志或不透明侧信道，致使前端无法绑定仪表盘/明细页。

**`status === "completed"` 时，响应 JSON 建议固定包含下列顶层键**（子字段见附录 A / B；若某项不适用本轮任务，值用 **`null`、空数组或带 `skipped_reason` 的对象**占位，**禁止省略键名**以免前端判空困难）：

| 顶层键 | 界面用途简述 |
|--------|----------------|
| `job_id` | 任务编号 |
| `status` | `completed` |
| `schema_version` | 本响应 JSON 约定版本 |
| `ruleset_id` / `ruleset_version` | 本次生效规则集 |
| `items` | SR 逐条审查结论与理由、证据 |
| `summary` | 通过/不通过/疑似汇总及按类统计、记录表兼容计数（§10.3） |
| `section_page_index` | 必选八块页码导航（§8.2） |
| `document_outline` | 扩展提纲与细粒度章节（附录 B.2） |
| `extracted_application_profile` | 项目类型、单位、人员、课题、经费等结构化抽取（§5.2） |
| `matching_funds_consistency` | 配套承诺书与申请书对账（§5.3） |
| `model` | 本次调用 LLM 的标识 |
| `meta` | `page_count`、`document_filename`、`limitations`、`warnings`、耗时等 |

**`queued` / `running`**：可只返回 `job_id`、`status`、可选 `progress`；**不得要求前端再调用其它接口**才能拿到上述业务数据——**进入 `completed` 后一次性给齐**。

**与前端协作**：字段命名采用 **camelCase 或 snake_case 二选一并全稿统一**（实现时在 OpenAPI 中锁死）；金额单位、日龄/周岁口径在 `meta` 或 `extracted_application_profile.funds.unit` 声明。

---

## 10 结构化输出约定

### 10.1 审查条目结论

`通过` | `不通过` | `疑似有问题`。

**与处置方案列的关系**（实现提示）：

| `excel_disposition`（管理表） | 自动审查宜倾向 |
|-------------------------------|----------------|
| 形式审查不通过 | 证据充分且违反硬条件 → `不通过`；证据不足 → `疑似有问题` |
| 补充/修改相关材料 | 缺件/签章问题可判 `不通过` 或 `疑似有问题`（依证据充分度）；勿机械等同 |

### 10.2 项目内容类（SR-025～027）

- 命名为「相关性 / 创新性 / 可行性」，**主观性强**。  
- **默认策略**：输出 `疑似有问题` 为主，并在 `rationale` 明确「建议人工结合指南终裁」；允许通过规则包关闭这三条或仅生成 hints。

### 10.3 汇总字段 `summary`（对齐「审查要点汇总」）

建议在 `completed` 响应中增加（字段名可落 JSON Schema）：

```json
"summary": {
  "counts": { "通过": 0, "不通过": 0, "疑似有问题": 0 },
  "by_category": [
    {
      "category": "申报单位",
      "enabled_rule_count": 3,
      "hard_fail_rule_count": 3,
      "supplement_rule_count": 0,
      "result_counts": { "通过": 0, "不通过": 0, "疑似有问题": 0 }
    }
  ],
  "record_table_compat": {
    "passed_rule_count": 0,
    "failed_rule_count": 0,
    "supplement_material_rule_count": 0,
    "overall_note": "不与人工结论强制一致，仅统计本次自动审查启用规则"
  }
}
```

> `hard_fail_rule_count` / `supplement_rule_count` 来自**当前启用规则子集**中 `excel_disposition` 分类计数（对齐汇总表「核心/一般」维度）。

---

## 11 全局 LLM 配置

（同 v1.0，略）

| 变量 | 必填 |
|------|------|
| `FORMAL_REVIEW_LLM_BASE_URL` | ✅ |
| `FORMAL_REVIEW_LLM_API_KEY` | ✅ |
| `FORMAL_REVIEW_LLM_MODEL` | ✅ |
| `FORMAL_REVIEW_JOB_TTL_SECONDS` | 可选，默认 `1800` |

---

## 12 非功能指标

（同 v1.0：无业务留存、单实例 MVP、禁止日志打印整份 PDF）

---

## 13 风险与前置假设

1. 扫描件导致定位与签章识别失败 → `疑似有问题` + `meta.limitations`。  
2. **SR-009/010 限项** 无法对接国科管 → 必须高亮人工对表。  
3. **SR-025～027** 易与「形式审查」边界混淆 → 产品上必须有 **开关/标签**，默认弱结论。  
4. 管理表与要点表未来文本漂移 → 需 **ruleset_version** 与变更登记。  
5. **申报书表格结构不统一**（不同年度模板微差）→ 抽取字段缺失时依赖 **`疑似有问题`** 与 `extraction_status: partial`。  
6. **配套经费口径**（含税、后补助、是否计入自筹）与承诺书表述不一致 → 对账前须在 `funds_note` / `ambiguities` 显式记录口径假设。

---

## 14 MVP 里程碑（建议）

| 迭代 | 内容 |
|------|------|
| M1 | PDF 文本抽取 + `document_outline` + **`extracted_application_profile` 初版**（表格/LLM）+ SR 规则包加载 |
| M2 | **`matching_funds_consistency`**（承诺书定位+分课题+汇总）+ LLM 审查 `items[]` + `summary.by_category` |
| M3 | 规则参数化（日期占位）+ FR→SR 映射表 |
| M4 | 内容类三条（SR-025～027）的可配置降级策略 |

---

## 附录 A：审查报告 JSON（关键字段增量）

### A.1 审查条目 `items[]`

在 v1.0 草案基础上，每条 `items[]` 增加：

| 字段 | 说明 |
|------|------|
| `rule_code` | `SR-029` 等，**主键** |
| `excel_disposition` | 来自管理表原文或映射 |
| `review_focus` | 对应「审查要点」列，供 UI 展示 |
| `severity` | `hard_fail` 或 `supplement`（派生自处置列） |

`document_outline`、`section_page_index` 与 `items[].evidence[].section_id` / `evidence.page` **保留**；证据宜**尽量引用** `section_page_index.blocks[].key` 或 `catalog_section_id` 以便前端联动跳转。

### A.2 申报书抽取 `extracted_application_profile`（§5.2）

响应顶层增加（与 `items` 并列）：

| 字段 | 类型 | 说明 |
|------|------|------|
| `schema_version` | string | 如 `1.0.0` |
| `extraction_status` | string | `complete` / `partial` / `failed` |
| `project` | object | `申报项目类型`、`牵头申报单位`、`participating_units[]` |
| `persons` | object | 分角色数组：`project_leader`、`topic_leaders[]`（含 `topic_id`/名称）、`backbone[]`、`general_participants[]` |
| `person_record` | object | 每条人员建议含：`name`（若可抽取）、`organization`、`age` 或 `birth_ym`、`is_foreigner`、`region`（内地/港澳/台湾，作可选）、`confidence` |
| `topics` | array | 课题设置：课题标识、与负责人关联等 |
| `funds` | object | `project`: 总经费/国拨/自筹；`by_topic[]`: 各课题总经费/国拨/自筹；`currency`/`unit`；`ambiguities[]` |

（以上为逻辑schema，实现可微调字段名，但**语义不得缺失**。）

### A.3 配套经费核对 `matching_funds_consistency`（§5.3）

| 字段 | 说明 |
|------|------|
| `status` | `ok` / `mismatch` / `skipped` / `inconclusive` |
| `commitment_source_pages` | 承诺书定位页码 |
| `per_topic[]` | 每课题：`topic_id`、`from_commitment`、`from_application`、`delta`、`verdict` |
| `rollup` | `sum_commitment_topics`、`project_level_from_application`、`delta`、`verdict` |
| `notes` | 口径说明、容差、无法映射原因 |

### A.4 `GET /v1/formal-review/jobs/{job_id}` — **`completed` 统一响应模型（业务界面）**

须符合 **§9.3**：**所有**可展示抽取与审查结果**集中在同一 JSON** 中返回。**禁止**将 `extracted_application_profile`、`matching_funds_consistency`、`section_page_index` 等单独拆到第二个未文档化的接口（扩展 API 除外）。

**顶层骨架示例**（字段可增量，但§9.3 所列键**不得缺**）：

```json
{
  "schema_version": "1.0.0",
  "job_id": "…",
  "status": "completed",
  "ruleset_id": "…",
  "ruleset_version": "…",
  "items": [],
  "summary": {},
  "section_page_index": { "schema_version": "1.0.0", "blocks": [] },
  "document_outline": { "schema_version": "1.0.0", "sections": [] },
  "extracted_application_profile": {},
  "matching_funds_consistency": {},
  "model": {},
  "meta": {}
}
```

> **实现注意**：布尔与计数勿用字符串；未知用 `null`；列表无内容用 `[]`；对象无子段仍保留父键以便 UI 组件稳定挂载。

---

## 附录 B：`section_page_index` 与 `document_outline`

### B.1 必选八块 `section_page_index`（与 §8.2 一致）

示例结构（字段名实现可微调，**8 个 `key` 不可删**）：

```json
{
  "schema_version": "1.0.0",
  "blocks": [
    {
      "key": "project_basic_info",
      "label_zh": "项目基本信息",
      "catalog_section_id": "COVER_AND_META",
      "page_range": { "start": 1, "end": 3 },
      "spans": null,
      "matched_title_text": "项目基本情况表",
      "confidence": "high",
      "status": "located",
      "notes": null
    }
  ]
}
```

### B.2 扩展提纲 `document_outline.sections[]`

仍支持更细子节（含经费、附件清单等），字段约定保持：**`section_id`**、`matched_title_text`、`page_range`、`confidence`；与 **B.1** 可并存。

---

## 附录 C：仓库材料索引

| 文件 | 说明 |
|------|------|
| `server/README.md` | **Python FastAPI** 服务启动说明（`server/`） |
| `docs/形式审查服务-实现方案.md` | **技术实现方案**（架构、模块、选型、分期） |
| `docs/形式审查服务-PRD.md` | 本 PRD（v1.2.2） |
| `形式审查要点【2026】.xlsx` | L1 政策口径（用户资料目录） |
| `2026 年项目形式审查规则及管理表.xlsx` | L2 操作规则（SR / 三工作表） |
| **`docs/formal-review-rules-SR-2026.json`** | **默认**机器规则包（**SR-001～SR-033**） |
| **`docs/review-rules-ui-list.json`** | 界面规则列表（**已对齐 SR**） |
| `docs/formal-review-rules-2026.json` | L1 要点表导出（FR），保留对照；见 `superseded_by` |
| `docs/proposal-section-catalog.json` | 申报书语义章节大纲词表 |
| `_tools/extract_sr_mgmt_rules.py` | 自管理表导出 SR JSON / UI 列表 |
| `_tools/extract_rules_from_xlsx.py` | 自「形式审查要点」导出 FR JSON（对照用） |

---

## 附录 D：管理表「审查要点汇总」—类别与条数（基线）

> 实现侧 **按启用规则实时计算**；下表为管理表中的 **静态规划**口径。

| 审查类别 | 规则数量 | 核心审查项（不通过） | 一般审查项（需补充） |
|----------|---------|----------------------|----------------------|
| 申报单位 | 3 | 3 | 0 |
| 申报人 | 9 | 5 | 4 |
| 课题设置 | 2 | 2 | 0 |
| 推荐申报 | 3 | 1 | 2 |
| 申报材料 | 7 | 1 | 6 |
| 项目内容 | 3 | 3 | 0 |
| 经费配套 | 3 | 0 | 3 |
| 承担年限 | 3 | 0 | 2 |

> 注：若汇总表「核心/一般」计数与「审查规则清单」逐条 `excel_disposition` 不完全一致，**以实现侧按 SR 清单聚合的结果为准**。

---

文档结束 · SR 默认规则包与 UI 列表已在仓库生成；实现阶段以 `formal-review-rules-SR-2026.json` 为 API 默认 `rules` 载荷参考。
