# Arquitetura Técnica · N.A.N (`v0.2.1`)

Este documento detalha a arquitetura interna, os fluxos de dados, o protocolo WebSocket, o esquema SQLite FTS5 e os contratos de segurança do **N.A.N**.

---

## 1. Visão Macro da Arquitetura Híbrida

O **N.A.N** desacopla a **experiência conversacional em tempo real** da **execução pesada de engenharia**:

```mermaid
flowchart LR
    subgraph Browser["Frontend · HUD de Tela Única (Vanilla JS)"]
        UI["4 Modos HUD<br/>Orbital · Visão · Dev · Memória"]
        AW["AudioWorkletNode<br/>PCM16 16kHz + Noise Gate RMS"]
        VIS["JarvisVision<br/>Tela · Webcam · Upload (1 FPS)"]
        WS_C["Cliente WebSocket /ws<br/>+ REST Fetch"]
    end

    subgraph FastAPI["Backend · FastAPI (127.0.0.1:8765)"]
        API["app.py<br/>REST API + Broadcast WS"]
        ENG["gemini_live.py<br/>JarvisSessionEngine (Lazy Live)"]
        LRN["self_learning.py<br/>Compilador Dinâmico de Prompt"]
        ORCH["dev_orchestrator.py<br/>Safety Gate + Streaming"]
        VDOC["vision_doctor.py<br/>Consentimento Estrito 0600"]
        TEL["telemetry.py<br/>/proc/stat · /proc/meminfo · Tokens"]
        DB[("db.py · SQLite WAL + FTS5<br/>data/jarvis.db")]
    end

    subgraph External["Motores de Inferência"]
        LIVE["Gemini 4 Live API (v1beta)<br/>Áudio 24kHz · Barge-in · Compression"]
        CLIS["CLIs de Assinatura Local<br/>gemini-cli · agy · claude · codex · opencode · ollama"]
    end

    AW --> WS_C
    VIS --> WS_C
    UI --> WS_C
    WS_C <--> API
    API --> ENG
    API --> ORCH
    API --> VDOC
    API --> TEL
    ENG <--> LRN
    ENG <--> DB
    ORCH <--> DB
    VDOC --> ORCH
    ENG <-->|"Sob Demanda + Auto-Sleep 90s"| LIVE
    ENG -->|"Ferramentas NON_BLOCKING + Failover"| CLIS
    ORCH -->|"Subprocesso isolado (killpg)"| CLIS
```

---

## 2. Ciclo de Vida de Voz & Economia de Tokens

```mermaid
sequenceDiagram
    participant U as Usuário (Microfone)
    participant W as AudioWorklet (Noise Gate RMS)
    participant F as Frontend (app.js)
    participant B as Backend (JarvisSessionEngine)
    participant G as Gemini 4 Live (v1beta)

    Note over F,B: Página aberta em /ws — Sessão Live ainda DESCONECTADA (0 req)
    U->>F: Clica MIC ON (ou segura Space em PTT)
    F->>B: { type: "live.connect" }
    B->>G: client.aio.live.connect(model="gemini-4-live", compression=12k/4k)
    G-->>B: Sessão pronta (1 solicitação)
    B-->>F: { type: "live.status", connected: true }

    U->>W: Silêncio ambiente (RMS < 0.012)
    Note over W: Bloqueado localmente (guarda 128ms pre-roll · 0 tokens)

    U->>W: Começa a falar (RMS >= 0.012)
    W->>F: Pre-roll (128ms) + blocos PCM16 16kHz
    F->>B: { type: "audio.chunk", data: "<b64>" }
    B->>G: send_realtime_input(audio=Blob)

    U->>W: Pausa fala (> 640ms de hangover)
    W->>F: { type: "vad", speaking: false }
    F->>B: { type: "audio.end" }
    B->>G: send_realtime_input(audio_stream_end=True)

    G-->>B: Áudio 24kHz + transcrição + usage_metadata
    B->>B: Persiste token_sessions (SQLite)
    B-->>F: audio.chunk + transcript.agent + usage.updated

    Note over B,G: Após 90s sem atividade → _idle_watchdog encerra sessão limpa
```

---

## 3. Mapa de Módulos

### Backend (`backend/`)

