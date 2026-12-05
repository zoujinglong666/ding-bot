# -*- coding: utf-8 -*-
"""合并请求命令识别的单元测试：标准库 unittest，无第三方依赖。"""
import unittest

from agent_core.content_semantics import analyze_content


class GitLabMergeCommandTest(unittest.TestCase):
    def test_recognizes_merge_request_commands(self):
        expected = "gitlab:mr:master-release:uat"
        cases = (
            "合并 master-release 到 uat",
            "帮我把 master-release 合并到 uat",
            "MR master-release -> uat",
            "创建 master-release 到 uat 的合并请求",
        )
        for text in cases:
            with self.subTest(text=text):
                self.assertEqual(analyze_content(text).command, expected)

    def test_ignores_regular_questions(self):
        self.assertEqual(analyze_content("PlusTable 怎么用").command, "")
        self.assertEqual(analyze_content("合并请求 1717 的状态是什么").command, "")


if __name__ == "__main__":
    unittest.main()
