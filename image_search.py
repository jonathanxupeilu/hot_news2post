"""百炼「文搜图」（Responses API + web_search_image 内置工具）。

配图按钮现行通道：按文章主题从互联网搜真实新闻图片，模型会做相关性排序。
- 计费走 Token Plan Credits（sk-sp- 专属 key + token-plan 域名的 compatible-mode），
  与按量后付费欠费无关；与 Harness 权益通道（普通 sk- key 走 MCP）互不混用。
- key：IMAGE_SEARCH_API_KEY → 回退 IMAGE_API_KEY（用户在 .env 填的那把 sk-sp）。
- 模型：IMAGE_SEARCH_MODEL，默认 qwen3.8-max（官方推荐支持列表内）。
- 单次调用约 60~120s（工具检索+模型推理），接口必须给足超时。
- 返回的图 URL 多为媒体 CDN（防盗链/会过期），必须由本模块代理下载，前端不直连外链。
"""
import json
import os

import httpx
from dotenv import load_dotenv

load_dotenv()


class ImageSearchError(Exception):
    pass


CONTENT_EXT = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp",
               "image/gif": "gif", "image/bmp": "bmp"}
_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")


def _api_key() -> str:
    if not os.getenv("IMAGE_API_KEY") and not os.getenv("IMAGE_SEARCH_API_KEY"):
        load_dotenv(override=True)  # 服务启动后才填的 key，免重启
    return (os.getenv("IMAGE_SEARCH_API_KEY", "").strip()
            or os.getenv("IMAGE_API_KEY", "").strip())


def _base_url() -> str:
    return (os.getenv("IMAGE_SEARCH_BASE_URL",
                      "https://token-plan.cn-beijing.maas.aliyuncs.com/compatible-mode/v1")
            .strip().rstrip("/"))


def _model() -> str:
    return os.getenv("IMAGE_SEARCH_MODEL", "qwen3.8-max").strip()


def configured() -> bool:
    key = _api_key()
    return bool(key and "xxx" not in key and "TODO" not in key)


def _extract_call_images(output_items: list) -> list[dict]:
    """取第一个 web_search_image_call 的 output（JSON 字符串 [{index,title,url}]）。"""
    for item in output_items:
        if item.get("type") != "web_search_image_call":
            continue
        raw = item.get("output")
        if not raw:
            continue
        try:
            imgs = json.loads(raw) if isinstance(raw, str) else raw
        except Exception:
            continue
        if isinstance(imgs, list):
            return [i for i in imgs if isinstance(i, dict) and str(i.get("url", "")).strip()]
    return []


def search_images(topic: str, count: int = 6, timeout_s: int = 240) -> list[dict]:
    """主题 → 候选配图 [{index,title,url}]。失败抛 ImageSearchError。"""
    if not configured():
        raise ImageSearchError("未配置 IMAGE_API_KEY（sk-sp 开头的 Token Plan 专属 key），无法文搜图")
    topic = (topic or "").strip()
    if not topic:
        raise ImageSearchError("文章没有主题，无法构造搜索查询")
    body = {
        "model": _model(),
        "input": (f"请为财经文章搜索配图，主题是「{topic}」。"
                  "优先选取与人物、事件、场景直接相关的真实新闻图片。"),
        "tools": [{"type": "web_search_image"}],
    }
    headers = {"Authorization": f"Bearer {_api_key()}", "Content-Type": "application/json"}
    try:
        resp = httpx.post(_base_url() + "/responses", headers=headers,
                          json=body, timeout=httpx.Timeout(timeout_s, connect=15.0))
    except httpx.HTTPError as e:
        raise ImageSearchError(f"文搜图请求失败: {e}") from e
    try:
        data = resp.json()
    except Exception:
        raise ImageSearchError(f"文搜图响应非 JSON（HTTP {resp.status_code}）: {resp.text[:300]}")
    if resp.status_code != 200 or data.get("error"):
        err = data.get("error") or {}
        code = err.get("code") or data.get("code")
        msg = err.get("message") or data.get("message") or resp.text[:300]
        if code == "InvalidApiKey":
            raise ImageSearchError("IMAGE_API_KEY 无效：文搜图必须用 sk-sp- 开头的 Token Plan 专属 key（填在 IMAGE_API_KEY/IMAGE_SEARCH_API_KEY）")
        raise ImageSearchError(f"文搜图失败 {code}: {str(msg)[:200]}")
    imgs = _extract_call_images(data.get("output") or [])
    if not imgs:
        raise ImageSearchError("文搜图未返回任何图片（可稍后重试或换主题）")
    return imgs[:max(1, count)]


def download(url: str, timeout_s: int = 30, max_mb: int = 12) -> tuple[bytes, str]:
    """代理下载候选图（媒体 CDN 多有防盗链，必须带浏览器 UA 由服务端拉）。
    返回 (bytes, ext)。"""
    try:
        r = httpx.get(url, headers={"User-Agent": _UA}, follow_redirects=True,
                      timeout=httpx.Timeout(timeout_s, connect=10.0))
    except httpx.HTTPError as e:
        raise ImageSearchError(f"候选图下载失败: {e}") from e
    if r.status_code != 200 or not r.content:
        raise ImageSearchError(f"候选图下载 HTTP {r.status_code}")
    if len(r.content) > max_mb * 1024 * 1024:
        raise ImageSearchError("候选图超过大小上限")
    head = r.content[:12]
    if head[:2] == b"\xff\xd8":
        ext = "jpg"
    elif head[:4] == b"\x89PNG":
        ext = "png"
    elif head[:4] == b"RIFF" and r.content[8:12] == b"WEBP":
        ext = "webp"
    elif head[:3] in (b"GIF", b"BM8", b"8Bh"):
        ext = "gif" if head[:3] == b"GIF" else "bmp"
    else:
        ct = r.headers.get("content-type", "").split(";")[0].strip().lower()
        ext = CONTENT_EXT.get(ct)
        if not ext:
            raise ImageSearchError(f"候选图不是可识别图像（content-type={ct or '未知'}）")
    return r.content, ext
