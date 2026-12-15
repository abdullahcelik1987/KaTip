"""FastAPI giriş noktası (yalnızca 127.0.0.1)."""
from __future__ import annotations

import asyncio
import logging
import shutil
import tempfile
import threading
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from fastapi import Body, FastAPI, File, Form, HTTPException, Query, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from . import __version__, ado_export, audio_capture, config, diarizer, llm_client, parquet_io, services, teams_capture, transcriber
from .db import db
from .session import session

log = logging.getLogger("meeting_assistant")


@asynccontextmanager
async def lifespan(app: FastAPI):
    config.ensure_dirs()
    db.connect()
    db.maybe_auto_backup(min_hours=24.0, max_keep=5)
    yield
    try:
        if session.state == "recording":
            session.stop()
    except Exception:
        pass
    db.close()


app = FastAPI(title="KâTip", version=__version__, lifespan=lifespan)

MAX_AUDIO_UPLOAD_BYTES = 500 * 1024 * 1024     # 500 MB
MAX_PARQUET_UPLOAD_BYTES = 100 * 1024 * 1024   # 100 MB


@app.middleware("http")
async def security_headers_middleware(request, call_next):
    resp = await call_next(request)
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("Referrer-Policy", "no-referrer")
    return resp


def bad_request(msg: str, code: int = 400):
    raise HTTPException(status_code=code, detail=msg)


@app.exception_handler(RuntimeError)
async def runtime_error_handler(_, exc: RuntimeError):
    return JSONResponse(status_code=409, content={"detail": str(exc)})


@app.exception_handler(ValueError)
async def value_error_handler(_, exc: ValueError):
    return JSONResponse(status_code=400, content={"detail": str(exc)})


# ============================================================ sistem
@app.get("/api/health")
def health() -> dict[str, Any]:
    return {"ok": True, "version": __version__, "fts": db.fts_available,
            "models": transcriber.list_models(), "diarizer": diarizer.is_available(), "state": session.state}


@app.get("/api/teams/status")
def teams_status() -> dict[str, Any]:
    return teams_capture.probe_teams_status()


# ============================================================ kayıt & STT
@app.get("/api/audio/devices")
def audio_devices() -> dict[str, Any]:
    cfg = config.load_config()
    devs = audio_capture.list_devices()
    devs["selected"] = {"mic": cfg["audio"]["mic_device"], "loopback": cfg["audio"]["loopback_device"]}
    return devs


@app.post("/api/recording/start")
def recording_start(body: dict = Body(default={})) -> dict[str, Any]:
    if body.get("mic_device") is not None or body.get("loopback_device") is not None:
        audio = {}
        for key in ("mic_device", "loopback_device"):
            if body.get(key) is not None:
                audio[key] = body[key]
        config.save_config({"audio": audio})
    mode = body.get("capture_mode") or "audio_only"
    return session.start(
        body.get("meeting_type") or "GENERAL",
        capture_mode=mode,
        participants=body.get("participants") or [],
        expected_speakers=body.get("expected_speakers"),
        pre_title=body.get("pre_title") or "",
        agenda=body.get("agenda") or "",
    )


@app.post("/api/recording/pause")
def recording_pause() -> dict[str, Any]:
    return session.pause()


@app.post("/api/recording/resume")
def recording_resume() -> dict[str, Any]:
    return session.resume()


@app.post("/api/recording/bookmark")
def recording_bookmark(body: dict = Body(default={})) -> dict[str, Any]:
    return session.bookmark(body.get("note") or "")


@app.post("/api/recording/stop")
def recording_stop() -> dict[str, Any]:
    return session.stop()


@app.post("/api/recording/reconnect")
def recording_reconnect() -> dict[str, Any]:
    return session.reconnect()


@app.get("/api/recording/status")
def recording_status() -> dict[str, Any]:
    st = session.status()
    if session.state == "idle":
        st["pending_draft"] = session.pending_draft()
    return st


