"""FastAPI 入口：触发 Coze 工作流、轮询事件、读写草稿。"""
import os
import threading
import time
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel

import image_gen
import image_search
from coze_client import CozeError, run_workflow_stream
from holdings import format_for_prompt, load_holdings
from market_data import list_snapshots
from parser import parse_output
from scenarios import (DEFAULT_SCENARIO, get_scenario, is_configured,
                       public_scenarios, validate_params, wf_id_for)
from store import RunStore

load_dotenv()

BASE = Path(__file__).resolve().parent
# 本地默认 ./data/runs；创空间容器内由 app.py 设 DATA_DIR=/mnt/workspace/hot_news2post/runs（持久化）
store = RunStore(Path(os.getenv("DATA_DIR") or BASE / "data" / "runs"))

app = FastAPI(title="hot_news2post")

_lock = threading.Lock()
_runs: dict[str, dict] = {}  # run_id -> {"events": [...], "status": str, "started": float}


class RunParams(BaseModel):
    scenario: str = DEFAULT_SCENARIO
    parameters: dict = {}


class ArticleBody(BaseModel):
    content: str


class ImageReq(BaseModel):
    prompt: str | None = None  # 仅 /image/generate（AI 文生图备用通道）用
    size: str | None = None


class AdoptReq(BaseModel):
    choice: int


def _article_entry(meta: dict, idx: int) -> dict:
    entry = next((a for a in meta.get("articles", []) if a.get("idx") == idx), None)
    if entry is None:
        raise HTTPException(404, f"文章不存在: idx={idx}")
    return entry


@app.post("/api/runs/{run_id}/articles/{idx}/image")
def search_article_image(run_id: str, idx: int):
    """文搜图：按文章主题搜互联网真实配图，代理下载前 6 张存为候选（约 1~2 分钟）。"""
    meta = store.get_meta(run_id)
    if meta is None:
        raise HTTPException(404, f"运行不存在: {run_id}")
    entry = _article_entry(meta, idx)
    if not image_search.configured():
        raise HTTPException(400, "未配置文搜图 key：.env 的 IMAGE_API_KEY 需填 sk-sp- 开头的 Token Plan 专属 key")
    try:
        imgs = image_search.search_images(entry.get("topic", ""))
    except image_search.ImageSearchError as e:
        raise HTTPException(502, str(e))
    saved = []
    for i, im in enumerate(imgs, 1):
        try:
            data, ext = image_search.download(im["url"])
            saved.append((i, str(im.get("title") or "")[:120], data, ext))
        except image_search.ImageSearchError:
            continue  # 防盗链失败的候选直接跳过，用户看剩下的
    if not saved:
        raise HTTPException(502, "候选图全部下载失败（媒体外链防盗链/过期），请重试")
    store.save_candidates(run_id, idx, saved)
    return {"ok": True,
            "candidates": [{"choice": c, "title": t,
                            "url": f"/api/runs/{run_id}/articles/{idx}/image/candidate/{c}"}
                           for c, t, _, _ in saved],
            "note": "来源为互联网图片，发布前请自行确认版权"}


@app.get("/api/runs/{run_id}/articles/{idx}/image/candidate/{choice}")
def get_candidate_image(run_id: str, idx: int, choice: int):
    try:
        c = store.read_candidate(run_id, idx, choice)
    except FileNotFoundError as e:
        raise HTTPException(404, str(e))
    mt = {"jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png",
          "webp": "image/webp", "gif": "image/gif", "bmp": "image/bmp"}
    return Response(content=c["data"],
                    media_type=mt.get(c["file"].rsplit(".", 1)[-1], "application/octet-stream"))


@app.post("/api/runs/{run_id}/articles/{idx}/image/adopt")
def adopt_candidate(run_id: str, idx: int, body: AdoptReq):
    """选定某张候选为文章正式配图（复制到 images/NN.<ext>）。"""
    meta = store.get_meta(run_id)
    if meta is None:
        raise HTTPException(404, f"运行不存在: {run_id}")
    _article_entry(meta, idx)
    try:
        rel = store.adopt_candidate(run_id, idx, body.choice)
    except FileNotFoundError as e:
        raise HTTPException(404, str(e))
    return {"ok": True, "file": rel, "url": f"/api/runs/{run_id}/articles/{idx}/image"}


@app.post("/api/runs/{run_id}/articles/{idx}/image/generate")
def gen_article_image(run_id: str, idx: int, body: ImageReq = ImageReq()):
    """备用通道：AI 文生图（按量 key + prompt_*），欠费封禁时不可用。"""
    meta = store.get_meta(run_id)
    if meta is None:
        raise HTTPException(404, f"运行不存在: {run_id}")
    entry = _article_entry(meta, idx)
    prompt = (body.prompt or entry.get("prompt") or "").strip()
    if not prompt:
        raise HTTPException(400, "该篇没有文生图提示词（旧 run 或工作流未输出 prompt_*）")
    if not image_gen.configured():
        raise HTTPException(400, "未配置 IMAGE_API_KEY/JUDGE_API_KEY，无法文生图")
    try:
        data = image_gen.generate_image(prompt, size=body.size)
    except image_gen.ImageGenError as e:
        raise HTTPException(502, str(e))
    rel = store.save_image(run_id, idx, data, "png")
    return {"ok": True, "file": rel, "prompt_used": prompt,
            "url": f"/api/runs/{run_id}/articles/{idx}/image"}


