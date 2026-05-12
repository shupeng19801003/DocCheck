"""SR-014 项目/课题负责人审查（程序化，0 LLM）。

规则口径（与规则包 ``review_standard`` / ``specific_requirements`` 对齐）：
1. 项目设 1 名负责人 → ``persons.project_leader.name`` 非空
2. 每个课题设 1 名负责人 → 所有 ``topics[].leader_name`` 均非空（缺失 → 疑似有问题）
3. 项目负责人可担任其中 1 个课题的负责人 → ``project_leader.name`` 在
   ``topics[].leader_name`` 出现次数 ≤ 1（0 次或 1 次均通过；2 次及以上 → 不通过）。

注意：表 6 把项目负责人那一行归到 ``general_participants`` 桶（防止覆盖课题维度），
所以课题负责人列表必须从 ``ext.topics[].leader_name`` 取数，而不是 ``persons.topic_leaders``。
"""

from __future__ import annotations

from typing import Any, Literal


def build_sr014_programmatic_review(
    extracted_application_profile: dict[str, Any] | None,
) -> dict[str, Any]:
    """生成 SR-014 程序化审查块（可挂到 ``rule_code == SR-014`` 的条目 ``programmatic_sr014``）。"""
    profile = extracted_application_profile or {}
    persons = profile.get("persons") if isinstance(profile.get("persons"), dict) else {}
    topics = profile.get("topics") if isinstance(profile.get("topics"), list) else []

    pl = persons.get("project_leader") if isinstance(persons.get("project_leader"), dict) else None
    pl_name = (pl.get("name") if isinstance(pl, dict) else None)
    pl_name = pl_name.strip() if isinstance(pl_name, str) else None

    topic_rows: list[dict[str, Any]] = []
    for t in topics:
        if not isinstance(t, dict):
            continue
        leader = t.get("leader_name")
        leader = leader.strip() if isinstance(leader, str) else None
        topic_rows.append(
            {
                "topic_id": t.get("topic_id"),
                "name": t.get("name"),
                "leader_name": leader if leader else None,
            }
        )
    topic_count = len(topic_rows)
    missing_topic_leaders = [r for r in topic_rows if not r["leader_name"]]
    pl_topic_hits = (
        [r for r in topic_rows if pl_name and r["leader_name"] == pl_name]
        if pl_name
        else []
    )

    check_standard = (
        "①项目设 1 名负责人；②每个课题均设 1 名负责人；③项目负责人可兼任其中 1 个课题负责人。"
    )

    # --- 子项 1: 项目负责人 ---
    if pl_name:
        s1_rr: Literal["通过", "不通过", "疑似有问题"] = "通过"
        s1_why = f"已识别项目负责人：{pl_name}。"
    else:
        s1_rr = "疑似有问题"
        s1_why = "未抽取到项目负责人姓名（persons.project_leader.name 为空）。"

    # --- 子项 2: 每个课题均有负责人 ---
    if topic_count == 0:
        s2_rr: Literal["通过", "不通过", "疑似有问题"] = "疑似有问题"
        s2_why = "未抽取到任何课题（topics 为空）。"
    elif missing_topic_leaders:
        miss_ids = ", ".join(
            str(r["topic_id"] or r["name"] or f"#{i+1}")
            for i, r in enumerate(topic_rows)
            if not r["leader_name"]
        )
        s2_rr = "疑似有问题"
        s2_why = f"以下课题未抽取到负责人姓名：{miss_ids}（按口径归为疑似）。"
    else:
        s2_rr = "通过"
        s2_why = f"全部 {topic_count} 个课题均已抽取到负责人姓名。"

    # --- 子项 3: 项目负责人兼任课题数 ≤ 1 ---
    if not pl_name:
        s3_rr: Literal["通过", "不通过", "疑似有问题"] = "疑似有问题"
        s3_why = "项目负责人姓名缺失，无法核验是否兼任课题。"
    elif len(pl_topic_hits) <= 1:
        if pl_topic_hits:
            tid = pl_topic_hits[0]["topic_id"] or pl_topic_hits[0]["name"]
            s3_why = f"项目负责人 {pl_name} 兼任 1 个课题（{tid}），符合「最多兼任 1 个」。"
        else:
            s3_why = f"项目负责人 {pl_name} 未兼任任何课题，符合规则。"
        s3_rr = "通过"
    else:
        ids = ", ".join(
            str(r["topic_id"] or r["name"]) for r in pl_topic_hits
        )
        s3_rr = "不通过"
        s3_why = (
            f"项目负责人 {pl_name} 同时担任了 {len(pl_topic_hits)} 个课题负责人（{ids}），"
            "超过「最多兼任 1 个」。"
        )

    parts = [s1_rr, s2_rr, s3_rr]
    if "不通过" in parts:
        overall: Literal["通过", "不通过", "疑似有问题", "未检"] = "不通过"
    elif "疑似有问题" in parts:
        overall = "疑似有问题"
    else:
        overall = "通过"

    return {
        "schema_version": "1.0.0",
        "check_standard": check_standard,
        "project_leader_name": pl_name,
        "topic_count": topic_count,
        "topic_leaders": topic_rows,
        "project_leader_topic_concurrency": len(pl_topic_hits),
        "overall_check_id": "CHK-SR014-OVERALL",
        "overall_review_result": overall,
        "notes": (
            "课题负责人列表来自 ext.topics[].leader_name，而非 persons.topic_leaders；"
            "后者不含项目负责人，会少算。"
        ),
        "checks": [
            {
                "check_id": "CHK-SR014-PROJECT_LEADER_SINGLE",
                "title": "项目设 1 名负责人",
                "review_result": s1_rr,
                "rationale": s1_why,
            },
            {
                "check_id": "CHK-SR014-TOPIC_LEADERS_PRESENT",
                "title": "每个课题均设 1 名负责人",
                "review_result": s2_rr,
                "rationale": s2_why,
                "missing_count": len(missing_topic_leaders),
            },
            {
                "check_id": "CHK-SR014-PL_TOPIC_OVERLAP",
                "title": "项目负责人最多兼任 1 个课题负责人",
                "review_result": s3_rr,
                "rationale": s3_why,
                "concurrency": len(pl_topic_hits),
            },
        ],
    }


def attach_sr014_programmatic_to_items(
    merged_items: list[dict[str, Any]],
    programmatic: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    """将 SR-014 程序化块写入对应 item 顶层（conclusion/rationale/evidence/review_method/sub_checks）。"""
    from app.programmatic_common import attach_programmatic_to_items_by_code

    return attach_programmatic_to_items_by_code(merged_items, "SR-014", programmatic)
