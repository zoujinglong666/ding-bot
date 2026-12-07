# -*- coding: utf-8 -*-
"""回归：任务已完美完成仍被追加「没拿到可靠信息」兜底话术。"""
from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent_core.delivery.render import ensure_answer_complete  # noqa: E402
from agent_intent import _fallback_sub_questions, verify_task_completion  # noqa: E402

DONE_ANSWER = (
    "找到了 4 份利益申报相关文档，已发到群里：\n"
    "1. 利益申报表（2026） dingtalk://dingtalkclient/page/yunpan?corpId=xxx&docId=aaa\n"
    "2. 利益申报须知 dingtalk://dingtalkclient/page/yunpan?corpId=xxx&docId=bbb\n"
    "3. 申报流程图 dingtalk://dingtalkclient/page/yunpan?corpId=xxx&docId=ccc\n"
    "4. 常见问题 dingtalk://dingtalkclient/page/yunpan?corpId=xxx&docId=ddd"
)
SUBS = [
    {"text": "是否找到利益申报文件", "answer_type": "boolean"},
    {"text": "将文件发到本群", "answer_type": "link"},
]


class TestTaskCompletion(unittest.TestCase):
    def test_found_docs_with_deeplink_covers_all_subquestions(self) -> None:
        self.assertEqual(verify_task_completion(DONE_ANSWER, SUBS), [])

    def test_boolean_covers_plain_found_phrase(self) -> None:
        subs = [{"text": "是否找到利益申报文件", "answer_type": "boolean"}]
        self.assertEqual(verify_task_completion("找到了 4 份利益申报文件。", subs), [])

    def test_link_covers_dingtalk_deeplink(self) -> None:
        subs = [{"text": "文档链接", "answer_type": "link"}]
        ans = "dingtalk://dingtalkclient/page/yunpan?corpId=xxx&docId=aaa"
        self.assertEqual(verify_task_completion(ans, subs), [])

    def test_link_covers_delivery_confirmation(self) -> None:
        subs = [{"text": "将文件发到本群", "answer_type": "link"}]
        self.assertEqual(verify_task_completion("已发到群里，请查收。", subs), [])

    def test_not_found_still_reported(self) -> None:
        subs = [{"text": "将文件发到本群", "answer_type": "link"}]
        missing = verify_task_completion("没找到利益申报文件。", subs)
        self.assertEqual(len(missing), 1)

    def test_no_false_notice_on_complete_answer(self) -> None:
        out = asyncio.run(ensure_answer_complete(
            "chat-1", "张三", "去找一下利益申报的文件发到群里", DONE_ANSWER,
            {"intent": "document_qa", "sub_questions": SUBS},
            verify_task_completion, _fallback_sub_questions, {},
        ))
        self.assertEqual(out, DONE_ANSWER)
        self.assertNotIn("暂时没拿到可靠信息", out)

    def test_notice_still_appended_when_answer_is_empty(self) -> None:
        out = asyncio.run(ensure_answer_complete(
            "chat-1", "张三", "去找一下利益申报的文件发到群里", "好的。",
            {"intent": "document_qa", "sub_questions": SUBS},
            verify_task_completion, _fallback_sub_questions, {},
        ))
        self.assertIn("暂时没拿到可靠信息", out)


if __name__ == "__main__":
    unittest.main()