@app.post("/api/recording/analyze")
def recording_analyze(body: dict = Body(default={})) -> dict[str, Any]:
    """İnceleme ekranında LLM analizini (opsiyonel olarak yeni toplantı tipiyle) yeniden dener."""
    mtype = body.get("meeting_type")
    if mtype and str(mtype).upper() in ("GENERAL", "DAILY"):
        session.meeting_type = str(mtype).upper()
    return session.analyze(background=True)


@app.post("/api/meetings/analyze-text")
def analyze_text(body: dict = Body(...)) -> dict[str, Any]:
    return session.analyze_text(
        body.get("text") or "",
        body.get("meeting_type") or "GENERAL",
        body.get("created_at") or None,
        pre_title=body.get("pre_title") or "",
        agenda=body.get("agenda") or "",
    )


@app.post("/api/meetings/analyze-audio")
async def analyze_audio(
    file: UploadFile = File(...),
    pre_title: str = Form(""),
    agenda: str = Form(""),
    expected_speakers: str = Form(""),
    meeting_type: str = Form("GENERAL"),
) -> dict[str, Any]:
    raw = await file.read(MAX_AUDIO_UPLOAD_BYTES + 1)
    if not raw:
        bad_request("Yüklenen ses dosyası boş.")
    if len(raw) > MAX_AUDIO_UPLOAD_BYTES:
        bad_request("Ses dosyası en fazla 500 MB olabilir.", 413)
    exp = int(expected_speakers) if expected_speakers.strip().isdigit() else None
    return session.analyze_audio_file(
        raw,
        filename=file.filename or "kayit.wav",
        pre_title=pre_title,
        agenda=agenda,
        expected_speakers=exp,
        meeting_type=meeting_type,
    )


_shutdown_evt = threading.Event()


@app.post("/api/system/prepare-shutdown")
def prepare_shutdown() -> dict[str, Any]:
    """Sistem tepsisinden çıkış yapıldığında açık tarayıcı pencerelerine kapanma sinyali gönderir."""
    _shutdown_evt.set()
    return {"ok": True}


@app.websocket("/ws/audio-levels")
async def ws_levels(ws: WebSocket):
    await ws.accept()
    last_rev = -1
    try:
        while True:
            if _shutdown_evt.is_set():
                await ws.send_json({"event": "shutdown"})
                await asyncio.sleep(0.15)
                break
            payload = session.levels()
            if payload.get("state") == "recording":
                rev = session.live_revision()
                if rev != last_rev:
                    entries, seg_count = session.live_entries_tail(limit=25)
                    payload["live_entries"] = entries
                    payload["segment_count"] = seg_count
                    payload["live_revision"] = rev
                    last_rev = rev
            else:
                last_rev = -1
            await ws.send_json(payload)
            await asyncio.sleep(0.15)
    except (WebSocketDisconnect, RuntimeError):
        pass
    except Exception:  # bağlantı kapanmış olabilir
        pass


# ============================================================ taslak & inceleme
@app.get("/api/draft")
def draft_info() -> dict[str, Any]:
    return {"draft": session.pending_draft()}


@app.post("/api/draft/recover")
def draft_recover(body: dict = Body(default={})) -> dict[str, Any]:
    return session.recover(reanalyze=bool(body.get("reanalyze")))


@app.delete("/api/meetings/draft")
def draft_delete() -> dict[str, Any]:
    session.discard()
    return {"ok": True}


@app.put("/api/meetings/draft/report")
def draft_update(body: dict = Body(...)) -> dict[str, Any]:
    """İnceleme ekranındaki düzenlemeleri taslağa yazar (çökme koruması)."""
    session.update_report(body.get("report") or {})
    return {"ok": True}


@app.post("/api/meetings/draft/remap-speakers")
def draft_remap_speakers(body: dict = Body(...)) -> dict[str, Any]:
    """İnceleme raporunda Konuşmacı A/B/... etiketlerini gerçek kişi isimlerine dönüştürür."""
    return session.remap_speakers(body.get("mapping") or {})