@app.get("/api/runs/{run_id}/articles/{idx}/image")
def get_article_image(run_id: str, idx: int):
    try:
        data = store.read_image(run_id, idx)
    except FileNotFoundError:
        raise HTTPException(404, f"成图不存在: idx={idx}")
    if data[:2] == b"\xff\xd8":
        mt = "image/jpeg"
    elif data[:4] == b"\x89PNG":
        mt = "image/png"
    elif data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        mt = "image/webp"
    elif data[:3] == b"GIF":
        mt = "image/gif"
    else:
        mt = "application/octet-stream"
    return Response(content=data, media_type=mt)


@app.get("/")
def index():
    return FileResponse(BASE / "static" / "index.html")


@app.get("/api/config")
def config():
    scenarios = public_scenarios()
    # configured 保留给旧前端：任一场景可用即为已就绪；新前端按场景读各自 configured
    return {"configured": any(s["configured"] for s in scenarios),
            "scenarios": scenarios}


@app.get("/api/snapshots")
def api_snapshots(period: str | None = None):
    """已落盘的真实行情快照清单（前端用它提示「这次用的是哪一天的数据」）。"""
    return {"snapshots": list_snapshots(period)}


@app.get("/api/holdings")
def api_holdings():
    """持仓镜像（腾讯文档《投资组合追踪器》的本地快照）：
    前端用它把「我的持仓」默认预填进表单——所见即所发。"""
    data = load_holdings()
    if not data:
        return {"has_data": False, "as_of": "", "source": "", "text": ""}
    return {"has_data": True, "as_of": data.get("as_of", ""),
            "source": data.get("source", ""), "text": format_for_prompt(data)}


@app.post("/api/runs")
def create_run(params: RunParams = RunParams()):
    cfg = get_scenario(params.scenario)
    if not cfg:
        raise HTTPException(400, f"未知场景: {params.scenario}")
    err = validate_params(params.scenario, params.parameters)
    if err:
        raise HTTPException(400, err)
    runner = cfg.get("runner", "coze")
    if runner == "local":
        if not is_configured(params.scenario):
            raise HTTPException(
                400, f"场景「{cfg['name']}」未配置：请检查 JUDGE_API_KEY / JUDGE_BASE_URL / JUDGE_MODEL")
    else:
        token = os.getenv("COZE_API_TOKEN", "").strip()
        wf_id = wf_id_for(params.scenario)
        if not token or "xxx" in token or not wf_id:
            raise HTTPException(
                400,
                f"场景「{cfg['name']}」未配置：请检查 COZE_API_TOKEN 与 {cfg['wf_id_env']}（真实值）")
    run_id = store.create_run(params.scenario)
    with _lock:
        _runs[run_id] = {"events": [], "status": "running", "started": time.time()}
    store.set_status(run_id, "running")
    if runner == "local":
        threading.Thread(target=_execute_local,
                         args=(run_id, params.parameters), daemon=True).start()
    else:
        threading.Thread(target=_execute,
                         args=(run_id, token, wf_id, params.parameters), daemon=True).start()
    return {"run_id": run_id}


def _execute_local(run_id: str, parameters: dict) -> None:
    """本地执行链（daily_review）：取数 → LLM → *_output → 复用 parser/store。"""
    from market_report import generate, mock_generate

    def push(ev: dict) -> None:
        with _lock:
            _runs[run_id]["events"].append(ev)
        store.append_event(run_id, ev)

    try:
        # 表单承诺「留空为今天」：留空必须按今天解析。
        # 绝不能把 None 传给 file provider——那会静默回退到磁盘上最新（可能很旧）的快照，
        # 产出开头日期与发文日不符的稿子。缺今天快照就让 load_snapshot 报人话错误。
        date = (parameters.get("date") or "").strip() or datetime.now().strftime("%Y-%m-%d")
        period = (parameters.get("period") or "close").strip()
        holdings = (parameters.get("holdings") or "").strip()
        provider = (parameters.get("provider") or "file").strip()
        push({"type": "message", "node_title": "取数", "content": f"date={date} provider={provider} period={period}"})
        if provider == "mock":
            final_raw = mock_generate(date, period, holdings)
        else:
            final_raw = generate(date, period, holdings, provider)
        push({"type": "done", "output": final_raw})
        parsed = parse_output(final_raw)
        store.save_articles(run_id, parsed)
        with _lock:
            _runs[run_id]["status"] = "done"
        store.set_status(run_id, "done")
    except Exception as e:
        with _lock:
            _runs[run_id]["status"] = "error"
        store.set_status(run_id, "error", error=str(e))


