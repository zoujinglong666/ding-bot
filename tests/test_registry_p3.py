# -*- coding: utf-8 -*-
"""P3：注册表可枚举、可校验；22 个 reply_bot 处理器经 Registry 注入。

守住三件事：
1) TOOL_REGISTRY / WRITE_TOOLS / INTENT_ROUTES 都是可枚举、可校验的注册表对象，
   不再散落为模块级普通 dict/set；
2) 启动校验断言每个工具都显式声明 requires_confirmation（True/False 都是声明），
   WRITE_TOOLS 中的工具必须真实存在且声明合法，需要确认的工具必须在 WRITE_TOOLS；
3) reply_bot 中 11 个工具处理器与 11 个意图 handler 在定义处注册进 HandlerRegistry，
   工具表/意图路由只持有注入占位符，调用时才解析模块当前绑定。
"""
from __future__ import annotations

import ast
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.runtime import reply_bot as rb  # noqa: E402
from app.agent_core.tools.registry import (  # noqa: E402
    HandlerRegistry, InjectedHandler, IntentRouteRegistry, ToolRegistry,
    WriteToolRegistry,
)

TOOL_HANDLER_FUNCS = {
    "fetch_url": "_tool_fetch_url",
    "send_dm": "_tool_send_dm",
    "mention_all": "_tool_mention_all",
    "trigger_build": "_tool_trigger_build",
    "jenkins_log": "_tool_jenkins_log",
    "memory_save": "_tool_memory_save",
    "memory_search": "_tool_memory_search",
    "run_calculation": "_tool_run_calculation",
    "set_reminder": "_tool_set_reminder",
    "cancel_reminder": "_tool_cancel_reminder",
    "clear_reminders": "_tool_clear_reminders",
}
INTENT_HANDLER_FUNCS = {
    "leader": "maybe_answer_leader_question",
    "role_members": "maybe_answer_role_question",
    "dept_members": "maybe_answer_dept_members",
    "self_attribute": "maybe_answer_self_attribute",
    "executives": "maybe_answer_title_class",
    "contact_info": "maybe_answer_contact_info",
    "document_qa": "maybe_answer_doc_link",
    "relationship": "maybe_answer_relationship",
    "person_profile": "maybe_answer_person_profile",
    "group_members": "maybe_answer_group_members_intent",
    "work_chat_export": "maybe_answer_work_chat",
}


class RegistryTypeTest(unittest.TestCase):
    def test_three_registries_are_registry_objects_and_enumerable(self) -> None:
        self.assertIsInstance(rb.TOOL_REGISTRY, ToolRegistry)
        self.assertIsInstance(rb.WRITE_TOOLS, WriteToolRegistry)
        self.assertIsInstance(rb.INTENT_ROUTES, IntentRouteRegistry)

        self.assertGreaterEqual(len(rb.TOOL_REGISTRY), 35)
        self.assertEqual(rb.TOOL_REGISTRY.names(), sorted(rb.TOOL_REGISTRY))
        self.assertEqual(set(rb.WRITE_TOOLS), set(rb.WRITE_TOOLS.names()))
        self.assertEqual(set(rb.INTENT_ROUTES), set(rb.INTENT_ROUTES.names()))

    def test_registries_validate_cleanly(self) -> None:
        rb.TOOL_REGISTRY.validate()
        rb.WRITE_TOOLS.validate(rb.TOOL_REGISTRY)
        rb.INTENT_ROUTES.validate()
        rb.validate_registries()  # 启动断言入口本身可调用且通过


