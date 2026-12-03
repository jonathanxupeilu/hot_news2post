"""解析 Coze 工作流输出。

2026-11-18 新协议（当前主路径）：返回按平台分组的对象
  {"X_output":[...], "gzh_output":[...], "lkdn_output":[...], "wb_output":[...], "xhs_output":[...]}
  - 每个数组是某平台下的一篇或多篇适配初稿（整段 markdown 字符串）
  - 平台下篇数可不齐；每篇标题用它自己的标题行，不做跨平台对齐
  - 拒答元素过滤不入库

2026-12-03 增配图数组：工作流输出节点新增 Array<String> 的 `*_url` 键
  （gzh_url/wb_url/xhs_url，与同名 `*_output` 按平台对应），
  不当平台、不入库为文章，收进结果 assets=[{key,platform,name,urls}] 供前端展示。

2026-12-03 二次变更：输出节点不再出图，改出 `prompt_gzh/prompt_wb/prompt_xhs`
  （Array<String>，文生图提示词，与同平台 `*_output` 逐篇对齐）。
  长度与该平台过滤后篇数一致时按位次挂到文章 `prompt` 字段；不一致（拒答错位）整平台不挂，宁缺勿错配。
  生图动作在工作台前端「生成图片」按钮触发（image_gen.py），不在工作流里。

旧协议（兼容回退）：单数组 {"output":[...]} 或裸数组，每元素一篇初稿。

返回结构：
  {"ok", "platforms":[{key,name,count,skipped}], "articles":[{idx,platform,platform_name,topic,draft,prompt?}],
   "assets":[{key,platform,name,urls}], "raw", "error", "skipped", "normalized"}
  articles 的 idx 是跨平台全局序号，store 据此落盘 articles/{idx:02d}.md。
"""
import json
import re

# 平台 key -> 显示名（顺序即输出顺序）
PLATFORM_NAMES = {
    "X_output": "X（推特）",
    "gzh_output": "微信公众号",
    "lkdn_output": "LinkedIn",
    "wb_output": "微博",
    "xhs_output": "小红书",
}
_TOPIC_KEYS = ("topic", "title", "name", "hot_topic", "话题", "标题")
_DRAFT_KEYS = ("draft", "article", "content", "output", "text", "初稿", "正文", "文章")
# 拒答特征：命中任一且无《标题》即视为 workflow 拒绝创作，不入库
_REJECT_MARKERS = (
    "无法为你创作", "无法产出", "无法按照要求创作", "无法完成",
    # 索要输入类拒答：workflow 会交替用「请您 / 请你」，两种都要覆盖
    "提供具体的财经热点", "不符合财经类内容创作要求", "不符合财经",
    "不属于财经热点范畴", "未涉及金融、投资、宏观经济",
    # 2026-11-24 新 workflow：微博平台拒答要求「提供初稿/需要处理的内容」再改写
    "为你改写", "为你改写出贴合平台传播特性",
)
_BOOK_TITLE_RE = re.compile(r"《([^》]{2,80})》")
# 结构规范化：workflow 偶尔把「标题及推荐理由」排在「文案初稿」之前。
_TITLE_SECTION_RE = re.compile(r"^#{1,6}\s*.*(?:标题及推荐理由|标题及理由|标题推荐)", re.MULTILINE)
_DRAFT_SECTION_RE = re.compile(r"^#{1,6}\s*.*文案初稿", re.MULTILINE)
# 标题行标记：必须是行首的「标题/主标题/推荐英文标题/微博标题/title」等，
# 不能是括号注释里的「标题+正文」「结构保持：标题→」（真实输出踩过）
# 英文 Title 也纳入（X 平台输出「#### Title (X-style...)」）
_TITLE_LINE_RE = re.compile(r"^#{0,6}\s*\*{0,2}[\u4e00-\u9fa5A-Za-z]{0,4}(?:主)?(?:标题|title(?![A-Za-z]))", re.I)
_BACKTICK_RE = re.compile(r"`([^`]{6,120})`")
# 结构说明型标题的元词。中文元词只在**短行**或**冒号前缀**命中时才判定为结构说明：
# 真实踩坑——「# 800-1200万…投资：板块核心逻辑」整行含「核心逻辑」，一刀切会把它当结构说明，
# 导致微博标题被冒号截成「板块核心逻辑」、小红书标题被跳过。英文元词保持命中即判定（原行为）。
_STRUCT_META_CN = ("长文", "文案", "适配", "改写", "版本", "标题", "结构", "说明", "提示词",
                   "公众号文章",
                   "图文", "竖版", "全文", "热点引入", "核心逻辑", "观点总结", "正文", "结语",
                   "开头", "结尾", "正文结构")
