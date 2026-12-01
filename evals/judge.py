"""LLM as a judge：按 rubric.md 给一次 run 的每篇文章打分。

从项目根目录运行：
    python evals/judge.py --run-id 20261201-120200 --dry-run
    python evals/judge.py --run-id 20261201-120200 --mock
    python evals/judge.py --run-id 20261201-120200

配置走 .env：JUDGE_API_KEY / JUDGE_BASE_URL / JUDGE_MODEL（OpenAI 兼容接口）。
第一轮测试用 --mock，不触发真实 API。结果写入 evals/human/<run_id>.json 与 .md。
不进 pytest、不阻断提交——这是人评轨道的初筛，不是硬门禁。
"""
import argparse
import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path

import httpx
from dotenv import load_dotenv

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

load_dotenv(ROOT / ".env")

RUBRIC_PATH = HERE / "rubric.md"
HUMAN_DIR = HERE / "human"
DATA_DIR = ROOT / "data" / "runs"
DIMENSIONS = ("fact", "detail", "fit", "read", "title")


def load_rubric() -> str:
    return RUBRIC_PATH.read_text(encoding="utf-8")


def load_run(run_id: str) -> dict:
    base = DATA_DIR / run_id
    meta_path = base / "meta.json"
    if not meta_path.exists():
        raise FileNotFoundError(f"run 不存在: {base}")
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    arts_dir = base / "articles"
    articles = []
    if arts_dir.exists():
        for p in sorted(arts_dir.glob("*.md"), key=lambda x: int(x.stem)):
            if not p.stem.isdigit():
                continue
            articles.append({
                "idx": int(p.stem),
                "content": p.read_text(encoding="utf-8"),
            })
    if not articles:
        raise ValueError(f"run {run_id} 没有落盘文章")
    return {"meta": meta, "articles": articles}


def build_prompt(rubric: str, scenario: str, article: dict) -> str:
    platform = article.get("platform") or "未知平台"
    return (
        "你是文章质量评审员。只评下面这一篇文章，按评分标准逐维打分。\n\n"
        "第一步：读下面的「文章平台」字段，确认本文属于哪个平台。"
        "所有维度（尤其 fit）按该平台的标准判断，不要从正文风格反推平台，"
        "更不要跨平台套用另一个平台的正面锚点。\n\n"
        "==评分标准==\n" + rubric + "\n\n"
        f"==场景==\n{scenario}\n"
        f"==文章平台==\n{platform}\n"
        f"==文章 idx==\n{article['idx']}\n"
        "==文章正文==\n" + article["content"] + "\n\n"
        "输出严格 JSON（不要代码块、不要解释文字），结构：\n"
        '{"scores":{"fact":1-5,"detail":1-5,"fit":1-5,"read":1-5,"title":1-5},'
        '"critical":true|false,"evidence":{"fact":"原文片段","detail":"原文片段",'
        '"fit":"原文片段"},"reason":"一句话总评"}\n'
        "每个扣分维度都必须引用原文片段；没有证据不要扣分。"
        f"reason 里提到的平台必须与「{platform}」一致。"
    )


def _extract_json(text: str) -> dict:
    """剥 markdown 围栏，截取首个 JSON 对象。"""
    s = text.strip()
    s = re.sub(r"^```(?:json)?\s*|\s*```$", "", s, flags=re.I)
    start, end = s.find("{"), s.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("LLM 输出中没有 JSON 对象")
    return json.loads(s[start:end + 1])


def validate_scores(raw: dict) -> dict:
    """校验并归一化一篇的评分；total 一律重算，不信 LLM 的算术。"""
    scores = raw.get("scores") or {}
    out = {}
    for dim in DIMENSIONS:
        v = scores.get(dim)
        if isinstance(v, str) and v.isdigit():
            v = int(v)
        if not isinstance(v, int) or not 1 <= v <= 5:
            raise ValueError(f"维度 {dim} 分数非法: {v!r}")
        out[dim] = v
    evidence = raw.get("evidence") or {}
    if not isinstance(evidence, dict):
        raise ValueError("evidence 必须是对象")
    for dim in ("fact", "detail"):
        if out[dim] <= 3 and not str(evidence.get(dim) or "").strip():
            raise ValueError(f"维度 {dim} 扣分但无原文证据")
    critical = bool(raw.get("critical")) or out["fact"] == 1
    return {
        "scores": out,
        "total": sum(out.values()),
        "critical": critical,
        "evidence": {k: str(v) for k, v in evidence.items() if v},
        "reason": str(raw.get("reason") or "")[:300],
    }


