"""一次性脚本：把 tests/test_parser.py 的 39 个 Golden 迁成 golden.jsonl。
从项目根目录运行：python evals/_build_golden.py
生成后本脚本可保留（记录迁移来源）或删除，真源是 golden.jsonl。
"""
import json
from pathlib import Path

OUT = Path(__file__).resolve().parent / "golden.jsonl"
cases = []


def add(cid, source, form, note, raw, expect, platform=None):
    cases.append({"id": cid, "source_run": source, "form": form,
                  "note": note, "raw": raw, "expect": expect,
                  "platform": platform})


J = lambda o: json.dumps(o, ensure_ascii=False)

# ---- 旧协议（单数组）----
add("array_of_strings", "legacy", "legacy_array_str", "旧协议裸数组字符串元素",
    J(["# 降息预期升温\n\n正文A……", "# 黄金创新高\n\n正文B……"]),
    {"ok": True, "articles_count": 2, "topics": ["降息预期升温", "黄金创新高"],
     "draft_checks": [{"idx": 1, "op": "startswith", "value": "# 黄金创新高"},
                      {"idx": 1, "op": "contains", "value": "正文B"}]}, "legacy")

add("array_of_objects", "legacy", "legacy_array_obj", "旧协议对象元素 topic/draft 与 title/article 别名",
    J([{"topic": "CPI 公布", "draft": "正文1"}, {"title": "央行操作", "article": "正文2"}]),
    {"ok": True, "topics": ["CPI 公布", "央行操作"],
     "draft_checks": [{"idx": 1, "op": "eq", "value": "正文2"}]}, "legacy")

add("wrapped_dict", "legacy", "wrapped_data", "包装层 data 数组",
    J({"data": [{"topic": "T1", "draft": "D1"}]}),
    {"ok": True, "topics": ["T1"]}, "legacy")

add("markdown_fence", "legacy", "markdown_fence", "markdown 代码围栏包裹",
    "```json\n" + J([{"topic": "T", "draft": "D"}]) + "\n```",
    {"ok": True, "draft_checks": [{"idx": 0, "op": "eq", "value": "D"}]}, "legacy")

add("string_without_title", "legacy", "no_title", "无标题标记回退首行",
    J(["无标题正文"]), {"ok": True, "topics": ["无标题正文"]}, "legacy")

add("string_with_h3_title", "legacy", "h3_title", "h3 标题行",
    J(["### 一线城市房价拐点？\n\n正文……"]),
    {"ok": True, "topics": ["一线城市房价拐点？"]}, "legacy")

add("invalid_json_keeps_raw", "legacy", "invalid_json", "非法 JSON 保留 raw、ok=False",
    "这不是 JSON 输出", {"ok": False, "error": "__truthy__", "raw_preserved": True}, "legacy")

add("empty_output", "legacy", "empty", "空输出",
    "", {"ok": False, "error": "输出为空"}, "legacy")

# ---- 11-18 新协议：标题推荐段 + 拒答 ----
A1 = ("### 一、3个不同角度的标题及推荐理由\n"
      "#### 标题1（数据式·投资维度）：《英伟达狂赚653亿！营收暴增103%，全球科技股投资配置要重构？》\n"
      "推荐理由：直接抛出核心财报数据。\n\n"
      "### 二、金融分析文案初稿\n"
      "【热点引入】11月17日英伟达公布季度财报，均超市场预期。\n")
add("book_title_from_recommend", "2026-11-18", "book_title_recommend", "标题推荐段《》取话题",
    J({"output": [A1]}),
    {"ok": True, "articles_count": 1,
     "topics": ["英伟达狂赚653亿！营收暴增103%，全球科技股投资配置要重构？"],
     "skipped": 0,
     "draft_checks": [{"idx": 0, "op": "contains", "value": "金融分析文案初稿"}]}, "legacy")

A2 = ("### 一、3个不同角度的标题及推荐理由\n"
      "#### 标题1：《黄金7天狂跌88元，年后咋了？》\n"
      "### 二、财经分析文案初稿\n正文……\n")
