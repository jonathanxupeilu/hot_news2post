"""百炼文生图（DashScope 原生 multimodal-generation）。

工作流只出提示词，出图动作在工作台「生成图片」按钮触发（见 main.gen_article_image）。
- 现行主通道是「文搜图」（image_search.py，IMAGE_API_KEY=sk-sp 专属 key）；本模块降为**备用 AI 生成**，
  UI 不再调用，仅 POST /api/runs/{id}/articles/{idx}/image/generate 可达。
- 计费通道：IMAGE_GEN_API_KEY → 回退 JUDGE_API_KEY（普通按量 sk key）；
  IMAGE_BASE_URL 默认 dashscope.aliyuncs.com；IMAGE_MODEL 默认 qwen-image-2.0。
  sk-sp 专属 key 不能用于本通道（域不匹配），IMAGE_API_KEY 也不在此回退链里。
- 同步返回 image URL（临时签名，24h 过期）→ 本模块立即下载回字节，由 store 落盘。
- 防御：个别模型只吃异步——若报"不支持同步"，带 X-DashScope-Async 重提交并轮询 /api/v1/tasks。
"""
import os
import time

import httpx
from dotenv import load_dotenv

load_dotenv()


class ImageGenError(Exception):
    pass


API_PATH = "/api/v1/services/aigc/multimodal-generation/generation"
TASK_PATH = "/api/v1/tasks/"


def _base_url() -> str:
    return os.getenv("IMAGE_BASE_URL", "https://dashscope.aliyuncs.com").strip().rstrip("/")


def _api_key() -> str:
    # 注意：IMAGE_API_KEY 归文搜图（sk-sp 专属 key），与按量通道不可混用，这里不回退它
    return (os.getenv("IMAGE_GEN_API_KEY", "").strip()
            or os.getenv("JUDGE_API_KEY", "").strip())


def configured() -> bool:
    key = _api_key()
    return bool(key and "xxx" not in key)


def _headers(async_mode: bool = False) -> dict:
    h = {"Authorization": f"Bearer {_api_key()}", "Content-Type": "application/json"}
    if async_mode:
        h["X-DashScope-Async"] = "enable"
    return h


def _payload(prompt: str, model: str, size: str | None) -> dict:
    params: dict = {"n": 1, "prompt_extend": False, "watermark": False}
    if size:
        params["size"] = size
    return {
        "model": model,
        "input": {"messages": [{"role": "user", "content": [{"text": prompt}]}]},
        "parameters": params,
    }


def _extract_image_url(output: dict) -> str | None:
    for c in output.get("choices") or []:
        for item in (c.get("message") or {}).get("content") or []:
            if item.get("image"):
                return item["image"]
    return None


_FRIENDLY = {
    "Arrearage": "百炼账户欠费或免费额度耗尽且未开通后付费——请到百炼控制台充值/开通，或在 .env 换一个仍有免费额度的 IMAGE_MODEL",
    "AllocationQuota": "免费额度已用尽——控制台开通后付费，或换 IMAGE_MODEL",
    "Throttling": "百炼限流，稍后重试",
    "InvalidApiKey": "JUDGE_API_KEY 无效——检查 .env",
}


def _friendly_error(code, msg: str) -> str:
    blob = f"{code} {msg}".lower()
    for k, v in _FRIENDLY.items():
        if k.lower() in blob:
            return f"{v}（原始 {code}）"
    return f"文生图失败 {code}: {msg[:200]}"


def _sync_generate(client: httpx.Client, url: str, payload: dict) -> str:
    resp = client.post(url, headers=_headers(), json=payload)
    try:
        data = resp.json()
    except Exception:
        raise ImageGenError(f"文生图响应非 JSON（HTTP {resp.status_code}）: {resp.text[:300]}")
    code = data.get("code")
    if resp.status_code != 200 or code:
        msg = str(data.get("message") or resp.text[:300])
        if "synchronous" in msg or "同步" in msg:
            raise _AsyncNeeded()
        raise ImageGenError(_friendly_error(code, msg))
    out = data.get("output") or {}
    img = _extract_image_url(out)
    if img:
        return img
    if out.get("task_id"):  # 少数形态同步返回但给任务号：轮询一次
        return _poll_task(client, url, out["task_id"])
    raise ImageGenError(f"文生图响应没有图像 URL: {str(data)[:300]}")


class _AsyncNeeded(Exception):
    pass


def _async_generate(client: httpx.Client, url: str, payload: dict) -> str:
    resp = client.post(url, headers=_headers(async_mode=True), json=payload)
    data = resp.json() if "json" in resp.headers.get("content-type", "") else {}
    if resp.status_code != 200 or data.get("code"):
        raise ImageGenError(f"文生图异步提交失败 {data.get('code')}: {data.get('message') or resp.text[:200]}")
    task_id = (data.get("output") or {}).get("task_id")
    if not task_id:
        raise ImageGenError(f"文生图异步提交未返回 task_id: {str(data)[:200]}")
    return _poll_task(client, url, task_id)


def _poll_task(client: httpx.Client, base: str, task_id: str, deadline_s: int = 180) -> str:
    stop = time.time() + deadline_s
    last = None
    while time.time() < stop:
        resp = client.get(base + TASK_PATH + task_id, headers=_headers())
        out = (resp.json() or {}).get("output") or {}
        last = out.get("task_status")
        if last == "SUCCEEDED":
            img = _extract_image_url(out)
            if not img:
                raise ImageGenError(f"任务成功但无图像 URL: {str(out)[:200]}")
            return img
        if last in ("FAILED", "CANCELED", "UNKNOWN"):
            raise ImageGenError(f"文生图任务 {last}: {out.get('code') or ''} {out.get('message') or ''}")
        time.sleep(2)
    raise ImageGenError(f"文生图任务超时（最后状态 {last}）")


def generate_image(prompt: str, model: str | None = None,
                   size: str | None = None, timeout_s: int = 180) -> bytes:
    """提示词 → 图像字节。失败抛 ImageGenError。"""
    if not configured():
        raise ImageGenError("未配置 JUDGE_API_KEY，无法文生图")
    model = (model or os.getenv("IMAGE_MODEL", "qwen-image-2.0")).strip()
    url = _base_url() + API_PATH
    payload = _payload(prompt, model, size)
    timeout = httpx.Timeout(timeout_s, connect=10.0)
    with httpx.Client(timeout=timeout) as client:
        try:
            img_url = _sync_generate(client, url, payload)
        except _AsyncNeeded:
            img_url = _async_generate(client, url, payload)
        r = client.get(img_url)
        if r.status_code != 200 or not r.content:
            raise ImageGenError(f"图像下载失败 HTTP {r.status_code}（临时 URL 可能过期）")
        if r.content[:2] != b"\xff\xd8" and r.content[:4] != b"\x89PNG":
            raise ImageGenError("下载内容不是图像（JPEG/PNG）")
        return r.content
