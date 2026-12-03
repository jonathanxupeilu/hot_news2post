# CODEBUDDY.md

This file provides guidance to CodeBuddy Code when working with code in this repository.

## 项目是什么

财经自媒体文章工作台：一个本地 FastAPI 单页 Web 应用。点击触发 Coze 工作流（抓新闻 → 选财经热点 → 知识库匹配分析框架 → 写初稿），实时展示事件流，查看/编辑初稿并导出 Markdown。单人日更场景，MVP 范围外明确不做：自动发布、定时任务、多账号、多工作流切换。

## 常用命令

依赖在 `requirements.txt`，虚拟环境在 `.venv`（Windows 下解释器为 `.venv/Scripts/python.exe`）。以下命令均在项目根目录执行。

```bash
# 安装依赖
pip install -r requirements.txt

# 本地启动（开发）：uvicorn 直接加载 main:app
uvicorn main:app --reload --host 0.0.0.0 --port 8000
# Windows 若 uvicorn 不在 PATH：
.venv/Scripts/python.exe -m uvicorn main:app --reload --host 0.0.0.0 --port 8000

# 云端/创空间启动入口：app.py 设定 DATA_DIR 后以 0.0.0.0:7860 运行
.venv/Scripts/python.exe app.py

# 全部测试
pytest
# 或
.venv/Scripts/python.exe -m pytest

# 单个 Golden 用例（参数化 id = golden.jsonl 里的 case.id；注意 import 根模块，须在项目根目录运行）
pytest tests/test_parser.py::test_golden[array_of_strings]

# 解析层评测：跑全量 Golden，输出分层通过率报告到 evals/reports/
python evals/evaluate.py

# 从真实 run 抽取候选 Golden（半自动回流第 1 步，写 evals/candidates/）
python evals/extract.py 20261120-100546
```

无 `pytest.ini` / `pyproject.toml` / `conftest.py`，测试全靠默认发现规则；`tests/` 无 `__init__.py`。

## 架构要点（读多个文件才能看清，先看这里）

### 1. 扁平模块布局 —— 最重要约束

所有 Python 模块都在**项目根目录**，不是 `app/` 包：`main.py`、`app.py`、`coze_client.py`、`parser.py`、`scenarios.py`、`store.py`、`market_data.py`、`market_report.py`、`image_gen.py`、`image_search.py`、`holdings.py`、`export_holdings.py`、`make_snapshot.py`。**不要重新引入子目录包结构。**（2026-12-03 新增配图两模块：`image_search.py` 文搜图主通道、`image_gen.py` AI 生成备用通道。）

原因：ModelScope 创空间的网页上传器会把文件夹结构拍平（`app/` 里的文件会被散到根目录，import 全乱）。`design.md` 第 6 节画的 `app/` 子目录是早期设计稿，已过时，以当前扁平布局为准。Dockerfile 也是逐个 `COPY main.py coze_client.py ... ./`。

### 2. 两个启动入口，一份 app

- `main.py`：定义 FastAPI `app` 与全部路由，是真正的应用主体。
- `app.py`：**仅**用于容器/创空间部署——设定 `DATA_DIR`（有 `/mnt/workspace` 则为 `/mnt/workspace/hot_news2post/runs`，否则回退本地 `data/runs`），然后 `uvicorn.run("main:app", host="0.0.0.0", port=7860, workers=1)`。启动时打印目录清单做自诊断。
- 本地开发走 `uvicorn main:app`，**不要**用 `app.py`（它会绑定 7860 并强改 DATA_DIR）。

### 2.1 场景注册表 `scenarios.py`（2026-11-30 新增）

前端「场景选项卡」与后端工作流选择的**唯一真源**。当前两个场景：`finance`（财经热点，wf_id 用旧变量 `COZE_WORKFLOW_ID`）、`housing`（上海买房投资/避坑/咨询，wf_id 用 `COZE_HOUSING_WORKFLOW_ID`）。