R2 = ("该热点为纯文艺演出类娱乐事件，未涉及金融、投资、宏观经济等任何"
      "指定财经维度，不符合财经类创作的要求，因此无法为你创作符合规范的财经分析文案及标题。")
add("new_proto_filters_rejection", "2026-11-18", "rejection_mixed", "正常+拒答混合，拒答过滤",
    J({"output": [A2, R2]}),
    {"ok": True, "articles_count": 1, "topics": ["黄金7天狂跌88元，年后咋了？"], "skipped": 1}, "legacy")

R3 = "请您提供具体的财经热点话题内容，我才能为您创作吸引眼球的标题及相关财经分析文案哦。"
add("new_proto_all_rejected", "2026-11-18", "rejection_all", "全部拒答",
    J({"output": [R3]}), {"ok": True, "articles_count": 0, "skipped": 1}, "legacy")

N1 = ("### 一、3个不同角度的标题及推荐理由\n"
      "#### 1. 冲突式标题：《Lululemon翻包事件：信任危机会影响投资价值吗？》\n"
      "推荐理由：紧扣热点。\n---\n"
      "### 二、财经分析文案初稿\n【热点引入】11月13日北京门店事件。\n"
      "【核心逻辑】消费者信任与板块投资逻辑。\n")
add("structure_normalized_when_title_first", "2026-11-18", "structure_title_first", "标题段在前交换顺序",
    J({"output": [N1]}),
    {"ok": True, "normalized": 1,
     "draft_checks": [
         {"idx": 0, "op": "order", "value": "财经分析文案初稿|标题及推荐理由"},
         {"idx": 0, "op": "contains", "value": "【核心逻辑】消费者信任与板块投资逻辑。"},
         {"idx": 0, "op": "contains", "value": "Lululemon翻包事件"}]}, "legacy")

N2 = ("### 技能1：财经分析文案初稿\n**热点引入**：据《华尔街日报》报道，原油市场波动。\n"
      "**核心逻辑**：基金持仓变化。\n---\n### 技能2：3个标题及推荐理由\n"
      "#### 标题1：《对伊战争烧到美海军！原油、黄金、美债要变天？》\n推荐理由：紧扣热点。\n")
add("topic_skips_reference_booktitle", "2026-11-18", "reference_in_draft", "正文引用《》不误取为话题",
    J({"output": [N2]}),
    {"ok": True, "topics": ["对伊战争烧到美海军！原油、黄金、美债要变天？"],
     "topic_not_contains": [[ "华尔街日报" ]]}, "legacy")

N3 = ("### 技能1：金融分析文案初稿\n**热点引入**：财报超预期。\n---\n"
      "### 技能2：3个标题及推荐理由\n#### 标题1：《...》\n")
add("structure_already_normal", "2026-11-18", "structure_normal", "正常结构不被改动",
    J({"output": [N3]}),
    {"ok": True, "normalized": 0,
     "draft_checks": [{"idx": 0, "op": "startswith", "value": "### 技能1：金融分析文案初稿"}]}, "legacy")

# ---- 11-18 多平台分组协议 ----
MULTI = J({
    "X_output": [
        "### 适配X平台的内容输出\n#### X主标题\n1. **`APEC Shenzhen Run-Ins = Trade Windfall?`**\n\n正文X1",
        "#### 标题1：`Is Israel Seizing More Land?` #Geopolitics\n正文X2"],
    "gzh_output": ["# 《APEC深圳街头彩蛋，藏着区域经贸新风口？》\n（适配公众号长文）\n正文G1"],
    "wb_output": ["### 微博标题\n《APEC街头彩蛋！澳泰偶遇藏新风口？》#APEC\n正文W1"],
})
add("multi_platform_basic", "2026-11-18", "multi_platform", "多平台基础：平台清单/全局 idx",
    MULTI,
    {"ok": True, "error": "__none__", "platforms_count": 3,
     "platform_keys": ["X_output", "gzh_output", "wb_output"],
     "articles_count": 4, "idx_list": [1, 2, 3, 4]})
