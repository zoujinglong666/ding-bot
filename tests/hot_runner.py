# -*- coding: utf-8 -*-
"""常驻测试执行器：避免每次进程都付出 ~0.9s 的 reply_bot 导入开销。

用法：
  python -X utf8 tests/hot_runner.py --serve      # 后台常驻（CI 中只启动一次）
  python -X utf8 tests/hot_runner.py tests.test_x tests.test_y
  python -X utf8 tests/hot_runner.py --shutdown
"""
from __future__ import annotations

import argparse
import io
import json
import os
import socket
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

SOCK = Path(os.getenv("HOT_RUNNER_SOCKET", "") or
            Path(tempfile.gettempdir()) / f"dingbot-hot-{os.getuid()}.sock")


def run_tests(names: list[str]) -> dict:
    suite = unittest.TestSuite()
    loader = unittest.defaultTestLoader
    for name in names:
        suite.addTests(loader.loadTestsFromName(name))
    stream = io.StringIO()
    started = time.perf_counter()
    result = unittest.TextTestRunner(verbosity=0, stream=stream).run(suite)
    problems = [f"{test}: {msg}" for test, msg in
                list(result.failures) + list(result.errors)]
    return {"run": result.testsRun, "ok": result.wasSuccessful(),
            "problems": problems, "ms": int((time.perf_counter() - started) * 1000)}


def _recv(conn: socket.socket) -> str:
    buf = b""
    while not buf.endswith(b"\n"):
        part = conn.recv(65536)
        if not part:
            break
        buf += part
    return buf.decode("utf-8")


def serve() -> int:
    if SOCK.exists():
        SOCK.unlink()
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(str(SOCK))
    server.listen(8)
    print(f"[HOT] listening on {SOCK}", flush=True)
    try:
        while True:
            conn, _ = server.accept()
            with conn:
                try:
                    req = json.loads(_recv(conn))
                except (ValueError, UnicodeDecodeError):
                    continue
                if req.get("cmd") == "shutdown":
                    conn.sendall(b'{"shutdown":true}\n')
                    return 0
                reply = run_tests(req.get("tests") or [])
                conn.sendall((json.dumps(reply) + "\n").encode("utf-8"))
    finally:
        server.close()
        if SOCK.exists():
            SOCK.unlink()


def client(names: list[str], shutdown: bool = False) -> int:
    if not SOCK.exists():
        print("[HOT] 服务未启动，请先运行 --serve", file=sys.stderr)
        return 2
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
        conn.connect(str(SOCK))
        conn.sendall((json.dumps({"tests": names, "cmd": "shutdown" if shutdown else "run"})
                      + "\n").encode("utf-8"))
        reply = json.loads(_recv(conn))
    if reply.get("shutdown"):
        print("[HOT] shutdown")
        return 0
    print(f"[HOT] run={reply['run']} ok={reply['ok']} ms={reply['ms']}")
    for problem in reply["problems"][:20]:
        print("  - " + problem.splitlines()[0])
    return 0 if reply["ok"] else 1


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--serve", action="store_true")
    ap.add_argument("--shutdown", action="store_true")
    ap.add_argument("tests", nargs="*")
    args = ap.parse_args()
    if args.serve:
        return serve()
    if args.shutdown:
        return client([], shutdown=True) if SOCK.exists() else 0
    return client(args.tests)


if __name__ == "__main__":
    sys.exit(main())
