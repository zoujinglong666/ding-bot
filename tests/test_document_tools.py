# -*- coding: utf-8 -*-
"""回归：文档搜索 API 漏检时，最近文件兜底能找到表格类文件。"""
from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.tools import document_tools  # noqa: E402


class TestDocumentTools(unittest.TestCase):
    def test_recent_match(self) -> None:
        self.assertTrue(document_tools._recent_match(
            "龙华数字制造中心各企业车辆车牌信息统计表(1)", "车牌"))
        self.assertFalse(document_tools._recent_match("项目排期-2026-第一期", "车牌"))

    def test_recent_file_fallback(self) -> None:
        async def run() -> str:
            recent = [{
                "name": "龙华数字制造中心各企业车辆车牌信息统计表(1)",
                "nodeId": "node-car-plate-test",
                "url": "https://alidocs.dingtalk.com/i/nodes/node-car-plate-test",
                "accessTime": "2026-12-07T09:39:01.813+08:00",
            }]
            with patch.object(document_tools, "_doc_find_once",
                              new_callable=AsyncMock, return_value=[]), \
                    patch.object(document_tools, "_drive_search_once",
                                 new_callable=AsyncMock, return_value=[]), \
                    patch.object(document_tools, "_wiki_search_once",
                                 new_callable=AsyncMock, return_value=[]), \
                    patch.object(document_tools, "_recent_files",
                                 new_callable=AsyncMock, return_value=recent):
                return await document_tools.dws_drive_search("车牌 兜底唯一测试")

        result = asyncio.run(run())
        self.assertIn("最近文件", result)
        self.assertIn("车辆车牌信息统计表", result)
        self.assertIn("node-car-plate-test", result)


if __name__ == "__main__":
    unittest.main()
