"""每日实盘盘点的本地生成链：取数快照 → 分析 prompt → LLM → *_output 协议。

不依赖 Coze。LLM 复用 .env 的 JUDGE_* 配置（同一家百炼，换个用途）。
产出严格走平台分组协议，直接交 parser.parse_output，下游零改动。
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import httpx
from dotenv import load_dotenv

from holdings import format_for_prompt, load_holdings
from market_data import format_snapshot, get_snapshot

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env")

SYSTEM_PROMPT = """你是财经自媒体作者，写「每日实盘盘点」文章。基于给定的行情快照与持仓，按平台输出初稿。

必须覆盖四步分析：
1. 走势判断：今天全A是高开低走/低开高走/高开高走/低开低走，结合消息面归因。
2. 风格对比：今天与最近，成长（科创50/创业板指）vs 价值（价值低波/红利）谁占优。
3. 行业结构：今天与最近表现好的行业，区分「整体行情好」还是「个别龙头带动」，
   归因到业绩超预期或政策支持，基于给定消息面，不要编造未给出的数据。
4. 持仓表现：相对大盘的超额/落后，重仓方向与当天大新闻的关联。

硬约束（违反即为错误稿件）：
- 只用给定数据，缺数据就写「数据未提供」，禁止编造精确数字、文件名、研报观点。
- 说「最近一段时间」必须引用给出的「5日/20日」涨幅数字。数字为正就是涨，为正时
  禁止写成「累计下跌」「动能衰竭」；当日跌但5日/20日仍为正，要写成「高位回调」。
- 个股涨跌若消息面没有对应利空/利好，只可写「未见明确消息面驱动，跟随板块资金流动」，
  禁止编造监管、业绩、政策等具体原因。
- 持仓是静态快照：可以写判断与计划，禁止虚构「今天买了/卖了/调仓」等实际交易动作。
- 每个平台数组只放 1 个元素，元素是一整段 markdown（含标题+正文）。
- 只输出 JSON 对象，不要代码块、不要解释。"""


def llm_config() -> dict:
    cfg = {
        "api_key": os.getenv("JUDGE_API_KEY", "").strip(),
        "base_url": os.getenv("JUDGE_BASE_URL", "").strip(),
        "model": os.getenv("JUDGE_MODEL", "").strip(),
    }
    missing = [k for k, v in cfg.items() if not v]
    if missing:
        raise RuntimeError("缺少 LLM 配置：" + ", ".join(missing))
    return cfg


def build_user_prompt(snapshot: dict, holdings: str) -> str:
    # 表单手填优先；否则用本地快照（data/holdings.json，由腾讯文档导出）
    if not holdings.strip():
        holdings = format_for_prompt(load_holdings())
    return (
        "==行情快照==\n" + format_snapshot(snapshot) + "\n\n"
        "==我的持仓==\n" + (holdings.strip() or "（未提供持仓，跳过第 4 步，不要虚构持仓）") + "\n\n"
        "输出 JSON，结构：\n"
        '{"gzh_output":["# 标题\\n\\n正文 markdown"],'
        '"wb_output":["微博正文"],'
        '"xhs_output":["小红书正文"]}\n'
        "四个分析点用 markdown 小标题组织，平台风格各自适配。\n"
        "第二步判断「最近一段时间」之前，先把各指数的当日 / 5日 / 20日 涨幅逐个列出来，再下结论。"
    )


def call_llm(prompt: str, cfg: dict) -> str:
    url = cfg["base_url"].rstrip("/") + "/chat/completions"
    payload = {
        "model": cfg["model"],
        "temperature": 0.4,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": prompt},
        ],
    }
    if "omni" not in cfg["model"].lower():
        payload["response_format"] = {"type": "json_object"}
    else:
        payload["modalities"] = ["text"]
        payload["reasoning_effort"] = "none"
    headers = {"Authorization": f"Bearer {cfg['api_key']}",
               "Content-Type": "application/json"}
    with httpx.Client(timeout=httpx.Timeout(180.0)) as client:
        resp = client.post(url, headers=headers, json=payload)
        resp.raise_for_status()
        msg = resp.json()["choices"][0]["message"]
        content = msg.get("content")
    if isinstance(content, list):
        content = "".join(c.get("text", "") for c in content
                          if isinstance(c, dict) and c.get("type") == "text")
    if not content:
        raise RuntimeError("LLM 未返回正文")
    return content


def extract_json(text: str) -> str:
    """剥围栏，截取 JSON 对象字符串，交 parser.parse_output。"""
    import re
    s = text.strip()
    s = re.sub(r"^```(?:json)?\s*|\s*```$", "", s, flags=re.I)
    start, end = s.find("{"), s.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("LLM 输出中没有 JSON 对象")
    return s[start:end + 1]


def generate(date: str, period: str, holdings: str, provider: str = "mock") -> str:
    """完整本地生成链，返回可直接喂 parse_output 的 raw 字符串。"""
    snapshot = get_snapshot(date, period, provider)
    prompt = build_user_prompt(snapshot, holdings)
    cfg = llm_config()
    return extract_json(call_llm(prompt, cfg))


def mock_generate(date: str, period: str, holdings: str) -> str:
    """Mock 生成：不调 LLM，产出合协议的 raw，用于第一轮测试。"""
    snapshot = get_snapshot(date, period, "mock")
    date = snapshot["date"]  # 标题日期与快照一致，防调用方传 None 时写出「# None 实盘盘点」
    trend = snapshot["all_a_trend"]
    if not holdings.strip():
        holdings = format_for_prompt(load_holdings()).splitlines()[0]
    body = (
        f"# {date} 实盘盘点：全A{trend}\n\n"
        f"## 走势与归因\n全A今日{trend}，消息面关注并购重组新规与流动性投放。\n\n"
        f"## 风格对比\n科创50 {snapshot['indices']['star50']['pct']}%，"
        f"中证红利 {snapshot['indices']['dividend']['pct']}%，成长占优。\n\n"
        f"## 行业结构\n半导体领涨，龙头带动为主。\n\n"
        f"## 持仓表现\n{holdings or '（未提供持仓）'}\n"
    )
    return json.dumps({
        "gzh_output": [body],
        "wb_output": [f"{date} 全A{trend}，成长占优，半导体领涨。你今天踩对节奏了吗？#财经热点#"],
        "xhs_output": [f"# {date} 实盘复盘\n\n今日全A{trend}，成长风格占优，收工复盘👇"],
    }, ensure_ascii=False)