def _execute(run_id: str, token: str, wf_id: str, parameters: dict) -> None:
    def push(ev: dict) -> None:
        with _lock:
            _runs[run_id]["events"].append(ev)
        store.append_event(run_id, ev)

    try:
        final_raw = None
        messages: list[dict] = []
        for ev in run_workflow_stream(token, wf_id, parameters):
            push(ev)
            if ev["type"] == "message":
                messages.append(ev)
            elif ev["type"] == "done" and ev.get("output"):
                # 流式模式下 End 消息（含完整输出）与 Done 信号（仅 debug_url）
                # 都会以 done 类型出现，只取非空 output，避免被 Done 信号覆盖。
                final_raw = ev["output"]
            elif ev["type"] == "error":
                raise CozeError(ev.get("message") or "工作流执行失败")
        if not final_raw and messages:
            def seq(m):
                try:
                    return float(m.get("node_seq_id") or 0)
                except ValueError:
                    return 0.0
            messages.sort(key=seq)
            final_raw = messages[-1].get("content") or "".join(
                m.get("content") or "" for m in messages)
        if not final_raw:
            raise CozeError("未从事件流中提取到工作流输出")
        parsed = parse_output(final_raw)
        store.save_articles(run_id, parsed)
        with _lock:
            _runs[run_id]["status"] = "done"
        store.set_status(run_id, "done")
    except Exception as e:
        with _lock:
            _runs[run_id]["status"] = "error"
        store.set_status(run_id, "error", error=str(e))


@app.get("/api/runs")
def list_runs():
    return store.list_runs()


@app.get("/api/runs/{run_id}")
def run_meta(run_id: str):
    meta = store.get_meta(run_id)
    if meta is None:
        raise HTTPException(404, f"运行不存在: {run_id}")
    with _lock:
        st = _runs.get(run_id)
    if st:
        meta["status"] = st["status"]
        meta["elapsed"] = round(time.time() - st["started"], 1)
    return meta


@app.delete("/api/runs/{run_id}")
def delete_run(run_id: str):
    """删除一条生成记录（含草稿/事件/配图目录）。运行中的不许删。"""
    if not run_id or any(c in run_id for c in ("/", "\\", "..")):
        raise HTTPException(400, "非法的 run_id")
    meta = store.get_meta(run_id)
    if not meta:
        raise HTTPException(404, "记录不存在")
    with _lock:
        live = _runs.get(run_id)
        status = live["status"] if live else meta.get("status")
        if status == "running":
            raise HTTPException(409, "正在生成中，等完成或失败后再删除")
        _runs.pop(run_id, None)
    store.delete_run(run_id)
    return {"ok": True, "run_id": run_id}


@app.get("/api/runs/{run_id}/events")
def run_events(run_id: str, offset: int = 0):
    with _lock:
        st = _runs.get(run_id)
        events = list(st["events"]) if st else []
    if st:
        status = st["status"]
    else:
        status = (store.get_meta(run_id) or {}).get("status", "unknown")
    return {"status": status, "events": events[offset:]}


@app.get("/api/runs/{run_id}/articles")
def list_articles(run_id: str):
    meta = store.get_meta(run_id)
    if meta is None:
        raise HTTPException(404, f"运行不存在: {run_id}")
    articles = meta.get("articles", [])
    platforms = meta.get("platforms")
    if not platforms:  # 兼容旧 run：从 articles 推导平台清单
        order, grouped = [], {}
        for a in articles:
            key = a.get("platform", "legacy")
            if key not in grouped:
                order.append(key)
                grouped[key] = {"key": key, "name": a.get("platform_name", "初稿"),
                                "count": 0, "skipped": 0}
            grouped[key]["count"] += 1
        platforms = [grouped[k] for k in order]
    return {"platforms": platforms, "articles": articles,
            "assets": meta.get("assets", [])}


@app.get("/api/runs/{run_id}/articles/{idx}")
def get_article(run_id: str, idx: int):
    try:
        return {"content": store.read_article(run_id, idx)}
    except FileNotFoundError:
        raise HTTPException(404, f"文章不存在: idx={idx}")


@app.put("/api/runs/{run_id}/articles/{idx}")
def put_article(run_id: str, idx: int, body: ArticleBody):
    try:
        store.write_article(run_id, idx, body.content)
    except FileNotFoundError:
        raise HTTPException(404, f"文章不存在: idx={idx}")
    return {"ok": True}


@app.get("/api/runs/{run_id}/raw")
def get_raw(run_id: str):
    p = store.base / run_id / "raw.txt"
    if not p.exists():
        raise HTTPException(404, "raw.txt 不存在（运行可能未完成）")
    return {"content": p.read_text(encoding="utf-8")}