| Módulo | Responsabilidade Principal |
| :--- | :--- |
| `backend/app.py` | Factory `create_app()`, rotas REST, validação estrita de `base64` (HTTP 400), WebSocket `/ws` com broadcast multi-cliente e serving estático do HUD. |
| `backend/config.py` | Defaults (`appearance`, `personality`, `voice`, `providers`), resolução portável de `BASE_DIR` / `WORKSPACES_ROOT`, leitura/escrita `.env` com `chmod 0600` e `mask_secret()`. |
| `backend/db.py` | Persistência SQLite em modo WAL com FTS5 (`memories_fts` + triggers `ai/ad/au`), `settings` (com migração suave de identidade), `learned_rules`, `dev_tasks`, `activity_feed` e `token_sessions`. |
| `backend/gemini_live.py` | `JarvisSessionEngine`: `gemini-4-live` (`v1beta`), `context_window_compression` (`12k/4k` econômico ou `25k/8k`), `session_resumption`, tratamento de `GoAway`, Lazy Live + Auto-Sleep, captura de `usage_metadata`, 7 ferramentas `NON_BLOCKING`, intenções determinísticas pt-BR e fallback `gemini-4-hydrogen`. |
| `backend/providers.py` | Descoberta automática de binários (`gemini`, `agy`, `claude`, `codex`, `opencode`, `ollama`), cache de modelos do OpenCode (60s), execução não-interativa com `start_new_session=True` + `os.killpg` e failover em cadeia (`run_with_plan_failover`). |
| `backend/self_learning.py` | 4 arquétipos de personalidade, extração automática por regex de regras e memórias da fala/texto (aceitando `N.A.N` e retrocompatível com `Jarvis`) e compilação dinâmica de `system_instruction`. |
| `backend/dev_orchestrator.py` | Descoberta de workspaces seguros, classificação de risco (`low`/`medium`/`critical`), Gate de Segurança para comandos destrutivos (`pending_approval`), streaming de stdout/stderr via WS, pipeline de 6 estágios e reconciliação de tarefas órfãs no startup. |
| `backend/vision_doctor.py` | `VisionConsentManager` fail-closed (`snapshot` / `session_5m`), gravação `0600` em `data/vision_captures/latest_capture.jpg`, limpeza física imediata no `revoke`, diagnóstico visual e despacho de correção de layout respeitando `dev_provider`. |
| `backend/telemetry.py` | Leitura Linux nativa (`/proc/stat`, `/proc/meminfo`, `os.getloadavg`), detecção de CLIs locais e consolidação da telemetria de tokens. |

### Frontend (`frontend/`)

| Arquivo | Responsabilidade Principal |
| :--- | :--- |
| `frontend/index.html` | Estrutura semântica de tela única (`01 ORBITAL`, `02 VISÃO`, `03 DEV WAR ROOM`, `04 MEMÓRIA`) e 3 modais `<dialog>` nativos (`settings-dialog`, `approval-dialog`, `vision-consent-dialog`). |
| `frontend/css/tokens.css` | 5 presets de tema (`iron-blue`, `arc-cyan`, `mark-gold`, `crimson-ops`, `emerald-matrix`), 3 densidades (`compact`, `tactical`, `cinema`) e suporte a `prefers-reduced-motion`. |
| `frontend/css/hud.css` | Grid adaptativo multi-estado, View Transitions espaciais/direcionais, núcleo orbital reativo (`--level`) e painel dedicado `.api-key-box`. |
| `frontend/js/pcm-worklet.js` | `AudioWorkletProcessor` dedicado para conversão Float32 → PCM16 16kHz com Noise Gate RMS configurável, *pre-roll* de 128ms e *hangover* de ~640ms. |
| `frontend/js/audio.js` | FFT 60fps (24 bandas), `AudioWorkletNode` com fallback silencioso, fila de reprodução PCM24kHz com *barge-in*, anti-eco de TTS e Web Speech STT/TTS pt-BR. |
| `frontend/js/vision.js` | Captura de webcam (`getUserMedia`), tela (`getDisplayMedia`) e upload de imagem a 1 FPS em JPEG ≤ 1600px. |
| `frontend/js/app.js` | Cliente WebSocket com reconexão automática, construção 100% segura de DOM (`textContent`, zero `innerHTML` dinâmico), Push-to-Talk (`Space`), gestão completa de token API e API global `window.nan` / `window.jarvis`. |

---

## 4. Contrato da API REST & Eventos WebSocket

### Endpoints REST Principais

