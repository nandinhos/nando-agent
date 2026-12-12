"""Configurações, defaults e gestão segura de credenciais do N.A.N."""

from __future__ import annotations

import copy
import os
import re
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
DEFAULT_DB_PATH = DATA_DIR / "jarvis.db"
DEFAULT_ENV_PATH = BASE_DIR / ".env"
WORKSPACES_ROOT = Path(
    os.environ.get("JARVIS_WORKSPACES_ROOT", str(BASE_DIR.parent))
).resolve()

DEFAULT_SETTINGS: dict[str, dict[str, Any]] = {
    "appearance": {
        "theme_preset": "iron-blue",
        "accent_custom": "",
        "orb_geometry": "rings",
        "hud_density": "tactical",
        "reduced_motion": "auto",
    },
    "personality": {
        "agent_name": "N.A.N",
        "user_title": "Nando",
        "archetype": "ponytail",
        "humor_level": 15,
        "proactive_vision": True,
        "custom_directives": (
            "Português do Brasil. Estilo Ponytail: entenda muito, fale pouco e fale direito. "
            "Direto ao ponto, sem bajulação, sem formalidades e sem se colocar à disposição."
        ),
    },
    "voice": {
        "engine": "auto",
        "voice_name": "Puck",
        "thinking_level": "minimal",
        "activation_mode": "vad",
        "wake_word": "nan",
        "speech_rate": 1.05,
        "pitch": 1.0,
        "economy_mode": True,
        "noise_gate": True,
        "idle_sleep_seconds": 90,
    },
    "providers": {
        "primary_brain": "gemini-cli",
        "primary_model": "",
        "vision_provider": "same",
        "dev_provider": "gemini-cli",
        "prefer_subscription_plans": True,
        "auto_failover": True,
        "fallback_chain": ["gemini-cli", "agy", "opencode", "claude", "codex", "ollama"],
        "provider_models": {
            "gemini-cli": "",
            "agy": "",
            "claude": "sonnet",
            "codex": "",
            "opencode": "opencode/gemini-4-carbon",
            "ollama": "",
        },
    },
}


def get_default_settings() -> dict[str, dict[str, Any]]:
    """Retorna uma cópia profunda dos defaults de configuração."""
    return copy.deepcopy(DEFAULT_SETTINGS)


def mask_secret(secret: str | None) -> str:
    """Mascara uma credencial preservando prefixo e sufixo seguros."""
    if not secret:
        return ""
    value = secret.strip()
    if not value:
        return ""
    if len(value) < 12:
        return "*" * 12
    return f"{value[:6]}{'*' * 24}{value[-4:]}"


def _parse_env_file(env_path: Path) -> dict[str, str]:
    """Lê pares KEY=VALUE de um arquivo .env simples."""
    if not env_path.exists():
        return {}
    parsed: dict[str, str] = {}
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        if key:
            parsed[key] = val
    return parsed


def load_gemini_api_key(env_path: Path = DEFAULT_ENV_PATH) -> str:
    """Obtém a GEMINI_API_KEY do ambiente ou do arquivo .env local."""
    env_val = os.environ.get("GEMINI_API_KEY", "").strip()
    if env_val:
        return env_val
    file_vars = _parse_env_file(env_path)
    return file_vars.get("GEMINI_API_KEY", "").strip()


GEMINI_KEY_PATTERN = re.compile(r"[A-Za-z0-9._-]{20,512}")


def validate_gemini_api_key(api_key: str) -> str | None:
    """Retorna mensagem de erro se a chave não-vazia for inválida, ou None se aceitável.

    Não fixa prefixo (AIza... ou AQ....): só aceita o charset que não corrompe o .env.
    """
    cleaned = api_key.strip()
    if not cleaned or GEMINI_KEY_PATTERN.fullmatch(cleaned):
        return None
    return (
        "GEMINI_API_KEY inválida: use apenas letras, dígitos, '.', '-' ou '_' "
        "(20 a 512 caracteres, sem espaços ou quebras de linha)."
    )


def save_env_gemini_key(api_key: str, env_path: Path = DEFAULT_ENV_PATH) -> None:
    """Grava ou atualiza GEMINI_API_KEY em .env garantindo permissão 0o600."""
    error = validate_gemini_api_key(api_key)
    if error:
        raise ValueError(error)
    cleaned = api_key.strip()
    env_path.parent.mkdir(parents=True, exist_ok=True)

    existing_lines: list[str] = []
    if env_path.exists():
        existing_lines = env_path.read_text(encoding="utf-8").splitlines()

    updated_lines: list[str] = []
    found = False
    for line in existing_lines:
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and stripped.split("=", 1)[0].strip() == "GEMINI_API_KEY":
            if cleaned:
                updated_lines.append(f"GEMINI_API_KEY={cleaned}")
            found = True
        else:
            updated_lines.append(line)

    if not found and cleaned:
        updated_lines.append(f"GEMINI_API_KEY={cleaned}")

    content = "\n".join(updated_lines).rstrip() + ("\n" if updated_lines else "")
    env_path.write_text(content, encoding="utf-8")
    os.chmod(env_path, 0o600)

    if cleaned:
        os.environ["GEMINI_API_KEY"] = cleaned
    else:
        os.environ.pop("GEMINI_API_KEY", None)