- 每个场景配置 `key/name/icon/tagline/hero/desc/run_label/wf_id_env/params_schema`；`params_schema` 同时驱动前端动态表单与后端 `validate_params` 必填/枚举校验。
- **`params_schema` 必须与 Coze 工作流「开始」节点的变量名逐字一致**。踩过的坑：`district` 在工作流侧没接进写手节点 → 无论传什么都输出同一个区；`extra` 在我们 schema 里有、工作流没有 → 前端显示输入框但填了无效（2026-12-01 已移除 `extra`）。当前 housing 为 4 个必填参数：`budget`/`district`/`purpose`/`angle`。
- `POST /api/runs` body 带 `scenario`，后端按 `wf_id_for(scenario)` 选工作流；`_execute` 与下游完全场景无关。
- **硬约束：所有场景共用 `*_output` 平台分组输出协议**。新增场景若改输出形态，就要给 `parser.parse_output` 加分支并补 Golden——尽量避免。
- **输出协议三次变更（2026-12-03，同日）**：`*_url` 出图数组（已废弃，`meta.assets` 兼容留档，前端不再自动展示）→ `prompt_gzh/wb/xhs` 文生图提示词（按篇对齐挂 `prompt`，长度不齐整平台不挂；微博后又确认不需要生图，工作流现只发 `prompt_gzh`/`prompt_xhs`）→ 配图主通道改为前端「搜索配图」按钮走百炼**文搜图**（Responses API `web_search_image`，sk-sp key 扣 Credits；真实互联网图有标题-内容错配的噪声，所以必须候选网格人选，adopt 零成本换图）。详见 CLAUDE.md 5.1。
- 新增场景的改动面：`scenarios.py` + `.env.example` + `Dockerfile`/`deploy_pkg` + 前端（自动读 `/api/config` 渲染 tab，无需硬编码）。
- **`runner` 字段决定执行链**（2026-12-02 新增）：`runner="coze"` 走 `main._execute` + Coze 流式端点；`runner="local"` 走 `main._execute_local`——本地取数 + LLM 生成，不依赖 Coze。当前 `daily_review`（每日实盘盘点）是 local 场景。
- **`daily_review` 数据流**（2026-12-03 更新）：`market_data.get_snapshot`（取数层，provider `file`（默认，读 `data/snapshots/{date}_{period}.json` 真实快照）/ `mock`（回归演示））→ `market_report` 组装分析 prompt → 复用 `JUDGE_*` 百炼配置调 LLM → 产出 `*_output` 三平台协议 → `parse_output` / `store` 共用。它是**分层架构**：换真实数据源只加 `market_data` 的 provider 函数，换 LLM 只改 `JUDGE_*`，下游零改动。
- **快照流水线**（2026-12-03）：金融数据源鉴权绑在对话会话上，后端进程拿不到，所以取数与写稿解耦——对话内拉行情 → 手写原始数字草稿（开高低收/昨收/成交额）→ `python make_snapshot.py draft.json` 规范化落盘（算涨跌幅、成交额转亿、全A走势四分类、必填校验）→ 后端只读文件。**归因（driver/news）必须人填真实消息，脚本与 LLM 都不猜**。`GET /api/snapshots` 列出已落盘快照供前端提示用哪一天。注意指数代码：`value_lowvol` 用 930955「中证红利低波动100」，勿与 931052「中证国信价值」混用。
- **持仓来源**（2026-12-02）：腾讯文档个人版「投资组合追踪器20261009」（文档 ID 在会话里按表格名定位，属私人凭据不入库；XPL 子表）。会话里用腾讯文档 MCP 取 `sheet.get_cell_data` → 存成 `.tmp_xpl_cells.json` → `python export_holdings.py .tmp_xpl_cells.json` 写入 `data/holdings.json`（gitignore，45 只持仓、总资产约 152.8 万）。**后端只读这个本地快照，不碰腾讯文档鉴权**。`holdings.py` 负责摘要（总资产/三类占比/行业/重仓 Top10），`market_report` 在表单留空时自动带上；表单手填优先。持仓变动后重跑导出即可。