| Método | Rota | Descrição |
| :--- | :--- | :--- |
| `GET` | `/api/health` | Status do servidor, motor ativo e presença da `GEMINI_API_KEY`. |
| `GET` / `PATCH` | `/api/config` | Lê/atualiza aparência, personalidade, voz, provedores e `GEMINI_API_KEY` (sempre mascarada na resposta). |
| `GET` / `POST` | `/api/providers` · `/api/providers/{id}/test` | Status `OBSERVED` dos conectores e teste real de conectividade (incluindo validação real da Gemini API). |
| `GET` | `/api/telemetry` · `/api/usage` | Telemetria do host (CPU, RAM, load, CLIs) e resumo de tokens/solicitações (sessão, hoje e histórico). |
| `GET` / `POST` | `/api/vision/status` · `/consent` · `/revoke` · `/diagnose` · `/fix-layout` | Controle estrito de privacidade visual, diagnóstico e despacho de correção de layout. |
| `GET` / `POST` / `DELETE` | `/api/memories` · `/api/memories/{id}` | Busca FTS5 (`?q=`), criação e remoção de memórias persistentes. |
| `GET` / `POST` / `PATCH` / `DELETE` | `/api/rules` · `/api/rules/{id}` | Gestão de regras de autoaprendizagem injetadas no prompt do agente. |
| `GET` | `/api/memory/export-dev-memory` | Exporta bundle JSON compatível com `dev-memory`. |
| `GET` / `POST` | `/api/dev/workspaces` · `/tasks` · `/dispatch` · `/tasks/{id}/approve` · `/cancel` | Orquestração de tarefas de desenvolvimento com Safety Gate crítico. |

### Eventos WebSocket (`/ws`)

- **Cliente → Servidor**: `audio.chunk`, `audio.end`, `vision.frame`, `text.command`, `live.connect`, `telemetry.ping`.
- **Servidor → Cliente**: `session.ready`, `config.synced`, `config.updated`, `engine.changed`, `live.status`, `live.reconnecting`, `core.state`, `audio.chunk`, `audio.interrupt`, `tts.speak`, `transcript.user`, `transcript.agent`, `hud.mode`, `telemetry.update`, `usage.updated`, `vision.status`, `vision.request_consent`, `vision.denied`, `dev.terminal_chunk`, `dev.task_updated`, `dev.approval_required`, `learning.batch`, `learning.updated`, `memory.updated`, `agent.error`.

---

## 5. Modelo de Dados SQLite (`data/jarvis.db`)

```mermaid
erDiagram
    settings {
        TEXT key PK
        TEXT value_json
        TEXT updated_at
    }
    memories {
        INTEGER id PK
        TEXT kind
        TEXT content
        TEXT tags
        INTEGER importance
        TEXT source
        TEXT created_at
        TEXT last_used_at
    }
    learned_rules {
        INTEGER id PK
        TEXT type
        TEXT scope
        TEXT stack
        TEXT title
        TEXT trigger_pattern
        TEXT prevention_rule
        REAL confidence
        INTEGER times_applied
        INTEGER active
        TEXT created_at
    }
    dev_tasks {
        INTEGER id PK
        TEXT title
        TEXT agent_cli
        TEXT workspace_path
        TEXT command_preview
        TEXT status
        TEXT risk_level
        INTEGER stage
        INTEGER exit_code
        TEXT output_tail
        TEXT created_at
        TEXT finished_at
    }
    activity_feed {
        INTEGER id PK
        TEXT category
        TEXT severity
        TEXT message
        TEXT created_at
    }
    token_sessions {
        TEXT session_id PK
        TEXT model
        INTEGER prompt_tokens
        INTEGER cached_tokens
        INTEGER response_tokens
        INTEGER thoughts_tokens
        INTEGER total_tokens
        INTEGER turns
        TEXT started_at
        TEXT updated_at
    }
```

---

## 6. Garantias de Segurança (`Security by Default`)

1. **Credenciais isoladas**: `GEMINI_API_KEY` é gravada exclusivamente em `.env` local (listado em `.gitignore`) com `chmod 0600` e descaracterizada via `mask_secret()` em todas as respostas HTTP/WS e mensagens de erro.
2. **Prevenção de XSS**: todas as listas dinâmicas do frontend são montadas via `document.createElement` + `textContent` (zero interpolação em `innerHTML`).
3. **Consentimento visual fail-closed**: qualquer frame enviado sem autorização prévia retorna `403` (REST) ou `vision.denied` (WS); capturas ficam restritas a `0600` e são excluídas fisicamente do disco no `revoke`.
4. **Safety Gate para comandos críticos**: padrões destrutivos (`rm -rf`, `git push`, `git reset --hard`, `DROP`, `TRUNCATE`, `DELETE FROM`, `sudo`, `--force`) ficam retidos em `pending_approval` até confirmação explícita do usuário.
5. **Prevenção de Path Traversal e Processos Zumbis**: workspaces são validados contra `WORKSPACES_ROOT` e todos os subprocessos rodam em `start_new_session=True` com encerramento via `os.killpg` em timeout ou cancelamento.