@app.post("/api/meetings/confirm")
def meetings_confirm(body: dict = Body(...)) -> dict[str, Any]:
    if session.state != "review":
        bad_request("Onaylanacak bir inceleme raporu yok.", 409)
    report = body.get("report") or {}
    cfg = config.load_config()
    save_transcript = bool(body.get("save_transcript", cfg["audio"].get("save_transcript", True)))
    payload = {
        **report,
        "meeting_uuid": session.meeting_uuid,
        "meeting_type": report.get("meeting_type") or session.meeting_type,
        "created_at": session.started_at,
        "duration_seconds": int(session.elapsed) if session.source != "text" else None,
        "bookmarks": session.bookmarks,
        "transcript": session.transcript(),
    }
    mid = services.save_meeting(db, payload, save_transcript=save_transcript)
    session.confirmed()
    return {"ok": True, "meeting_id": mid}


@app.post("/api/meetings/markdown")
def meetings_markdown(body: dict = Body(...)) -> dict[str, Any]:
    return {"markdown": llm_client.summary_markdown(body.get("report") or body)}


# ============================================================ hafıza
@app.get("/api/meetings/tree")
def meetings_tree(q: Optional[str] = None, tag: Optional[str] = None, meeting_type: Optional[str] = None,
                  include_archived: bool = True) -> dict[str, Any]:
    return {"tree": services.meeting_tree(db, include_archived=include_archived, q=q, tag=tag,
                                          meeting_type=meeting_type)}


@app.get("/api/search")
def search(q: Optional[str] = None, tag: Optional[str] = None, meeting_type: Optional[str] = None,
           year_month: Optional[str] = None, include_archived: bool = True) -> dict[str, Any]:
    return {"results": services.search_meetings(db, q, tag, meeting_type, year_month, include_archived),
            "fts": db.fts_available}


@app.get("/api/meetings/{mid}")
def meeting_get(mid: int) -> dict[str, Any]:
    m = services.get_meeting(db, mid)
    if not m:
        bad_request("Toplantı bulunamadı", 404)
    for t in m.get("todos") or []:
        t["ado_text"] = ado_export.ado_clipboard_text(t)
    return m


@app.patch("/api/meetings/{mid}")
def meeting_patch(mid: int, body: dict = Body(...)) -> dict[str, Any]:
    services.update_meeting_basic(db, mid, body)
    return services.get_meeting(db, mid) or {}


@app.delete("/api/meetings/{mid}")
def meeting_delete(mid: int) -> dict[str, Any]:
    services.delete_meetings(db, [mid])
    return {"ok": True}


@app.get("/api/meetings/{mid}/markdown")
def meeting_markdown(mid: int) -> dict[str, Any]:
    m = services.get_meeting(db, mid)
    if not m:
        bad_request("Toplantı bulunamadı", 404)
    return {"markdown": llm_client.summary_markdown(m), "html": llm_client.summary_html(m)}


@app.post("/api/meetings/format-minutes")
def format_minutes(body: dict = Body(...)) -> dict[str, Any]:
    """İnceleme ekranındaki düzenlenmiş rapordan anlık Markdown + HTML tutanak üretir."""
    return {"markdown": llm_client.summary_markdown(body), "html": llm_client.summary_html(body)}


@app.get("/api/backups")
def backups_list() -> dict[str, Any]:
    return {"backups": db.list_backups()}


@app.post("/api/backups/now")
def backups_now() -> dict[str, Any]:
    info = db.backup_database(max_keep=5)
    return {"ok": True, "backup": info, "backups": db.list_backups()}


@app.delete("/api/backups/{filename}")
def backups_delete(filename: str) -> dict[str, Any]:
    db.delete_backup(filename)
    return {"ok": True, "backups": db.list_backups()}


