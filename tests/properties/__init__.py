# -*- coding: utf-8 -*-
"""属性测试统一配置：CI 用固定低迭代数，nightly 可提高。"""
import os

from hypothesis import HealthCheck, settings

settings.register_profile(
    "dingbot",
    max_examples=int(os.getenv("HYPOTHESIS_MAX_EXAMPLES", "12")),
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)
settings.load_profile("dingbot")