def build_payload(prompt: str, cfg: dict) -> dict:
    """按模型族组装请求体。

    Qwen-Omni 系列默认多模态且可能带思考输出，需要显式限定文本输出、关闭思考；
    不要对未验证支持的模型硬塞 response_format，靠 prompt + _extract_json 兜底。
    """
    model = cfg["model"]
    payload = {
        "model": model,
        "temperature": 0,
        "messages": [{"role": "user", "content": prompt}],
    }
    if "omni" in model.lower():
        payload["modalities"] = ["text"]
        payload["reasoning_effort"] = "none"
    else:
        payload["response_format"] = {"type": "json_object"}
    return payload


def judge_one(article: dict, scenario: str, rubric: str, cfg: dict) -> dict:
    """真实调用：httpx 打 OpenAI 兼容 chat completions，失败重试一次。"""
    prompt = build_prompt(rubric, scenario, article)
    url = cfg["base_url"].rstrip("/") + "/chat/completions"
    headers = {"Authorization": f"Bearer {cfg['api_key']}",
               "Content-Type": "application/json"}
    payload = build_payload(prompt, cfg)
    last = None
    for attempt in range(2):
        try:
            with httpx.Client(timeout=httpx.Timeout(120.0)) as client:
                resp = client.post(url, headers=headers, json=payload)
                resp.raise_for_status()
                data = resp.json()
            message = data["choices"][0]["message"]
            content = message.get("content")
            if isinstance(content, list):
                content = "".join(
                    c.get("text", "") for c in content
                    if isinstance(c, dict) and c.get("type") == "text")
            if not content:
                raise ValueError("LLM 返回 content 为空（可能思考未产出答案）")
            return validate_scores(_extract_json(content))
        except Exception as e:  # noqa: BLE001 - 重试后原样抛出
            last = e
            payload["messages"].append(
                {"role": "user", "content": f"上次输出不合规：{e}。请重新输出严格 JSON。"})
    raise RuntimeError(f"LLM 评审失败（重试 1 次后）: {last}")


def mock_one(article: dict) -> dict:
    """Mock 评审：固定分档，仅验证流水线，不模拟真实质量判断。"""
    n = len(article["content"])
    base = 4 if n > 800 else 3
    scores = {d: base for d in DIMENSIONS}
    if article["idx"] % 2 == 0:
        scores["read"] = base - 1
    return {
        "scores": scores,
        "total": sum(scores.values()),
        "critical": False,
        "evidence": {"fact": "mock 证据：原文片段", "detail": "mock 证据：原文片段"},
        "reason": "mock 评审结果，仅用于流水线验证",
    }


def aggregate(articles: list[dict]) -> dict:
    if not articles:
        raise ValueError("没有可聚合的评分")
    avg = round(sum(a["total"] for a in articles) / len(articles), 2)
    critical_count = sum(1 for a in articles if a["critical"])
    all_ge3 = all(v >= 3 for a in articles for v in a["scores"].values())
    if critical_count:
        verdict = "FAIL"
    elif avg >= 20 and all_ge3:
        verdict = "PASS"
    else:
        verdict = "WARN"
    return {"avg": avg, "critical_count": critical_count, "verdict": verdict}


