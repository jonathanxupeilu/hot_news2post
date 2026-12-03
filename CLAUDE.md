# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## 项目是什么

财经自媒体文章工作台：本地 FastAPI 单页 Web 应用，单人日更。三个场景：`finance`（财经热点）与 `housing`（上海买房）触发 Coze 工作流出初稿；`daily_review`（每日实盘盘点）走本地取数 + 百炼 LLM 生成。MVP 范围外明确不做：自动发布、定时任务、多账号、多工作流切换。

`CODEBUDDY.md` 是更详尽的姊妹文档（含每条解析规则的踩坑史）；`design.md` 是设计决策记录；`badcase.md` 是历史坏案例。改核心逻辑前先查它们，避免重新踩坑。

## 常用命令

虚拟环境在 `.venv`（Windows 解释器 `.venv/Scripts/python.exe`），以下命令均在项目根目录执行（测试靠 import 根模块，不能在子目录跑）。

```bash
pip install -r requirements.txt

# 本地开发（不要本地用 app.py，它绑定 7860 并强改 DATA_DIR）
.venv/Scripts/python.exe -m uvicorn main:app --reload --host 0.0.0.0 --port 8000
# 云端/创空间入口
.venv/Scripts/python.exe app.py

# 全部测试 / 单个 Golden 用例（参数化 id = golden.jsonl 里的 case.id）
.venv/Scripts/python.exe -m pytest
.venv/Scripts/python.exe -m pytest tests/test_parser.py::test_golden[array_of_strings]

# 解析层评测（全量 Golden，报告写 evals/reports/）
python evals/evaluate.py

# 从真实 run 抽取候选 Golden（半自动回流，写入 evals/candidates/，人工确认后才入 golden.jsonl）
python evals/extract.py 20261120-100546

# LLM as a judge 人评轨道（非硬门禁，不进 pytest）
python evals/judge.py --run-id <run_id> --dry-run   # 预览
python evals/judge.py --run-id <run_id> --mock      # 不触发真实 API
python evals/judge.py --run-id <run_id>             # 真实打分，结果写 evals/human/

# daily_review：手工行情草稿 → 规范快照落盘 data/snapshots/
python make_snapshot.py draft.json    # 或 cat draft.json | python make_snapshot.py -
# 持仓快照：腾讯文档导出 cells → data/holdings.json（gitignore）
python export_holdings.py .tmp_xpl_cells.json
```

## 架构要点

### 1. 扁平模块布局 —— 最重要约束

所有 Python 模块都在项目根目录（`main.py`、`coze_client.py`、`parser.py`、`scenarios.py`、`store.py`、`market_data.py`、`market_report.py`、`image_gen.py`、`image_search.py`、`holdings.py`、`export_holdings.py`、`make_snapshot.py`、`app.py`），import 用顶层模块名（`from parser import ...`）。**不要建子目录包**：ModelScope 创空间的网页上传器会把文件夹拍平，`design.md` 里的 `app/` 包结构是过时设计稿。

### 2. 场景注册表 `scenarios.py`

前端选项卡与后端执行链选择的唯一真源。每个场景的 `runner` 决定走 `main._execute`（coze 流式）还是 `main._execute_local`（本地取数 + LLM）。`params_schema` 同时驱动前端动态表单与后端校验，且**必须与 Coze 工作流「开始」节点变量名逐字一致**（曾因 `district` 未接进写手节点、`extra` 工作流侧不存在而踩坑）。

新增场景改动面：`scenarios.py` + `.env.example` + `Dockerfile`/`deploy_pkg`；前端自动读 `/api/config` 渲染，无需硬编码。**硬约束：所有场景共用 `*_output` 平台分组输出协议**，下游 parser/store/前端零改动——新场景改输出形态要给 `parse_output` 加分支并补 Golden，尽量避免。

### 3. 核心数据流（coze 场景）

```
POST /api/runs {scenario, parameters}
  → create_run 校验参数/token/wf_id → store.create_run() 生成 run_id → 起 daemon 线程，立即返回 {run_id}
  → _execute：遍历 coze_client.run_workflow_stream() 的事件
      每个事件 push() 到内存 _runs[run_id]（实时轮询用）+ store.append_event()（events.jsonl 原样透传）
      "done" 事件取非空 output 为 final_raw（末尾 Done 信号只带 debug_url，不能覆盖输出）
      parse_output(final_raw) → store.save_articles() → 状态 done/error
前端轮询 GET /api/runs/{id}/events?offset=N 增量取事件。
```