### 3. 一次运行的数据流（core path）

```
POST /api/runs
  → main.create_run：校验 scenario/参数/token/wf_id → store.create_run(scenario) 生成 run_id（时间戳）
  → 起一个 daemon 线程执行 main._execute，立即返回 {"run_id": ...}
      _execute：
        遍历 coze_client.run_workflow_stream(token, wf_id, parameters) 产出的事件
          - message/done/error/other 都经 push() 同时写入内存 _runs[run_id]["events"]
            和磁盘 store.append_event()（events.jsonl 原样透传，不加工不隐藏）
          - "done" 事件取 output 为 final_raw；若无则把所有 message 按 node_seq_id
            排序后取最后一条（或多条拼接）
          - parse_output(final_raw) → store.save_articles() 落盘
          - 更新状态 done / error（异常写入 meta.error）
前端轮询 GET /api/runs/{id}/events?offset=N 增量取事件、GET /api/runs/{id} 取状态与耗时。
```

- `_runs`（内存 dict）+ `_lock` 只服务**当前进程**的实时事件；磁盘才是持久化真源。进程重启后事件只能从 `events.jsonl` 读（但 `/events` 接口优先读内存，内存 miss 时回退 `store.get_meta` 的状态，注意此时不会返回历史事件）。
- 超时上限 1800s，定义在 `coze_client.run_workflow_stream` 的 `timeout_s`。**2026-11-24 起必须用流式端点 `/v1/workflow/stream_run`**：旧同步端点 `/v1/workflow/run` 在新 workflow 大输出量下跑满 12 分钟被网关 504（volc-dcdn，10 分钟硬限），流式端点约 3 分钟返回完整结果。

### 4. Coze 客户端 `coze_client.py`

`run_workflow_stream()` 是 generator，yield 统一事件字典：`{"type": "message"|"done"|"error"|"other", ...}`。

- 调 `https://api.coze.cn/v1/workflow/stream_run`（SSE），Bearer token 来自 `.env`；兼容保留 `_json_response_events` 处理非 SSE 响应。
- **SSE 事件形态（新 workflow 实测）**：`PING` 保活帧（转 `other`，不当消息）→ `Message`（`node_type=End` 的那条 `content` 才是完整输出，`_make_event` 把它转成 `done`）→ `Done`（只带 `debug_url`，`_done_output` 返回 None，不再当输出）。`main._execute` 只在 `done` 的 output 非空时更新 `final_raw`，避免被末尾 `Done` 信号覆盖。
- `CozeError` 是本模块自定义异常，`_execute` 会捕获并转成 error 状态。

### 5. 输出解析 `parser.py`（第一道质量门禁）

`parse_output(raw)` → `{"ok", "platforms":[{key,name,count,skipped}], "articles":[{idx,platform,platform_name,topic,draft}], "raw", "error", "skipped", "normalized"}`（`skipped` = 拒答数，写入 `meta.skipped`；`articles.idx` 为跨平台全局序号，store 据此落盘 `articles/NN.md`）。

