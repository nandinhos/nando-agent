# N.A.N · Agente Pessoal Multimodal

Agente pessoal multimodal em **HUD de tela única** (FastAPI + WebSocket + SQLite FTS5 + Vanilla JS) com voz em tempo real (`gemini-4-live`), planos locais de assinatura (`gemini-cli`, `agy`, `claude`, `codex`, `opencode`, `ollama`), visão com consentimento estrito, autoaprendizagem persistente e Dev War Room.

## Execução Rápida

```bash
./run.sh
```

O servidor sobe em `http://127.0.0.1:8765`.

## Arquitetura

- **`backend/`**:
  - `app.py`: API REST (`/api/health`, `/api/config`, `/api/providers`, `/api/usage`, `/api/telemetry`, `/api/vision/*`, `/api/memories`, `/api/rules`, `/api/dev/*`) e WebSocket `/ws`.
  - `gemini_live.py`: núcleo híbrido `gemini-4-live` (WebSocket `v1beta`) com sessão sob demanda (*Lazy Live*), Auto-Sleep por inatividade, compressão de janela (`12k/4k` em modo econômico), `session_resumption`, `GoAway`, captura de `usage_metadata` e fallback `gemini-4-hydrogen` / CLIs locais.
  - `db.py`: SQLite WAL + FTS5 (`memories`, `learned_rules`, `dev_tasks`, `activity_feed`, `token_sessions`).
  - `providers.py`: descoberta automática de CLIs locais e failover em cadeia.
  - `dev_orchestrator.py`: classificação de risco, Gate de Segurança para comandos críticos, streaming de terminal e reconciliação de tarefas órfãs no startup.
  - `vision_doctor.py`: consentimento explícito (`snapshot` / `session_5m`, arquivos `0600` e remoção física no `revoke`), diagnóstico e despacho de correção visual.
- **`frontend/`**:
  - `index.html`, `css/tokens.css`, `css/hud.css`: HUD de 4 modos (`orbital`, `vision`, `dev`, `memory`), 5 temas e modais `<dialog>` nativos.
  - `js/pcm-worklet.js`, `js/audio.js`: captura PCM16 16kHz via `AudioWorkletNode` com **Noise Gate RMS local** (com *pre-roll* e *hangover*), anti-eco de TTS, reprodução PCM24kHz e Push-to-Talk (`Space`).
  - `js/vision.js`, `js/app.js`: visão multimodal, gestão em 1 clique do token `GEMINI_API_KEY` (`API KEY` no topo) e telemetria real de tokens.

## Gestão de Token & Pacote de Economia

- Clique em **`API KEY: OFF`** no topo do HUD para salvar, testar, trocar ou remover a `GEMINI_API_KEY` (salva localmente em `.env` com `chmod 0600`, ignorada no `.gitignore`).
- Sem chave configurada, o N.A.N opera normalmente via planos locais (`gemini-cli`, `agy`, etc.) + Web Speech STT/TTS.
- Com a chave ativa, o **Modo Econômico** reduz o consumo sem perda de qualidade:
  - **Noise Gate RMS** no navegador zera o envio de áudio em silêncio e dispara `audio_stream_end` nas pausas.
  - **Lazy Live Session + Auto-Sleep (90s)** conecta sob demanda e pausa quando ocioso.
  - **Compressão `12k → 4k`** evita crescimento composto da janela de áudio em conversas longas.
  - **Telemetria real (`usage_metadata`)** exibida no painel lateral `SISTEMAS (OBSERVED)` e em `GET /api/usage`.

## Testes

```bash
uv run pytest -v
```
