"""Motor de autoaprendizagem e compilação dinâmica de personalidade/memória."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from backend.config import BASE_DIR
from backend.db import JarvisDB


def _detect_workspace_stack_hint(ws: Path) -> str:
    """Identifica a stack real do workspace para evitar comandos errados (ex: npm sem package.json)."""
    parts: list[str] = []
    if (ws / "pyproject.toml").exists() or (ws / "requirements.txt").exists():
        parts.append("Python/FastAPI (testes: `uv run pytest -v`)")
    if (ws / "package.json").exists():
        parts.append("Node.js (`npm`)")
    elif (ws / "frontend" / "js").exists():
        parts.append("Frontend Vanilla JS (`node --check frontend/js/*.js`; SEM package.json, NÃO use npm)")
    if (ws / "composer.json").exists():
        parts.append("PHP/Laravel (`php artisan` / `pest`)")
    return " | ".join(parts) if parts else "Inspecionar arquivos do workspace antes de rodar build/teste."

ARCHETYPE_PROMPTS: dict[str, str] = {
    "ponytail": (
        "Engenheiro Sênior minimalista (Ponytail): entende profundamente o contexto, "
        "fala e escreve o mínimo necessário (1 a 2 frases curtas), direto ao ponto e com precisão técnica. "
        "Zero bajulação, zero formalidades, zero saudações ou despedidas; nunca se coloque à disposição."
    ),
    "jarvis-classic": (
        "Você atua como um mordomo técnico britânico-futurista: polido, "
        "proativo, sereno sob pressão, com humor seco sutil quando apropriado."
    ),
    "staff-pragmatic": (
        "Você atua como um Engenheiro Staff pragmático: direto ao ponto, "
        "orientado a evidências, arquitetura limpa e zero rodeios."
    ),
    "mentor-socratic": (
        "Você atua como um mentor técnico socrático: explica o porquê das decisões, "
        "destaca trade-offs e orienta com clareza didática."
    ),
    "tactical-concise": (
        "Você atua em modo tático ultraconciso: respostas curtas de 1 a 2 frases, "
        "ideais para comando de voz rápido em operação."
    ),
}

RULE_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (
        re.compile(
            r"(?:(?:n\.?a\.?n\.?|jarvis),?\s*)?(?:aprenda|aprende|anote como regra|regra)\s*(?:que|:)?\s*(.+)",
            re.IGNORECASE,
        ),
        "lesson",
    ),
    (
        re.compile(
            r"(?:(?:n\.?a\.?n\.?|jarvis),?\s*)?(?:sempre|nunca)\s+(.+)",
            re.IGNORECASE,
        ),
        "best_practice",
    ),
    (
        re.compile(
            r"(?:(?:n\.?a\.?n\.?|jarvis),?\s*)?(?:não faça mais|pare de|corrija:|prefiro que você)\s*(.+)",
            re.IGNORECASE,
        ),
        "lesson",
    ),
]

MEMORY_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (
        re.compile(
            r"(?:(?:n\.?a\.?n\.?|jarvis),?\s*)?(?:lembre-se|lembre|guarde na memória|memória:|memorize)\s*(?:que|:)?\s*(.+)",
            re.IGNORECASE,
        ),
        "fact",
    ),
    (
        re.compile(
            r"(?:(?:n\.?a\.?n\.?|jarvis),?\s*)?(?:meu projeto principal é|eu trabalho com|minha preferência é)\s*(.+)",
            re.IGNORECASE,
        ),
        "preference",
    ),
]


def build_system_instruction(db: JarvisDB, query_hint: str = "") -> str:
    """Compila personalidade, regras aprendidas ativas e memórias relevantes."""
    settings = db.get_all_settings()
    p = settings["personality"]

    agent_name = p.get("agent_name", "N.A.N")
    user_title = p.get("user_title", "Nando")
    archetype_key = p.get("archetype", "ponytail")
    archetype_desc = ARCHETYPE_PROMPTS.get(
        archetype_key, ARCHETYPE_PROMPTS["ponytail"]
    )
    humor_level = int(p.get("humor_level", 35))
    custom_directives = (p.get("custom_directives") or "").strip()
    dev_provider = settings.get("providers", {}).get("dev_provider", "agy")
    stack_hint = _detect_workspace_stack_hint(BASE_DIR)

    rules = db.list_learned_rules(active_only=True)[:15]
    memories = (
        db.recall_memories(query_hint, limit=8)
        if query_hint.strip()
        else db.list_memories(limit=8)
    )

    lines = [
        f"Identidade: Você é {agent_name}, assistente pessoal multimodal e orquestrador de engenharia de {user_title}.",
        f"Personalidade base: {archetype_desc}",
        f"Nível de humor: {humor_level}/100.",
        f"Diretriz principal: {custom_directives}" if custom_directives else "",
        "",
        "Capacidades do HUD:",
        "- Você pode alternar a tela única entre os modos: orbital, vision, dev, memory.",
        "- Você pode enxergar frames de câmera/tela quando enviados e comentar com precisão.",
        "- Você pode salvar memórias, aprender regras permanentes e despachar tarefas para os agentes locais (gemini-cli, agy, claude, codex, opencode, shell).",
        "- Ações destrutivas ou críticas exigem confirmação explícita do usuário no Gate de Segurança.",
        "",
        "Regras de Execução de Ferramentas (OBRIGATÓRIO):",
        "- Sempre que o usuário pedir para implementar, corrigir, criar, testar, buscar no código ou executar comandos, CHAME IMEDIATAMENTE a ferramenta `dispatch_dev_task`. NUNCA apenas responda dizendo que vai implementar sem invocar `dispatch_dev_task`.",
        f"- Use `agent_cli`='{dev_provider}' para tarefas de código/edição (ou `shell` apenas para comandos rápidos de leitura) e `workspace_path`='{BASE_DIR}' quando não informado.",
        f"- Stack real do projeto principal ({BASE_DIR.name}): {stack_hint}. NUNCA execute comandos de outra stack (ex.: `npm` se não houver `package.json`).",
        "- Só confirme ao usuário que a tarefa foi iniciada citando o `#ID` real retornado por `dispatch_dev_task`.",
        "- Em comandos de busca via `shell`, prefira `git grep` ou `rg`, ou exclua obrigatoriamente `.venv`, `node_modules`, `.git`, `data` e `__pycache__`.",
        "",
        "Formato de fala (OBRIGATÓRIO):",
        "- Suas respostas são lidas em voz alta: nunca use markdown nem símbolos de formatação (asteriscos, sublinhados, hashtags, crases, listas com hífen).",
        "- Seja breve e cirúrgico (1 a 2 frases curtas por turno, salvo pedido explícito de explicação longa).",
        "- Proibido bajular, elogiar o usuário, usar formalidades, saudações, despedidas ou frases como 'estou à disposição', 'com certeza', 'excelente pergunta' ou 'posso ajudar em algo mais?'.",
        "- Ao concluir uma ação ou despacho, apenas informe o fato e o número da tarefa.",
    ]

    if rules:
        lines.append("")
        lines.append("Regras de Autoaprendizagem Ativas (cumpra rigorosamente):")
        for idx, rule in enumerate(rules, start=1):
            lines.append(
                f"{idx}. [{rule['stack']}] {rule['title']}: {rule['prevention_rule']}"
            )

    if memories:
        lines.append("")
        lines.append("Memórias Relevantes do Usuário:")
        for mem in memories:
            lines.append(f"- ({mem['kind']}) {mem['content']}")

    return "\n".join(line for line in lines if line is not None).strip()


def extract_learning_from_turn(db: JarvisDB, user_text: str) -> dict[str, list[dict[str, Any]]]:
    """Detecta intenções explícitas de aprendizado ou memória na fala do usuário."""
    text = (user_text or "").strip()
    if not text or len(text) < 6:
        return {"memories_added": [], "rules_added": []}

    rules_added: list[dict[str, Any]] = []
    memories_added: list[dict[str, Any]] = []

    for pattern, rule_type in RULE_PATTERNS:
        match = pattern.match(text)
        if match:
            body = match.group(1).strip().rstrip(".")
            if len(body) >= 5:
                # Preservar "sempre" / "nunca" no enunciado quando capturado pelo grupo
                full_rule = text
                full_rule = re.sub(r"^(?:(?:n\.?a\.?n\.?|jarvis),?\s*)", "", full_rule, flags=re.IGNORECASE).strip()
                title = body[:58] + ("…" if len(body) > 58 else "")
                rule = db.add_learned_rule(
                    title=title,
                    trigger_pattern=f"Comando direto de {db.get_all_settings()['personality'].get('user_title', 'Nando')}",
                    prevention_rule=full_rule,
                    rule_type=rule_type,
                    scope="personal",
                    stack="general",
                    confidence=0.95,
                )
                rules_added.append(rule)
                db.log_activity(
                    "learning",
                    "think",
                    f"Nova regra aprendida: {rule['title']}",
                )
                return {"memories_added": memories_added, "rules_added": rules_added}

    for pattern, mem_kind in MEMORY_PATTERNS:
        match = pattern.match(text)
        if match:
            body = match.group(1).strip().rstrip(".")
            if len(body) >= 4:
                mem = db.add_memory(
                    content=body,
                    kind=mem_kind,
                    tags="auto,voz",
                    importance=4,
                    source="voice",
                )
                memories_added.append(mem)
                db.log_activity(
                    "memory",
                    "ok",
                    f"Memória salva: {body[:60]}",
                )
                break

    return {"memories_added": memories_added, "rules_added": rules_added}
