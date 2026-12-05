# 证据化测试报告

- 用例总数：124
- PASS：120
- FAIL：0
- ERROR：0
- NOT_RUN：4

## 分类统计

| 类型 | PASS | FAIL | ERROR | NOT_RUN |
|---|---|---|---|---|
| integration-readonly | 9 | 0 | 0 | 0 |
| integration-write | 0 | 0 | 0 | 4 |
| unit | 111 | 0 | 0 | 0 |

## 逐用例预期 vs 实际

| # | 用例 | 类型 | 预期 | 实际 | 结果 | 耗时(ms) |
|---|---|---|---|---|---|---|
| 1 | mr_cmd_standard | unit | gitlab:mr:master-release:uat | gitlab:mr:master-release:uat | PASS | 1 |
| 2 | mr_cmd_variants | unit | ALL_OK | ALL_OK | PASS | 0 |
| 3 | mr_cmd_reject_ambiguous | unit | ALL_EMPTY | ALL_EMPTY | PASS | 0 |
| 4 | mr_create_success | unit | ok=True created=True | ok=True created=True url=https://gitlab.dev.ctonetech.net/ctmy_erp/ctmy_erp_vue/-/merge_requests/1717 title=fix(wms): 修 bug squash=False remove_source=False | PASS | 4 |
| 5 | mr_create_title_from_commit | unit | title=fix(wms): 修 bug | ok=True created=True url=https://gitlab.dev.ctonetech.net/ctmy_erp/ctmy_erp_vue/-/merge_requests/1717 title=fix(wms): 修 bug squash=False remove_source=False | PASS | 2 |
| 6 | mr_create_no_squash | unit | squash=False | ok=True created=True url=https://gitlab.dev.ctonetech.net/ctmy_erp/ctmy_erp_vue/-/merge_requests/1717 title=fix(wms): 修 bug squash=False remove_source=False | PASS | 2 |
| 7 | mr_create_keep_source_branch | unit | remove_source=False | ok=True created=True url=https://gitlab.dev.ctonetech.net/ctmy_erp/ctmy_erp_vue/-/merge_requests/1717 title=fix(wms): 修 bug squash=False remove_source=False | PASS | 2 |
| 8 | mr_reuse_existing | unit | duplicate=True | duplicate=True url=https://gitlab.dev.ctonetech.net/ctmy_erp/ctmy_erp_vue/-/merge_requests/1717 post_called=False | PASS | 1 |
| 9 | mr_reuse_no_post | unit | post_called=False | duplicate=True url=https://gitlab.dev.ctonetech.net/ctmy_erp/ctmy_erp_vue/-/merge_requests/1717 post_called=False | PASS | 1 |
| 10 | mr_no_diff | unit | no_changes=True | ok=True no_changes=True msg=master-release 与 uat 当前没有待合并差异，无需创建合并请求。 | PASS | 1 |
| 11 | mr_403_scope_hint | unit | api 权限 | ok=False error=无法创建合并请求：GitLab 返回 HTTP 403（insufficient_scope）（请确认 GITLAB_TOKEN 具备 api 权限） | PASS | 1 |
| 12 | mr_invalid_branch | unit | 分支名不合法 | ok=False error=分支名不合法，只允许字母、数字、点、下划线、斜杠和连字符。 | PASS | 0 |
| 13 | mr_same_branch | unit | 相同 | ok=False error=源分支和目标分支相同（uat），无需创建合并请求。 | PASS | 0 |
| 14 | mr_already_exists_recheck | unit | duplicate=True | duplicate=True url=https://gitlab.dev.ctonetech.net/ctmy_erp/ctmy_erp_vue/-/merge_requests/1717 | PASS | 1 |
| 15 | mr_title_override | unit | title=自定义标题 | title=自定义标题 | PASS | 1 |
| 16 | stats_intent_priority | unit | count_called=True | out=全量统计结果 count_called=True | PASS | 0 |
| 17 | stats_regex_fallback | unit | count_called=True | out=全量统计结果 count_called=True | PASS | 0 |
| 18 | stats_model_general_uses_rag | unit | rag_called=True | out=最近消息没有查到相关消息（如实告诉用户：没有记录，不要编造） rag_called=True | PASS | 0 |
| 19 | stats_exclude_bots | unit | abcabcabc | 【统计口径】2026-12-05（今天）00:00—22:28，本群人类成员发言共 3 条；机器人消息已排除。 【发言人计数】邹京龙 2 条、赖福彬 1 条 【发言最多】邹京龙（2 条）。 【未发言成员】叶智强 请直接按上述统计回答；不要沿用上一次答案，也不要说只有一条，除非计数表就是这么写的。 | PASS | 1 |
| 20 | stats_exclude_bot_alias | unit | abcabc 1 条 | 【统计口径】2026-12-05（今天）00:00—22:28，本群人类成员发言共 3 条；机器人消息已排除。 【发言人计数】邹京龙 2 条、赖福彬 1 条 【发言最多】邹京龙（2 条）。 【未发言成员】叶智强 请直接按上述统计回答；不要沿用上一次答案，也不要说只有一条，除非计数表就是这么写的。 | PASS | 2 |
| 21 | stats_exclude_yesterday | unit | 叶智强 1 条 | 【统计口径】2026-12-05（今天）00:00—22:28，本群人类成员发言共 3 条；机器人消息已排除。 【发言人计数】邹京龙 2 条、赖福彬 1 条 【发言最多】邹京龙（2 条）。 【未发言成员】叶智强 请直接按上述统计回答；不要沿用上一次答案，也不要说只有一条，除非计数表就是这么写的。 | PASS | 2 |
| 22 | stats_count_correct | unit | 邹京龙 2 条 | 【统计口径】2026-12-05（今天）00:00—22:28，本群人类成员发言共 3 条；机器人消息已排除。 【发言人计数】邹京龙 2 条、赖福彬 1 条 【发言最多】邹京龙（2 条）。 【未发言成员】叶智强 请直接按上述统计回答；不要沿用上一次答案，也不要说只有一条，除非计数表就是这么写的。 | PASS | 2 |
| 23 | stats_top_speaker | unit | 发言最多】邹京龙（2 条） | 【统计口径】2026-12-05（今天）00:00—22:28，本群人类成员发言共 3 条；机器人消息已排除。 【发言人计数】邹京龙 2 条、赖福彬 1 条 【发言最多】邹京龙（2 条）。 【未发言成员】叶智强 请直接按上述统计回答；不要沿用上一次答案，也不要说只有一条，除非计数表就是这么写的。 | PASS | 3 |
| 24 | stats_prompt_registered | unit | speaker_stats=True time_of_day=True speaker_stats_allowed=True speaker_stats_tools=True | speaker_stats=True time_of_day=True speaker_stats_allowed=True speaker_stats_tools=True | PASS | 0 |
| 25 | greet_intent_night | unit | 早安 | 晚上好呀～今晚，记得好好放松 🌙 | PASS | 0 |
| 26 | greet_intent_night_result | unit | 晚上好呀 | 晚上好呀～今晚，记得好好放松 🌙 | PASS | 0 |
| 27 | greet_intent_morning | unit | 晚安 | 早上好呀，今早好好休息 ☀️ | PASS | 0 |
| 28 | greet_intent_morning_result | unit | 早上好呀 | 早上好呀，今早好好休息 ☀️ | PASS | 0 |
| 29 | greet_regex_fallback | unit | 晚上好 | 晚上好呀～今晚 🌙 | PASS | 0 |
| 30 | greet_neutral_unchanged | unit | 早安呀，今天也要开心 | 早安呀，今天也要开心 | PASS | 0 |
| 31 | greet_night_wins | unit | 晚上好 | 晚上好！今晚加油 🌙 | PASS | 0 |
| 32 | greet_intent_overrides_regex | unit | 早上好呀 | 早上好呀，今早好好休息 ☀️ | PASS | 0 |
| 33 | history_roles | unit | roles=system,user | roles=system,user | PASS | 5 |
| 34 | history_no_stale_prefix | unit | （历史回答，仅供参考，非事实来源） | 【历史对话·仅供理解指代，不是事实依据，禁止照抄】 群友：旧问题 助手：旧答案 【历史对话结束】  测试用户 问：新问题 | PASS | 1 |
| 35 | msgid_first_true | unit | True | True | PASS | 0 |
| 36 | msgid_second_false | unit | False | False | PASS | 0 |
| 37 | catchup_enqueues_missed | unit | 1 | 1 | PASS | 3 |
| 38 | catchup_skips_duplicate | unit | 0 | 0 | PASS | 2 |
| 39 | catchup_ignores_non_mention | unit | 0 | 0 | PASS | 1 |
| 40 | sandbox_globals_actionable | unit | 不能访问外部变量 | CalculationError: 计算代码不能访问外部变量或 globals；请把上一步工具结果里的数字/名单原样写进 code 再计算 | PASS | 0 |
| 41 | sandbox_normal_calc | unit | 2 | 2 | PASS | 0 |
| 42 | cli_success | unit | exit=0 | exit=0 stdout=https://gitlab.dev.ctonetech.net/ctmy_erp/ctmy_erp_vue/-/merge_requests/1717 | PASS | 1 |
| 43 | cli_success_url | unit | https://gitlab.dev.ctonetech.net/ctmy_erp/ctmy_erp_vue/-/merge_requests/1717 | exit=0 stdout=https://gitlab.dev.ctonetech.net/ctmy_erp/ctmy_erp_vue/-/merge_requests/1717 | PASS | 1 |
| 44 | cli_error | unit | exit=1 | exit=1 stderr=no token | PASS | 1 |
| 45 | real_gitlab_mr_query | integration-readonly | iid=1717 | iid=1717 state=opened source=master-release target=uat url=https://gitlab.dev.ctonetech.net/ctmy_erp/ctmy_erp_vue/-/merge_requests/1717 | PASS | 156 |
| 46 | real_group_roster | integration-readonly | ok=True | ok=True humans=2 bots=3 | PASS | 3590 |
| 47 | real_dws_message_count | integration-readonly | count= | count=200 first=2026-12-05 21:15:09 | PASS | 4256 |
| 48 | real_dws_message_nonempty | integration-readonly | count=0 | count=200 first=2026-12-05 21:15:09 | PASS | 4298 |
| 49 | real_stats_tool | integration-readonly | 【发言最多】 | 【统计口径】2026-12-05（今天）00:00—22:28，本群人类成员发言共 7 条；机器人消息已排除。 【发言人计数】邹京龙 6 条、赖福彬 1 条 【发言最多】邹京龙（6 条）。 请直接按上述统计回答；不要沿用上一次答案，也不要说只有一条，除非计数表就是这么写的。 | PASS | 5431 |
| 50 | real_llm_intent_speaker_stats | integration-readonly | intent=speaker_stats | source=llm intent=speaker_stats conf=0.95 goal=统计今天（2026-12-05）本群所有成员的发言条数，并找出发言最多的人或排名。 | PASS | 3688 |
| 51 | real_llm_intent_night_greeting | integration-readonly | time_of_day=night | source=llm intent=chitchat time_of_day=night conf=0.95 | PASS | 2954 |
| 52 | prompt_structure | unit | ALL_PRESENT | ALL_PRESENT | PASS | 0 |
| 53 | intent_plan_ok | unit | need_tools=True tools=['search_chat'] args={'days': 1} | need_tools=True tools=['search_chat'] args={'days': 1} | PASS | 0 |
| 54 | intent_plan_reject_write | unit | None | None | PASS | 0 |
| 55 | intent_plan_reject_unknown | unit | None | None | PASS | 0 |
| 56 | intent_plan_reject_not_allowed | unit | None | None | PASS | 0 |
| 57 | run_plan_intent_decision | unit | obs=1 ctx_intent=speaker_stats | obs=1 ctx_intent=speaker_stats | PASS | 2 |
| 58 | norm_evidence_filters_fabricated | unit | evidence=1 | evidence=1 conf=0.95 next=commit | PASS | 0 |
| 59 | norm_evidence_keeps_valid | unit | conf=0.95 | evidence=1 conf=0.95 next=commit | PASS | 0 |
| 60 | norm_confidence_cap | unit | conf=0.5 | conf=0.5 next=commit | PASS | 0 |
| 61 | norm_low_conf_downgrade | unit | next=ask_clarify | next=ask_clarify need_clarify=True q=能补充一下具体对象或范围吗？ | PASS | 0 |
| 62 | norm_low_conf_need_clarify | unit | need_clarify=True | next=ask_clarify need_clarify=True q=能补充一下具体对象或范围吗？ | PASS | 0 |
| 63 | norm_invalid_next_action | unit | next=commit | next=commit | PASS | 0 |
| 64 | norm_full_fields | unit | reasoning=True sub=1 competing=1 plan=1 amb=multi_intent | reasoning=True sub=1 competing=1 plan=1 amb=multi_intent | PASS | 0 |
| 65 | real_llm_intent_evidence | integration-readonly | evidence=1 | source=llm intent=speaker_stats evidence=1 next=commit competing=1 conf=0.95 | PASS | 1 |
| 66 | real_llm_intent_next_action | integration-readonly | next=commit | source=llm intent=speaker_stats evidence=1 next=commit competing=1 conf=0.95 | PASS | 0 |
| 67 | route_vector_accept | unit | accepted=True intent=speaker_stats | accepted=True intent=speaker_stats score=1.0 margin=0.55 reason=accepted | PASS | 0 |
| 68 | route_vector_scope_guard | unit | accepted=False | accepted=False reason=scope_conflict intent=speaker_stats | PASS | 713 |
| 69 | route_org_scope_all_rejected | unit | accepted=0 | accepted=0 scope_conflict=4 total=4 | PASS | 20 |
| 70 | route_org_scope_guard_live | unit | scope_conflict= | accepted=0 scope_conflict=4 total=4 | PASS | 14 |
| 71 | route_vector_write_reject | unit | accepted=False | accepted=False reason=below_threshold | PASS | 2 |
| 72 | route_vector_ambiguous | unit | accepted=False | accepted=False reason=ambiguous | PASS | 6 |
| 73 | route_vector_unknown | unit | accepted=False | accepted=False reason=below_threshold | PASS | 6 |
| 74 | eval_vector_no_wrong_accept | unit | wrong_accept=0 | wrong_accept=0 min_precision=1.0 abstain_ok=22 problems=0 | PASS | 139 |
| 75 | eval_vector_precision | unit | min_precision=1.0 | wrong_accept=0 min_precision=1.0 abstain_ok=22 problems=0 | PASS | 82 |
| 76 | eval_vector_gate_pass | unit | problems=0 | wrong_accept=0 min_precision=1.0 abstain_ok=22 problems=0 | PASS | 81 |
| 77 | calib_llm_no_evidence_cap | unit | score=0.5 | score=0.5 band=low clarify=True | PASS | 0 |
| 78 | calib_vector_uses_similarity | unit | score=0.82 band=mid | score=0.82 band=mid | PASS | 0 |
| 79 | calib_route_disagree_cap | unit | score=0.6 | score=0.6 band=mid | PASS | 0 |
| 80 | calib_two_candidates_clarify | unit | clarify=True | score=0.6 clarify=True candidates=['speaker_stats', 'unspoken'] | PASS | 0 |
| 81 | calib_candidates_listed | unit | candidates=['speaker_stats', 'unspoken'] | score=0.6 clarify=True candidates=['speaker_stats', 'unspoken'] | PASS | 0 |
| 82 | handoff_cap_reached | unit | True | True | PASS | 0 |
| 83 | handoff_reset_clears | unit | False | False | PASS | 0 |
| 84 | question_repeat_cap | unit | True | True | PASS | 0 |
| 85 | route_clarify_registers | unit | ok=True options=['统计谁发言最多', '找出没发言的人'] biz=biz-1 replied=True | ok=True options=['统计谁发言最多', '找出没发言的人'] biz=biz-1 replied=True | PASS | 2 |
| 86 | route_clarify_sends | unit | replied=True | ok=True options=['统计谁发言最多', '找出没发言的人'] biz=biz-1 replied=True | PASS | 3 |
| 87 | intent_from_route_shape | unit | source=vector intent=speaker_stats scope=group shape=list next=commit evidence=0 | source=vector intent=speaker_stats scope=group shape=list next=commit evidence=0 | PASS | 0 |
| 88 | route_dept_scope_guard | unit | accepted=False | accepted=False reason=dept_conflict intent=whole_org | PASS | 3 |
| 89 | route_dept_scope_reason | unit | reason=dept_conflict | accepted=False reason=dept_conflict intent=whole_org | PASS | 2 |
| 90 | embed_backend_active | unit | available=True | backend=local available=True | PASS | 0 |
| 91 | embed_paraphrase_recall | unit | hits=16/16 | hits=16/16 backends=['local', 'ngram'] | PASS | 94 |
| 92 | embed_paraphrase_uses_embedding | unit | 'local' | hits=16/16 backends=['local', 'ngram'] | PASS | 42 |
| 93 | embed_paraphrase_no_wrong_accept | unit | wrong_accept=0/5 | wrong_accept=0/5 | PASS | 31 |
| 94 | embed_fallback_no_wrong_accept | unit | wrong_accept=0 | wrong_accept=0 base_accepted=True base_backend=ngram para_accepted=False | PASS | 12 |
| 95 | embed_fallback_ngram | unit | base_backend=ngram | wrong_accept=0 base_accepted=True base_backend=ngram para_accepted=False | PASS | 5 |
| 96 | embed_fallback_still_routes | unit | base_accepted=True | wrong_accept=0 base_accepted=True base_backend=ngram para_accepted=False | PASS | 5 |
| 97 | embed_fallback_loses_paraphrase | unit | para_accepted=False | wrong_accept=0 base_accepted=True base_backend=ngram para_accepted=False | PASS | 5 |
| 98 | rate_limit_daily_reset_wait | unit | fixed=True no_primary_block=True | wait=60 fixed=True no_primary_block=True | PASS | 0 |
| 99 | gateway_backup_cooldown_isolated | unit | backup_cooling=True primary_cooling=False before=False | backup_cooling=True primary_cooling=False before=False | PASS | 0 |
| 100 | gateway_backup_ordinary_short | unit | cooling=True | cooling=True | PASS | 0 |
| 101 | rate_limit_ordinary_cooldown | unit | wait=60 expected=60 | wait=60 expected=60 | PASS | 0 |
| 102 | redpacket_gate_blocks_speaker_stats | unit | gate=False source=vector intent=speaker_stats | gate=False source=vector intent=speaker_stats | PASS | 0 |
| 103 | fast_path_vector_blocks_wrong | unit | blocked=['group_owner', 'redpacket', 'top_leader', 'unspoken', 'whole_org'] | blocked=['group_owner', 'redpacket', 'top_leader', 'unspoken', 'whole_org'] | PASS | 0 |
| 104 | fast_path_matrix_consistent | unit | mismatch=0 [] | mismatch=0 [] | PASS | 0 |
| 105 | trusted_source_unified | unit | mismatch=0 [] | mismatch=0 [] | PASS | 0 |
| 106 | scope_self_cue_fixed | unit | mismatch=0 [] | mismatch=0 [] | PASS | 289 |
| 107 | count_speakers_day_offset | unit | mismatch=0 [] | mismatch=0 [] | PASS | 0 |
| 108 | search_chat_cache_isolated | unit | unique=3/3 | unique=3/3 | PASS | 0 |
| 109 | route_slots_not_empty | unit | empty=0 [] | empty=0 [] | PASS | 1 |
| 110 | jenkins_log_owner_only | unit | in_owner_only=True denied=True | in_owner_only=True denied=True | PASS | 0 |
| 111 | sandbox_format_blocked | unit | mismatch=0 [] | mismatch=0 [] | PASS | 1 |
| 112 | guard_normalization | unit | bypassed=0 [] | bypassed=0 [] | PASS | 0 |
| 113 | embedding_recovers | unit | after_fail=none | after_fail=none after_retry=local | PASS | 250 |
| 114 | embedding_recovers_after_retry | unit | after_retry=local | after_fail=none after_retry=local | PASS | 255 |
| 115 | product_link_gate | unit | mismatch=0 [] | mismatch=0 [] | PASS | 0 |
| 116 | route_not_blocking | unit | to_thread=True | to_thread=True | PASS | 2 |
| 117 | log_store_async | unit | async=True | per_item_us=0.9 async=True | PASS | 783 |
| 118 | timeout_no_duplicate | unit | empty=False sent=True cleaned=True worker_guard=True | empty=False sent=True cleaned=True worker_guard=True | PASS | 2 |
| 119 | bot_identity_auto | unit | hardcoded=False roster_ok=True meta_ok=True alias_ok=True | hardcoded=False roster_ok=True meta_ok=True alias_ok=True count=5 | PASS | 0 |
| 120 | bot_stats_excludes_bots | unit | roster=True meta=True | roster=True meta=True | PASS | 0 |
| 121 | notrun_real_mr_create | integration-write | 未执行 | 未执行：会在 GitLab 真实创建 MR，属于写操作，本次不执行，未验证 | NOT_RUN | 0 |
| 122 | notrun_real_group_send | integration-write | 未执行 | 未执行：会向真实群发送消息打扰他人，本次不执行，未验证 | NOT_RUN | 0 |
| 123 | notrun_real_jenkins_build | integration-write | 未执行 | 未执行：会触发真实构建流水线，本次不执行，未验证 | NOT_RUN | 0 |
| 124 | notrun_real_card_callback | integration-write | 未执行 | 未执行：需要真人在钉钉点击卡片，本次不执行，未验证 | NOT_RUN | 0 |

## 未验证项（未执行，不计入通过）

- notrun_real_mr_create：未执行：会在 GitLab 真实创建 MR，属于写操作，本次不执行，未验证
- notrun_real_group_send：未执行：会向真实群发送消息打扰他人，本次不执行，未验证
- notrun_real_jenkins_build：未执行：会触发真实构建流水线，本次不执行，未验证
- notrun_real_card_callback：未执行：需要真人在钉钉点击卡片，本次不执行，未验证