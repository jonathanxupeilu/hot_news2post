"""每日实盘盘点的取数层。

扁平模块布局，与 main/parser/store 同级。职责单一：把「某日行情快照」取回成统一结构，
交给 market_report 组装 prompt。真实数据源 token 未定，先提供 Mock provider 保证端到端可跑；
将来接 Wind/通达信/akshare 时只加一个 provider 函数，不动其他模块。

真实形态参考：指数开销高低收 + 涨跌幅、风格指数、申万行业涨跌排名、财经新闻标题。
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent

# 关注指数：全A + 成长风格 + 价值风格
INDEX_KEYS = {
    "all_a": "中证全指",
    "star50": "科创50",
    "gem": "创业板指",
    "value_lowvol": "中证价值低波",
    "dividend": "中证红利",
}


def _idx(code: str, name: str, open_: float, high: float, low: float,
         close: float, prev_close: float, amount_yi: float) -> dict:
    return {
        "code": code, "name": name,
        "open": open_, "high": high, "low": low, "close": close,
        "prev_close": prev_close,
        "pct": round((close / prev_close - 1) * 100, 2),
        "amount_yi": amount_yi,
    }


def judge_intraday(open_: float, close: float, prev_close: float) -> str:
    """按开盘相对昨收、收盘相对开盘，判四种走势。"""
    gap_up = open_ > prev_close
    intraday_up = close >= open_
    return {
        (True, True): "高开高走",
        (True, False): "高开低走",
        (False, True): "低开高走",
        (False, False): "低开低走",
    }[(gap_up, intraday_up)]


def mock_snapshot(date: str | None = None, period: str = "close") -> dict:
    """Mock 行情快照：形态贴近真实数据，数值固定便于回归。

    period: "noon" 午间休盘 / "close" 收盘。Mock 下两者数值不同，
    用于验证「午间 + 收盘」两段数据的组装逻辑。
    """
    date = date or datetime.now().strftime("%Y-%m-%d")
    noon = period == "noon"
    k = 0.35 if noon else 1.0  # 午间波动小一些

    indices = {
        "all_a": _idx("000985", "中证全指", 4820.0, 4860.0 * k + 4820 * (1 - k),
                      4795.0, 4848.5 if not noon else 4836.2,
                      4805.0, 9200.0 if not noon else 5100.0),
        "star50": _idx("000688", "科创50", 1088.0, 1105.0, 1079.0,
                       1098.4 if not noon else 1092.1, 1080.0, 1850.0),
        "gem": _idx("399006", "创业板指", 2210.0, 2245.0, 2201.0,
                    2236.7 if not noon else 2224.3, 2195.0, 3100.0),
        "value_lowvol": _idx("931052", "中证价值低波", 3450.0, 3462.0, 3441.0,
                             3455.8 if not noon else 3452.4, 3448.0, 620.0),
        "dividend": _idx("000922", "中证红利", 5610.0, 5635.0, 5602.0,
                         5628.3 if not noon else 5619.7, 5600.0, 780.0),
    }
    # 午间用同一组开收判断，收盘用收盘价
    trend = judge_intraday(indices["all_a"]["open"], indices["all_a"]["close"],
                           indices["all_a"]["prev_close"])

    industries = [
        {"name": "半导体", "pct": 3.42, "leader": "中芯国际", "leader_pct": 6.8,
         "driver": "业绩超预期", "news": "头部晶圆厂 Q3 产能利用率创新高"},
        {"name": "证券", "pct": 2.15, "leader": "中信证券", "leader_pct": 3.1,
         "driver": "政策支持", "news": "证监会发布并购重组新规"},
        {"name": "电力设备", "pct": 1.87, "leader": "宁德时代", "leader_pct": 2.4,
         "driver": "行业整体", "news": "储能装机数据超预期"},
        {"name": "银行", "pct": -0.62, "leader": "招商银行", "leader_pct": -0.4,
         "driver": "资金切换", "news": "红利板块资金流向成长"},
        {"name": "食品饮料", "pct": -1.24, "leader": "贵州茅台", "leader_pct": -1.8,
         "driver": "个别龙头拖累", "news": "白酒动销数据偏弱"},
    ]

    news = [
        "证监会发布上市公司并购重组新规，简化审核流程",
        "头部晶圆厂披露 Q3 产能利用率创新高，市场预期半导体景气延续",
        "储能装机数据超预期，电力设备板块获资金关注",
        "央行公开市场净投放 1200 亿元，流动性维持宽松",
    ]

    return {
        "date": date,
        "period": period,
        "all_a_trend": trend,
        "indices": indices,
        "industries": industries,
        "news": news,
        "source": "mock",
    }


def get_snapshot(date: str | None = None, period: str = "close",
                 provider: str = "mock") -> dict:
    """统一取数入口。provider="mock" 之外留待真实数据源接入。"""
    if provider == "mock":
        return mock_snapshot(date, period)
    raise ValueError(f"未知数据源 provider: {provider}（当前仅支持 mock，真实 token 后补）")


def format_snapshot(snapshot: dict) -> str:
    """把快照压成给 LLM 的紧凑文本，避免 JSON 噪音占上下文。"""
    lines = [f"日期：{snapshot['date']}（{snapshot['period']}）",
             f"全A走势：{snapshot['all_a_trend']}"]
    for code, name in INDEX_KEYS.items():
        d = snapshot["indices"].get(code)
        if not d:
            continue
        lines.append(f"- {name}({d['code']})：开 {d['open']} 高 {d['high']} "
                     f"低 {d['low']} 收 {d['close']}，涨跌 {d['pct']}%，"
                     f"成交 {d['amount_yi']} 亿")
    lines.append("行业表现：")
    for i in snapshot["industries"]:
        lines.append(f"- {i['name']} {i['pct']}%（龙头 {i['leader']} {i['leader_pct']}%，"
                     f"驱动 {i['driver']}，消息：{i['news']}）")
    lines.append("消息面：")
    for n in snapshot["news"]:
        lines.append(f"- {n}")
    return "\n".join(lines)


def load_snapshot_from_file(path: str | Path) -> dict:
    """从用户提供的 JSON 文件加载真实快照（token 未定时的过渡方案）。"""
    p = Path(path)
    data = json.loads(p.read_text(encoding="utf-8"))
    required = ("date", "all_a_trend", "indices", "industries", "news")
    missing = [k for k in required if k not in data]
    if missing:
        raise ValueError(f"快照文件缺字段: {missing}")
    data["source"] = "file"
    return data
