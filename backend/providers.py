"""Central de conectores de provedores e planos locais do N.A.N."""

from __future__ import annotations

import asyncio
import base64
import os
import re
import shutil
import signal
import time
from pathlib import Path
from typing import Any

import httpx

from backend.config import BASE_DIR, load_gemini_api_key
from backend.db import JarvisDB

ANSI_RE = re.compile(r"\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])")
QUOTA_ERROR_PATTERNS = (
    "429",
    "rate limit",
    "rate_limit",
    "quota",
    "resource_exhausted",
    "too many requests",
    "limit reached",
    "overloaded",
)

_OPENCODE_MODELS_CACHE: tuple[float, list[str]] = (0.0, [])


def strip_ansi(text: str) -> str:
    """Remove sequências de escape ANSI da saída de terminais."""
    return ANSI_RE.sub("", text or "").strip()


def discover_binary(name: str) -> str | None:
    """Descobre binário no PATH ou nos diretórios locais conhecidos do usuário."""
    found = shutil.which(name)
    if found:
        return found

    home = Path.home()
    candidates: list[Path] = [
        home / ".local" / "bin" / name,
        home / ".opencode" / "bin" / name,
        home / ".bun" / "bin" / name,
        Path("/usr/local/bin") / name,
    ]

    nvm_root = home / ".nvm" / "versions" / "node"
    if nvm_root.exists():
        # Ordena versões do Node da mais recente para a mais antiga
        node_dirs = sorted(nvm_root.iterdir(), key=lambda p: p.name, reverse=True)
        for node_dir in node_dirs:
            candidates.append(node_dir / "bin" / name)

    for candidate in candidates:
        if candidate.exists() and os.access(candidate, os.X_OK):
            return str(candidate)
    return None


def _auth_detected(provider_id: str) -> bool:
    home = Path.home()
    if provider_id == "gemini-cli":
        return (home / ".gemini").exists() or bool(load_gemini_api_key())
    if provider_id == "agy":
        return (home / ".gemini").exists()
    if provider_id == "claude":
        return (home / ".claude").exists()
    if provider_id == "codex":
        return (home / ".codex").exists()
    if provider_id == "opencode":
        return (home / ".config" / "opencode").exists() or (
            home / ".local" / "share" / "opencode"
        ).exists()
    if provider_id == "gemini-live-api":
        return bool(load_gemini_api_key())
    if provider_id == "ollama":
        return discover_binary("ollama") is not None
    return False


PROVIDER_CATALOG: list[dict[str, Any]] = [
    {
        "id": "gemini-cli",
        "label": "Gemini CLI Oficial",
        "bin": "gemini",
        "plan_badge": "Plano Oficial Principal",
        "supports_vision": True,
        "default_models": ["", "gemini-4-neon", "gemini-4-hydrogen", "gemini-4-carbon"],
    },
    {
        "id": "agy",
        "label": "Google Antigravity (agy)",
        "bin": "agy",
        "plan_badge": "Plano Assinatura Local",
        "supports_vision": True,
        "default_models": [
            "",
            "gemini-4-neon-high",
            "gemini-4-carbon-high",
            "gemini-4-hydrogen-high",
        ],
    },
    {
        "id": "claude",
        "label": "Claude Code",
        "bin": "claude",
        "plan_badge": "Plano Assinatura Local",
        "supports_vision": True,
        "default_models": ["sonnet", "opus", "haiku"],
    },
    {
        "id": "codex",
        "label": "OpenAI Codex CLI",
        "bin": "codex",
        "plan_badge": "Plano Assinatura Local",
        "supports_vision": True,
        "default_models": ["", "o3", "gpt-5"],
    },
    {
        "id": "opencode",
        "label": "OpenCode",
        "bin": "opencode",
        "plan_badge": "Plano Assinatura Local",
        "supports_vision": True,
        "default_models": [
            "opencode/gemini-4-carbon",
            "opencode/claude-sonnet-5-5",
            "opencode/deepseek-v4-pro",
        ],
    },
    {
        "id": "gemini-live-api",
        "label": "Gemini 4 Live API (Voz WebSocket)",
        "bin": None,
        "plan_badge": "Chave API",
        "supports_vision": True,
        "default_models": ["gemini-4-live"],
    },
    {
        "id": "ollama",
        "label": "Ollama Local",
        "bin": "ollama",
        "plan_badge": "Local Offline",
        "supports_vision": True,
        "default_models": [
            "",
            "gemini-4-neon-high",
            "gemini-4-carbon-high",
            "gemini-4-hydrogen-high",
        ],
    },
]