_STRUCT_META_EN = ("titles", "article", "introduction", "logic", "takeaway", "chain",
                   "parallel", "evidence", "prompt")
_STRUCT_META_MAX_LEN = 20
_STRUCT_PREFIX_MAX_LEN = 12


def _is_struct_title(text: str) -> bool:
    """判断 markdown 标题行是「结构说明」还是真正的文章标题。"""
    if re.match(r"^[一二三四五六七八九十]+[、.．]", text):
        return True
    low = text.lower()
    if any(meta in low for meta in _STRUCT_META_EN):
        return True
    # 「微信公众号长文：真标题」——冒号前是短结构说明
    m = re.match(r"^(.{1,%d})[：:]\s*\S" % _STRUCT_PREFIX_MAX_LEN, text)
    if m and any(meta in m.group(1) for meta in _STRUCT_META_CN):
        return True
    if len(text) > _STRUCT_META_MAX_LEN:
        return False
    return any(meta in text for meta in _STRUCT_META_CN)


def parse_output(raw: str) -> dict:
    text = (raw or "").strip()
    if not text:
        return _empty(raw, "输出为空")
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text).strip()
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        return _empty(raw, f"JSON 解析失败: {e}")
    # 裸数组：旧单数组协议
    if isinstance(data, list):
        return _parse_legacy(data, raw)
    if not isinstance(data, dict):
        return _empty(raw, f"期望平台对象或数组，得到 {type(data).__name__}")
    # 判定多平台协议：key 命中已知平台或以 _output 结尾
    if any(k in PLATFORM_NAMES or k.endswith("_output") for k in data):
        return _parse_multi(_coerce_platform_values(data), raw)
    # 兼容旧协议：包装层里找数组
    for key in ("data", "output", "articles", "result", "list"):
        if isinstance(data.get(key), list):
            return _parse_legacy(data[key], raw)
    return _empty(raw, "未识别的输出结构（既非平台对象也非单数组）")


def _empty(raw, error):
    return {"ok": False, "platforms": [], "articles": [], "assets": [], "raw": raw,
            "error": error, "skipped": 0, "normalized": 0}


_URL_SUFFIX = "_url"
_PROMPT_PREFIX = "prompt_"


def _collect_prompts(data: dict) -> dict:
    """`prompt_gzh` -> {"gzh_output": [str,...]}；非字符串元素直接丢弃（长度随即不齐）。"""
    out: dict[str, list[str]] = {}
    for key, value in data.items():
        if not key.startswith(_PROMPT_PREFIX) or not isinstance(value, list):
            continue
        pk = key[len(_PROMPT_PREFIX):] + "_output"
        out[pk] = [u.strip() for u in value if isinstance(u, str) and u.strip()]
    return out


def _collect_asset(key: str, value) -> dict | None:
    """把 `*_url` 键收成配图资产；数组元素兼容纯字符串或 {"url":...} 对象。"""
    arr = value if isinstance(value, list) else ([value] if value else [])
    urls = []
    for u in arr:
        if isinstance(u, dict):
            u = u.get("url") or u.get("image_url") or u.get("content") or ""
        if isinstance(u, str) and u.strip():
            urls.append(u.strip())
    if not urls:
        return None
    base = key[:-len(_URL_SUFFIX)]
    plat = base + "_output"
    name = (PLATFORM_NAMES.get(plat) or base.upper()) + "配图"
    return {"key": key, "platform": plat, "name": name, "urls": urls}


def _coerce_platform_values(data: dict) -> dict:
    """兼容 Coze「JSON 对象」输出把每个平台字段序列化成字符串的情况。

    实测出现过三种形态（2026-11-30 买房工作流）：
      1) {"gzh_output": "[{\"content\": \"...\"}]"}
      2) {"wb_output":  "{\"content\": [\"...\", \"...\"]}"}
      3) {"xhs_output": "{\"xhs_output\": [\"...\"]}"}   ← 解包一层后仍是同名 key
    统一解成数组，再交给现有 _parse_multi。原生数组原样返回，零影响。
    """
    out = {}
    for key, value in data.items():
        if not isinstance(value, str):
            out[key] = value
            continue
        inner = _unwrap_platform_value(value.strip(), key)
        if isinstance(inner, list):
            # 元素形如 {"content": "..."} / {"wb_output": "..."} 时取正文，让标题从正文提取
            flat = []
            for item in inner:
                got = _item_content(item, key)
                flat.extend(got if isinstance(got, list) else [got])
            inner = flat
        out[key] = inner if isinstance(inner, list) else [_item_content(inner, key)]
    return out


