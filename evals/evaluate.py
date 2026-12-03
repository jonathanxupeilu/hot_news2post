"""evals 判定引擎：Golden 单一真源的一致性检查 + 分层通过率报告。

口径见 evals/README.md。从项目根目录运行：
    python evals/evaluate.py
"""
import json
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

GOLDEN_PATH = HERE / "golden.jsonl"
REPORTS_DIR = HERE / "reports"

LAYERS = ("L1", "L2", "L3")


def load_golden(path: Path = GOLDEN_PATH) -> list[dict]:
    """读取 Golden 单一真源；跳过空行与 # 注释行。"""
    cases = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            cases.append(json.loads(line))
    return cases


def check_case(case: dict, result: dict) -> list[tuple[str, str]]:
    """对一条 parse_output 结果执行全部断言，返回 (层级, 消息) 失败列表。

    层级：L1 结构正确性 / L2 标题正确性 / L3 规范化。
    L0（契约健康）是 run 级检查，不在此处，见 README。
    """
    exp = case["expect"]
    fails: list[tuple[str, str]] = []

    def add(layer: str, msg: str) -> None:
        fails.append((layer, msg))

    if "ok" in exp and result["ok"] != exp["ok"]:
        add("L1", f"ok 期望 {exp['ok']} 实际 {result['ok']}")
    if "error" in exp:
        want, got = exp["error"], result["error"]
        if want == "__truthy__" and not got:
            add("L1", "error 应为非空")
        elif want == "__none__" and got is not None:
            add("L1", f"error 应为 None 实际 {got!r}")
        elif want not in ("__truthy__", "__none__") and got != want:
            add("L1", f"error 期望 {want!r} 实际 {got!r}")
    if exp.get("raw_preserved") and result["raw"] != case["raw"]:
        add("L1", "raw 未原样保留")

    for key in ("skipped", "normalized"):
        if key in exp and result.get(key) != exp[key]:
            add("L3" if key == "normalized" else "L1",
                f"{key} 期望 {exp[key]} 实际 {result.get(key)}")
    if "articles_count" in exp and len(result["articles"]) != exp["articles_count"]:
        add("L1", f"articles 数期望 {exp['articles_count']} 实际 {len(result['articles'])}")
    if "platforms_count" in exp and len(result["platforms"]) != exp["platforms_count"]:
        add("L1", f"platforms 数期望 {exp['platforms_count']} 实际 {len(result['platforms'])}")
    if "idx_list" in exp:
        got_idx = [a["idx"] for a in result["articles"]]
        if got_idx != exp["idx_list"]:
            add("L1", f"idx 列表期望 {exp['idx_list']} 实际 {got_idx}")
    if "platform_keys" in exp:
        keys = [p["key"] for p in result["platforms"]]
        if keys != exp["platform_keys"]:
            add("L1", f"平台 key 期望 {exp['platform_keys']} 实际 {keys}")
    if "assets" in exp:
        got = [{"key": a["key"], "platform": a["platform"], "urls": a["urls"]}
               for a in result.get("assets", [])]
        if got != exp["assets"]:
            add("L1", f"assets 期望 {exp['assets']!r} 实际 {got!r}")
    if "article_prompts" in exp:
        got = [a.get("prompt") for a in result["articles"]]
        if got != exp["article_prompts"]:
            add("L1", f"article prompts 期望 {exp['article_prompts']!r} 实际 {got!r}")

    for pe in exp.get("platforms", []):
        i = pe["index"]
        if i >= len(result["platforms"]):
            add("L1", f"platforms[{i}] 不存在")
            continue
        p = result["platforms"][i]
        for k in ("key", "name", "count", "skipped"):
            if k in pe and p.get(k) != pe[k]:
                add("L1", f"platforms[{i}].{k} 期望 {pe[k]!r} 实际 {p.get(k)!r}")

    for i, want in enumerate(exp.get("topics", [])):
        if i >= len(result["articles"]):
            add("L2", f"articles[{i}] 不存在（topic 断言）")
            continue
        got = result["articles"][i]["topic"]
        if got != want:
            add("L2", f"topic[{i}] 期望 {want!r} 实际 {got!r}")
    for i, bads in enumerate(exp.get("topic_not_contains", [])):
        if i >= len(result["articles"]):
            continue
        got = result["articles"][i]["topic"]
        for b in bads:
            if b in got:
                add("L2", f"topic[{i}] 不应含 {b!r}")
    for i in exp.get("topic_nonempty", []):
        if i < len(result["articles"]) and not result["articles"][i]["topic"]:
            add("L2", f"topic[{i}] 不应为空")

    for dc in exp.get("draft_checks", []):
        i, op, want = dc["idx"], dc["op"], dc["value"]
        if i >= len(result["articles"]):
            add("L1", f"articles[{i}] 不存在（draft 断言）")
            continue
        draft = result["articles"][i]["draft"]
        if op == "eq" and draft != want:
            add("L1", f"draft[{i}] 应等于 {want!r}")
        elif op == "contains" and want not in draft:
            add("L1", f"draft[{i}] 应含 {want!r}")
        elif op == "startswith" and not draft.startswith(want):
            add("L1", f"draft[{i}] 应以 {want!r} 开头")
        elif op == "order":
            a, b = want.split("|", 1)
            if a not in draft or b not in draft or draft.index(a) >= draft.index(b):
                add("L1", f"draft[{i}] 顺序应 {a!r} 在 {b!r} 之前")

    for idx_str, fields in exp.get("platform_fields", {}).items():
        i = int(idx_str)
        art = next((a for a in result["articles"] if a["idx"] == i), None)
        if art is None:
            add("L1", f"idx={i} 文章不存在（platform 字段断言）")
            continue
        for k, want in fields.items():
            if art.get(k) != want:
                add("L1", f"idx={i}.{k} 期望 {want!r} 实际 {art.get(k)!r}")
    return fails


