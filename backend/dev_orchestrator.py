"""Orquestrador de desenvolvimento por voz com classificação de risco e streaming."""

from __future__ import annotations

import asyncio
import os
import re
import signal
from pathlib import Path
from typing import Any, Awaitable, Callable

from backend.config import BASE_DIR, WORKSPACES_ROOT
from backend.db import JarvisDB
from backend.providers import build_provider_argv_and_env, discover_binary

ALLOWED_WORKSPACES_ROOT = WORKSPACES_ROOT

CRITICAL_PATTERNS: list[re.Pattern[str]] = [
    re.compile(r"\brm\s+-[a-z]*r[a-z]*f\b", re.IGNORECASE),
    re.compile(r"\brm\s+-[a-z]*f[a-z]*r\b", re.IGNORECASE),
    re.compile(r"\bgit\s+push\b", re.IGNORECASE),
    re.compile(r"\bgit\s+reset\s+--hard\b", re.IGNORECASE),
    re.compile(r"\bgit\s+clean\s+-[a-z]*f\b", re.IGNORECASE),
    re.compile(r"\bmigrate:fresh\b|\bdb:wipe\b", re.IGNORECASE),
    re.compile(r"\bDROP\s+(?:DATABASE|TABLE|SCHEMA)\b", re.IGNORECASE),
    re.compile(r"\bTRUNCATE\s+TABLE\b", re.IGNORECASE),
    re.compile(r"\bDELETE\s+FROM\b", re.IGNORECASE),
    re.compile(r"\bsudo\b|--force\b|\s-f\b", re.IGNORECASE),
]

def list_workspaces(root: Path = ALLOWED_WORKSPACES_ROOT) -> list[dict[str, Any]]:
    """Lista projetos de 1º nível no diretório de workspaces."""
    if not root.exists():
        return []
    items: list[dict[str, Any]] = []
    for entry in sorted(root.iterdir(), key=lambda p: p.name.lower()):
        if not entry.is_dir() or entry.name.startswith("."):
            continue
        stacks: list[str] = []
        if (entry / ".git").exists():
            stacks.append("git")
        if (entry / "pyproject.toml").exists() or (entry / "requirements.txt").exists():
            stacks.append("python")
        if (entry / "package.json").exists():
            stacks.append("node")
        if (entry / "composer.json").exists():
            stacks.append("php/laravel")
        items.append(
            {
                "name": entry.name,
                "path": str(entry),
                "stacks": stacks,
            }
        )
    return items


def validate_workspace_path(workspace_path: str | None) -> Path:
    """Garante que o workspace alvo existe e está dentro do diretório permitido."""
    default_ws = BASE_DIR
    if not workspace_path:
        return default_ws
    target = Path(workspace_path).resolve()
    if not target.exists() or not target.is_dir():
        return default_ws
    if target != ALLOWED_WORKSPACES_ROOT and ALLOWED_WORKSPACES_ROOT not in target.parents:
        return default_ws
    return target


def classify_risk(agent_cli: str, command_or_prompt: str) -> str:
    """Classifica o risco de execução: low, medium ou critical."""
    text = (command_or_prompt or "").strip()
    for pat in CRITICAL_PATTERNS:
        if pat.search(text):
            return "critical"
    if agent_cli in {"gemini-cli", "agy", "claude", "codex", "opencode"}:
        return "medium"
    return "low"


def build_argv(
    agent_cli: str,
    command_or_prompt: str,
    *,
    model: str = "",
    image_path: str | None = None,
    workspace_path: Path | None = None,
) -> tuple[list[str], dict[str, str]]:
    """Constrói argv e env seguros para execução sem interpolação em shell."""
    img = Path(image_path) if image_path else None
    return build_provider_argv_and_env(
        agent_cli,
        command_or_prompt,
        model=model,
        image_path=img,
        workspace_path=workspace_path,
        allow_edits=True,
    )


