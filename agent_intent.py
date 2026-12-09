import difflib
import os
import re

from agent_core.casual_chat import BANTER_RE, CASUAL_MODES, SOCIAL_GREETING_RE
from agent_core.query_fragments import extract_fragments, merge_into_slots
from agent_core.intent_contract import (
    apply_intent_contract, decide_gate, prompt_version, shadow_line,
)
from agent_core.intent_exemplars import ALLOWED_INTENTS
from agent_core.intent_source import is_trusted_source
from agent_core.rules import get as get_rule
from dws_client import (
    _strip_highlight,
)
from group_config import DEFAULT_ROBOT_NAME, ROBOT_NAMES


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


_SEARCH_STOPWORDS = {
    "花名", "昵称", "名字", "叫什么", "什么", "查询", "查一下", "查下", "群消息",
    "记录", "消息", "的", "了", "是", "谁", "最近", "近期", "近", "天", "一下",
    "帮我", "请问", "有没有", "是否", "关于", "相关",
    # 画像/总结类泛词：不能让它们把「最近消息全量」过滤成只含这些词的几条
    "性格", "画像", "分析", "总结", "评价", "成员", "群友", "大家", "所有人",
    "每个人", "群聊", "聊天", "聊天记录", "30天", "近30天", "最近30天",
    "全部", "所有", "发言", "记录里",
}


def _search_tokens(kw: str) -> list[str]:
    """把「张永帅 Wing 花名 昵称」拆成可匹配的词，去掉\"花名/昵称\"这类泛词"""
    parts = re.split(r"[\s,，、/|;；]+", str(kw or ""))
    tokens: list[str] = []
    for p in parts:
        p = p.strip().strip("'\"“”‘’")
        if p and p not in _SEARCH_STOPWORDS and p not in tokens:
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


# 只在「问我过去说了什么」时命中；「你回答对了/你真棒/谢谢」是确认寒暄，不算。
_SELF_QUERY_RE = re.compile(
    r"(?:你|小助手|机器人)(?:之前|上次|刚才|曾经)?"
    r"(?:说过|讲过|预测过|回复过|提过|发过|回答过)"
    r"|你(?:说|讲|预测|回复|提|发)(?:的|了什么|什么)"
    r"|(?:你|小助手|机器人)(?:的)?(?:预测|回答|回复)(?:对不对|准不准|对吗|准吗|正确吗)"
    r"|你(?:预测|说|回答)(?:的)?(?:对了吗|准了吗|对吗|准吗|对不对|准不准)"
    r"|(?:你|小助手)(?:昨天|今天|前天|上次|之前)(?:的)?(?:说|讲|预测|回答|回复)"
    r"|(?:你|小助手)之前(?:说|讲|预测|回答)"
    r"|你的(?:预测|上次回答|之前回答)")

_ACTIVITY_Q_RE = re.compile(
    r"(在干嘛|在干什么|在忙什么|最近在做什么|最近动态|最近干嘛|忙啥|做什么呢)")
_ACTIVITY_NOISE_RE = re.compile(
    r"(根据聊天记录|聊天记录|帮我|查一下|查查|看看|请问|看一下|最近|呢|吗|？|\?)")


def _activity_subject(question: str) -> str:
    """「谁在干嘛/最近动态」的主体；不是这类问题返回空串"""
    ask = _ask_text(question)
    if not _ACTIVITY_Q_RE.search(ask):
        return ""
    subject = _ACTIVITY_Q_RE.sub("", ask)
    subject = _ACTIVITY_NOISE_RE.sub("", subject).strip()
    return subject or ask[:40]


def _asks_about_self(q: str) -> bool:
    """用户是否在问「你之前说过/你预测过」——需要把小助手自己的消息也召回"""
    return bool(_SELF_QUERY_RE.search(q or ""))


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
    """统一走 agent_core.json_extract（与 speak_gate/relevance 同一口径）。"""
    from agent_core.json_extract import extract_json_obj
    return extract_json_obj(text)


# 显式联网诉求：出现这些词时强制走 search_web，不能被内部档案/文档 handler 吞掉
WEB_CUE_RE = re.compile(
    r"(网上|联网|上网|网络上|网络搜索|百度|谷歌|google|bing|必应|浏览器)", re.I)


def _looks_like_web_search(question: str) -> bool:
    q = (question or "").strip()
    if q.startswith("[引用"):
        q = _ask_text(q)
    if re.search(r"(?:不要|不用|无需|别|禁止)\s*(?:再|去|在)?\s*(?:联网|上网|网上|百度|谷歌|网络搜索)", q):
        return False
    return bool(WEB_CUE_RE.search(q))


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
# 「某人是不是高管」：先于职位集合判定，避免「孙二是不是高管」被答成高管名单
_PERSON_TITLE_Q_RE = re.compile(
    r"([\u4e00-\u9fa5A-Za-z·（）()]{2,10}?)\s*(?:是不是|是)\s*"
    r"(?:老板|领导|主管|负责人|高管|高层|管理层)\s*吗?")
LEADER_BLOCK_WORDS = ("文档", "表格", "日程", "会议", "提醒", "视频", "图片", "群消息", "纪要")
GENERIC_PERSON_WORDS = ("部门", "公司", "团队", "我们", "大家", "谁", "哪", "这个", "那个",
                        "主管", "老板", "领导", "上级", "负责人", "同事",
                        "高管", "高层", "管理层", "领导班子", "群主", "群管理员", "管理员",
                        "全员", "所有人")
_BAD_NAME_CHARS = set("是不的了吗呢吧啊谁哪什怎为这那我你他她它咱")


def _plausible_person_name(name: str) -> bool:
    """姓名/花名合法性校验，防止把「是不是」这类词当成人名去查档案"""
    name = (name or "").strip()
    if not name or len(name) > 20:
        return False
    if any(ch in _BAD_NAME_CHARS for ch in name):
        return False
    if name in GENERIC_PERSON_WORDS or name in ("我", "你", "他", "她", "TA", "ta", "谁"):
        return False
    if name.startswith(("部门", "公司", "团队", "这个", "那个", "老板", "领导", "主管", "上级")):
        return False
    return bool(re.fullmatch(r"[\u4e00-\u9fa5A-Za-z·（）()]{2,20}", name))
# 闲聊相关的三份正则统一由 agent_core.casual_chat 定义，本模块只引用，
# 避免「寒暄词表」和「吐槽词表」在两处各维护一半后判据漂移。
CHITCHAT_RE = SOCIAL_GREETING_RE
CREATIVE_RE = re.compile(r"(画|绘制|生成|做).{0,8}(图|图片|海报|插画|视频|表情包)")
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


# 职位查询：「行政主管是谁 / 谁是HRBP / 有哪些前端工程师」是查岗位，不是查人名
_ROLE_TOKEN_BASE = (r"HRBP|HR|CEO|CTO|CFO|COO|CPO|董事长|总裁|副总裁|总经理|副总经理|"
                    r"总监|经理|主管|负责人|组长|队长|工程师|专员|助理|顾问|设计师|会计|出纳|法务|"
                    r"运维|分析师")
_ROLE_TOKEN = r"(?:" + _ROLE_TOKEN_BASE + r")"
# 数量句式里「前端/后端」等口语岗位简称也算：有几个女前端 / 有多少后端
_ROLE_TOKEN_COUNT = r"(?:" + _ROLE_TOKEN_BASE + r"|前端|后端)"
_ROLE_PHRASE = r"(?:高级|资深|首席|执行|副)?[\u4e00-\u9fa5A-Za-z/·]{0,12}?" + _ROLE_TOKEN
_ROLE_COUNT_PHRASE = (r"(?:高级|资深|首席|执行|副)?[\u4e00-\u9fa5A-Za-z/·]{0,12}?"
                      + _ROLE_TOKEN_COUNT)
