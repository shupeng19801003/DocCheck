# 第一阶段补丁清单（Cursor 直接执行）

> **基线测试结果**：定位 10/10 全绿（201s 完成），SR 审查 23/4/6（事实注入有效），但抽取层 5 处具体问题需修。
> **目标 PDF**：`D:\项目资料\能源实验室\项目文档审核\2-工控项目总任务书-网填申报书.pdf`
> **回归命令**：
> ```bash
> cd D:/VScode/cursor/DocCheck/server
> python -m unittest tests.test_target_pdf_locations -v
> python scripts/smoke_full_e2e_real.py "D:/项目资料/能源实验室/项目文档审核/2-工控项目总任务书-网填申报书.pdf"
> ```
> 每个补丁都列了**改动位置、改法、验收**三项；**P-1 ~ P-5 必须全部完成**，P-6 / P-7 为清理项可延后。

---

## P-1：默认开启统一 LLM 抽取

**问题**：默认 `enable_extract_llm_enrich=False`，导致 `persons.topic_leaders / backbone / general_participants` 为空、`topics=[]`、`funds.project` 严重不全。

**改动位置**：[server/app/config.py:78](../server/app/config.py:78)

**改法**：
```python
# 旧
enable_extract_llm_enrich: bool = False

# 新（同时建议改名为更准确的 enable_unified_llm_extraction，但兼容旧 env 名以免破坏部署）
enable_extract_llm_enrich: bool = True
```

文档同步：[server/README.md](../server/README.md) 把"启用方法 `FORMAL_REVIEW_ENABLE_EXTRACT_LLM_ENRICH=1`"改为"关闭方法 `FORMAL_REVIEW_ENABLE_EXTRACT_LLM_ENRICH=0`"。

**验收**：
- 不带任何环境变量跑 `smoke_full_e2e_real.py`，输出 JSON 中 `extracted_application_profile.persons.topic_leaders` 长度 ≥ 3。
- `extracted_application_profile.extraction_methods` 包含 `"llm_focus_enrich_v1"`。

---

## P-2：`funds.by_topic` 数据脏（金额下限 + topic_id 归一）

**问题**：
1. [funds_table.py:15-18](../server/app/extract/funds_table.py:15) 的 `_TOPIC_ROW` 把"课题 1.1"等章节序号误抽成 `(topic_id, total=1.1 万元)`。
2. 中文 `topic_id="一"` 与阿拉伯 `topic_id="1"` 同时入库，未归一导致同一课题分裂成两行。

**实测脏数据示例**（本次基线 PDF）：
```jsonc
{"topic_id":"一","total":1.1}, {"topic_id":"二","total":2.1}, ...   // 全是误抽
{"topic_id":"5","total":5.1,"name":"电力、冶金..."}                // 同一课题
{"topic_id":"1","name":"工控系统..."}                                // 同一课题，分裂
```

**改动位置**：[server/app/extract/funds_table.py](../server/app/extract/funds_table.py)

**改法**（在 `enrich_funds_from_pdf_tables` 内）：

1. **加金额下限**：项目级单笔 ≥ 50 万元，分课题单笔 ≥ 10 万元（小于该值的视为章节序号噪声）：
   ```python
   _MIN_TOPIC_FUND_WAN = 10.0
   _MIN_PROJECT_FUND_WAN = 50.0
   ```
   在 `parse_wan_amount` 返回非 None 时再校验：
   ```python
   amt = parse_wan_amount(m.group(2))
   if amt is None or amt < _MIN_TOPIC_FUND_WAN:
       continue
   ```
   项目级三个 `if proj.total/central_fiscal/self_raised is None` 分支同样加 `< _MIN_PROJECT_FUND_WAN` 跳过。

