# 证据化测试报告

- 用例总数：91
- PASS：87
- FAIL：0
- ERROR：0
- NOT_RUN：4

## 分类统计

| 类型 | PASS | FAIL | ERROR | NOT_RUN |
|---|---|---|---|---|
| integration-readonly | 9 | 0 | 0 | 0 |
| integration-write | 0 | 0 | 0 | 4 |
| unit | 78 | 0 | 0 | 0 |

## 逐用例预期 vs 实际

| # | 用例 | 类型 | 预期 | 实际 | 结果 | 耗时(ms) |
|---|---|---|---|---|---|---|
| 1 | mr_cmd_standard | unit | gitlab:mr:master-release:uat | gitlab:mr:master-release:uat | PASS | 0 |
| 2 | mr_cmd_variants | unit | ALL_OK | ALL_OK | PASS | 0 |
| 3 | mr_cmd_reject_ambiguous | unit | ALL_EMPTY | ALL_EMPTY | PASS | 0 |
| 4 | mr_create_success | unit | ok=True created=True | ok=True created=True url=https://gitlab.dev.ctonetech.net/ctmy_erp/ctmy_erp_vue/-/merge_requests/1717 title=fix(wms): 修 bug squash=False remove_source=False | PASS | 2 |
| 5 | mr_create_title_from_commit | unit | title=fix(wms): 修 bug | ok=True created=True url=https://gitlab.dev.ctonetech.net/ctmy_erp/ctmy_erp_vue/-/merge_requests/1717 title=fix(wms): 修 bug squash=False remove_source=False | PASS | 1 |
| 6 | mr_create_no_squash | unit | squash=False | ok=True created=True url=https://gitlab.dev.ctonetech.net/ctmy_erp/ctmy_erp_vue/-/merge_requests/1717 title=fix(wms): 修 bug squash=False remove_source=False | PASS | 1 |
| 7 | mr_create_keep_source_branch | unit | remove_source=False | ok=True created=True url=https://gitlab.dev.ctonetech.net/ctmy_erp/ctmy_erp_vue/-/merge_requests/1717 title=fix(wms): 修 bug squash=False remove_source=False | PASS | 1 |
| 8 | mr_reuse_existing | unit | duplicate=True | duplicate=True url=https://gitlab.dev.ctonetech.net/ctmy_erp/ctmy_erp_vue/-/merge_requests/1717 post_called=False | PASS | 2 |
| 9 | mr_reuse_no_post | unit | post_called=False | duplicate=True url=https://gitlab.dev.ctonetech.net/ctmy_erp/ctmy_erp_vue/-/merge_requests/1717 post_called=False | PASS | 2 |
| 10 | mr_no_diff | unit | no_changes=True | ok=True no_changes=True msg=master-release 与 uat 当前没有待合并差异，无需创建合并请求。 | PASS | 3 |
| 11 | mr_403_scope_hint | unit | api 权限 | ok=False error=无法创建合并请求：GitLab 返回 HTTP 403（insufficient_scope）（请确认 GITLAB_TOKEN 具备 api 权限） | PASS | 2 |
| 12 | mr_invalid_branch | unit | 分支名不合法 | ok=False error=分支名不合法，只允许字母、数字、点、下划线、斜杠和连字符。 | PASS | 0 |
| 13 | mr_same_branch | unit | 相同 | ok=False error=源分支和目标分支相同（uat），无需创建合并请求。 | PASS | 0 |
| 14 | mr_already_exists_recheck | unit | duplicate=True | duplicate=True url=https://gitlab.dev.ctonetech.net/ctmy_erp/ctmy_erp_vue/-/merge_requests/1717 | PASS | 3 |
| 15 | mr_title_override | unit | title=自定义标题 | title=自定义标题 | PASS | 1 |
| 16 | stats_intent_priority | unit | count_called=True | out=全量统计结果 count_called=True | PASS | 1 |
| 17 | stats_regex_fallback | unit | count_called=True | out=全量统计结果 count_called=True | PASS | 1 |
| 18 | stats_model_general_uses_rag | unit | rag_called=True | out=最近消息没有查到相关消息（如实告诉用户：没有记录，不要编造） rag_called=True | PASS | 1 |
| 19 | stats_exclude_bots | unit | biubiubiu | 【统计口径】2026-12-05 00:00—20:49，本群人类成员发言共 3 条；机器人消息已排除。 【发言人计数】邹京龙 2 条、赖福彬 1 条 【发言最多】邹京龙（2 条）。 【未发言成员】叶智强 请直接按上述统计回答；不要沿用上一次答案，也不要说只有一条，除非计数表就是这么写的。 | PASS | 1 |
| 20 | stats_exclude_bot_alias | unit | biubiu 1 条 | 【统计口径】2026-12-05 00:00—20:49，本群人类成员发言共 3 条；机器人消息已排除。 【发言人计数】邹京龙 2 条、赖福彬 1 条 【发言最多】邹京龙（2 条）。 【未发言成员】叶智强 请直接按上述统计回答；不要沿用上一次答案，也不要说只有一条，除非计数表就是这么写的。 | PASS | 2 |
| 21 | stats_exclude_yesterday | unit | 叶智强 1 条 | 【统计口径】2026-12-05 00:00—20:49，本群人类成员发言共 3 条；机器人消息已排除。 【发言人计数】邹京龙 2 条、赖福彬 1 条 【发言最多】邹京龙（2 条）。 【未发言成员】叶智强 请直接按上述统计回答；不要沿用上一次答案，也不要说只有一条，除非计数表就是这么写的。 | PASS | 1 |
| 22 | stats_count_correct | unit | 邹京龙 2 条 | 【统计口径】2026-12-05 00:00—20:49，本群人类成员发言共 3 条；机器人消息已排除。 【发言人计数】邹京龙 2 条、赖福彬 1 条 【发言最多】邹京龙（2 条）。 【未发言成员】叶智强 请直接按上述统计回答；不要沿用上一次答案，也不要说只有一条，除非计数表就是这么写的。 | PASS | 2 |
| 23 | stats_top_speaker | unit | 发言最多】邹京龙（2 条） | 【统计口径】2026-12-05 00:00—20:49，本群人类成员发言共 3 条；机器人消息已排除。 【发言人计数】邹京龙 2 条、赖福彬 1 条 【发言最多】邹京龙（2 条）。 【未发言成员】叶智强 请直接按上述统计回答；不要沿用上一次答案，也不要说只有一条，除非计数表就是这么写的。 | PASS | 2 |
| 24 | stats_prompt_registered | unit | speaker_stats=True time_of_day=True speaker_stats_allowed=True speaker_stats_tools=True | speaker_stats=True time_of_day=True speaker_stats_allowed=True speaker_stats_tools=True | PASS | 0 |
| 25 | greet_intent_night | unit | 早安 | 晚上好呀～今晚，记得好好放松 🌙 | PASS | 4 |
| 26 | greet_intent_night_result | unit | 晚上好呀 | 晚上好呀～今晚，记得好好放松 🌙 | PASS | 4 |
| 27 | greet_intent_morning | unit | 晚安 | 早上好呀，今早好好休息 ☀️ | PASS | 5 |
| 28 | greet_intent_morning_result | unit | 早上好呀 | 早上好呀，今早好好休息 ☀️ | PASS | 4 |
| 29 | greet_regex_fallback | unit | 晚上好 | 晚上好呀～今晚 🌙 | PASS | 5 |
| 30 | greet_neutral_unchanged | unit | 早安呀，今天也要开心 | 早安呀，今天也要开心 | PASS | 0 |
| 31 | greet_night_wins | unit | 晚上好 | 晚上好！今晚加油 🌙 | PASS | 4 |
| 32 | greet_intent_overrides_regex | unit | 早上好呀 | 早上好呀，今早好好休息 ☀️ | PASS | 4 |
| 33 | history_roles | unit | roles=system,user | roles=system,user | PASS | 13 |
| 34 | history_no_stale_prefix | unit | （历史回答，仅供参考，非事实来源） | 【历史对话·仅供理解指代，不是事实依据，禁止照抄】 群友：旧问题 助手：旧答案 【历史对话结束】  测试用户 问：新问题 | PASS | 1 |
| 35 | msgid_first_true | unit | True | True | PASS | 0 |
| 36 | msgid_second_false | unit | False | False | PASS | 0 |
| 37 | catchup_enqueues_missed | unit | 1 | 1 | PASS | 9 |
| 38 | catchup_skips_duplicate | unit | 0 | 0 | PASS | 2 |
| 39 | catchup_ignores_non_mention | unit | 0 | 0 | PASS | 1 |
| 40 | sandbox_globals_actionable | unit | 不能访问外部变量 | CalculationError: 计算代码不能访问外部变量或 globals；请把上一步工具结果里的数字/名单原样写进 code 再计算 | PASS | 0 |
| 41 | sandbox_normal_calc | unit | 2 | 2 | PASS | 0 |
| 42 | cli_success | unit | exit=0 | exit=0 stdout=https://gitlab.dev.ctonetech.net/ctmy_erp/ctmy_erp_vue/-/merge_requests/1717 | PASS | 5 |
| 43 | cli_success_url | unit | https://gitlab.dev.ctonetech.net/ctmy_erp/ctmy_erp_vue/-/merge_requests/1717 | exit=0 stdout=https://gitlab.dev.ctonetech.net/ctmy_erp/ctmy_erp_vue/-/merge_requests/1717 | PASS | 5 |
| 44 | cli_error | unit | exit=1 | exit=1 stderr=no token | PASS | 7 |
| 45 | real_gitlab_mr_query | integration-readonly | iid=1717 | iid=1717 state=opened source=master-release target=uat url=https://gitlab.dev.ctonetech.net/ctmy_erp/ctmy_erp_vue/-/merge_requests/1717 | PASS | 147 |
| 46 | real_group_roster | integration-readonly | ok=True | ok=True humans=['Carter（邹京龙）', 'Felix（赖福彬）'] bots=['AI小钉', 'biu++', '智能小助手2'] | PASS | 3275 |
| 47 | real_dws_message_count | integration-readonly | count= | count=200 first=2026-12-05 20:15:11 | PASS | 4245 |
| 48 | real_dws_message_nonempty | integration-readonly | count=0 | count=200 first=2026-12-05 20:15:11 | PASS | 4216 |
| 49 | real_stats_tool | integration-readonly | 【发言最多】 | 【统计口径】2026-12-05 00:00—20:50，本群人类成员发言共 5 条；机器人消息已排除。 【发言人计数】邹京龙 4 条、赖福彬 1 条 【发言最多】邹京龙（4 条）。 请直接按上述统计回答；不要沿用上一次答案，也不要说只有一条，除非计数表就是这么写的。 | PASS | 4898 |
| 50 | real_llm_intent_speaker_stats | integration-readonly | intent=speaker_stats | source=llm intent=speaker_stats conf=0.95 goal=统计今天本群已发言成员的发言条数并给出排名 | PASS | 5798 |
| 51 | real_llm_intent_night_greeting | integration-readonly | time_of_day=night | source=llm intent=chitchat time_of_day=night conf=0.95 | PASS | 3335 |
| 52 | prompt_structure | unit | ALL_PRESENT | ALL_PRESENT | PASS | 0 |
| 53 | intent_plan_ok | unit | need_tools=True tools=['search_chat'] args={'days': 1} | need_tools=True tools=['search_chat'] args={'days': 1} | PASS | 0 |
| 54 | intent_plan_reject_write | unit | None | None | PASS | 0 |
| 55 | intent_plan_reject_unknown | unit | None | None | PASS | 0 |
| 56 | intent_plan_reject_not_allowed | unit | None | None | PASS | 0 |
| 57 | run_plan_intent_decision | unit | obs=1 ctx_intent=speaker_stats | obs=1 ctx_intent=speaker_stats | PASS | 6 |
| 58 | norm_evidence_filters_fabricated | unit | evidence=1 | evidence=1 conf=0.95 next=commit | PASS | 0 |
| 59 | norm_evidence_keeps_valid | unit | conf=0.95 | evidence=1 conf=0.95 next=commit | PASS | 0 |
| 60 | norm_confidence_cap | unit | conf=0.5 | conf=0.5 next=commit | PASS | 0 |
| 61 | norm_low_conf_downgrade | unit | next=ask_clarify | next=ask_clarify need_clarify=True q=能补充一下具体对象或范围吗？ | PASS | 0 |
| 62 | norm_low_conf_need_clarify | unit | need_clarify=True | next=ask_clarify need_clarify=True q=能补充一下具体对象或范围吗？ | PASS | 0 |
| 63 | norm_invalid_next_action | unit | next=commit | next=commit | PASS | 0 |
| 64 | norm_full_fields | unit | reasoning=True sub=1 competing=1 plan=1 amb=multi_intent | reasoning=True sub=1 competing=1 plan=1 amb=multi_intent | PASS | 0 |
| 65 | real_llm_intent_evidence | integration-readonly | evidence=1 | source=llm intent=speaker_stats evidence=1 next=commit competing=1 conf=0.95 | PASS | 0 |
| 66 | real_llm_intent_next_action | integration-readonly | next=commit | source=llm intent=speaker_stats evidence=1 next=commit competing=1 conf=0.95 | PASS | 0 |
| 67 | route_vector_accept | unit | accepted=True intent=speaker_stats | accepted=True intent=speaker_stats score=1.0 margin=0.55 reason=accepted | PASS | 0 |
| 68 | route_vector_scope_guard | unit | accepted=False | accepted=False reason=below_threshold intent=speaker_stats | PASS | 0 |
| 69 | route_org_scope_all_rejected | unit | accepted=0 | accepted=0 scope_conflict=2 total=4 | PASS | 0 |
| 70 | route_org_scope_guard_live | unit | scope_conflict= | accepted=0 scope_conflict=2 total=4 | PASS | 0 |
| 71 | route_vector_write_reject | unit | accepted=False | accepted=False reason=below_threshold | PASS | 0 |
| 72 | route_vector_ambiguous | unit | accepted=False | accepted=False reason=margin_too_small | PASS | 0 |
| 73 | route_vector_unknown | unit | accepted=False | accepted=False reason=no_examples | PASS | 0 |
| 74 | eval_vector_no_wrong_accept | unit | wrong_accept=0 | wrong_accept=0 min_precision=1.0 abstain_ok=22 problems=0 | PASS | 21 |
| 75 | eval_vector_precision | unit | min_precision=1.0 | wrong_accept=0 min_precision=1.0 abstain_ok=22 problems=0 | PASS | 18 |
| 76 | eval_vector_gate_pass | unit | problems=0 | wrong_accept=0 min_precision=1.0 abstain_ok=22 problems=0 | PASS | 14 |
| 77 | calib_llm_no_evidence_cap | unit | score=0.5 | score=0.5 band=low clarify=True | PASS | 0 |
| 78 | calib_vector_uses_similarity | unit | score=0.82 band=mid | score=0.82 band=mid | PASS | 0 |
| 79 | calib_route_disagree_cap | unit | score=0.6 | score=0.6 band=mid | PASS | 0 |
| 80 | calib_two_candidates_clarify | unit | clarify=True | score=0.6 clarify=True candidates=['speaker_stats', 'unspoken'] | PASS | 0 |
| 81 | calib_candidates_listed | unit | candidates=['speaker_stats', 'unspoken'] | score=0.6 clarify=True candidates=['speaker_stats', 'unspoken'] | PASS | 0 |
| 82 | handoff_cap_reached | unit | True | True | PASS | 9 |
| 83 | handoff_reset_clears | unit | False | False | PASS | 4 |
| 84 | question_repeat_cap | unit | True | True | PASS | 0 |
| 85 | route_clarify_registers | unit | ok=True options=['统计谁发言最多', '找出没发言的人'] biz=biz-1 replied=True | ok=True options=['统计谁发言最多', '找出没发言的人'] biz=biz-1 replied=True | PASS | 9 |
| 86 | route_clarify_sends | unit | replied=True | ok=True options=['统计谁发言最多', '找出没发言的人'] biz=biz-1 replied=True | PASS | 6 |
| 87 | intent_from_route_shape | unit | source=vector intent=speaker_stats scope=group shape=list next=commit evidence=0 | source=vector intent=speaker_stats scope=group shape=list next=commit evidence=0 | PASS | 0 |
| 88 | notrun_real_mr_create | integration-write | 未执行 | 未执行：会在 GitLab 真实创建 MR，属于写操作，本次不执行，未验证 | NOT_RUN | 0 |
| 89 | notrun_real_group_send | integration-write | 未执行 | 未执行：会向真实群发送消息打扰他人，本次不执行，未验证 | NOT_RUN | 0 |
| 90 | notrun_real_jenkins_build | integration-write | 未执行 | 未执行：会触发真实构建流水线，本次不执行，未验证 | NOT_RUN | 0 |
| 91 | notrun_real_card_callback | integration-write | 未执行 | 未执行：需要真人在钉钉点击卡片，本次不执行，未验证 | NOT_RUN | 0 |

## 未验证项（未执行，不计入通过）

- notrun_real_mr_create：未执行：会在 GitLab 真实创建 MR，属于写操作，本次不执行，未验证
- notrun_real_group_send：未执行：会向真实群发送消息打扰他人，本次不执行，未验证
- notrun_real_jenkins_build：未执行：会触发真实构建流水线，本次不执行，未验证
- notrun_real_card_callback：未执行：需要真人在钉钉点击卡片，本次不执行，未验证