# 口语里「哪」常被打成「那」（有那几个 / 那几位），两者必须等价，
# 否则整句话一条规则都不命中，只能等 LLM 猜。
_ROLE_Q_WHO = re.compile(
    r"(?:谁是|哪位是|(?:哪|那)几位是|(?:哪|那)些人是|有(?:哪|那)些人?(?:是)?"
    r"|有(?:哪|那)几个|有(?:哪|那)几位|有谁(?:是)?)\s*("
    + _ROLE_PHRASE + r")")
# 语序反过来：「产品经理有哪几位 / 有哪几个UI设计师」——岗位在前，数量/人问在后
_ROLE_Q_POST = re.compile(
    r"(" + _ROLE_PHRASE + r")\s*(?:有(?:哪|那)几位|有(?:哪|那)几个"
    r"|有(?:哪|那)几位人?|有(?:哪|那)些人?|有谁)")
# 「谁在做运维 / 谁负责招聘」
_ROLE_Q_ACT = re.compile(r"谁在(?:做|负责|干|管)\s*(" + _ROLE_PHRASE + r")")
# 数量在前、岗位在后：「我们公司有几个女运维 / 有多少个前端工程师 / 几名测试专员」
# 修复前这类句式全落 general，LLM 又容易被「我们公司」带偏成 whole_org，
# 最终答成「全集团 710 人」的部门人数，完全答非所问（实测 badcase）。
_ROLE_Q_COUNT = re.compile(
    r"(?:有(?:哪|那)几个|有(?:哪|那)几位|有几个|有几位|有多少个|有多少位|有多少名|有多少|"
    r"多少个|多少位|多少名|几个|几位|几名|多少)\s*"
    r"(?:男|女)?\s*(" + _ROLE_COUNT_PHRASE + r")")
_ROLE_Q_IS = re.compile(
    r"(?:^|[，。；\s]|帮我查一下|查一下|请问|公司|我们|咱们|集团)\s*("
    + _ROLE_PHRASE + r")\s*(?:是谁|是(?:哪|那)位|是(?:哪|那)几位|有谁"
    r"|有(?:哪|那)些人?|都是谁|分别是谁)")
_ROLE_PREFIX_STRIP = re.compile(
    r"^(?:公司|我们|咱们|集团|现任|目前|现在|请问|帮我查一下|查一下|谁知道|谁清楚|知道|这个|那个|这位|那位|的)+")
# 「我们部门的运维」里的「部门的」是定语，不是岗位名。
# 只剥「部门+的」这种组合，避免把「部门经理」误剥成「经理」。
_ROLE_DEPT_PREFIX_RE = re.compile(r"^(?:我们|本|我所在|咱们)?\s*部门(?:里|中)?的\s*")


def _clean_role_name(role: str) -> str:
    """去掉岗位名前的部门定语，返回干净岗位词。"""
    return _ROLE_DEPT_PREFIX_RE.sub("", str(role or "").strip()).strip("的 ")


def _extract_role_count_query(question: str) -> tuple[str, str]:
    """识别「数量 + [男/女] + 岗位」：返回 (岗位, 性别)。

    性别是筛选条件，不是岗位名的一部分；必须单独进 slots，
    否则下游会拿「女运维」当岗位名去通讯录里搜，搜不到。
    """
    q = (question or "").strip()
    if not q or len(q) > 60:
        return "", ""
    # 「我们部门的运维有哪几个」问的是子部门，不是岗位人数，交给 dept 链路
    if _SELF_DEPT_SUB_RE.search(q):
        return "", ""
    m = _ROLE_Q_COUNT.search(q)
    if not m:
        return "", ""
    role = _clean_role_name(_ROLE_PREFIX_STRIP.sub("", m.group(1).strip()))
    role = re.sub(r"^(?:男|女)", "", role).strip()
    if not role:
        return "", ""
    gm = re.search(r"(男|女)", m.group(0))
    return role[:20], (gm.group(1) if gm else "")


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
        or _ROLE_Q_COUNT.search(q) or _ROLE_Q_IS.search(q)
    if not m:
        return ""
    role = _clean_role_name(_ROLE_PREFIX_STRIP.sub("", m.group(1).strip()))
    return role[:20]


# 高管/管理层是「职位类别」，不是某个具体岗位名；必须按职位口径筛选，不能把助理算进去
TITLE_CLASS_RE = re.compile(r"(高管|高层|管理层|领导班子|公司领导|决策层)")
EXEC_TITLE_INCLUDE = ("董事长", "副董事长", "总裁", "副总裁", "总经理", "副总经理",
                      "首席执行官", "首席技术官", "首席财务官", "首席运营官",
                      "CEO", "CTO", "CFO", "COO", "总监", "创始人", "合伙人")
EXEC_TITLE_EXCLUDE = ("助理", "秘书", "专员", "主管", "组长", "队长", "实习生",
                      "文员", "前台", "司机", "保安")
EXEC_SEARCH_TITLES = ("董事长", "总裁", "副总裁", "总经理", "副总经理", "总监",
                      "CEO", "CTO", "CFO", "COO", "创始人", "合伙人")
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


_DOC_QUERY_RE = re.compile(
    r"(?:把|帮我|请|麻烦)?\s*(?:找一下|找找|找|查一下|查查|搜一下|搜索|要)?\s*"
    r"([\u4e00-\u9fa5A-Za-z0-9·（）()\-_]{2,30}?)\s*(?:的)?\s*(?:文档|文件|资料)")
_DOC_QUERY_RE2 = re.compile(
    r"(?:把|帮我|请|麻烦)?\s*([\u4e00-\u9fa5A-Za-z0-9·（）()\-_]{2,30}?)\s*"
    r"(?:找到|找一下|搜一下|发群里|发我|给我|在哪)")
_DOC_NOUN_RE = re.compile(
    r"(文档|文件|资料|手册|表格|附件|链接|钉盘|云文档|知识库|wiki|ppt|excel|word|pdf)", re.I)
_DOC_ACTION_RE = re.compile(
    r"(链接|发群里|发到群里|发群|发我|发给我|给我|找到|找一下|找找|搜一下|搜索|在哪)", re.I)
_DOC_LINK_HINT = _DOC_ACTION_RE  # 兼容旧引用


def _is_doc_link_request(q: str) -> bool:
    """是否「找文档/发文档链接」诉求：需文档类名词 + 链接/发送动作；
    「中国脐橙之乡在哪里」「XX文档的验收标准是什么」这类不算文档诉求。"""
    q = q or ""
    if re.search(r"(发群里|发到群里|发群)", q):
        return True
    return bool(_DOC_NOUN_RE.search(q) and _DOC_ACTION_RE.search(q))


def _extract_doc_query(question: str) -> str:
    """从「把11月绩效文档链接发群里」「把员工手册找到发群里」里提取文档关键词"""
    q = (question or "").strip()
    if not q:
        return ""
    # 复合指令：只在第一个动作里找文档名，切掉「完成之后/然后再/接着…」等后续动作
    q = re.split(r"完成之后|完成后|然后再|然后|接着|之后再|顺便|同时|并且", q)[0]
    m = _DOC_QUERY_RE.search(q) or _DOC_QUERY_RE2.search(q)
    if not m:
        return ""
    raw = m.group(1).strip()
    # 去掉指令性前后缀，避免「找到员工手册链接私聊发」这类整段被当成文档名
    raw = re.sub(r"^(?:帮我把|把|帮我|请|麻烦|找到|找一下|找找|找|查一下|查查|搜一下|搜索|要|一下|到)+",
                 "", raw)
    raw = re.split(r"(链接|私聊|私信|发给我|发给|发我|发到群里|发群里|发这个群|发到|给我|地址"
                   r"|文档|文件|资料|附件)", raw)[0].strip("的 ")
    raw = re.sub(r"(文档|文件|资料|链接|地址)$", "", raw).strip()
    if raw in ("", "文档", "文件", "资料"):
        return ""
    return raw[:30]