class DevOrchestrator:
    """Gerencia fila, aprovação de risco crítico e streaming de subprocessos."""

    def __init__(
        self,
        db: JarvisDB,
        emit_event: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
    ) -> None:
        self.db = db
        self.emit_event = emit_event
        self._processes: dict[int, asyncio.subprocess.Process] = {}
        self._tasks: dict[int, asyncio.Task[None]] = {}
        self.reconcile_orphaned_tasks()

    def reconcile_orphaned_tasks(self) -> int:
        """Marca tarefas que ficaram em running/queued após reinício do servidor como failed."""
        orphans = self.db.list_unfinished_dev_tasks()
        for task in orphans:
            tail = (task.get("output_tail") or "") + "\n[Interrompida: servidor reiniciado antes da conclusão]"
            self.db.update_dev_task(
                task["id"],
                status="failed",
                stage=4,
                exit_code=-1,
                output_tail=tail,
                finished=True,
            )
        if orphans:
            self.db.log_activity(
                "dev",
                "alert",
                f"{len(orphans)} tarefa(s) interrompida(s) marcada(s) como falha após reinício.",
            )
        return len(orphans)

    async def _emit(self, payload: dict[str, Any]) -> None:
        if self.emit_event is not None:
            await self.emit_event(payload)

    def get_pipeline_summary(self) -> list[dict[str, Any]]:
        """Deriva o estado dos 6 estágios do pipeline com base nas tarefas reais."""
        tasks = self.db.list_dev_tasks(limit=20)
        running = [t for t in tasks if t["status"] == "running"]
        failed = [t for t in tasks if t["status"] == "failed"]
        pending = [t for t in tasks if t["status"] == "pending_approval"]
        done = [t for t in tasks if t["status"] == "done"]

        has_any = len(tasks) > 0
        code_status = "run" if running else ("done" if done else "wait")
        test_status = "fail" if failed else ("done" if done else "wait")
        review_status = "review" if pending else ("done" if done and not running else "wait")

        return [
            {
                "num": "01",
                "name": "Briefing",
                "desc": "Escopo por voz ou texto",
                "status": "done" if has_any else "wait",
                "label": "PRONTO" if has_any else "AGUARDANDO",
            },
            {
                "num": "02",
                "name": "Planejamento",
                "desc": "Classificação de risco",
                "status": "done" if has_any else "wait",
                "label": "VALIDADO" if has_any else "AGUARDANDO",
            },
            {
                "num": "03",
                "name": "Código",
                "desc": f"{len(running)} agente(s) ativo(s)" if running else "CLIs prontos",
                "status": code_status,
                "label": "EXECUTANDO" if running else ("CONCLUÍDO" if done else "NA FILA"),
            },
            {
                "num": "04",
                "name": "Testes",
                "desc": f"{len(failed)} falha(s) recente(s)" if failed else "Suíte determinística",
                "status": test_status,
                "label": "FALHOU" if failed else ("VERIFICADO" if done else "NA FILA"),
            },
            {
                "num": "05",
                "name": "Revisão",
                "desc": f"{len(pending)} aprovação(ões)" if pending else "Gate de segurança",
                "status": review_status,
                "label": "APROVAÇÃO" if pending else ("APROVADO" if done else "NA FILA"),
            },
            {
                "num": "06",
                "name": "Deploy",
                "desc": "Entrega controlada",
                "status": "wait",
                "label": "BLOQUEADO",
            },
        ]

    async def dispatch(
        self,
        *,
        title: str,
        agent_cli: str,
        command_or_prompt: str,
        workspace_path: str | None = None,
        model: str = "",
        image_path: str | None = None,
        timeout_seconds: int = 180,
    ) -> dict[str, Any]:
        """Cria tarefa dev; bloqueia se risco crítico ou inicia execução em background."""
        ws = validate_workspace_path(workspace_path)
        providers_cfg = self.db.get_all_settings().get("providers", {})
        cli = (agent_cli or "").lower().strip()
        if not cli or cli == "same":
            cli = str(providers_cfg.get("dev_provider", "agy")).lower().strip()
        if cli == "gemini":
            cli = "gemini-cli"
        if not model:
            model = str(providers_cfg.get("provider_models", {}).get(cli, "") or "")
        risk = classify_risk(cli, command_or_prompt)

        bin_lookup = "gemini" if cli == "gemini-cli" else cli
        if cli != "shell" and discover_binary(bin_lookup) is None:
            task = self.db.create_dev_task(
                title=title,
                agent_cli=cli,
                workspace_path=str(ws),
                command_preview=command_or_prompt,
                status="failed",
                risk_level=risk,
                stage=3,
            )
            task = self.db.update_dev_task(
                task["id"],
                status="failed",
                exit_code=127,
                output_tail=f"CLI '{cli}' não encontrada no sistema.",
                finished=True,
            )
            await self._emit({"type": "dev.task_updated", "task": task})
            return task

        initial_status = "pending_approval" if risk == "critical" else "queued"
        task = self.db.create_dev_task(
            title=title,
            agent_cli=cli,
            workspace_path=str(ws),
            command_preview=command_or_prompt,
            status=initial_status,
            risk_level=risk,
            stage=5 if risk == "critical" else 3,
        )

        if risk == "critical":
            self.db.log_activity(
                "dev",
                "alert",
                f"Gate de segurança: tarefa #{task['id']} ({title}) aguarda aprovação.",
            )
            await self._emit({"type": "dev.approval_required", "task": task})
            await self._emit({"type": "dev.task_updated", "task": task})
            return task

        self._launch_background(
            task["id"],
            cli,
            command_or_prompt,
            ws,
            timeout_seconds,
            model=model,
            image_path=image_path,
        )
        return self.db.get_dev_task(task["id"]) or task

    async def approve_task(self, task_id: int, timeout_seconds: int = 180) -> dict[str, Any] | None:
        """Aprova e inicia uma tarefa que estava em pending_approval."""
        task = self.db.get_dev_task(task_id)
        if not task:
            return None
        if task["status"] != "pending_approval":
            return task
        ws = validate_workspace_path(task["workspace_path"])
        self.db.log_activity("dev", "ok", f"Tarefa #{task_id} aprovada pelo usuário.")
        self._launch_background(
            task_id, task["agent_cli"], task["command_preview"], ws, timeout_seconds
        )
        return self.db.get_dev_task(task_id)

    async def cancel_task(self, task_id: int) -> dict[str, Any] | None:
        """Cancela uma tarefa pendente ou encerra o process group em execução."""
        task = self.db.get_dev_task(task_id)
        if not task:
            return None
        proc = self._processes.get(task_id)
        if proc and proc.returncode is None:
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
        bg = self._tasks.get(task_id)
        if bg and not bg.done():
            bg.cancel()
        updated = self.db.update_dev_task(
            task_id,
            status="cancelled",
            exit_code=-15,
            output_tail=(task.get("output_tail") or "") + "\n[Execução cancelada pelo usuário]",
            finished=True,
        )
        self.db.log_activity("dev", "alert", f"Tarefa #{task_id} cancelada.")
        await self._emit({"type": "dev.task_updated", "task": updated})
        return updated

    def _launch_background(
        self,
        task_id: int,
        agent_cli: str,
        command_or_prompt: str,
        workspace: Path,
        timeout_seconds: int,
        *,
        model: str = "",
        image_path: str | None = None,
    ) -> None:
        async def runner() -> None:
            argv, proc_env = build_argv(
                agent_cli,
                command_or_prompt,
                model=model,
                image_path=image_path,
                workspace_path=workspace,
            )
            running_task = self.db.update_dev_task(task_id, status="running", stage=3)
            self.db.log_activity(
                "dev", "idle", f"Executando #{task_id} ({agent_cli}): {running_task['title']}"
            )
            await self._emit({"type": "dev.task_updated", "task": running_task})

            collected: list[str] = [f"$ {' '.join(argv)}\n"]
            await self._emit(
                {"type": "dev.terminal_chunk", "task_id": task_id, "chunk": collected[0]}
            )

            proc: asyncio.subprocess.Process | None = None
            try:
                proc = await asyncio.create_subprocess_exec(
                    *argv,
                    cwd=str(workspace),
                    stdin=asyncio.subprocess.DEVNULL,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.STDOUT,
                    env=proc_env,
                    start_new_session=True,
                )
                self._processes[task_id] = proc

                async def read_stream() -> None:
                    assert proc.stdout is not None
                    while True:
                        line = await proc.stdout.readline()
                        if not line:
                            break
                        decoded = line.decode("utf-8", errors="replace")
                        collected.append(decoded)
                        await self._emit(
                            {
                                "type": "dev.terminal_chunk",
                                "task_id": task_id,
                                "chunk": decoded,
                            }
                        )

                await asyncio.wait_for(read_stream(), timeout=timeout_seconds)
                exit_code = await proc.wait()
                final_status = "done" if exit_code == 0 else "failed"
                final_stage = 5 if exit_code == 0 else 4
                output_text = "".join(collected)
                if exit_code != 0 and any(
                    sig in output_text.lower()
                    for sig in ("ineligibletiererror", "unsupported_client")
                ):
                    hint_line = (
                        "\n[Aviso: gemini-cli foi descontinuado pelo Google para contas individuais. "
                        "Use o conector 'agy' (Antigravity) ou 'claude'.]\n"
                    )
                    collected.append(hint_line)
                    await self._emit(
                        {"type": "dev.terminal_chunk", "task_id": task_id, "chunk": hint_line}
                    )
                end_line = f"\n[Tarefa #{task_id} finalizada: {final_status} (exit={exit_code})]\n"
                collected.append(end_line)
                await self._emit(
                    {"type": "dev.terminal_chunk", "task_id": task_id, "chunk": end_line}
                )
                output_text = "".join(collected)
                updated = self.db.update_dev_task(
                    task_id,
                    status=final_status,
                    stage=final_stage,
                    exit_code=exit_code,
                    output_tail=output_text,
                    finished=True,
                )
                sev = "ok" if exit_code == 0 else "alert"
                self.db.log_activity(
                    "dev",
                    sev,
                    f"Tarefa #{task_id} finalizada ({final_status}, exit={exit_code}).",
                )
                await self._emit({"type": "dev.task_updated", "task": updated})
            except asyncio.TimeoutError:
                if proc and proc.returncode is None:
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                end_line = f"\n[Tarefa #{task_id} encerrada: Timeout após {timeout_seconds}s]\n"
                collected.append(end_line)
                await self._emit(
                    {"type": "dev.terminal_chunk", "task_id": task_id, "chunk": end_line}
                )
                output_text = "".join(collected)
                updated = self.db.update_dev_task(
                    task_id,
                    status="failed",
                    stage=4,
                    exit_code=-9,
                    output_tail=output_text,
                    finished=True,
                )
                self.db.log_activity(
                    "dev",
                    "alert",
                    f"Tarefa #{task_id} encerrada por timeout ({timeout_seconds}s).",
                )
                await self._emit({"type": "dev.task_updated", "task": updated})
            except asyncio.CancelledError:
                if proc and proc.returncode is None:
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                raise
            except Exception as exc:
                end_line = f"\n[Tarefa #{task_id} erro: {exc}]\n"
                collected.append(end_line)
                await self._emit(
                    {"type": "dev.terminal_chunk", "task_id": task_id, "chunk": end_line}
                )
                output_text = "".join(collected)
                updated = self.db.update_dev_task(
                    task_id,
                    status="failed",
                    stage=4,
                    exit_code=1,
                    output_tail=output_text,
                    finished=True,
                )
                await self._emit({"type": "dev.task_updated", "task": updated})
            finally:
                self._processes.pop(task_id, None)
                self._tasks.pop(task_id, None)

        self._tasks[task_id] = asyncio.create_task(runner())