- 内存 `_runs` 只服务当前进程；磁盘才是持久化真源。进程重启后 `/events` 接口不回历史事件。
- **必须用流式端点 `/v1/workflow/stream_run`**（SSE，`timeout_s=1800`）：旧同步端点在大输出下被网关 10 分钟硬限 504。SSE 形态：`PING` 保活帧 → `Message`（`node_type=End` 的 content 才是完整输出）→ `Done`（仅 debug_url）。
- `_execute_local`（daily_review）产出同一形态的 `*_output` 字符串后走相同的 parse/store 路径。

### 4. 解析层 `parser.py` + 评测 `evals/`（第一道质量门禁）

`parse_output(raw)` 处理「按平台分组的对象」协议：`{"X_output":[...], "gzh_output":[...]}`，平台数量不固定（随选题/拒答可少），未知 `*_output` key 照常解析。已知形态都要吃下：裸数组 / `{"output":[...]}` / markdown 代码围栏 / 平台值被 JSON 字符串包裹（`_coerce_platform_values` 最多解 3 层，优先级：同名 key → content/output/data/articles/list → 单键对象）。拒答元素过滤不入库、记入 `skipped`；解析失败不丢内容（`ok=False`，raw.txt 仍落盘）。

2026-12-03 输出协议同日两次变更（`_parse_multi` 分流，非 `*_output` 的键都不得当平台）：
- `*_url`（Array<String>，工作流出图版，已废弃但兼容历史 run）：收进 `parsed["assets"]` → `meta.assets` 仅留数据。**前端不再自动展示任何配图**（BOSS 2026-12-03 定：图片只能手动按钮生成后出现）。
- `prompt_*`（Array<String>，现行版）：工作流不再出图，改出每篇文生图提示词。**微博不需要生图**（工作流已只发 `prompt_gzh`/`prompt_xhs`；`prompt_wb` 是配置事故物，历史 run 里挂的是改写指令脏数据）。与该平台**过滤后篇数**一致才按位次挂到文章 `prompt` 字段（不齐=拒答错位，整平台不挂，宁缺勿错配）；生图在工作台编辑器「生成图片」按钮触发（见 5.1），**图片面板只在 `img.onload` 后显示**，杜绝坏图占位框。

**Golden 唯一真源是 `evals/golden.jsonl`**（一行一例：id/source_run/form/note/raw/expect）。改解析规则或新增形态 → 只在 golden.jsonl 加样例；`tests/test_parser.py` 只做参数化加载 + 调 `evals.evaluate.check_case`，**不要往测试文件内联 Golden 数据或断言**。判定分 L0 契约/L1 结构（硬门禁 FAIL）/ L2 标题（软 WARN）/ L3 规范化（软 WARN），口径见 `evals/README.md`。改完跑 `pytest` + `python evals/evaluate.py` 全绿。

### 5. daily_review 分层数据链（local 场景）

取数与写稿解耦：金融数据源鉴权绑在对话会话上，后端进程拿不到，所以真实数据走「对话内取数 → 落盘快照 → 后端只读文件」。

- `market_data.py`：provider `file`（读 `data/snapshots/{date}_{period}.json`，真实数据）/ `mock`（回归演示）。`period` 为 `close`/`noon`。换真实数据源只加 provider 函数。
- `make_snapshot.py`：把原始数字草稿（开高低收/昨收/成交额）规范化成快照（算涨跌幅、成交额转亿、全A走势四分类、必填校验）。**归因（driver/news）必须人填真实消息，脚本与 LLM 都不猜**。
- `holdings.py` + `data/holdings.json`：持仓快照（腾讯文档导出，gitignore，含真实资产，**勿入库**）；`market_report` 在表单留空时自动带上，手填优先。后端不碰腾讯文档鉴权。
- `market_report.py`：组装 prompt → 复用 `.env` 的 `JUDGE_*` 配置调百炼（OpenAI 兼容接口；omni 系列模型要加 `modalities:["text"]`，代码已处理）→ 产出 `*_output` 协议。prompt 里的硬约束（只用给定数据、禁止编造归因与交易动作、正涨幅禁止写成下跌）是实盘踩坑后的红线，改 prompt 时保留。
- 注意指数代码：`value_lowvol` 用 930955「中证红利低波动100」，勿与 931052「中证国信价值」混用。