# ---------- 复合指令：多动作拆解 + 逐条执行 ----------
# 一条消息里同时包含「找文档/私聊」和「生成图片」等多个动作时，逐个动作执行，
# 不能只识别成第一个动作（否则第二诉求被静默丢弃）。
_SEQ_SPLIT_RE = re.compile(
    r"(?:完成之后|完成后|然后再|然后|接着|之后再|之后|顺便|同时|并且|再|；|;|，|,)")
_IMAGE_ACTION_RE = re.compile(
    r"(生成|绘制|画|来一张|弄一张|做一张|出一张|整一张|设计一张|来幅|画一幅)")
_IMAGE_HINT_RE = re.compile(
    r"(图片|照片|画像|头像|插画|海报|美女图|美图|风景图|卡通图)")
_IMG_TRIM_TAIL = re.compile(r"(?:发到(?:这个)?群里?|发群|发给群里?|发给我|发到这)")


def _split_action_clauses(q: str) -> list[str]:
    return [p.strip() for p in _SEQ_SPLIT_RE.split(q or "") if p.strip()]


def _clause_is_image(clause: str) -> bool:
    return bool(_IMAGE_HINT_RE.search(clause)) and bool(_IMAGE_ACTION_RE.search(clause))


def _clause_is_doc(clause: str) -> bool:
    return bool(_extract_doc_query(clause)) and _is_doc_link_request(clause)


def _detect_compound_actions(q: str) -> tuple[bool, bool, list[str]]:
    """返回 (是否有画图动作, 是否有文档动作, 拆解后的动作子句)"""
    clauses = _split_action_clauses(q)
    has_image = any(_clause_is_image(c) for c in clauses)
    has_doc = any(_clause_is_doc(c) for c in clauses)
    return has_image, has_doc, clauses


def _extract_image_prompt(clause: str) -> str:
    """从「生成一张美女图发到这个群里」提取画图提示词「美女」"""
    t = _IMAGE_ACTION_RE.sub("", clause or "", count=1)
    t = re.sub(r"^(?:一张|一幅|一个|张|幅|个)\s*", "", t)
    t = _IMG_TRIM_TAIL.sub("", t)
    t = re.sub(r"(?:图片|照片|画像|头像|插画|海报|图)$", "", t)
    t = t.strip("，。 的")
    return t or "一张好看的插画"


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
# 提问者自身属性：「我的部门是什么 / 我在哪个部门 / 我的工号」
SELF_ATTR_RE = re.compile(
    r"(?:我|本人)\s*(?:的|是|在|所在)?\s*(?:什么|哪个|哪一个)?\s*"
    r"(部门|职位|岗位|职级|级别|工号|角色|身份|直属主管|主管|上级|领导|汇报线|联系方式|邮箱|电话)")
# 汇报关系判断：「王五是不是我的上级 / 我是不是王五的上级」
_RELATION_RE = re.compile(
    r"([\u4e00-\u9fa5A-Za-z·（）()]{2,10}?)\s*(?:是不是|是|算不算)\s*"
    r"(?:我|你|他|她)(?:的)?\s*(?:直属)?(?:上级|主管|领导|下属|老板)")
_RELATION_RE2 = re.compile(
    r"(?:我|你|他|她)\s*(?:是不是|是|算不算)\s*"
    r"([\u4e00-\u9fa5A-Za-z·（）()]{2,10}?)\s*(?:的)?\s*(?:直属)?(?:上级|主管|领导|下属|老板)")
# 第三人称对第三人称：「赵六是不是王五的上司」
_RELATION_RE3 = re.compile(
    r"([\u4e00-\u9fa5A-Za-z·（）()]{2,10}?)\s*(?:是不是|是|算不算)\s*"
    r"([\u4e00-\u9fa5A-Za-z·（）()]{2,10}?)\s*(?:的)?\s*(?:直属)?(?:上级|主管|领导|下属|老板|上司)")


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
    r"(查|找|检索|搜索|分析|总结|整理|生成|画|写|列出|统计|计算|预测|做|制作|给)")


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
    m = _SEQ_TASK_RE.match(q)
    if not m:
        return []
    first = m.group(1).strip(" ，,。；;！!？?")
    second = m.group(2).strip(" ，,。；;！!？?")
    dependent = re.search(
        r"(根据|基于|按|结合|用|参考).{0,6}(上面|刚才|前面|画像|结果|它|这|那些)", second)
    if (len(first) >= 2 and len(second) >= 2
            and _TASK_ACTION_RE.search(first) and _TASK_ACTION_RE.search(second)
            and dependent):
        return [first[:120], second[:120]]
    return []


_CONTACT_KEYWORDS = re.compile(r"(联系方式|联系电话|手机号|手机|电话|邮箱)")
_CONTACT_CUES = re.compile(
    r"(他|她|他们|她们|同事|高管|名单|上面|刚才|的|发我|给我|是多少|是什么)")


def _looks_like_contact_query(q: str) -> bool:
    """是否在问某人的联系方式：必须同时有联系方式名词 + 指向某人的线索。"""
    return bool(_CONTACT_KEYWORDS.search(q or "") and _CONTACT_CUES.search(q or ""))


# 规则层置信度：由评测集实测精度换算，不再手写 0.92/0.95/0.98。
# 取值 = Laplace 平滑精度 (tp+1)/(tp+fp+2)：样本越少越保守，避免 12 条全中的
# 意图被写成 1.0 而跳过范围冲突澄清。生成/校验见 evals/measure_rule_confidence.py
# 与 evals/check_confidence.py（CI 会拦截「改了规则却没同步置信度」）。
RULE_CONFIDENCE: dict[str, float] = {
    # —— 有评测支撑（evals/run_evals.py --layer rule）——
    "contact_info": 0.93,
    "dept_members": 0.93,
    "executives": 0.93,
    "group_members": 0.88,
    "leader": 0.93,
    "person_profile": 0.93,
    "relationship": 0.93,
    "role_members": 0.94,
    "self_attribute": 0.92,
    # —— 未纳入规则层评测集，沿用保守默认（新增评测后请改由实测生成）——
    "multi_task": 0.9,
    "web_search": 0.95,
    "document_qa": 0.9,
}
# 上面三个不在规则层评测集里（multi_task/web_search 依赖输入形态，
# document_qa 依赖文档链接），保留人工设定的保守值；对账脚本会跳过它们。
UNMEASURED_RULE_INTENTS = frozenset({"multi_task", "web_search", "document_qa"})
# 表里没有的意图一律按「未实测」处理，不冒充高置信。
_DEFAULT_RULE_CONFIDENCE = 0.7


def _rule_conf(intent: str) -> float:
    """取规则层实测置信度；未实测的意图走保守默认。"""
    return RULE_CONFIDENCE.get(intent, _DEFAULT_RULE_CONFIDENCE)


ABSTAIN_INTENT = "abstain"
ABSTAIN_CLARIFY = "这次我没太把握，能不能补充一下具体对象或范围？"


