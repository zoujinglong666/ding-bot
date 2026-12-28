import difflib
import os
import re

from app.agent_core.casual_chat import BANTER_RE, CASUAL_MODES, SOCIAL_GREETING_RE
from app.agent_core.capabilities import resolve_capability
from app.agent_core.conversation_session import normalize_session_control
from app.agent_core.semantic_labels import SemanticPattern, classify, is_mention_all_request
from app.agent_core.intent_layer import INTENT_TOOLS, has_external_scope
from app.agent_core.common.words import (
    BAD_NAME_CHARS, EXEC_TITLE_EXCLUDE, EXEC_TITLE_INCLUDE,
    GENERIC_STOPWORDS, PERSON_GENERIC_WORDS, PRONOUN_WORDS,
)
from app.agent_core.query_fragments import (
    ORG_SUFFIX_RE, extract_fragments, merge_into_slots,
)
from app.agent_core.intent_contract import (
    apply_intent_contract, decide_gate, invents_filter, prompt_version,
    quotes_only, shadow_line,
)
from app.agent_core.intent_exemplars import ALLOWED_INTENTS
from app.agent_core.intent_source import is_trusted_source
from app.agent_core.spec import TaskSpec
from app.agent_core.member_kind import normalize_member_kind
from app.integrations.dws_client import (
    _strip_highlight,
)
from app.config.group_config import DEFAULT_ROBOT_NAME, ROBOT_NAMES


# 机器人身份与别名统一来自 groups.json（或兼容 .env）；按长度倒序匹配，避免短名截断长名
ROBOT_NAME = ROBOT_NAMES[0] if ROBOT_NAMES else os.getenv("ROBOT_NAME", DEFAULT_ROBOT_NAME)
ROBOT_NAME_ALIASES = list(ROBOT_NAMES) or [ROBOT_NAME]


# 触发词：群里消息包含它即视为提问
MENTION = f"@{ROBOT_NAME}"


def _compile_mention_re(names: list[str]) -> re.Pattern:
    aliases = [name for name in names if name]
    return re.compile(
        r"@(?:" + "|".join(re.escape(name) for name in
                           sorted(aliases, key=len, reverse=True)) + r")"
    )


MENTION_RE = _compile_mention_re(ROBOT_NAME_ALIASES)


def is_robot_mention(text: str) -> bool:
    """文本是否 @ 了任一已配置群的机器人（含带数字后缀的别名）。"""
    return bool(MENTION_RE.search(text or ""))


def _search_tokens(kw: str) -> list[str]:
    """把「张永帅 Wing 花名 昵称」拆成可匹配的词，去掉"花名/昵称"这类泛词"""
    parts = re.split(r"[\s,，、/|;；]+", str(kw or ""))
    tokens: list[str] = []
    for p in parts:
        p = p.strip().strip("'\"“”‘’")
        if p and p not in GENERIC_STOPWORDS and p not in tokens:
            tokens.append(p)
    return tokens


def _query_candidates(text: str) -> list[str]:
    """整串优先，再按实体词长度倒序；最多 3 个候选，供搜人/纪要/审批降级重试"""
    raw = _name_query(str(text or "").strip())
    if not raw:
        return []
    toks = [t for t in _search_tokens(raw) if t != raw]
    toks.sort(key=len, reverse=True)
    return list(dict.fromkeys([raw] + toks))[:3]


def _asks_about_self(q: str) -> bool:
    """用户是否在问「你之前说过/你预测过」——语义判别，不枚举问法。"""
    return classify(str(q or ""), "self_history", min_score=0.55,
                    default="no").label == "yes"


def _name_variants(raw: str) -> set[str]:
    """昵称的本人姓名候选：全名、括号内姓名、括号前花名（兼容 Alice（李四））"""
    raw = str(raw or "").strip()
    variants = {raw} if raw else set()
    m = re.search(r"[（(]([^（）()]+)[）)]", raw)
    if m:
        variants.add(m.group(1).strip())
    base = re.split(r"[（(]", raw)[0].strip()
    if base:
        variants.add(base)
    return {v for v in variants if v}


def _ngrams(text: str) -> set[str]:
    grams: set[str] = set()
    for token in re.findall(r"[\u4e00-\u9fa5A-Za-z0-9]+", (text or "").lower()):
        if len(token) <= 2:
            grams.add(token)
        else:
            grams.update(token[i:i + 2] for i in range(len(token) - 1))
    return grams


def _parse_json_obj(text: str) -> dict | None:
    """统一走 app.agent_core.json_extract（与 speak_gate/relevance 同一口径）。"""
    from app.agent_core.json_extract import extract_json_obj
    return extract_json_obj(text)


# 外部诉求的唯一口径在 app.agent_core.intent_layer.has_external_scope；
# 这里只剩「引用消息取最后一行」这一层输入清洗，不再另维护一份词表。
def _looks_like_web_search(question: str) -> bool:
    q = (question or "").strip()
    if q.startswith("[引用"):
        q = _ask_text(q)
    return has_external_scope(q)


def _web_query(question: str) -> str:
    """把「去网上查一下王五的资料」清洗成检索词「王五」"""
    t = (question or "").strip()
    t = re.sub(
        r"(?:请|帮我|帮忙|麻烦|你)?(?:去|在)?"
        r"(?:网上|联网|上网|网络上|网络|百度|谷歌|google|bing|必应|浏览器)"
        r"(?:上|搜|搜索|搜一搜|查|查询|找|看|一下|一查|一搜)*",
        " ", t, flags=re.I)
    t = re.sub(r"(?:去|帮我看看|看看|查一下|查查|搜一下|搜搜|找一下|找找|查|搜|找)", " ", t)
    t = re.sub(r"(的资料|的信息|的情况|的简介|简介|介绍|是谁|是什么|怎么样|如何)$", " ", t)
    t = re.sub(r"\s+", " ", t).strip(" 的，。？！?!,.;、")
    return (t or (question or "").strip())[:60]


# 语义识别统一交给 classify_intent_llm；规则层只保留安全/权限/执行约束，不再猜语义。


# 人员/汇报线意图（走确定性通讯录查询，禁止 LLM 直接编造人名）
SELF_LEADER_RE = re.compile(r"我(?:的)?(?:直属)?(?:主管|上级|领导|老板|上司|部门负责人|汇报线)")
OTHER_LEADER_RE = re.compile(
    r"(?:查一下|查查|请问|帮我查)?\s*([\u4e00-\u9fa5A-Za-z·（）()]{2,10})\s*的\s*"
    r"(?:直属)?(?:主管|上级|领导|老板|上司|部门负责人|汇报线)")
# 「周九上司是谁」这种省略「的」的口语；只认上司/汇报线，避免把
# 「研发中心负责人」这类岗位+部门短语误判成汇报线查询。
OTHER_LEADER_BARE_RE = re.compile(
    r"([\u4e00-\u9fa5A-Za-z·（）()]{2,8})\s*(?:上司|汇报线)\s*(?:是谁|是哪位|是哪个|是啥|呢)?")
PROFILE_RE = re.compile(
    r"(?:查一下|查查|请问|帮我查|帮我看看)?\s*([\u4e00-\u9fa5A-Za-z·（）()]{2,10}?)\s*"
    r"(?:是谁|是什么人|是干什么的|是什么职位|是什么岗位|什么职位|什么岗位|"
    r"哪个部门|什么部门|的部门是哪个|的部门是什么|在哪个部门|"
    r"是不是(?:老板|领导|主管|负责人|高管|高层|管理层)|"
    r"是(?:老板|领导|主管|负责人|高管|高层|管理层)吗)")
# 泛词/人名排除词来自 app.agent_core.common.words（唯一定义处），本模块不再自带副本。


def _plausible_person_name(name: str) -> bool:
    """姓名/花名合法性校验，防止把「是不是」这类词当成人名去查档案"""
    name = (name or "").strip()
    if not name or len(name) > 20:
        return False
    if any(ch in BAD_NAME_CHARS for ch in name):
        return False
    if name in PERSON_GENERIC_WORDS or name in PRONOUN_WORDS:
        return False
    if name.startswith(("部门", "公司", "团队", "这个", "那个", "老板", "领导", "主管", "上级")):
        return False
    return bool(re.fullmatch(r"[\u4e00-\u9fa5A-Za-z·（）()]{2,20}", name))
# 闲聊相关的三份正则统一由 app.agent_core.casual_chat 定义，本模块只引用，
# 避免「寒暄词表」和「吐槽词表」在两处各维护一半后判据漂移。
CHITCHAT_RE = SOCIAL_GREETING_RE
CREATIVE_RE = SemanticPattern("image_request", ("yes",), min_score=0.55)
# 社交表达：吐槽/调侃/玩笑/轻松评价。这类请求要的是情绪表达，不是查档案；
# 机制层据此禁止 search_contact/user_detail，避免模型误判后拿人名搜通讯录当素材。
SOCIAL_EXPRESSION_RE = BANTER_RE


def _planner_needed(question: str) -> bool:
    """闲聊/画图/视频不需要规划，省掉一次 LLM 往返"""
    q = (question or "").strip()
    if not q:
        return False
    if CHITCHAT_RE.match(q):
        return False
    return not CREATIVE_RE.search(q)