@app.post("/api/backups/{filename}/restore")
def backups_restore(filename: str) -> dict[str, Any]:
    if session.state in ("recording", "transcribing", "analyzing"):
        raise RuntimeError("Aktif kayıt veya analiz sürerken yedek geri yüklenemez.")
    res = db.restore_backup(filename)
    return {"ok": True, **res, "backups": db.list_backups()}


# ============================================================ aksiyonlar & daily
@app.get("/api/todos")
def todos_list(status: Optional[str] = None, q: Optional[str] = None, owner: Optional[str] = None,
               ado_state: Optional[str] = None, priority: Optional[str] = None) -> dict[str, Any]:
    items = services.list_todos(db, status=status, q=q, owner=owner, ado_state=ado_state, priority=priority)
    for t in items:
        t["ado_text"] = ado_export.ado_clipboard_text(t)
    return {"todos": items, "facets": services.todo_facets(db)}


@app.post("/api/todos")
def todos_create(body: dict = Body(...)) -> dict[str, Any]:
    return {"id": services.create_todo(db, body)}


@app.patch("/api/todos/{tid}")
def todos_patch(tid: int, body: dict = Body(...)) -> dict[str, Any]:
    services.update_todo(db, tid, body)
    return {"ok": True}


@app.delete("/api/todos/{tid}")
def todos_delete(tid: int) -> dict[str, Any]:
    services.delete_todo(db, tid)
    return {"ok": True}


def _ado_options(body: dict) -> dict[str, Any]:
    ado = config.load_config()["ado"]
    opts = {
        "area_path": body.get("area_path", ado["area_path"]),
        "iteration_path": body.get("iteration_path", ado["iteration_path"]),
        "work_item_type": ado.get("work_item_type") or "Product Backlog Item",
        "include_assigned_to": bool(body.get("include_assigned_to", ado["include_assigned_to"])),
        "default_tags": body.get("default_tags", ado["default_tags"]),
        "include_meeting_tags": bool(body.get("include_meeting_tags", ado["include_meeting_tags"])),
    }
    return opts


@app.post("/api/todos/ado-preview")
def todos_ado_preview(body: dict = Body(default={})) -> dict[str, Any]:
    """CSV üretmeden önce Area/Iteration doğrulaması ve önizleme."""
    opts = _ado_options(body)
    ids = [int(i) for i in body.get("ids") or []]
    todos = services.list_todos(db, status=None if ids else (body.get("status") or "OPEN"), ids=ids or None,
                                only_not_exported=bool(body.get("only_not_exported")))
    try:
        area = ado_export.normalize_path(opts["area_path"], "Area Path")
        iteration = ado_export.normalize_path(opts["iteration_path"], "Iteration Path")
    except ado_export.AdoExportError as exc:
        return {"ok": False, "error": str(exc), "count": len(todos)}
    return {"ok": True, "count": len(todos), "area_path": area, "iteration_path": iteration,
            "work_item_type": opts["work_item_type"],
            "sample": [{"title": t["title"], "tags": ado_export.build_tags(t, opts["default_tags"], opts["include_meeting_tags"]),
                        "owner": t.get("owner_name")} for t in todos[:5]]}


@app.post("/api/todos/export-ado-csv")
def todos_export_ado(body: dict = Body(default={})) -> Response:
    opts = _ado_options(body)
    ids = [int(i) for i in body.get("ids") or []]
    todos = services.list_todos(db, status=None if ids else (body.get("status") or "OPEN"), ids=ids or None,
                                only_not_exported=bool(body.get("only_not_exported")))
    try:
        csv_text = ado_export.build_csv(todos, **opts)
    except ado_export.AdoExportError as exc:
        bad_request(str(exc))
    if body.get("remember", True):
        saved_ado = {k: opts[k] for k in ("include_assigned_to", "default_tags", "include_meeting_tags")}
        saved_ado["area_path"] = ado_export.normalize_path(opts["area_path"], "Area Path")
        saved_ado["iteration_path"] = ado_export.normalize_path(opts["iteration_path"], "Iteration Path")
        saved_ado["close_after_export"] = bool(body.get("close_after_export", False))
        config.save_config({"ado": saved_ado})
    services.mark_todos_exported(db, [t["id"] for t in todos], close=bool(body.get("close_after_export", False)))
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = f"ado_pbi_import_{stamp}.csv"
    config.EXPORTS_DIR.mkdir(parents=True, exist_ok=True)
    (config.EXPORTS_DIR / filename).write_text(csv_text, encoding="utf-8", newline="")
    return Response(content=csv_text.encode("utf-8"), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"',
                             "X-Exported-Count": str(len(todos))})