- **协议（当前主路径）：工作流返回「按平台分组的对象」**——`{"X_output":[...], "gzh_output":[...], "lkdn_output":[...], "wb_output":[...], "xhs_output":[...]}`，每个数组是某平台风格适配的一篇或多篇初稿（整段 markdown 字符串）。这是口径，不要改回单篇对象。平台 key → 显示名见 `PLATFORM_NAMES`，未知 `*_output` key 也照常解析。**平台数量不固定**：随 workflow 每次选题/拒答可少（2026-11-24 实测只返回 `gzh/wb/xhs` 三个平台），parser 按实际出现的 key 解析，不假设五个都在。
- **组织维度：平台为主**（2026-11-18 确认）。前端按平台 Tab 分类展示，不做跨平台话题对齐——各平台标题高度异质（X 英文反引号 / 公众号《》/ 微博话题标签 / 小红书 emoji），对齐不可靠。每篇用自己的标题，优先级：标题推荐段《》→「标题/主标题：」/【标题】标注 → 同行《》/反引号 → 正文标题行（跳 `---` 与结构说明型标题）→ 英文「**风格**: *标题*」→ 全文《》→ 无标题回退「话题N」。`---` 开头、`【标题】`、`Adapted … Titles` 复合元素是 2026-11-19 二次优化后的真实形态，Golden 已覆盖。
- **结构说明行判定 `_is_struct_title`**（2026-11-30 修）：中文元词（长文/文案/核心逻辑/正文…）只在**短行 ≤20 字**或**冒号前缀 ≤12 字**命中时才算结构说明；长行含元词是正常标题（真实踩坑：「# 800-1200万…投资：板块核心逻辑」曾被判结构说明，微博标题被冒号截成「板块核心逻辑」、小红书标题被整行跳过取到正文首条）。英文元词保持命中即判定。**话题标签行判定**同理要排除 `#{1,6}\s` 开头：「# 标题文字#」（# 后有空格）是 markdown 标题贴了话题尾巴，不能当 `#话题#` 跳过。两种形态已有 Golden `title_meta_word_in_real_title` 覆盖。
- **标题列表形态**（2026-12-01，`house_in_shanghai` 重发版）：平台值是纯 markdown 字符串（结束节点输出类型 str，非 array），标题以「`### N个吸睛标题` + `1. 《X》`」列表给出。结构说明行后的候选行必须**先取《》内容**，否则会返回「1. 《X》」整行。Golden `housing_plain_markdown_str_titles_list` 覆盖。
- **纯话题标签行不作标题**（2026-12-01）：微博常把 `#上海买房 #大宁买房 #静安改善` 放在首行，且没有真标题。`_is_tag_line` 判定「≥2 个 `#` token 且非标签 token ≤1」即跳过，回退到开篇 hook；单标签的 `别再乱买房 #上海买房#` 不跳过（仍可能是标题）。Golden `housing_wb_tag_line_first` 覆盖。
  **注意：微博本来就不需要标题**（BOSS 2026-12-01 确认），微博篇的 `topic` 回退成开篇 hook 整句是**预期行为，不是 bug**，不要再为此加"补标题"逻辑；前端微博 Tab 的标题只作列表标识。