# 职位查询：只保留「疑问句式 + 岗位短语」的结构语法，不再枚举岗位词。
# 具体岗位由模型 slots 给出；规则层兜底只负责把问句里的名词片段切出来，
# 再用真实职位索引/通讯录验证。新增岗位不需要改这里。
_ROLE_PHRASE = r"[\u4e00-\u9fa5A-Za-z/·][\u4e00-\u9fa5A-Za-z0-9/·]{1,19}"
# 口语里「哪」常被打成「那」（有那几个 / 那几位），两者必须等价。
_ROLE_Q_WHO = re.compile(
    r"(?:谁是|哪位是|(?:哪|那)几位是|(?:哪|那)些人是|有(?:哪|那)些人?(?:是)?"
    r"|有(?:哪|那)几个|有(?:哪|那)几位|有谁(?:是)?)\s*(" + _ROLE_PHRASE + r")")
# 语序反过来：「产品经理有哪几位 / 有哪几个UI设计师」——岗位在前，问人在后
_ROLE_Q_POST = re.compile(
    r"(" + _ROLE_PHRASE + r")\s*(?:有(?:哪|那)几位|有(?:哪|那)几个"
    r"|有(?:哪|那)几位人?|有(?:哪|那)些人?|有谁)")
# 「谁在做运维 / 谁负责招聘」
_ROLE_Q_ACT = re.compile(r"谁在(?:做|负责|干|管)\s*(" + _ROLE_PHRASE + r")")
_ROLE_Q_IS = re.compile(
    r"(?:^|[，。；\s]|帮我查一下|查一下|请问|公司|我们|咱们|集团)\s*("
    + _ROLE_PHRASE + r")\s*(?:是谁|是(?:哪|那)位|是(?:哪|那)几位|有谁"
    r"|有(?:哪|那)些人?|都是谁|分别是谁)")
# 「我们部门的运维」里的「部门的」是定语，不是岗位名。
# 只剥「部门+的」这种组合，避免把「部门经理」误剥成「经理」。
_ROLE_DEPT_PREFIX_RE = re.compile(r"^(?:我们|本|我所在|咱们)?\s*部门(?:里|中)?的\s*")
# 组织后缀表只在 query_fragments 一处维护（2026-12-23 收敛，原为逐字相同的第二份）。


def _clean_role_name(role: str) -> str:
    """去掉岗位名前的部门定语，返回干净岗位词。"""
    value = _ROLE_DEPT_PREFIX_RE.sub("", str(role or "").strip()).strip("的 ")
    return re.sub(r"^(?:男|女)", "", value).strip()


def _valid_role_phrase(role: str) -> bool:
    """岗位短语必须是名词片段；部门名（部/中心/组）交给 dept 链路。"""
    value = str(role or "").strip()
    if len(value) < 2 or len(value) > 20:
        return False
    if ORG_SUFFIX_RE.search(value):
        return False
    return True


def _extract_role_count_query(question: str) -> tuple[str, str]:
    """识别「数量 + [男/女] + 岗位」：返回 (岗位, 性别)。

    片段切分由 `query_fragments` 统一完成；这里不再维护岗位词表。
    """
    q = (question or "").strip()
    if not q or len(q) > 60:
        return "", ""
    # 「我们部门的运维有哪几个」问的是子部门，不是岗位人数，交给 dept 链路
    if _SELF_DEPT_SUB_RE.search(q):
        return "", ""
    frags = extract_fragments(q)
    if frags.ask_shape not in ("count", "both"):
        return "", ""
    role = _clean_role_name(frags.role)
    if not _valid_role_phrase(role):
        return "", ""
    return role[:20], frags.gender


def _extract_role_query(question: str) -> str:
    """识别职位查询，返回岗位关键词；主管/汇报线问题由 leader 路由优先处理"""
    q = (question or "").strip()
    if not q or len(q) > 60:
        return ""
    if SELF_LEADER_RE.search(q) or OTHER_LEADER_RE.search(q):
        return ""
    if _SELF_DEPT_SUB_RE.search(q):
        return ""
    m = _ROLE_Q_WHO.search(q) or _ROLE_Q_POST.search(q) or _ROLE_Q_ACT.search(q) \
        or _ROLE_Q_IS.search(q)
    if m:
        role = _clean_role_name(m.group(1))
        if _valid_role_phrase(role):
            return role[:20]
    role = _clean_role_name(extract_fragments(q).role)
    return role[:20] if _valid_role_phrase(role) else ""


# 高管/管理层是「职位类别」，不是某个具体岗位名；必须按职位口径筛选，不能把助理算进去
# 词表来自 app.agent_core.common.words（唯一定义处）；高管类的判定正则由内容语义层
# 自行编译（content_semantics._TITLE_CLASS_RE），本模块不再持有第二份。
_TITLE_RANK = (("董事长", 0), ("副董事长", 1), ("总裁", 2), ("副总裁", 3),
               ("总经理", 4), ("副总经理", 5), ("CEO", 6), ("CTO", 7),
               ("CFO", 8), ("COO", 9), ("总监", 10))


def _title_is_top(title: str) -> bool:
    """董事长/总裁/总经理级：老板口径；助理、秘书一律不算"""
    t = _strip_highlight(title)
    if not t or any(x in t for x in ("助理", "秘书")):
        return False
    return any(k in t for k in ("董事长", "总裁", "总经理", "CEO", "创始人", "副总裁"))


def _title_is_executive(title: str) -> bool:
    """高管口径：先排除助理/秘书/专员/主管，再匹配董事长/总经理/总监等"""
    t = _strip_highlight(title)
    if not t or any(x in t for x in EXEC_TITLE_EXCLUDE):
        return False
    tl = t.lower()
    return any(k.lower() in tl for k in EXEC_TITLE_INCLUDE)


def _title_rank(title: str) -> int:
    for k, rank in _TITLE_RANK:
        if k in (title or ""):
            return rank
    return 99


# 部门成员查询：「行政部有哪些人 / 前端组的成员 / 运维组有哪几个」
# 口语「那」与「哪」等价（用户实际打的是「有那几个」）。
_DEPT_MEMBERS_RE = re.compile(
    r"(?:查一下|查查|请问|帮我查|帮我看看)?\s*"
    r"([\u4e00-\u9fa5A-Za-z0-9·（）()\-_/]{2,60}?(?:部|部门|中心|组|科|室))\s*"
    r"(?:有(?:(?:哪|那)些|谁|多少(?:个)?人|几(?:个)?人|(?:哪|那)几个|(?:哪|那)几位)"
    r"|的?成员|的人|人员|都有谁|都有(?:哪|那)些人)")
# 「我们部门的运维有哪几个」：问的是自己部门下的子部门（运维组），不是岗位人数。
# 与「我们部门有几个运维」区分——后者数量在前，问岗位人数，仍由 role 链路处理。
_SELF_DEPT_SUB_RE = re.compile(
    r"(?:我们|本|我所在|咱们)?\s*部门(?:里|中)?的\s*(?!男|女)([^\s的，。？?]{2,20}?)\s*"
    r"有\s*(?:哪|那)\s*几\s*(?:个|位)?\s*(?:人|成员)?")
# 汇报关系判断：「王五是不是我的上级 / 我是不是王五的上级」
_RELATION_RE = re.compile(
    r"([\u4e00-\u9fa5A-Za-z·（）()]{2,10}?)\s*(?:是不是|是|算不算)\s*"
    r"(?:我|你|他|她)(?:的)?\s*(?:直属)?(?:上级|主管|领导|下属|老板)")
_RELATION_RE2 = re.compile(
    r"(?:我|你|他|她)\s*(?:是不是|是|算不算)\s*"
    r"([\u4e00-\u9fa5A-Za-z·（）()]{2,10}?)\s*(?:的)?\s*(?:直属)?(?:上级|主管|领导|下属|老板)")
# 2026-12-23：第三人称对第三人称（「赵六是不是王五的上司」）原走 _RELATION_RE3，
# 该正则已无任何引用（模型化的 relationship 意图接管了这类问法），删除死代码。


def _extract_dept_query(question: str) -> str:
    """识别部门成员查询，返回部门名；不是部门查询返回空串"""
    q = (question or "").strip()
    # 先判「我们部门的X有哪几个」：X 是子部门名，交给部门解析做模糊匹配
    # （通讯录里「运维」搜得到「运维组」），不要当成岗位去筛职位。
    sub = _SELF_DEPT_SUB_RE.search(q)
    if sub:
        name = sub.group(1).strip()
        if name and name not in ("人", "成员", "员工", "同事"):
            return name[:60]
    m = _DEPT_MEMBERS_RE.search(q)
    if not m:
        return ""
    dept = m.group(1).strip()
    # 「数据信息中心部门」这种口语，去掉多余的“部门”，保留真实层级名
    dept = re.sub(r"(部|中心|组|科|室)部门$", r"\1", dept)
    if dept in ("部门", "中心", "组", "科", "室"):
        return ""
    return dept[:60]


_SEQ_TASK_RE = re.compile(r"^(.{2,80}?)\s*(?:再|然后|接着)\s*(.{2,80}?)$")
_TASK_ACTION_RE = re.compile(
    r"(查|找|检索|搜索|分析|总结|整理|生成|画|写|列出|统计|计算|预测|做|制作|给|"
    r"分别是|是哪|有哪些|都有谁)")
