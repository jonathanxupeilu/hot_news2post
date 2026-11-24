"""Golden 回归测试：唯一真源是 evals/golden.jsonl。

本文件只做参数化加载 + 调用 evals.evaluate.check_case 判定，不内联任何
Golden 数据或断言。新增/修改用例一律改 evals/golden.jsonl，再跑 pytest。
"""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from evals.evaluate import check_case, load_golden  # noqa: E402
from parser import parse_output  # noqa: E402

CASES = load_golden()
IDS = [c["id"] for c in CASES]


@pytest.mark.parametrize("case", CASES, ids=IDS)
def test_golden(case):
    result = parse_output(case["raw"])
    fails = check_case(case, result)
    assert not fails, f"{case['id']}: " + "; ".join(f"{layer}:{msg}" for layer, msg in fails)


def test_golden_source_is_single_truth():
    """守护：golden.jsonl 非空且每个 case 都有判定所需字段，防止误删真源。"""
    assert len(CASES) >= 39
    for c in CASES:
        assert {"id", "raw", "expect"} <= c.keys(), c.get("id")
        assert isinstance(c["expect"], dict)
