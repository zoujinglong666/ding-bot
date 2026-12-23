# -*- coding: utf-8 -*-
"""2026-12-16：外部 MCP 服务器接入（单一 mcp 工具入口 + 只读白名单）。

契约参照 agent_reach：失败前缀登记进 tool_evidence._tool_failed（I3/I4），
写工具默认拒绝（I5/I6），未知 server/tool 走参数校验失败。
"""
from __future__ import annotations

import asyncio
import sys
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.tools import mcp_tools  # noqa: E402
from app.runtime import reply_bot as rb  # noqa: E402
from app.tools import tool_evidence  # noqa: E402
from app.agent_core.intent_layer import INTENT_TOOLS  # noqa: E402

AMAP_KEY_TEST = "https://mcp.amap.com/mcp?key=k"


def _amap(**kw) -> dict:
    base = {"name": "amap", "url": AMAP_KEY_TEST,
            "allow_tools": ["maps_weather", "maps_text_search"]}
    base.update(kw)
    return base


def _fake_session(tools=("maps_weather", "maps_text_search"), text="晴，25 度") -> MagicMock:
    session = MagicMock()
    listing = MagicMock()
    tool_names = [MagicMock(name=n, n=n) for n in tools]
    for t, n in zip(tool_names, tools, strict=True):
        t.name = n
    listing.tools = tool_names
    session.list_tools = AsyncMock(return_value=listing)
    content = MagicMock()
    content.text = text
    result = MagicMock()
    result.content = [content]
    session.call_tool = AsyncMock(return_value=result)
    return session


@asynccontextmanager
async def _fake_open(session):
    yield session


class TestMcpRegistration(unittest.TestCase):
    def test_registry_entry_registered(self) -> None:
        entry = rb.TOOL_REGISTRY.get("mcp")
        self.assertIsNotNone(entry)
        self.assertIs(entry["run"], mcp_tools._tool_mcp)
        self.assertIn("server", entry["params"])
        self.assertIn("tool", entry["params"])

    def test_fail_prefix_registered_in_evidence(self) -> None:
        # 失败结果必须被证据门禁识别，避免失败文本被当证据缓存（I3/I4）
        self.assertTrue(
            tool_evidence._tool_failed(f"{mcp_tools.FAIL_PREFIX}：连接超时"))

    def test_source_registered(self) -> None:
        self.assertTrue(tool_evidence.TOOL_SOURCES.get("mcp"))

    def test_intent_mounts_mcp(self) -> None:
        self.assertIn("mcp", INTENT_TOOLS["web_search"])
        self.assertIn("mcp", INTENT_TOOLS["knowledge"])


class TestLoadServers(unittest.TestCase):
    def test_default_servers_when_unset(self) -> None:
        # 未配置时提供内置免 key 服务（只读），保证开箱可用
        with patch.dict("os.environ", {"MCP_SERVERS": ""}):
            servers = mcp_tools.load_servers()
        self.assertTrue(servers)
        for s in servers:
            self.assertIn("url", s)
            self.assertTrue(s.get("name"))

    def test_invalid_json_returns_empty(self) -> None:
        with patch.dict("os.environ", {"MCP_SERVERS": "not-json"}):
            self.assertEqual(mcp_tools.load_servers(), [])


class TestReadonlyGate(unittest.TestCase):
    def test_unknown_server_rejected(self) -> None:
        out = asyncio.run(mcp_tools.call_mcp_tool(
            "nope", "x", {}, servers=[_amap()]))
        self.assertTrue(out.startswith("参数校验失败"))
        self.assertIn("可用", out)

    def test_tool_not_in_allowlist_rejected(self) -> None:
        # 只读白名单：未声明的工具一律拒绝（I5），不进写确认链
        out = asyncio.run(mcp_tools.call_mcp_tool(
            "amap", "maps_direction_driving", {}, servers=[_amap()]))
        self.assertTrue(out.startswith("参数校验失败"))
        self.assertIn("只读", out)

    def test_tool_missing_on_server_rejected(self) -> None:
        with patch.object(mcp_tools, "_open_session", _fake_open):
            session = _fake_session(tools=("other_tool",))
            with patch.object(mcp_tools, "_open_session",
                              lambda cfg: _fake_open(session)):
                out = asyncio.run(mcp_tools.call_mcp_tool(
                    "amap", "maps_weather", {}, servers=[_amap()]))
        self.assertTrue(out.startswith("参数校验失败"))
        self.assertIn("other_tool", out)


