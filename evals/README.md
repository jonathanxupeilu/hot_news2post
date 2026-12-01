# evals — 解析层评测（判定标准单一真源）

> 评测对象只有 `parser.py`（第一道质量门禁），不含内容质量——后者归 Coze 工作流侧，见 `design.md`。
> 唯一真源是 `golden.jsonl`；`tests/test_parser.py` 参数化加载它，不再内联任何 Golden 数据。

## 分层判定标准

| 层级 | 指标 | 判定口径 | 失败等级 |
|---|---|---|---|
| **L0 契约健康** | 端点/事件/结构 | `stream_run` 在 1800s 内返回；`PING`/`Message(End)`/`Done` 齐全且 `End.content` 是合法 JSON；raw 顶层 key 全为 `*_output` 且值为 list | **FAIL**（阻断） |
| **L1 结构正确性** | ok / error / 计数 / 拒答 | `ok`、`error`、`articles_count`、`platforms_count`、`idx_list`、`platform_keys`、各 `platform` 字段；**拒答漏过滤=0 且误过滤=0** | **FAIL**（阻断） |
| **L2 标题正确性** | 分平台/分形态通过率 | 每条 `topic == expect.topics[i]`；按平台与 `form` 形态标签分组统计 | <100% → **WARN** |
| **L3 规范化** | `normalized` 计数 | 当前 workflow 应为 0；>0 说明 Coze 侧输出模板退化，兜底生效 | >0 → **WARN** |

**发布判定**：L0+L1 全过且 L2=100% 为 PASS；L0+L1 全过但 L2<100% 或 L3>0 为 WARN；L0/L1 任一不过为 FAIL。
硬门禁（L0/L1）与软指标（L2/L3）分开，用于区分「解析彻底失败」与「出现新标题形态待补 Golden」。

L0 是 run 级检查（依赖事件流），在真实链路联调时人工/脚本核对；L1–L3 由 `evaluate.py` 逐 case 自动判定。

## 目录结构

```
evals/
├── README.md            # 本文件：判定标准单一真源
├── golden.jsonl         # Golden 集（唯一真源）：一行一个 case
├── evaluate.py          # 判定引擎：check_case / run_eval / print_summary
├── extract.py           # 从真实 run 抽取候选 → candidates/
├── candidates/          # 机器抽取的候选 case（_review=pending，人工确认前不入库）
├── reports/             # 每次评测的 JSON 报告（git 跟踪，用于基线对比）
└── _build_golden.py     # 一次性迁移脚本（39 例从旧 test_parser.py 迁入，记录来源）
```

## golden.jsonl 单条 schema

```json
{
  "id": "用例唯一标识",
  "source_run": "来源 run_id 或 synthetic / legacy",
  "created_at": "YYYY-MM-DD",
  "platform": "X_output 等；多平台/旧协议省略或为 null",
  "form": "形态标签（见下）",
  "note": "守护意图（这条在防什么回归）",
  "raw": "喂给 parse_output 的原始 JSON 字符串",
  "expect": {
    "ok": true,
    "error": null | "__none__" | "__truthy__" | "精确字符串",
    "raw_preserved": true,
    "articles_count": 2,
    "platforms_count": 3,
    "platform_keys": ["X_output", "..."],
    "idx_list": [1, 2, 3, 4],
    "skipped": 0,
    "normalized": 0,
    "topics": ["标题1", "标题2"],
    "topic_not_contains": [[ "不该出现的词" ]],
    "topic_nonempty": [0],
    "draft_checks": [{"idx": 0, "op": "contains|eq|startswith|order", "value": "..."}],
    "platforms": [{"index": 0, "count": 1, "name": "...", "skipped": 0}],
    "platform_fields": {"1": {"platform": "X_output", "platform_name": "X（推特）"}}
  }
}
```

`expect` 字段全部可选，只写该 case 需要断言的项。`op=order` 的 value 用 `"A|B"` 表示 draft 中 A 必须出现在 B 之前。

