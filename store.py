"""运行记录与文章草稿的本地存储。"""
import json
import shutil
import time
from pathlib import Path


class RunStore:
    def __init__(self, base: Path):
        self.base = Path(base)
        self.base.mkdir(parents=True, exist_ok=True)

    # ---- meta ----
    def _meta_path(self, run_id: str) -> Path:
        return self.base / run_id / "meta.json"

    def delete_run(self, run_id: str) -> bool:
        """整目录删除一次 run（草稿、事件、配图一起走）。目录不存在返回 False。"""
        d = self.base / run_id
        if not d.is_dir():
            return False
        shutil.rmtree(d)
        return True

    def _write_meta(self, run_id: str, meta: dict) -> None:
        p = self._meta_path(run_id)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")

    def get_meta(self, run_id: str) -> dict | None:
        p = self._meta_path(run_id)
        if not p.exists():
            return None
        return json.loads(p.read_text(encoding="utf-8"))

    def list_runs(self) -> list[dict]:
        runs = []
        for d in self.base.iterdir():
            if not d.is_dir():
                continue
            meta = self.get_meta(d.name)
            if meta:
                runs.append(meta)
        runs.sort(key=lambda m: m.get("run_id", ""), reverse=True)
        return runs

    def set_status(self, run_id: str, status: str, error: str | None = None) -> None:
        meta = self.get_meta(run_id) or {}
        meta["status"] = status
        if error:
            meta["error"] = error
        self._write_meta(run_id, meta)

    # ---- events ----
    def append_event(self, run_id: str, event: dict) -> None:
        p = self.base / run_id / "events.jsonl"
        with p.open("a", encoding="utf-8") as f:
            f.write(json.dumps(event, ensure_ascii=False) + "\n")

    def read_events(self, run_id: str) -> list[dict]:
        p = self.base / run_id / "events.jsonl"
        if not p.exists():
            return []
        out = []
        for line in p.read_text(encoding="utf-8").splitlines():
            if line.strip():
                out.append(json.loads(line))
        return out

    # ---- runs ----
    def create_run(self, scenario: str = "finance") -> str:
        run_id = time.strftime("%Y%m%d-%H%M%S")
        d = self.base / run_id
        n = 1
        while d.exists():
            n += 1
            run_id = f"{time.strftime('%Y%m%d-%H%M%S')}-{n}"
            d = self.base / run_id
        d.mkdir(parents=True)
        (d / "events.jsonl").touch()
        self._write_meta(run_id, {
            "run_id": run_id,
            "status": "created",
            "scenario": scenario,
            "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "articles": [],
        })
        return run_id

    # ---- articles ----
    def save_articles(self, run_id: str, parsed: dict) -> None:
        meta = self.get_meta(run_id) or {}
        raw_path = self.base / run_id / "raw.txt"
        raw_path.write_text(parsed.get("raw") or "", encoding="utf-8")
        articles_meta = []
        prev = {a.get("idx"): a for a in meta.get("articles", [])}
        if parsed.get("ok"):
            arts_dir = self.base / run_id / "articles"
            arts_dir.mkdir(exist_ok=True)
            for art in parsed["articles"]:
                idx = art["idx"]
                fname = f"{idx:02d}.md"
                (arts_dir / fname).write_text(art["draft"], encoding="utf-8")
                entry = {
                    "idx": idx,
                    "topic": art["topic"],
                    "file": f"articles/{fname}",
                    "platform": art.get("platform", "legacy"),
                    "platform_name": art.get("platform_name", "初稿"),
                }
                if art.get("prompt"):
                    entry["prompt"] = art["prompt"]  # 工作流 prompt_* 文生图提示词
                old = prev.get(idx) or {}
                if old.get("image"):
                    entry["image"] = old["image"]  # 重解析不清掉已选定的配图
                    entry["image_at"] = old.get("image_at")
                if old.get("candidates"):
                    entry["candidates"] = old["candidates"]
                articles_meta.append(entry)
            meta["parsed_ok"] = True
            meta["parse_error"] = None
            meta["platforms"] = parsed.get("platforms", [])
            meta["assets"] = parsed.get("assets", [])  # 工作流 *_url 配图链接
        else:
            meta["parsed_ok"] = False
            meta["parse_error"] = parsed.get("error")
            meta["platforms"] = []
            meta["assets"] = []
        meta["articles"] = articles_meta
        meta["skipped"] = parsed.get("skipped", 0)  # 过滤掉的拒答数，留痕供归因
        meta["normalized"] = parsed.get("normalized", 0)  # 结构重排数，留痕供归因
        self._write_meta(run_id, meta)

    def read_article(self, run_id: str, idx: int) -> str:
        p = self.base / run_id / "articles" / f"{idx:02d}.md"
        if not p.exists():
            raise FileNotFoundError(f"文章不存在: {p}")
        return p.read_text(encoding="utf-8")

    def write_article(self, run_id: str, idx: int, content: str) -> None:
        p = self.base / run_id / "articles" / f"{idx:02d}.md"
        p.write_text(content, encoding="utf-8")

    # ---- 配图（文搜图候选 + 选定成图，全部落盘防外链防盗链/过期） ----
    def _entry(self, meta: dict, idx: int) -> dict | None:
        return next((a for a in meta.get("articles", []) if a.get("idx") == idx), None)

    def save_image(self, run_id: str, idx: int, data: bytes, ext: str = "png") -> str:
        d = self.base / run_id / "images"
        d.mkdir(parents=True, exist_ok=True)
        rel = f"images/{idx:02d}.{ext}"
        (self.base / run_id / rel).write_bytes(data)
        meta = self.get_meta(run_id) or {}
        a = self._entry(meta, idx)
        if a is not None:
            a["image"] = rel
            a["image_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
        self._write_meta(run_id, meta)
        return rel

    def read_image(self, run_id: str, idx: int) -> bytes:
        """按 meta 记录的路径读成图；兼容早期无 image 字段但文件为 png 的 run。"""
        meta = self.get_meta(run_id) or {}
        a = self._entry(meta, idx)
        if a and a.get("image"):
            p = self.base / run_id / a["image"]
            if p.exists():
                return p.read_bytes()
        p = self.base / run_id / "images" / f"{idx:02d}.png"
        if not p.exists():
            raise FileNotFoundError(f"成图不存在: idx={idx}")
        return p.read_bytes()

    def save_candidates(self, run_id: str, idx: int,
                        items: list[tuple[int, str, bytes, str]]) -> None:
        """items = [(choice, title, bytes, ext)]；覆盖式写入 cand 文件并记入 meta。"""
        d = self.base / run_id / "images"
        d.mkdir(parents=True, exist_ok=True)
        for f in d.glob(f"cand_{idx:02d}_*.*"):
            f.unlink()
        meta = self.get_meta(run_id) or {}
        cands = []
        for choice, title, data, ext in items:
            rel = f"images/cand_{idx:02d}_{choice}.{ext}"
            (self.base / run_id / rel).write_bytes(data)
            cands.append({"choice": choice, "title": title, "file": rel})
        a = self._entry(meta, idx)
        if a is not None:
            a["candidates"] = cands
        self._write_meta(run_id, meta)

    def read_candidate(self, run_id: str, idx: int, choice: int) -> dict:
        meta = self.get_meta(run_id) or {}
        a = self._entry(meta, idx) or {}
        c = next((x for x in a.get("candidates", []) if x.get("choice") == choice), None)
        if not c:
            raise FileNotFoundError(f"候选图不存在: idx={idx} choice={choice}")
        p = self.base / run_id / c["file"]
        if not p.exists():
            raise FileNotFoundError(f"候选文件缺失: {c['file']}")
        return {"data": p.read_bytes(), "file": c["file"], "title": c.get("title", "")}

    def adopt_candidate(self, run_id: str, idx: int, choice: int) -> str:
        """选定候选 → 复制为正式成图 images/NN.<ext>。"""
        import shutil
        c = self.read_candidate(run_id, idx, choice)
        ext = c["file"].rsplit(".", 1)[-1]
        return self.save_image(run_id, idx, c["data"], ext)