add("multi_platform_counts_names", "2026-11-18", "multi_platform", "平台 count/name",
    MULTI,
    {"ok": True,
     "platforms": [{"index": 0, "name": "X（推特）", "count": 2},
                   {"index": 1, "name": "微信公众号", "count": 1}]})
add("multi_platform_platform_field", "2026-11-18", "multi_platform", "每篇 platform 字段",
    MULTI,
    {"ok": True,
     "platform_fields": {"1": {"platform": "X_output", "platform_name": "X（推特）"},
                         "3": {"platform": "gzh_output"}}})
add("multi_platform_topics", "2026-11-18", "multi_platform", "各平台标题提取",
    MULTI,
    {"ok": True,
     "topics": ["APEC Shenzhen Run-Ins = Trade Windfall?", "Is Israel Seizing More Land?",
                "APEC深圳街头彩蛋，藏着区域经贸新风口？", "APEC街头彩蛋！澳泰偶遇藏新风口？"]})

add("multi_platform_filters_rejection", "2026-11-18", "rejection_mixed", "多平台拒答过滤+空平台占位",
    J({"X_output": ["无法为你创作符合规范的财经分析文案，未提供具体热点。",
                    "#### 标题：`Valid English Title Here`\n正文"], "wb_output": []}),
    {"ok": True, "articles_count": 1, "skipped": 1,
     "platforms": [{"index": 0, "count": 1, "skipped": 1}, {"index": 1, "count": 0}]})
add("multi_platform_unknown_key", "2026-11-18", "unknown_platform", "未知 *_output key 照常解析",
    J({"toutiao_output": ["#### 标题：《今日头条话题》\n正文"]}),
    {"ok": True, "platforms_count": 1, "articles_count": 1, "topics": ["今日头条话题"]})

# ---- 11-19 标题边界（LinkedIn/X）----
T1 = ("### 适配LinkedIn的专业版文章\n#### 标题（LinkedIn风格：专业精准，突出商务价值）\n"
      "《APEC深圳会议的财经洞察：从晚宴元素看大湾区的战略机遇》\n---\n正文")
add("title_colon_in_parenthetical_note", "2026-11-19", "title_booktitle_nextline", "括号注释冒号不误取",
    J({"X_output": [], "lkdn_output": [T1]}),
    {"ok": True, "topics": ["APEC深圳会议的财经洞察：从晚宴元素看大湾区的战略机遇"]})

T2 = ("### 适配X的3组内容（结构保持：标题→热点引入→核心逻辑→观点总结）\n---\n"
      "#### 【版本1：观点式适配】\n**标题**：APEC Dinner’s Cantonese Clues: 3 Key Finance Wins for GBA\n正文")
add("title_skips_descriptive_arrow", "2026-11-19", "title_bold_label", "结构说明行含箭头跳过",
    J({"X_output": [T2]}),
    {"ok": True, "topics": ["APEC Dinner’s Cantonese Clues: 3 Key Finance Wins for GBA"]})

T3 = "**标题**：Zhejiang’s 9,000 RMB Penalty: The Hidden Impact on Business\n正文"
add("title_bold_label_colon", "2026-11-19", "title_bold_label", "英文加粗标题标注",
    J({"lkdn_output": [T3]}),
    {"ok": True, "topics": ["Zhejiang’s 9,000 RMB Penalty: The Hidden Impact on Business"]})

T4 = ("### 适配X（英文平台）的内容输出\n#### 推荐英文标题（对应原3种逻辑）\n"
      "1. 【悬念式】Zhejiang Firm Fined 9k Yuan! Why Signal Jammers Matter\n正文")
add("title_recommended_label_style", "2026-11-19", "title_recommended_style", "推荐标题+风格前缀",
    J({"X_output": [T4]}),
    {"ok": True, "topics": ["Zhejiang Firm Fined 9k Yuan! Why Signal Jammers Matter"]})

T5 = ("### LinkedIn适配版内容（标题+正文，贴合LinkedIn职场受众：猎头、投资者）\n"
      "#### 标题（观点式，精准触达LinkedIn核心受众）：《AI for IT Ops Isn’t Layoffs—It’s a New Talent Signal》\n---\n正文")
