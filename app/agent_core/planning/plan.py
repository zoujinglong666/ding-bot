"""意图阶段计划的唯一归一化层：校验、依赖分批、指代标记。

为什么要独立成层
----------------
此前「意图自主计划」只在 `_plan_from_intent` 里过滤工具名，参数合法性、
步骤依赖、自指指代都留到执行时才发现问题；失败后整轮交回 ReAct 重新猜，
既慢又容易把「没查到」说成「不存在」。

本模块把计划本身当成一等公民：
- `from_intent`：把模型给的单步列表归一化成带依赖、子目标、指代标记的计划；
  参数先用工具注册表校验，单步非法只局部隔离（记录 rejected 并剪除依赖它的下游），
  仍有合法步骤就继续执行；全部非法/有环才整体放弃交回规划器。
- `waves_of`：按 `depends_on` / `$N` 引用拓扑分批，独立步骤同批并行。
- `needs_self_resolution` / `is_self_dept_hint`：唯一一处定义「我们部门」这类
  自指；执行前由 reply_bot 的统一解析器替换为本人真实部门。

安全边界不变：写操作、未注册工具、白名单外工具在此层直接拒绝；
写入仍需确认、权限闸门与审计。
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Callable

_SELF_DEPT_WORDS = {
    "我们部门", "我的部门", "本部门", "当前部门", "我们组",
    "我所在部门", "本人部门", "这个部门", "我们部门里",
}
# 自指部门：代词 + 组织后缀。除了「我的/我们」，还要覆盖「我自己/我本人」，
# 否则「我自己部门有哪些人」会被 _SELF_CUES 抢成 self（P26 回归）。
_SELF_DEPT_RE = re.compile(
    r"(?:我们|我的|咱们|咱|我自己|我本人|本人|本|当前|所在)"
    r"\S{0,4}(?:部门|中心|事业部|团队|小组|组里|组|科|室)")
_REF_RE = re.compile(r"\$(\d+)(?:\.[A-Za-z0-9_\u4e00-\u9fa5]+)?")


def is_self_dept_hint(dept: str) -> bool:
    """「我们部门 / 本组」这类自指，必须先解析成本人真实部门再查工具。"""
    value = str(dept or "").strip()
    return value in _SELF_DEPT_WORDS or bool(_SELF_DEPT_RE.fullmatch(value))


# 兼容 reply_bot 里旧的内部名字（同一实现，避免两处判断）
_is_self_dept_hint = is_self_dept_hint


def mentions_self_dept(text: str) -> bool:
    """文本里是否出现「我们部门 / 本组」这类自指（与 is_self_dept_hint 同源）。"""
    value = str(text or "")
    return any(word in value for word in _SELF_DEPT_WORDS) \
        or bool(_SELF_DEPT_RE.search(value))


def self_dept_span(text: str):
    """返回文本里的自指部门片段（供片段抽取定位用），没有则 None。"""
    return _SELF_DEPT_RE.search(str(text or ""))


def needs_self_resolution(args: dict | None) -> bool:
    """参数里是否有需要在执行前消解的自指部门。"""
    for value in (args or {}).values():
        if isinstance(value, str) and is_self_dept_hint(value):
            return True
        if isinstance(value, (list, tuple)) and any(
                isinstance(v, str) and is_self_dept_hint(v) for v in value):
            return True
    return False


@dataclass(frozen=True)
class PlanStep:
    index: int
    tool: str
    args: dict[str, Any]
    purpose: str = ""
    sub_id: str = ""
    expect: str = ""
    depends_on: tuple[int, ...] = ()
    resolve_self: bool = False


@dataclass(frozen=True)
class PlanArtifact:
    """一步工具结果的可引用产物：后续步骤通过 $N.字段 使用，不再从文本正则抠。"""
    step: int
    fields: dict[str, str]
    raw: str = ""


def artifact_from(step: int, obs: str, struct: dict | None) -> PlanArtifact:
    from app.tools.tool_evidence import _extract_artifacts

    fields = _extract_artifacts(str(obs or ""), struct)
    return PlanArtifact(step=int(step), fields=dict(fields),
                        raw=str(obs or "")[:200])


@dataclass(frozen=True)
class Plan:
    goal: str
    steps: tuple[PlanStep, ...]
    need_tools: bool = True
    rejected: tuple[dict, ...] = ()

    def waves(self) -> list[list[PlanStep]]:
        """按依赖分批：同批步骤互不依赖，可安全并行。存在环则返回空。"""
        return waves_of([step_to_dict(s) for s in self.steps])


Validator = Callable[[str, dict], tuple[bool, str, dict]]


def step_tool(raw: dict) -> str:
    """兼容模型的旧格式 input.tool 与新格式 tool（唯一解析口径）。"""
    inp = raw.get("input") if isinstance(raw.get("input"), dict) else {}
    return str(raw.get("tool") or inp.get("tool") or "").strip()


def step_args(raw: dict) -> dict:
    inp = raw.get("input") if isinstance(raw.get("input"), dict) else {}
    base = inp if "tool" in inp else (raw.get("args") if isinstance(raw.get("args"), dict) else {})
    return {k: v for k, v in base.items() if k != "tool"}


# 兼容旧内部名（同实现，避免调用方分叉）。
_step_tool = step_tool
_step_args = step_args


def _mask_refs(value: Any) -> Any:
    """校验前把 $N 引用替换成占位串（不改变步骤实际参数）。"""
    if isinstance(value, str):
        return _REF_RE.sub("ref", value)
    if isinstance(value, list):
        return [_mask_refs(v) for v in value]
    if isinstance(value, dict):
        return {k: _mask_refs(v) for k, v in value.items()}
    return value


def _normalize_deps(raw: dict, args: dict) -> tuple[int, ...]:
    deps: set[int] = set()
    for value in (raw.get("depends_on") or []):
        if isinstance(value, bool):
            continue
        if isinstance(value, int) and value > 0:
            deps.add(value)
    # 模型没写 depends_on 时，从 $1 / $1.字段 引用反推，避免执行时才发现缺前序结果
    for ref in _REF_RE.findall(str(args)):
        n = int(ref)
        if n > 0:
            deps.add(n)
    return tuple(sorted(deps))


def from_intent(
    decision: dict | None,
    allowed_tools: set[str] | None = None,
    validator: Validator | None = None,
    is_registered: Callable[[str], bool] | None = None,
    write_tools: set[str] | None = None,
) -> Plan | None:
    """把意图阶段的 plan 转成受控计划；单步非法局部隔离，不整体放弃。"""
    if not isinstance(decision, dict):
        return None
    raw_steps = decision.get("plan") or []
    if not isinstance(raw_steps, list) or not raw_steps:
        return None
    subs = decision.get("sub_questions") or []
    rejected: dict[int, dict] = {}
    candidates: list[tuple[int, dict, str, dict, str, tuple[int, ...]]] = []
    all_indices = set(range(1, len(raw_steps) + 1))
    seen_steps: set[tuple[str, str]] = set()

    def _reject(index: int, tool: str, reason: str) -> None:
        rejected[index] = {
            "index": index,
            "tool": tool,
            "reason": str(reason or "")[:160],
        }

    for index, raw in enumerate(raw_steps, 1):
        if not isinstance(raw, dict):
            _reject(index, "", "not_object")
            continue
        tool = _step_tool(raw)
        if not tool:
            _reject(index, tool, "missing_tool")
            continue
        if is_registered is not None and not is_registered(tool):
            _reject(index, tool, "unregistered_tool")
            continue
        if write_tools is not None and tool in write_tools:
            _reject(index, tool, "write_tool")
            continue
        if allowed_tools is not None and tool not in allowed_tools:
            _reject(index, tool, "not_allowed")
            continue
        args = _step_args(raw)
        # 同一工具 + 完全相同的参数只执行一次：重复步骤保留首个原始序号，
        # 后续重复标为 rejected，避免下游把重复结果当成不同证据。
        try:
            import json as _json
            _dedupe_key = (tool, _json.dumps(args, ensure_ascii=False,
                                             sort_keys=True, default=str))
        except (TypeError, ValueError):
            _dedupe_key = (tool, str(args))
        if _dedupe_key in seen_steps:
            _reject(index, tool, "duplicate_step")
            continue
        seen_steps.add(_dedupe_key)
        # 含 $N 的参数仍需校验结构/必填项（2026-12-28：run_calculation 带 data="$1"
        # 却漏 code，旧逻辑只要看到 $1 就跳过整步校验，拖到执行才失败）。
        # 只把引用值临时替换成占位串做类型/必填检查，保留原始 $N 参数交给执行阶段。
        if validator is not None:
            has_ref = bool(_REF_RE.search(str(args)))
            check_args = _mask_refs(args) if has_ref else args
            ok, msg, normalized = validator(tool, check_args)
            if not ok:
                _reject(index, tool, f"invalid_args: {msg}")
                continue
            args = args if has_ref else normalized
        sub_id = str(raw.get("sub_id") or "").strip()
        if not sub_id and 1 <= index <= len(subs) and isinstance(subs[index - 1], dict):
            sub_id = str(subs[index - 1].get("text") or "")[:80]
        deps = _normalize_deps(raw, args)
        unknown_deps = [d for d in deps if d not in all_indices]
        if unknown_deps:
            _reject(index, tool, f"unknown_dependency: {unknown_deps}")
            continue
        candidates.append((index, raw, tool, args, sub_id, deps))

    # 依赖被拒步骤的下游一并剪除（避免悬空依赖）；独立步骤保留。
    kept = candidates
    changed = True
    while changed:
        changed = False
        remaining = []
        for index, raw, tool, args, sub_id, deps in kept:
            bad = [d for d in deps if d in rejected]
            if bad:
                _reject(index, tool, f"dependency_rejected: {bad}")
                changed = True
                continue
            remaining.append((index, raw, tool, args, sub_id, deps))
        kept = remaining

    out: list[PlanStep] = []
    for index, raw, tool, args, sub_id, deps in kept:
        out.append(PlanStep(
            index=index,
            tool=tool,
            args=args,
            purpose=str(raw.get("purpose") or "")[:80],
            sub_id=sub_id,
            expect=str(raw.get("expect") or "")[:80],
            depends_on=deps,
            resolve_self=needs_self_resolution(args),
        ))
    if not out:
        return None
    plan = Plan(
        goal=str(decision.get("goal") or "")[:120],
        steps=tuple(out),
        rejected=tuple(rejected[i] for i in sorted(rejected)),
    )
    if not plan.waves():  # 有环，宁可交回规划器
        return None
    return plan


def step_to_dict(step: PlanStep | dict) -> dict:
    if isinstance(step, dict):
        return dict(step)
    return {
        "index": step.index, "tool": step.tool, "args": dict(step.args),
        "purpose": step.purpose, "sub_id": step.sub_id, "expect": step.expect,
        "depends_on": list(step.depends_on), "resolve_self": step.resolve_self,
    }


def to_dict(plan: Plan | None) -> dict | None:
    """给旧执行器用的 dict 形态（保留 need_tools/goal/steps 契约）。"""
    if plan is None:
        return None
    return {
        "need_tools": bool(plan.need_tools),
        "goal": plan.goal,
        "steps": [step_to_dict(s) for s in plan.steps],
        "rejected_steps": [dict(r) for r in plan.rejected],
    }


def waves_of(steps: list[dict]) -> list[list[dict]]:
    """按 1-based step index / depends_on 分批；独立步骤同批。"""
    items = []
    for i, raw in enumerate(steps or [], 1):
        step = dict(raw)
        step.setdefault("index", i)
        step.setdefault("depends_on", [])
        step.setdefault("args", {})
        # 没写 depends_on 也要从 $1.字段 反推，否则同批执行时拿不到前序产物
        inferred = {int(x) for x in _REF_RE.findall(str(step.get("args") or {})) if int(x) > 0}
        step["depends_on"] = list(dict.fromkeys(
            list(step.get("depends_on") or []) + [x for x in inferred
                                                   if x not in (step.get("depends_on") or [])]))
        items.append(step)
    known = {int(s["index"]) for s in items}
    done: set[int] = set()
    waves: list[list[dict]] = []
    remaining = list(items)
    while remaining:
        batch, deferred = [], []
        for step in remaining:
            try:
                deps = {int(x) for x in (step.get("depends_on") or []) if not isinstance(x, bool)}
            except (TypeError, ValueError):
                return []
            if deps - known:  # 引用了不存在的步骤
                return []
            if deps <= done:
                batch.append(step)
            else:
                deferred.append(step)
        if not batch:
            return []  # 环
        waves.append(batch)
        done.update(int(s["index"]) for s in batch)
        remaining = deferred
    return waves
