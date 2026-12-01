"""持仓快照读取层：后端只读本地 data/holdings.json，不碰腾讯文档鉴权。

快照由 export_holdings.py 从腾讯文档「投资组合追踪器20261009」导出，
每次持仓变动后重跑导出脚本即可。后端零外部依赖。
"""
from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DEFAULT_PATH = ROOT / "data" / "holdings.json"


def load_holdings(path: str | Path | None = None) -> dict:
    p = Path(path) if path else DEFAULT_PATH
    if not p.exists():
        return {}
    data = json.loads(p.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or "positions" not in data:
        raise ValueError(f"持仓快照格式不对: {p}")
    return data


def summarize(data: dict) -> dict:
    """给 LLM 看的紧凑摘要：总资产、三类占比、行业分布、重仓 Top10。"""
    if not data:
        return {}
    pos = [p for p in data["positions"] if p.get("rmb_value", 0) > 0]
    total = data.get("total_assets") or sum(p["rmb_value"] for p in pos)
    by_class, by_industry, by_market = defaultdict(float), defaultdict(float), defaultdict(float)
    for p in pos:
        v = p["rmb_value"]
        by_class[p.get("class", "未分类")] += v
        by_industry[p.get("industry", "未分类")] += v
        by_market[p.get("market", "未知")] += v
    top = sorted(pos, key=lambda p: -p["rmb_value"])[:10]
    return {
        "as_of": data.get("as_of", ""),
        "source": data.get("source", ""),
        "total_assets": round(total, 2),
        "by_class": {k: round(v / total * 100, 2) for k, v in
                     sorted(by_class.items(), key=lambda x: -x[1])},
        "by_market": {k: round(v / total * 100, 2) for k, v in
                      sorted(by_market.items(), key=lambda x: -x[1])},
        "by_industry": {k: round(v / total * 100, 2) for k, v in
                        sorted(by_industry.items(), key=lambda x: -x[1])},
        "top_holdings": [
            {"name": p["name"], "code": p.get("code", ""), "industry": p.get("industry", ""),
             "class": p.get("class", ""), "rmb_value": round(p["rmb_value"], 2),
             "weight_pct": round(p["rmb_value"] / total * 100, 2)}
            for p in top
        ],
        "position_count": len(pos),
    }


def format_for_prompt(data: dict) -> str:
    s = summarize(data)
    if not s:
        return "（未提供持仓快照）"
    lines = [
        f"持仓快照（{s['as_of']}，来源 {s['source']}）：",
        f"总资产 {s['total_assets']:,.0f} 元，持仓 {s['position_count']} 只",
        "资产定位：" + " / ".join(f"{k} {v}%" for k, v in s["by_class"].items()),
        "市场分布：" + " / ".join(f"{k} {v}%" for k, v in s["by_market"].items()),
        "行业分布（前 8）：" + " / ".join(
            f"{k} {v}%" for k, v in list(s["by_industry"].items())[:8]),
        "重仓 Top10：",
    ]
    for p in s["top_holdings"]:
        lines.append(f"- {p['name']}({p['code']}) {p['industry']} "
                     f"{p['class']} 占比 {p['weight_pct']}%")
    return "\n".join(lines)