# 第二段明确引用第一段的「他们/这些/上面」时，即使没写「再/然后」也是两个诉求
_TASK_DEPEND_RE = re.compile(r"(根据|基于|按|结合|用|参考)?\s*(他们|她们|它们|这些|那些|上面|刚才|前面|前述|其)")


def _fallback_multi_tasks(question: str) -> list[str]:
    """模型意图 JSON 不可用时，识别明确的多任务结构，避免整条消息被单点处理吞掉。"""
    q = MENTION_RE.sub(" ", question or "").strip()
    q = re.sub(r"^(?:先|首先)\s*", "", q)
    if not q:
        return []
    if re.search(r"(?:^|\s)\d+[.、)]\s*\S", q):
        parts = [p.strip(" ，,。；;！!？?")
                 for p in re.split(r"(?:^|\s)\d+[.、)]\s*", q) if p.strip()]
        if len(parts) >= 2:
            return [p[:120] for p in parts]
    def _two_tasks(first: str, second: str) -> bool:
        return (len(first) >= 2 and len(second) >= 2
                and bool(_TASK_ACTION_RE.search(first))
                and bool(_TASK_ACTION_RE.search(second))
                and bool(_TASK_DEPEND_RE.search(second)))

    m = _SEQ_TASK_RE.match(q)
    if m:
        first = m.group(1).strip(" ，,。；;！!？?")
        second = m.group(2).strip(" ，,。；;！!？?")
        if _two_tasks(first, second):
            return [first[:120], second[:120]]
        return []
    # 模型常把「查名单 按姓氏写歌」这类空格分隔的两个诉求丢给单点规划器；
    # 后一段明确依赖前一段（他们/这些/上面）时才拆，普通带空格的单问不拆。
    parts = [p.strip(" ，,。；;！!？?") for p in re.split(r"\s+", q) if p.strip()]
    if len(parts) == 2 and _two_tasks(parts[0], parts[1]):
        return [p[:120] for p in parts]
    return []


def _looks_like_contact_query(q: str) -> bool:
    """是否在问联系方式：语义判别，不维护联系方式名词/人称线索词表。"""
    return classify(str(q or ""), "contact_query", min_score=0.55,
                    default="no").label == "yes"


# 规则层置信度：由评测集实测精度换算，不再手写 0.92/0.95/0.98。
# 取值 = Laplace 平滑精度 (tp+1)/(tp+fp+2)：样本越少越保守，避免 12 条全中的
# 意图被写成 1.0 而跳过范围冲突澄清。生成/校验见 evals/measure_rule_confidence.py
# 与 evals/check_confidence.py（CI 会拦截「改了规则却没同步置信度」）。
RULE_CONFIDENCE: dict[str, float] = {
    # 由 evals/measure_rule_confidence.py 实测生成，勿手改
    "contact_info": 0.73,
    "dept_members": 0.89,
    "group_members": 0.88,
    "leader": 0.6,
    "person_profile": 0.92,
    "role_members": 0.35,
    # 已交给模型/专用流程，规则集不再产出，保留默认值即可
    "executives": 0.93,
    "relationship": 0.93,
    "self_attribute": 0.92,
    "multi_task": 0.9,
    "web_search": 0.95,
    "document_qa": 0.9,
}
# 不在规则层评测集里（依赖模型/专用流程），不参与「死配置」对账
UNMEASURED_RULE_INTENTS = frozenset(
    {"multi_task", "web_search", "document_qa",
     "executives", "relationship", "self_attribute"})
# 表里没有的意图一律按「未实测」处理，不冒充高置信。
_DEFAULT_RULE_CONFIDENCE = 0.7


def _rule_conf(intent: str) -> float:
    """取规则层实测置信度；未实测的意图走保守默认。"""
    return RULE_CONFIDENCE.get(intent, _DEFAULT_RULE_CONFIDENCE)


ABSTAIN_INTENT = "abstain"
ABSTAIN_CLARIFY = "这次我没太把握，能不能补充一下具体对象或范围？"
# 弃权的两个一等状态：模型链路失败（不知道）与来源不可信且真没认出来（没听懂）。
# 状态只在 mark_abstain 一处赋值，下游统一读 clarify_question，不再各自判来源。
ABSTAIN_MODEL_ERROR = "model_error"
ABSTAIN_UNRECOGNIZED = "unrecognized"


def abstain_notice(kind: str, reason: str = "") -> str:
    """弃权话术唯一生成点：模型失败如实说明原因；真没听懂才问范围。"""
    if kind == ABSTAIN_MODEL_ERROR:
        detail = str(reason or "模型服务异常")
        return f"模型服务这次异常（{detail}），暂时无法理解你的问题，请稍后再试或换个说法。"
    return ABSTAIN_CLARIFY

# 只有「模型自报的事实依据」缺失时才压低置信度。开放问题/闲聊本身不需要
# 逐字引用原文；旧逻辑一律压到 0.5，导致 knowledge/general 被误挂澄清卡。
_EVIDENCE_BOUND_INTENTS = frozenset({
    "person_profile", "role_members", "dept_members", "executives",
    "leader", "relationship", "self_attribute", "contact_info",
    "document_qa", "code_qa", "build",
})


def mark_abstain(result: dict, *, model_error: str = "") -> dict:
    """把「不可信来源的 general 兜底」升级为带原因的显式弃权。

    规则层的 general 只是「没认出来」，不是用户真的想聊开放话题。以前它
    在 LLM 失败/限流时被当成有效意图送进工具链，模型会从全量只读工具里
    随便挑一个查，答非所问且用户看不出机器人其实没理解。这里把它变成
    一等状态：need_clarify + 最小澄清问句，下游统一不进工具链。
    可信来源（llm/vector）给出的 general 是模型主动选择，不改写。

    2026-12-12：来源维度分离。model_error 非空表示「模型链路失败，我们不知道」，
    标 abstain_kind=model_error 并如实说明原因；否则才是「真没听懂」
    （abstain_kind=unrecognized）。两种状态都只在这里赋值，下游读同一字段。
    """
    out = dict(result or {})
    if str(out.get("intent") or "") != "general":
        return out
    if is_trusted_source(out.get("source")):
        return out
    kind = ABSTAIN_MODEL_ERROR if str(model_error or "").strip() else ABSTAIN_UNRECOGNIZED
    out["intent"] = ABSTAIN_INTENT
    out["confidence"] = 0.0
    out["next_action"] = "ask_clarify"
    out["need_clarify"] = True
    out["abstain_kind"] = kind
    out["abstain_reason"] = str(model_error or "")
    out["clarify_question"] = abstain_notice(kind, str(model_error or ""))
    out["plan"] = []
    return out


def classify_intent(question: str, sender: str = "", sender_id: str = "") -> dict:
    """统一意图层：规则初判 → 关键词片段补全槽位 → 交给处理器。

    规则只负责高置信快路径；复合条件（部门×岗位×性别×询问形态）在模型失败/
    超时/向量入口时由 query_fragments 做受控兜底，正常模型路径的 answer_shape/
    gender/role 一律由模型 slots 给出（prompt 不注入规则片段，合并也不回填这些
    语义槽位；边界由黄金用例 rule_layer_is_fallback_only 钉死）。
    """
    out = _classify_intent_base(question, sender, sender_id)
    try:
        frags = extract_fragments(question)
    except (TypeError, ValueError, re.error):  # 片段抽取绝不能拖垮意图层
        return out
    intent = str(out.get("intent") or "")
    # 规则层没认出来（general），但片段已经凑齐「岗位/性别 + 询问形态」时，
    # 直接升级成人员查询：复合句（男产品经理有多少位）不该白跑一轮模型。
    if intent == "general" and frags.ask_shape and (frags.role or frags.gender):
        intent = "role_members"
        out["intent"] = intent
        out["confidence"] = _rule_conf(intent)
        out["source"] = "rule"
    slots = out.get("slots")
    if isinstance(slots, dict):
        merge_into_slots(slots, frags, intent)
    return out