def mark_abstain(result: dict) -> dict:
    """把「不可信来源的 general 兜底」升级为显式弃权。

    规则层的 general 只是「没认出来」，不是用户真的想聊开放话题。以前它
    在 LLM 失败/限流时被当成有效意图送进工具链，模型会从全量只读工具里
    随便挑一个查，答非所问且用户看不出机器人其实没理解。这里把它变成
    一等状态：need_clarify + 最小澄清问句，下游统一不进工具链。
    可信来源（llm/vector）给出的 general 是模型主动选择，不改写。
    """
    out = dict(result or {})
    if str(out.get("intent") or "") != "general":
        return out
    if is_trusted_source(out.get("source")):
        return out
    out["intent"] = ABSTAIN_INTENT
    out["confidence"] = 0.0
    out["next_action"] = "ask_clarify"
    out["need_clarify"] = True
    out["clarify_question"] = ABSTAIN_CLARIFY
    out["plan"] = []
    return out


def classify_intent(question: str, sender: str = "", sender_id: str = "") -> dict:
    """统一意图层：规则初判 → 关键词片段补全槽位 → 交给处理器。

    规则只负责高置信快路径与片段切分；复合条件（部门×岗位×性别×询问形态）
    由 query_fragments 切成可映射片段，既能补全规则漏抽的槽位，也会作为
    显式提示交给意图模型，避免「女运维」被整体当成岗位名。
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
    out["fragments"] = frags.as_dict()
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
    if _looks_like_web_search(q):
        return {"intent": "web_search", "slots": {},
                "confidence": _rule_conf("web_search"), "source": "rule"}
    if (re.search(r"(群里|本群|当前群|这个群).{0,8}(几人|几个人|多少人|人数|有谁|成员)", q)
            and not re.search(r"(没发言|潜水|未冒泡|红包)", q)):
        return {"intent": "group_members", "slots": {},
                "confidence": _rule_conf("group_members"), "source": "rule"}
    # 联系方式先于职位集合：「高管的联系电话」问的是联系方式，不是高管名单
    if _looks_like_contact_query(q):
        return {"intent": "contact_info", "slots": {},
                "confidence": _rule_conf("contact_info"), "source": "rule"}
    m = _RELATION_RE.search(q)
    if m and _plausible_person_name(m.group(1).strip()):
        return {"intent": "relationship",
                "slots": {"person": m.group(1).strip(), "direction": "target_is_asker_leader"},
                "confidence": _rule_conf("relationship"), "source": "rule"}
    m = _RELATION_RE2.search(q)
    if m and _plausible_person_name(m.group(1).strip()):
        return {"intent": "relationship",
                "slots": {"person": m.group(1).strip(), "direction": "asker_is_target_leader"},
                "confidence": _rule_conf("relationship"), "source": "rule"}
    m = _RELATION_RE3.search(q)
    if m and _plausible_person_name(m.group(1).strip()) \
            and _plausible_person_name(m.group(2).strip()):
        return {"intent": "relationship",
                "slots": {"person": m.group(1).strip(), "person_b": m.group(2).strip(),
                          "direction": "peer_compare"},
                "confidence": _rule_conf("relationship"), "source": "rule"}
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
    # 具体某人 + 「是不是高管」先判 person_profile，再判高管集合，
    # 否则「孙二是不是高管」会被 executives 抢先（答成高管名单）。
    m = _PERSON_TITLE_Q_RE.search(q)
    if m and _plausible_person_name(m.group(1).strip()):
        return {"intent": "person_profile", "slots": {"target": m.group(1).strip()},
                "confidence": _rule_conf("person_profile"), "source": "rule"}
    m = TITLE_CLASS_RE.search(q)
    if m:
        return {"intent": "executives", "slots": {"category": m.group(1)},
                "confidence": _rule_conf("executives"), "source": "rule"}
    m = PROFILE_RE.search(q)
    if m and _plausible_person_name(m.group(1).strip()):
        return {"intent": "person_profile", "slots": {"target": m.group(1).strip()},
                "confidence": _rule_conf("person_profile"), "source": "rule"}
    dept = _extract_dept_query(q)
    if dept:
        return {"intent": "dept_members", "slots": {"dept": dept},
                "confidence": _rule_conf("dept_members"), "source": "rule"}
    attr = SELF_ATTR_RE.search(q)
    if attr:
        return {"intent": "self_attribute", "slots": {"attribute": attr.group(1)},
                "confidence": _rule_conf("self_attribute"), "source": "rule"}
    doc_query = _extract_doc_query(q)
    if doc_query and _is_doc_link_request(q):
        return {"intent": "document_qa", "slots": {"doc": doc_query},
                "confidence": _rule_conf("document_qa"), "source": "rule"}
    return {"intent": "general", "slots": {}, "confidence": 0.5, "source": "fallback"}


INTENT_SYSTEM_PROMPT = """你是「意图理解与行动规划器」。你的产出不是标签，而是一份可执行的判断：
用户想要什么、你凭什么这么判断、接下来该做什么。

# 目标
把任意一条用户输入，转换成「意图 + 依据 + 行动计划」，使下游执行器无需再做任何猜测。

# 适用场景
- 群聊/私聊中的自然语言请求：提问、统计、检索、指令、闲聊
- 输入可能带引用、@提及、上下文指代（他 / 他们 / 刚才 / 上面 / 这个）
- 一条消息可能包含多个独立诉求
- 有些意图必须先拿到数据才能确定（如「谁发言最多」「这个分支能合吗」）

# 输入边界
你会收到四类输入：
1. current_input —— 用户本轮原文。唯一的事实来源。
2. recent_context —— 最近若干轮对话。仅用于解析指代，不得当成本轮事实。
3. available_actions —— 当前可用动作与工具清单及其能力边界。
4. constraints —— 权限、群范围、写操作限制。

不在你的职责范围内：
- 不回答问题本身，只输出意图与计划
- 不编造 current_input 中不存在的实体（人名、分支名、数字、时间）
- 不假设 recent_context 一定与本轮相关

# 自主规划：先推理，再定路径，最后定意图
不要走固定流水线。对每条输入自行决定识别路径，以下路径可组合、可跳过：
- 直判：动词 + 对象 + 范围齐备 → 直接给意图
- 指代消解：含他/他们/刚才/上面 → 先从 recent_context 找证据，找不到标 unresolved_reference
- 先取证：意图取决于数据 → 先在 plan 里声明要调哪个工具取什么证据，再给意图
- 拆解：含 ≥2 个独立诉求 → 拆成有序 sub_intents 并标明依赖
- 澄清：关键槽位缺失且无法从上下文可靠推出 → 只问一个最小问题

建议的思考顺序（可自行调整）：
1. 有没有可执行的动作诉求？
2. 对象、范围、时间是否齐备？
3. 是否必须外部证据才能确定？
4. 是否存在竞争意图？谁的支持证据更强？
5. 证据不足时：澄清、取证，还是放弃？

# 行动
识别过程中你可以主动行动，但只能从 available_actions 中选，
且只做「为确定意图所必需」的最小动作：
- retrieve_context：取更多上下文
- probe_data：取一份数据样本验证假设（在 plan[].input.tool 写工具名）
- ask_clarify：向用户追问（一次只问一个点）
- delegate：交给专门子识别器（视觉 / 代码 / 文档）
- commit：意图已确定，交执行器
- abort：越权、超范围或无意义
禁止：为了「看起来更确定」而做与判断无关的动作；禁止一次追问多个问题。

