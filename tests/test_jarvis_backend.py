"""Testes determinísticos do backend J.A.R.V.I.S."""

from __future__ import annotations

import os
import time
from pathlib import Path

from fastapi.testclient import TestClient

from backend.app import create_app
from backend.self_learning import build_system_instruction


def test_secret_masking_and_env_permissions(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    db_file = tmp_path / "jarvis.db"
    env_file = tmp_path / ".env"
    app = create_app(db_path=db_file, env_path=env_file)

    fake_secret = "AIzaSyTestFakeSecretKey9876543210"
    with TestClient(app) as client:
        patch_resp = client.patch(
            "/api/config",
            json={
                "appearance": {"theme_preset": "mark-gold"},
                "gemini_api_key": fake_secret,
            },
        )
        assert patch_resp.status_code == 200
        body = patch_resp.json()
        assert body["has_gemini_key"] is True
        assert fake_secret not in str(body)
        assert body["gemini_key_masked"].startswith("AIzaSy")
        assert body["gemini_key_masked"].endswith("3210")
        assert body["settings"]["appearance"]["theme_preset"] == "mark-gold"

        get_resp = client.get("/api/config")
        assert get_resp.status_code == 200
        assert fake_secret not in get_resp.text

    mode = os.stat(env_file).st_mode & 0o777
    assert mode == 0o600
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)