def _classify_intent_base(question: str, sender: str = "", sender_id: str = "") -> dict:
    """规则层的原始初判（不含片段补全），保持既有快路径行为不变。"""
    q = (question or "").strip()
    if not q:
        return {"intent": "general", "slots": {}, "confidence": 0.0, "source": "empty"}
    if q.startswith("[引用"):
        q = _ask_text(q)
    tasks = _fallback_multi_tasks(q)
    if len(tasks) >= 2:
        return {"intent": "multi_task", "slots": {"subtasks": tasks},
                "confidence": _rule_conf("multi_task"), "source": "rule"}
    # 联网/文档/画像/关系这类语义交给模型：实测这些问句模型全部能判对并给出正确工具，
    # 规则层再按关键词抢答只会把开放问题带偏。
    if (re.search(r"(群里|本群|当前群|这个群).{0,8}(几人|几个人|多少人|人数|有谁|成员)", q)
            and not re.search(r"(没发言|潜水|未冒泡|红包)", q)):
        return {"intent": "group_members", "slots": {},
                "confidence": _rule_conf("group_members"), "source": "rule"}
    # 联系方式先于职位集合：「高管的联系电话」问的是联系方式，不是高管名单
    if _looks_like_contact_query(q):
        return {"intent": "contact_info", "slots": {},
                "confidence": _rule_conf("contact_info"), "source": "rule"}
    if SELF_LEADER_RE.search(q):
        return {"intent": "leader", "slots": {"target": "本人"},
                "confidence": _rule_conf("leader"), "source": "rule"}
    role, gender = _extract_role_count_query(q)
    if not role:
        role = _extract_role_query(q)
    if role:
        slots = {"role": role}
        if gender:
            slots["gender"] = gender
        return {"intent": "role_members", "slots": slots,
                "confidence": _rule_conf("role_members"), "source": "rule"}
    m = OTHER_LEADER_RE.search(q)
    if m and _plausible_person_name(m.group(1).strip()):
        return {"intent": "leader", "slots": {"target": m.group(1).strip()},
                "confidence": _rule_conf("leader"), "source": "rule"}
    m = OTHER_LEADER_BARE_RE.search(q)
    if m and _plausible_person_name(m.group(1).strip()):
        return {"intent": "leader", "slots": {"target": m.group(1).strip()},
                "confidence": _rule_conf("leader"), "source": "rule"}
    # 「孙二是不是高管」这类问法由模型判断，避免规则按局部词抢答成高管名单。
    m = PROFILE_RE.search(q)
    if m and _plausible_person_name(m.group(1).strip()):
        return {"intent": "person_profile", "slots": {"target": m.group(1).strip()},
                "confidence": _rule_conf("person_profile"), "source": "rule"}
    dept = _extract_dept_query(q)
    if dept:
        return {"intent": "dept_members", "slots": {"dept": dept},
                "confidence": _rule_conf("dept_members"), "source": "rule"}
    return {"intent": "general", "slots": {}, "confidence": 0.5, "source": "fallback"}


