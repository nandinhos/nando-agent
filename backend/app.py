"""Servidor FastAPI + WebSocket para o HUD de Tela Única do N.A.N."""

from __future__ import annotations

import asyncio
import base64
import binascii
import json
import time
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from backend.config import (
    DEFAULT_DB_PATH,
    DEFAULT_ENV_PATH,
    load_gemini_api_key,
    mask_secret,
    save_env_gemini_key,
    validate_gemini_api_key,
)
from backend.db import JarvisDB
from backend.dev_orchestrator import DevOrchestrator, list_workspaces
from backend.gemini_live import PRESET_VOICES, JarvisSessionEngine
from backend.providers import list_providers_status, run_provider_prompt
from backend.self_learning import build_system_instruction
from backend.telemetry import collect_telemetry
from backend.vision_doctor import (
    VISION_CAPTURES_DIR,
    VisionConsentManager,
    diagnose_screen_frame,
    fix_layout_from_screen,
)

FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"


class ConfigPatchPayload(BaseModel):
    appearance: dict[str, Any] | None = None
    personality: dict[str, Any] | None = None
    voice: dict[str, Any] | None = None
    providers: dict[str, Any] | None = None
    gemini_api_key: str | None = None


class VisionConsentPayload(BaseModel):
    source: str = "screen"
    scope: str = "snapshot"


class VisionDiagnosePayload(BaseModel):
    frame_b64: str | None = None
    hint: str = ""
    workspace_path: str | None = None
    provider_id: str = ""


class MemoryCreatePayload(BaseModel):
    content: str = Field(min_length=2)
    kind: str = "fact"
    tags: str = ""
    importance: int = Field(default=3, ge=1, le=5)


class RuleCreatePayload(BaseModel):
    title: str = Field(min_length=2)
    trigger_pattern: str = "Interação contínua"
    prevention_rule: str = Field(min_length=3)
    rule_type: str = "lesson"
    scope: str = "personal"
    stack: str = "general"


class RuleTogglePayload(BaseModel):
    active: bool


class DevDispatchPayload(BaseModel):
    title: str = Field(min_length=2)
    agent_cli: str = "shell"
    command_or_prompt: str = Field(min_length=1)
    workspace_path: str | None = None


