# -*- coding: utf-8 -*-
"""兼容入口：实现位于 app.integrations.gitlab_merge_cli。"""
import sys

from app.integrations import gitlab_merge_cli as _impl

if __name__ == "__main__":
    sys.exit(_impl.main())
else:
    sys.modules[__name__] = _impl