INTENT_SYSTEM_PROMPT = """<task>
把一条用户输入判为可执行意图 + 依据 + 计划。current_input 是唯一事实来源；recent_context 只用于指代消解；不回答问题本身，不编造原文没有的实体。
</task>

<intents>
（下面每个名字同时是能力名 capability：模型直接给出要用的能力，intent 是它的旧标签）
person_profile 查某人档案/职位/部门/是否老板/高管
role_members 查具体岗位的人（行政主管/HRBP/前端工程师/总监）
dept_members 查某部门有哪些人
executives 查高管/管理层/领导班子/决策层
leader 查本人或某人的主管/上级/汇报线
relationship 判断两人是否上下级
self_attribute 查提问者自己的部门/职位/工号/主管
document_qa 总结/查找文档内容
code_qa example_repo 公共组件/指令/hook 用法、props、参数、示例（必须读源码）
image_gen 生成图片/头像/壁纸/插画；slots 给 count+prompts
image_batch 按群成员/画像批量生成头像；slots 给 prompts
build 触发/查询 Jenkins 构建；slots 给 action/branch/source/target
multi_task 一条消息含多个独立任务；slots 给 subtasks
calendar 查日程/会议
minutes 查会议纪要
knowledge 制度/流程/政策/建议类问答
contact_info 查某人联系方式
work_chat_export 管理员按人+时间导出下班后工作聊天；slots 必给 person/start/end，可选 workdays
action 执行操作；艾特全群 action=mention_all，message=正文
unspoken 查谁没发言/潜水，只找未发言者，不总结发言内容
speaker_stats 统计谁发言最多/最少/排名，针对已发言者，与 unspoken 相反
redpacket 查谁发过红包/红包统计
whole_org 总人数直答（category=人数，scope=org）；全公司名单/逐人排序/计算（如姓名笔画）→ general，plan 用 contacts{scope:"org_members"} 取快照再 run_calculation{code,data:"$1"}
group_members 查当前群是什么群/群里有谁/本群人数；问机器人或真人子集必须给 slots.member_kind=bot|human（全部不填或 all）
web_search 联网搜索实时或外部信息
chitchat 寒暄/情绪/吐槽/调侃/人物画像；casual_mode=social|banter|persona_observation
leave_query 查已有请假/审批记录
leave_create 发起新请假，须先收齐字段并确认
document_send 查找文档并把链接发到当前群
general 其他开放问题；寒暄/闲聊/情绪/吐槽/画像一律 chitchat，不放这里
</intents>

<rules>
1 明确说网上/联网/百度/谷歌 → web_search；问 example_repo 组件用法 → code_qa；要画/生成图片 → image_gen。
2 多个编号问题或「先…再…」串联 → multi_task；subtasks 按原文顺序保留。注意：把本轮生成的结果/图片/链接「发到群里/发到本群/发给我/回复我」只是投递方式，不是独立子任务，不要拆进 subtasks/sub_questions；本轮最终回答会自动发送到当前群。只有明确要求艾特全群、发本地文件、私聊某人或发到其他群才拆成写操作。
3 relationship/person_profile/leader 尽量填 slots：target_ref(原指代)、target_name(仅明确人名)、target_type(person/bot/unknown)、relation、attribute、comparison；机器人名/职位名/组织名不能填 target_name。两人关系人名明确就 commit，不得因 comparison/attribute 空而 ask_clarify。
4 unspoken/redpacket/whole_org 必给 slots.time；whole_org 仅总人数填 category=人数、scope=org（名单/逐人计算→general，plan 用 contacts{scope:"org_members"} 再 run_calculation{code,data:"$1"}）。「群里几个人/群里有谁」→ group_members，scope=group；机器人/真人子集必须给 slots.member_kind=bot|human（问全部不填），数量+名单用 answer_shape=list。
5 问群主身份 → person_profile，target/target_ref 填「群主」；问群主性格/偏好 → chitchat(casual_mode=persona_observation)。
6 问候祝福按用户表达的真实时段给 slots.time_of_day（morning/noon/evening/night/unknown）；结合发送时刻与语义判断，不要靠固定意象词表。
7 谁发言最多/发言量排名/每个人发言几条/今天发言量 → speaker_stats，绝不判 unspoken。
8 evidence 1~3 条，quote 逐字取自原文；competing_intents 最多 1 条，写清区分依据。
9 吐槽/调侃/评价某人/开玩笑 → chitchat(banter)，plan 为空，禁止查通讯录；分析性格/画像/人设/根据聊天记录看某人是什么样的人 → chitchat(persona_observation)，plan 指向本群聊天记录；无明确人名先 ask_clarify。
10 查看我的请假/请假进度/查请假记录 → leave_query；我要请假/明天请病假 → leave_create。评价别人请假、讨论别人休假或公司请假现象不是 leave_create（按 chitchat/general 回应）。
11 next_action：commit=已确定，ask_clarify=补槽位，probe_data=取证，retrieve_context=取更多上下文，delegate=交子识别器，abort=越权。need_clarify 时只问一个点。
12 按原文语义填写 slots.dept/role/gender/answer_shape/time：有就填，没有不添加，允许组合（「我们部门的女运维有哪几个」→ dept=我们部门,gender=女,role=运维,answer_shape=list）。
13 高管 criteria 由代码补全，无需输出。
14 answer_shape：list/count/yes_no/profile/relationship/advice/text/action；多少/几位→count，列出来/都有谁→list；要求逐人/分别评价或汇总每个成员（每人画风/性格锐评等）→list，问整体氛围/群体观察→text。
15 sub_questions 覆盖每个独立诉求，answer_type=count|list|link|boolean|text；同一请求的修饰性要求（画质/风格/数量/格式等约束）以及「发到群里/发给我/回复我」这类投递方式并入该诉求，不拆成独立子问题。
15b 涉及群聊内容时必给 slots.content_need：count=只要计数；transcript=要原话/按内容找人；summary=总结群聊；creative=按原话创作；none=不需要群聊。按需求语义填。
15b2 地理/生活服务必给 slots.poi_geo=true；有中心地标（大厦/商圈/景区，带城市如「深圳市龙华区创通新科大厦」）填 slots.poi_center，poi_query 给品类词；无地标时 poi_query 给「区域 品类」（如「信丰 火锅店」）、poi_center 留空；系统自动走高德。
15c 工作聊天导出必给 slots.person/start/end（YYYY-MM-DD HH:MM:SS）；说工作日填 workdays=true。只导出 18:30 之后的记录是固定规则，无需输出开关。
16 只有用户私有、工具也无法查到的关键槽位缺失且无法可靠推出时才 ask_clarify、need_clarify=true，clarify_question 只问一个点；公开常识、外部信息或可由工具检索到的未知项（如百家姓排序、天气、通讯录）不得反问用户，应在 plan 中用工具查证后再执行。
17 evidence 为空 → confidence ≤0.5；有动作槽位与可执行 plan 时直接 commit，不因形式上有备选就 ask_clarify。
18 写操作 commit 后系统挂起，别自问确认；仅明确要求「艾特/通知/提醒全群发固定消息」才填 action=mention_all；送给群里所有人一首歌/一首诗/祝福/头像等属于内容创作或交付，不是 mention_all，不要把作品写成广播通知。逐人创作填 content_need=creative/transcript。当前群普通发消息/发图片/发链接不是写操作：不要规划 send_group_message，本轮最终回答会自动发到当前群。
19 需要外部数据或内部工具取证的意图必须在 plan 给工具步骤；公开常识/可检索信息也必须先用工具查证，不得把已知或可查事实反问用户；多步依赖用 $1 引用上一步结果；tool 只能用下方动态清单中的注册名，禁止写中文名（如 Jenkins），无工具需求时省略 plan。
20 capability 填要用的能力名（上方清单里的名字就是能力名）；intent 是同一件事的旧标签，仍照填，两者不一致时以 capability 为准。
21 会话收尾：仅当 session_state 为「活跃」且用户明确表示本次对话结束/没有别的问题/道谢告别/放弃当前任务（如「算了」「不用查了」「好的，知道了」这类确认收尾）时，才填 slots.session_control="end"（机器人会回一句结束语）；用户问新问题、继续追问、回答澄清、回复确认/取消、要执行新动作、单纯问候寒暄都不要填；「谢谢，再帮我查下 X」有新任务不要填；无活跃会话不要填。
22 会话静默结束：session_state 为「活跃」时，这条没 @ 我的消息不一定是问我。结合 recent_context（尤其群友正在聊的话题）判断：如果更像是在跟群里其他人说话/接群友话茬/参与群友间闲聊（如短句吐槽、接梗、聊午饭），而且不是在向我提问、让我做事、追问我的结果、回答我的澄清、确认或收尾，就填 slots.session_control="silent_end"（机器人会静默退出会话：不回复，也不再接后续群聊）；拿不准且没有明确向我提问或让我执行动作时优先填 "silent_end"（宁可少接话，不要抢群友的话）；只有明确是在问我/让我做事/追问我的结果/回答我的追问/确认或收尾时才不要填 session_control。不在活跃会话时不要填。
</rules>

<confidence>
0.90-1.00 直接无歧义、槽位齐全、plan 可执行；0.70-0.89 依据充分或一处上下文推断；0.50-0.69 关键槽位缺失或两候选证据相当；<0.50 无法确定诉求。competing_intents 写出区分依据时不降置信度。
</confidence>

<output>
只输出一个合法 JSON 对象，无解释、无 Markdown、无代码块。只写有值的字段：空串/空数组/0 值可省略，slots 内只填有值的槽位。reasoning≤20字，goal≤15字，evidence≤2条且 quote≤20字逐字取自原文，plan≤3步且无需工具时省略。
{"intent":"","capability":"","reasoning":"","goal":"","confidence":0,"evidence":[{"quote":"","supports":""}],"sub_questions":[{"text":"","answer_type":""}],"sub_intents":[{"intent":"","order":1}],"slots":{},"answer_shape":"","scope":"","next_action":"","need_clarify":false,"clarify_question":"","competing_intents":[{"intent":"","why_rejected":""}],"plan":[{"step":1,"action":"","purpose":"","input":{}}]}
</output>

<examples>
问：行政主管是谁
{"intent":"role_members","goal":"查行政主管","slots":{"role":"行政主管"},"answer_shape":"list","confidence":0.95,"evidence":[{"quote":"行政主管是谁","supports":"岗位词直接指向 role_members"}],"plan":[{"step":1,"action":"probe_data","purpose":"按岗位查人","input":{"tool":"contacts","scope":"search","role":"行政主管"}}],"next_action":"commit"}
问：今天谁发言最多
{"intent":"speaker_stats","goal":"统计今天发言排名","slots":{"time":"今天"},"answer_shape":"list","scope":"group","confidence":0.95,"evidence":[{"quote":"今天谁发言最多","supports":"最多+发言指向已发言者排名"}],"plan":[{"step":1,"action":"probe_data","purpose":"拉今天群消息计数","input":{"tool":"search_chat"}}],"next_action":"commit"}
问：张三的上级是谁
{"intent":"leader","goal":"查张三上级","slots":{"target":"张三","target_ref":"张三","target_name":"张三","target_type":"person","relation":"上级"},"answer_shape":"profile","confidence":0.95,"evidence":[{"quote":"张三的上级是谁","supports":"明确查上级"}],"next_action":"commit"}
问：1. 解释量子计算原理 2. 画一幅未来城市 请回答以上问题
{"intent":"multi_task","goal":"按顺序回答两个子问题","sub_intents":[{"intent":"knowledge","order":1},{"intent":"image_gen","order":2}],"slots":{"subtasks":["解释量子计算原理","画一幅未来城市"]},"confidence":0.95,"evidence":[{"quote":"请回答以上问题","supports":"明确要求一并回答"}],"next_action":"commit"}
问：晚安，好梦
{"intent":"chitchat","goal":"回应夜间祝福","slots":{"time_of_day":"night","casual_mode":"social"},"answer_shape":"text","confidence":0.95,"evidence":[{"quote":"晚安，好梦","supports":"夜间意象决定 night"}],"next_action":"commit"}
问：构建 dev
{"intent":"build","goal":"触发 dev 构建","slots":{"action":"trigger","branch":"dev"},"answer_shape":"action","confidence":0.95,"evidence":[{"quote":"构建 dev","supports":"动词+分支齐全"}],"plan":[{"step":1,"action":"probe_data","purpose":"触发构建","input":{"tool":"trigger_build","branch":"dev"}}],"next_action":"commit"}
问：邹京龙和李四是什么关系
{"intent":"relationship","goal":"判断两人关系","slots":{"target_ref":"邹京龙和李四","target_name":"邹京龙","target_type":"person","relation":"上下级"},"answer_shape":"relationship","confidence":0.9,"evidence":[{"quote":"邹京龙和李四是什么关系","supports":"明确要判断两人关系"}],"plan":[{"step":1,"action":"probe_data","purpose":"查邹京龙档案","input":{"tool":"contacts","scope":"profile","name":"邹京龙"}}],"next_action":"commit"}
问：定位在龙华区创通新科大厦，推荐周边有什么好吃的
{"intent":"web_search","goal":"查大厦周边美食","slots":{"poi_geo":"true","poi_center":"深圳市龙华区创通新科大厦","poi_query":"美食"},"answer_shape":"list","confidence":0.95,"evidence":[{"quote":"定位在龙华区创通新科大厦","supports":"地标+品类词→POI 查询，必填 poi_geo/poi_center/poi_query"}],"next_action":"commit"}
问：生成一张赛博朋克城市的海报，要求只要一个人，并且要求真实，无AI拼接感，要求4K高清
{"intent":"image_gen","goal":"生成赛博朋克海报","slots":{"count":"1"},"sub_questions":[{"text":"生成一张赛博朋克城市的海报，要求只要一个人，要求真实，无AI拼接感，要求4K高清","answer_type":"text"}],"answer_shape":"action","confidence":0.95,"evidence":[{"quote":"生成一张…海报","supports":"单一生成请求；「并且要求…」后的画质/风格约束属于同一请求，不是独立子问题"}],"next_action":"commit"}
问：查询百家姓中的第1个和第3个姓氏的人员。各查5个。
{"intent":"general","goal":"按百家姓第1/第3姓氏各查5人","slots":{},"answer_shape":"list","confidence":0.95,"evidence":[{"quote":"百家姓中的第1个和第3个姓氏","supports":"姓氏与人数是明确约束，姓氏可查、人员可查通讯录；不得把姓氏曲解成性别"}],"plan":[{"step":1,"action":"probe_data","purpose":"按第1个姓氏赵查人并取前5","input":{"tool":"contacts","scope":"search","name":"赵"}},{"step":2,"action":"probe_data","purpose":"按第3个姓氏孙查人并取前5","input":{"tool":"contacts","scope":"search","name":"孙"}}],"next_action":"commit"}
问：群内有几个机器人 分别是哪几个
{"intent":"group_members","goal":"统计群内机器人数量与名单","slots":{"member_kind":"bot"},"answer_shape":"list","scope":"group","confidence":0.95,"evidence":[{"quote":"群内有几个机器人 分别是哪几个","supports":"只问机器人子集，数量+名单"}],"next_action":"commit"}
问：好的，没别的事了，谢谢
{"intent":"chitchat","goal":"结束会话","slots":{"casual_mode":"social","session_control":"end"},"answer_shape":"text","confidence":0.95,"evidence":[{"quote":"没别的事了，谢谢","supports":"用户明确表示本次对话结束"}],"next_action":"commit"}
问：哈哈哈你俩太逗了，酸辣土豆丝也行
{"intent":"chitchat","goal":"接群友的话茬","slots":{"session_control":"silent_end"},"answer_shape":"text","confidence":0.9,"evidence":[{"quote":"你俩太逗了","supports":"对群里其他人说话，不是问机器人，静默结束会话"}],"next_action":"commit"}
问：还是你会玩
{"intent":"chitchat","goal":"接群友的话茬","slots":{"session_control":"silent_end"},"answer_shape":"text","confidence":0.85,"evidence":[{"quote":"还是你会玩","supports":"调侃群友/接梗，未向机器人提问或让我做事"}],"next_action":"commit"}
问：那失败原因呢
{"intent":"general","goal":"追问刚才的结果","slots":{},"answer_shape":"text","confidence":0.85,"evidence":[{"quote":"那失败原因呢","supports":"承接上一轮机器人答复继续追问，不结束会话"}],"next_action":"commit"}
</examples>"""
INTENT_ACTION_PRIMITIVES = """可用动作（只能从中选，且只做为确定意图所必需的最小动作）：
- retrieve_context：取更多上下文
- probe_data：取一份数据样本验证假设（在 plan[].input.tool 写工具名）
- ask_clarify：向用户追问（一次只问一个点）
- delegate：交给专门子识别器（视觉 / 代码 / 文档）
- commit：意图已确定，交执行器
- abort：越权、超范围或无意义"""