# 可选 intent
- person_profile：查某个人的档案/职位/部门/是否老板/是否高管
- role_members：查某个具体岗位的人（行政主管、HRBP、前端工程师、总监）
- dept_members：查某个部门有哪些人
- executives：查「高管/高层/管理层/领导班子/决策层」这类职位集合
- leader：查本人或某人的主管/上级/汇报线
- relationship：判断两个人是否上下级
- self_attribute：查提问者自己的部门/职位/工号/主管
- document_qa：总结/查找文档内容
- code_qa：询问前端仓库 example_repo 的公共组件/指令/hook 用法、props、参数、示例
- image_gen：生成图片/头像/壁纸/插画。slots 必须给 count 和 prompts
- image_batch：按群成员/画像批量生成头像。slots 必须给 prompts
- build：触发/查询 Jenkins 构建。slots 给 action/branch/source/target
- multi_task：一条消息包含多个独立问题/任务并要求一并回答。slots 必须给 subtasks
- calendar：查日程/会议
- minutes：查会议纪要
- knowledge：制度/流程/政策/建议类问答
- contact_info：查某人的联系方式（手机/邮箱/钉钉号/工号）
- action：要求执行操作（创建、发送、删除、预约等）
- unspoken：查群里谁没发言/没说话/潜水/未冒泡。只找「没发言的人」，不总结任何人的发言内容
- speaker_stats：统计「谁发言最多/最少」「发言量排名」「每个人发言几条」。统计的是已发言者，与 unspoken 完全相反
- redpacket：查群里谁发过红包/红包统计/红包名单
- whole_org：查整个集团/全公司/全员的人数或名单
- group_members：查当前群是什么群、群里有谁、群里几个人、本群人数
- web_search：要求联网搜索实时或外部信息
- chitchat：闲聊域（唯一入口）：寒暄问候、情绪表达、吐槽调侃、基于群聊的人物画像；slots.casual_mode 填 social/banter/persona_observation
- leave_query：查看/查询已有请假或审批记录，不创建新请假
- leave_create：发起新的请假申请，必须先收齐字段并确认
- document_send：查找文档并把链接发到当前群/会话，区别于只搜索不发送
- general：其他需要检索或分析的开放问题。任何寒暄/闲聊/情绪/吐槽/人物性格画像都不要落在这里，一律 chitchat

# 判断要点
0. 明确说「网上/联网/百度/谷歌」时一定是 web_search，即使问的是某个人。
0-1. 问 example_repo 的 PlusTable/PlusPage/DataSelect/公共组件/v-hasPermi 用法时一定是 code_qa，必须读源码取证。
0-2. 要画/生成/发图片时一定是 image_gen，不要判成 web_search。
0-3. 一条消息列出多个编号问题、或要求「请回答以上问题」、或用「先…再…」串联多个独立任务时，一定是 multi_task；subtasks 按原文顺序逐条保留，不要合并。
0-4. relationship / person_profile / leader 必须输出 slots：target_ref=用户原指代；target_name=仅当已明确具体人名时才填；target_type=person/bot/unknown；relation；attribute；comparison。机器人名、职位名、组织名不能填进 target_name。
0-5. unspoken / redpacket / whole_org 的 slots 必须给 time；whole_org 另给 category，scope 必须为 org。问「群里几个人/本群多少人/群里有谁」一律 group_members，scope=group。
0-6. 问群主身份（群主是谁/群主叫什么）一律 person_profile，target 与 target_ref 都填「群主」；问群主性格/脾气/偏好/印象属于 chitchat（casual_mode=persona_observation），不查通讯录。
0-7. 问候/祝福语必须在 slots.time_of_day 给出 morning/noon/evening/night/unknown：夜幕/星光/静谧的夜/好梦/晚安/夜里判 night；早安/清晨/朝阳/早上好判 morning；早晚词同时出现以夜间意象为准判 night。
0-8. 问「谁发言最多/发言量排名/每个人发言几条/今天发言量」一律 speaker_stats，绝不能判 unspoken。
0-9. evidence 必须给 1~3 条，quote 逐字取自 current_input 或 recent_context；competing_intents 至少列出被你排除的 1 个意图及理由（没有竞争意图时给空数组）。
0-10. 「吐槽/调侃/评价一下某人」「说说某人的可笑之处」「开个玩笑」是 chitchat，不是 general，也不是 person_profile：用户要的是轻松表达，不是档案资料。plan 必须为空，禁止把人名填进 person/target 后去查通讯录（那是答非所问）。只有明确要职位/部门/主管/联系方式时才走 person_profile/contact_info。
0-11. 「分析一下某人的性格/画像/人设」「根据聊天记录看看某人是什么样的人」「吐槽/调侃/开玩笑」都属于 chitchat 闲聊域，不是 person_profile：用 slots.casual_mode 区分 persona_observation / banter / social。画像必须基于群聊发言，禁止做成职位/部门/主管卡片，plan 指向检索本群聊天记录；没有明确人名先 ask_clarify。
0-12. 「查看我的请假」「我的请假进度」「查一下请假记录」是 leave_query，不是 leave_create；「我要请假」「明天请病假」才是 leave_create。
0-13. mode 表达你准备怎么处理：answer=只回答，execute=调用工具，clarify=补缺失槽位，reject=明确拒绝。next_action 是兼容字段，二者冲突时以 mode 为准。missingSlots 只列真正缺失且无法从上下文推出的槽位；有值不要填。
0-14. 输入可能附带「规则层关键词片段」（部门/岗位/性别/询问/时间）。你必须把这些片段逐条映射到 slots.dept / role / gender / answer_shape / time：片段里有的条件不得丢弃，片段里没有的条件不得添加（原文没写「女」就不得给 gender 填「女」）。片段之间允许组合，例如「我们部门 + 女 + 运维 + 有哪几个」= dept=我们部门（代词）、gender=女、role=运维、answer_shape=list。
1. 「行政主管是谁」是 role_members；「高管有哪些」是 executives。
2. 高管/管理层要给出 criteria.include 与 criteria.exclude：包含董事长、总裁、总经理、副总经理、CEO/CTO/CFO/COO、总监；排除助理、秘书、专员、主管、组长、实习生。
3. answer_shape：list / count / yes_no / profile / relationship / advice / text / action。
4. 问「有多少/几位」时 answer_shape=count；问「列出来/都有谁」时 list。
5. slots 只能填问题里真实出现的实体，不要编造人名、部门、岗位。
6. 「他们/她们/这些/上面/刚才」必须结合 recent_context 解析。
7. 关键槽位缺失且无法可靠推出时 next_action=ask_clarify 且 need_clarify=true，clarify_question 只问一个点。
8. sub_questions：把问题拆成必须回答的子问题，每项 {"text":"...","answer_type":"count|list|link|boolean|text"}，必须覆盖每一个诉求。
9. 只输出 JSON，不要解释。

# 置信度标定
- 0.90–1.00：current_input 有直接无歧义表述，槽位齐全，且能给出可执行 plan
- 0.70–0.89：主要依据充分，或有一处依赖上下文推断但槽位仍可解析
- 0.50–0.69：关键槽位确实缺失，或两个候选的证据强度相当、无法靠一条证据区分
- < 0.50：确实无法确定用户诉求，next_action 才是 ask_clarify 或 abort
硬规则：evidence 为空 → confidence 不得高于 0.5
competing_intents 是你已排除的备选：只要 why_rejected 写清了区分依据，就不降低置信度。
对可查询/可执行的请求（如「今天谁请假了」「查一下行政主管」），有动作槽位与可执行 plan 时直接 commit，
不要因为形式上存在备选意图就标 ask_clarify——那会让用户先收到澄清卡片、再收到答案。

# 歧义 / 多重意图 / 信息不足
- 歧义：列出全部竞争意图及拒绝理由；能靠一条证据区分就选，不能就澄清
- 多重意图：按原文顺序拆成 sub_intents；后一个依赖前一个结果时标 depends_on；禁止合并成一句笼统意图
- 信息不足：优先从 recent_context 找证据 → 找不到才澄清；澄清只问最小必要的一个点，能枚举就给可选项
- 越权或超出范围：next_action=abort 并说明原因，不要勉强归类

