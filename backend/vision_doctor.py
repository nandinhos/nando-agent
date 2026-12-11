"""Gate estrito de consentimento de visão e diagnóstico/correção visual de layout."""

from __future__ import annotations

import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from backend.config import DATA_DIR
from backend.db import JarvisDB
from backend.dev_orchestrator import DevOrchestrator, validate_workspace_path
from backend.providers import run_with_plan_failover

VISION_CAPTURES_DIR = DATA_DIR / "vision_captures"


class VisionConsentManager:
    """Controla autorização explícita do usuário para câmera e captura de tela."""

    def __init__(self, captures_dir: Path = VISION_CAPTURES_DIR) -> None:
        self.captures_dir = Path(captures_dir)
        self.captures_dir.mkdir(parents=True, exist_ok=True)
        self.authorized: bool = False
        self.source: str | None = None
        self.scope: str = "snapshot"
        self.expires_at: float | None = None
        self.granted_at: str | None = None
        self.latest_capture_path: Path | None = None

    def grant(self, source: str = "screen", scope: str = "snapshot") -> dict[str, Any]:
        clean_source = source if source in {"screen", "camera", "upload"} else "screen"
        clean_scope = scope if scope in {"snapshot", "session_5m"} else "snapshot"
        self.authorized = True
        self.source = clean_source
        self.scope = clean_scope
        self.granted_at = datetime.now(timezone.utc).isoformat()
        self.expires_at = (
            time.monotonic() + 300.0 if clean_scope == "session_5m" else None
        )
        return self.status()

    def revoke(self) -> dict[str, Any]:
        self.authorized = False
        self.source = None
        self.scope = "snapshot"
        self.expires_at = None
        self.granted_at = None
        self.latest_capture_path = None
        if self.captures_dir.exists():
            for file in self.captures_dir.iterdir():
                if file.is_file():
                    try:
                        file.unlink()
                    except OSError:
                        pass
        return self.status()

    def is_authorized(self, source: str | None = None) -> bool:
        if not self.authorized:
            return False
        if self.expires_at is not None and time.monotonic() > self.expires_at:
            self.revoke()
            return False
        if source is not None and self.source is not None and source != self.source:
            # Permite 'upload' se já houver autorização explícita ou exige fonte correspondente
            return False
        return True

    def status(self) -> dict[str, Any]:
        # Garante expiração automática ao consultar status
        self.is_authorized()
        remaining = (
            max(0, int(self.expires_at - time.monotonic()))
            if self.authorized and self.expires_at is not None
            else None
        )
        return {
            "authorized": self.authorized,
            "source": self.source,
            "scope": self.scope,
            "granted_at": self.granted_at,
            "expires_in_seconds": remaining,
            "has_capture": bool(
                self.latest_capture_path and self.latest_capture_path.exists()
            ),
        }

    def save_authorized_frame(self, raw_bytes: bytes) -> Path:
        if not self.is_authorized():
            raise PermissionError(
                "Captura bloqueada: autorização explícita do usuário é obrigatória."
            )
        self.captures_dir.mkdir(parents=True, exist_ok=True)
        target = self.captures_dir / "latest_capture.jpg"
        target.write_bytes(raw_bytes)
        os.chmod(target, 0o600)
        self.latest_capture_path = target
        return target


async def diagnose_screen_frame(
    db: JarvisDB,
    consent_mgr: VisionConsentManager,
    *,
    user_hint: str = "",
    workspace_path: str | None = None,
    provider_override: str = "",
) -> dict[str, Any]:
    """Analisa o quadro autorizado para identificar erros de desenvolvimento e layout."""
    if not consent_mgr.is_authorized():
        raise PermissionError("Autorização de visão necessária para diagnosticar a tela.")
    capture_path = consent_mgr.latest_capture_path
    if not capture_path or not capture_path.exists():
        raise FileNotFoundError("Nenhum quadro capturado ainda para diagnóstico.")

    ws = validate_workspace_path(workspace_path)
    providers_cfg = db.get_all_settings().get("providers", {})
    chosen_provider = provider_override or providers_cfg.get("vision_provider", "same")
    if chosen_provider == "same":
        chosen_provider = providers_cfg.get("primary_brain", "gemini-cli")

    prompt = (
        "Você é o Visual Dev & Layout Doctor do J.A.R.V.I.S. Analise a captura de tela anexada em Português do Brasil.\n"
        f"Projeto alvo: {ws}\n"
        f"Sintoma/observação do usuário: {user_hint or 'Verifique erros gerais de interface, console ou layout.'}\n\n"
        "Estruture a resposta em 3 blocos objetivos:\n"
        "1. Erros Visíveis (console, HTTP, stacktrace, textos quebrados).\n"
        "2. Problemas de Layout/CSS (sobreposições, desalinhamentos, cortes, responsividade).\n"
        "3. Correção Recomendada (arquivos/seletores prováveis no projeto e patch cirúrgico)."
    )

    result = await run_with_plan_failover(
        db,
        prompt,
        preferred_provider=chosen_provider,
        image_path=capture_path,
        workspace_path=ws,
        allow_edits=False,
        timeout_seconds=90,
    )
    if result.get("ok"):
        db.log_activity(
            "vision",
            "ok",
            f"Diagnóstico visual concluído via {result.get('provider_used')}.",
        )
    return result


async def fix_layout_from_screen(
    db: JarvisDB,
    consent_mgr: VisionConsentManager,
    orchestrator: DevOrchestrator,
    *,
    user_hint: str = "",
    workspace_path: str | None = None,
    provider_override: str = "",
) -> dict[str, Any]:
    """Despacha correção real de layout/erro para o conector dev usando o quadro capturado."""
    if not consent_mgr.is_authorized():
        raise PermissionError("Autorização de visão necessária para corrigir layout pela tela.")
    capture_path = consent_mgr.latest_capture_path
    if not capture_path or not capture_path.exists():
        raise FileNotFoundError("Nenhum quadro capturado ainda para enviar ao agente dev.")

    ws = validate_workspace_path(workspace_path)
    providers_cfg = db.get_all_settings().get("providers", {})
    chosen_provider = (
        providers_cfg.get("dev_provider", "gemini-cli")
        if not provider_override or provider_override == "same"
        else provider_override
    )
    if chosen_provider in {"same", "ollama", "gemini-live-api"}:
        chosen_provider = "gemini-cli"

    prompt = (
        "Inspecione a captura de tela anexada e corrija o erro de desenvolvimento ou problema de layout no projeto.\n"
        f"Instrução do usuário: {user_hint or 'Corrija os problemas visuais ou erros exibidos na tela.'}\n"
        "Localize os arquivos HTML/CSS/JS ou backend responsáveis no workspace, aplique uma correção mínima e cirúrgica, "
        "e execute os testes ou verificação de sintaxe pertinentes."
    )

    task = await orchestrator.dispatch(
        title=f"Visual Fix ({chosen_provider}): {(user_hint or 'Layout/Erro')[:34]}",
        agent_cli=chosen_provider,
        command_or_prompt=prompt,
        workspace_path=str(ws),
        image_path=str(capture_path),
    )
    return task