2. **`topic_id` 入字典前必须归一**（已在 numeric.py 实现 `normalize_topic_id`，但当前回退到 `str(tid_raw).strip()` 时未归一）：
   ```python
   tid = normalize_topic_id(tid_raw)
   if not tid or not tid.isdigit():   # 仅接受归一后的阿拉伯数字
       continue
   ```

3. **与 LLM 增量合并时 topic_id 也归一**：[llm_enrich_profile.py:281-284](../server/app/extract/llm_enrich_profile.py:281)、[llm_enrich_profile.py:226-229](../server/app/extract/llm_enrich_profile.py:226) 两处 `sk = str(tid).strip()` 改为：
   ```python
   from app.extract.numeric import normalize_topic_id
   sk = normalize_topic_id(tid)
   if not sk:
       continue
   ```

**验收**：基线 PDF 的 `funds.by_topic` 满足：
- 长度 == `len(topics)`（5 条），不出现"一/二/三"分裂行；
- 每条 `total >= 10.0` 或 `total is None`；
- `topic_id` 全是 `"1"` ~ `"5"` 字符串。

---

## P-3：`funds.project` 三档全填（按板块裁剪扫描）

**问题**：金标 §5.2 要求 `total=6560 / central_fiscal=3000 / self_raised=3560`，本次仅抽到 `self_raised=3560`，另两档为 null。

**根因**：[funds_table.py:21-42](../server/app/extract/funds_table.py:21) `collect_pdf_table_text` 不接收 `section_page_index`，扫全 257 页时表格项目预算汇总表的关键行被淹没。

**改动位置**：[server/app/extract/funds_table.py](../server/app/extract/funds_table.py) + [server/app/extract/orchestrator.py](../server/app/extract/orchestrator.py)

**改法**：

1. `collect_pdf_table_text` 增加 `pages_0based: list[int] | None = None` 参数，非空时只扫这些页：
   ```python
   def collect_pdf_table_text(
       pdf_bytes: bytes,
       *,
       pages_0based: list[int] | None = None,
       max_pages: int | None = None,
   ) -> str:
       ...
       with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
           if pages_0based is not None:
               page_idx_iter = [i for i in pages_0based if 0 <= i < len(pdf.pages)]
           else:
               lim = len(pdf.pages) if max_pages is None else min(max_pages, len(pdf.pages))
               page_idx_iter = range(lim)
           for i in page_idx_iter:
               ...
   ```

2. `enrich_funds_from_pdf_tables` 增加 `section_page_index: dict | None = None` 参数；优先扫 `project_basic_info` + outline 中含"经费"/"预算"的 section：
   ```python
   def enrich_funds_from_pdf_tables(
       profile: ExtractedApplicationProfile,
       pdf_bytes: bytes,
       *,
       section_page_index: dict | None = None,
   ) -> None:
       hint_pages = _funds_hint_pages_0based(section_page_index)
       extra = collect_pdf_table_text(pdf_bytes, pages_0based=hint_pages)
       if not extra.strip():
           extra = collect_pdf_table_text(pdf_bytes)   # 兜底
       ...
   ```
   `_funds_hint_pages_0based` 实现：从 `section_page_index.blocks` 取 `key in {"project_basic_info"}` 的 page_range，扩展前后 ±2 页，去重排序。

3. `orchestrator.run_application_profile_extraction` 把 `_section_page_index` 实际传给 `enrich_funds_from_pdf_tables`：
   ```python
   if pdf_bytes:
       enrich_funds_from_pdf_tables(
           profile, pdf_bytes,
           section_page_index=_section_page_index if isinstance(_section_page_index, dict) else None,
       )
   ```

**验收**：基线 PDF 的 `funds.project.total` 与 `central_fiscal` 都不为 null，且 `total ≈ 6560`、`central_fiscal ≈ 3000`（±50 容忍）。

---

## P-4：`application_project_type` 枚举约束

**问题**：LLM 返回 `"网络空间安全"`（领域），应是 `"应用示范"`（重大示范类）。