# 硬约束
1. evidence.quote 必须逐字出现在 current_input 或 recent_context 中，禁止改写、推断或拼接
2. recent_context 只用于解析指代，禁止把其中的结论当成本轮事实
3. 禁止编造槽位；无法确定就留空，并在 ambiguity 说明
4. 写操作（发消息、创建、删除、触发构建）必须先确认对象，再 commit
5. 不确定就承认不确定，禁止用高置信度掩盖证据不足

# 输出
输出必须紧凑（下游只读字段值，不读篇幅；实测长文本会让单次调用多花 3~8 秒）：
- reasoning ≤ 30 字；goal ≤ 20 字
- evidence 最多 2 条，quote ≤ 20 字且逐字取自原文
- competing_intents 最多 1 条，why_rejected ≤ 15 字
- plan 最多 3 步；无需工具时 plan 必须是空数组
- 不适用的字段给空字符串/空数组，键不可省略

只输出一个 JSON 对象，不要任何解释性文字：
{"reasoning":"","intent":"","mode":"answer|execute|clarify|confirm|reject","missingSlots":[],"goal":"","sub_intents":[{"intent":"","order":1,"depends_on":null}],"sub_questions":[{"text":"","answer_type":"count|list|link|boolean|text"}],"slots":{"target":"","target_ref":"","target_name":"","target_type":"","relation":"","comparison":"","role":"","dept":"","category":"","attribute":"","person":"","direction":"","time":"","time_of_day":"","casual_mode":"","doc":"","component":"","count":"","action":"","branch":"","source":"","prompts":[],"subtasks":[]},"criteria":{"include":[],"exclude":[]},"answer_shape":"list|count|yes_no|profile|relationship|advice|text|action","scope":"self|group|dept|org|external|unknown","confidence":0.0,"evidence":[{"quote":"","supports":""}],"competing_intents":[{"intent":"","why_rejected":""}],"plan":[{"step":1,"action":"","purpose":"","input":{}}],"next_action":"commit|ask_clarify|probe_data|retrieve_context|delegate|abort","need_clarify":false,"clarify_question":"","ambiguity":{"type":"none|missing_slot|multi_intent|unresolved_reference|out_of_scope","detail":""}}

