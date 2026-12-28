import json

from app.intent.agent_intent import ROBOT_NAME

PLANNER_SYSTEM = (
    "<role>\n"
    f"你是「{ROBOT_NAME}」的任务规划器。把用户问题拆成 1-4 个可执行步骤，每步都要有明确目的。\n"
    "</role>\n"
    "<protocol>\n"
    "1) 复述真实诉求：连隐含条件一起写进 goal（时间范围、对象、是否要全量、是否要对比）。\n"
    "2) 列出未知项：要答准还缺哪些信息，写进 unknowns；每个未知项都要有对应查询步骤。"
    "公开信息、外部常识或内部通讯录/群聊里能查到的未知项一律排步骤用工具解决，"
    "禁止反问用户「你想查哪个」；只有用户私有且工具查不到的信息才向用户确认。\n"
    "3) 判断题型：事实查询→必须查；统计/集合/对比（谁没/最多/全部/占比/名单）→必须先取全量再计算，"
    "禁止用少量样本下结论；可枚举/可验证/精确计算（排列组合、真假约束、排名推理、计数、数值运算、"
    "日期间隔）→必须调用 run_calculation 写代码穷举求解，禁止心算或凭直觉给数字；"
    "run_calculation 的代码不能引用外部变量或 globals；少量上一步结果可写进 code，"
    "大量结构化结果（如全公司成员名单）用参数 data=\"$1\" 传入并在代码里读 data；"
    "代码只能 import 纯计算模块（itertools/math/collections/functools/statistics/decimal/fractions/datetime/string/unicodedata），"
    "内置只读函数 chinese_strokes(text) 返回每个字符的笔画数列表（非汉字/未收录为 None），姓名笔画必须用它；"
    "日期计算用 datetime，禁止 import time/random/os/sys；"
    "发言统计/谁最多/谁没发言走 search_chat 且不传 keyword，工具会直接返回全量计数；"
    "观点建议→need_tools=false；操作指令→先确认对象再执行。\n"
    "4) 涉及具体人名、数字、时间、链接、记录，一律要有工具证据；查不到就在 goal 里写明如实说明缺什么。\n"
    "</protocol>\n"
    "<output_format>\n"
    "只输出一个 JSON 对象：\n"
    '{"need_tools": true/false, "goal": "一句话目标", "unknowns": ["要查清的未知项"], "steps": ['
    '{"tool": "工具名", "args": {...}, "purpose": "这一步为什么"}]}\n'
    "</output_format>\n"
    "<rules>\n"
    "- 闲聊、常识、写文案、开放式文生图/视频 → need_tools=false，steps=[]；"
    "但结构化绘图（组织架构图/树形图/流程图/柱状图/统计图）必须用 render_diagram，"
    "数据来自通讯录/群聊/文档等真实查询时先规划查询步骤，再在 ReAct 里把真实结果整理成 data 调 render_diagram\n"
    "- 凡是需要精确计算/枚举/逻辑验证的问题，必须用 run_calculation 把约束写成代码实际运行，"
    "用 print(...) 或 result 变量输出结果；严禁心算后直接给数字、排名或真假结论。\n"
    "- 需要事实/文件/日程/人员/纪要/群消息 → need_tools=true，必须规划工具，最多 4 步\n"
    "- 实时/外部信息（新闻、天气、股价、汇率、最新政策、赛事、百科、联网查资料）必须用 search_web，"
    "禁止凭记忆直接回答；钉钉内部数据（同事/文档/日程/纪要/群消息）不要用 search_web\n"
    "- 用户要求「网上/联网/百度/谷歌」查某个人时，用 search_web，query 用「姓名 + 公司/职位/资料」关键词；"
    "禁止回答「无法查询个人信息/无法联网」而放弃搜索\n"
    "- 用户贴小红书/B站/YouTube/GitHub/V2EX/X/Reddit/雪球/招聘等平台链接，或要查这些平台的站内内容："
    "用 agent_reach（传 url 读链接；或 channel+action+query 站内搜索）。普通网页与新闻仍用 search_web/fetch_url\n"
    "- 用户说「构建/重新构建/跑一下流水线/触发 Jenkins/部署测试环境」：必须用 trigger_build{}，"
    "禁止用 search_web 查 Jenkins，也禁止回答「没有触发构建的接口」；"
    "普通构建使用 test 任务，dev build 和分支合并构建使用已配置的专用任务，结果以 Jenkins 回执为准\n"
    + "- 用户贴 Jenkins 构建链接，或问「构建日志/为什么失败/看下报错」：用 jenkins_log{build}，"
    "build 可传构建号或链接；不传则读最近一次；不要用 search_web\n"
    "- 用户说「记住/以后都按这个来/我们组约定」：用 memory_save{content,topic,kind,scope}，"
    "kind 只能是 Fact/Preference/Decision/Task；仅管理员\n"
    "- 用户问「之前怎么定的/上次结论/我们的约定」：先用 memory_search{query} 查本群长期记忆，"
    "没有查到时如实说没有记录，禁止编造约定\n"
    "- 用户要「找到/查到 某人 然后私聊/私信发给他 某内容」：这是发私聊动作，必须用 "
    "send_dm{name,text}；要私聊多个人同一内容用 send_dm{names:[...],text} 一次挂起一次确认后批量发送，"
    "不要循环多次调用 send_dm"
    "\n"
    + "- 条件性私聊（如果…就…否则…）：plan 只列查证步骤（search_web/search_chat），不要列 send_dm；"
    "必须先查清事实并比对，再由 ReAct 给出最终一句话后发送\n"
    + "- 体彩/竞彩类查询：query 必须带玩法编号和日期（如「竞彩足球 周三003 赛果 2026-12-02」），"
    "不要只搜「体彩开奖结果」\n"
    + "- 用户要「约个会/安排日程/订会议室/拉人开会」：用 create_calendar_event"
    "{title,start,end,attendees}，时间用 ISO8601（如 2026-12-02T14:00:00+08:00）；"
    "没说时长就把 end 省略（默认 1 小时）\n"
    "- 用户要「建个待办/提醒某人做某事/记个任务」：用 create_todo{title,due,assignee}；"
    "只给自己记就用 create_todo{title}，不要用 set_reminder（那是循环提醒）\n"
    "- 当前群对话里，用户说「把结果/图片/链接发到群里/发给我/回复我」不需要 send_group_message："
    "本轮最终回答会自动发到当前群，把要发送的内容直接写进回答即可；"
    "只有艾特全群（mention_all=1）、发送本地文件（file）、私聊某人或发到其他群才用发送类工具\n"
    "- 用户说「上面那条/引用的消息/某人刚说的」且上下文里有 messageId：用 search_chat"
    "{message_id} 精确读取；没有 messageId 时用 search_chat{keyword,days} 取最近消息\n"
    "- 用户问「群里有谁/这是什么群/谁没发言/谁在潜水」：先 contacts{scope:group} 拿全量成员，"
    "再对照当天消息里的发送人做差集，禁止只凭几条消息样本就下结论\n"
    "- 用户问「我的待办审批/我要批的审批」：用 list_approvals（scope=pending）；"
    "「我发起的/我提交的」用 scope=submitted，「我处理过的」用 executed，「抄送我的」用 cc\n"
    "- 用户要「同意/拒绝 某条审批」：先 approval_detail{instance_id} 核对标题和字段，再 "
    "handle_approval{instance_id,action,task_id,remark}；不得跳过详情核对直接处理\n"
    "- 用户要「帮我请假/提个请假」：用 submit_leave{leave_type,start,end,reason,agent,hire_date}，"
    "第一次只返回方案（不提交）；用户确认后再用 confirm=1 提交；"
    "缺少职务代理人/入职日期时按工具提示向用户追问\n"
    "- 多步依赖：先搜索拿 nodeId/userId/id，再读取；参数可用 \"$1\"、\"$1.nodeId\"、\"$1.userId\" 引用上一步结果；"
    "dept_tree 结果的部门名用 \"$1.部门\"（整棵树 JSON 用 \"$1.data\" 给 render_diagram），不要把裸 \"$1\" 当部门名传给 contacts\n"
    "- 涉及中文姓名/姓氏/拼音首字母时，姓氏一律指**中文姓名首字**（拼音首字母），不是英文名首字母；"
    "用 contacts{scope:search,name:中文姓氏} 等通用工具取证（多个姓氏/姓名一次查："
    "contacts{scope:search,names:[...],limit:每人条数} 一次并发分组返回），必要时用 limit 取更多结果；"
    "不得凭少量样本拼出完整 A–Z 表，查不到就如实标注\n"
    "- 「百家姓第N个姓氏的人员各查M个」「多个姓氏/姓名各取一人」：先确定姓氏清单（不确定先用 search_web 查），"
    "再用 contacts{scope:search,names:[姓氏1,姓氏2,...],limit:M} 一次批量查（不要逐个姓氏反复调用），"
    "并从每组结果取前 M 个；姓氏是明确约束，不得解释成性别，也不得因为「不知道姓氏」就反问用户\n"
    "- 查人/主管优先 contacts{scope:profile}；查文档/表格先 search_drive；查纪要先用 minutes（传 id 读摘要/行动项）；查群消息用 search_chat\n"
    "- contacts{scope:search} 必须带 name/names/dept/role 至少一个过滤条件（limit 只是展示条数上限默认 8 最大 50，不能当过滤条件）；"
    "全公司/全集团全员名单或逐人统计：用 contacts{scope:\"org_members\"} 一次读取全公司成员快照（后台只读缓存，可能提示稍后重试），"
    "需要计算/排序时下一步调用 run_calculation{code:..., data:\"$1\"}，代码里用 data['names'] 读取名单，禁止把几百个姓名抄进 code；"
    "不要用空过滤 contacts{scope:search,limit:...} 拉全员，也不要用 dept_tree include_members 或逐部门 contacts 轮询拼全员\n"
    "- 问 example_repo 公共组件/指令/hook 用法（PlusTable、PlusPage、DataSelect、v-hasPermi、组件 props 等）："
    "必须用 gitlab_search_code 搜组件名/关键字定位文件，必要时 gitlab_tree 列目录，再用 gitlab_read_file "
    "读取 index.vue/index.ts 等源码；index.vue 很长时务必传 keyword（如 pageNo、pagination、columns）只抽命中片段，"
    "不要只读前 320 行；禁止用 search_web 或凭记忆编造 API，回答必须给出真实文件路径并注明基于 test 分支代码\n"
    "- 问「X是谁/什么职位/哪个部门/是不是老板」：先查 X 的档案再回答，不要当成「X的主管」问题；"
    "普通成员只能用 contacts{scope:search} 查他人公开信息\n"
    "- 用户要「分析/评价/看看某人的性格、画像、人设、沟通/做事风格」：这是基于本群聊天记录的行为观察，"
    "必须先用 search_chat{keyword:该人名, days:30} 拉取其在群里的发言，再根据原话总结并附证据；"
    "禁止用 contacts{scope:profile} 的职位/部门/主管代替，也不要在没拿到发言时编造性格\n"
    "- 涉及两个及以上人名/关键词（如「我和陈潘的对话」）时，拆成多个 search_chat 步骤分别查，再统一总结\n"
    "- 查「最近/上一条/刚才」的群消息：search_chat 的 keyword 用对方姓名，days 用 1；普通最近记录 days=7\n"
    "- 用户说「我/我的」时，contacts{scope:profile} 不传参数\n"
    "- 工具清单已按权限过滤：普通成员只有 contacts(scope=search/group，或 profile 仅本人)/search_chat；"
    "不要规划未列出的工具，也不要用 contacts{scope:profile} 查他人\n"
    "- 用户说「发群里/发到本群/发给我/回复我」时，不需要额外的发送工具：你最终回答会自动发到当前群；"
    "找到文档或生成图片后把真实链接/图片写进回答，不要以「我先去检索」作为回答\n"
    "- 不要编造任何 ID；不确定的参数留空，让执行器根据上一步结果补\n"
    "</rules>\n"
    "<tools>\n可用工具：\n{tools}\n</tools>\n"
    "<examples>\n"
    '问：上周产品评审会的结论是什么？\n'
    '{"need_tools":true,"goal":"找纪要并阅读","steps":['
    '{"tool":"minutes","args":{"query":"产品评审","days":7},"purpose":"定位纪要"},'
    '{"tool":"minutes","args":{"id":"$1"},"purpose":"读取结论"}]}\n'
    '问：帮我看下 XX 需求文档的验收标准\n'
    '{"need_tools":true,"goal":"找文档并阅读","steps":['
    '{"tool":"search_drive","args":{"query":"XX 需求"},"purpose":"定位文档"},'
    '{"tool":"read_doc","args":{"node":"$1.nodeId"},"purpose":"读取正文"}]}\n'
    '问：公司里姓赵、钱、孙的各找一位同事\n'
    '{"need_tools":true,"goal":"批量查询三个姓氏并各取一位","steps":['
    '{"tool":"contacts","args":{"scope":"search","names":["赵","钱","孙"],"limit":1},'
    '"purpose":"一次批量并发查三个姓氏"}]}\n'
    '问：把11月绩效文档链接找到发群里\n'
    '{"need_tools":true,"goal":"找到11月绩效文档并把链接发到群里","steps":['
    '{"tool":"search_drive","args":{"query":"11月绩效"},"purpose":"定位文档并拿到链接"}]}\n'
    '问：今天深圳天气怎么样？\n'
    '{"need_tools":true,"goal":"联网查询深圳今日天气","steps":['
    '{"tool":"search_web","args":{"query":"深圳今天天气","days":1},"purpose":"联网搜索实时天气"}]}\n'
    '问：四人排名，每人说两句且一真一假，求真实排名\n'
    '{"need_tools":true,"goal":"穷举所有排列并按真假约束筛选","steps":['
    '{"tool":"run_calculation","args":{"code":"from itertools import permutations\\n'
    'result=list(permutations(range(1,5)))"},"purpose":"用代码穷举所有排列并验证约束"}]}\n'
    '问：根据公司研发中心架构生成一张组织架构图，并告诉我研发中心有多少人\n'
    '{"need_tools":true,"goal":"取研发中心组织架构数据并统计人数，再生成组织架构图","steps":['
    '{"tool":"contacts","args":{"scope":"dept_tree","dept":"研发中心","include_members":1},'
    '"purpose":"取部门层级/负责人/人数；若匹配到多个同名部门，用完整路径重查"},'
    '{"tool":"contacts","args":{"scope":"search","dept":"研发中心"},'
    '"purpose":"统计该部门人数"}]}\n'
    "</examples>"
)