**改动位置**：[server/app/extract/llm_extractor.py:57-70](../server/app/extract/llm_extractor.py:57)

**改法**：把 system prompt 中 `application_project_type` 行改为强枚举：

```python
sy = (
    "你是科研项目管理助手，只能从给定申报书节选抽取信息；无法判断的字段填 null；禁止编造。\n"
    "输出一个 JSON 对象（键均为英文字母），字段说明：\n"
    "- application_project_type: 严格从下列枚举中选一个字符串，无法判断时为 null：\n"
    '  ["重大共性关键技术","应用示范","重大基础前沿","国际科技合作","青年科学家项目","创新人才类"]\n'
    "  判断口径：「重大示范类项目」「应用示范」「示范应用」→ \"应用示范\"；\n"
    "  「关键技术研究」「共性关键技术」→ \"重大共性关键技术\"；\n"
    "  「基础前沿」「前沿探索」→ \"重大基础前沿\"。\n"
    "- lead_organization: string|null\n"
    "- participating_units: string[]\n"
    ...（其余字段保持原描述）
```

服务端额外保险：在 `apply_llm_increment_to_extracted` 中做白名单校验——如果 LLM 返回值不在枚举内，丢弃（保留原 heuristic 抽取）：

[llm_enrich_profile.py:171-177](../server/app/extract/llm_enrich_profile.py:171) `_merge_optional(proj, inc, ("application_project_type", "lead_organization"))` 之前插入：

```python
_ALLOWED_TYPES = {
    "重大共性关键技术", "应用示范", "重大基础前沿",
    "国际科技合作", "青年科学家项目", "创新人才类",
}
apt = inc.get("application_project_type")
if apt is not None and str(apt).strip() not in _ALLOWED_TYPES:
    inc = dict(inc)
    inc["application_project_type"] = None
```

**验收**：基线 PDF 输出 `extracted_application_profile.project.application_project_type == "应用示范"`。

---

## P-5：`age` 服务端重算 + `region` 必填

**问题**：
- LLM 直接返回 `age=59`（应是 61，按 ref_date=2024-12-31 算 1963-04-06 出生）；
- `region=null`（应是 `"内地"`）。

**改动位置**：
- [server/app/extract/numeric.py](../server/app/extract/numeric.py)（新增工具）
- [server/app/extract/llm_enrich_profile.py](../server/app/extract/llm_enrich_profile.py) `_person_from_partial`
- [server/app/extract/llm_extractor.py](../server/app/extract/llm_extractor.py) system prompt

**改法**：

1. **numeric.py 新增**：
   ```python
   from datetime import date as _date

   _DEFAULT_AGE_REF = _date(2024, 12, 31)  # PRD §10 / 第一阶段金标基准日

   def calc_age_from_birth(birth: str | None, ref: _date | None = None) -> int | None:
       if not birth:
           return None
       iso = parse_iso_date_fragment(birth) or birth
       try:
           y, m, d = [int(x) for x in iso.split("-")[:3]]
           bd = _date(y, m, d)
       except (ValueError, IndexError):
           return None
       r = ref or _DEFAULT_AGE_REF
       a = r.year - bd.year - ((r.month, r.day) < (bd.month, bd.day))
       return max(0, a)
   ```

2. **`_person_from_partial` 改写 age 字段**：
   [llm_enrich_profile.py:83-98](../server/app/extract/llm_enrich_profile.py:83)
   ```python
   from app.extract.numeric import calc_age_from_birth, parse_iso_date_fragment

   def _person_from_partial(d: dict[str, Any]) -> dict[str, Any]:
       bd = d.get("birth_date") or d.get("birth_ym")
       bd_iso = parse_iso_date_fragment(bd) if bd else None
       # 服务端按基准日重算，覆盖 LLM 返回值
       age = calc_age_from_birth(bd_iso) if bd_iso else _int_maybe(d.get("age"))
       region = d.get("region")
       if region is None and d.get("is_foreigner") is False:
           region = "内地"   # 默认补：非外籍且未指明地区时按内地处理
       return {
           "name": d.get("name"),
           "organization": d.get("organization"),
           "age": age,
           "birth_date": bd_iso or bd,
           "is_foreigner": d.get("is_foreigner"),
           "region": region,
           ...
       }
   ```