# ============================================================ personalar
@app.get("/api/personas")
def personas() -> dict[str, Any]:
    return {"personas": services.list_personas(db)}


@app.post("/api/personas")
def personas_create(body: dict = Body(...)) -> dict[str, Any]:
    return {
        "id": services.create_persona(
            db,
            body.get("full_name") or "",
            body.get("role_or_team"),
            body.get("email"),
            body.get("aliases"),
        )
    }


@app.post("/api/personas/bulk")
def personas_bulk(body: dict = Body(...)) -> dict[str, Any]:
    return services.bulk_create_personas(db, body.get("text") or "")


@app.post("/api/personas/{pid}/merge")
def persona_merge(pid: int, body: dict = Body(...)) -> dict[str, Any]:
    target_id = body.get("target_id")
    if not target_id:
        bad_request("Hedef kişi (target_id) seçilmedi.")
    return services.merge_personas(db, pid, int(target_id))


@app.get("/api/personas/{pid}")
def persona_get(pid: int) -> dict[str, Any]:
    p = services.persona_detail(db, pid)
    if not p:
        bad_request("Kişi bulunamadı", 404)
    return p


@app.patch("/api/personas/{pid}")
def persona_patch(pid: int, body: dict = Body(...)) -> dict[str, Any]:
    services.update_persona(db, pid, body)
    return {"ok": True}


@app.delete("/api/personas/{pid}")
def persona_delete(pid: int) -> dict[str, Any]:
    services.delete_persona(db, pid)
    return {"ok": True}


@app.post("/api/personas/{pid}/notes")
def persona_add_note(pid: int, body: dict = Body(...)) -> dict[str, Any]:
    return {"id": services.add_persona_note(db, pid, body.get("note_text") or "")}


@app.delete("/api/persona-notes/{nid}")
def persona_delete_note(nid: int) -> dict[str, Any]:
    services.delete_persona_note(db, nid)
    return {"ok": True}


# ============================================================ parquet arşiv
@app.post("/api/archive/export")
def archive_export(body: dict = Body(...)) -> Response:
    try:
        path, count = parquet_io.export_parquet(
            db, scope=body.get("scope") or "meeting", meeting_id=body.get("meeting_id"),
            year_month=body.get("year_month"), year=body.get("year"),
            include_transcript=bool(body.get("include_transcript", True)),
            include_persona_notes=bool(body.get("include_persona_notes", True)),
            include_archived=bool(body.get("include_archived", True)), after=body.get("after") or "none")
    except parquet_io.ParquetError as exc:
        bad_request(str(exc))
    return FileResponse(path, media_type="application/octet-stream", filename=path.name,
                        headers={"X-Exported-Count": str(count), "X-Archive-Path": str(path)})


