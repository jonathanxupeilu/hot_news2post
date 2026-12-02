"""把一次真实取数的结果规范成行情快照，落盘到 data/snapshots/。

用法：
    python make_snapshot.py draft.json            # 从文件读草稿
    cat draft.json | python make_snapshot.py -    # 从标准输入读

输入是最省事的手写草稿，只给原始数字即可（开高低收 + 昨收 + 成交额元）：
    {
      "date": "2026-12-01", "period": "close",
      "indices": {"all_a": {"code": "000985", "name": "中证全指",
                            "open": 5048.29, "high": 5081.90, "low": 5014.13,
                            "close": 5039.57, "prev_close": 5091.30,
                            "amount": 1822957033800, "pct_5d": -1.2, "pct_20d": 3.4}},
      "industries": [{"name": "小金属", "pct": 4.32, "leader": "北方稀土",
                      "leader_pct": 10.01, "pct_5d": 12.44,
                      "driver": "行业整体", "news": "稀土出口配额收紧"}],
      "news": ["..."]
    }

脚本负责：涨跌幅换算、成交额换算成亿、全A走势判定、必填校验、按日期落盘。
不在脚本里做的是「归因」——driver/news 必须来自真实消息，由取数人填写，脚本不猜。
"""
from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

from market_data import (INDEX_KEYS, SNAPSHOT_REQUIRED, SNAPSHOT_DIR,
                         judge_intraday, snapshot_path)

OPTIONAL_INDEX_FIELDS = ("pct_5d", "pct_20d")


def _num(value, field: str) -> float:
    if value is None:
        raise ValueError(f"缺少数值字段: {field}")
    return float(value)


def normalize_index(key: str, raw: dict) -> dict:
    name = raw.get("name") or INDEX_KEYS.get(key, key)
    o = _num(raw.get("open"), f"{key}.open")
    h = _num(raw.get("high"), f"{key}.high")
    lo = _num(raw.get("low"), f"{key}.low")
    c = _num(raw.get("close"), f"{key}.close")
    prev = _num(raw.get("prev_close"), f"{key}.prev_close")
    if prev <= 0:
        raise ValueError(f"{key}.prev_close 必须大于 0")
    out = {
        "code": str(raw.get("code") or ""), "name": name,
        "open": round(o, 2), "high": round(h, 2), "low": round(lo, 2),
        "close": round(c, 2), "prev_close": round(prev, 2),
        "pct": round((c / prev - 1) * 100, 2),
        "amount_yi": round(_num(raw.get("amount"), f"{key}.amount") / 1e8, 2)
        if raw.get("amount") is not None else None,
    }
    for f in OPTIONAL_INDEX_FIELDS:
        if raw.get(f) is not None:
            out[f] = float(raw[f])
    return out


def normalize_industry(raw: dict) -> dict:
    name = (raw.get("name") or "").strip()
    if not name:
        raise ValueError("industries 里有条目缺 name")
    out = {
        "name": name,
        "pct": round(_num(raw.get("pct"), f"{name}.pct"), 2),
        "leader": (raw.get("leader") or "").strip() or "未提供",
        "leader_pct": round(float(raw["leader_pct"]), 2)
        if raw.get("leader_pct") is not None else None,
        "driver": (raw.get("driver") or "").strip() or "待归因",
        "news": (raw.get("news") or "").strip() or "未提供",
    }
    for f in ("pct_5d", "pct_20d"):
        if raw.get(f) is not None:
            out[f] = float(raw[f])
    return out


def normalize_portfolio(raw: dict | None) -> dict | None:
    """持仓当日表现（可选）。没有就别造——第 4 步会显式写「未提供」。"""
    if not raw:
        return None
    items = []
    for it in raw.get("items") or []:
        name = (it.get("name") or "").strip()
        if not name:
            raise ValueError("portfolio.items 里有条目缺 name")
        items.append({
            "name": name,
            "code": str(it.get("code") or ""),
            "pct": round(float(it.get("pct")), 2),
            "weight_pct": round(float(it["weight_pct"]), 2)
            if it.get("weight_pct") is not None else None,
        })
    return {
        "as_of": (raw.get("as_of") or "").strip() or None,
        "total_pct": round(float(raw.get("total_pct")), 3),
        "benchmark": (raw.get("benchmark") or "").strip() or "未提供",
        "excess_pct": round(float(raw["excess_pct"]), 2)
        if raw.get("excess_pct") is not None else None,
        "coverage": (raw.get("coverage") or "").strip() or "未提供",
        "items": items,
    }


def normalize(draft: dict) -> dict:
    date = (draft.get("date") or "").strip()
    if not date:
        raise ValueError("缺少 date（YYYY-MM-DD）")
    period = (draft.get("period") or "close").strip()
    if period not in ("close", "noon"):
        raise ValueError("period 只能是 close / noon")

    raw_indices = draft.get("indices") or {}
    if not raw_indices:
        raise ValueError("indices 不能为空")
    indices = {k: normalize_index(k, v) for k, v in raw_indices.items() if v}

    industries = [normalize_industry(i) for i in draft.get("industries") or []]
    news = [(n or "").strip() for n in draft.get("news") or [] if (n or "").strip()]

    all_a = indices.get("all_a")
    trend = (draft.get("all_a_trend") or "").strip()
    if not trend:
        if not all_a:
            raise ValueError("没有 all_a 指数时必须显式给 all_a_trend")
        trend = judge_intraday(all_a["open"], all_a["close"], all_a["prev_close"])

    snapshot = {
        "date": date, "period": period, "all_a_trend": trend,
        "indices": indices, "industries": industries, "news": news,
        "source": (draft.get("source") or "").strip() or "manual",
        "captured_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    portfolio = normalize_portfolio(draft.get("portfolio"))
    if portfolio:
        snapshot["portfolio"] = portfolio
    missing = [k for k in SNAPSHOT_REQUIRED if not snapshot.get(k) and k not in ("industries", "news")]
    if missing:
        raise ValueError(f"快照缺字段: {missing}")
    if not industries:
        raise ValueError("industries 不能为空（至少给几个行业，否则无法做结构归因）")
    return snapshot


def write_snapshot(snapshot: dict) -> Path:
    SNAPSHOT_DIR.mkdir(parents=True, exist_ok=True)
    p = snapshot_path(snapshot["date"], snapshot["period"])
    p.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")
    return p


def main(argv: list[str]) -> int:
    src = argv[1] if len(argv) > 1 else "-"
    text = sys.stdin.read() if src == "-" else Path(src).read_text(encoding="utf-8")
    draft = json.loads(text)
    snapshot = normalize(draft)
    p = write_snapshot(snapshot)

    print(f"已写入 {p}")
    print(f"  日期 {snapshot['date']}（{snapshot['period']}）走势 {snapshot['all_a_trend']}")
    for k, v in snapshot["indices"].items():
        print(f"  {v['name']:<8} {v['pct']:>7.2f}%  收 {v['close']}")
    print(f"  行业 {len(snapshot['industries'])} 个 / 消息 {len(snapshot['news'])} 条")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