def _item_content(item, key: str = ""):
    """数组元素被包成对象时取出正文；命中列表则原样返回（由调用方摊平）。"""
    if not isinstance(item, dict):
        return item
    for k in (key, "content", "output", "data", "text", "articles"):
        v = item.get(k) if k else None
        if isinstance(v, str):
            return v
        if isinstance(v, list) and v and isinstance(v[0], str):
            return v
    if len(item) == 1:
        only = next(iter(item.values()))
        if isinstance(only, str):
            return only
    return item


def _unwrap_platform_value(s: str, key: str):
    """逐层剥掉 JSON 序列化包装，直到拿到 markdown 正文或其数组。

    剥壳优先级：同名 key（模型常把整个对象再序列化进字段）→ 通用包装键
    → 单键对象。最多 3 层，遇非 JSON 文本（正常 markdown）即停。
    """
    try:
        inner = json.loads(s)
    except json.JSONDecodeError:
        # 模型偶发畸形包裹：[{"<整段 markdown>"}]（内部未按 JSON 转义），剥壳取正文
        for open_, close in (('[{"', '"}]'), ('{"', '"}'), ('["', '"]')):
            if s.startswith(open_) and s.endswith(close) and len(s) > len(open_) + len(close):
                body = s[len(open_):-len(close)].strip()
                if body:
                    # 剥壳得到的仍是 JSON 字符串内容，转义符未解码，补一次换行还原
                    return body.replace("\\n", "\n")
        return s
    for _ in range(3):
        if isinstance(inner, dict):
            nxt = None
            for k in (key, "content", "output", "data", "articles", "list"):
                if isinstance(inner.get(k), (list, str, dict)):
                    nxt = inner[k]
                    break
            if nxt is None and len(inner) == 1:
                only = next(iter(inner.values()))
                if isinstance(only, (list, str, dict)):
                    nxt = only
            if nxt is None:
                break
            inner = nxt
        elif isinstance(inner, str) and inner.lstrip()[:1] in ("{", "["):
            try:
                inner = json.loads(inner)
            except json.JSONDecodeError:
                break
        else:
            break
    return inner


def _parse_multi(data: dict, raw: str) -> dict:
    platforms, flat, assets = [], [], []
    prompt_map = _collect_prompts(data)
    total_skipped = total_norm = global_idx = 0
    for key, arr in data.items():
        if key.endswith(_URL_SUFFIX):
            asset = _collect_asset(key, arr)
            if asset:
                assets.append(asset)
            continue
        if key.startswith(_PROMPT_PREFIX):
            continue
        if not isinstance(arr, list):
            continue
        name = PLATFORM_NAMES.get(key, key.replace("_output", "").upper())
        plat_skipped = 0
        plat_articles = []
        for item in arr:
            if _is_rejection(item):
                plat_skipped += 1
                total_skipped += 1
                continue
            topic, draft = _extract(item, len(plat_articles) + 1)
            draft, changed = _normalize_structure(draft)
            if changed:
                total_norm += 1
            global_idx += 1
            art = {"idx": global_idx, "platform": key, "platform_name": name,
                   "topic": topic, "draft": draft}
            plat_articles.append(art)
            flat.append(art)
        # 文生图提示词逐篇对齐：与过滤后篇数不一致（拒答错位）则整平台不挂，宁缺勿错配
        prompts = prompt_map.get(key) or []
        if prompts and len(prompts) == len(plat_articles):
            for art, pr in zip(plat_articles, prompts):
                art["prompt"] = pr
        platforms.append({"key": key, "name": name,
                          "count": len(plat_articles), "skipped": plat_skipped})
    if not platforms:
        return _empty(raw, "平台对象里没有有效数组")
    return {"ok": True, "platforms": platforms, "articles": flat, "assets": assets,
            "raw": raw, "error": None, "skipped": total_skipped, "normalized": total_norm}