async def list_opencode_models() -> list[str]:
    """Lista modelos disponíveis no OpenCode com cache de 60s."""
    global _OPENCODE_MODELS_CACHE
    now = time.monotonic()
    cached_at, cached_models = _OPENCODE_MODELS_CACHE
    if cached_models and (now - cached_at) < 60.0:
        return cached_models

    opencode_bin = discover_binary("opencode")
    if not opencode_bin:
        return []

    env = os.environ.copy()
    env["PATH"] = f"{Path(opencode_bin).parent}:{env.get('PATH', '')}"
    proc: asyncio.subprocess.Process | None = None
    try:
        proc = await asyncio.create_subprocess_exec(
            opencode_bin,
            "models",
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
            start_new_session=True,
        )
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=5.0)
        lines = [
            line.strip()
            for line in strip_ansi(stdout.decode("utf-8", errors="replace")).splitlines()
            if line.strip() and "/" in line
        ]
        _OPENCODE_MODELS_CACHE = (now, lines[:80])
        return _OPENCODE_MODELS_CACHE[1]
    except Exception:
        if proc and proc.returncode is None:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        return cached_models


async def list_providers_status(include_opencode_models: bool = False) -> list[dict[str, Any]]:
    """Retorna status OBSERVED de todos os conectores configuráveis."""
    opencode_models: list[str] = []
    if include_opencode_models:
        opencode_models = await list_opencode_models()

    result: list[dict[str, Any]] = []
    for item in PROVIDER_CATALOG:
        pid = item["id"]
        bin_name = item["bin"]
        binary_path = discover_binary(bin_name) if bin_name else None
        if pid == "gemini-live-api":
            available = bool(load_gemini_api_key())
        else:
            available = binary_path is not None

        models = list(item["default_models"])
        if pid == "opencode" and opencode_models:
            models = opencode_models

        result.append(
            {
                "id": pid,
                "label": item["label"],
                "plan_badge": item["plan_badge"],
                "available": available,
                "binary_path": binary_path,
                "auth_detected": _auth_detected(pid),
                "supports_vision": item["supports_vision"],
                "default_models": models,
            }
        )
    return result