def run_eval(path: Path = GOLDEN_PATH, write_report: bool = True) -> dict:
    """跑全量 Golden，返回报告 dict；可选写入 reports/<时间戳>.json。"""
    from parser import parse_output

    cases = load_golden(path)
    layer_total = Counter()
    layer_pass = Counter()
    form_total = Counter()
    form_pass = Counter()
    plat_total = Counter()
    plat_pass = Counter()
    details = []

    for case in cases:
        result = parse_output(case["raw"])
        fails = check_case(case, result)
        passed = not fails
        details.append({
            "id": case["id"],
            "form": case.get("form") or "unknown",
            "source_run": case.get("source_run"),
            "platform": case.get("platform") or "multi/legacy",
            "pass": passed,
            "failures": [f"{layer}:{msg}" for layer, msg in fails],
        })
        for layer in LAYERS:
            layer_total[layer] += 1
            if not any(l == layer for l, _ in fails):
                layer_pass[layer] += 1
        form = case.get("form") or "unknown"
        form_total[form] += 1
        if passed:
            form_pass[form] += 1
        plat = case.get("platform") or "multi/legacy"
        plat_total[plat] += 1
        if passed:
            plat_pass[plat] += 1

    def rates(total: Counter, passed: Counter) -> dict:
        return {k: {"total": total[k], "passed": passed[k],
                    "rate": round(passed[k] / total[k], 4)} for k in sorted(total)}

    report = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "total": len(cases),
        "passed": sum(d["pass"] for d in details),
        "layers": rates(layer_total, layer_pass),
        "by_form": rates(form_total, form_pass),
        "by_platform": rates(plat_total, plat_pass),
        "details": details,
    }
    if write_report:
        REPORTS_DIR.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        (REPORTS_DIR / f"eval-{stamp}.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def print_summary(report: dict) -> None:
    print(f"Golden: {report['passed']}/{report['total']} passed")
    print("分层通过率：")
    for layer, v in report["layers"].items():
        print(f"  {layer}: {v['passed']}/{v['total']} ({v['rate']:.1%})")
    print("按形态：")
    for form, v in report["by_form"].items():
        print(f"  {form}: {v['passed']}/{v['total']} ({v['rate']:.1%})")
    print("按平台：")
    for plat, v in report["by_platform"].items():
        print(f"  {plat}: {v['passed']}/{v['total']} ({v['rate']:.1%})")
    bad = [d for d in report["details"] if not d["pass"]]
    if bad:
        print("失败用例：")
        for d in bad:
            print(f"  {d['id']}: {'; '.join(d['failures'])}")


if __name__ == "__main__":
    print_summary(run_eval())