def _parse_legacy(items: list, raw: str) -> dict:
    """旧单数组协议：归入一个默认平台，保持下游结构一致。"""
    flat, skipped, normalized = [], 0, 0
    for i, item in enumerate(items, 1):
        if _is_rejection(item):
            skipped += 1
            continue
        topic, draft = _extract(item, i)
        draft, changed = _normalize_structure(draft)
        if changed:
            normalized += 1
        flat.append({"idx": len(flat) + 1, "platform": "legacy",
                     "platform_name": "初稿", "topic": topic, "draft": draft})
    return {"ok": True,
            "platforms": [{"key": "legacy", "name": "初稿", "count": len(flat), "skipped": skipped}],
            "articles": flat, "assets": [], "raw": raw, "error": None,
            "skipped": skipped, "normalized": normalized}


def _normalize_structure(draft: str) -> tuple[str, bool]:
    """标题段在前时交换为「初稿在前 → 标题在后」。保守策略，只换顺序不改内容。"""
    lines = draft.splitlines()
    title_i = next((i for i, l in enumerate(lines) if _TITLE_SECTION_RE.match(l)), None)
    draft_i = next((i for i, l in enumerate(lines) if _DRAFT_SECTION_RE.match(l)), None)
    if title_i is None or draft_i is None or title_i > draft_i:
        return draft, False
    sep_i = next((i for i in range(title_i + 1, draft_i)
                  if lines[i].strip() == "---"), None)
    if sep_i is None:
        return draft, False
    head = lines[:title_i]
    title_block = lines[title_i:sep_i]
    draft_block = lines[draft_i:]
    tail = [x for x in lines[sep_i + 1:draft_i] if x.strip()]
    new_lines = head + draft_block + ["", "---", ""] + title_block + tail
    return "\n".join(new_lines).rstrip() + "\n", True


def _is_rejection(item) -> bool:
    """拒答文案：无《标题》且命中拒答措辞；对象形态不按拒答处理。"""
    if not isinstance(item, str):
        return False
    s = item.strip()
    return not _BOOK_TITLE_RE.search(s) and any(m in s for m in _REJECT_MARKERS)


def _is_tag_line(text: str) -> bool:
    """整行只是话题标签时返回 True（微博首行常见 `#标签1 #标签2` 或 `上海买房 #标签1 #标签2`）。

    判定：至少 2 个 `#` 开头的 token，且非标签 token 最多 1 个。
    单标签的 `别再乱买房 #上海买房#` 不算纯标签行，仍可能是标题。
    """
    tokens = text.split()
    if len(tokens) < 2:
        return False
    # 任一 token 过长（>30 字）说明正文和话题标签被空格粘成了一段：
    # 微博把 300 字 hook 和末尾「#标签1# #标签2#」写在同一行时会命中，
    # 此时第一个 token 虽以正文开头却含 #，旧逻辑把它算进 tags 而误判为纯标签行。
    if any(len(t) > 30 for t in tokens):
        return False
    tags = [t for t in tokens if t.startswith("#")]
    return len(tags) >= 2 and len(tokens) - len(tags) <= 1


