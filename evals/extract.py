"""从真实 run 抽取候选 Golden（半自动回流的第 1 步）。

用法（项目根目录）：
    python evals/extract.py <run_id> [<run_id> ...]

流程：
  1. 读 data/runs/<run_id>/raw.txt，按平台拆元素
  2. 机器提议：用 parser 当前逻辑提取 topic、猜测 form 标签、生成 expect 草稿
  3. 写入 evals/candidates/<run_id>.jsonl（含 review 标记，默认 pending）
  4. 人工核对/修正 topic 与 expect → 去掉 review 字段 → 追加到 golden.jsonl

不自动入 golden.jsonl，避免把当次解析结果当真值污染基线（自我印证陷阱）。
"""
import json
import re
import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from parser import parse_output  # noqa: E402

DATA_DIR = Path(__file__).resolve().parent.parent / "data" / "runs"
CAND_DIR = HERE / "candidates"


def guess_form(draft: str, platform: str) -> str:
    """基于文本特征的形态标签猜测，仅作人工审查的提示，不参与判定。"""
    lines = [l.strip() for l in draft.splitlines() if l.strip()]
    head = "\n".join(lines[:8])
    if "文生图提示词" in head or "提示词" in platform:
        return "prompt_element"
    if "请你提供" in head or "请您提供" in head or "为你改写" in head or "无法为你创作" in head:
        return "rejection"
    if re.search(r"《[^》]{2,80}》", head):
        return "title_booktitle"
    if re.search(r"`[^`]{6,120}`", head):
        return "title_backtick"
    if re.match(r"^#[^#]+#", head):
        return "title_wb_hashtag"
    if re.search(r"【标题|【改写|【Title", head):
        return "title_bracket_label"
    if re.search(r"^\*{0,2}标题", head, re.M) or re.search(r"Title\s*[(（]", head):
        return "title_label"
    if head.startswith("---"):
        return "title_after_separator"
    return "other"


def extract_one(run_id: str) -> Path | None:
    base = DATA_DIR / run_id
    raw_file = base / "raw.txt"
    if not raw_file.exists():
        print(f"SKIP {run_id}: 无 raw.txt")
        return None
    raw = raw_file.read_text(encoding="utf-8")
    parsed = parse_output(raw)
    if not parsed["ok"]:
        print(f"SKIP {run_id}: 解析失败 {parsed['error']}")
        return None

    out = CAND_DIR / f"{run_id}.jsonl"
    lines = []
    for art in parsed["articles"]:
        draft = art["draft"]
        case = {
            "_review": "pending",
            "id": f"{run_id}-{art['idx']:02d}",
            "source_run": run_id,
            "created_at": datetime.now().strftime("%Y-%m-%d"),
            "platform": art["platform"],
            "form": guess_form(draft, art["platform"]),
            "note": "机器抽取候选，待人工核对 topic/expect 后追加到 golden.jsonl",
            # 结构上取单平台单元素，便于逐条验收；raw 保留原文供复现
            "raw": json.dumps({art["platform"]: [draft]}, ensure_ascii=False),
            "full_run_raw": raw[:2000],
            "proposed_topic": art["topic"],
            "draft_excerpt": draft[:300],
            "expect_proposal": {
                "ok": True,
                "articles_count": 1,
                "skipped": 0,
                "topics": [art["topic"]],
            },
        }
        lines.append(json.dumps(case, ensure_ascii=False))

    # 拒答元素（parse 时已过滤）也抽成候选，供补拒答 Golden
    try:
        data = json.loads(raw)
        if isinstance(data, dict):
            for plat, arr in data.items():
                if not isinstance(arr, list):
                    continue
                from parser import _is_rejection
                for j, item in enumerate(arr):
                    if _is_rejection(item):
                        case = {
                            "_review": "pending",
                            "id": f"{run_id}-{plat}-reject-{j + 1}",
                            "source_run": run_id,
                            "created_at": datetime.now().strftime("%Y-%m-%d"),
                            "platform": plat,
                            "form": "rejection",
                            "note": "机器识别的拒答候选，确认后补 skipped Golden",
                            "raw": json.dumps({plat: [item]}, ensure_ascii=False),
                            "proposed_topic": None,
                            "draft_excerpt": str(item)[:300],
                            "expect_proposal": {
                                "ok": True, "articles_count": 0,
                                "skipped": 1,
                                "platforms": [{"index": 0, "count": 0, "skipped": 1}],
                            },
                        }
                        lines.append(json.dumps(case, ensure_ascii=False))
    except json.JSONDecodeError:
        pass

    CAND_DIR.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"WROTE {len(lines)} candidates to {out}")
    return out


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("用法: python evals/extract.py <run_id> [<run_id> ...]")
        print("可用 run_id 见 data/runs/ 目录")
        sys.exit(1)
    for rid in sys.argv[1:]:
        extract_one(rid)