3. **LLM prompt 强化 region 字段**：[llm_extractor.py](../server/app/extract/llm_extractor.py) system prompt 中 person 字段说明改为：
   ```
   - project_leader: {name, organization, age(整数|null，可省略，服务端会按 birth_date 重算),
                      birth_date(YYYY-MM-DD 或原文|null),
                      is_foreigner(布尔|null),
                      region(字符串，必须从 ["内地","港澳","台湾","外籍"] 选一个|null)}
   ```

**验收**：基线 PDF 的 `persons.project_leader`：
- `birth_date == "1963-04-06"`
- `age == 61`（±1）
- `region == "内地"`
- `is_foreigner == false`

---

## P-6（清理）：删除冗余文件

**前置**：P-1 ~ P-5 全部测试通过后再做。

**操作**：
1. [server/app/extract/focus_topics_funds.py](../server/app/extract/focus_topics_funds.py)：迁 `merge_topics_funds_into_extracted_dict` 的有用正则到 `orchestrator._topics_heuristic`，删除原文件。
2. [server/app/extract/llm_enrich_profile.py](../server/app/extract/llm_enrich_profile.py)：保留 `apply_llm_increment_to_extracted` 与 `_merge_person_*` 工具迁到 `orchestrator.py` 内或新建 `extract/merge.py`，删除 `enrich_extracted_profile_llm_once`（thin proxy）；改 [job_pipeline.py:20-23](../server/app/job_pipeline.py:20) import 路径。
3. `grep` 确认无残留：`grep -rn "focus_topics_funds\|enrich_extracted_profile_llm_once" server/`。

**验收**：`python -m unittest discover -s tests -v` 全绿。

---

## P-7（可选）：测试金标 fixture 锁定

新增 `server/tests/test_target_pdf_extraction.py`，金标 `server/tests/fixtures/golden/target_pdf_profile.json` 内容按本清单 P-1~P-5 的"验收"段落构造；测试结构参考已存在的 `test_target_pdf_locations.py`（同样 `setUpClass` 读 PDF、`setUp` skip 缺文件、断言每个字段）。

**验收**：
```bash
python -m unittest tests.test_target_pdf_extraction -v
```
全绿。

---

## 一次回归脚本（建议加到 CI）

```bash
cd D:/VScode/cursor/DocCheck/server
# 1. 单元测试
python -m unittest discover -s tests -v
# 2. 真实 LLM 端到端（需 SILICONFLOW_API_KEY）
python scripts/smoke_full_e2e_real.py \
  "D:/项目资料/能源实验室/项目文档审核/2-工控项目总任务书-网填申报书.pdf"
# 3. 手工核对输出
python -c "
import json; d=json.load(open(r'D:/VScode/cursor/DocCheck/docs/_test_output/e2e_2-工控项目总任务书-网填申报书.json',encoding='utf-8'))
ext=d['extracted_application_profile']
print('type     :', ext['project']['application_project_type'])
print('leader   :', ext['persons']['project_leader'])
print('topics   :', len(ext['topics']))
print('funds_p  :', ext['funds']['project'])
print('funds_t  :', len(ext['funds']['by_topic']))
"
```

期望输出：
```
type     : 应用示范
leader   : {'name': '褚健', 'age': 61, 'region': '内地', 'birth_date': '1963-04-06', 'is_foreigner': False, ...}
topics   : 5
funds_p  : {'total': 6560.0, 'central_fiscal': 3000.0, 'self_raised': 3560.0, ...}
funds_t  : 5
```
