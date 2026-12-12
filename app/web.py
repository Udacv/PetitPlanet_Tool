"""FastAPI 控制台，只绑 127.0.0.1。"""
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, PlainTextResponse

if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
    ROOT = Path(sys._MEIPASS)
else:
    ROOT = Path(__file__).resolve().parents[1]

STATIC = Path(__file__).resolve().parent / "static"

FIELDS = ("name", "tier", "utensil", "stamina", "effect", "dish_quality",
          "free_cooking", "slots", "aliases", "examples")

_route_proc = None
_route_stop_file = None


def create_app(ctx: dict, store, ferment, data_dir=None):
    app = FastAPI(title="星布谷地助手")
    if data_dir is None:
        data_dir = Path(ctx.get("data_dir") or (ROOT / "data"))
    else:
        data_dir = Path(data_dir)

    # ---------- 状态 ----------
    @app.get("/api/state")
    def state():
        now = time.time()
        cur = ctx.get("snap")
        return {
            "state": ctx.get("state"),
            "paused": ctx.get("paused"),
            "foreground": ctx.get("foreground", {}),
            "clock_suspect": ferment.clock_suspect,
            "current_recipe_id": ctx.get("current_recipe_id"),
            "snap": cur.as_dict() if cur else None,
            "ocr": ctx.get("ocr_stats"),
            "auto_eat": ctx.get("auto_eat", {}),
            "fishing": ctx.get("fishing", {}),
            "ferments": [
                {**j, "remaining_s": max(0.0, (j["ends_at"] or now) - now) if j["status"] == "active" else None}
                for j in store.get_ferments()
            ],
        }

    # ---------- 菜谱 ----------
    @app.get("/api/recipes")
    def list_recipes(tier: str | None = None):
        return store.get_recipes(tier)

    @app.get("/api/recipes/export")
    def export_recipes():
        return PlainTextResponse(store.export_yaml_text(),
                                 media_type="application/x-yaml",
                                 headers={"Content-Disposition": "attachment; filename=recipes.yaml"})

    @app.post("/api/recipes/import")
    async def import_recipes(body: dict):
        import tempfile
        import yaml
        text = body.get("yaml")
        if not text:
            raise HTTPException(400, "缺少 yaml 字段")
        recs = yaml.safe_load(text)
        if not isinstance(recs, list):
            raise HTTPException(400, "YAML 需为列表")
        for rec in recs:
            if not isinstance(rec, dict) or "name" not in rec or "tier" not in rec:
                raise HTTPException(400, "条目需含 name/tier")
            store.upsert_recipe(rec)
        ctx["yaml_dirty"] = True
        return {"imported": len(recs)}

    @app.get("/api/recipes/{rid}")
    def get_recipe(rid: str):
        rec = store.get_recipe(rid)
        if not rec:
            raise HTTPException(404, "菜谱不存在")
        return rec

    @app.put("/api/recipes/{rid}")
    async def update_recipe(rid: str, body: dict):
        fields = {k: v for k, v in body.items() if k in FIELDS}
        if not fields:
            raise HTTPException(400, "无可更新字段")
        rec = store.update_recipe_fields(rid, fields)
        if not rec:
            raise HTTPException(404, "菜谱不存在")
        return rec

    @app.post("/api/recipes/{rid}/verify")
    async def verify_recipe(rid: str, body: dict):
        store.set_verified(rid, bool(body.get("verified", True)))
        return {"ok": True}

    @app.delete("/api/recipes/{rid}")
    def delete_recipe(rid: str):
        store.delete_recipe(rid)
        return {"ok": True}

    # ---------- 配肥 ----------
    @app.post("/api/ferments")
    async def add_ferment(body: dict):
        dur = body.get("duration_s")
        if not isinstance(dur, (int, float)) or dur <= 0:
            raise HTTPException(400, "duration_s 需为正数")
        fid = ferment.manual_add(float(dur), note=body.get("note") or "手动添加")
        return {"id": fid}

    @app.post("/api/ferments/{fid}/cancel")
    def cancel_ferment(fid: int):
        ferment.cancel(fid)
        return {"ok": True}

    @app.delete("/api/ferments/{fid}")
    def delete_ferment(fid: int):
        store.delete_ferment(fid)
        return {"ok": True}

    # ---------- 钓鱼 ----------
    @app.post("/api/fishing/start")
    async def fishing_start(body: dict | None = None):
        mode = (body or {}).get("mode") or ctx["fishing"].get("mode") or "semi"
        if mode not in ("semi", "full"):
            raise HTTPException(400, "mode 需为 semi 或 full")
        ctx["fishing"]["mode"] = mode
        store.set_setting("fishing_mode", mode)
        ctl = ctx.get("fishing_controller")
        if ctl:
            ctl.start(mode)
        return {"ok": True, "mode": mode}

    @app.post("/api/fishing/stop")
    def fishing_stop():
        ctl = ctx.get("fishing_controller")
        if ctl:
            ctl.stop()
        return {"ok": True}

    @app.post("/api/fishing/estop")
    def fishing_estop():
        ctl = ctx.get("fishing_controller")
        if ctl:
            ctl.estop()
        return {"ok": True}

    @app.post("/api/fishing/mode")
    async def fishing_mode(body: dict):
        mode = str(body.get("mode", "observe"))
        if mode not in ("observe", "semi", "full"):
            raise HTTPException(400, "mode 需为 observe/semi/full")
        ctx["fishing"]["mode"] = mode
        store.set_setting("fishing_mode", mode)
        ctl = ctx.get("fishing_controller")
        if ctl:
            ctl.set_mode(mode)
        return {"ok": True, "mode": mode}

    @app.get("/api/fishing/stats")
    def fishing_stats():
        ctl = ctx.get("fishing_controller")
        return {
            "controller": ctl.stats() if ctl else None,
            "sessions": store.get_fishing_sessions(20),
            "catches": store.get_fishing_catches(limit=50),
            "route": _route_status(),
        }

    # ---------- 路线录制（三期，子进程零注入只读键盘） ----------
    @app.post("/api/fishing/route/start")
    def route_record_start():
        global _route_proc, _route_stop_file
        if _route_proc is not None and _route_proc.poll() is None:
            raise HTTPException(409, "录制已在运行")
        script = ROOT / "scripts" / "record_route.py"
        if not script.is_file():
            raise HTTPException(500, "找不到 scripts/record_route.py")
        tmp = data_dir / ".tmp"
        tmp.mkdir(parents=True, exist_ok=True)
        _route_stop_file = str(tmp / "route_record.stop")
        python = sys.executable if not getattr(sys, "frozen", False) \
            else (shutil.which("python") or "python")
        out = str(data_dir / "fishing" / "route.json")
        try:
            _route_proc = subprocess.Popen(
                [python, str(script), "--out", out,
                 "--stop-file", _route_stop_file])
        except Exception as e:
            raise HTTPException(500, f"启动录制失败: {e}")
        return {"ok": True}

    @app.post("/api/fishing/route/stop")
    def route_record_stop():
        global _route_proc, _route_stop_file
        if _route_stop_file:
            try:
                Path(_route_stop_file).write_text("stop", encoding="utf-8")
            except Exception as e:
                raise HTTPException(500, f"写入停止标记失败: {e}")
        return {"ok": True}

    def _route_status():
        running = _route_proc is not None and _route_proc.poll() is None
        return {"recording": running,
                "route_exists": (data_dir / "fishing" / "route.json").is_file()}

    # ---------- 调试 ----------
    @app.get("/api/debug")
    def debug():
        return {
            "ring": ctx.get("debug_ring", []),
            "ocr": ctx.get("ocr_stats"),
            "observations": store.get_observations(30),
        }

    # ---------- 设置 ----------
    @app.get("/api/settings")
    def get_settings():
        return store.get_settings()

    @app.put("/api/settings")
    async def put_settings(body: dict):
        for k, v in body.items():
            store.set_setting(k, v)
        if "paused_override" in body:
            ctx["paused_override"] = bool(body["paused_override"])
        if "auto_eat" in body:
            ctx["auto_eat_enabled"] = bool(body["auto_eat"])
        if "fishing_enabled" in body:
            ctx["fishing"]["enabled"] = bool(body["fishing_enabled"])
        if "fishing_mode" in body:
            mode = str(body["fishing_mode"])
            ctx["fishing"]["mode"] = mode
            ctl = ctx.get("fishing_controller")
            if ctl:
                ctl.set_mode(mode)
        if "fishing_max_attempts" in body:
            ctl = ctx.get("fishing_controller")
            if ctl:
                ctl.max_attempts = int(body["fishing_max_attempts"])
        if "fishing_max_catches" in body:
            ctl = ctx.get("fishing_controller")
            if ctl:
                ctl.catch_limit = int(body["fishing_max_catches"])
        if "fishing_max_minutes" in body:
            ctl = ctx.get("fishing_controller")
            if ctl:
                ctl.minute_limit = float(body["fishing_max_minutes"])
        if "fishing_mouse_mode" in body:
            ctl = ctx.get("fishing_controller")
            if ctl:
                ctl.mouse_mode = str(body["fishing_mouse_mode"] or "")
        if "overlay_rect" in body:
            r = body["overlay_rect"]
            if (isinstance(r, (list, tuple)) and len(r) == 4
                    and all(isinstance(v, (int, float)) for v in r)):
                x0, y0, x1, y1 = (int(v) for v in r)
                if 0 <= x0 < x1 <= 1920 and 0 <= y0 < y1 <= 1080:
                    ov = ctx.get("overlay")
                    ov and ov.signals.rect.emit((x0, y0, x1, y1))
        return store.get_settings()

    # ---------- 浮层预览 ----------
    @app.post("/api/preview")
    async def preview(body: dict):
        rid = body.get("id")
        if not rid:
            ctx["preview_id"] = None
            ctx.get("overlay") and ctx["overlay"].set_card(None)
            return {"ok": True}
        rec = store.get_recipe(rid)
        if not rec:
            raise HTTPException(404, "菜谱不存在")
        ctx["preview_id"] = rid
        ctx["overlay"].set_card(rec)
        return {"ok": True}

    # ---------- 静态 ----------
    @app.get("/")
    def index():
        return FileResponse(STATIC / "index.html")

    return app