def build_provider_argv_and_env(
    provider_id: str,
    prompt: str,
    *,
    system_instruction: str = "",
    model: str = "",
    image_path: Path | None = None,
    workspace_path: Path | None = None,
    allow_edits: bool = False,
) -> tuple[list[str], dict[str, str]]:
    """Constrói argv não-interativo e env com PATH isolado para o conector."""
    pid = provider_id.lower().strip()
    if pid == "gemini":
        pid = "gemini-cli"
    ws = workspace_path or BASE_DIR
    env = os.environ.copy()

    full_prompt = prompt
    if system_instruction and pid in {"gemini-cli", "agy", "codex", "opencode"}:
        full_prompt = f"[Diretrizes do Sistema]\n{system_instruction}\n\n[Solicitação]\n{prompt}"

    img_ref = f"Analise a imagem capturada em {image_path}\n\n{full_prompt}" if image_path else full_prompt

    if pid == "gemini-cli":
        binary = discover_binary("gemini")
        if not binary:
            raise FileNotFoundError("Binário 'gemini' não encontrado no sistema.")
        env["PATH"] = f"{Path(binary).parent}:{env.get('PATH', '')}"
        argv = [binary]
        if image_path:
            argv.extend(["--include-directories", str(image_path.parent)])
        argv.extend(["--approval-mode", "auto_edit" if allow_edits else "plan"])
        if model:
            argv.extend(["-m", model])
        argv.extend(["-p", img_ref])
        return argv, env

    if pid == "agy":
        binary = discover_binary("agy")
        if not binary:
            raise FileNotFoundError("Binário 'agy' não encontrado no sistema.")
        env["PATH"] = f"{Path(binary).parent}:{env.get('PATH', '')}"
        argv = [binary]
        if image_path:
            argv.extend(["--add-dir", str(image_path.parent)])
        argv.extend(["--mode", "accept-edits" if allow_edits else "plan"])
        if model:
            argv.extend(["--model", model])
        argv.extend(["--print", img_ref])
        return argv, env

    if pid == "claude":
        binary = discover_binary("claude")
        if not binary:
            raise FileNotFoundError("Binário 'claude' não encontrado no sistema.")
        env["PATH"] = f"{Path(binary).parent}:{env.get('PATH', '')}"
        argv = [
            binary,
            "-p",
            img_ref,
            "--permission-mode",
            "acceptEdits" if allow_edits else "plan",
        ]
        if model:
            argv.extend(["--model", model])
        if system_instruction:
            argv.extend(["--append-system-prompt", system_instruction])
        if image_path:
            argv.extend(["--add-dir", str(image_path.parent)])
        if not allow_edits and image_path:
            argv.extend(["--allowedTools", "Read"])
        return argv, env

    if pid == "codex":
        binary = discover_binary("codex")
        if not binary:
            raise FileNotFoundError("Binário 'codex' não encontrado no sistema.")
        env["PATH"] = f"{Path(binary).parent}:{env.get('PATH', '')}"
        argv = [binary, "exec", "-s", "workspace-write" if allow_edits else "read-only"]
        if model:
            argv.extend(["-m", model])
        if image_path:
            argv.extend(["-i", str(image_path)])
        argv.extend(["-C", str(ws), full_prompt])
        return argv, env

    if pid == "opencode":
        binary = discover_binary("opencode")
        if not binary:
            raise FileNotFoundError("Binário 'opencode' não encontrado no sistema.")
        env["PATH"] = f"{Path(binary).parent}:{env.get('PATH', '')}"
        argv = [binary, "run"]
        if model:
            argv.extend(["-m", model])
        if image_path:
            argv.extend(["-f", str(image_path)])
        argv.extend(["--dir", str(ws), full_prompt])
        return argv, env

    if pid == "shell":
        return ["bash", "-lc", prompt], env

    raise ValueError(f"Provedor não suportado para CLI: {provider_id}")


async def _run_ollama_prompt(
    prompt: str,
    *,
    system_instruction: str = "",
    model: str = "",
    image_path: Path | None = None,
    timeout_seconds: int = 45,
) -> dict[str, Any]:
    started = time.perf_counter()
    try:
        async with httpx.AsyncClient(timeout=float(timeout_seconds)) as client:
            chosen_model = model
            if not chosen_model:
                tags_resp = await client.get("http://127.0.0.1:11434/api/tags")
                if tags_resp.status_code != 200:
                    return {"ok": False, "error": "Ollama indisponível.", "quota_error": False}
                models = tags_resp.json().get("models", [])
                if not models:
                    return {"ok": False, "error": "Nenhum modelo no Ollama.", "quota_error": False}
                chosen_model = models[0]["name"]

            user_msg: dict[str, Any] = {"role": "user", "content": prompt}
            if image_path and image_path.exists():
                user_msg["images"] = [
                    base64.b64encode(image_path.read_bytes()).decode("ascii")
                ]

            messages = []
            if system_instruction:
                messages.append({"role": "system", "content": system_instruction})
            messages.append(user_msg)

            resp = await client.post(
                "http://127.0.0.1:11434/api/chat",
                json={"model": chosen_model, "stream": False, "messages": messages},
            )
            latency_ms = int((time.perf_counter() - started) * 1000)
            if resp.status_code != 200:
                return {
                    "ok": False,
                    "error": f"Ollama HTTP {resp.status_code}",
                    "latency_ms": latency_ms,
                    "quota_error": False,
                }
            content = resp.json().get("message", {}).get("content", "").strip()
            return {
                "ok": bool(content),
                "provider_used": "ollama",
                "model_used": chosen_model,
                "text": content,
                "latency_ms": latency_ms,
            }
    except Exception as exc:
        return {"ok": False, "error": str(exc), "quota_error": False}


