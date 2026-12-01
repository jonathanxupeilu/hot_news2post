"""每日实盘盘点场景的 Mock 测试：不触发真实数据源与 LLM。"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient

import main  # noqa: E402
from market_data import get_snapshot, judge_intraday  # noqa: E402
from market_report import mock_generate  # noqa: E402
from parser import parse_output  # noqa: E402
from scenarios import get_scenario, validate_params  # noqa: E402
from store import RunStore  # noqa: E402


def test_judge_intraday_four_cases():
    assert judge_intraday(110, 115, 100) == "高开高走"
    assert judge_intraday(110, 105, 100) == "高开低走"
    assert judge_intraday(95, 100, 100) == "低开高走"
    assert judge_intraday(95, 92, 100) == "低开低走"


def test_mock_snapshot_shape():
    s = get_snapshot("2026-12-02", "close", "mock")
    assert s["date"] == "2026-12-02"
    assert s["source"] == "mock"
    assert set(s["indices"]) >= {"all_a", "star50", "gem", "value_lowvol", "dividend"}
    assert s["industries"] and s["news"]
    assert s["all_a_trend"] in ("高开高走", "高开低走", "低开高走", "低开低走")


def test_daily_review_scenario_registered():
    cfg = get_scenario("daily_review")
    assert cfg["runner"] == "local"
    keys = [f["key"] for f in cfg["params_schema"]]
    assert keys == ["date", "period", "holdings", "provider"]
    assert validate_params("daily_review", {"period": "close", "provider": "mock"}) is None
    assert "时段" in validate_params("daily_review", {"period": "bad", "provider": "mock"})


def test_mock_generate_conforms_to_platform_protocol():
    raw = mock_generate("2026-12-02", "close", "科创50ETF 40%")
    obj = json.loads(raw)
    assert set(obj) == {"gzh_output", "wb_output", "xhs_output"}
    assert all(isinstance(v, list) and len(v) == 1 for v in obj.values())
    parsed = parse_output(raw)
    assert parsed["ok"] is True
    assert len(parsed["articles"]) == 3
    assert all(not a["topic"].startswith("话题") for a in parsed["articles"])


def test_daily_review_run_end_to_end(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "store", RunStore(tmp_path / "runs"))
    monkeypatch.setattr(main, "_runs", {})
    monkeypatch.setattr(main, "threading", type("T", (), {
        "Thread": staticmethod(lambda target, args, daemon: type("Th", (), {
            "start": lambda self: target(*args)})())})())
    monkeypatch.delenv("JUDGE_API_KEY", raising=False)
    monkeypatch.setenv("JUDGE_API_KEY", "sk_mock")
    monkeypatch.setenv("JUDGE_BASE_URL", "https://example.com/v1")
    monkeypatch.setenv("JUDGE_MODEL", "qwen3.8-omni-flash")

    resp = TestClient(main.app).post("/api/runs", json={
        "scenario": "daily_review",
        "parameters": {"date": "2026-12-02", "period": "close",
                       "holdings": "科创50ETF 40%", "provider": "mock"},
    })
    assert resp.status_code == 200, resp.text
    run_id = resp.json()["run_id"]
    meta = main.store.get_meta(run_id)
    assert meta["scenario"] == "daily_review"
    assert meta["parsed_ok"] is True
    assert len(meta["articles"]) == 3
    assert [p["key"] for p in meta["platforms"]] == ["gzh_output", "wb_output", "xhs_output"]


def test_holdings_snapshot_summary():
    from holdings import load_holdings, summarize
    data = load_holdings()
    assert data["positions"], "持仓快照未生成（先跑 export_holdings.py）"
    s = summarize(data)
    assert s["position_count"] == len([p for p in data["positions"] if p["rmb_value"] > 0])
    assert "收息股" in s["by_class"] and "进攻型" in s["by_class"]
    assert "腾讯控股" in [p["name"] for p in s["top_holdings"]]


def test_mock_generate_uses_holdings_snapshot(monkeypatch):
    from market_report import mock_generate
    raw = mock_generate("2026-12-02", "close", "")
    assert "持仓快照" in raw or "未提供持仓" not in raw
