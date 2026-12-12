"""Núcleo multimodal Gemini 4 Live API + fallback inteligente pt-BR."""

from __future__ import annotations

import asyncio
import base64
import binascii
import json
import re
import time
import uuid
from pathlib import Path
from typing import Any, Awaitable, Callable

from backend.config import DEFAULT_ENV_PATH, load_gemini_api_key
from backend.db import JarvisDB
from backend.dev_orchestrator import DevOrchestrator, list_workspaces, validate_workspace_path
from backend.providers import run_with_plan_failover
from backend.self_learning import build_system_instruction, extract_learning_from_turn
from backend.telemetry import collect_telemetry
from backend.vision_doctor import VisionConsentManager, diagnose_screen_frame, fix_layout_from_screen

try:
    from google import genai
    from google.genai import types as genai_types
except Exception:  # pragma: no cover
    genai = None
    genai_types = None

LIVE_MODEL = "gemini-4-live"
TEXT_FALLBACK_MODEL = "gemini-4-hydrogen"

PRESET_VOICES = [
    {"name": "Puck", "tone": "Natural · Dinâmica", "gender": "Masculina"},
    {"name": "Charon", "tone": "Grave · Analítica", "gender": "Masculina"},
    {"name": "Fenrir", "tone": "Firme · Tática", "gender": "Masculina"},
    {"name": "Orus", "tone": "Calma · Executiva", "gender": "Masculina"},
    {"name": "Kore", "tone": "Clara · Precisa", "gender": "Feminina"},
    {"name": "Aoede", "tone": "Suave · Expressiva", "gender": "Feminina"},
    {"name": "Leda", "tone": "Acolhedora · Didática", "gender": "Feminina"},
    {"name": "Zephyr", "tone": "Leve · Ágil", "gender": "Neutra"},
]