def render_md(result: dict) -> str:
    lines = [
        f"# 人工评审初筛 · {result['run_id']}",
        "",
        f"- 场景：{result['scenario']}",
        f"- 评审方：{result['judge']}",
        f"- 生成：{result['judged_at']}",
        f"- 判定：{result['summary']['verdict']}（均分 {result['summary']['avg']}，"
        f"一票否决 {result['summary']['critical_count']} 篇）",
        "",
        "| idx | 平台 | fact | detail | fit | read | title | 总分 | 否决 | 总评 |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for a in result["articles"]:
        s = a["scores"]
        lines.append(
            f"| {a['idx']} | {a['platform']} | {s['fact']} | {s['detail']} | {s['fit']} | "
            f"{s['read']} | {s['title']} | {a['total']} | "
            f"{'是' if a['critical'] else '否'} | {a['reason'][:40]} |")
    lines += ["", "> LLM 初筛结果，需人工抽检校准后作为趋势依据。", ""]
    return "\n".join(lines)


def write_report(result: dict) -> tuple[Path, Path]:
    HUMAN_DIR.mkdir(parents=True, exist_ok=True)
    rid = result["run_id"]
    jp = HUMAN_DIR / f"{rid}.json"
    mp = HUMAN_DIR / f"{rid}.md"
    jp.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    mp.write_text(render_md(result), encoding="utf-8")
    return jp, mp


def resolve_cfg() -> dict:
    cfg = {
        "api_key": os.getenv("JUDGE_API_KEY", "").strip(),
        "base_url": os.getenv("JUDGE_BASE_URL", "").strip(),
        "model": os.getenv("JUDGE_MODEL", "").strip(),
    }
    missing = [k for k, v in cfg.items() if not v]
    if missing:
        raise RuntimeError(
            "缺少评审模型配置：" + ", ".join(missing) +
            "。在 .env 填 JUDGE_API_KEY / JUDGE_BASE_URL / JUDGE_MODEL（见 .env.example）")
    return cfg


def main() -> None:
    ap = argparse.ArgumentParser(description="按 rubric 给一次 run 的文章打分")
    ap.add_argument("--run-id", required=True, help="data/runs 下的 run_id")
    ap.add_argument("--mock", action="store_true", help="用 Mock 响应，不调 API")
    ap.add_argument("--dry-run", action="store_true", help="只打印影响范围，不调 API 不写文件")
    args = ap.parse_args()

    run = load_run(args.run_id)
    rubric = load_rubric()
    scenario = (run["meta"].get("scenario") or "unknown")
    n = len(run["articles"])
    cfg = None if (args.mock or args.dry_run) else resolve_cfg()
    env_model = os.getenv("JUDGE_MODEL", "").strip()
    judge_name = "mock" if args.mock else (cfg["model"] if cfg else (env_model or "(未配置)"))

    print(f"run_id: {args.run_id} | 场景: {scenario} | 文章数: {n}")
    print(f"评审方: {judge_name} | 输出: {HUMAN_DIR / (args.run_id + '.json')}")
    if args.dry_run:
        est = 1 if args.mock else n * 8
        print(f"DRY-RUN: 不调用 API、不写文件。预计耗时 ~{est}s。")
        print(f"风险: {'无外部调用' if args.mock else '消耗 LLM 额度；打分为主观初筛，需人工抽检'}")
        return
    if not args.mock:
        print(f"调用 LLM: {cfg['base_url']} | model={cfg['model']}")

    t0 = time.time()
    scored = []
    for art in run["articles"]:
        meta_art = next((a for a in run["meta"].get("articles", [])
                         if a.get("idx") == art["idx"]), None)
        platform = meta_art.get("platform", "?") if meta_art else "?"
        topic = meta_art.get("topic") or "" if meta_art else ""
        judge_input = {**art, "platform": platform, "topic": topic}
        r = mock_one(judge_input) if args.mock else judge_one(judge_input, scenario, rubric, cfg)
        scored.append({"idx": art["idx"], "platform": platform, "topic": topic, **r})
        print(f"  idx={art['idx']} {platform}: total={r['total']} critical={r['critical']}")

    result = {
        "run_id": args.run_id,
        "scenario": scenario,
        "judge": judge_name,
        "judged_at": datetime.now().isoformat(timespec="seconds"),
        "rubric_version": "1.0",
        "articles": scored,
        "summary": aggregate(scored),
    }
    print(f"完成 {round(time.time() - t0, 1)}s | 判定={result['summary']['verdict']} "
          f"均分={result['summary']['avg']}")
    if args.mock:
        print("MOCK 结果仅打印，不写入 evals/human/（避免污染正式记录）")
        print(json.dumps(result["summary"], ensure_ascii=False))
        return
    jp, mp = write_report(result)
    print(f"写入: {jp}\n      {mp}")


if __name__ == "__main__":
    main()
