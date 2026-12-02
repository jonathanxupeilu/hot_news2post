"""每日实盘盘点的取数层。

扁平模块布局，与 main/parser/store 同级。职责单一：把「某日行情快照」取回成统一结构，
交给 market_report 组装 prompt。

三种 provider：
  - mock：内置假数据，用于回归测试，绝不用于真实发文
  - file：读 data/snapshots/{date}_{period}.json（真实行情，由对话内取数后落盘）
  - 未来接 Wind/通达信的直连 API 时只加一个 provider 函数，不动其他模块

为什么真实数据走「落盘快照」而不是后端直连：金融数据源（通达信/Wind）的鉴权绑在
对话会话上，后端服务进程拿不到。所以把「取数」和「写稿」拆开——取数在对话内完成并落盘，
写稿由前端按钮触发的后端读取快照，两边解耦。
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SNAPSHOT_DIR = Path(__file__).resolve().parent / "data" / "snapshots"
SNAPSHOT_REQUIRED = ("date", "indices", "industries", "news")

# 关注指数：全A + 成长风格 + 价值风格
# 注意 value_lowvol 用「中证红利低波动100」(930955)——「中证价值低波」这个名字在中证指数
# 官网查不到；931052 是「中证国信价值」，与「价值低波」不是一回事，勿混用。
INDEX_KEYS = {
    "all_a": "中证全指",
    "star50": "科创50",
    "gem": "创业板指",
    "value_lowvol": "中证红利低波动100",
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
                 provider: str = "file") -> dict:
    """统一取数入口。"""
    if provider == "mock":
        return mock_snapshot(date, period)
    if provider == "file":
        return load_snapshot(date, period)
    raise ValueError(f"未知数据源 provider: {provider}（可选 file / mock）")


def snapshot_path(date: str, period: str) -> Path:
    return SNAPSHOT_DIR / f"{date}_{period}.json"


def list_snapshots(period: str | None = None) -> list[dict]:
    """已落盘的快照清单，供前端提示「当前可用的是哪一天」。"""
    if not SNAPSHOT_DIR.exists():
        return []
    pattern = f"*_{period}.json" if period else "*.json"
    out = []
    for p in sorted(SNAPSHOT_DIR.glob(pattern), reverse=True):
        stem = p.stem
        date, _, per = stem.rpartition("_")
        if not date:
            continue
        out.append({"date": date, "period": per, "file": p.name,
                    "mtime": datetime.fromtimestamp(p.stat().st_mtime)
                             .strftime("%Y-%m-%d %H:%M")})
    return out


def load_snapshot(date: str | None = None, period: str = "close") -> dict:
    """读真实行情快照：指定日期优先，留空则取该时段最新一份。

    错误信息写成人话——快照没生成是常见操作遗漏，不该冒 StackTrace 给使用者。
    """
    if date:
        p = snapshot_path(date, period)
        if not p.exists():
            raise FileNotFoundError(
                f"没有 {date} 的{'午间' if period == 'noon' else '收盘'}快照。"
                f"请先在对话里拉取当日行情生成快照（python make_snapshot.py），"
                f"或把「数据源」切到 Mock 演示。")
    else:
        cands = sorted(SNAPSHOT_DIR.glob(f"*_{period}.json"), reverse=True) \
            if SNAPSHOT_DIR.exists() else []
        if not cands:
            raise FileNotFoundError(
                f"data/snapshots 下还没有任何{'午间' if period == 'noon' else '收盘'}快照。"
                f"请先在对话里拉取行情生成快照（python make_snapshot.py），"
                f"或把「数据源」切到 Mock 演示。")
        p = cands[0]

    data = json.loads(p.read_text(encoding="utf-8"))
    missing = [k for k in SNAPSHOT_REQUIRED if k not in data]
    if missing:
        raise ValueError(f"快照 {p.name} 缺字段: {missing}")
    data.setdefault("period", period)
    data.setdefault("source", "file")
    if not data.get("all_a_trend"):
        a = data["indices"]["all_a"]
        data["all_a_trend"] = judge_intraday(a["open"], a["close"], a["prev_close"])
    data["snapshot_file"] = p.name
    return data


def format_snapshot(snapshot: dict) -> str:
    """把快照压成给 LLM 的紧凑文本，避免 JSON 噪音占上下文。

    可选的 5/20 日涨幅、行业领涨股，有就带上——「最近一段时间」的风格对比
    没有这些数字就只能靠 LLM 编，宁可显式标注「未提供」。
    """
    span = "午间休盘" if snapshot.get("period") == "noon" else "收盘"
    lines = [f"日期：{snapshot['date']}（{span}）",
             f"全A走势：{snapshot['all_a_trend']}"]

    def pct_span(d: dict) -> str:
        parts = []
        if d.get("pct_5d") is not None:
            parts.append(f"5日 {d['pct_5d']}%")
        if d.get("pct_20d") is not None:
            parts.append(f"20日 {d['pct_20d']}%")
        return "，" + "，".join(parts) if parts else ""

    for code, name in INDEX_KEYS.items():
        d = snapshot["indices"].get(code)
        if not d:
            continue
        lines.append(f"- {name}({d['code']})：开 {d['open']} 高 {d['high']} "
                     f"低 {d['low']} 收 {d['close']}，涨跌 {d['pct']}%，"
                     f"成交 {d.get('amount_yi', '未提供')} 亿{pct_span(d)}")
    lines.append("行业表现：")
    for i in snapshot["industries"]:
        extra = []
        if i.get("pct_5d") is not None:
            extra.append(f"5日 {i['pct_5d']}%")
        if i.get("pct_20d") is not None:
            extra.append(f"20日 {i['pct_20d']}%")
        lines.append(f"- {i['name']} {i['pct']}%（龙头 {i.get('leader', '未提供')} "
                     f"{i.get('leader_pct', '未提供')}%，驱动 {i.get('driver', '待归因')}"
                     + (f"，{'，'.join(extra)}" if extra else "") + "）")
    if snapshot.get("news"):
        lines.append("消息面：")
        for n in snapshot["news"]:
            lines.append(f"- {n}")
    pf = snapshot.get("portfolio")
    if pf:
        lines.append(f"我的持仓当日（覆盖 {pf.get('coverage', '未知')}）："
                     f"组合 {pf['total_pct']}%，对照 {pf.get('benchmark', '未提供')}，"
                     f"超额 {pf.get('excess_pct', '未提供')} 个百分点")
        for it in pf.get("items", [])[:12]:
            lines.append(f"- {it['name']} {it['pct']}%（仓位占比 {it.get('weight_pct', '未提供')}%）")
    else:
        lines.append("我的持仓当日：未提供（第 4 步写「未提供」，不要编造持仓涨跌）")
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
