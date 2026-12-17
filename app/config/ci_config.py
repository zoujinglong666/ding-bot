# -*- coding: utf-8 -*-
"""CI 集成的共享默认值，避免多个模块重复硬编码同一套地址/项目/分支。"""
import os

GITLAB_BASE_URL = os.getenv("GITLAB_BASE_URL", "https://gitlab.dev.ctonetech.net").rstrip("/")
GITLAB_PROJECT = os.getenv("GITLAB_PROJECT", "ctmy_erp/ctmy_erp_vue").strip().strip("/")
GITLAB_BRANCH = os.getenv("GITLAB_BRANCH", "test").strip()
GITLAB_VERIFY = os.getenv("GITLAB_VERIFY", "1") != "0"