def _title_of(s: str, index: int) -> str:
    """提取一篇的标题。

    真实多平台输出里标题标记形态各异：`**标题**：X`、`#### 标题：X`、
    `#### 标题（注释）：《X》`、`#### 标题（注释）\\n《X》`、`#### 推荐英文标题（...）\\n1.【风格】X`。
    关键坑：括号注释里可能自带冒号（如「标题（LinkedIn风格：专业精准，突出商务价值）」），
    旧正则会误把冒号后的「专业精准，突出商务价值）」当标题。这里改为先锁定含「标题」的行，
    再优先取该行/随后几行的《》或反引号内容，最后才取去括号注释后的纯文本。
    """
    # 旧协议：锁定标题推荐段，避免误取正文引用书名号
    m_sec = _TITLE_SECTION_RE.search(s)
    if m_sec:
        bm = _BOOK_TITLE_RE.search(s, m_sec.end())
        if bm:
            return bm.group(1).strip()

    lines = s.splitlines()
    for i, line in enumerate(lines[:30]):
        t = line.strip()
        # 只认行首的标题标记，跳过「（标题+正文，…）」「结构保持：标题→…」等说明行
        m_line = _TITLE_LINE_RE.match(t)
        if not m_line:
            continue
        rest = t[m_line.end():]
        # 1) 同行《标题》
        bm = _BOOK_TITLE_RE.search(rest)
        if bm and len(bm.group(1).strip()) > 2:
            return bm.group(1).strip()
        # 2) 同行反引号英文标题（跳过话题标签）
        bt = _BACKTICK_RE.search(rest)
        if bt and not bt.group(1).lstrip().startswith("#"):
            return bt.group(1).strip()[:90]
        # 3) 去掉括号注释后剩下的纯文本
        cleaned = re.sub(r"[（(][^）)]*[）)]", "", rest).strip(" ：:*`")
        if len(cleaned) > 3 and "→" not in cleaned:
            return cleaned[:90]
        # 4) 标题落在随后几行（《》/反引号/纯文本）
        for nxt in lines[i + 1:i + 5]:
            n = nxt.strip()
            if not n:
                continue
            bm2 = _BOOK_TITLE_RE.search(n)
            if bm2:
                return bm2.group(1).strip()
            bt2 = _BACKTICK_RE.search(n)
            if bt2 and not bt2.group(1).lstrip().startswith("#"):
                return bt2.group(1).strip()[:90]
            # 微博「#话题# + 标题文字」形态：取话题标签后的文字作标题（BC-005）
            hm = re.match(r"^#[^#]+#\s*(.+)$", n)
            if hm and len(hm.group(1).strip()) > 3:
                return hm.group(1).strip()[:90]
            if not n.startswith("#") and len(n) > 8 and "标题" not in n:
                c = re.sub(r"^\d+[\.、]\s*", "", n)
                c = re.sub(r"^【[^】]*】\s*", "", c)
                c = c.strip(" *：`")
                if c:
                    return c[:90]
    # 回退 1：【标题】/【Title】方括号标注（小红书常见）
    for line in lines[:30]:
        t = line.strip()
        m = re.match(r"^[【\[]\s*(?:标题|title)\s*[】\]]\s*[:：]?\s*(.+)$", t, re.I)
        if m:
            c = m.group(1).strip().strip("*` ")
            if c:
                return c[:90]
    # 回退 2：markdown 标题行（跳过 --- 分隔符和「结构说明型」标题）
    # 元素开头常是「### 微信公众号长文」「### 一、改写后文案」这类结构说明，
    # 真正标题在其后一行（如「# 中俄美确立伙伴关系…」），需跳过说明继续找。
    first_struct = None  # 兜底用：第一个被跳过的结构说明标题
    for idx2, line in enumerate(lines[:30]):
        i = idx2  # 修正：本循环的索引，避免复用主循环遗留的 i
        t = line.strip()
        if t in ("---", "***", "___") or not t:
            continue
        # 话题标签行不作 markdown 标题（BC-004：文末「#标签1 #标签2」曾被误取为标题）；
        # 但「# 标题文字#」（# 后有空格）是 markdown 标题贴了话题尾巴，不能当标签行跳过
        if t.startswith("#") and not re.match(r"^#{1,6}\s", t) and \
                (re.match(r"^#\S+\s+#", t) or re.match(r"^#[^#]+#$", t)):
            continue
        m = re.match(r"^#{1,6}\s*(.+)$", t)
        if m:
            c = m.group(1).strip()
            bm = _BOOK_TITLE_RE.search(c)
            if bm:
                return bm.group(1).strip()
            c = re.sub(r"[（(][^）)]*[）)]", "", c).strip().strip("*` ")
            c = c.rstrip("# ")  # 微博标题常被贴上话题标签尾巴（「…核心避坑#」）
            if not c or len(c) <= 3:
                continue
            # 结构说明型标题：纯序号开头，或短行含元词（长文/文案/Titles/Introduction…）
            if _is_struct_title(c):
                if first_struct is None:
                    first_struct = c
                # 结构说明行带「：」后缀时，冒号后即真标题（如「### 微信公众号长文：XXX」）
                # 括号注释内的冒号已在上面被去掉，此处剩的是行本身的冒号
                colon = re.search(r"[：:]\s*(.+)$", c)
                if colon and len(colon.group(1).strip()) > 3:
                    return colon.group(1).strip()[:90]
                # 结构说明后的标题：优先取 markdown 标题行（如 gzh 的「# 中俄美确立…」），
                # 否则取第一行实质正文 hook（小红书把标题融进开篇句）
                for nxt in lines[i + 1:i + 4]:
                    n = nxt.strip()
                    if not n or n in ("---", "***", "___"):
                        continue
                    # 候选行里的《标题》优先（「### N个吸睛标题」+「1. 《X》」形态）
                    bmn = _BOOK_TITLE_RE.search(n)
                    if bmn and len(bmn.group(1).strip()) > 2:
                        return bmn.group(1).strip()[:90]
                    # 微博单话题标签行 #标题# → 去首尾 # 作为标题（BC-004）
                    sm = re.match(r"^#([^#]+)#$", n)
                    if sm and len(sm.group(1).strip()) > 3:
                        return sm.group(1).strip()[:90]
                    # 话题标签行先排除：结构说明后紧跟「#标签1 #标签2」时，
                    # 下面的 markdown 正则会把 # 当标题符、把标签串当标题（BC-005）
                    if _is_tag_line(n):
                        continue
                    # markdown 标题行：去 # 后若是结构说明则跳过，否则就是真标题
                    mh = re.match(r"^#{1,6}\s*(.+)$", n)
                    if mh:
                        hc = re.sub(r"[（(][^）)]*[）)]", "", mh.group(1)).strip().strip("*` ")
                        if hc and len(hc) > 3 and not _is_struct_title(hc):
                            return hc[:90]
                        continue
                    if re.match(r"^[【\[]\s*(?:标题|title)", n, re.I):
                        continue
                    if re.match(r"^【[^】]*标题[^】]*】", n):
                        continue
                    if _is_tag_line(n):  # 话题标签行（可带前置短词）
                        continue
                    m_style = re.match(r"^\d+[\.、]\s*\*\*[^*]+\*\*\s*[:：]\s*\*([^*]+)\*", n)
                    if m_style:
                        return m_style.group(1).strip()[:90]  # 英文标题模式
                    if re.match(r"^[✅❌💡🔹📊🤔🔥][^\n]{0,8}[：:]", n):  # 段落小标题
                        continue
                    return n[:90]
                continue
            return c[:90]
    # 回退 2.5：英文「**风格**: *标题*」模式（LinkedIn 3 版本标题）
    for line in lines[:30]:
        m = re.match(r"^\d+[\.、]\s*\*\*[^*]+\*\*\s*[:：]\s*\*([^*]+)\*", line.strip())
        if m:
            return m.group(1).strip()[:90]
    # 回退 3：全文《》 → 反引号英文标题
    bm = _BOOK_TITLE_RE.search(s)
    if bm:
        return bm.group(1).strip()
    for b in _BACKTICK_RE.findall(s):
        if not b.lstrip().startswith("#") and len(b) > 6:
            return b.strip()[:90]
    # 回退 4：结构说明标题后的第一行 hook 正文（小红书把标题融进开篇句）
    if first_struct:
        for j, line in enumerate(lines):
            if first_struct in line:
                for nxt in lines[j + 1:j + 5]:
                    n = nxt.strip()
                    if not n or n in ("---", "***", "___") or n.startswith("#"):
                        continue
                    if re.match(r"^【[^】]*标题[^】]*】", n):
                        continue
                    if _is_tag_line(n):  # 话题标签行（可带前置短词）
                        continue
                    if re.match(r"^[✅❌💡🔹📊🤔🔥][^\n]{0,8}[：:]", n):  # 段落小标题
                        continue
                    return n[:90]
                break
        return first_struct[:90]
    # 回退 5：首个非空、非分隔符、非话题标签行
    for line in lines:
        raw = line.strip()
        if not raw or raw in ("---", "***", "___") or _is_tag_line(raw):
            continue
        t = raw.lstrip("#").strip()
        if t and not t.startswith("#"):
            return t.strip("*` ").rstrip("# ")[:90]
    return f"话题{index}"


def _extract(item, index: int):
    if isinstance(item, str):
        return _title_of(item.strip(), index), item.strip()
    if isinstance(item, dict):
        topic = next((str(item[k]).strip() for k in _TOPIC_KEYS
                      if item.get(k) and str(item[k]).strip()), f"话题{index}")
        draft = next((str(item[k]).strip() for k in _DRAFT_KEYS
                      if item.get(k) and str(item[k]).strip()), None)
        if draft is None:
            rest = {k: v for k, v in item.items() if k not in _TOPIC_KEYS}
            draft = json.dumps(rest, ensure_ascii=False, indent=2) if rest else json.dumps(item, ensure_ascii=False)
        return topic, draft
    return f"话题{index}", str(item)