add("title_balanced_note_with_title_word", "2026-11-19", "title_booktitle_same_line", "括号说明含标题词不误取",
    J({"lkdn_output": [T5]}),
    {"ok": True, "topics": ["AI for IT Ops Isn’t Layoffs—It’s a New Talent Signal"]})

T6 = "### 微博正文（含结构对应+短句风格）\n🔥快消圈两大关键信号！\n正文"
add("no_title_marker_first_heading", "2026-11-19", "title_hook_firstline", "无标题标记取开篇 hook",
    J({"wb_output": [T6]}), {"ok": True, "topics": ["🔥快消圈两大关键信号！"]})

# ---- 11-19 二次优化 ----
T7 = ("---\n### 微信公众号长文\n# 中俄美确立伙伴关系：全球投资的「和平红利」正在释放？\n"
      "各位关注全球投资的小伙伴们…")
add("title_from_after_separator", "2026-11-19", "title_after_separator", "元素以 --- 开头标题在后",
    J({"gzh_output": [T7]}),
    {"ok": True, "topics": ["中俄美确立伙伴关系：全球投资的「和平红利」正在释放？"]})

T8 = ("### 改写后的小红书风格商业&投资文案\n"
      "【标题】中俄美深圳会谈喊\"解决全球问题\"？投资者先盯这2个细节😱\n正文：…")
add("title_from_bracket_label", "2026-11-19", "title_bracket_label", "【标题】标注",
    J({"xhs_output": [T8]}),
    {"ok": True, "topics": ["中俄美深圳会谈喊\"解决全球问题\"？投资者先盯这2个细节😱"]})

T9 = ("### Adapted LinkedIn-Friendly Titles (3 Versions, Aligned to LinkedIn's Professional Audience)\n"
      "1. **Suspense-Driven**: *Shenzhen China-Russia Summit: Will It Break the Dollar's Grip?*\n"
      "2. **Opinion-Led**: *Shenzhen Summit Signals a New Local Currency Shift*\n---\n"
      "### Full LinkedIn Article\n#### Hotspot Introduction (Original: 热点引入)\n"
      "##### Positive Evidence Chain (USD Bypass Driving Change)\n- Post-2014 sanctions…")
add("title_style_colon_pattern", "2026-11-19", "title_style_colon", "英文风格:标题模式",
    J({"lkdn_output": [T9]}),
    {"ok": True, "topics": ["Shenzhen China-Russia Summit: Will It Break the Dollar's Grip?"]})

T10 = "### 适配小红书竖版的文生图提示词\n小红书竖版图文插画，画面主体：深圳平安金融中心…"
add("prompt_element_kept", "2026-11-19", "prompt_element", "文生图提示词元素保留不误判拒答",
    J({"xhs_output": [T10]}),
    {"ok": True, "articles_count": 1, "skipped": 0, "topic_nonempty": [0]})

T11a = ("### 一、改写后小红书风格商业投资文案\n"
        "家人们！最近中俄美会晤释放的信号，直接戳中全球投资的底层逻辑！\n"
        "🔹核心逻辑：利益共生的平等合作是关键风向标！")
T11b = ("---\n### 【改写后小红书风格财经文案】\n"
        "🤔地缘不再是玄学！中俄美这波操作，直接戳中投资者钱包核心！\n"
        "最近中俄美表态要搞伙伴关系…\n#宏观配置 #地缘与投资")
add("xhs_title_from_opening_hook", "2026-11-19", "title_hook_firstline", "小红书结构说明后 hook 作标题",
    J({"xhs_output": [T11a, T11b]}),
    {"ok": True, "topics": ["家人们！最近中俄美会晤释放的信号，直接戳中全球投资的底层逻辑！",
                             "🤔地缘不再是玄学！中俄美这波操作，直接戳中投资者钱包核心！"]})

add("gzh_title_no_regression", "2026-11-19", "title_after_separator", "结构说明后 markdown 标题回归守护",
    J({"gzh_output": [T7]}),
    {"ok": True, "topics": ["中俄美确立伙伴关系：全球投资的「和平红利」正在释放？"]})

