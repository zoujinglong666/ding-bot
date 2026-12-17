# -*- coding: utf-8 -*-
"""命令行创建 GitLab 合并请求并输出可转发的链接。

用法：
    python -X utf8 -m app.integrations.gitlab_merge_cli
    python -X utf8 -m app.integrations.gitlab_merge_cli develop uat
"""
import argparse
import asyncio
import sys

from app.tools.gitlab_tools import create_merge_request


async def _run(args: argparse.Namespace) -> int:
    result = await create_merge_request(args.source, args.target, title=args.title)
    if not result.get("ok"):
        print(result.get("error", "未知错误"), file=sys.stderr)
        return 1
    if result.get("web_url"):
        print(result["web_url"])
    else:
        print(result.get("message", "合并请求已处理"))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="创建 GitLab 合并请求并输出链接")
    parser.add_argument("source", nargs="?", default=None, help="源分支，默认 develop")
    parser.add_argument("target", nargs="?", default=None, help="目标分支，默认 uat")
    parser.add_argument("--title", default=None, help="合并请求标题，默认取源分支最新提交标题")
    return asyncio.run(_run(parser.parse_args()))


if __name__ == "__main__":
    sys.exit(main())