**`form` 形态标签**（用于 L2 分组定位退化）：`legacy_array_str` / `legacy_array_obj` / `wrapped_data` / `markdown_fence` / `no_title` / `h3_title` / `invalid_json` / `empty` / `book_title_recommend` / `book_title_nextline` / `book_title_same_line` / `rejection_mixed` / `rejection_all` / `rejection_ask_draft` / `structure_title_first` / `structure_normal` / `reference_in_draft` / `multi_platform` / `unknown_platform` / `title_bracket_label` / `title_booktitle_nextline` / `title_bold_label` / `title_recommended_style` / `title_style_colon` / `title_hook_firstline` / `title_after_separator` / `title_english_label` / `title_struct_colon` / `title_wb_hashtag` / `title_wb_bracket` / `prompt_element` / `other`。新增形态直接写新标签即可。

## 运行

```bash
# 全量评测（写 reports/eval-<时间戳>.json）
python evals/evaluate.py

# 回归测试（参数化读 golden.jsonl，与 evaluate 共用 check_case 判定）
pytest                        # 39 Golden + 1 真源守护
pytest tests/test_parser.py::test_golden

# 从真实 run 抽取候选（半自动回流第 1 步）
python evals/extract.py 20261120-100546
```

## Golden 回流流程（半自动，防自我印证）

1. `python evals/extract.py <run_id>` → 读 `data/runs/<id>/raw.txt`，按平台拆元素，机器提议 `topic` / `form` / `expect_proposal`，写入 `candidates/<run_id>.jsonl`（带 `_review=pending`）。
2. **人工核对**：修正意图提取错误的 `proposed_topic`（机器用当前 parser 提取，可能把序号算进标题），确认 `form` 标签与 `expect`。
3. 去掉 `_review` 字段、改名为正式 `id`/`expect`，追加到 `golden.jsonl`，补 `note` 说明防什么回归。
4. 跑 `pytest` 与 `python evals/evaluate.py`，确认新 Golden 全绿、报告与上次基线对比无回归。

机器**不自动入 golden.jsonl**：当次解析结果不能直接当真值，否则契约漂移会被「自我印证」掩盖。

## 人评轨道（LLM as a judge）

机器判定只管「解析对不对」，内容质量「写得好不好」是另一条轨道，不进 pytest、不阻断提交。

- `rubric.md`：5 维度 × 1–5 分锚点（事实准确 / 板块细节 / 平台适配 / 可读性 / 标题），含一票否决规则与输出 schema。人与 LLM 共用同一份。
- `judge.py`：按 rubric 给一次 run 的每篇文章打分，输出 `human/<run_id>.json`（机器可读）与 `.md`（人读表格）。

```bash
python evals/judge.py --run-id 20261201-120200 --dry-run   # 只看影响范围，不调 API 不写文件
python evals/judge.py --run-id 20261201-120200 --mock      # Mock 响应，验证流水线
python evals/judge.py --run-id 20261201-120200             # 真实 LLM（需 .env 配 JUDGE_*）
```

配置见 `.env.example` 的 `JUDGE_API_KEY` / `JUDGE_BASE_URL` / `JUDGE_MODEL`（OpenAI 兼容接口）。当前选定：**阿里云百炼 `qwen3.8-omni-flash`**，北京地域 `https://dashscope.aliyuncs.com/compatible-mode/v1`。Omni 系列会在请求体自动加 `modalities=["text"]` 与 `reasoning_effort="none"`（关思考、只要文本答案），且不硬塞 `response_format`，靠 prompt 与 JSON 解析兜底。

判定口径：任一 `critical`（事实 1 分或地区错配）→ FAIL；均分 ≥20 且无维度 <3 → PASS；其余 WARN。总分一律重算，不信 LLM 算术；低分必须给原文证据。**LLM 结果是初筛，人工抽检校准后才作为趋势依据。**
