"""Camada de persistência SQLite + FTS5 do N.A.N."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from backend.config import DEFAULT_DB_PATH, get_default_settings


def utc_now() -> str:
    """Retorna timestamp ISO-8601 em UTC."""
    return datetime.now(timezone.utc).isoformat()


class JarvisDB:
    """Gerencia configurações, memórias FTS5, regras aprendidas, tarefas dev e atividade."""

    def __init__(self, db_path: Path | str = DEFAULT_DB_PATH) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()
        self._seed_defaults()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS memories (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    kind TEXT NOT NULL,
                    content TEXT NOT NULL,
                    tags TEXT DEFAULT '',
                    importance INTEGER DEFAULT 3,
                    source TEXT DEFAULT 'voice',
                    created_at TEXT NOT NULL,
                    last_used_at TEXT
                );

                CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(
                    content,
                    tags,
                    content='memories',
                    content_rowid='id'
                );

                CREATE TRIGGER IF NOT EXISTS memories_ai AFTER INSERT ON memories BEGIN
                    INSERT INTO memories_fts(rowid, content, tags)
                    VALUES (new.id, new.content, new.tags);
                END;

                CREATE TRIGGER IF NOT EXISTS memories_ad AFTER DELETE ON memories BEGIN
                    INSERT INTO memories_fts(memories_fts, rowid, content, tags)
                    VALUES ('delete', old.id, old.content, old.tags);
                END;

                CREATE TRIGGER IF NOT EXISTS memories_au AFTER UPDATE ON memories BEGIN
                    INSERT INTO memories_fts(memories_fts, rowid, content, tags)
                    VALUES ('delete', old.id, old.content, old.tags);
                    INSERT INTO memories_fts(rowid, content, tags)
                    VALUES (new.id, new.content, new.tags);
                END;

                CREATE TABLE IF NOT EXISTS learned_rules (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    type TEXT NOT NULL DEFAULT 'lesson',
                    scope TEXT NOT NULL DEFAULT 'personal',
                    stack TEXT DEFAULT 'general',
                    title TEXT NOT NULL,
                    trigger_pattern TEXT NOT NULL,
                    prevention_rule TEXT NOT NULL,
                    confidence REAL DEFAULT 0.9,
                    times_applied INTEGER DEFAULT 0,
                    active INTEGER DEFAULT 1,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS dev_tasks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    agent_cli TEXT NOT NULL,
                    workspace_path TEXT NOT NULL,
                    command_preview TEXT NOT NULL,
                    status TEXT NOT NULL,
                    risk_level TEXT NOT NULL DEFAULT 'low',
                    stage INTEGER NOT NULL DEFAULT 3,
                    exit_code INTEGER,
                    output_tail TEXT DEFAULT '',
                    created_at TEXT NOT NULL,
                    finished_at TEXT
                );

                CREATE TABLE IF NOT EXISTS activity_feed (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    category TEXT NOT NULL,
                    severity TEXT NOT NULL,
                    message TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS token_sessions (
                    session_id TEXT PRIMARY KEY,
                    model TEXT NOT NULL,
                    prompt_tokens INTEGER DEFAULT 0,
                    cached_tokens INTEGER DEFAULT 0,
                    response_tokens INTEGER DEFAULT 0,
                    thoughts_tokens INTEGER DEFAULT 0,
                    total_tokens INTEGER DEFAULT 0,
                    turns INTEGER DEFAULT 0,
                    started_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                """
            )

    def _seed_defaults(self) -> None:
        defaults = get_default_settings()
        now = utc_now()
        with self._connect() as conn:
            for section, payload in defaults.items():
                row = conn.execute(
                    "SELECT key, value_json FROM settings WHERE key = ?", (section,)
                ).fetchone()
                if row is None:
                    conn.execute(
                        "INSERT INTO settings (key, value_json, updated_at) VALUES (?, ?, ?)",
                        (section, json.dumps(payload, ensure_ascii=False), now),
                    )
                elif section == "personality":
                    try:
                        stored = json.loads(row["value_json"])
                        if isinstance(stored, dict):
                            changed = False
                            if stored.get("agent_name") == "J.A.R.V.I.S":
                                stored["agent_name"] = "N.A.N"
                                changed = True
                            if stored.get("archetype") == "jarvis-classic":
                                stored["archetype"] = "ponytail"
                                changed = True
                            if stored.get("custom_directives") == (
                                "Responda sempre em Português do Brasil com precisão técnica e elegância."
                            ):
                                stored["custom_directives"] = payload["custom_directives"]
                                changed = True
                            if changed:
                                conn.execute(
                                    "UPDATE settings SET value_json = ?, updated_at = ? WHERE key = ?",
                                    (json.dumps(stored, ensure_ascii=False), now, section),
                                )
                    except json.JSONDecodeError:
                        pass
                elif section == "voice":
                    try:
                        stored = json.loads(row["value_json"])
                        if isinstance(stored, dict) and stored.get("wake_word") == "jarvis":
                            stored["wake_word"] = "nan"
                            conn.execute(
                                "UPDATE settings SET value_json = ?, updated_at = ? WHERE key = ?",
                                (json.dumps(stored, ensure_ascii=False), now, section),
                            )
                    except json.JSONDecodeError:
                        pass
                elif section == "providers":
                    try:
                        stored = json.loads(row["value_json"])
                        if isinstance(stored, dict):
                            changed = False
                            if stored.get("primary_brain") == "gemini-cli":
                                stored["primary_brain"] = "agy"
                                changed = True
                            if stored.get("dev_provider") == "gemini-cli":
                                stored["dev_provider"] = "agy"
                                changed = True
                            chain = stored.get("fallback_chain")
                            if isinstance(chain, list) and chain and chain[0] == "gemini-cli":
                                stored["fallback_chain"] = list(payload["fallback_chain"])
                                changed = True
                            if changed:
                                conn.execute(
                                    "UPDATE settings SET value_json = ?, updated_at = ? WHERE key = ?",
                                    (json.dumps(stored, ensure_ascii=False), now, section),
                                )
                    except json.JSONDecodeError:
                        pass

            rule_count = conn.execute("SELECT COUNT(*) FROM learned_rules").fetchone()[0]
            if rule_count == 0:
                conn.execute(
                    """
                    INSERT INTO learned_rules
                        (type, scope, stack, title, trigger_pattern, prevention_rule, confidence, times_applied, active, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        "best_practice",
                        "personal",
                        "general",
                        "Idioma padrão Português do Brasil",
                        "Qualquer interação de voz, texto ou código",
                        "Comunicar-se exclusivamente em Português do Brasil (pt-BR) de forma clara e objetiva.",
                        1.0,
                        1,
                        1,
                        now,
                    ),
                )

            feed_count = conn.execute("SELECT COUNT(*) FROM activity_feed").fetchone()[0]
            if feed_count == 0:
                conn.execute(
                    "INSERT INTO activity_feed (category, severity, message, created_at) VALUES (?, ?, ?, ?)",
                    ("system", "ok", "Núcleo SQLite FTS5 inicializado e operacional.", now),
                )

    # ===== Configurações =====

    def get_all_settings(self) -> dict[str, dict[str, Any]]:
        defaults = get_default_settings()
        with self._connect() as conn:
            rows = conn.execute("SELECT key, value_json FROM settings").fetchall()
        for row in rows:
            key = row["key"]
            if key in defaults:
                try:
                    stored = json.loads(row["value_json"])
                    if isinstance(stored, dict):
                        defaults[key].update(stored)
                except json.JSONDecodeError:
                    pass
        return defaults

    def update_settings_section(
        self, section: str, updates: dict[str, Any]
    ) -> dict[str, Any]:
        all_settings = self.get_all_settings()
        if section not in all_settings:
            raise ValueError(f"Seção de configuração inválida: {section}")
        merged = {**all_settings[section], **updates}
        now = utc_now()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO settings (key, value_json, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value_json = excluded.value_json,
                    updated_at = excluded.updated_at
                """,
                (section, json.dumps(merged, ensure_ascii=False), now),
            )
        return merged

    # ===== Memórias =====

    def add_memory(
        self,
        content: str,
        kind: str = "fact",
        tags: str = "",
        importance: int = 3,
        source: str = "voice",
    ) -> dict[str, Any]:
        now = utc_now()
        importance_clamped = max(1, min(5, int(importance)))
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO memories (kind, content, tags, importance, source, created_at, last_used_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (kind, content.strip(), tags.strip(), importance_clamped, source, now, now),
            )
            mem_id = cur.lastrowid
            row = conn.execute("SELECT * FROM memories WHERE id = ?", (mem_id,)).fetchone()
        return dict(row)

    def list_memories(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM memories ORDER BY importance DESC, id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def recall_memories(self, query: str, limit: int = 8) -> list[dict[str, Any]]:
        cleaned = (query or "").strip()
        if not cleaned:
            return self.list_memories(limit=limit)

        tokens = [
            "".join(ch for ch in tok if ch.isalnum() or ch in ("_", "-"))
            for tok in cleaned.split()
        ]
        tokens = [t for t in tokens if t]
        if not tokens:
            return self.list_memories(limit=limit)

        fts_query = " OR ".join(f'"{t}"*' for t in tokens[:8])
        with self._connect() as conn:
            try:
                rows = conn.execute(
                    """
                    SELECT m.*
                    FROM memories m
                    JOIN memories_fts fts ON m.id = fts.rowid
                    WHERE memories_fts MATCH ?
                    ORDER BY rank, m.importance DESC, m.id DESC
                    LIMIT ?
                    """,
                    (fts_query, limit),
                ).fetchall()
            except sqlite3.OperationalError:
                like_term = f"%{cleaned}%"
                rows = conn.execute(
                    """
                    SELECT * FROM memories
                    WHERE content LIKE ? OR tags LIKE ?
                    ORDER BY importance DESC, id DESC
                    LIMIT ?
                    """,
                    (like_term, like_term, limit),
                ).fetchall()

            results = [dict(r) for r in rows]
            if results:
                now = utc_now()
                ids = [r["id"] for r in results]
                placeholders = ",".join("?" for _ in ids)
                conn.execute(
                    f"UPDATE memories SET last_used_at = ? WHERE id IN ({placeholders})",
                    [now, *ids],
                )
        return results

    def delete_memory(self, memory_id: int) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM memories WHERE id = ?", (memory_id,))
        return cur.rowcount > 0

    # ===== Autoaprendizagem (Learned Rules) =====

    def add_learned_rule(
        self,
        title: str,
        trigger_pattern: str,
        prevention_rule: str,
        rule_type: str = "lesson",
        scope: str = "personal",
        stack: str = "general",
        confidence: float = 0.9,
    ) -> dict[str, Any]:
        now = utc_now()
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO learned_rules
                    (type, scope, stack, title, trigger_pattern, prevention_rule, confidence, times_applied, active, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, 0, 1, ?)
                """,
                (
                    rule_type,
                    scope,
                    stack,
                    title.strip(),
                    trigger_pattern.strip(),
                    prevention_rule.strip(),
                    float(confidence),
                    now,
                ),
            )
            rule_id = cur.lastrowid
            row = conn.execute(
                "SELECT * FROM learned_rules WHERE id = ?", (rule_id,)
            ).fetchone()
        return dict(row)

    def list_learned_rules(self, active_only: bool = False) -> list[dict[str, Any]]:
        query = "SELECT * FROM learned_rules"
        if active_only:
            query += " WHERE active = 1"
        query += " ORDER BY confidence DESC, id DESC"
        with self._connect() as conn:
            rows = conn.execute(query).fetchall()
        return [dict(r) for r in rows]

    def toggle_learned_rule(self, rule_id: int, active: bool) -> dict[str, Any] | None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE learned_rules SET active = ? WHERE id = ?",
                (1 if active else 0, rule_id),
            )
            row = conn.execute(
                "SELECT * FROM learned_rules WHERE id = ?", (rule_id,)
            ).fetchone()
        return dict(row) if row else None

    def increment_rule_applied(self, rule_ids: list[int]) -> None:
        if not rule_ids:
            return
        placeholders = ",".join("?" for _ in rule_ids)
        with self._connect() as conn:
            conn.execute(
                f"UPDATE learned_rules SET times_applied = times_applied + 1 WHERE id IN ({placeholders})",
                rule_ids,
            )

    def delete_learned_rule(self, rule_id: int) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM learned_rules WHERE id = ?", (rule_id,))
        return cur.rowcount > 0

    def export_dev_memory_bundle(self) -> list[dict[str, Any]]:
        """Exporta regras aprendidas e memórias no formato compatível com dev-memory."""
        bundle: list[dict[str, Any]] = []
        for rule in self.list_learned_rules(active_only=False):
            bundle.append(
                {
                    "title": rule["title"],
                    "description": (
                        f"Gatilho: {rule['trigger_pattern']}\n"
                        f"Regra: {rule['prevention_rule']}"
                    ),
                    "type": rule["type"],
                    "scope": rule["scope"],
                    "stack": rule["stack"] or "general",
                }
            )
        for mem in self.list_memories(limit=100):
            bundle.append(
                {
                    "title": f"Memória ({mem['kind']}): {mem['content'][:64]}",
                    "description": mem["content"],
                    "type": "best_practice" if mem["kind"] == "preference" else "lesson",
                    "scope": "personal",
                    "stack": mem["tags"] or "general",
                }
            )
        return bundle

    # ===== Dev Tasks =====

    def create_dev_task(
        self,
        title: str,
        agent_cli: str,
        workspace_path: str,
        command_preview: str,
        status: str = "queued",
        risk_level: str = "low",
        stage: int = 3,
    ) -> dict[str, Any]:
        now = utc_now()
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO dev_tasks
                    (title, agent_cli, workspace_path, command_preview, status, risk_level, stage, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (title, agent_cli, workspace_path, command_preview, status, risk_level, stage, now),
            )
            task_id = cur.lastrowid
            row = conn.execute("SELECT * FROM dev_tasks WHERE id = ?", (task_id,)).fetchone()
        return dict(row)

    def update_dev_task(
        self,
        task_id: int,
        *,
        status: str | None = None,
        stage: int | None = None,
        exit_code: int | None = None,
        output_tail: str | None = None,
        finished: bool = False,
    ) -> dict[str, Any] | None:
        fields: list[str] = []
        values: list[Any] = []
        if status is not None:
            fields.append("status = ?")
            values.append(status)
        if stage is not None:
            fields.append("stage = ?")
            values.append(stage)
        if exit_code is not None:
            fields.append("exit_code = ?")
            values.append(exit_code)
        if output_tail is not None:
            fields.append("output_tail = ?")
            values.append(output_tail[-6000:])
        if finished:
            fields.append("finished_at = ?")
            values.append(utc_now())

        if not fields:
            return self.get_dev_task(task_id)

        values.append(task_id)
        with self._connect() as conn:
            conn.execute(
                f"UPDATE dev_tasks SET {', '.join(fields)} WHERE id = ?", values
            )
            row = conn.execute("SELECT * FROM dev_tasks WHERE id = ?", (task_id,)).fetchone()
        return dict(row) if row else None

    def get_dev_task(self, task_id: int) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM dev_tasks WHERE id = ?", (task_id,)).fetchone()
        return dict(row) if row else None

    def list_dev_tasks(self, limit: int = 30) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM dev_tasks ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(r) for r in rows]

    def list_unfinished_dev_tasks(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM dev_tasks WHERE status IN ('running', 'queued') ORDER BY id ASC"
            ).fetchall()
        return [dict(r) for r in rows]

    # ===== Activity Feed =====

    def log_activity(
        self, category: str, severity: str, message: str
    ) -> dict[str, Any]:
        now = utc_now()
        with self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO activity_feed (category, severity, message, created_at) VALUES (?, ?, ?, ?)",
                (category, severity, message, now),
            )
            act_id = cur.lastrowid
            row = conn.execute(
                "SELECT * FROM activity_feed WHERE id = ?", (act_id,)
            ).fetchone()
        return dict(row)

    def list_activity(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM activity_feed ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(r) for r in rows]

    # ===== Telemetria de Tokens =====

    def upsert_token_session(
        self,
        session_id: str,
        model: str,
        *,
        prompt_tokens: int,
        cached_tokens: int,
        response_tokens: int,
        thoughts_tokens: int,
        total_tokens: int,
        turns: int,
    ) -> None:
        now = utc_now()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO token_sessions
                    (session_id, model, prompt_tokens, cached_tokens, response_tokens, thoughts_tokens, total_tokens, turns, started_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(session_id) DO UPDATE SET
                    model = excluded.model,
                    prompt_tokens = excluded.prompt_tokens,
                    cached_tokens = excluded.cached_tokens,
                    response_tokens = excluded.response_tokens,
                    thoughts_tokens = excluded.thoughts_tokens,
                    total_tokens = excluded.total_tokens,
                    turns = excluded.turns,
                    updated_at = excluded.updated_at
                """,
                (
                    session_id,
                    model,
                    int(prompt_tokens),
                    int(cached_tokens),
                    int(response_tokens),
                    int(thoughts_tokens),
                    int(total_tokens),
                    int(turns),
                    now,
                    now,
                ),
            )

    def get_token_usage_summary(self) -> dict[str, Any]:
        today_prefix = utc_now()[:10]
        with self._connect() as conn:
            today_row = conn.execute(
                """
                SELECT
                    COUNT(*) AS requests,
                    COALESCE(SUM(prompt_tokens), 0) AS prompt_tokens,
                    COALESCE(SUM(cached_tokens), 0) AS cached_tokens,
                    COALESCE(SUM(response_tokens), 0) AS response_tokens,
                    COALESCE(SUM(thoughts_tokens), 0) AS thoughts_tokens,
                    COALESCE(SUM(total_tokens), 0) AS total_tokens
                FROM token_sessions
                WHERE substr(started_at, 1, 10) = ?
                """,
                (today_prefix,),
            ).fetchone()
            all_row = conn.execute(
                """
                SELECT
                    COUNT(*) AS requests,
                    COALESCE(SUM(prompt_tokens), 0) AS prompt_tokens,
                    COALESCE(SUM(cached_tokens), 0) AS cached_tokens,
                    COALESCE(SUM(response_tokens), 0) AS response_tokens,
                    COALESCE(SUM(thoughts_tokens), 0) AS thoughts_tokens,
                    COALESCE(SUM(total_tokens), 0) AS total_tokens
                FROM token_sessions
                """
            ).fetchone()
            recent_rows = conn.execute(
                "SELECT * FROM token_sessions ORDER BY updated_at DESC LIMIT 10"
            ).fetchall()
        return {
            "today": dict(today_row) if today_row else {},
            "all_time": dict(all_row) if all_row else {},
            "recent_sessions": [dict(r) for r in recent_rows],
        }