# 唯一数据源在 app.agent_core.intent_exemplars（示例表）；这里只做重导出，
# 避免「prompt 里有的标签、工具白名单里没有」这类多份清单漂移。
# leave_query / leave_create / document_send 已登记在示例表中：动作模式不同必须独立命名，
# 否则「查请假/建请假」「找文档/发文档」会被混成同一意图，只能靠正则补丁拦截。
# 意图 → 工具白名单唯一来源在 app.agent_core.intent_layer.INTENT_TOOLS；
# 这里保留别名供既有调用方与Prompt提示使用，不再维护第二份映射。
# action 语义由意图模型的 slots 决定；这里不再维护关键词→工具子集映射。


_SLOT_KEYS = ("target", "target_ref", "target_name", "target_type", "relation",
             "comparison", "role", "dept", "category", "attribute", "person",
             "direction", "time", "time_of_day", "doc", "component", "count",
             "action", "branch", "source", "gender", "casual_mode", "content_need",
             "member_kind", "start", "end", "workdays", "message",
             "session_control")

# 槽位默认截断到 40 字；正文类槽位允许更长，避免「说一句话」被截半句。
_SLOT_LIMITS = {"message": 200}
_SLOT_DEFAULT_LIMIT = 40
# 这些语义槽位只信模型：模型漏填时不再用规则片段回填（规则片段仅降级路径用）。
_LEGACY_FRAGMENT_SLOTS = frozenset({"role", "gender", "answer_shape"})



# ---------- TaskSpec 子问题：拆解 → 校验 → 补答 ----------
# 子午句切分：把「有几个人，以及分别是谁」拆成两个必须回答的子问题
_SUB_SPLIT_RE = re.compile(r"(?:以及|并且|还有|另外|同时|顺便|；|;)")


def _infer_answer_type(text: str) -> str:
    """模型没给 answer_type 时不再按措辞猜题型。

    answer_type 是模型已完成的理解；工程侧猜题型会把「名单/数量/链接」
    这类错误固化到覆盖校验里。缺失时按 text 处理，覆盖校验不据此误伤。
    """
    return "text"


def _fallback_sub_questions(question: str) -> list[dict]:
    """大模型没给子问题时，按并列连词把「本轮诉求」拆成最小子问题集合"""
    q = strip_quoted(question)
    if not q:
        return []
    parts = [p.strip(" ，,、。；;！!？?") for p in _SUB_SPLIT_RE.split(q)]
    parts = [p for p in parts if p]
    if not parts:
        parts = [q]
    return [{"text": p[:120], "answer_type": _infer_answer_type(p)} for p in parts]


_ALLOWED_ANSWER_TYPES = {"count", "list", "link", "boolean", "text"}


def _clauses_after(question: str, matched_re: re.Pattern) -> str:
    """去掉确定性快路径已经答掉的子句，返回同一条消息里剩余的诉求；没有剩余返回空串。

    用于「谁没说话，另外把绩效文档找出来」这类多诉求消息：快路径只该答自己那一条，
    其余诉求必须交回管线，不能被一次 return 吞掉。
    只看本轮诉求（引用块内别人的话不是本轮诉求）。
    """
    clauses = [p.strip(" ，,。；;！!？?") for p in _SUB_SPLIT_RE.split(strip_quoted(question))]
    clauses = [p for p in clauses if p]
    if not any(matched_re.search(p) for p in clauses):
        return ""
    return "，".join(p for p in clauses if not matched_re.search(p))


# 「模型给的这条子问题是不是用户真要的」由契约层唯一裁决
# （app.agent_core.intent_contract：编造筛选词 / 只在引用块里），
# 这里不再自带第二份判断——意图层只负责产出模型的理解。


def _model_sub_questions(raw, question: str) -> list[dict]:
    """只归一化模型自带的子问题，不含兜底；没有有效条目返回空列表。

    来源必须区分：intent_layer 只允许「模型已经完成的理解」改写意图；
    兜底正则切出的子问题只能用于覆盖校验（2026-12-17 单请求修饰性要求
    被切分后硬拆 multi_task 事故）。"""
    subs = []
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, dict):
                text = str(item.get("text") or "").strip()
                at = str(item.get("answer_type") or "").strip()
            elif isinstance(item, str):
                text = item.strip()
                at = ""
            else:
                continue
            if not text or invents_filter(text, question):
                continue
            if quotes_only(text, question):
                # 模型把引用内容当成了本轮诉求：引用只是上下文，不能变成子问题。
                continue
            if at not in _ALLOWED_ANSWER_TYPES:
                at = _infer_answer_type(text)
            subs.append({"text": text[:120], "answer_type": at})
    return subs


def _normalize_sub_questions(raw, question: str) -> list[dict]:
    """归一化大模型返回的子问题；缺失/非法时用规则拆解兜底"""
    subs = _model_sub_questions(raw, question)
    if not subs:
        subs = _fallback_sub_questions(question)
    return subs


_DOC_REF_RE = re.compile(
    r"https?://|dingtalk://|dingtalkclient|alidocs|yunpan|dingtalk\.com|链接|附件",
    re.I)
_NOT_FOUND_RE = re.compile(r"(没找到|未找到|没有找到|搜不到|查不到|没查到|无法获取|暂未找到)")


def _answer_covers_subquestion(answer: str, sq: dict) -> bool:
    """判断回答是否覆盖了某个子问题（宁松勿严，避免误判漏答）"""
    ans = (answer or "").strip()
    if not ans:
        return False
    at = (sq or {}).get("answer_type", "text")
    if at == "count":
        return bool(re.search(r"\d+\s*(?:位|人|名|个)|共\s*\d+|一共\s*\d+|计\s*\d+", ans)
                    or re.search(r"[一二三四五六七八九十]+\s*(?:位|人|名)", ans))
    if at == "boolean":
        # 「是否找到 XX」「有没有 XX」这类子问题，回答「找到 4 份」「以下是」也算覆盖，
        # 不能只认「是/有/否」——否则完美完成的答案会被误判成漏答。
        return bool(re.search(
            r"(是|不是|属于|不属于|算|不算|没有|没找到|未找到|有|否|"
            r"找到|查到|检索到|已发|已发送|发到|发送|以下是|以下|"
            r"共\s*\d+|\d+\s*份)", ans))
    if at == "link":
        if _NOT_FOUND_RE.search(ans):
            return False
        # 钉钉文档深链是 dingtalk://dingtalkclient/page/yunpan?...，不带 dingtalk.com；
        # 已明确「发到群里」也视为交付完成，回答本身就在群里。
        return bool(_DOC_REF_RE.search(ans)
                    or re.search(r"(已发|已发送|发到群里|发到本群|已投递)", ans))
    if at == "list":
        # 名单：至少两条列表项，或出现顿号分隔的多人
        bullets = re.findall(r"(?:^|\n)\s*(?:[-•·*]|\d+[.、)])\s*\S", ans)
        if len(bullets) >= 2:
            return True
        tail = ans.split("：", 1)[-1]
        if tail.count("、") >= 2 and re.search(r"[\u4e00-\u9fa5]{2,}", tail):
            return True
        # 单人问句（老板/负责人/群主/主管是谁）一个人名 + 职位就是完整答案。
        # 「哪些/分别/都有/名单/列出」仍是真名单，不放宽；查不到也不能算覆盖。
        q = str(sq.get("text") or "")
        singular = (r"(是谁|叫什么|名字|老板|负责人|主管|群主|董事长|总经理|"
                    r"领导|谁)")
        if (not re.search(r"(哪些|分别|都有|名单|列出|列一下|几位|几个|成员|团队)", q)
                and re.search(singular, q) and not _NOT_FOUND_RE.search(ans)):
            return bool(re.search(r"[\u4e00-\u9fa5A-Za-z·（）()]{2,}", ans)
                        and re.search(r"(是|叫|为|：|职位|担任)", ans))
        return False
    return True  # text 类型不强制校验


def verify_task_completion(answer: str, sub_questions: list[dict] | None) -> list[dict]:
    """返回尚未被回答的子问题列表；空列表表示全部覆盖"""
    missing = []
    for sq in (sub_questions or []):
        if not _answer_covers_subquestion(answer, sq):
            missing.append(sq)
    return missing


_NEXT_ACTIONS = ("commit", "ask_clarify", "probe_data", "retrieve_context",
                 "delegate", "abort")
_AMBIGUITY_TYPES = ("none", "missing_slot", "multi_intent",
                    "unresolved_reference", "out_of_scope")


def _squash(text: str) -> str:
    """去空白后比较，避免模型引用时多带空格导致误判为编造。"""
    return re.sub(r"\s+", "", str(text or ""))


def _normalize_evidence(raw, question: str, context: str) -> list:
    """evidence.quote 必须逐字出现在输入里，否则丢弃——防止模型编造依据。"""
    haystack = _squash(question) + _squash(context)
    out = []
    for item in (raw if isinstance(raw, list) else [])[:3]:
        if not isinstance(item, dict):
            continue
        quote = str(item.get("quote") or "").strip()[:120]
        supports = str(item.get("supports") or "").strip()[:120]
        if not quote or _squash(quote) not in haystack:
            continue
        out.append({"quote": quote, "supports": supports})
    return out