# ---- 11-20 BC-004 ----
B1 = ("### 微博版全文（带话题/短句/互动感）\n#入职时间才是职场隐形KPI？#\n---\n"
      "#### 【热点炸了】\n某AI初创上市首日，员工期权账户集体跳涨…")
add("wb_title_single_hashtag", "20261120-100546", "title_wb_hashtag", "BC-004 结构说明后单话题标签",
    J({"wb_output": [B1]}), {"ok": True, "articles_count": 1, "topics": ["入职时间才是职场隐形KPI？"]})

B2 = ("【深圳水贝挤爆！黄金置换潮藏着啥信号🔥】\n（热点引入）\n"
      "谁懂啊！工作日黄金市场人满为患😱\n…\n#深圳水贝 #黄金消费 #投资风向 #财经观察")
add("wb_title_skips_trailing_stack", "20261120-100546", "title_wb_bracket", "BC-004 文末标签堆不误取",
    J({"wb_output": [B2]}),
    {"ok": True, "articles_count": 1, "topics": ["【深圳水贝挤爆！黄金置换潮藏着啥信号🔥】"]})

# ---- 11-20 BC-005 ----
C1 = ("### X (Twitter) Style Article (English, Short Sentences, Social-Fit)\n---\n"
      "#### Title (X-style, eye-catching, with hashtags)\n"
      "Will Gold Crash Every Time A-Shares Dip? Nov 20 Gold Tanks: Buy the Dip or Run? #Gold\n---")
add("title_english_label_nextline", "20261120-102813", "title_english_label", "BC-005 英文 Title 取下一行",
    J({"X_output": [C1]}),
    {"ok": True, "topics": ["Will Gold Crash Every Time A-Shares Dip? Nov 20 Gold Tanks: Buy the Dip or Run? #Gold"]})

C2 = "### 微信公众号长文：中俄美元首会晤：全球财经的平衡术而非颠覆术\n（开头引导）\n各位财粉注意！刚落幕的会晤背后藏着投资信号…"
add("title_struct_note_colon_suffix", "20261120-102813", "title_struct_colon", "BC-005 结构说明冒号后缀取真标题",
    J({"gzh_output": [C2]}),
    {"ok": True, "topics": ["中俄美元首会晤：全球财经的平衡术而非颠覆术"]})

C3 = ("### 微博版文案（短句+强互动+抓眼球）\n---\n#### 微博标题（自带话题+戳核心）\n"
      "#特朗普APEC后称访华意义深远# 亚太财经要变？先看信号vs实质！\n---")
add("title_wb_hashtag_then_hook", "20261120-102813", "title_wb_hashtag", "BC-005 话题标签后取文字",
    J({"wb_output": [C3]}), {"ok": True, "topics": ["亚太财经要变？先看信号vs实质！"]})

# ---- 11-24 workflow 拒答话术变形 ----
D1 = ("请你提供具体的财经热点事件、相关文案初稿或需要处理的内容哦，"
      "我会按照微博财经自媒体的风格要求，为你改写出贴合平台传播特性的热点文案~")
add("rejection_ask_for_draft", "2026-11-24-verify", "rejection_ask_draft", "新 workflow 索要初稿再改写（漏过滤修复）",
    J({"wb_output": [D1]}),
    {"ok": True, "articles_count": 0, "skipped": 1,
     "platforms": [{"index": 0, "count": 0, "skipped": 1}]}, "wb_output")

D2 = "请您提供具体的财经热点，我再为你创作财经文案。"
add("rejection_formal_you", "2026-11-24-verify", "rejection_ask_draft", "敬语变体同样过滤",
    J({"gzh_output": [D2]}), {"ok": True, "articles_count": 0, "skipped": 1}, "gzh_output")

OUT.write_text("\n".join(json.dumps(c, ensure_ascii=False) for c in cases) + "\n",
               encoding="utf-8")
print(f"WROTE {len(cases)} cases to {OUT}")