### 5.1 配图 = 文搜图（编辑器「搜索配图」按钮，`image_search.py`；BOSS 2026-12-03 定）

`POST .../articles/{idx}/image` → 百炼 **Responses API**（`{token-plan域名}/compatible-mode/v1/responses`，`tools=[{type:"web_search_image"}]`，模型 `qwen3.8-max`）按文章 **topic** 搜互联网真实图片（单次约 1~2 分钟，返回可达数十张候选）。服务端**代理下载前 6 张**（媒体外链有防盗链且会过期，必须落盘 `images/cand_NN_k.<ext>`，前端绝不直连图源）→ 用户在候选网格点选 → `POST .../image/adopt {choice}` 复制为正式成图 `images/NN.<ext>` → `GET .../image` 本地读。
- **key 规则（文档明确"不可混用"）**：文搜图走 `IMAGE_API_KEY` = **sk-sp- 开头的 Token Plan 专属 key**，扣套餐 **Credits**（不受按量后付费欠费影响）；普通 `sk-` key 在 token-plan 域无效。
- AI 文生图降为**备用通道**：`POST .../image/generate`（`image_gen.py`，`IMAGE_GEN_API_KEY`/`JUDGE_API_KEY` 普通 key + 按量域名；当前该通道欠费封禁）。UI 不接它。
- 版权提示：搜来的图是真实新闻图片，接口返回 note、前端状态行提示"发布前确认版权"。

### 6. 存储 `store.py` / API / 前端

`DATA_DIR` 决定根目录（本地默认 `./data/runs`，创空间 `/mnt/workspace/hot_news2post/runs`）。每个 run 一个目录：`meta.json`（status/scenario/articles 清单/parsed_ok/skipped/error/assets；articles 项含 `prompt`/`image`/`image_at`）、`events.jsonl`、`raw.txt`、`articles/NN.md`（1 起编号）、`images/NN.png`（生成图）。编辑保存直接覆盖，无版本树。

路由见 `main.py`（`/api/config`、`/api/runs` CRUD、`/api/runs/{id}/events|articles|raw`、`/api/snapshots`）。前端 `static/index.html` 是单文件原生 JS，直接消费这些接口——**改 API 必须同步改它的 fetch 路径与字段**。

### 7. 配置与部署

- `.env`（gitignore，模板 `.env.example`）：`COZE_API_TOKEN` / `COZE_WORKFLOW_ID` / `COZE_HOUSING_WORKFLOW_ID`（coze 场景）；`JUDGE_API_KEY` / `JUDGE_BASE_URL` / `JUDGE_MODEL`（daily_review 与 judge 共用）。`main.py`/`app.py`/`market_report.py`/`evals/judge.py` 各自 `load_dotenv()`。
- `DATA_DIR` 必须是合法路径——曾写成 `KEY:value` 冒号格式导致静默为空。
- 部署 ModelScope Docker 创空间（私有），端口 7860，密钥走空间环境变量。**`deploy_pkg/` 是部署暂存目录，与根目录同名文件一一对应：改了 `main.py`/`parser.py`/`scenarios.py`/`store.py`/`market_data.py`/`market_report.py`/`image_gen.py`/`holdings.py`/`app.py`/`coze_client.py`/`requirements.txt`/`static/` 就要同步到 `deploy_pkg/`，并检查 Dockerfile 的 `COPY` 列表**；`evals/`、`tests/`、`make_snapshot.py` 不进部署包。

## 预期行为，不要"修"

- 微博篇 `topic` 回退成开篇 hook 整句：微博本来不需要标题（BOSS 2026-12-01 确认），前端只作列表标识。
- 「文生图提示词」元素照常入库、前端显示，不是拒答，不过滤。
- `meta.normalized=0` 是当前 workflow 的正常值（结构规范化只是兜底安全网）；>0 说明 Coze 侧模板退化，根因在 workflow 不在 parser。