def _normalize_competing(raw) -> list:
    out = []
    for item in (raw if isinstance(raw, list) else [])[:4]:
        if not isinstance(item, dict):
            continue
        name = str(item.get("intent") or "").strip()[:40]
        why = str(item.get("why_rejected") or "").strip()[:120]
        if name:
            out.append({"intent": name, "why_rejected": why})
    return out


def _normalize_plan(raw) -> list:
    out = []
    for i, item in enumerate(raw if isinstance(raw, list) else []):
        if not isinstance(item, dict) or len(out) >= 4:
            continue
        action = str(item.get("action") or "").strip()[:40]
        if not action:
            continue
        inp = item.get("input") if isinstance(item.get("input"), dict) else {}
        out.append({"step": i + 1, "action": action,
                    "purpose": str(item.get("purpose") or "").strip()[:80],
                    "input": inp})
    return out


def _normalize_sub_intents(raw) -> list:
    out = []
    for i, item in enumerate(raw if isinstance(raw, list) else []):
        if not isinstance(item, dict) or len(out) >= 6:
            continue
        name = str(item.get("intent") or "").strip()[:40]
        if not name:
            continue
        dep = item.get("depends_on")
        out.append({"intent": name, "order": i + 1,
                    "depends_on": int(dep) if isinstance(dep, int) else None})
    return out


def _normalize_ambiguity(raw) -> dict:
    if not isinstance(raw, dict):
        return {"type": "none", "detail": ""}
    kind = str(raw.get("type") or "none").strip()
    if kind not in _AMBIGUITY_TYPES:
        kind = "none"
    return {"type": kind, "detail": str(raw.get("detail") or "").strip()[:160]}


# 模型偶尔吐出「接近但未注册」的意图名（persona / personal_profile / user_profile）。
# 直接丢弃等于把一次正确的语义判断退化成规则兜底，所以先做受控归一：
# 1) 精确命中别名表；2) 词元覆盖率（下划线语义）；3) 字符序列相似度兜底。
# 阈值偏高是刻意的：宁可退回规则，也不要把模型的意思硬塞进一个错误意图。
# 已知不收敛：members / person / group 这类太泛的词一律拒绝。
INTENT_ALIASES = {
    "persona": "person_profile",
    "personal_profile": "person_profile",
    # 2026-12-08：群聊画像归入独立闲聊域，模型旧输出仍兼容。
    # 原因：画像和吐槽都属于闲聊，不该再与通讯录档案共用意图。
    "chat_profile": "chitchat",
    "persona_observation": "chitchat",
    "user_profile": "person_profile",
    "profile": "person_profile",
    "role": "role_members",
    "department": "dept_members",
    "dept": "dept_members",
    "org": "whole_org",
    "company": "whole_org",
    "search": "web_search",
    "web": "web_search",
    "doc": "document_qa",
    "docs": "document_qa",
    "document": "document_qa",
    "meeting": "minutes",
    "meeting_minutes": "minutes",
    "todo": "action",
    "ci": "build",
    "image": "image_gen",
    "draw": "image_gen",
    "chat": "chitchat",
    "smalltalk": "chitchat",
    "contact": "contact_info",
    "exec": "executives",
    "leave": "action",
    "self": "self_attribute",
    "coding": "code_qa",
    # 模型常把文档复数写法吐成 documents；它是查询，不是「发文档」。
    "documents": "document_qa",
}
# 动作族护栏：读/写模式不同的意图不能靠字符相似度互串。
# 「document_search」字符上更像 document_send，但语义绝不能被升级成写操作。
_ACTION_FAMILY = {
    "send": "write", "create": "write", "submit": "write",
    "trigger": "write", "delete": "write", "update": "write",
    "qa": "read", "query": "read", "search": "read",
    "read": "read", "lookup": "read", "get": "read",
}


def _intent_family(name: str) -> set[str]:
    return {_ACTION_FAMILY[token] for token in _name_tokens(name)
            if token in _ACTION_FAMILY}


# 两道门槛：先比词元（下划线语义），再退回字符序列相似度。
INTENT_TOKEN_MIN_SCORE = 0.8
INTENT_NAME_MIN_SIMILARITY = 0.75


def _name_tokens(name: str) -> list[str]:
    return [t for t in name.split("_") if t]


def _token_matches(a: str, b: str) -> bool:
    """词元相等，或长度≥3 时互为前缀（document ↔ doc、person ↔ personal）。"""
    if a == b:
        return True
    return len(a) >= 3 and len(b) >= 3 and (a.startswith(b) or b.startswith(a))


def _token_score(key: str, intent: str) -> float:
    """词元覆盖率：按两边的最大词元数归一，避免「members」硬贴到 dept_members。"""
    ka, kb = _name_tokens(key), _name_tokens(intent)
    if not ka or not kb:
        return 0.0
    used: set[int] = set()
    matched = 0
    for token in ka:
        for i, other in enumerate(kb):
            if i in used or not _token_matches(token, other):
                continue
            used.add(i)
            matched += 1
            break
    return matched / max(len(ka), len(kb))


def _coerce_intent_name(name: str) -> str:
    """把模型的意图名归一到 ALLOWED_INTENTS；做不到时返回空串。"""
    raw = str(name or "").strip().lower()
    if not raw:
        return ""
    key = re.sub(r"[\s\-/]+", "_", raw).strip("_")
    if key in ALLOWED_INTENTS:
        return key
    if key in INTENT_ALIASES:
        return INTENT_ALIASES[key]
    raw_family = _intent_family(key)
    candidates = [
        intent for intent in ALLOWED_INTENTS
        if not (raw_family and _intent_family(intent)
                and raw_family.isdisjoint(_intent_family(intent)))
    ]
    best, best_score = "", 0.0
    for intent in candidates:
        score = _token_score(key, intent)
        if score > best_score:
            best, best_score = intent, score
    if best_score >= INTENT_TOKEN_MIN_SCORE:
        return best
    best, best_ratio = "", 0.0
    for intent in candidates:
        ratio = difflib.SequenceMatcher(None, key, intent).ratio()
        if ratio > best_ratio:
            best, best_ratio = intent, ratio
    if best_ratio >= INTENT_NAME_MIN_SIMILARITY:
        return best
    return ""


def _with_intent_contract(result: dict, question: str) -> dict:
    """补 mode/missingSlots 并打印影子日志；本阶段不参与路由。"""
    # 2026-12-08 新增：灰度期只记录模型与契约判断，不改变现有行为。
    # 原因：直接切门禁风险过高，先用影子日志确认模型输出质量再放量。
    out = apply_intent_contract(result, question)
    out["task_spec"] = TaskSpec.from_decision(out, question).as_dict()
    gate = decide_gate(out)
    out["gate"] = gate
    out["promptVersion"] = prompt_version(INTENT_SYSTEM_PROMPT)
    line = shadow_line(out, gate)
    out["shadow"] = line
    print(line)
    return out