def create_app(
    db_path: Path | str = DEFAULT_DB_PATH,
    env_path: Path | str = DEFAULT_ENV_PATH,
) -> FastAPI:
    """Factory do aplicativo FastAPI permitindo isolamento total em testes."""
    app = FastAPI(title="N.A.N Personal Agent", version="0.2.1")
    db = JarvisDB(db_path=db_path)
    resolved_env_path = Path(env_path)

    active_sockets: set[WebSocket] = set()

    async def broadcast(payload: dict[str, Any]) -> None:
        dead: list[WebSocket] = []
        for ws in list(active_sockets):
            try:
                await ws.send_json(payload)
            except Exception:
                dead.append(ws)
        for ws in dead:
            active_sockets.discard(ws)

    consent_mgr = VisionConsentManager(
        captures_dir=Path(db_path).parent / "vision_captures"
    )
    orchestrator = DevOrchestrator(db=db, emit_event=broadcast)
    engine = JarvisSessionEngine(
        db=db,
        orchestrator=orchestrator,
        emit_event=broadcast,
        consent_mgr=consent_mgr,
        env_path=resolved_env_path,
    )

    app.state.db = db
    app.state.consent_mgr = consent_mgr
    app.state.orchestrator = orchestrator
    app.state.engine = engine
    app.state.env_path = resolved_env_path

    def _decode_base64_or_400(raw_b64: str) -> bytes:
        try:
            return base64.b64decode(raw_b64, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise HTTPException(status_code=400, detail="Imagem base64 inválida.") from exc

    def _safe_config_response() -> dict[str, Any]:
        raw_key = load_gemini_api_key(resolved_env_path)
        return {
            "settings": db.get_all_settings(),
            "has_gemini_key": bool(raw_key),
            "gemini_key_masked": mask_secret(raw_key),
            "active_engine": engine.active_engine,
        }

    @app.get("/api/health")
    async def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "active_engine": engine.active_engine,
            "has_gemini_key": bool(load_gemini_api_key(resolved_env_path)),
        }

    @app.get("/api/config")
    async def get_config() -> dict[str, Any]:
        return _safe_config_response()

    @app.patch("/api/config")
    async def patch_config(payload: ConfigPatchPayload) -> dict[str, Any]:
        key_changed = payload.gemini_api_key is not None
        cleaned_key = (payload.gemini_api_key or "").strip() if key_changed else ""
        if key_changed:
            key_err = validate_gemini_api_key(cleaned_key)
            if key_err:
                raise HTTPException(status_code=400, detail=key_err)

        if payload.appearance is not None:
            db.update_settings_section("appearance", payload.appearance)
        if payload.personality is not None:
            db.update_settings_section("personality", payload.personality)
        if payload.voice is not None:
            db.update_settings_section("voice", payload.voice)
        if payload.providers is not None:
            db.update_settings_section("providers", payload.providers)

        if key_changed:
            save_env_gemini_key(cleaned_key, env_path=resolved_env_path)
            if cleaned_key:
                db.log_activity("security", "ok", "Credencial GEMINI_API_KEY atualizada com permissão 0600.")
            else:
                db.log_activity("security", "alert", "Credencial GEMINI_API_KEY removida do .env.")

        await engine.refresh_engine(force_reconnect=key_changed)
        if not key_changed:
            await engine.push_context_update()
        resp = _safe_config_response()
        await broadcast({"type": "config.synced", **resp})
        return resp

    @app.get("/api/providers")
    async def get_providers(include_models: int = 0) -> dict[str, Any]:
        items = await list_providers_status(include_opencode_models=bool(include_models))
        return {
            "items": items,
            "settings": db.get_all_settings().get("providers", {}),
        }

    @app.post("/api/providers/{provider_id}/test")
    async def test_provider(provider_id: str) -> dict[str, Any]:
        if provider_id == "gemini-live-api":
            raw_key = load_gemini_api_key(resolved_env_path)
            if not raw_key:
                return {
                    "ok": False,
                    "provider_used": "gemini-live-api",
                    "error": "GEMINI_API_KEY ausente.",
                }
            from backend.gemini_live import TEXT_FALLBACK_MODEL, genai

            if genai is None:
                return {
                    "ok": True,
                    "provider_used": "gemini-live-api",
                    "latency_ms": 0,
                    "text": "GEMINI_API_KEY configurada.",
                }
            started = time.perf_counter()
            try:
                client = genai.Client(api_key=raw_key, http_options={"api_version": "v1beta"})
                await asyncio.wait_for(
                    client.aio.models.get(model=TEXT_FALLBACK_MODEL), timeout=10.0
                )
                latency_ms = int((time.perf_counter() - started) * 1000)
                return {
                    "ok": True,
                    "provider_used": "gemini-live-api",
                    "latency_ms": latency_ms,
                    "text": "Chave válida — Gemini 4 Live pronto.",
                }
            except Exception as exc:
                latency_ms = int((time.perf_counter() - started) * 1000)
                err_msg = str(exc).replace(raw_key, "***")
                return {
                    "ok": False,
                    "provider_used": "gemini-live-api",
                    "latency_ms": latency_ms,
                    "error": err_msg or "Falha ao validar GEMINI_API_KEY.",
                }
        res = await run_provider_prompt(
            provider_id,
            "Responda apenas com a palavra OK.",
            allow_edits=False,
            timeout_seconds=25,
        )
        return res

    @app.get("/api/vision/status")
    async def vision_status() -> dict[str, Any]:
        return consent_mgr.status()

    @app.post("/api/vision/consent")
    async def vision_grant_consent(payload: VisionConsentPayload) -> dict[str, Any]:
        st = consent_mgr.grant(source=payload.source, scope=payload.scope)
        db.log_activity("vision", "ok", f"Autorização de visão concedida ({st['source']} / {st['scope']}).")
        await broadcast({"type": "vision.status", "status": st})
        return st

    @app.post("/api/vision/revoke")
    async def vision_revoke_consent() -> dict[str, Any]:
        st = consent_mgr.revoke()
        engine.latest_frame_bytes = None
        db.log_activity("vision", "alert", "Autorização de visão revogada e capturas descartadas.")
        await broadcast({"type": "vision.status", "status": st})
        return st

    @app.post("/api/vision/diagnose")
    async def vision_diagnose(payload: VisionDiagnosePayload) -> dict[str, Any]:
        if not consent_mgr.is_authorized():
            raise HTTPException(
                status_code=403,
                detail="Autorização explícita do usuário é obrigatória antes de analisar a tela.",
            )
        if payload.frame_b64:
            raw = _decode_base64_or_400(payload.frame_b64)
            consent_mgr.save_authorized_frame(raw)
        try:
            res = await diagnose_screen_frame(
                db,
                consent_mgr,
                user_hint=payload.hint,
                workspace_path=payload.workspace_path,
                provider_override=payload.provider_id,
            )
            return res
        except FileNotFoundError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.post("/api/vision/fix-layout")
    async def vision_fix_layout(payload: VisionDiagnosePayload) -> dict[str, Any]:
        if not consent_mgr.is_authorized():
            raise HTTPException(
                status_code=403,
                detail="Autorização explícita do usuário é obrigatória antes de corrigir layout pela tela.",
            )
        if payload.frame_b64:
            raw = _decode_base64_or_400(payload.frame_b64)
            consent_mgr.save_authorized_frame(raw)
        try:
            task = await fix_layout_from_screen(
                db,
                consent_mgr,
                orchestrator,
                user_hint=payload.hint,
                workspace_path=payload.workspace_path,
                provider_override=payload.provider_id,
            )
            return {"task": task, "pipeline": orchestrator.get_pipeline_summary()}
        except FileNotFoundError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.get("/api/voices")
    async def list_voices() -> dict[str, Any]:
        return {"voices": PRESET_VOICES}

    @app.get("/api/telemetry")
    async def telemetry() -> dict[str, Any]:
        return collect_telemetry(
            session_turns=engine.session_turns,
            last_latency_ms=engine.last_latency_ms,
            active_engine=engine.active_engine,
            token_usage=engine.get_usage_snapshot(),
        )

    @app.get("/api/usage")
    async def get_usage() -> dict[str, Any]:
        return engine.get_usage_snapshot()

    @app.get("/api/activity")
    async def get_activity() -> dict[str, Any]:
        return {"items": db.list_activity(limit=25)}

    @app.get("/api/memories")
    async def get_memories(q: str = "") -> dict[str, Any]:
        items = db.recall_memories(q, limit=50) if q.strip() else db.list_memories(limit=50)
        return {"items": items}

    @app.post("/api/memories")
    async def create_memory(payload: MemoryCreatePayload) -> dict[str, Any]:
        item = db.add_memory(
            content=payload.content,
            kind=payload.kind,
            tags=payload.tags,
            importance=payload.importance,
            source="manual",
        )
        db.log_activity("memory", "ok", f"Memória adicionada: {item['content'][:50]}")
        await broadcast({"type": "memory.updated", "memory": item})
        return {"item": item}

    @app.delete("/api/memories/{memory_id}")
    async def remove_memory(memory_id: int) -> dict[str, Any]:
        ok = db.delete_memory(memory_id)
        if not ok:
            raise HTTPException(status_code=404, detail="Memória não encontrada.")
        return {"deleted": True, "id": memory_id}

    @app.get("/api/rules")
    async def get_rules() -> dict[str, Any]:
        return {
            "items": db.list_learned_rules(active_only=False),
            "compiled_prompt_preview": build_system_instruction(db),
        }

    @app.post("/api/rules")
    async def create_rule(payload: RuleCreatePayload) -> dict[str, Any]:
        rule = db.add_learned_rule(
            title=payload.title,
            trigger_pattern=payload.trigger_pattern,
            prevention_rule=payload.prevention_rule,
            rule_type=payload.rule_type,
            scope=payload.scope,
            stack=payload.stack,
        )
        db.log_activity("learning", "think", f"Regra criada: {rule['title']}")
        await engine.push_context_update()
        await broadcast({"type": "learning.updated", "rule": rule})
        return {"item": rule}

    @app.patch("/api/rules/{rule_id}")
    async def toggle_rule(rule_id: int, payload: RuleTogglePayload) -> dict[str, Any]:
        updated = db.toggle_learned_rule(rule_id, payload.active)
        if not updated:
            raise HTTPException(status_code=404, detail="Regra não encontrada.")
        await engine.push_context_update()
        return {"item": updated}

    @app.delete("/api/rules/{rule_id}")
    async def remove_rule(rule_id: int) -> dict[str, Any]:
        ok = db.delete_learned_rule(rule_id)
        if not ok:
            raise HTTPException(status_code=404, detail="Regra não encontrada.")
        await engine.push_context_update()
        return {"deleted": True, "id": rule_id}

    @app.get("/api/memory/export-dev-memory")
    async def export_dev_memory() -> JSONResponse:
        bundle = db.export_dev_memory_bundle()
        return JSONResponse(content={"count": len(bundle), "items": bundle})

    @app.get("/api/dev/workspaces")
    async def get_workspaces() -> dict[str, Any]:
        return {"items": list_workspaces()}

    @app.get("/api/dev/tasks")
    async def get_dev_tasks() -> dict[str, Any]:
        return {
            "items": db.list_dev_tasks(limit=30),
            "pipeline": orchestrator.get_pipeline_summary(),
        }

    @app.post("/api/dev/dispatch")
    async def dispatch_dev(payload: DevDispatchPayload) -> dict[str, Any]:
        task = await orchestrator.dispatch(
            title=payload.title,
            agent_cli=payload.agent_cli,
            command_or_prompt=payload.command_or_prompt,
            workspace_path=payload.workspace_path,
        )
        return {
            "task": task,
            "pipeline": orchestrator.get_pipeline_summary(),
        }

    @app.post("/api/dev/tasks/{task_id}/approve")
    async def approve_dev_task(task_id: int) -> dict[str, Any]:
        task = await orchestrator.approve_task(task_id)
        if not task:
            raise HTTPException(status_code=404, detail="Tarefa não encontrada.")
        return {"task": task, "pipeline": orchestrator.get_pipeline_summary()}

    @app.post("/api/dev/tasks/{task_id}/cancel")
    async def cancel_dev_task(task_id: int) -> dict[str, Any]:
        task = await orchestrator.cancel_task(task_id)
        if not task:
            raise HTTPException(status_code=404, detail="Tarefa não encontrada.")
        return {"task": task, "pipeline": orchestrator.get_pipeline_summary()}

    @app.websocket("/ws")
    async def websocket_endpoint(websocket: WebSocket) -> None:
        await websocket.accept()
        active_sockets.add(websocket)

        await websocket.send_json(
            {
                "type": "session.ready",
                **_safe_config_response(),
                "vision_status": consent_mgr.status(),
                "telemetry": collect_telemetry(
                    session_turns=engine.session_turns,
                    last_latency_ms=engine.last_latency_ms,
                    active_engine=engine.active_engine,
                    token_usage=engine.get_usage_snapshot(),
                ),
                "activity": db.list_activity(limit=20),
                "tasks": db.list_dev_tasks(limit=20),
                "pipeline": orchestrator.get_pipeline_summary(),
            }
        )

        # Sessão Gemini Live conecta sob demanda (Lazy Live) ao falar ou enviar comando.

        try:
            while True:
                raw_msg = await websocket.receive_text()
                try:
                    data = json.loads(raw_msg)
                except json.JSONDecodeError:
                    continue

                msg_type = data.get("type", "")
                if msg_type == "audio.chunk":
                    await engine.handle_audio_chunk(data.get("data", ""))
                elif msg_type == "audio.end":
                    await engine.handle_audio_end()
                elif msg_type == "vision.frame":
                    await engine.handle_vision_frame(data.get("data", ""))
                elif msg_type == "text.command":
                    await engine.handle_text_command(
                        data.get("text", ""),
                        include_vision=bool(data.get("include_vision", False)),
                    )
                elif msg_type == "live.connect":
                    started = await engine.ensure_live_session()
                    await websocket.send_json(
                        {
                            "type": "live.status",
                            "connected": started,
                            "active_engine": engine.active_engine,
                            "token_usage": engine.get_usage_snapshot(),
                        }
                    )
                elif msg_type == "telemetry.ping":
                    await websocket.send_json(
                        {
                            "type": "telemetry.update",
                            "telemetry": collect_telemetry(
                                session_turns=engine.session_turns,
                                last_latency_ms=engine.last_latency_ms,
                                active_engine=engine.active_engine,
                                token_usage=engine.get_usage_snapshot(),
                            ),
                        }
                    )
        except WebSocketDisconnect:
            pass
        finally:
            active_sockets.discard(websocket)
            if not active_sockets:
                await engine.stop_live_session()

    if FRONTEND_DIR.exists():
        app.mount("/static", StaticFiles(directory=FRONTEND_DIR), name="static")

        @app.get("/")
        async def index() -> FileResponse:
            return FileResponse(FRONTEND_DIR / "index.html")

    return app


app = create_app()