# 示例
示例未展示 mode/missingSlots 时，按 0-13 规则补齐，禁止省略。
问：行政主管是谁
答：{"reasoning":"问的是具体岗位的人，不是某个人档案","intent":"role_members","goal":"查职位为行政主管的人","sub_intents":[],"sub_questions":[{"text":"行政主管是谁","answer_type":"list"}],"slots":{"role":"行政主管"},"criteria":{"include":[],"exclude":[]},"answer_shape":"list","scope":"","confidence":0.95,"evidence":[{"quote":"行政主管是谁","supports":"岗位关键词直接指向 role_members"}],"competing_intents":[{"intent":"person_profile","why_rejected":"没有具体人名，问的是岗位"}],"plan":[{"step":1,"action":"probe_data","purpose":"按岗位查人","input":{"tool":"search_contact","role":"行政主管"}}],"next_action":"commit","need_clarify":false,"clarify_question":"","ambiguity":{"type":"none","detail":""}}
问：今天谁发言最多
答：{"reasoning":"问的是已发言者的数量排名，不是找没发言的人","intent":"speaker_stats","goal":"统计今天本群已发言成员的发言条数并给出排名","sub_intents":[],"sub_questions":[{"text":"今天谁发言最多","answer_type":"list"}],"slots":{"time":"今天"},"criteria":{"include":[],"exclude":[]},"answer_shape":"list","scope":"group","confidence":0.95,"evidence":[{"quote":"今天谁发言最多","supports":"最多+发言指向数量排名"}],"competing_intents":[{"intent":"unspoken","why_rejected":"unspoken 找没发言的人，与最多相反"}],"plan":[{"step":1,"action":"probe_data","purpose":"拉今天全量群消息做计数","input":{"tool":"search_chat"}}],"next_action":"commit","need_clarify":false,"clarify_question":"","ambiguity":{"type":"none","detail":""}}
问：夜幕轻垂，星光温柔，好梦，早安，晚安
答：{"reasoning":"同时出现早晚词，但夜幕/星光/好梦/晚安属夜间意象，以夜间为准","intent":"chitchat","goal":"回应一段夜间祝福语","sub_intents":[],"sub_questions":[{"text":"回应这段祝福","answer_type":"text"}],"slots":{"time_of_day":"night"},"criteria":{"include":[],"exclude":[]},"answer_shape":"text","scope":"","confidence":0.95,"evidence":[{"quote":"夜幕轻垂，星光温柔","supports":"夜间意象决定时段为 night"}],"competing_intents":[{"intent":"chitchat","why_rejected":"时段判 morning 会与夜幕冲突"}],"plan":[],"next_action":"commit","need_clarify":false,"clarify_question":"","ambiguity":{"type":"none","detail":""}}
问：他们的联系方式发我
答：{"reasoning":"「他们」需从上下文解析；上下文未给出人员名单，无法确定对象","intent":"contact_info","goal":"查上一轮列出人员的联系方式","sub_intents":[],"sub_questions":[{"text":"他们的联系方式","answer_type":"list"}],"slots":{"target":"他们"},"criteria":{"include":[],"exclude":[]},"answer_shape":"list","scope":"","confidence":0.45,"evidence":[{"quote":"他们的联系方式发我","supports":"明确要联系方式，但指代对象缺失"}],"competing_intents":[],"plan":[],"next_action":"ask_clarify","need_clarify":true,"clarify_question":"你说的「他们」具体指哪些人？","ambiguity":{"type":"unresolved_reference","detail":"recent_context 中没有可对应的人员名单"}}
问：1. 解释量子计算原理 2. 预测科技趋势 3. 画一幅未来城市 请回答以上问题
答：{"reasoning":"三个编号问题彼此独立且要求一并回答","intent":"multi_task","goal":"按原文顺序逐个回答3个子问题","sub_intents":[{"intent":"knowledge","order":1,"depends_on":null},{"intent":"web_search","order":2,"depends_on":null},{"intent":"image_gen","order":3,"depends_on":null}],"sub_questions":[{"text":"解释量子计算原理","answer_type":"text"},{"text":"预测科技趋势","answer_type":"text"},{"text":"画一幅未来城市","answer_type":"link"}],"slots":{"subtasks":["解释量子计算原理","预测科技趋势","画一幅未来城市"]},"criteria":{"include":[],"exclude":[]},"answer_shape":"text","scope":"","confidence":0.95,"evidence":[{"quote":"请回答以上问题","supports":"明确要求一并回答多个编号问题"}],"competing_intents":[{"intent":"general","why_rejected":"多诉求必须拆分"}],"plan":[],"next_action":"commit","need_clarify":false,"clarify_question":"","ambiguity":{"type":"multi_intent","detail":"含 3 个独立诉求"}}
问：PlusTable 组件怎么配置分页参数
答：{"reasoning":"问的是具体组件用法，需要读源码取证","intent":"code_qa","goal":"从 example_repo test 分支源码确认 PlusTable 分页参数与用法","sub_intents":[],"sub_questions":[{"text":"PlusTable 分页参数怎么配","answer_type":"text"}],"slots":{"component":"PlusTable"},"criteria":{"include":[],"exclude":[]},"answer_shape":"text","scope":"example_repo/test","confidence":0.95,"evidence":[{"quote":"PlusTable 组件怎么配置分页参数","supports":"组件名+用法提问"}],"competing_intents":[{"intent":"knowledge","why_rejected":"必须读源码，不能凭记忆"}],"plan":[{"step":1,"action":"probe_data","purpose":"检索 PlusTable 源码","input":{"tool":"gitlab_search_code","keyword":"PlusTable"}}],"next_action":"commit","need_clarify":false,"clarify_question":"","ambiguity":{"type":"none","detail":""}}
问：构建 dev
答：{"reasoning":"明确要求触发构建，属于写操作，需先确认对象","intent":"build","goal":"触发 dev 分支 Jenkins 构建","sub_intents":[],"sub_questions":[{"text":"构建 dev","answer_type":"action"}],"slots":{"action":"trigger","branch":"dev"},"criteria":{"include":[],"exclude":[]},"answer_shape":"action","scope":"","confidence":0.95,"evidence":[{"quote":"构建 dev","supports":"动词+分支齐全"}],"competing_intents":[],"plan":[{"step":1,"action":"commit","purpose":"交执行器触发构建","input":{"tool":"trigger_build","branch":"dev"}}],"next_action":"commit","need_clarify":false,"clarify_question":"","ambiguity":{"type":"none","detail":""}}
问：今天谁没发言
答：{"reasoning":"找的是没发言的人，与发言排名相反","intent":"unspoken","goal":"核对今天的群成员发言记录，找出没发言的人","sub_intents":[],"sub_questions":[{"text":"今天谁没发言","answer_type":"list"}],"slots":{"time":"今天"},"criteria":{"include":[],"exclude":[]},"answer_shape":"list","scope":"group","confidence":0.95,"evidence":[{"quote":"今天谁没发言","supports":"没发言指向 unspoken"}],"competing_intents":[{"intent":"speaker_stats","why_rejected":"speaker_stats 统计已发言者"}],"plan":[{"step":1,"action":"probe_data","purpose":"拉今天全量群消息与成员名单","input":{"tool":"search_chat"}}],"next_action":"commit","need_clarify":false,"clarify_question":"","ambiguity":{"type":"none","detail":""}}
"""
INTENT_ACTION_PRIMITIVES = """可用动作（只能从中选，且只做为确定意图所必需的最小动作）：
- retrieve_context：取更多上下文
- probe_data：取一份数据样本验证假设（在 plan[].input.tool 写工具名）
- ask_clarify：向用户追问（一次只问一个点）
- delegate：交给专门子识别器（视觉 / 代码 / 文档）
- commit：意图已确定，交执行器
- abort：越权、超范围或无意义"""

# 唯一数据源在 agent_core.intent_exemplars（示例表）；这里只做重导出，
# 避免「prompt 里有的标签、工具白名单里没有」这类多份清单漂移。
# leave_query / leave_create / document_send 已登记在示例表中：动作模式不同必须独立命名，
# 否则「查请假/建请假」「找文档/发文档」会被混成同一意图，只能靠正则补丁拦截。
# 意图 → 规划器可见工具：每轮只暴露该领域的 2~6 个工具，避免 26 个工具互相干扰。
# 未列出的意图 / 低置信 / 需澄清 / 复合问题一律 fail-open 回全量。
INTENT_TOOLS: dict[str, set[str]] = {
    "action": {"send_dm", "send_group_message", "create_calendar_event", "create_todo",
               "handle_approval", "submit_leave", "trigger_build", "set_reminder",
               "memory_save", "jenkins_log", "list_approvals",
               "approval_detail"},
    "calendar": {"search_calendar", "create_calendar_event", "search_contact"},
    "contact_info": {"search_contact", "user_detail", "list_group_members"},
    "person_profile": {"search_contact", "user_detail", "list_group_members",
                       # 画像/性格类问题必须能读到群聊发言：只给通讯录工具会把
                       # 「分析某人的性格画像」答成职位卡（实测 badcase）。
                       "search_chat", "read_message_thread", "memory_search"},
    "role_members": {"search_contact", "list_group_members"},
    "dept_members": {"search_contact", "list_group_members"},
    "group_members": {"list_group_members"},
    "speaker_stats": {"search_chat"},
    "executives": {"search_contact", "user_detail", "list_group_members"},
    "leader": {"user_detail", "search_contact", "list_group_members"},
    "self_attribute": {"user_detail", "search_contact"},
    "relationship": {"user_detail", "search_contact", "list_group_members"},
    "document_qa": {"search_drive", "read_doc", "read_sheet", "search_web", "memory_search"},
    "code_qa": {"gitlab_search_code", "gitlab_tree", "gitlab_read_file"},
    "knowledge": {"memory_search", "search_drive", "read_doc", "search_web",
                  "search_chat", "read_message_thread", "search_minutes",
                  "gitlab_search_code", "gitlab_tree", "gitlab_read_file"},
    "minutes": {"search_minutes", "read_minutes"},
    "web_search": {"search_web"},
    # 闲聊只凭已有印象回应，不给群消息/联网检索：否则「吐槽一下某人」
    # 会被规划器拿去查通讯录或搜聊天记录，答非所问。
    "chitchat": {"memory_search"},
    # 按目标而不是关键词开放工具，查询/创建/发送分开。
    "leave_query": {"list_approvals", "approval_detail"},
    "leave_create": {"submit_leave", "list_approvals"},
    "document_send": {"search_drive", "read_doc", "send_group_message"},
    # general 是兜底桶，不开放 search_contact：真正查人的请求会判
    # person_profile/contact_info/role_members，靠 general 兜底查人只会答非所问。
    # 闲聊（寒暄/吐槽/画像）已统一归 chitchat，这里保留检索类工具只是为了
    # 模型漏判时仍能安全兜底，绝不放通讯录工具。
    "general": {"memory_search", "search_web", "search_chat", "read_message_thread",
                "search_drive"},
}
INTENT_TOOL_MIN_CONF = float(os.getenv("INTENT_TOOL_MIN_CONF", "0.6"))
# action 是最大的桶（私聊/构建/日程/待办/审批…），按问题里的动作词再收一层
_ACTION_TOOL_HINTS = (
    (r"(构建|build|jenkins|流水线|发布|部署|合并)", {"trigger_build", "jenkins_log"}),
    (r"(私聊|私信|发消息|发送|通知|发给|告诉)", {"send_dm", "send_group_message"}),
    (r"(日程|会议|约个|约会|日历)", {"search_calendar", "create_calendar_event"}),
    (r"(待办|todo|任务)", {"create_todo"}),
    (r"(审批|请假|报销|同意|拒绝)", {"list_approvals", "approval_detail",
                                    "handle_approval", "submit_leave"}),
    (r"(提醒|叫我|定时)", {"set_reminder"}),
    (r"(记住|记一下|记下来|保存记忆)", {"memory_save"}),
)


_SLOT_KEYS = ("target", "target_ref", "target_name", "target_type", "relation",
             "comparison", "role", "dept", "category", "attribute", "person",
             "direction", "time", "time_of_day", "doc", "component", "count",
             "action", "branch", "source", "gender", "casual_mode")



# ---------- TaskSpec 子问题：拆解 → 校验 → 补答 ----------
# 子午句切分：把「有几个人，以及分别是谁」拆成两个必须回答的子问题
_SUB_SPLIT_RE = re.compile(r"(?:以及|并且|还有|另外|同时|顺便|；|;)")


def _infer_answer_type(text: str) -> str:
    """按措辞推断子问题期望的回答形态（兜底用，优先信大模型）"""
    t = text or ""
    if re.search(r"(链接|文档|手册|文件|表格|附件|下载|url|在哪)", t, re.I):
        return "link"
    if re.search(r"(是不是|是否|属不属于|算不算|算不算|有没有)", t):
        return "boolean"
    if re.search(r"(几个|几位|多少|几人|人数|数量)", t):
        return "count"
    if re.search(r"(分别是谁|是谁|哪些人|名单|都有谁|都有哪些|列出来|列出|列一下|哪些)", t):
        return "list"
    return "text"


def _fallback_sub_questions(question: str) -> list[dict]:
    """大模型没给子问题时，按并列连词拆成最小子问题集合"""
    q = (question or "").strip()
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
    """
    clauses = [p.strip(" ，,。；;！!？?") for p in _SUB_SPLIT_RE.split(question or "")]
    clauses = [p for p in clauses if p]
    if not any(matched_re.search(p) for p in clauses):
        return ""
    return "，".join(p for p in clauses if not matched_re.search(p))