class StartupValidationTest(unittest.TestCase):
    def test_every_tool_declares_requires_confirmation(self) -> None:
        for name, spec in rb.TOOL_REGISTRY.items():
            with self.subTest(tool=name):
                self.assertIn("requires_confirmation", spec)
                self.assertIsInstance(spec["requires_confirmation"], bool)

    def test_tool_missing_declaration_fails_validation(self) -> None:
        reg = ToolRegistry({
            "demo": {"desc": "demo", "params": {}, "run": lambda a, c: "ok",
                     "cache": None},
        })
        with self.assertRaises(ValueError) as ctx:
            reg.validate()
        self.assertIn("requires_confirmation", str(ctx.exception))
        self.assertIn("demo", str(ctx.exception))

    def test_write_tool_must_exist_and_declare_confirmation(self) -> None:
        tools = ToolRegistry({
            "demo": {"desc": "demo", "params": {}, "run": lambda a, c: "ok",
                     "cache": None, "requires_confirmation": False},
        })
        with self.assertRaises(ValueError) as ctx:
            WriteToolRegistry({"ghost"}).validate(tools)
        self.assertIn("ghost", str(ctx.exception))

        missing_key = ToolRegistry({
            "demo": {"desc": "demo", "params": {}, "run": lambda a, c: "ok",
                     "cache": None},
        })
        with self.assertRaises(ValueError) as ctx:
            WriteToolRegistry({"demo"}).validate(missing_key)
        self.assertIn("requires_confirmation", str(ctx.exception))

    def test_declared_true_tool_must_be_in_write_tools(self) -> None:
        tools = ToolRegistry({
            "demo": {"desc": "demo", "params": {}, "run": lambda a, c: "ok",
                     "cache": None, "requires_confirmation": True},
        })
        with self.assertRaises(ValueError) as ctx:
            WriteToolRegistry().validate(tools)
        self.assertIn("demo", str(ctx.exception))

    def test_write_tools_still_keep_existing_confirmation_semantics(self) -> None:
        # 本次只补「声明」，不改变既有工具的挂起行为：
        # send_dm 等已确认工具保持 True，memory_save 等原有直执行工具显式声明 False。
        for name in ("send_dm", "send_group_message", "mention_all", "trigger_build"):
            self.assertTrue(rb.TOOL_REGISTRY.get(name)["requires_confirmation"], name)
        for name in ("memory_save", "create_todo", "create_calendar_event",
                     "set_reminder", "submit_leave"):
            self.assertFalse(rb.TOOL_REGISTRY.get(name)["requires_confirmation"], name)


class HandlerInjectionTest(unittest.TestCase):
    def test_22_reply_bot_handlers_registered_in_handler_registries(self) -> None:
        self.assertIsInstance(rb.TOOL_HANDLERS, HandlerRegistry)
        self.assertIsInstance(rb.INTENT_HANDLERS, HandlerRegistry)
        for key, fn_name in TOOL_HANDLER_FUNCS.items():
            with self.subTest(tool=key):
                self.assertIs(rb.TOOL_HANDLERS.resolve(key),
                              getattr(rb, fn_name))
        for key, fn_name in INTENT_HANDLER_FUNCS.items():
            with self.subTest(intent=key):
                self.assertIs(rb.INTENT_HANDLERS.resolve(key),
                              getattr(rb, fn_name))

    def test_registries_hold_injected_placeholders_not_module_globals(self) -> None:
        for key in TOOL_HANDLER_FUNCS:
            runner = rb.TOOL_REGISTRY.get(key)["run"]
            self.assertIsInstance(runner, InjectedHandler, key)
            self.assertIs(runner.registry, rb.TOOL_HANDLERS)
        for intent in INTENT_HANDLER_FUNCS:
            tag, handler = rb.INTENT_ROUTES[intent]
            self.assertTrue(tag)
            self.assertIsInstance(handler, InjectedHandler, intent)
            self.assertIs(handler.registry, rb.INTENT_HANDLERS)

    def test_injection_resolves_current_module_binding(self) -> None:
        """注入占位符按名解析，不在注册表里固化旧函数引用。"""
        original = rb._tool_fetch_url

        async def patched(args, ctx):
            return "patched"

        old = rb._tool_fetch_url
        try:
            rb._tool_fetch_url = patched
            runner = rb.TOOL_REGISTRY.get("fetch_url")["run"]
            self.assertIs(runner.registry.resolve("fetch_url"), patched)
        finally:
            rb._tool_fetch_url = old
        self.assertIs(rb._tool_fetch_url, original)

    def test_ast_guards_registry_definitions_and_decorators(self) -> None:
        tree = ast.parse(Path(rb.__file__).read_text(encoding="utf-8"))
        assignments = {}
        decorated = {}
        for node in tree.body:
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name) and target.id in (
                            "TOOL_REGISTRY", "WRITE_TOOLS", "INTENT_ROUTES"):
                        assignments[target.id] = node.value
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                decorated[node.name] = [
                    ast.unparse(d) for d in node.decorator_list
                ]
        for name in ("TOOL_REGISTRY", "WRITE_TOOLS", "INTENT_ROUTES"):
            self.assertIn(name, assignments)
            self.assertIsInstance(assignments[name], ast.Call,
                                  f"{name} 仍是字面量容器，不是注册表对象")
        for key, fn_name in TOOL_HANDLER_FUNCS.items():
            self.assertTrue(
                any(f"TOOL_HANDLERS.register({key!r})" == d
                    for d in decorated.get(fn_name, [])),
                f"{fn_name} 未在定义处注册进 TOOL_HANDLERS")
        for key, fn_name in INTENT_HANDLER_FUNCS.items():
            self.assertTrue(
                any(f"INTENT_HANDLERS.register({key!r})" == d
                    for d in decorated.get(fn_name, [])),
                f"{fn_name} 未在定义处注册进 INTENT_HANDLERS")


if __name__ == "__main__":
    unittest.main()
