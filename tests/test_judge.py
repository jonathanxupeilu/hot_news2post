"""LLM judge 的 Mock 测试：不触发真实 API，只验证流水线与判定逻辑。"""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from evals import judge  # noqa: E402


def test_load_rubric_has_five_dimensions():
    text = judge.load_rubric()
    for dim in ("事实准确", "板块细节密度", "平台适配", "可读性与结构", "标题质量"):
        assert dim in text
    assert "PASS | WARN | FAIL" in text


def test_build_prompt_contains_rubric_article_and_platform():
    art = {"idx": 1, "platform": "wb_output", "content": "正文内容"}
    prompt = judge.build_prompt("RUBRIC", "housing", art)
    assert "RUBRIC" in prompt
    assert "正文内容" in prompt
    assert "==文章平台==\nwb_output" in prompt
    assert "不要跨平台套用" in prompt
    assert "wb_output」一致" in prompt
    assert '"scores"' in prompt
    assert "严格 JSON" in prompt


@pytest.mark.parametrize("payload", [
    {"scores": {"fact": 0, "detail": 3, "fit": 3, "read": 3, "title": 3}},
    {"scores": {"fact": 4, "detail": 6, "fit": 3, "read": 3, "title": 3}},
    {"scores": {"fact": "高", "detail": 3, "fit": 3, "read": 3, "title": 3}},
    {"scores": {"fact": 3}},
])
def test_validate_scores_rejects_bad_dimensions(payload):
    with pytest.raises(ValueError):
        judge.validate_scores(payload)


def test_validate_scores_recomputes_total():
    raw = {"scores": {d: 5 for d in judge.DIMENSIONS}, "total": 99}
    out = judge.validate_scores(raw)
    assert out["total"] == 25
    assert out["critical"] is False


def test_validate_scores_requires_evidence_on_low_score():
    raw = {"scores": {d: 2 for d in judge.DIMENSIONS}, "evidence": {}}
    with pytest.raises(ValueError, match="无原文证据"):
        judge.validate_scores(raw)


def test_validate_scores_fact_one_is_critical():
    raw = {"scores": {"fact": 1, "detail": 5, "fit": 5, "read": 5, "title": 5},
           "evidence": {"fact": "写的是浦东却全程讲闵行"}}
    out = judge.validate_scores(raw)
    assert out["critical"] is True


@pytest.mark.parametrize("scores, critical, verdict", [
    ({d: 5 for d in judge.DIMENSIONS}, False, "PASS"),
    ({d: 3 for d in judge.DIMENSIONS}, False, "WARN"),
    ({"fact": 5, "detail": 5, "fit": 5, "read": 2, "title": 5}, False, "WARN"),
    ({"fact": 1, "detail": 5, "fit": 5, "read": 5, "title": 5}, True, "FAIL"),
])
def test_aggregate_verdicts(scores, critical, verdict):
    arts = [{"total": sum(scores.values()), "scores": scores, "critical": critical}]
    assert judge.aggregate(arts)["verdict"] == verdict


def test_build_payload_for_qwen_omni():
    cfg = {"model": "qwen3.8-omni-flash", "api_key": "x", "base_url": "x"}
    p = judge.build_payload("prompt", cfg)
    assert p["modalities"] == ["text"]
    assert p["reasoning_effort"] == "none"
    assert "response_format" not in p
    assert p["temperature"] == 0


def test_build_payload_for_plain_model():
    cfg = {"model": "deepseek-chat", "api_key": "x", "base_url": "x"}
    p = judge.build_payload("prompt", cfg)
    assert p["response_format"] == {"type": "json_object"}
    assert "modalities" not in p


def test_extract_json_strips_fence():
    raw = '```json\n{"scores": {"fact": 4}}\n```'
    assert judge._extract_json(raw)["scores"]["fact"] == 4


def test_mock_one_is_deterministic():
    art = {"idx": 1, "content": "x" * 900}
    a = judge.mock_one(art)
    b = judge.mock_one(art)
    assert a == b
    assert a["total"] == sum(a["scores"].values())


def test_main_mock_does_not_pollute_reports(tmp_path, monkeypatch, capsys):
    run_dir = tmp_path / "data" / "runs" / "test-run"
    (run_dir / "articles").mkdir(parents=True)
    (run_dir / "meta.json").write_text(json.dumps({
        "scenario": "housing",
        "articles": [{"idx": 1, "platform": "gzh_output", "topic": "测试标题"}],
    }, ensure_ascii=False), encoding="utf-8")
    (run_dir / "articles" / "01.md").write_text("# 测试标题\n\n正文", encoding="utf-8")

    human = tmp_path / "human"
    monkeypatch.setattr(judge, "DATA_DIR", tmp_path / "data" / "runs")
    monkeypatch.setattr(judge, "HUMAN_DIR", human)
    monkeypatch.setattr(sys, "argv", ["judge.py", "--run-id", "test-run", "--mock"])

    judge.main()
    out = capsys.readouterr().out
    assert "DRY-RUN" not in out
    assert "判定=" in out
    assert "不写入" in out
    assert not human.exists()


def test_write_report_creates_json_and_md(tmp_path, monkeypatch):
    monkeypatch.setattr(judge, "HUMAN_DIR", tmp_path)
    result = {
        "run_id": "r1", "scenario": "housing", "judge": "m", "judged_at": "now",
        "articles": [{"idx": 1, "platform": "gzh_output", "topic": "T",
                      "scores": {d: 4 for d in judge.DIMENSIONS}, "total": 20,
                      "critical": False, "evidence": {}, "reason": "ok"}],
        "summary": {"avg": 20.0, "critical_count": 0, "verdict": "PASS"},
    }
    jp, mp = judge.write_report(result)
    assert json.loads(jp.read_text(encoding="utf-8"))["summary"]["verdict"] == "PASS"
    assert "| idx |" in mp.read_text(encoding="utf-8")


def test_main_dry_run_does_not_write(tmp_path, monkeypatch, capsys):
    run_dir = tmp_path / "data" / "runs" / "dry-run"
    (run_dir / "articles").mkdir(parents=True)
    (run_dir / "meta.json").write_text(json.dumps({"scenario": "housing"}), encoding="utf-8")
    (run_dir / "articles" / "01.md").write_text("正文", encoding="utf-8")

    human = tmp_path / "human"
    monkeypatch.setattr(judge, "DATA_DIR", tmp_path / "data" / "runs")
    monkeypatch.setattr(judge, "HUMAN_DIR", human)
    monkeypatch.setattr(sys, "argv", ["judge.py", "--run-id", "dry-run", "--dry-run"])

    judge.main()
    assert "DRY-RUN" in capsys.readouterr().out
    assert not human.exists()