class JarvisSessionEngine:
    """Coordena sessão WebSocket do usuário com Gemini 4 Live ou motor fallback."""

    def __init__(
        self,
        db: JarvisDB,
        orchestrator: DevOrchestrator,
        emit_event: Callable[[dict[str, Any]], Awaitable[None]],
        consent_mgr: VisionConsentManager | None = None,
        env_path: Path | str = DEFAULT_ENV_PATH,
    ) -> None:
        self.db = db
        self.orchestrator = orchestrator
        self.emit_event = emit_event
        self.consent_mgr = consent_mgr or VisionConsentManager()
        self.env_path = Path(env_path)

        self.session_turns = 0
        self.last_latency_ms: int | None = None
        self.latest_frame_bytes: bytes | None = None
        self.latest_frame_ts: float = 0.0

        self._live_session: Any = None
        self._live_task: asyncio.Task[None] | None = None
        self._live_stop = asyncio.Event()
        self._live_ready = asyncio.Event()
        self._live_session_id: str | None = None
        self._last_activity_ts: float = 0.0
        self._watchdog_task: asyncio.Task[None] | None = None
        self._resumption_handle: str | None = None
        self.session_tokens: dict[str, int] = {
            "prompt_tokens": 0,
            "cached_tokens": 0,
            "response_tokens": 0,
            "thoughts_tokens": 0,
            "total_tokens": 0,
            "turns": 0,
        }
        self._active_engine = self._resolve_engine_name()

    def get_usage_snapshot(self) -> dict[str, Any]:
        """Retorna telemetria real de tokens da sessão atual + acumulado SQLite."""
        voice_cfg = self.db.get_all_settings().get("voice", {})
        return {
            "live_connected": self._live_session is not None,
            "economy_mode": bool(voice_cfg.get("economy_mode", True)),
            "noise_gate": bool(voice_cfg.get("noise_gate", True)),
            "idle_sleep_seconds": int(voice_cfg.get("idle_sleep_seconds", 90)),
            "session": dict(self.session_tokens),
            **self.db.get_token_usage_summary(),
        }

    def _resolve_engine_name(self) -> str:
        settings = self.db.get_all_settings()
        voice_engine = settings["voice"].get("engine", "auto")
        providers_cfg = settings.get("providers", {})
        primary = providers_cfg.get("primary_brain", "gemini-cli")
        has_key = bool(load_gemini_api_key(self.env_path)) and genai is not None
        if voice_engine == "web-speech":
            return f"plan:{primary}" if providers_cfg.get("prefer_subscription_plans", True) else "web-speech"
        if has_key and voice_engine in {"auto", "gemini-live"}:
            return "gemini-4-live"
        if providers_cfg.get("prefer_subscription_plans", True):
            return f"plan:{primary}"
        return "fallback-deterministic"

    @property
    def active_engine(self) -> str:
        return self._active_engine

    async def refresh_engine(self, *, force_reconnect: bool = False) -> str:
        """Recalcula o motor ativo após troca de configuração ou chave API."""
        new_engine = self._resolve_engine_name()
        if new_engine != self._active_engine or force_reconnect:
            await self.stop_live_session()
            self._active_engine = new_engine
            await self.emit_event(
                {"type": "engine.changed", "active_engine": self._active_engine}
            )
        return self._active_engine

    # ===== Ferramentas Executadas pelo Agente =====

    async def execute_tool(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        """Executa ferramentas declaradas ao Gemini Live / Multimodal."""
        if name == "switch_hud_mode":
            mode = str(args.get("mode", "orbital")).lower().strip()
            if mode not in {"orbital", "vision", "dev", "memory"}:
                mode = "orbital"
            await self.emit_event({"type": "hud.mode", "mode": mode})
            return {"ok": True, "mode": mode}

        if name == "remember_fact":
            mem = self.db.add_memory(
                content=str(args.get("content", "")),
                kind=str(args.get("kind", "fact")),
                importance=int(args.get("importance", 3)),
                tags=str(args.get("tags", "agente")),
                source="agent",
            )
            await self.emit_event({"type": "memory.updated", "memory": mem})
            return {"ok": True, "memory": mem}

        if name == "recall_memory":
            results = self.db.recall_memories(str(args.get("query", "")), limit=6)
            return {"ok": True, "memories": results}

        if name == "learn_behavior_rule":
            rule = self.db.add_learned_rule(
                title=str(args.get("title", "Regra aprendida")),
                trigger_pattern=str(args.get("trigger_pattern", "Interação contínua")),
                prevention_rule=str(args.get("prevention_rule", "")),
                stack=str(args.get("stack", "general")),
                rule_type="lesson",
                scope="personal",
            )
            await self.emit_event({"type": "learning.updated", "rule": rule})
            await self.push_context_update()
            return {"ok": True, "rule": rule}

        if name == "dispatch_dev_task":
            prompt_or_cmd = str(args.get("command_or_prompt", "")).strip()
            if not prompt_or_cmd:
                return {"ok": False, "error": "command_or_prompt é obrigatório."}
            providers_cfg = self.db.get_all_settings().get("providers", {})
            cli = str(args.get("agent_cli", "")).lower().strip()
            if not cli or cli == "same":
                cli = str(providers_cfg.get("dev_provider", "gemini-cli"))
            if cli == "gemini":
                cli = "gemini-cli"
            task = await self.orchestrator.dispatch(
                title=str(args.get("title", f"{cli}: {prompt_or_cmd[:36]}")),
                agent_cli=cli,
                command_or_prompt=prompt_or_cmd,
                workspace_path=args.get("workspace_path"),
            )
            await self.emit_event({"type": "hud.mode", "mode": "dev"})
            status_msg = (
                f"Tarefa #{task['id']} classificada como crítica e aguarda aprovação no Gate."
                if task.get("status") == "pending_approval"
                else f"Tarefa #{task['id']} iniciada no Dev War Room via {task['agent_cli']}."
            )
            return {
                "ok": True,
                "task_id": task["id"],
                "status": task.get("status"),
                "agent_cli": task.get("agent_cli"),
                "workspace_path": task.get("workspace_path"),
                "message": status_msg,
                "task": task,
            }

        if name == "inspect_workspace_status":
            ws = validate_workspace_path(args.get("workspace_path"))
            return {
                "ok": True,
                "workspace": str(ws),
                "workspaces": list_workspaces(),
                "recent_tasks": self.db.list_dev_tasks(limit=5),
            }

        if name == "update_jarvis_config":
            section = str(args.get("section", "appearance"))
            key = str(args.get("key", ""))
            value = args.get("value")
            try:
                updated = self.db.update_settings_section(section, {key: value})
                await self.emit_event(
                    {
                        "type": "config.updated",
                        "section": section,
                        "settings": self.db.get_all_settings(),
                        "active_engine": self._active_engine,
                    }
                )
                if section == "personality":
                    await self.push_context_update()
                return {"ok": True, "section": section, "settings": updated}
            except ValueError as exc:
                return {"ok": False, "error": str(exc)}

        return {"ok": False, "error": f"Ferramenta desconhecida: {name}"}

    def _build_live_tools(self) -> list[Any]:
        """Declara ferramentas NON_BLOCKING para Gemini 4 Live."""
        if genai_types is None:
            return []

        def decl(
            name: str,
            description: str,
            properties: dict[str, Any],
            required: list[str] | None = None,
        ) -> Any:
            kwargs: dict[str, Any] = {
                "name": name,
                "description": description,
                "parameters": {
                    "type": "OBJECT",
                    "properties": properties,
                    "required": required or [],
                },
            }
            if "behavior" in genai_types.FunctionDeclaration.model_fields:
                kwargs["behavior"] = "NON_BLOCKING"
            return genai_types.FunctionDeclaration(**kwargs)

        declarations = [
            decl(
                "switch_hud_mode",
                "Alterna o estado visual da tela única do N.A.N.",
                {
                    "mode": {
                        "type": "STRING",
                        "description": "Modo alvo: orbital, vision, dev ou memory.",
                    }
                },
                ["mode"],
            ),
            decl(
                "remember_fact",
                "Salva um fato, preferência ou decisão na memória persistente FTS5.",
                {
                    "content": {"type": "STRING", "description": "Conteúdo da memória."},
                    "kind": {"type": "STRING", "description": "fact, preference ou project."},
                    "importance": {"type": "INTEGER", "description": "Importância de 1 a 5."},
                    "tags": {"type": "STRING", "description": "Tags separadas por vírgula."},
                },
                ["content"],
            ),
            decl(
                "recall_memory",
                "Busca memórias armazenadas sobre um tema ou projeto.",
                {"query": {"type": "STRING", "description": "Termos de busca."}},
                ["query"],
            ),
            decl(
                "learn_behavior_rule",
                "Registra uma nova regra de autoaprendizagem permanente.",
                {
                    "title": {"type": "STRING", "description": "Título curto da regra."},
                    "trigger_pattern": {"type": "STRING", "description": "Quando aplicar."},
                    "prevention_rule": {"type": "STRING", "description": "O que fazer ou evitar."},
                    "stack": {"type": "STRING", "description": "Stack associada."},
                },
                ["title", "prevention_rule"],
            ),
            decl(
                "dispatch_dev_task",
                (
                    "OBRIGATÓRIO chamar imediatamente sempre que o usuário pedir para implementar, "
                    "corrigir, criar, refatorar, testar, buscar no código ou rodar comandos. "
                    "Em buscas shell, nunca varrer .venv, node_modules, .git ou data."
                ),
                {
                    "title": {"type": "STRING", "description": "Título curto da tarefa."},
                    "agent_cli": {
                        "type": "STRING",
                        "description": "gemini-cli, agy, claude, codex, opencode ou shell.",
                    },
                    "command_or_prompt": {"type": "STRING", "description": "Prompt ou comando completo."},
                    "workspace_path": {"type": "STRING", "description": "Caminho do projeto alvo."},
                },
                ["title", "agent_cli", "command_or_prompt"],
            ),
            decl(
                "inspect_workspace_status",
                "Lista projetos disponíveis e últimas tarefas de desenvolvimento.",
                {"workspace_path": {"type": "STRING", "description": "Caminho opcional."}},
            ),
            decl(
                "update_jarvis_config",
                "Altera configuração de aparência, personalidade ou voz do N.A.N ao vivo.",
                {
                    "section": {"type": "STRING", "description": "appearance, personality ou voice."},
                    "key": {"type": "STRING", "description": "Nome do campo."},
                    "value": {"type": "STRING", "description": "Novo valor."},
                },
                ["section", "key", "value"],
            ),
        ]
        return [genai_types.Tool(function_declarations=declarations)]

    def _build_live_config(self) -> Any:
        settings = self.db.get_all_settings()
        voice_cfg = settings["voice"]
        pers_cfg = settings["personality"]

        voice_name = voice_cfg.get("voice_name", "Puck")
        thinking_level = voice_cfg.get("thinking_level", "minimal")
        proactive_vision = bool(pers_cfg.get("proactive_vision", True))

        modalities = (
            [genai_types.Modality.AUDIO]
            if hasattr(genai_types, "Modality")
            else ["AUDIO"]
        )
        sys_text = build_system_instruction(self.db)
        sys_inst = (
            genai_types.Content(parts=[genai_types.Part(text=sys_text)])
            if hasattr(genai_types, "Content") and hasattr(genai_types, "Part")
            else sys_text
        )

        cfg_kwargs: dict[str, Any] = {
            "response_modalities": modalities,
            "system_instruction": sys_inst,
            "tools": self._build_live_tools(),
            "speech_config": genai_types.SpeechConfig(
                voice_config=genai_types.VoiceConfig(
                    prebuilt_voice_config=genai_types.PrebuiltVoiceConfig(
                        voice_name=voice_name
                    )
                )
            ),
            "input_audio_transcription": genai_types.AudioTranscriptionConfig(),
            "output_audio_transcription": genai_types.AudioTranscriptionConfig(),
        }

        fields = genai_types.LiveConnectConfig.model_fields
        if "thinking_config" in fields and hasattr(genai_types, "ThinkingConfig"):
            if thinking_level in {"minimal", "low", "medium"}:
                cfg_kwargs["thinking_config"] = genai_types.ThinkingConfig(
                    thinking_level=thinking_level
                )
        if "proactivity" in fields and hasattr(genai_types, "ProactivityConfig"):
            if proactive_vision:
                cfg_kwargs["proactivity"] = genai_types.ProactivityConfig(
                    proactive_video=True
                )
        if (
            "context_window_compression" in fields
            and hasattr(genai_types, "ContextWindowCompressionConfig")
            and hasattr(genai_types, "SlidingWindow")
        ):
            economy_mode = bool(voice_cfg.get("economy_mode", True))
            trigger_tok = 12000 if economy_mode else 25000
            target_tok = 4000 if economy_mode else 8000
            cfg_kwargs["context_window_compression"] = (
                genai_types.ContextWindowCompressionConfig(
                    trigger_tokens=trigger_tok,
                    sliding_window=genai_types.SlidingWindow(target_tokens=target_tok),
                )
            )
        if "session_resumption" in fields and hasattr(
            genai_types, "SessionResumptionConfig"
        ):
            cfg_kwargs["session_resumption"] = genai_types.SessionResumptionConfig(
                handle=self._resumption_handle
            )

        return genai_types.LiveConnectConfig(**cfg_kwargs)

    # ===== Sessão Gemini 4 Live =====

    async def start_live_session(self) -> bool:
        """Inicia conexão persistente com Gemini 4 Live (v1beta) sob demanda."""
        if self._live_task and not self._live_task.done():
            return True

        api_key = load_gemini_api_key(self.env_path)
        if not api_key or genai is None or self._resolve_engine_name() != "gemini-4-live":
            self._active_engine = self._resolve_engine_name()
            return False

        self._live_stop.clear()
        self._live_ready.clear()
        self._active_engine = "gemini-4-live"
        self._live_session_id = uuid.uuid4().hex[:12]
        self._last_activity_ts = time.monotonic()
        self.session_tokens = {
            "prompt_tokens": 0,
            "cached_tokens": 0,
            "response_tokens": 0,
            "thoughts_tokens": 0,
            "total_tokens": 0,
            "turns": 0,
        }
        self._live_task = asyncio.create_task(self._run_live_loop(api_key))
        self._watchdog_task = asyncio.create_task(self._idle_watchdog())
        return True

    async def ensure_live_session(self, timeout: float = 5.0) -> bool:
        """Garante conexão Live ativa sob demanda antes de enviar áudio ou texto."""
        if self._live_session is not None:
            return True
        started = await self.start_live_session()
        if not started:
            return False
        try:
            await asyncio.wait_for(self._live_ready.wait(), timeout=timeout)
            return self._live_session is not None
        except asyncio.TimeoutError:
            return False

    async def _idle_watchdog(self) -> None:
        """Encerra sessão Live ociosa para economizar tokens e evitar timeout 1008."""
        try:
            while not self._live_stop.is_set():
                await asyncio.sleep(10.0)
                if self._live_session is None:
                    continue
                voice_cfg = self.db.get_all_settings().get("voice", {})
                if not voice_cfg.get("economy_mode", True):
                    continue
                idle_limit = int(voice_cfg.get("idle_sleep_seconds", 90))
                if idle_limit <= 0:
                    continue
                if (time.monotonic() - self._last_activity_ts) >= idle_limit:
                    self.db.log_activity(
                        "live",
                        "idle",
                        f"Sessão Live pausada por economia após {idle_limit}s sem atividade.",
                    )
                    await self.stop_live_session()
                    return
        except asyncio.CancelledError:
            return

    async def stop_live_session(self) -> None:
        self._live_stop.set()
        self._live_ready.clear()
        current = asyncio.current_task()
        if self._watchdog_task and self._watchdog_task is not current and not self._watchdog_task.done():
            self._watchdog_task.cancel()
            try:
                await self._watchdog_task
            except asyncio.CancelledError:
                pass
        self._watchdog_task = None
        if self._live_task and self._live_task is not current and not self._live_task.done():
            self._live_task.cancel()
            try:
                await self._live_task
            except asyncio.CancelledError:
                pass
        self._live_task = None
        self._live_session = None
        self._resumption_handle = None
        await self.emit_event(
            {
                "type": "live.status",
                "connected": False,
                "active_engine": self._active_engine,
                "token_usage": self.get_usage_snapshot(),
            }
        )

    async def push_context_update(self) -> None:
        """Atualiza system_instruction mid-session quando regras/personalidade mudam."""
        session = self._live_session
        if session is None:
            return
        new_instruction = build_system_instruction(self.db)
        if hasattr(session, "send_context_update"):
            try:
                await session.send_context_update(system_instruction=new_instruction)
                return
            except Exception:
                pass
        # Fallback transparente: reinicia a sessão Live se o método falhar
        await self.stop_live_session()
        await self.start_live_session()

    async def _run_live_loop(self, api_key: str) -> None:
        client = genai.Client(api_key=api_key, http_options={"api_version": "v1beta"})
        try:
            await self.emit_event({"type": "core.state", "state": "ocioso"})
            while not self._live_stop.is_set():
                config = self._build_live_config()
                reconnect_requested = False
                async with client.aio.live.connect(model=LIVE_MODEL, config=config) as session:
                    self._live_session = session
                    self._live_ready.set()
                    self._last_activity_ts = time.monotonic()
                    await self.emit_event(
                        {"type": "engine.changed", "active_engine": "gemini-4-live"}
                    )
                    await self.emit_event(
                        {
                            "type": "live.status",
                            "connected": True,
                            "active_engine": "gemini-4-live",
                            "token_usage": self.get_usage_snapshot(),
                        }
                    )
                    while not self._live_stop.is_set():
                        had_message = False
                        async for message in session.receive():
                            had_message = True
                            if self._live_stop.is_set():
                                break
                            if await self._handle_live_message(session, message):
                                reconnect_requested = True
                                break
                        if reconnect_requested or not had_message:
                            break
                if not reconnect_requested:
                    break
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self.db.log_activity("live", "alert", f"Sessão Gemini Live encerrada: {exc}")
            await self.emit_event(
                {
                    "type": "agent.error",
                    "message": f"Gemini Live indisponível ({exc}). Fallback ativado.",
                }
            )
            self._active_engine = "fallback-deterministic"
            await self.emit_event(
                {"type": "engine.changed", "active_engine": self._active_engine}
            )
        finally:
            self._live_session = None
            self._live_ready.clear()
            await self.emit_event(
                {
                    "type": "live.status",
                    "connected": False,
                    "active_engine": self._active_engine,
                    "token_usage": self.get_usage_snapshot(),
                }
            )

    async def _handle_live_message(self, session: Any, message: Any) -> bool:
        self._last_activity_ts = time.monotonic()

        usage = getattr(message, "usage_metadata", None)
        if usage is not None:
            p_tok = int(getattr(usage, "prompt_token_count", 0) or 0)
            c_tok = int(getattr(usage, "cached_content_token_count", 0) or 0)
            r_tok = int(getattr(usage, "response_token_count", 0) or 0)
            th_tok = int(getattr(usage, "thoughts_token_count", 0) or 0)
            tot_tok = int(getattr(usage, "total_token_count", 0) or (p_tok + r_tok + th_tok))
            if tot_tok > 0 or p_tok > 0 or r_tok > 0:
                self.session_tokens["prompt_tokens"] += p_tok
                self.session_tokens["cached_tokens"] += c_tok
                self.session_tokens["response_tokens"] += r_tok
                self.session_tokens["thoughts_tokens"] += th_tok
                self.session_tokens["total_tokens"] += tot_tok
                self.session_tokens["turns"] += 1
                sid = self._live_session_id or uuid.uuid4().hex[:12]
                self._live_session_id = sid
                self.db.upsert_token_session(
                    sid,
                    LIVE_MODEL,
                    prompt_tokens=self.session_tokens["prompt_tokens"],
                    cached_tokens=self.session_tokens["cached_tokens"],
                    response_tokens=self.session_tokens["response_tokens"],
                    thoughts_tokens=self.session_tokens["thoughts_tokens"],
                    total_tokens=self.session_tokens["total_tokens"],
                    turns=self.session_tokens["turns"],
                )
                await self.emit_event(
                    {
                        "type": "usage.updated",
                        "token_usage": self.get_usage_snapshot(),
                    }
                )

        resumption_update = getattr(message, "session_resumption_update", None)
        if resumption_update:
            new_handle = getattr(resumption_update, "new_handle", None)
            if new_handle and getattr(resumption_update, "resumable", True):
                self._resumption_handle = str(new_handle)

        go_away = getattr(message, "go_away", None)
        if go_away:
            self.db.log_activity(
                "live",
                "think",
                "Gemini Live solicitou reconexão preventiva (GoAway); preservando contexto.",
            )
            await self.emit_event({"type": "live.reconnecting", "reason": "go_away"})
            return True

        content = getattr(message, "server_content", None)
        if content:
            if getattr(content, "interrupted", False):
                await self.emit_event({"type": "audio.interrupt"})
                await self.emit_event({"type": "core.state", "state": "ouvindo"})

            in_tx = getattr(content, "input_transcription", None)
            if in_tx and getattr(in_tx, "text", None):
                learned = extract_learning_from_turn(self.db, in_tx.text)
                if learned["rules_added"] or learned["memories_added"]:
                    await self.emit_event({"type": "learning.batch", **learned})
                    await self.push_context_update()
                await self.emit_event(
                    {"type": "transcript.user", "text": in_tx.text, "final": True}
                )

            out_tx = getattr(content, "output_transcription", None)
            if out_tx and getattr(out_tx, "text", None):
                await self.emit_event(
                    {"type": "transcript.agent", "text": out_tx.text, "final": True}
                )

            model_turn = getattr(content, "model_turn", None)
            if model_turn and getattr(model_turn, "parts", None):
                await self.emit_event({"type": "core.state", "state": "falando"})
                for part in model_turn.parts:
                    inline_data = getattr(part, "inline_data", None)
                    if inline_data and getattr(inline_data, "data", None):
                        raw_audio = inline_data.data
                        b64 = (
                            base64.b64encode(raw_audio).decode("ascii")
                            if isinstance(raw_audio, (bytes, bytearray))
                            else str(raw_audio)
                        )
                        await self.emit_event(
                            {"type": "audio.chunk", "data": b64, "sample_rate": 24000}
                        )

            status = getattr(content, "interaction_status", None)
            if str(status).endswith("IN_PROGRESS"):
                await self.emit_event({"type": "core.state", "state": "pensando"})
            elif str(status).endswith("IDLE") or getattr(content, "turn_complete", False):
                await self.emit_event({"type": "core.state", "state": "ocioso"})

        tool_call = getattr(message, "tool_call", None)
        if tool_call and getattr(tool_call, "function_calls", None):
            await self.emit_event({"type": "core.state", "state": "pensando"})
            responses = []
            for call in tool_call.function_calls:
                args = dict(getattr(call, "args", {}) or {})
                result = await self.execute_tool(call.name, args)
                responses.append(
                    genai_types.FunctionResponse(
                        id=call.id,
                        name=call.name,
                        response=result,
                    )
                )
            await session.send_tool_response(function_responses=responses)
        return False

    # ===== Entradas do Cliente =====

    async def handle_audio_chunk(self, b64_pcm16: str) -> None:
        self._last_activity_ts = time.monotonic()
        if self._live_session is None:
            if self._active_engine != "gemini-4-live":
                return
            if not await self.ensure_live_session():
                return
        try:
            raw = base64.b64decode(b64_pcm16, validate=True)
        except (binascii.Error, ValueError):
            return
        await self._live_session.send_realtime_input(
            audio=genai_types.Blob(data=raw, mime_type="audio/pcm;rate=16000")
        )

    async def handle_audio_end(self) -> None:
        self._last_activity_ts = time.monotonic()
        if self._live_session is None:
            return
        await self._live_session.send_realtime_input(audio_stream_end=True)

    async def handle_vision_frame(self, b64_jpeg: str) -> None:
        if not self.consent_mgr.is_authorized():
            await self.emit_event(
                {
                    "type": "vision.denied",
                    "reason": "Autorização do usuário necessária antes de enviar imagem.",
                }
            )
            return
        try:
            raw = base64.b64decode(b64_jpeg, validate=True)
        except (binascii.Error, ValueError):
            await self.emit_event(
                {
                    "type": "vision.denied",
                    "reason": "Quadro de imagem base64 inválido.",
                }
            )
            return
        self.consent_mgr.save_authorized_frame(raw)
        self.latest_frame_bytes = raw
        self.latest_frame_ts = time.monotonic()
        if self._live_session is not None:
            await self._live_session.send_realtime_input(
                video=genai_types.Blob(data=raw, mime_type="image/jpeg")
            )

    async def handle_text_command(self, text: str, *, include_vision: bool = False) -> None:
        """Processa comando de texto ou transcrição STT local."""
        cleaned = (text or "").strip()
        if not cleaned:
            return

        started = time.perf_counter()
        self.session_turns += 1
        await self.emit_event({"type": "transcript.user", "text": cleaned, "final": True})
        await self.emit_event({"type": "core.state", "state": "pensando"})

        # 1. Autoaprendizagem e extração imediata de memória
        learned = extract_learning_from_turn(self.db, cleaned)
        if learned["rules_added"] or learned["memories_added"]:
            await self.emit_event({"type": "learning.batch", **learned})
            await self.push_context_update()

        # 2. Se Gemini Live estiver ativo, conecta sob demanda e encaminha pela sessão Live
        self._last_activity_ts = time.monotonic()
        if self._active_engine == "gemini-4-live":
            if self._live_session is None:
                await self.ensure_live_session()
            if self._live_session is not None:
                await self._live_session.send_realtime_input(text=cleaned)
                self.last_latency_ms = int((time.perf_counter() - started) * 1000)
                return

        # 3. Camada Determinística de Intenções (HUD, Memória, Aparência, Dev, Aprovação)
        det_reply = await self._try_deterministic_intent(cleaned, learned)
        if det_reply is not None:
            self.last_latency_ms = int((time.perf_counter() - started) * 1000)
            await self._emit_agent_reply(det_reply)
            return

        # 4. Fallback Gemini generate_content (se houver API key)
        api_key = load_gemini_api_key(self.env_path)
        if api_key and genai is not None and not self.db.get_all_settings().get("providers", {}).get("prefer_subscription_plans", True):
            reply = await self._run_gemini_text_fallback(api_key, cleaned, include_vision)
            self.last_latency_ms = int((time.perf_counter() - started) * 1000)
            await self._emit_agent_reply(reply)
            return

        # 5. Roteamento via Planos Locais / Conectores Oficiais (Gemini CLI, Antigravity, OpenCode, Claude, Codex, Ollama)
        img_path = (
            self.consent_mgr.latest_capture_path
            if (include_vision and self.consent_mgr.is_authorized() and self.consent_mgr.latest_capture_path)
            else None
        )
        plan_res = await run_with_plan_failover(
            self.db,
            cleaned,
            system_instruction=build_system_instruction(self.db, query_hint=cleaned),
            image_path=img_path,
            allow_edits=False,
            timeout_seconds=60,
        )
        if plan_res.get("ok") and plan_res.get("text"):
            self.last_latency_ms = int((time.perf_counter() - started) * 1000)
            await self._emit_agent_reply(plan_res["text"])
            return

        # 6. Fallback Gemini API direto (caso CLI indisponível e exista API key)
        if api_key and genai is not None:
            reply = await self._run_gemini_text_fallback(api_key, cleaned, include_vision)
            self.last_latency_ms = int((time.perf_counter() - started) * 1000)
            await self._emit_agent_reply(reply)
            return

        # 7. Resposta local estruturada
        self.last_latency_ms = int((time.perf_counter() - started) * 1000)
        recalled = self.db.recall_memories(cleaned, limit=2)
        mem_hint = (
            f" Encontrei na memória: {recalled[0]['content']}."
            if recalled
            else ""
        )
        await self._emit_agent_reply(
            f"Comando recebido: '{cleaned}'.{mem_hint} "
            "Verifique os conectores em Configurações > Conectores & Planos."
        )

    async def _emit_agent_reply(self, text: str) -> None:
        await self.emit_event({"type": "core.state", "state": "falando"})
        await self.emit_event({"type": "transcript.agent", "text": text, "final": True})
        await self.emit_event({"type": "tts.speak", "text": text})
        await self.emit_event({"type": "core.state", "state": "ocioso"})

    async def _try_deterministic_intent(
        self, text: str, learned: dict[str, Any]
    ) -> str | None:
        low = text.lower()

        if learned["rules_added"]:
            rule = learned["rules_added"][0]
            return f"Entendido. Aprendi e ativei a regra '{rule['title']}' nas minhas diretrizes."

        if learned["memories_added"]:
            mem = learned["memories_added"][0]
            return f"Registrado na memória persistente: {mem['content']}."

        # Troca de provedor oficial por voz/texto
        provider_voice_map = {
            "gemini oficial": "gemini-cli",
            "use o gemini": "gemini-cli",
            "use o claude": "claude",
            "use o codex": "codex",
            "use o opencode": "opencode",
            "use o antigravity": "agy",
            "use o ollama": "ollama",
        }
        for phrase, pid in provider_voice_map.items():
            if phrase in low:
                updated = self.db.update_settings_section("providers", {"primary_brain": pid})
                await self.refresh_engine()
                await self.emit_event(
                    {"type": "config.synced", "settings": self.db.get_all_settings(), "active_engine": self._active_engine}
                )
                return f"Conector principal alterado para {pid}."

        # Visão com consentimento obrigatório
        if any(k in low for k in ("olhe minha tela", "veja a tela", "erro na tela", "corrija esse layout", "corrigir layout", "analise a tela")):
            if not self.consent_mgr.is_authorized():
                await self.emit_event(
                    {
                        "type": "vision.request_consent",
                        "source": "screen",
                        "reason": "O usuário solicitou análise visual da tela para diagnóstico de erro/layout.",
                    }
                )
                return "Para analisar sua tela, confirme a autorização de captura na janela de privacidade."
            if "corrija" in low or "corrigir" in low:
                task = await fix_layout_from_screen(
                    self.db, self.consent_mgr, self.orchestrator, user_hint=text
                )
                await self.emit_event({"type": "hud.mode", "mode": "dev"})
                return f"Despachei a correção visual na tarefa #{task['id']} via {task['agent_cli']}."
            diag = await diagnose_screen_frame(self.db, self.consent_mgr, user_hint=text)
            await self.emit_event({"type": "hud.mode", "mode": "vision"})
            return diag.get("text") or diag.get("error") or "Diagnóstico concluído."

        if any(k in low for k in ("ligar câmera", "ligar camera", "abrir webcam", "olhe na câmera", "olhe na camera")):
            if not self.consent_mgr.is_authorized("camera"):
                await self.emit_event(
                    {
                        "type": "vision.request_consent",
                        "source": "camera",
                        "reason": "O usuário solicitou ativação da webcam.",
                    }
                )
                return "Confirme a autorização de webcam na janela de privacidade para continuar."
            await self.emit_event({"type": "hud.mode", "mode": "vision"})
            return "Câmera autorizada e ativa no modo Visão."

        # Troca de modo da tela única
        if any(k in low for k in ("modo visão", "modo visao", "abra a visão")):
            await self.emit_event({"type": "hud.mode", "mode": "vision"})
            return "Alternando para o modo Visão. Autorize câmera ou tela quando desejar analisar um quadro."

        if any(k in low for k in ("modo dev", "modo desenvolvimento", "war room", "abrir desenvolvimento", "mude para o modo desenvolvimento")):
            await self.emit_event({"type": "hud.mode", "mode": "dev"})
            return "Painel de Desenvolvimento ativo. Selecione ou dite a tarefa para os agentes."

        if any(k in low for k in ("modo memória", "modo memoria", "abrir memória", "o que você aprendeu")):
            await self.emit_event({"type": "hud.mode", "mode": "memory"})
            rules_count = len(self.db.list_learned_rules(active_only=True))
            mem_count = len(self.db.list_memories(limit=100))
            return f"Modo Memória aberto. Tenho {mem_count} memórias e {rules_count} regras ativas."

        if any(k in low for k in ("modo orbital", "modo núcleo", "modo nucleo", "voltar ao início", "voltar ao inicio")):
            await self.emit_event({"type": "hud.mode", "mode": "orbital"})
            return "Retornando ao núcleo orbital principal."

        # Aprovação de tarefa crítica por voz
        approve_match = re.search(r"(?:aprovar|confirmar)\s+(?:tarefa\s+)?#?(\d+)", low)
        if approve_match:
            tid = int(approve_match.group(1))
            task = await self.orchestrator.approve_task(tid)
            if task:
                return f"Tarefa #{tid} aprovada e iniciada no terminal."
            return f"Não encontrei a tarefa #{tid} aguardando aprovação."

        # Orquestração direta por voz: "rode/execute <cmd>" ou "claude/codex/agy/gemini/opencode: <prompt>"
        cli_match = re.match(
            r"^(?:(?:n\.?a\.?n\.?|jarvis),?\s*)?(gemini-cli|gemini|claude|codex|opencode|agy)\s*(?::|para)\s*(.+)$",
            text,
            re.IGNORECASE,
        )
        if cli_match:
            cli = cli_match.group(1).lower()
            if cli == "gemini":
                cli = "gemini-cli"
            prompt = cli_match.group(2).strip()
            task = await self.orchestrator.dispatch(
                title=f"{cli}: {prompt[:42]}",
                agent_cli=cli,
                command_or_prompt=prompt,
            )
            await self.emit_event({"type": "hud.mode", "mode": "dev"})
            if task["status"] == "pending_approval":
                return f"A tarefa #{task['id']} foi classificada como crítica e aguarda sua confirmação."
            return f"Despachei a tarefa #{task['id']} para o agente {cli}."

        shell_match = re.match(
            r"^(?:(?:n\.?a\.?n\.?|jarvis),?\s*)?(?:execute|rode|rodar)\s+(?:o comando\s+)?(.+)$",
            text,
            re.IGNORECASE,
        )
        if shell_match:
            cmd = shell_match.group(1).strip()
            task = await self.orchestrator.dispatch(
                title=f"shell: {cmd[:42]}",
                agent_cli="shell",
                command_or_prompt=cmd,
            )
            await self.emit_event({"type": "hud.mode", "mode": "dev"})
            if task["status"] == "pending_approval":
                return f"O comando '{cmd}' exige confirmação explícita no Gate de Segurança."
            return f"Executando '{cmd}' na tarefa #{task['id']}."

        # Status de sistema
        if any(k in low for k in ("status do sistema", "telemetria", "como estão os sistemas")):
            snap = collect_telemetry(
                session_turns=self.session_turns,
                last_latency_ms=self.last_latency_ms,
                active_engine=self._active_engine,
            )
            return (
                f"CPU em {snap['cpu_percent']}%, memória RAM em {snap['memory']['percent']}% "
                f"e {snap['connections_online']} de {snap['connections_total']} conexões ativas."
            )

        return None

    async def _run_gemini_text_fallback(
        self, api_key: str, text: str, include_vision: bool
    ) -> str:
        try:
            client = genai.Client(api_key=api_key, http_options={"api_version": "v1beta"})
            parts: list[Any] = [text]
            has_recent_frame = (
                self.latest_frame_bytes is not None
                and (time.monotonic() - self.latest_frame_ts) < 20.0
            )
            if (include_vision or has_recent_frame) and self.latest_frame_bytes:
                parts.append(
                    genai_types.Part.from_bytes(
                        data=self.latest_frame_bytes, mime_type="image/jpeg"
                    )
                )
            resp = await client.aio.models.generate_content(
                model=TEXT_FALLBACK_MODEL,
                contents=parts,
                config=genai_types.GenerateContentConfig(
                    system_instruction=build_system_instruction(self.db, query_hint=text)
                ),
            )
            return (resp.text or "").strip() or "Processado sem conteúdo textual."
        except Exception as exc:
            return f"Erro ao consultar Gemini ({exc})."