class TestPlannerHint(unittest.TestCase):
    """planner 提示必须让 POI/生活服务类查询优先走 amap，而不是 search_web。

    2026-12-16 事故：定位+附近美食走了 search_web(Tavily)，返回 2025 年旧文章
    （trace t6976d583/tfd573b28）；根因是 PLANNER_TOOL_HINTS 没有 mcp 条目。
    """

    def test_planner_hint_mounts_mcp(self) -> None:
        from app.intent.agent_planning import PLANNER_TOOL_HINTS
        self.assertIn("mcp", PLANNER_TOOL_HINTS)

    def test_planner_hint_routes_poi_to_amap(self) -> None:
        from app.intent.agent_planning import PLANNER_TOOL_HINTS
        hint = PLANNER_TOOL_HINTS.get("mcp", "")
        self.assertIn("amap", hint)
        self.assertIn("maps_around_search", hint)
        self.assertIn("maps_weather", hint)
        # 数据源边界：POI/生活服务类不要用 search_web（结果多为过期文章）
        self.assertIn("search_web", hint)


class TestPoiGeoRouting(unittest.TestCase):
    """2026-12-16 事故（trace t6976d583/tfd573b28/tc6814a90）：定位/周边类
    POI 查询全部落到 search_web(Tavily)，拿到 2025 年旧文章。修复：
    意图层给 slots.poi_geo/poi_query 信号，计划层代码强制把 search_web
    换成 amap.maps_text_search（prompt 只出信号，流程由代码关）。"""

    def test_intent_prompt_declares_poi_slot(self) -> None:
        from app.intent import agent_intent
        self.assertIn("poi_geo", agent_intent.INTENT_SYSTEM_PROMPT)
        self.assertIn("poi_query", agent_intent.INTENT_SYSTEM_PROMPT)

    def test_semantic_labels_have_poi_geo(self) -> None:
        from app.agent_core.semantic_labels import LABEL_SETS
        self.assertIn("poi_geo", LABEL_SETS)
        self.assertIn("yes", LABEL_SETS["poi_geo"])
        self.assertIn("no", LABEL_SETS["poi_geo"])

    def test_model_signal_wins(self) -> None:
        decision = {"slots": {"poi_geo": "true", "poi_query": "西湖 火锅店"}}
        need = tool_evidence.poi_geo_need("随便一句", decision)
        self.assertTrue(need.hit)
        self.assertEqual(need.query, "西湖 火锅店")

    def test_semantic_fallback_hits(self) -> None:
        need = tool_evidence.poi_geo_need("西湖附近有什么好吃的火锅店", None)
        self.assertTrue(need.hit)

    def test_negative_question_not_poi(self) -> None:
        need = tool_evidence.poi_geo_need("最近有什么科技新闻", None)
        self.assertFalse(need.hit)
        need = tool_evidence.poi_geo_need("总结一下群里的发言", None)
        self.assertFalse(need.hit)

    def test_rewrite_replaces_search_web_with_amap(self) -> None:
        from app.intent.agent_planning import rewrite_poi_steps
        decision = {"intent": "web_search",
                    "slots": {"poi_geo": "true", "poi_query": "西湖 火锅店"}}
        plan = {"goal": "搜西湖附近火锅店",
                "steps": [{"tool": "search_web",
                           "args": {"query": "西湖附近好吃的火锅店"}}]}
        out = rewrite_poi_steps("西湖附近有什么好吃的火锅店", decision, plan)
        tools = [s["tool"] for s in out["steps"]]
        self.assertEqual(tools, ["mcp"])
        args = out["steps"][0]["args"]
        self.assertEqual(args["server"], "amap")
        self.assertEqual(args["tool"], "maps_text_search")
        self.assertIn("西湖 火锅店", args["args"])

    def test_rewrite_center_landmark_uses_around_search(self) -> None:
        # 2026-12-16 二次事故（trace t05d66860）：「定位在创通新科大厦，推荐周边美食」
        # 用 text_search 只返回大厦本身；中心地标必须走 geo→around_search
        from app.intent.agent_planning import rewrite_poi_steps
        decision = {"intent": "web_search",
                    "slots": {"poi_geo": "true",
                              "poi_center": "深圳市龙华区创通新科大厦",
                              "poi_query": "美食"}}
        plan = {"goal": "查大厦周边美食",
                "steps": [{"tool": "search_web",
                           "args": {"query": "创通新科大厦附近美食"}}]}
        out = rewrite_poi_steps("定位在龙华区创通新科大厦，推荐周边有什么好吃的",
                                decision, plan)
        args = out["steps"][0]["args"]
        self.assertEqual(args["tool"], "maps_around_search")
        self.assertIn("创通新科大厦", args["args"])  # location=中心地名
        self.assertIn("美食", args["args"])

    def test_amap_around_resolves_place_name_to_coords(self) -> None:
        # mcp_tools 适配层：around_search 收到地名时先 geo 解析坐标再搜周边
        from app.tools.mcp_tools import _prepare_amap_args
        calls = []

        async def fake_call(server, tool, args, **kw):
            calls.append((tool, args))
            if tool == "maps_geo":
                return ('{"results":[{"location":"114.018895,22.645796"}]}')
            return "POIS_OK"

        async def main():
            return await _prepare_amap_args(
                fake_call, {"location": "深圳市龙华区创通新科大厦",
                            "keywords": "美食"})

        out = asyncio.run(main())
        self.assertEqual(out["location"], "114.018895,22.645796")
        self.assertEqual([c[0] for c in calls], ["maps_geo"])
        # 已是坐标格式时不重复解析
        async def main2():
            return await _prepare_amap_args(
                fake_call, {"location": "114.018895,22.645796",
                            "keywords": "美食"})
        out2 = asyncio.run(main2())
        self.assertEqual(len(calls), 1)  # 没有新增 geo 调用
        self.assertEqual(out2["location"], "114.018895,22.645796")

    def test_intent_prompt_declares_poi_center(self) -> None:
        from app.intent import agent_intent
        self.assertIn("poi_center", agent_intent.INTENT_SYSTEM_PROMPT)

    def test_rewrite_noop_without_poi(self) -> None:
        from app.intent.agent_planning import rewrite_poi_steps
        decision = {"intent": "web_search", "slots": {}}
        plan = {"goal": "搜新闻", "steps": [{"tool": "search_web",
                                            "args": {"query": "新闻"}}]}
        out = rewrite_poi_steps("最近有什么新闻", decision, plan)
        self.assertEqual([s["tool"] for s in out["steps"]], ["search_web"])

    def test_rewrite_dirty_fallback_goes_geo_first(self) -> None:
        # 2026-12-16 三次事故（trace t8d627882）：模型 slots 全缺时，
        # 旧兜底用 goal『推荐大厦周边美食』做 text_search 全国乱搜，返回北京的店。
        # 修复：问题原文走 around_search（适配层 geo 整句），geo 失败如实报错。
        from app.intent.agent_planning import rewrite_poi_steps
        decision = {"intent": "web_search", "slots": {}}
        plan = {"goal": "推荐大厦周边美食",
                "steps": [{"tool": "search_web",
                           "args": {"query": "创通新科大厦附近美食"}}]}
        out = rewrite_poi_steps("定位在龙华区创通新科大厦，推荐周边有什么好吃的",
                                decision, plan)
        args = out["steps"][0]["args"]
        self.assertEqual(args["tool"], "maps_around_search")
        self.assertIn("定位在龙华区创通新科大厦", args["args"])  # location=问题原文
        self.assertNotIn("推荐大厦周边美食", args["args"])  # goal 退出兜底链

    def test_amap_geo_failure_reports_honestly(self) -> None:
        # geo 解析失败必须如实报错（I3/I4），不许拿错误城市的 POI 冒充答案
        session = _fake_session(tools=("maps_geo", "maps_around_search"),
                                text="API 调用失败：ENGINE_RESPONSE_DATA_ERROR")
        with patch.object(mcp_tools, "_open_session",
                          lambda cfg: _fake_open(session)):
            out = asyncio.run(mcp_tools.call_mcp_tool(
                "amap", "maps_around_search",
                {"location": "西湖附近有什么好吃的火锅店", "keywords": "美食"},
                servers=[_amap(allow_tools=["maps_*"])]))
        self.assertTrue(out.startswith(mcp_tools.FAIL_PREFIX))

    def test_rewrite_injects_step_when_plan_missing(self) -> None:
        from app.intent.agent_planning import rewrite_poi_steps
        decision = {"intent": "web_search",
                    "slots": {"poi_geo": "true", "poi_query": "创通新科大厦 美食"}}
        plan = {"goal": "查附近美食", "steps": []}
        out = rewrite_poi_steps(
            "我当前定位在深圳龙华创通新科大厦 附近有什么好吃的", decision, plan)
        tools = [s["tool"] for s in out["steps"]]
        self.assertEqual(tools, ["mcp"])