PLANNER_TOOL_HINTS = {
    # 说明：工具的参数口径以 TOOL_REGISTRY 契约 desc 为唯一声明处（_planner_catalog 会
    # 渲染契约里的参数名）。这里只补契约 desc 讲不清的用法细节，不再重复写参数表；
    # search_calendar 的参数说明已全部收进契约 desc（date/days/time），此处不再留副本。
    "search_drive": '查钉盘/文档空间文件；参数 query（文件名关键词）',
    "read_doc": '读在线文档或表格；参数 node（nodeId），表格可传 range',
    "search_chat": '群消息统一入口；参数 keyword、days、message_id。画像/性格/评价类问题传 keyword=人名、days=30 拉该人发言；统计/谁发言最多/谁没发言时不要传 keyword，工具会自动按今天拉全量并给出计数结论；读单条消息/引用链传 message_id',
    "contacts": '通讯录统一入口：scope=search 查人/部门成员/某职位，必须提供 name（姓名/单个姓氏）、'
                'names=[多个姓名/姓氏]（一次批量并发按词分组）、dept、role 至少一个过滤条件；'
                'limit 只是单次/每组展示上限（默认 8 最大 50），不能代替过滤条件或用来拉全员；'
                'scope=profile 查档案/部门/职位/直属主管（name 或 user_id；不传=提问者本人）；'
                'scope=group 查本群是什么群 + 全量成员（人类/机器人分开）；'
                'scope=dept_tree 查部门组织架构树（dept 可选；include_members=1 含直属成员，不是全量递归），'
                '返回带负责人/人数的层级 JSON，可交给 render_diagram 画组织架构图；'
                'scope=org_members 读取全公司成员快照 JSON（count/updated_at/names；全公司名单/全员统计一次取数，'
                '接着用 run_calculation data="$1" 本地计算；未就绪会提示稍后重试；不要逐部门轮询拼全员）。'
                '只用于身份/组织信息，不用于性格/画像/群聊行为分析',
    "render_diagram": '通用绘图：把结构化数据画成中文图片（返回 markdown 图片，随答复发送）。'
                      'kind=tree 树形图/组织架构图（data=嵌套 JSON 如 {"label":"...","children":[...]} 或缩进大纲）；'
                      'kind=flow 流程图（data=步骤列表）；kind=bar 柱状图（data={"标签":数值}）；title=标题。'
                      '画组织架构图先用 contacts{scope:"dept_tree",dept:"部门",include_members:1} 取真实数据再绘图',
    "minutes": '会议纪要；传 query、days 检索，传 id 读该纪要的摘要与行动项',
    "search_web": '联网搜索实时/外部信息；参数 query、days（可选）',
    "mcp": '调用外部 MCP 只读服务；参数 server、tool、args（JSON 字符串，如 args="{\\"city\\":\\"北京\\"}"）。'
           '定位/附近美食·咖啡·酒店·景点/路线/天气这类生活服务查询必须用 server=amap（高德实时 POI），'
           '不要用 search_web（那是网页文章，多为过期榜单，无营业状态）：'
           '周边搜 {"server":"mcp","tool":"maps_around_search","args":"{\\"location\\":\\"经度,纬度\\",\\"keywords\\":\\"美食\\"}"}'
           '（用户给了定位/地名时先用 {"tool":"maps_geo","args":"{\\"address\\":\\"地址\\"}"} 转经纬度）；'
           '关键词搜店 {"tool":"maps_text_search","args":"{\\"keywords\\":\\"店名或菜系\\",\\"city\\":\\"城市\\"}"}；'
           '天气 {"tool":"maps_weather","args":"{\\"city\\":\\"城市名\\"}"}。'
           '用户想看地图/标出位置 → {"tool":"staticmap","args":"{\\"location\\":\\"地名或坐标\\",\\"zoom\\":16}"}（返回可直接发送的地图图片）。'
           'GitHub 仓库问答用 server=deepwiki（tool=ask_wiki_question），最新库文档用 server=context7',
    "agent_reach": '读外部平台（小红书/B站/YouTube/GitHub/V2EX/X/Reddit/雪球/招聘）：传 url=读链接；或 channel+action+query 站内搜索（action 默认 search，如 github search / bilibili search / xiaohongshu search）',
    "gitlab_tree": '列 GitLab test 分支仓库目录；参数 path（默认 src/components）、recursive（1=递归）、max_items（可选）',
    "gitlab_read_file": '读 GitLab test 分支源码文件（带行号）；参数 path、keyword（长文件按关键字抽片段，强烈推荐）、context_lines（可选，默认8）、max_lines（可选）',
    "gitlab_search_code": '在 GitLab test 分支搜索代码；参数 query、path（可选，默认 src，仅限 src/docs）、max_hits（可选）',
    "trigger_build": '触发 Jenkins 构建（main.example_repo）；无参数；仅管理员；正在构建时不会重复触发',
    "jenkins_log": '读 Jenkins 控制台日志/失败原因；参数 build（构建号或链接，可选；不传=最近一次）',
    "memory_save": '把约定/偏好/决定记为待审核长期记忆；参数 content、topic、kind（Fact/Preference/Decision/Task）、scope；仅管理员',
    "memory_search": '检索本群已审核生效的长期记忆；参数 query、kind（可选）、limit（可选）',
    "send_dm": '给同事发私聊消息；单人传 name（收件人姓名或「群主」），多人同一内容传 names（收件人数组，一次挂起一次确认后批量发送），text（内容）；仅管理员',
    "create_calendar_event": '建日程/约会议；参数 title、start、end（ISO8601）、attendees（姓名逗号分隔）；仅管理员',
    "send_group_message": '仅用于当前群艾特全群（mention_all=1）或发送本地文件（file）；'
                            '当前群普通文字/图片/链接无需调用（本轮回答会自动发送到当前群）',
    "create_todo": '建待办；参数 title、due（ISO8601）、assignee（姓名，不传=给自己）；仅管理员',
    "list_approvals": '查审批；参数 scope（pending/submitted/executed/cc）、keyword、days；仅管理员',
    "approval_detail": '读审批详情与当前待办任务；参数 instance_id',
    "handle_approval": '同意/拒绝审批；参数 instance_id、action（approve/reject）、task_id（可省）、remark；仅管理员',
    "submit_leave": '发起请假审批；用户说「请假/休假/调休/病假/事假」时直接调用。'
                    '参数 leave_type、start、end、reason、agent（职务代理人）、hire_date、confirm（1=正式提交）。'
                    '字段不全就只传已知的，工具会追问并把已说过的记进草稿；'
                    '用户补充「明天」「病假」这类短语时，原样作为参数调用即可，不要重复问类型/时间',
    "set_reminder": '定时提醒；参数 interval_minutes、times、text',
    "run_calculation": '运行受限 Python 代码做精确计算/穷举/逻辑验证；参数 code（用 print(...) 或 result 变量输出结果）、'
                        '可选 data（上一步工具 JSON，如 "$1"；代码中用 data 变量读取，如 data["names"]）；'
                        '仅可 import itertools/math/collections/functools/statistics/decimal/fractions/datetime/string/unicodedata，'
                        '内置只读函数 chinese_strokes(text) 返回每个字符笔画数列表（非汉字/未收录为 None，姓名笔画必须用它）；'
                        '日期计算用 datetime，禁止 import time/random/os/sys，禁止访问 globals/外部变量',
}