async def run_provider_prompt(
    provider_id: str,
    prompt: str,
    *,
    system_instruction: str = "",
    model: str = "",
    image_path: Path | None = None,
    workspace_path: Path | None = None,
    allow_edits: bool = False,
    timeout_seconds: int = 90,
) -> dict[str, Any]:
    """Executa prompt não-interativo no conector especificado com proteção de processo."""
    pid = provider_id.lower().strip()
    if pid == "gemini":
        pid = "gemini-cli"
    if pid == "ollama":
        return await _run_ollama_prompt(
            prompt,
            system_instruction=system_instruction,
            model=model,
            image_path=image_path,
            timeout_seconds=timeout_seconds,
        )

    started = time.perf_counter()
    try:
        argv, env = build_provider_argv_and_env(
            pid,
            prompt,
            system_instruction=system_instruction,
            model=model,
            image_path=image_path,
            workspace_path=workspace_path,
            allow_edits=allow_edits,
        )
    except Exception as exc:
        return {"ok": False, "error": str(exc), "quota_error": False}

    ws = workspace_path or BASE_DIR
    proc: asyncio.subprocess.Process | None = None
    try:
        proc = await asyncio.create_subprocess_exec(
            *argv,
            cwd=str(ws),
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
            start_new_session=True,
        )
        stdout, stderr = await asyncio.wait_for(
            proc.communicate(), timeout=float(timeout_seconds)
        )
        latency_ms = int((time.perf_counter() - started) * 1000)
        out_text = strip_ansi(stdout.decode("utf-8", errors="replace"))
        err_text = strip_ansi(stderr.decode("utf-8", errors="replace"))

        combined_lower = f"{out_text}\n{err_text}".lower()
        is_quota = any(pat in combined_lower for pat in QUOTA_ERROR_PATTERNS)

        if proc.returncode == 0 and out_text:
            return {
                "ok": True,
                "provider_used": pid,
                "model_used": model or "default",
                "text": out_text,
                "latency_ms": latency_ms,
            }

        return {
            "ok": False,
            "provider_used": pid,
            "model_used": model or "default",
            "error": err_text or out_text or f"Exit code {proc.returncode}",
            "latency_ms": latency_ms,
            "quota_error": is_quota,
        }
    except asyncio.TimeoutError:
        if proc and proc.returncode is None:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        return {
            "ok": False,
            "provider_used": pid,
            "error": f"Timeout após {timeout_seconds}s no provedor {pid}.",
            "quota_error": False,
        }
    except Exception as exc:
        if proc and proc.returncode is None:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        return {"ok": False, "provider_used": pid, "error": str(exc), "quota_error": False}


async def run_with_plan_failover(
    db: JarvisDB,
    prompt: str,
    *,
    preferred_provider: str = "",
    system_instruction: str = "",
    image_path: Path | None = None,
    workspace_path: Path | None = None,
    allow_edits: bool = False,
    timeout_seconds: int = 90,
) -> dict[str, Any]:
    """Executa no provedor principal e faz failover automático pela cadeia de planos."""
    providers_cfg = db.get_all_settings().get("providers", {})
    primary = preferred_provider or providers_cfg.get("primary_brain", "gemini-cli")
    if primary == "same":
        primary = providers_cfg.get("primary_brain", "gemini-cli")

    auto_failover = bool(providers_cfg.get("auto_failover", True))
    chain = list(
        providers_cfg.get(
            "fallback_chain", ["gemini-cli", "agy", "opencode", "claude", "codex", "ollama"]
        )
    )
    ordered = [primary] + ([p for p in chain if p != primary] if auto_failover else [])
    provider_models = providers_cfg.get("provider_models", {})

    last_error = "Nenhum provedor disponível."
    failover_from: str | None = None

    for idx, pid in enumerate(ordered):
        if pid != "ollama" and not discover_binary(
            "gemini" if pid == "gemini-cli" else pid
        ):
            continue

        model = (
            providers_cfg.get("primary_model", "")
            if idx == 0 and providers_cfg.get("primary_model")
            else provider_models.get(pid, "")
        )
        res = await run_provider_prompt(
            pid,
            prompt,
            system_instruction=system_instruction,
            model=model,
            image_path=image_path,
            workspace_path=workspace_path,
            allow_edits=allow_edits,
            timeout_seconds=timeout_seconds,
        )
        if res.get("ok"):
            if failover_from:
                res["failover_from"] = failover_from
            return res

        last_error = res.get("error", last_error)
        if idx == 0:
            failover_from = pid

    return {"ok": False, "error": last_error, "provider_used": primary}
