"""场景注册表单元测试：只操作环境变量，不触碰 Coze 或磁盘。"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import scenarios  # noqa: E402


def test_two_scenarios_registered():
    assert set(scenarios.SCENARIOS) >= {"finance", "housing"}
    assert scenarios.SCENARIOS["finance"]["wf_id_env"] == "COZE_WORKFLOW_ID"
    assert scenarios.SCENARIOS["housing"]["wf_id_env"] == "COZE_HOUSING_WORKFLOW_ID"
    assert scenarios.DEFAULT_SCENARIO == "finance"


def test_public_scenarios_expose_schema_without_env_name():
    pub = scenarios.public_scenarios()
    assert [s["key"] for s in pub] == ["finance", "housing", "daily_review"]
    assert pub[1]["params_schema"][0]["key"] == "budget"
    assert all("wf_id_env" not in s for s in pub)


def test_wf_id_and_configured_status(monkeypatch):
    monkeypatch.setenv("COZE_API_TOKEN", "pat_mock")
    monkeypatch.setenv("COZE_WORKFLOW_ID", "wf-fin")
    monkeypatch.delenv("COZE_HOUSING_WORKFLOW_ID", raising=False)
    assert scenarios.wf_id_for("finance") == "wf-fin"
    assert scenarios.wf_id_for("housing") == ""
    assert scenarios.is_configured("finance") is True
    assert scenarios.is_configured("housing") is False
    monkeypatch.setenv("COZE_HOUSING_WORKFLOW_ID", "wf-house")
    assert scenarios.is_configured("housing") is True


def test_placeholder_token_is_not_configured(monkeypatch):
    monkeypatch.setenv("COZE_API_TOKEN", "pat_xxx_placeholder")
    monkeypatch.setenv("COZE_WORKFLOW_ID", "wf-fin")
    assert scenarios.is_configured("finance") is False


def test_validate_params():
    good = {"budget": "500万", "district": "前滩", "purpose": "投资", "angle": "避坑"}
    assert scenarios.validate_params("housing", good) is None
    assert "预算" in scenarios.validate_params("housing", {})
    assert "写作目的" in scenarios.validate_params("housing", dict(good, purpose="投机"))
    assert scenarios.validate_params("finance", {}) is None
    assert scenarios.validate_params("unknown", {}) is not None