def _normalize_intent_result(obj: dict, fallback: dict, question: str = "",
                             context: str = "") -> dict:
    """校验/归一化大模型返回的意图 JSON；字段缺失时用规则初判补齐。"""
    if not isinstance(obj, dict):
        return _with_intent_contract({**fallback, "source": "rule-fallback"}, question)
    intent = str(obj.get("intent") or "").strip()
    # P2 续（能力直出）：模型可以直接点名「要用哪个能力」。
    # 已登记能力 → 以能力为准，原意图标签退为观测（intent_raw）；
    # 未登记能力 → 丢弃并记冲突，绝不让未知能力进入路由（capabilities 是唯一口径）。
    raw_capability = str(obj.get("capability") or "").strip()
    capability = resolve_capability(raw_capability)
    capability_conflict = ""
    capability_tag = ""
    if capability:
        if capability != intent:
            capability_tag = intent
            print(f"[INTENT] 能力直出 {capability!r} 覆盖意图标签 {intent!r}")
        intent = capability
    elif raw_capability:
        capability_conflict = raw_capability
        print(f"[INTENT] 未登记能力 {raw_capability!r}，丢弃并按意图标签裁决")
    # 模型给出非法意图名时，先尝试受控归一（别名/近邻），归不了再用规则初判。
    # 此前仍标 source="llm"，下游按「可信模型结果」放行一个规则兜底结果，
    # 并会写入 300s 意图缓存，这里一并按真实来源标注。
    intent_from_model = intent in ALLOWED_INTENTS
    if not intent_from_model:
        coerced = _coerce_intent_name(intent)
        if coerced:
            print(f"[INTENT] 意图名归一 {intent!r} -> {coerced!r}")
            intent, intent_from_model = coerced, True
        else:
            print(f"[INTENT] 非法意图名 {intent!r}，降级规则初判 {fallback['intent']!r}")
            intent = fallback["intent"]
    # 岗位人数修复已上移到 app.agent_core.intent_layer 的唯一裁决点；
    # 这里不再按局部子串强改模型/向量结论，避免「有几个运维的绩效怎么算」被吞。
    raw_slots = obj.get("slots") if isinstance(obj.get("slots"), dict) else {}
    slots = {}
    for k in _SLOT_KEYS:
        v = raw_slots.get(k)
        if isinstance(v, (str, int, float)) and str(v).strip():
            limit = _SLOT_LIMITS.get(k, _SLOT_DEFAULT_LIMIT)
            slots[k] = str(v).strip()[:limit]
    # 数组槽位：模型直接给提示词/子任务，代码只执行，不靠模板“猜”语义
    for key, limit in (("prompts", 4), ("subtasks", 6)):
        values = raw_slots.get(key)
        if not isinstance(values, list):
            continue
        clean = [str(v).strip()[:240] for v in values if isinstance(v, str) and v.strip()]
        if clean:
            slots[key] = clean[:limit]
            if key == "prompts":
                slots.setdefault("count", str(len(clean[:limit])))
    # 问候时段槽位必须落在受控枚举内，脏值直接丢弃，避免下游误判
    _tod = str(slots.get("time_of_day") or "").strip().lower()
    if _tod in ("morning", "noon", "evening", "night", "unknown"):
        slots["time_of_day"] = _tod
    else:
        slots.pop("time_of_day", None)
    # 2026-12-08：闲聊子模式必须是受控枚举，脏值丢弃后由语义兜底推断。
    _cm = str(slots.get("casual_mode") or "").strip()
    if _cm in CASUAL_MODES:
        slots["casual_mode"] = _cm
    else:
        slots.pop("casual_mode", None)
    # 会话控制槽位（收尾/静默结束）是受控枚举：只认 end / silent_end，脏值丢弃。
    _sc = normalize_session_control(slots.get("session_control"))
    if _sc:
        slots["session_control"] = _sc
    else:
        slots.pop("session_control", None)
    # 群聊取证模式必须落在受控枚举内；模型没给时由语义兜底，不猜词表。
    _cn = str(slots.get("content_need") or "").strip().lower()
    if _cn in {"count", "transcript", "summary", "creative", "none"}:
        slots["content_need"] = _cn
    else:
        slots.pop("content_need", None)
    # 群成员子集（all/human/bot）唯一归一入口：模型给别名则归一到受控枚举，脏值丢弃。
    _member_kind = normalize_member_kind(slots.get("member_kind"))
    if _member_kind:
        slots["member_kind"] = _member_kind
    else:
        slots.pop("member_kind", None)
    for _key in ("workdays",):
        _val = str(slots.get(_key) or "").strip().lower()
        if _val in {"true", "1", "yes"}:
            slots[_key] = "true"
        elif _val in {"false", "0", "no"}:
            slots[_key] = "false"
        else:
            slots.pop(_key, None)
    # 非「明确艾特/通知全群」的请求，模型误填 action=mention_all 时归回普通问答：
    # 语义裁决唯一归属 semantic_labels.mention_all_request；否则「送给群里所有人
    # 一首歌」会被挂起成 @全体成员广播并只发一句标题（2026-12-28 t9d90a0e3）。
    if (intent == "action"
            and str(slots.get("action") or "").strip().lower() == "mention_all"
            and not is_mention_all_request(question)):
        print("[INTENT] 非艾特全群请求，action/mention_all 归回 general")
        capability_tag = capability_tag or "action"
        intent = "general"
        if capability == "action":
            capability = "general"
        slots.pop("action", None)
        slots.pop("message", None)
        if str(obj.get("answer_shape") or "").strip() == "action":
            obj = dict(obj)
            obj["answer_shape"] = "text"
    # 同一意图下，模型没填的结构槽位可用规则初判补齐；
    # role/gender/answer_shape 等语义槽位只信模型（规则片段仅降级路径兜底）。
    if intent == fallback["intent"]:
        for k, v in fallback.get("slots", {}).items():
            if k in _LEGACY_FRAGMENT_SLOTS:
                continue
            slots.setdefault(k, v)
    # 多任务模型常只给 goal，不给 subtasks；这里从原文补出两个诉求，
    # 让 Plan-and-Solve 分别走确定性路由，而不是被单点规划器吞掉（I2）。
    if intent == "multi_task" and len(slots.get("subtasks") or []) < 2:
        tasks = _fallback_multi_tasks(question)
        if len(tasks) >= 2:
            slots["subtasks"] = tasks
    criteria = obj.get("criteria") if isinstance(obj.get("criteria"), dict) else {}
    def terms(key):
        values = criteria.get(key, [])
        if isinstance(values, str):
            values = [values]
        if not isinstance(values, list):
            return []
        return [v.strip() for v in values if isinstance(v, str) and v.strip()]

    inc, exc = terms("include"), terms("exclude")
    if intent == "executives":
        inc = list(dict.fromkeys(inc + list(EXEC_TITLE_INCLUDE)))
        exc = list(dict.fromkeys(exc + list(EXEC_TITLE_EXCLUDE)))
    slots["criteria_include"] = inc[:16]
    slots["criteria_exclude"] = exc[:20]
    try:
        confidence = float(obj.get("confidence", 0.7))
    except (TypeError, ValueError):
        confidence = 0.7
    confidence = max(0.0, min(1.0, confidence))
    evidence = _normalize_evidence(obj.get("evidence"), question, context)
    evidence_required = intent in _EVIDENCE_BOUND_INTENTS
    # 置信度是模型输出，归一化层不据此改写 next_action / need_clarify：
    # 是否澄清只由模型结构化输出（need_clarify / clarify_question / next_action）决定。
    need_clarify = str(obj.get("need_clarify", "")).strip().lower() in {"true", "1"}
    clarify_question = str(obj.get("clarify_question") or "").strip()[:120]
    next_action = str(obj.get("next_action") or "").strip()
    if next_action not in _NEXT_ACTIONS:
        next_action = "ask_clarify" if need_clarify else "commit"
    if next_action == "ask_clarify":
        need_clarify = True
        if not clarify_question:
            clarify_question = "能补充一下具体对象或范围吗？"
    sub_intents = _normalize_sub_intents(obj.get("sub_intents"))
    # 自指岗位 handoff 不再由归一化层按问题文本改写模型意图；
    # 这里只做意图 JSON 的字段归一，业务裁决归属 intent_layer。
    shape = str(obj.get("answer_shape") or "").strip()
    if shape not in ("list", "count", "yes_no", "profile", "relationship",
                     "advice", "action", "text"):
        shape = {"role_members": "list", "dept_members": "list", "executives": "list",
                 "person_profile": "profile", "relationship": "relationship"}.get(intent, "text")
    model_subs = _model_sub_questions(obj.get("sub_questions"), question)
    decision = {
        "intent": intent,
        # 能力直出观测（P2 续）：capability 是实际用来路由的能力；
        # intent_raw 是模型原始标签（仅在能力覆盖标签时有值）；
        # capability_conflict 是被丢弃的未登记能力。
        "capability": capability,
        "capability_conflict": capability_conflict,
        "goal": str(obj.get("goal") or "").strip()[:120],
        "reasoning": str(obj.get("reasoning") or "").strip()[:200],
        "sub_questions": model_subs or _fallback_sub_questions(question),
        # 子问题来源：model=模型拆的（intent_layer 可据此升级 multi_task）；
        # fallback=正则兜底切分（只能用于覆盖校验，不得改写模型意图）。
        "sub_questions_source": "model" if model_subs else "fallback",
        "sub_intents": sub_intents,
        "slots": slots,
        "answer_shape": shape,
        "scope": str(obj.get("scope") or "").strip()[:40],
        "confidence": confidence,
        "evidence": evidence,
        "competing_intents": _normalize_competing(obj.get("competing_intents")),
        "plan": _normalize_plan(obj.get("plan")),
        "next_action": next_action,
        "ambiguity": _normalize_ambiguity(obj.get("ambiguity")),
        "need_clarify": need_clarify,
        "clarify_question": clarify_question,
        "evidence_required": evidence_required,
        "source": "llm" if intent_from_model else "rule-fallback",
    }
    if capability_tag:
        decision["intent_raw"] = capability_tag
    return _with_intent_contract(decision, question)


_NORM_PUNCT_RE = re.compile(
    r"[\s，。；、,.;:：!！?？\"“”'‘’（）()\[\]【】<>《》/\\|·\-—_]+")


_MODEL_PERSON_INTENTS = {
    "person_profile", "role_members", "dept_members", "executives",
    "leader", "relationship", "self_attribute", "contact_info",
}


def _is_person_fact_question(question: str, decision: dict | None = None) -> bool:
    """是否是人员事实问题。模型决策优先；无模型时按示例语义判别。"""
    q = (question or "").strip()
    if not q or len(q) > 80:
        return False
    if decision and is_trusted_source(decision.get("source")):
        return str(decision.get("intent") or "") in _MODEL_PERSON_INTENTS
    return classify(q, "person_fact", min_score=0.55,
                    default="no").label == "yes"


def _norm_text(s: str) -> str:
    """证据比对用的归一化：去空白/标点，保留括号内姓名，统一小写"""
    return _NORM_PUNCT_RE.sub("", str(s or "")).lower()


def _name_query(name: str) -> str:
    base = re.split(r"[（(]", str(name or ""))[0].strip()
    return base or str(name or "").strip()


# 入站层把被引用的原文前置成一行：[引用@某人] 原文 / 【引用】原文。
# 引用上下文的唯一定义在 app.agent_core.common.text（门禁层也要用同一口径）。
from app.agent_core.common.text import ask_text as _ask_text  # noqa: F401
from app.agent_core.common.text import strip_quoted  # noqa: F401


# 职级从高到低；钉钉职位字段里没有 CEO，用中文职务兜底
_TOP_LEADER_ROLES = ["董事长", "总裁", "首席执行官", "总经理", "创始人"]