@app.post("/api/archive/import")
async def archive_import(file: UploadFile = File(...), overwrite: bool = Form(False)) -> dict[str, Any]:
    if not (file.filename or "").lower().endswith(".parquet"):
        bad_request("Yalnızca .parquet dosyaları içe aktarılabilir.")
    raw = await file.read(MAX_PARQUET_UPLOAD_BYTES + 1)
    if not raw:
        bad_request("Yüklenen Parquet dosyası boş.")
    if len(raw) > MAX_PARQUET_UPLOAD_BYTES:
        bad_request("Parquet dosyası en fazla 100 MB olabilir.", 413)
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(delete=False, suffix=".parquet", dir=config.DATA_DIR) as tmp:
        tmp.write(raw)
        tmp_path = Path(tmp.name)
    try:
        return parquet_io.import_parquet(db, tmp_path, overwrite=overwrite)
    except parquet_io.ParquetError as exc:
        bad_request(str(exc))
    finally:
        tmp_path.unlink(missing_ok=True)


# ============================================================ ayarlar
@app.get("/api/config")
def config_get() -> dict[str, Any]:
    cfg = config.load_config()
    return {"config": config.public_config(cfg), "profiles": config.LLM_PROFILES,
            "default_consent_text": config.DEFAULT_CONSENT_TEXT, "models": transcriber.list_models(),
            "fts": db.fts_available, "version": __version__}


@app.put("/api/config")
def config_put(body: dict = Body(...)) -> dict[str, Any]:
    body = dict(body)
    llm = dict(body.get("llm") or {})
    if "api_key" in llm and not llm["api_key"] and not llm.pop("clear_api_key", False):
        llm.pop("api_key")  # maskeli alan boş gönderildiyse mevcut anahtarı koru
    llm.pop("api_key_set", None); llm.pop("api_key_hint", None); llm.pop("clear_api_key", None)
    if llm:
        body["llm"] = llm
    elif "llm" in body:
        body.pop("llm")
    cfg = config.save_config(body)
    return {"config": config.public_config(cfg)}


@app.post("/api/config/llm-configs")
def config_llm_upsert(body: dict = Body(...)) -> dict[str, Any]:
    set_active = bool(body.get("set_active", False))
    entry = dict(body.get("config") or body)
    entry.pop("set_active", None)
    cfg, saved_id = config.upsert_llm_config(entry, set_active=set_active)
    return {"config": config.public_config(cfg), "saved_id": saved_id}


@app.post("/api/config/llm-configs/{cid}/activate")
def config_llm_activate(cid: str) -> dict[str, Any]:
    cfg = config.activate_llm_config(cid)
    return {"config": config.public_config(cfg)}


@app.delete("/api/config/llm-configs/{cid}")
def config_llm_delete(cid: str) -> dict[str, Any]:
    cfg = config.delete_llm_config(cid)
    return {"config": config.public_config(cfg)}


@app.post("/api/config/test-llm")
def config_test_llm(body: dict = Body(default={})) -> dict[str, Any]:
    cfg = config.load_config()
    cid = body.get("config_id")
    if cid:
        saved = next((c for c in cfg.get("llm_configs") or [] if c["id"] == cid), None)
        if saved:
            cfg["llm"] = {k: saved[k] for k in config.DEFAULT_CONFIG["llm"]}
    override = dict(body.get("llm") or {})
    if not override.get("api_key"):
        override.pop("api_key", None)
    cfg["llm"].update({k: v for k, v in override.items() if k in cfg["llm"]})
    try:
        return llm_client.test_connection(cfg)
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


@app.post("/api/system/factory-reset")
def factory_reset(body: dict = Body(...)) -> dict[str, Any]:
    if (body.get("confirm") or "").strip() != "SIFIRLA":
        bad_request("Onay metni hatalı. Devam etmek için SIFIRLA yazın.")
    if session.state in ("recording", "transcribing", "analyzing"):
        bad_request("Aktif kayıt/analiz sürerken sıfırlama yapılamaz.", 409)
    mode = body.get("mode") or "db"
    session.discard() if session.state != "idle" else session.drafts.clear()
    db.reset_files()
    if mode == "all":
        config.reset_config()
    return {"ok": True, "mode": mode}


# ============================================================ statik arayüz
app.mount("/", StaticFiles(directory=str(config.STATIC_DIR), html=True), name="static")