def test_memory_fts5_self_learning_and_export(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    app = create_app(db_path=tmp_path / "jarvis.db", env_path=tmp_path / ".env")
    with TestClient(app) as client:
        m_resp = client.post(
            "/api/memories",
            json={
                "content": "O projeto principal do Nando usa FastAPI e SQLite FTS5",
                "kind": "project",
                "tags": "python,fastapi",
                "importance": 5,
            },
        )
        assert m_resp.status_code == 200

        search_resp = client.get("/api/memories?q=FastAPI")
        assert search_resp.status_code == 200
        items = search_resp.json()["items"]
        assert len(items) == 1
        assert "FastAPI" in items[0]["content"]

        with client.websocket_connect("/ws") as ws:
            ready = ws.receive_json()
            assert ready["type"] == "session.ready"

            ws.send_json(
                {
                    "type": "text.command",
                    "text": "Jarvis, aprenda que sempre devemos rodar pytest antes do commit",
                }
            )
            events = []
            for _ in range(8):
                msg = ws.receive_json()
                events.append(msg)
                if msg.get("type") == "core.state" and msg.get("state") == "ocioso":
                    break

            assert any(e.get("type") == "learning.batch" for e in events)

        compiled = build_system_instruction(app.state.db)
        assert "pytest antes do commit" in compiled

        export_resp = client.get("/api/memory/export-dev-memory")
        assert export_resp.status_code == 200
        exported = export_resp.json()
        assert exported["count"] >= 2
        assert all({"title", "description", "type", "scope", "stack"} <= set(i.keys()) for i in exported["items"])


def test_dev_orchestrator_safe_and_critical_gate(tmp_path: Path) -> None:
    app = create_app(db_path=tmp_path / "jarvis.db", env_path=tmp_path / ".env")
    with TestClient(app) as client:
        # 1. Execução segura (low risk)
        safe_resp = client.post(
            "/api/dev/dispatch",
            json={
                "title": "Checar Python",
                "agent_cli": "shell",
                "command_or_prompt": "python3 --version",
            },
        )
        assert safe_resp.status_code == 200
        safe_id = safe_resp.json()["task"]["id"]

        final_task = None
        for _ in range(30):
            tasks_resp = client.get("/api/dev/tasks").json()["items"]
            final_task = next(t for t in tasks_resp if t["id"] == safe_id)
            if final_task["status"] in {"done", "failed"}:
                break
            time.sleep(0.1)

        assert final_task is not None
        assert final_task["status"] == "done"
        assert final_task["exit_code"] == 0
        assert "Python 3" in final_task["output_tail"]

        # 2. Execução crítica bloqueada pelo Safety Gate
        crit_resp = client.post(
            "/api/dev/dispatch",
            json={
                "title": "Forçar push",
                "agent_cli": "shell",
                "command_or_prompt": "git push --force origin main",
            },
        )
        assert crit_resp.status_code == 200
        crit_task = crit_resp.json()["task"]
        assert crit_task["risk_level"] == "critical"
        assert crit_task["status"] == "pending_approval"

        cancel_resp = client.post(f"/api/dev/tasks/{crit_task['id']}/cancel")
        assert cancel_resp.status_code == 200
        assert cancel_resp.json()["task"]["status"] == "cancelled"


def test_websocket_mode_switching(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    app = create_app(db_path=tmp_path / "jarvis.db", env_path=tmp_path / ".env")
    with TestClient(app) as client:
        with client.websocket_connect("/ws") as ws:
            ready = ws.receive_json()
            assert ready["type"] == "session.ready"

            ws.send_json(
                {"type": "text.command", "text": "Jarvis, mude para o modo desenvolvimento"}
            )
            received = []
            for _ in range(8):
                msg = ws.receive_json()
                received.append(msg)
                if msg.get("type") == "core.state" and msg.get("state") == "ocioso":
                    break

            assert any(m.get("type") == "hud.mode" and m.get("mode") == "dev" for m in received)
            assert any(m.get("type") == "transcript.agent" for m in received)


def test_providers_discovery_and_default_plan(tmp_path: Path) -> None:
    app = create_app(db_path=tmp_path / "jarvis.db", env_path=tmp_path / ".env")
    with TestClient(app) as client:
        resp = client.get("/api/providers")
        assert resp.status_code == 200
        data = resp.json()
        ids = {item["id"] for item in data["items"]}
        assert {"gemini-cli", "agy", "claude", "codex", "opencode"} <= ids
        assert data["settings"]["primary_brain"] == "agy"
        assert data["settings"]["prefer_subscription_plans"] is True


def test_vision_strict_consent_gate_and_revoke(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    app = create_app(db_path=tmp_path / "jarvis.db", env_path=tmp_path / ".env")
    sample_b64 = "aGVsbG8="  # "hello" em base64 para validar pipeline de arquivo

    with TestClient(app) as client:
        # 1. Bloqueio REST sem consentimento
        diag_blocked = client.post("/api/vision/diagnose", json={"frame_b64": sample_b64})
        assert diag_blocked.status_code == 403
        assert not (tmp_path / "vision_captures" / "latest_capture.jpg").exists()

        # 2. Bloqueio WS sem consentimento
        with client.websocket_connect("/ws") as ws:
            ws.receive_json()  # session.ready
            ws.send_json({"type": "vision.frame", "data": sample_b64})
            denied = ws.receive_json()
            assert denied["type"] == "vision.denied"

        # 3. Concessão de consentimento + gravação 0600 + revogação com limpeza física
        grant_resp = client.post(
            "/api/vision/consent", json={"source": "screen", "scope": "snapshot"}
        )
        assert grant_resp.status_code == 200
        assert grant_resp.json()["authorized"] is True

        with client.websocket_connect("/ws") as ws:
            ws.receive_json()
            ws.send_json({"type": "vision.frame", "data": sample_b64})
            time.sleep(0.05)

        saved_file = tmp_path / "vision_captures" / "latest_capture.jpg"
        assert saved_file.exists()
        assert (os.stat(saved_file).st_mode & 0o777) == 0o600

        revoke_resp = client.post("/api/vision/revoke")
        assert revoke_resp.status_code == 200
        assert revoke_resp.json()["authorized"] is False
        assert not saved_file.exists()


async def test_plan_failover_and_fix_layout_dispatch(tmp_path: Path, monkeypatch) -> None:
    from backend import providers as providers_mod

    calls: list[str] = []

    async def fake_run_provider_prompt(provider_id: str, prompt: str, **kwargs):
        calls.append(provider_id)
        if provider_id == "agy":
            return {"ok": False, "provider_used": "agy", "error": "429 quota exceeded", "quota_error": True}
        return {"ok": True, "provider_used": provider_id, "model_used": "default", "text": "Failover OK"}

    monkeypatch.setattr(providers_mod, "run_provider_prompt", fake_run_provider_prompt)
    monkeypatch.setattr(providers_mod, "discover_binary", lambda name: f"/usr/bin/{name}")

    app = create_app(db_path=tmp_path / "jarvis.db", env_path=tmp_path / ".env")
    res = await providers_mod.run_with_plan_failover(app.state.db, "Teste failover")
    assert res["ok"] is True
    assert res["failover_from"] == "agy"
    assert res["provider_used"] != "agy"
    assert len(calls) >= 2

    with TestClient(app) as client:
        client.post("/api/vision/consent", json={"source": "screen", "scope": "snapshot"})
        fix_resp = client.post(
            "/api/vision/fix-layout",
            json={"frame_b64": "aGVsbG8=", "hint": "Corrigir sobreposição do topo", "provider_id": "shell"},
        )
        assert fix_resp.status_code == 200
        assert fix_resp.json()["task"]["title"].startswith("Visual Fix")


def test_invalid_base64_rejected_safely(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    app = create_app(db_path=tmp_path / "jarvis.db", env_path=tmp_path / ".env")
    with TestClient(app) as client:
        client.post("/api/vision/consent", json={"source": "screen", "scope": "snapshot"})
        bad_rest = client.post("/api/vision/diagnose", json={"frame_b64": "!!!not-base64!!!"})
        assert bad_rest.status_code == 400

        with client.websocket_connect("/ws") as ws:
            ws.receive_json()  # session.ready
            ws.send_json({"type": "vision.frame", "data": "!!!not-base64!!!"})
            denied = ws.receive_json()
            assert denied["type"] == "vision.denied"
            ws.send_json({"type": "telemetry.ping"})
            pong = ws.receive_json()
            assert pong["type"] == "telemetry.update"


async def test_fix_layout_respects_configured_dev_provider_when_same(tmp_path: Path, monkeypatch) -> None:
    from backend import dev_orchestrator as orch_mod
    from backend import vision_doctor as vd_mod

    monkeypatch.setattr(orch_mod, "discover_binary", lambda name: f"/usr/bin/{name}")
    app = create_app(db_path=tmp_path / "jarvis.db", env_path=tmp_path / ".env")
    app.state.db.update_settings_section("providers", {"dev_provider": "claude"})

    captured: dict[str, str] = {}

    async def fake_dispatch(**kwargs):
        captured["agent_cli"] = kwargs["agent_cli"]
        return {"id": 99, "title": kwargs["title"], "agent_cli": kwargs["agent_cli"], "status": "queued"}

    monkeypatch.setattr(app.state.orchestrator, "dispatch", fake_dispatch)
    app.state.consent_mgr.grant(source="screen", scope="snapshot")
    app.state.consent_mgr.save_authorized_frame(b"fake-jpg")

    task = await vd_mod.fix_layout_from_screen(
        app.state.db,
        app.state.consent_mgr,
        app.state.orchestrator,
        user_hint="Ajustar grid",
        provider_override="same",
    )
    assert captured["agent_cli"] == "claude"
    assert task["agent_cli"] == "claude"


def test_reconcile_orphaned_running_tasks_on_startup(tmp_path: Path) -> None:
    from backend.db import JarvisDB

    db_file = tmp_path / "jarvis.db"
    db = JarvisDB(db_path=db_file)
    orphan = db.create_dev_task(
        title="Tarefa presa",
        agent_cli="shell",
        workspace_path=str(tmp_path),
        command_preview="sleep 999",
        status="running",
        risk_level="low",
    )

    app = create_app(db_path=db_file, env_path=tmp_path / ".env")
    reconciled = app.state.db.get_dev_task(orphan["id"])
    assert reconciled is not None
    assert reconciled["status"] == "failed"
    assert reconciled["exit_code"] == -1
    assert "servidor reiniciado" in reconciled["output_tail"]


def test_delete_memory_and_rule_endpoints(tmp_path: Path) -> None:
    app = create_app(db_path=tmp_path / "jarvis.db", env_path=tmp_path / ".env")
    with TestClient(app) as client:
        mem = client.post("/api/memories", json={"content": "Memória temporária", "kind": "fact"}).json()["item"]
        rule = client.post("/api/rules", json={"title": "Regra temp", "prevention_rule": "Evitar X"}).json()["item"]

        assert client.delete(f"/api/memories/{mem['id']}").status_code == 200
        assert client.delete(f"/api/memories/{mem['id']}").status_code == 404

        assert client.delete(f"/api/rules/{rule['id']}").status_code == 200
        assert client.delete(f"/api/rules/{rule['id']}").status_code == 404


def test_live_config_includes_compression_resumption_and_modern_fallback(
    tmp_path: Path, monkeypatch
) -> None:
    from backend.gemini_live import TEXT_FALLBACK_MODEL

    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert TEXT_FALLBACK_MODEL == "gemini-4-hydrogen"

    app = create_app(db_path=tmp_path / "jarvis.db", env_path=tmp_path / ".env")
    engine = app.state.engine
    assert engine.active_engine == "plan:agy"

    cfg = engine._build_live_config()
    assert cfg.context_window_compression is not None
    assert cfg.context_window_compression.trigger_tokens == 12000
    assert cfg.context_window_compression.sliding_window.target_tokens == 4000
    assert cfg.session_resumption is not None
    assert cfg.system_instruction is not None
    assert any("AUDIO" in str(m) for m in (cfg.response_modalities or []))

    app.state.db.update_settings_section("voice", {"economy_mode": False})
    cfg_full = engine._build_live_config()
    assert cfg_full.context_window_compression.trigger_tokens == 25000
    assert cfg_full.context_window_compression.sliding_window.target_tokens == 8000


def test_gemini_key_swap_and_remove_flow(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    db_file = tmp_path / "jarvis.db"
    env_file = tmp_path / ".env"
    app = create_app(db_path=db_file, env_path=env_file)

    with TestClient(app) as client:
        key1 = "AIzaSyFirstSecretKey1111111111AAAA"
        res1 = client.patch("/api/config", json={"gemini_api_key": key1}).json()
        assert res1["has_gemini_key"] is True
        assert res1["active_engine"] == "gemini-4-live"
        assert res1["gemini_key_masked"].endswith("AAAA")
        assert (os.stat(env_file).st_mode & 0o777) == 0o600

        key2 = "AIzaSySecondSecretKey222222222BBBB"
        res2 = client.patch("/api/config", json={"gemini_api_key": key2}).json()
        assert res2["has_gemini_key"] is True
        assert res2["active_engine"] == "gemini-4-live"
        assert res2["gemini_key_masked"].endswith("BBBB")
        assert key1 not in env_file.read_text(encoding="utf-8")
        assert key2 in env_file.read_text(encoding="utf-8")

        res3 = client.patch("/api/config", json={"gemini_api_key": ""}).json()
        assert res3["has_gemini_key"] is False
        assert res3["active_engine"] == "plan:agy"
        assert "GEMINI_API_KEY" not in env_file.read_text(encoding="utf-8")

    monkeypatch.delenv("GEMINI_API_KEY", raising=False)


def test_gemini_key_format_validation_blocks_env_injection(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    env_file = tmp_path / ".env"
    app = create_app(db_path=tmp_path / "jarvis.db", env_path=env_file)

    with TestClient(app) as client:
        invalid_keys = [
            "AIzaSyValidLooking1234567890\nMALICIOUS=1",
            "AIzaSy Espaco 1234567890123456",
            'AIzaSy"aspas"1234567890123456',
            "curta",
            "A" * 600,
        ]
        for bad in invalid_keys:
            resp = client.patch(
                "/api/config",
                json={"appearance": {"theme_preset": "mark-gold"}, "gemini_api_key": bad},
            )
            assert resp.status_code == 400
            assert "GEMINI_API_KEY" in resp.json()["detail"]

        assert not env_file.exists() or "MALICIOUS" not in env_file.read_text(encoding="utf-8")
        cfg = client.get("/api/config").json()
        assert cfg["has_gemini_key"] is False
        assert cfg["settings"]["appearance"]["theme_preset"] != "mark-gold"

        aq_key = "AQ.Ab8RN6LnovoFormato-chave_teste.1234567890"
        ok = client.patch("/api/config", json={"gemini_api_key": f"  {aq_key}  "})
        assert ok.status_code == 200
        assert ok.json()["has_gemini_key"] is True
        assert f"GEMINI_API_KEY={aq_key}\n" in env_file.read_text(encoding="utf-8")

    monkeypatch.delenv("GEMINI_API_KEY", raising=False)


def test_nan_branding_default_and_migration(tmp_path: Path) -> None:
    import json
    import sqlite3

    app_new = create_app(db_path=tmp_path / "new.db", env_path=tmp_path / ".env")
    cfg_new = app_new.state.db.get_all_settings()
    assert cfg_new["personality"]["agent_name"] == "N.A.N"
    assert cfg_new["personality"]["archetype"] == "ponytail"
    assert cfg_new["voice"]["wake_word"] == "nan"

    prompt_new = build_system_instruction(app_new.state.db)
    assert "Ponytail" in prompt_new
    assert "Proibido bajular" in prompt_new

    # 2. Banco legado com J.A.R.V.I.S e jarvis-classic migra suavemente para N.A.N e ponytail
    legacy_db = tmp_path / "legacy.db"
    from backend.db import JarvisDB

    JarvisDB(db_path=legacy_db)
    with sqlite3.connect(legacy_db) as conn:
        conn.execute(
            "UPDATE settings SET value_json = ? WHERE key = 'personality'",
            (json.dumps({"agent_name": "J.A.R.V.I.S", "user_title": "Nando", "archetype": "jarvis-classic"}),),
        )
        conn.execute(
            "UPDATE settings SET value_json = ? WHERE key = 'voice'",
            (json.dumps({"wake_word": "jarvis", "engine": "auto"}),),
        )

    app_migrated = create_app(db_path=legacy_db, env_path=tmp_path / ".env2")
    cfg_migrated = app_migrated.state.db.get_all_settings()
    assert cfg_migrated["personality"]["agent_name"] == "N.A.N"
    assert cfg_migrated["personality"]["archetype"] == "ponytail"
    assert cfg_migrated["voice"]["wake_word"] == "nan"


async def test_token_usage_recording_and_usage_endpoint(tmp_path: Path, monkeypatch) -> None:
    from types import SimpleNamespace

    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    app = create_app(db_path=tmp_path / "jarvis.db", env_path=tmp_path / ".env")
    engine = app.state.engine
    engine._live_session_id = "sess-test-01"

    fake_msg = SimpleNamespace(
        usage_metadata=SimpleNamespace(
            prompt_token_count=1200,
            cached_content_token_count=400,
            response_token_count=350,
            thoughts_token_count=0,
            total_token_count=1550,
        ),
        session_resumption_update=None,
        go_away=None,
        server_content=None,
        tool_call=None,
    )
    await engine._handle_live_message(session=None, message=fake_msg)

    with TestClient(app) as client:
        usage = client.get("/api/usage").json()
        assert usage["session"]["prompt_tokens"] == 1200
        assert usage["session"]["cached_tokens"] == 400
        assert usage["session"]["response_tokens"] == 350
        assert usage["today"]["requests"] == 1
        assert usage["today"]["total_tokens"] == 1550

        tel = client.get("/api/telemetry").json()
        assert tel["token_usage"]["today"]["total_tokens"] == 1550


async def test_claude_permission_mode_and_imperative_dev_prompt(
    tmp_path: Path, monkeypatch
) -> None:
    from backend import providers as providers_mod
    from backend.dev_orchestrator import DevOrchestrator
    from backend.db import JarvisDB

    monkeypatch.setattr(providers_mod, "discover_binary", lambda name: f"/usr/bin/{name}")

    argv_edit, _ = providers_mod.build_provider_argv_and_env(
        "claude", "corrija o bug", allow_edits=True
    )
    assert "--permission-mode" in argv_edit
    assert argv_edit[argv_edit.index("--permission-mode") + 1] == "acceptEdits"

    argv_plan, _ = providers_mod.build_provider_argv_and_env(
        "claude", "analise o bug", allow_edits=False
    )
    assert argv_plan[argv_plan.index("--permission-mode") + 1] == "plan"

    argv_gem, _ = providers_mod.build_provider_argv_and_env("gemini", "oi")
    assert argv_gem[0].endswith("gemini")

    db = JarvisDB(db_path=tmp_path / "jarvis.db")
    prompt_sys = build_system_instruction(db)
    assert "CHAME IMEDIATAMENTE a ferramenta `dispatch_dev_task`" in prompt_sys
    assert ".venv" in prompt_sys

    events: list[dict] = []

    async def emit(ev: dict) -> None:
        events.append(ev)

    orch = DevOrchestrator(db=db, emit_event=emit)
    task = await orch.dispatch(
        title="Echo rápido",
        agent_cli="shell",
        command_or_prompt="echo ok",
        workspace_path=str(tmp_path),
    )
    import asyncio

    for _ in range(30):
        cur = db.get_dev_task(task["id"])
        if cur and cur["status"] in {"done", "failed"}:
            break
        await asyncio.sleep(0.05)

    assert any(
        e.get("type") == "dev.terminal_chunk" and "finalizada: done (exit=0)" in e.get("chunk", "")
        for e in events
    )


def test_default_provider_migrates_to_agy_and_prompt_includes_real_stack(tmp_path: Path) -> None:
    import json
    import sqlite3
    from backend.db import JarvisDB

    legacy_db = tmp_path / "legacy_prov.db"
    JarvisDB(db_path=legacy_db)
    with sqlite3.connect(legacy_db) as conn:
        conn.execute(
            "UPDATE settings SET value_json = ? WHERE key = 'providers'",
            (
                json.dumps(
                    {
                        "primary_brain": "gemini-cli",
                        "dev_provider": "gemini-cli",
                        "fallback_chain": ["gemini-cli", "agy", "claude"],
                    }
                ),
            ),
        )

    app = create_app(db_path=legacy_db, env_path=tmp_path / ".env")
    prov = app.state.db.get_all_settings()["providers"]
    assert prov["primary_brain"] == "agy"
    assert prov["dev_provider"] == "agy"
    assert prov["fallback_chain"][0] == "agy"

    prompt_sys = build_system_instruction(app.state.db)
    assert "uv run pytest -v" in prompt_sys
    assert "NÃO use npm" in prompt_sys

