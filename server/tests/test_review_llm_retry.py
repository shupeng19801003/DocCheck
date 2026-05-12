"""review_llm 批次重试（_run_one_rule_batch）。"""

from __future__ import annotations

import unittest
from unittest.mock import MagicMock

from app.review_llm import _run_one_rule_batch


class TestReviewLlmRetry(unittest.TestCase):
    def test_retry_twice_then_success(self) -> None:
        calls = {"n": 0}

        def _create(**_kwargs: object) -> MagicMock:
            calls["n"] += 1
            if calls["n"] < 3:
                raise TimeoutError("simulated transport failure")
            resp = MagicMock()
            raw = (
                '{"results":[{"rule_code":"SR-015","conclusion":"疑似有问题",'
                '"rationale":"x","evidence":[]}]}'
            )
            resp.choices = [MagicMock(message=MagicMock(content=raw))]
            resp.usage = None
            return resp

        client = MagicMock()
        client.chat.completions.create.side_effect = _create

        batch = [
            {
                "rule_code": "SR-015",
                "category": "推荐申报",
                "review_standard": "s",
                "specific_requirements": "r",
            }
        ]
        out, warns, usage = _run_one_rule_batch(
            client=client,
            model="m",
            sy="你是助手。",
            context_text="正文",
            batch=batch,
            content_softening=False,
            content_subject_codes=frozenset(),
            max_retries=4,
            batch_id="retry_t1",
            prefer_json_object=False,
        )
        self.assertIn("SR-015", out)
        self.assertEqual(out["SR-015"]["conclusion"], "疑似有问题")
        retry_markers = [w for w in warns if "llm_batch_retry" in str(w)]
        self.assertGreaterEqual(len(retry_markers), 2, msg=warns)
        self.assertNotEqual(usage.get("result_source"), "error")

    def test_retries_exhausted(self) -> None:
        def _boom(**_kwargs: object) -> MagicMock:
            raise TimeoutError("down")

        client = MagicMock()
        client.chat.completions.create.side_effect = _boom

        batch = [
            {
                "rule_code": "SR-016",
                "category": "c",
                "review_standard": "s",
                "specific_requirements": "r",
            }
        ]
        out, warns, usage = _run_one_rule_batch(
            client=client,
            model="m",
            sy="sys",
            context_text="ctx",
            batch=batch,
            content_softening=False,
            content_subject_codes=frozenset(),
            max_retries=1,
            batch_id="retry_fail",
            prefer_json_object=False,
        )
        self.assertEqual(out["SR-016"]["conclusion"], "疑似有问题")
        self.assertIn("本条批次调用失败", out["SR-016"]["rationale"])
        self.assertEqual(usage.get("result_source"), "error")


if __name__ == "__main__":
    unittest.main()
