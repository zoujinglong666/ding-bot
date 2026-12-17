# -*- coding: utf-8 -*-
"""边界的线上格式：请求怎么落成 JSON、响应怎么还原成对象。

录音与放音共用这一份编解码，避免「录的字段」和「放的字段」各写一套而错位。
"""
from __future__ import annotations

from types import SimpleNamespace

from app.agent_core.replay.cassette import jsonable, stable_sha

CONTENT_LIMIT = 20_000


def _compact_message(message) -> dict:
    if not isinstance(message, dict):
        return {"role": "?", "content": str(message)[:CONTENT_LIMIT]}
    out = {"role": message.get("role") or ""}
    content = message.get("content")
    out["content"] = content[:CONTENT_LIMIT] if isinstance(content, str) else content
    if message.get("tool_calls"):
        out["tool_calls"] = jsonable(message["tool_calls"])
    return out


def guess_purpose(messages: list) -> str:
    """只用于人工阅读录音（intent/answer 标签），不参与任何控制。"""
    system = " ".join(str(m.get("content") or "") for m in messages
                      if isinstance(m, dict) and m.get("role") == "system")[:400]
    return "intent" if "意图" in system else "answer"


def build_request(kind: str, args: tuple, kwargs: dict, purpose: str = "") -> dict:
    if kind == "turn":
        return turn_request(args[0] if args else {}, args[1] if len(args) > 1 else "")
    if kind == "model":
        model = kwargs.get("model")
        messages = [_compact_message(m) for m in (kwargs.get("messages") or [])]
        return {"model": model, "messages": messages,
                "purpose": purpose or guess_purpose(kwargs.get("messages") or []),
                "_sha": stable_sha({"model": model, "messages": messages})}
    if kind == "tool":
        name = str(args[0] if args else "")
        raw_args = args[1] if len(args) > 1 else {}
        args_json = jsonable(raw_args)
        return {"tool": name, "args": args_json,
                "_sha": stable_sha({"tool": name, "args": args_json})}
    if kind == "send":
        chat_id = str(args[0] if args else kwargs.get("chat_id") or "")
        text = str(args[1] if len(args) > 1 else kwargs.get("text") or "")
        return {"chat_id": chat_id, "text": text,
                "_sha": stable_sha({"chat_id": chat_id, "text": text})}
    if kind == "route":
        question = str(args[0] if args else "")
        return {"question": question, "_sha": stable_sha({"question": question})}
    return {}


def turn_request(evt: dict, question: str) -> dict:
    chat_id = str((evt or {}).get("conversation_id") or "")
    sender_id = str((evt or {}).get("sender_open_dingtalk_id")
                    or (evt or {}).get("sender_id") or "")
    try:
        from app.runtime import dm_entry
        dm = dm_entry.is_direct(chat_id)
    except Exception:  # noqa: BLE001 录音标签，失败不影响业务
        dm = False
    req = {
        "chat_id": chat_id,
        "sender": str((evt or {}).get("sender") or ""),
        "sender_id": sender_id,
        "question": str(question or ""),
        "message_id": str((evt or {}).get("message_id") or (evt or {}).get("event_id") or ""),
        "msgtype": str((evt or {}).get("msgtype") or "text"),
        "dm": bool(dm),
    }
    req["_sha"] = stable_sha({"chat_id": chat_id, "question": req["question"]})
    return req


def build_response(kind: str, result) -> dict:
    if kind == "model":
        try:
            message = result.choices[0].message
        except (AttributeError, IndexError, TypeError):
            return {"content": None, "tool_calls": [], "model": ""}
        tool_calls = []
        for call in getattr(message, "tool_calls", None) or []:
            fn = getattr(call, "function", None)
            tool_calls.append({
                "id": getattr(call, "id", "") or "",
                "type": getattr(call, "type", "") or "function",
                "function": {"name": getattr(fn, "name", "") or "",
                             "arguments": getattr(fn, "arguments", "") or ""},
            })
        extra = getattr(message, "model_extra", None) or {}
        return {
            "content": getattr(message, "content", None),
            "tool_calls": tool_calls,
            "model": getattr(result, "model", "") or "",
            "reasoning": extra.get("reasoning_content") if isinstance(extra, dict) else None,
        }
    if kind == "tool":
        text, structured = result if isinstance(result, tuple) and len(result) == 2 \
            else (result, None)
        return {"text": str(text or ""),
                "structured": jsonable(structured) if structured is not None else None}
    if kind == "send":
        return {"ok": bool(result)}
    if kind == "route":
        return jsonable(result) if isinstance(result, dict) else {"value": jsonable(result)}
    return {}


def rebuild_model(payload: dict):
    """把录音里的字段拼回调用方期望的对象（choices[0].message...）。"""
    tool_calls = []
    for call in payload.get("tool_calls") or []:
        fn = call.get("function") or {}
        tool_calls.append(SimpleNamespace(
            id=call.get("id") or "",
            type=call.get("type") or "function",
            function=SimpleNamespace(name=fn.get("name") or "",
                                     arguments=fn.get("arguments") or ""),
        ))
    message = SimpleNamespace(content=payload.get("content"),
                              tool_calls=tool_calls or None,
                              model_extra={"reasoning_content": payload.get("reasoning")}
                              if payload.get("reasoning") else {})
    return SimpleNamespace(choices=[SimpleNamespace(message=message)],
                           model=payload.get("model") or "replay")


def empty_route(reason: str = "unrecorded") -> dict:
    return {"intent": None, "score": 0.0, "margin": 0.0, "accepted": False,
            "candidates": [], "matched_example": "", "reason": reason,
            "backend": "none", "neg_margin": 0.0}


def missing_response(kind: str):
    """录音里没有这次调用时的兜底：明确标记，绝不冒充成功（由 unmatched 上报）。"""
    if kind == "model":
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(
            content="", tool_calls=None, model_extra={}))], model="replay-missing")
    if kind == "tool":
        return ("回放缺失：录音里没有这次工具调用", None)
    if kind == "route":
        return empty_route()
    if kind == "send":
        return True
    return None