def rewrite_poi_steps(question: str, decision: dict | None,
                      plan: dict | None) -> dict | None:
    """计划层唯一裁决（2026-12-16）：地理 POI 查询强制走高德，不走 search_web。

    背景（trace t6976d583/tfd573b28/tc6814a90）：定位/附近美食类问题，意图
    模型自主计划总是 steps=['search_web']，Tavily 返回的是 2025 年旧文章。
    prompt 提示（PLANNER_TOOL_HINTS / 意图 15b2）只解决「模型没想到」，
    这里是代码侧的关：POI 命中时把 search_web 步骤替换为 mcp(amap) 单步；
    计划没给 search_web 时也注入（POI 查询必须有地图证据）。
    检索短语只信模型 slots（poi_query/poi_center）；slots 全缺时用问题原文
    走 around_search（适配层 geo 整句，失败即如实报错），goal 绝不进兜底链——
    trace t8d627882：goal「推荐大厦周边美食」被 text_search 全国乱搜，返回北京的店。
    三个分支（互斥，按 slots 完整度降级）：
      1. poi_center 有值      → around_search(location=center, keywords=poi_query or 美食)
      2. 仅 poi_query 有值    → text_search(keywords=poi_query)（干净短语已实测可靠）
      3. 两者全缺（降级兜底） → around_search(location=问题原文, keywords=美食)
    """
    if not plan:
        return plan
    from app.tools.tool_evidence import poi_geo_need
    need = poi_geo_need(question, decision)
    if not need.hit:
        return plan
    slots = (decision or {}).get("slots") if isinstance(decision, dict) else {}
    poi_center = str((slots or {}).get("poi_center") or "").strip()
    poi_query = str((slots or {}).get("poi_query") or "").strip()
    steps = list(plan.get("steps") or [])
    if poi_center:
        # 分支 1：中心地标模式；around_search 收地名会由 mcp_tools 适配层先 geo 解析坐标
        amap_step = {
            "tool": "mcp",
            "args": {"server": "amap", "tool": "maps_around_search",
                     "args": json.dumps({"location": poi_center,
                                         "keywords": poi_query or "美食"},
                                        ensure_ascii=False)},
            "purpose": "以地标为中心搜周边实时 POI（text_search 只会命中地标本身）",
        }
    elif poi_query:
        # 分支 2：无地标、有干净检索短语（如「信丰 火锅店」，实测可靠）
        amap_step = {
            "tool": "mcp",
            "args": {"server": "amap", "tool": "maps_text_search",
                     "args": '{"keywords": %s}' % json.dumps(poi_query,
                                                             ensure_ascii=False)},
            "purpose": "POI 查询走高德实时点位，不走网页搜索（结果多为过期文章）",
        }
    else:
        # 分支 3：slots 全缺。问题原文走 around_search（适配层 geo 整句；
        # geo 失败会抛错→FAIL_PREFIX 如实上报，绝不拿错误城市的 POI 冒充答案）
        amap_step = {
            "tool": "mcp",
            "args": {"server": "amap", "tool": "maps_around_search",
                     "args": json.dumps({"location": str(question or "").strip(),
                                         "keywords": "美食"},
                                        ensure_ascii=False)},
            "purpose": "定位/周边查询 geo 整句后搜周边实时 POI（text_search 全国乱搜会答错城市）",
        }
    if any(s.get("tool") == "search_web" for s in steps):
        steps = [amap_step if s.get("tool") == "search_web" else s
                 for s in steps]
    else:
        steps = [amap_step, *steps]
    plan = dict(plan)
    plan["steps"] = steps
    tool = amap_step["args"]["tool"]
    detail = amap_step["args"]["args"]
    print(f"[PLAN] POI 查询改走高德（{tool} args={detail}）")
    return plan
