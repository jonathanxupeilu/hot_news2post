"""场景切换 API 测试：工作流输出与存储全部 Mock，不发起真实 Coze 请求。"""
import json
import sys
from pathlib import Path

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import main  # noqa: E402
from store import RunStore  # noqa: E402

HOUSING_PARAMS = {"budget": "500-800万", "district": "浦东·前滩",
                  "purpose": "投资", "angle": "避坑"}


class SyncThread:
    """把后台执行同步化：POST 返回即完成，避免轮询与 sleep。"""

    def __init__(self, target, args=(), daemon=None):
        self.target, self.args = target, args

    def start(self):
        self.target(*self.args)


class _ThreadShim:
    Thread = SyncThread


def _mock_env(monkeypatch, tmp_path):
    monkeypatch.setenv("COZE_API_TOKEN", "pat_mock")
    monkeypatch.setenv("COZE_WORKFLOW_ID", "wf-fin")
    monkeypatch.setenv("COZE_HOUSING_WORKFLOW_ID", "wf-house")
    monkeypatch.setattr(main, "store", RunStore(tmp_path / "runs"))
    monkeypatch.setattr(main, "threading", _ThreadShim)
    calls = []

    def fake_stream(token, wf_id, parameters=None, **kwargs):
        calls.append({"token": token, "wf_id": wf_id, "parameters": parameters})
        yield {"type": "done", "output": json.dumps({
            "gzh_output": ["# 测试标题\n\n正文"],
            "wb_output": ["### 微博标题\n《测试标题》#话题\n正文"],
            "xhs_output": ["【标题】：测试\n\n正文"],
        }, ensure_ascii=False)}

    monkeypatch.setattr(main, "run_workflow_stream", fake_stream)
    return calls


def test_index_page_has_scenario_controls(monkeypatch, tmp_path):
    _mock_env(monkeypatch, tmp_path)
    html = TestClient(main.app).get("/").text
    assert 'id="scenario-tabs"' in html
    assert 'id="params-form"' in html
    assert 'scenario: state.scenario' in html


def test_config_exposes_all_scenarios(monkeypatch, tmp_path):
    _mock_env(monkeypatch, tmp_path)
    data = TestClient(main.app).get("/api/config").json()
    assert data["configured"] is True
    assert [s["key"] for s in data["scenarios"]] == ["finance", "housing", "daily_review"]
    assert all(s["configured"] for s in data["scenarios"])


def test_housing_run_routes_to_housing_workflow(monkeypatch, tmp_path):
    calls = _mock_env(monkeypatch, tmp_path)
    client = TestClient(main.app)
    resp = client.post("/api/runs", json={"scenario": "housing", "parameters": HOUSING_PARAMS})
    assert resp.status_code == 200, resp.text
    run_id = resp.json()["run_id"]
    assert calls[0]["wf_id"] == "wf-house"
    assert calls[0]["parameters"]["district"] == "浦东·前滩"
    meta = main.store.get_meta(run_id)
    assert meta["scenario"] == "housing"
    assert meta["status"] == "done"
    assert len(meta["articles"]) == 3


def test_finance_run_routes_to_legacy_workflow(monkeypatch, tmp_path):
    calls = _mock_env(monkeypatch, tmp_path)
    resp = TestClient(main.app).post("/api/runs", json={"scenario": "finance", "parameters": {}})
    assert resp.status_code == 200, resp.text
    assert calls[0]["wf_id"] == "wf-fin"
    assert main.store.get_meta(resp.json()["run_id"])["scenario"] == "finance"


def test_missing_housing_params_rejected_before_run(monkeypatch, tmp_path):
    calls = _mock_env(monkeypatch, tmp_path)
    resp = TestClient(main.app).post("/api/runs", json={"scenario": "housing", "parameters": {}})
    assert resp.status_code == 400
    assert "预算" in resp.json()["detail"]
    assert calls == []


def test_unconfigured_housing_rejected(monkeypatch, tmp_path):
    calls = _mock_env(monkeypatch, tmp_path)
    monkeypatch.delenv("COZE_HOUSING_WORKFLOW_ID")
    resp = TestClient(main.app).post(
        "/api/runs", json={"scenario": "housing", "parameters": HOUSING_PARAMS})
    assert resp.status_code == 400
    assert "COZE_HOUSING_WORKFLOW_ID" in resp.json()["detail"]
    assert calls == []


def test_unknown_scenario_rejected(monkeypatch, tmp_path):
    _mock_env(monkeypatch, tmp_path)
    resp = TestClient(main.app).post("/api/runs", json={"scenario": "unknown"})
    assert resp.status_code == 400
    assert "未知场景" in resp.json()["detail"]
