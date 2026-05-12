"""研究团队人员表抽取（工作计划 F-4）：纯表行断言，不强依赖 PDF。"""

from __future__ import annotations

import unittest

from app.extract.models import PersonRecord
from app.extract.persons_table import (
    classify_role_bucket,
    dedupe_persons_by_identity,
    parse_team_person_table,
)


class TestRoleBucket(unittest.TestCase):
    def test_topic_leader_phrases(self) -> None:
        self.assertEqual(classify_role_bucket("课题负责人"), "topic_leader")
        self.assertEqual(classify_role_bucket("课题1负责人"), "topic_leader")

    def test_backbone(self) -> None:
        self.assertEqual(classify_role_bucket("项目骨干"), "backbone")
        self.assertEqual(classify_role_bucket("课题骨干"), "backbone")

    def test_project_leader_is_skipped(self) -> None:
        # 项目负责人由「项目基本信息表」表达，不重复挂在 general_participants
        self.assertEqual(classify_role_bucket("项目负责人"), "skip")

    def test_general_fallback(self) -> None:
        self.assertEqual(classify_role_bucket(""), "general")


class TestParseTeamPersonTable(unittest.TestCase):
    def test_mini_table_buckets_and_invested_months(self) -> None:
        rows = [
            [
                "序号",
                "姓名",
                "出生日期",
                "证件类型",
                "证件号码",
                "专业技术职称",
                "职务",
                "最高学位",
                "投入工时（人月）",
                "在项目中的角色",
                "所属任务（课题）",
                "工作单位",
            ],
            [
                "1",
                "张三",
                "1980年01月15日",
                "身份证",
                "110105198001151234",
                "高级工程师",
                "主任",
                "硕士",
                "6",
                "课题负责人",
                "课题1",
                "某大学",
            ],
            [
                "2",
                "李四",
                "1990年2月20日",
                "身份证",
                "310101199002201516",
                "工程师",
                None,
                "学士",
                "3",
                "项目骨干",
                "课题2",
                "某公司",
            ],
            [
                "3",
                "王五",
                "1992年3月01日",
                "身份证",
                "320582199203011579",
                "助理",
                None,
                "学士",
                "2",
                "其他研究人员",
                "课题1",
                "某院所",
            ],
        ]
        tl, bb, gp, _, pl6 = parse_team_person_table(rows, source_page=83)

        self.assertEqual(len(tl), 1, [p.name for p in tl])
        self.assertEqual(tl[0].name, "张三")
        self.assertEqual(tl[0].role_in_topic, "课题负责人")
        self.assertEqual(bb[0].name, "李四")
        self.assertEqual(bb[0].serial_number, 2)
        self.assertEqual(bb[0].total_invested_months, 3)
        self.assertEqual(tl[0].serial_number, 1)
        self.assertEqual(tl[0].total_invested_months, 6)
        self.assertGreaterEqual(len(gp), 1)
        self.assertEqual(gp[0].name, "王五")
        self.assertEqual(pl6, [])


class TestDedupePersons(unittest.TestCase):
    def test_dedupe(self) -> None:
        tl, bb, gp, _, pl6 = parse_team_person_table(
            [
                ["姓名", "", "", "", "", "", "", "", "", "在项目中的角色", "", ""],
                ["张三", "", "1980年01月15日", "身份证", "110105198001151234"]
                + [""] * 5
                + ["课题负责人", "", "A"],
                ["张三", "", "1980年01月15日", "身份证", "110105198001151234"]
                + [""] * 5
                + ["课题负责人", "", "A"],
            ],
            source_page=1,
        )
        merged = dedupe_persons_by_identity(tl + bb + gp)
        self.assertEqual(len(merged), 1)

    def test_project_leader_role_row_collected_and_mergeable_months(self) -> None:
        rows = [
            [
                "序号",
                "姓名",
                "出生日期",
                "证件类型",
                "证件号码",
                "专业技术职称",
                "职务",
                "最高学位",
                "投入工时（人月）",
                "在项目中的角色",
                "所属任务（课题）",
                "工作单位",
            ],
            [
                "1",
                "褚健",
                "1963年04月06日",
                "身份证",
                "330106196304061234",
                "正高级",
                "",
                "博士",
                "36",
                "项目负责人",
                "",
                "浙江中控技术股份有限公司",
            ],
        ]
        tl, bb, gp, _, pl6 = parse_team_person_table(rows, source_page=84)
        self.assertEqual(len(tl), 0)
        self.assertEqual(len(bb), 0)
        self.assertEqual(len(gp), 0)
        self.assertEqual(len(pl6), 1)
        self.assertEqual(pl6[0].name, "褚健")
        self.assertEqual(pl6[0].total_invested_months, 36)

        from app.extract.models import ExtractedApplicationProfile, PersonsBlock

        profile = ExtractedApplicationProfile(
            persons=PersonsBlock(
                project_leader=PersonRecord(
                    name="褚健",
                    organization="浙江中控技术股份有限公司",
                    confidence="high",
                    source_page=3,
                    source_section_id="COVER_AND_META",
                ),
            ),
        )
        from app.extract.orchestrator import _merge_project_leader_from_table6_rows

        _merge_project_leader_from_table6_rows(profile, pl6)
        assert profile.persons.project_leader is not None
        self.assertEqual(profile.persons.project_leader.total_invested_months, 36)


if __name__ == "__main__":
    unittest.main()