- **文生图提示词元素保留**（2026-11-19 口径）：workflow 在 `xhs_output` 等平台额外产出「文生图提示词」元素，非拒答，**照常入库、前端一起显示**（用户后续流程再加工），不过滤。
- **存储/API**：store 按全局 idx 落盘，meta 存 `platforms` 清单 + 每篇 platform 字段；API `/articles` 返回 `{platforms, articles}`，旧 run 自动从 articles 推导平台清单。
- **拒答过滤**：命中「无法为你创作/请你（您）提供具体财经热点/为你改写出贴合平台传播特性/不符合财经…」且无《标题》的元素**过滤不入库**，按平台与总计记入 skipped。2026-11-24 新 workflow 的微博拒答是索要「初稿或需要处理的内容」再改写，marker 用「提供具体的财经热点」「为你改写」覆盖敬语变体。
- 结构规范化（兜底）：`_normalize_structure` 仅在两个段标题都在、标题在前、中间有 `---` 时交换两段，统一为「初稿在前 → 标题在后」；写入 `meta.normalized`，`raw.txt` 不动。workflow 二次修复后实测已统一（`normalized=0`），兜底保留作安全网。根因在 Coze 侧，根治要在 workflow 固定输出模板。
- 兼容旧形态：裸数组 / `{"output":[...]}` / `{"data":[...]}` 等旧单数组协议归入默认平台「初稿」；markdown 代码围栏、字符串/对象元素均兼容。
- **平台值为 JSON 字符串的逐层解包**（`_coerce_platform_values` / `_unwrap_platform_value`，2026-11-30 买房工作流实测）：Coze「JSON 对象」输出会把每个平台字段序列化成字符串，实测三种形态必须都吃下——① `{"gzh_output": "[{\"content\": \"...\"}]"}`；② `{"xhs_output": "{\"xhs_output\": [...]}"}`（解一层后仍是**同名 key**）；③ `[{"wb_output": "<markdown>"}]`（元素 dict 的键是平台名）。解包优先级：同名 key → `content/output/data/articles/list` → 单键对象，最多 3 层，遇正常 markdown 即停。漏掉任一层会把整段 JSON 当正文，标题回退成「话题N」。畸形包裹 `[{"<未转义 markdown>"}]`（json 解析失败）单独剥壳并还原字面 `\n`。三种形态均有真实 Golden 覆盖。
- **平台值为 JSON 字符串（2026-11-30 买房 workflow 实测）**：Coze「JSON 对象」输出会把每个平台字段序列化成字符串，如 `{"gzh_output":"[{\"content\":\"...\"}]","wb_output":"{\"content\":[...]}","xhs_output":"[\"...\"]"}`。`_coerce_platform_values` 解二层 JSON → 取 `content`/`output`/`data` → 元素 `{"content": str}` 取正文 → 统一成数组再交 `_parse_multi`。原生数组零影响。Golden 覆盖 `housing_real_json_string_values`。
- 解析失败不丢内容：`ok=False`，原文仍写入 `raw.txt`，meta 标记 `parse_error`。新增解析规则时必须在 **`evals/golden.jsonl`** 补 Golden 样例（用 Coze 真实输出形态），`tests/test_parser.py` 已参数化加载它，**不要再往测试文件内联断言**。判定标准与回流流程见 `evals/README.md`。
- **超时**：新 workflow 输出量约为旧版 5 倍，`coze_client.py` 默认 `timeout_s=1800`；2026-11-24 起走流式端点 `/v1/workflow/stream_run`（见第 4 节）。

### 5.1 评测 `evals/`（解析层唯一真源）

- `evals/golden.jsonl` 是 Golden **唯一真源**（50 例，含 source_run/form/note/expect）；`tests/test_parser.py` 只做 `pytest.mark.parametrize` 参数化加载 + 调 `evals.evaluate.check_case`，**不内联任何 Golden 数据或断言**。改 Golden 一律改 jsonl。
- 判定分四层：L0 契约健康（run 级，端点/事件/结构）/ L1 结构正确性 / L2 标题正确性（按平台与 form 分组）/ L3 规范化。L0+L1 是硬门禁，L2/L3 是软指标（WARN 非 FAIL）。口径见 `evals/README.md`。
- `python evals/evaluate.py` 跑全量并写 `evals/reports/`；`python evals/extract.py <run_id>` 从真实 run 抽取候选到 `evals/candidates/`，**人工确认后才入 golden.jsonl**（防当次解析结果自我印证）。
- `evals/` 不进 `deploy_pkg/`（部署无关）。

### 6. 存储 `store.py`（`RunStore`，纯文件系统）

根目录由 `DATA_DIR` 决定，本地默认 `./data/runs`。每次运行一个目录：

```
data/runs/<run_id>/
├── meta.json        # run_id / status / scenario / created_at / articles[] / parsed_ok / parse_error / error
├── events.jsonl     # 逐行 JSON，工作流事件流
├── raw.txt          # 原始输出（供复现/排错，解析失败也保留）
└── articles/
    ├── 01.md        # 按 1 起编号，文件名即 idx
    └── 02.md
```