# 模型偶尔把示例里的筛选词搬进子问题：用户没问「女运维」，子问题却写成
# 「我们部门有哪些女运维」，未答提示就会向用户复述一个从没提过的条件。
_GUARD_FILTER_WORDS = ("男", "女", "今天", "昨天", "本周", "上周", "本月")


def _sub_invents_filter(text: str, question: str) -> bool:
    """子问题凭空多出原文没有的强筛选词 → 判定为编造。"""
    q = str(question or "")
    return any(w in str(text or "") and w not in q for w in _GUARD_FILTER_WORDS)


def _normalize_sub_questions(raw, question: str) -> list[dict]:
    """归一化大模型返回的子问题；缺失/非法时用规则拆解兜底"""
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
            if not text or _sub_invents_filter(text, question):
                continue
            if at not in _ALLOWED_ANSWER_TYPES:
                at = _infer_answer_type(text)
            subs.append({"text": text[:120], "answer_type": at})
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
        return bool(tail.count("、") >= 2 and re.search(r"[\u4e00-\u9fa5]{2,}", tail))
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
}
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
    best, best_score = "", 0.0
    for intent in ALLOWED_INTENTS:
        score = _token_score(key, intent)
        if score > best_score:
            best, best_score = intent, score
    if best_score >= INTENT_TOKEN_MIN_SCORE:
        return best
    best, best_ratio = "", 0.0
    for intent in ALLOWED_INTENTS:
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
    # 岗位+人数查询不能被「我们公司」带偏成 whole_org：它问的是「符合岗位/
    # 性别条件的人有几个」，whole_org 只会答成全公司总人数（实测 badcase：
    # 「我们公司有几个女运维」被答成「全集团 710 人」的部门明细）。
    # 规则能确定识别时强制纠正，模型的高置信也要让位。
    role_guard, gender_guard = _extract_role_count_query(question)
    if role_guard and intent in ("whole_org", "general"):
        print(f"[INTENT] 岗位人数查询纠正 {intent!r} -> role_members"
              f"（role={role_guard} gender={gender_guard or '不限'}）")
        intent = "role_members"
    raw_slots = obj.get("slots") if isinstance(obj.get("slots"), dict) else {}
    slots = {}
    for k in _SLOT_KEYS:
        v = raw_slots.get(k)
        if isinstance(v, (str, int, float)) and str(v).strip():
            slots[k] = str(v).strip()[:40]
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
    # 同一意图下，模型没填的槽位用规则初判补齐
    if intent == fallback["intent"]:
        for k, v in fallback.get("slots", {}).items():
            slots.setdefault(k, v)
    # 岗位人数守卫：即使模型漏填 role/gender，也用原文补上，避免下游按空岗位查
    if role_guard:
        slots.setdefault("role", role_guard)
        if gender_guard:
            slots.setdefault("gender", gender_guard)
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
    # 硬规则：没有可核验依据时置信度不得高于 0.5
    if not evidence and confidence > 0.5:
        confidence = 0.5
    need_clarify = str(obj.get("need_clarify", "")).strip().lower() in {"true", "1"}
    clarify_question = str(obj.get("clarify_question") or "").strip()[:120]
    next_action = str(obj.get("next_action") or "").strip()
    if next_action not in _NEXT_ACTIONS:
        next_action = "ask_clarify" if need_clarify else "commit"
    # 置信度低于 0.5 不允许直接提交判断
    if confidence < 0.5 and next_action not in ("ask_clarify", "abort"):
        next_action = "ask_clarify"
    if next_action == "ask_clarify":
        need_clarify = True
        if not clarify_question:
            clarify_question = "能补充一下具体对象或范围吗？"
    shape = str(obj.get("answer_shape") or "").strip()
    if shape not in ("list", "count", "yes_no", "profile", "relationship",
                     "advice", "action", "text"):
        shape = {"role_members": "list", "dept_members": "list", "executives": "list",
                 "person_profile": "profile", "relationship": "relationship"}.get(intent, "text")
    return _with_intent_contract({
        "intent": intent,
        "goal": str(obj.get("goal") or "").strip()[:120],
        "reasoning": str(obj.get("reasoning") or "").strip()[:200],
        "sub_questions": _normalize_sub_questions(obj.get("sub_questions"), question),
        "sub_intents": _normalize_sub_intents(obj.get("sub_intents")),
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
        "source": "llm" if intent_from_model else "rule-fallback",
    }, question)


_NORM_PUNCT_RE = re.compile(
    r"[\s，。；、,.;:：!！?？\"“”'‘’（）()\[\]【】<>《》/\\|·\-—_]+")


_ROLEPLAY_FACT_EXEMPT_RE = get_rule("fact_gate_exempt")
_MODEL_PERSON_INTENTS = {
    "person_profile", "role_members", "dept_members", "executives",
    "leader", "relationship", "self_attribute", "contact_info",
}


def _is_person_fact_question(question: str, decision: dict | None = None) -> bool:
    """是否是人员事实问题。模型决策优先，正则只作为先验/兜底。"""
    q = (question or "").strip()
    if not q or len(q) > 80:
        return False
    if decision and is_trusted_source(decision.get("source")):
        return str(decision.get("intent") or "") in _MODEL_PERSON_INTENTS
    if _ROLEPLAY_FACT_EXEMPT_RE.search(q):
        return False
    if PROFILE_RE.search(q) or SELF_LEADER_RE.search(q) or OTHER_LEADER_RE.search(q):
        return True
    if _extract_role_query(q):
        return True
    if re.search(r"(?:我|本人)(?:的)?(?:部门|职位|工号|角色|直属主管|主管|上级|领导)", q):
        return True
    # 只是提到「通讯录/档案」不算查人，必须同时有明确询问词；
    # 否则「组织通讯录仅管理员可查」这类陈述会被事实门禁误拦成无证据回答
    if (re.search(r"(是谁|是什么|多少|哪个|哪些|哪几位|谁|是否|有没有|查一下|查查|帮我查|找一下)", q)
            and re.search(r"(工号|职位|直属主管|汇报线|档案|通讯录)", q)):
        return True
    if re.search(r"(工号|职位|直属主管|汇报线|档案)\s*(?:是|为|多少)", q):
        return True
    return bool(re.search(r"[\u4e00-\u9fa5A-Za-z·]{2,10}\s*的\s*(?:部门|职位|主管|上级|领导|角色|工号|联系方式)", q))


def _norm_text(s: str) -> str:
    """证据比对用的归一化：去空白/标点，保留括号内姓名，统一小写"""
    return _NORM_PUNCT_RE.sub("", str(s or "")).lower()


def _name_query(name: str) -> str:
    base = re.split(r"[（(]", str(name or ""))[0].strip()
    return base or str(name or "").strip()


def _ask_text(q: str) -> str:
    """取消息最后一行作为真实提问（引用的上下文会被前置成多行）"""
    lines = [x.strip() for x in (q or "").splitlines() if x.strip()]
    return lines[-1] if lines else (q or "").strip()
# 职级从高到低；钉钉职位字段里没有 CEO，用中文职务兜底
_TOP_LEADER_ROLES = ["董事长", "总裁", "首席执行官", "总经理", "创始人"]
