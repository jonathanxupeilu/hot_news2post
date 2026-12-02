"""从腾讯文档导出持仓快照到 data/holdings.json。

在 WorkBuddy 会话里运行（会话持有腾讯文档个人版授权）：
    python export_holdings.py <xpl_cells.json>

xpl_cells.json 由会话调用腾讯文档 sheet.get_cell_data 拿到：
    在会话里按表格名定位 file_id / sheet_id（XPL 子表），end_col=15 end_row=60。
    具体文档 ID 属私人凭据，不写进公开仓库，只在会话里使用。

后端服务不调本脚本，只读导出的 data/holdings.json（已 gitignore）。
"""
from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "data" / "holdings.json"


def num(value) -> float:
    try:
        return float(str(value).replace(",", "").replace("HK$", "").replace("$", ""))
    except (ValueError, TypeError):
        return 0.0


def parse_cells(cells: list[dict]) -> dict:
    rows: dict[int, dict[int, str]] = {}
    for c in cells:
        v = c.get("string_value") or (str(c["number_value"]) if c.get("number_value") else "")
        rows.setdefault(c["row"], {})[c["col"]] = str(v).strip()

    positions = []
    for r in range(1, 61):
        row = rows.get(r, {})
        name = row.get(4, "")
        asset_class = row.get(0, "")
        if not name or asset_class == "实物":
            continue
        rmb = num(row.get(11, ""))
        if rmb <= 0:
            continue
        positions.append({
            "asset_class": row.get(0, ""), "class": row.get(1, ""),
            "market": row.get(2, ""), "code": row.get(3, ""), "name": name,
            "quantity": row.get(5, ""), "industry": row.get(6, ""),
            "close_price": num(row.get(8, "")), "rmb_value": round(rmb, 2),
        })

    total = sum(num(rows.get(r, {}).get(11, "")) for r in (51, 59, 60))
    return {
        "as_of": datetime.now().strftime("%Y-%m-%d"),
        "source": "腾讯文档 投资组合追踪器20261009 / XPL",
        "file_id": "private-tencent-doc",
        "total_assets": round(total, 2),
        "positions": positions,
    }


def main() -> None:
    if len(sys.argv) < 2:
        print("用法: python export_holdings.py <xpl_cells.json>")
        print("xpl_cells.json 由腾讯文档 sheet.get_cell_data 导出（文档 ID 在会话里查，不入库）")
        sys.exit(1)
    src = Path(sys.argv[1])
    cells = json.loads(src.read_text(encoding="utf-8"))["cells"]
    snapshot = parse_cells(cells)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"导出完成: {OUT} | 持仓 {len(snapshot['positions'])} 只 | 总资产 {snapshot['total_assets']:,.2f}")


if __name__ == "__main__":
    main()