`create_run()` 用 `%Y%m%d-%H%M%S` 命名，同秒冲突追加 `-2` 等后缀。编辑保存直接覆盖原 `.md`，无版本树（单人使用）。

### 7. API 路由（`main.py`）

| 方法 | 路径 | 作用 |
|---|---|---|
| GET | `/` | 返回 `static/index.html` |
| GET | `/api/config` | `{configured, scenarios[]}`；`configured` 为兼容旧前端的"任一场景可用"，每个 scenario 自带 `configured` / `params_schema` / 文案 |
| POST | `/api/runs` | 触发运行，body `{"scenario": "finance\|housing", "parameters": {...}}`，返回 `{run_id}` |
| GET | `/api/runs` | 运行列表（按 run_id 倒序） |
| GET | `/api/runs/{id}` | meta + 实时 status + elapsed |
| GET | `/api/runs/{id}/events?offset=N` | `{status, events[offset:]}` |
| GET | `/api/runs/{id}/articles` | `{platforms, articles}`；旧 run 无 `platforms` 时从 articles 推导平台清单 |
| GET | `/api/runs/{id}/articles/{idx}` | `{content}` |
| PUT | `/api/runs/{id}/articles/{idx}` | body `{"content": ...}`，覆盖写回 |
| GET | `/api/runs/{id}/raw` | `{content}` 原始输出 |

### 8. 前端 `static/index.html`

单文件单页，原生 JS + marked.js 渲染，无框架。直接消费上表 API：场景选项卡从 `/api/config.scenarios` 渲染、按 `params_schema` 生成动态表单、hero 文案随场景切换、轮询 events 做日志面板、加载文章列表、源码/预览切换编辑、复制/下载。历史卡片显示 `meta.scenario` 对应场景名。改后端接口时要同步这里的 fetch 路径与字段。

三层 tab 语义不要混：场景（输入类型，hero 上方）→ 视图（主/历史/编辑，sidebar）→ 平台（输出风格，文章卡片上方）。

### 9. 配置与部署

- `.env`：`COZE_API_TOKEN` / `COZE_WORKFLOW_ID`（财经）/ `COZE_HOUSING_WORKFLOW_ID`（上海买房）（已 gitignore，模板见 `.env.example`）。`main.py` 与 `app.py` 都 `load_dotenv()`。云端创空间需在空间环境变量里同样配置两个 wf_id。
- `DATA_DIR` 环境变量可覆盖运行数据目录——改存储位置前先确认当前值（曾因 `KEY:value` 冒号写法导致静默为空）。
- 部署到 ModelScope Docker 创空间（私有），容器端口 7860，密钥走空间环境变量，云端数据在 `/mnt/workspace/hot_news2post/runs`。
- `deploy_pkg/` 是部署暂存目录，内容与根目录的 `main.py`/`app.py`/`coze_client.py`/`parser.py`/`scenarios.py`/`store.py`/`market_data.py`/`market_report.py`/`requirements.txt`/`Dockerfile`/`static/` 一一对应。**改了这些文件要同步到 `deploy_pkg/`**；新增根目录模块时记得 Dockerfile 与 deploy_pkg 都要加。

## 改动时的注意点

- 加模块 = 根目录新增 `.py` + import 用顶层模块名（如 `from parser import ...`），不要建包、不要改成 `from app.parser import ...`。
- 改解析协议或新增 Golden 样例 → 改 `evals/golden.jsonl`（唯一真源），跑 `pytest` 与 `python evals/evaluate.py` 全绿；`tests/test_parser.py` 无需改。
- 改 API → 同步 `static/index.html` 的 fetch 调用。
- 改部署相关文件 → 同步 `deploy_pkg/` 与 `Dockerfile` 的 `COPY` 列表。
- 设计背景与决策记录见 `design.md`（D1 多平台分组协议 / D2 事件透传 / D3 直接覆盖；双视角评估在第 5 节）。以扁平布局为准。
