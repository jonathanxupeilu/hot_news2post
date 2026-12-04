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
    # 「数据源」不上表单（发文永远用真实快照，mock 仅经 API 参数留给测试）
    assert keys == ["date", "period", "holdings"]
    assert validate_params("daily_review", {"period": "close"}) is None
    assert "时段" in validate_params("daily_review", {"period": "bad"})
    # 表单外多传 provider 不报错（回归用例仍可用 mock）
    assert validate_params("daily_review", {"period": "close", "provider": "mock"}) is None


def test_mock_generate_conforms_to_platform_protocol():
    raw = mock_generate("2026-12-02", "close", "科创50ETF 40%")
    obj = json.loads(raw)
    assert set(obj) == {"gzh_output", "wb_output", "xhs_output"}
    assert all(isinstance(v, list) and len(v) == 1 for v in obj.values())
    parsed = parse_output(raw)
    assert parsed["ok"] is True
    assert len(parsed["articles"]) == 3
    assert all(not a["topic"].startswith("话题") for a in parsed["articles"])


def test_local_run_blank_date_resolves_to_today(monkeypatch, tmp_path):
    """表单承诺「日期留空为今天」：local 执行链必须把空日期解析成今天，
    绝不能传 None 让 file provider 静默回退到磁盘上最新（可能很旧）的快照。"""
    from datetime import datetime

    import market_report

    captured = {}

    def fake_generate(date, period, holdings, provider):
        captured["date"] = date
        return json.dumps({"gzh_output": ["# t"], "wb_output": ["w"], "xhs_output": ["x"]})

    monkeypatch.setattr(market_report, "generate", fake_generate)
    monkeypatch.setattr(main, "store", RunStore(tmp_path / "runs"))
    run_id = main.store.create_run("daily_review")
    main._runs[run_id] = {"events": [], "status": "running", "started": 0.0}
    main._execute_local(run_id, {"date": "  ", "period": "close",
                                 "holdings": "", "provider": "file"})
    assert captured["date"] == datetime.now().strftime("%Y-%m-%d")
    assert main._runs[run_id]["status"] == "done"


def test_delete_run_and_guards(monkeypatch, tmp_path):
    """删除生成记录：正常删 / 重复删 404 / 运行中 409 / 非法 id 400。"""
    monkeypatch.setattr(main, "store", RunStore(tmp_path / "runs"))
    monkeypatch.setattr(main, "_runs", {})
    client = TestClient(main.app)

    rid = main.store.create_run("daily_review")
    main.store.set_status(rid, "done")
    assert client.delete(f"/api/runs/{rid}").status_code == 200
    assert not (tmp_path / "runs" / rid).exists()
    assert client.delete(f"/api/runs/{rid}").status_code == 404

    rid2 = main.store.create_run("daily_review")
    main.store.set_status(rid2, "running")
    assert client.delete(f"/api/runs/{rid2}").status_code == 409
    assert (tmp_path / "runs" / rid2).exists()

    assert client.delete("/api/runs/..%5Cevil").status_code in (400, 404)


def test_api_holdings_prefills_from_mirror():
    """「我的持仓」表单默认值来源：/api/holdings 返回持仓镜像文本。"""
    resp = TestClient(main.app).get("/api/holdings")
    assert resp.status_code == 200
    body = resp.json()
    assert body["has_data"] is True, "data/holdings.json 缺失，先跑 export_holdings.py"
    assert body["as_of"] and "持仓快照" in body["text"]


def test_mock_generate_blank_date_title_not_none():
    """date=None 时标题用快照日期，不能出现「# None 实盘盘点」。"""
    from datetime import datetime

    raw = mock_generate(None, "close", "科创50ETF 40%")
    today = datetime.now().strftime("%Y-%m-%d")
    assert "None 实盘盘点" not in raw
    assert today in raw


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