class TestStaticMap(unittest.TestCase):
    """高德静态地图（REST API 伪工具，2026-12-16 用户要求接入）。

    staticmap 不是 MCP 工具（restapi.amap.com 返回 PNG），在 amap 适配层
    本地拼 URL；key 从 MCP_SERVERS 里 amap url 的查询参数解析，不新增配置项。
    """

    AMAP_URL = "https://mcp.amap.com/mcp?key=abc123"

    def _amap(self, **kw) -> dict:
        base = {"name": "amap", "url": self.AMAP_URL,
                "allow_tools": ["maps_*", "staticmap"]}
        base.update(kw)
        return base

    def test_amap_key_parsed_from_server_url(self) -> None:
        self.assertEqual(mcp_tools._amap_key([self._amap()]), "abc123")
        self.assertEqual(mcp_tools._amap_key(
            [self._amap(url="https://mcp.amap.com/mcp")]), "")

    def test_staticmap_with_coords_builds_url(self) -> None:
        # 坐标直传：不需要任何 MCP 会话
        out = asyncio.run(mcp_tools.call_mcp_tool(
            "amap", "staticmap",
            {"location": "114.018895,22.645796"}, servers=[self._amap()]))
        self.assertIn("restapi.amap.com/v3/staticmap", out)
        self.assertIn("key=abc123", out)
        self.assertIn("114.018895", out)
        self.assertIn("zoom=16", out)
        self.assertIn("markers=", out)

    def test_staticmap_with_place_name_resolves_geo(self) -> None:
        session = _fake_session(tools=("maps_geo",),
                                text='{"results":[{"location":"114.018895,22.645796"}]}')
        with patch.object(mcp_tools, "_open_session",
                          lambda cfg: _fake_open(session)):
            out = asyncio.run(mcp_tools.call_mcp_tool(
                "amap", "staticmap",
                {"location": "深圳市龙华区创通新科大厦"}, servers=[self._amap()]))
        self.assertIn("restapi.amap.com/v3/staticmap", out)
        self.assertIn("114.018895,22.645796", out)
        self.assertEqual(session.call_tool.await_args.args[0], "maps_geo")

    def test_staticmap_not_in_allowlist_rejected(self) -> None:
        out = asyncio.run(mcp_tools.call_mcp_tool(
            "amap", "staticmap", {"location": "114,22"},
            servers=[self._amap(allow_tools=["maps_*"])]))
        self.assertTrue(out.startswith("参数校验失败"))

    def test_around_search_appends_static_map(self) -> None:
        session = _fake_session(tools=("maps_around_search",),
                                text='{"pois":[{"name":"面面俱到"}]}')
        with patch.object(mcp_tools, "_open_session",
                          lambda cfg: _fake_open(session)):
            out = asyncio.run(mcp_tools.call_mcp_tool(
                "amap", "maps_around_search",
                {"location": "114.018895,22.645796", "keywords": "美食"},
                servers=[self._amap()]))
        self.assertIn("面面俱到", out)
        self.assertIn("静态地图", out)
        self.assertIn("restapi.amap.com/v3/staticmap", out)


class TestCall(unittest.TestCase):
    def test_call_success_returns_text(self) -> None:
        session = _fake_session()
        with patch.object(mcp_tools, "_open_session",
                          lambda cfg: _fake_open(session)):
            out = asyncio.run(mcp_tools.call_mcp_tool(
                "amap", "maps_weather", {"city": "北京"}, servers=[_amap()]))
        self.assertIn("晴，25 度", out)
        self.assertEqual(session.call_tool.await_args.args[0], "maps_weather")
        self.assertEqual(session.call_tool.await_args.args[1], {"city": "北京"})

    def test_call_failure_uses_fail_prefix(self) -> None:
        session = _fake_session()
        session.call_tool = AsyncMock(side_effect=TimeoutError("timeout"))
        with patch.object(mcp_tools, "_open_session",
                          lambda cfg: _fake_open(session)):
            out = asyncio.run(mcp_tools.call_mcp_tool(
                "amap", "maps_weather", {}, servers=[_amap()]))
        self.assertTrue(out.startswith(mcp_tools.FAIL_PREFIX))


if __name__ == "__main__":
    unittest.main()
