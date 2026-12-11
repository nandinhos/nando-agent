<div align="center">

<img src="docs/assets/nan-hero-banner.jpg" alt="N.A.N · Agente Pessoal Multimodal" width="100%" />

# N.A.N · Agente Pessoal Multimodal

**HUD Tático de Tela Única com Voz em Tempo Real, Visão Privada, Autoaprendizagem FTS5 e Orquestração Dev**

[![Versão](https://img.shields.io/badge/versão-v0.2.1-3b82f6?style=for-the-badge)](https://github.com/nandinhos/nando-agent/releases)
[![Python](https://img.shields.io/badge/Python-3.12%2B-3776AB?style=for-the-badge&logo=python&logoColor=white)](pyproject.toml)
[![FastAPI](https://img.shields.io/badge/FastAPI-WebSocket-009688?style=for-the-badge&logo=fastapi&logoColor=white)](backend/app.py)
[![Gemini 4 Live](https://img.shields.io/badge/Gemini_4_Live-Bidi_Audio-4285F4?style=for-the-badge&logo=googlegemini&logoColor=white)](backend/gemini_live.py)
[![SQLite FTS5](https://img.shields.io/badge/SQLite-WAL_%2B_FTS5-003B57?style=for-the-badge&logo=sqlite&logoColor=white)](backend/db.py)
[![Pytest](https://img.shields.io/badge/Pytest-15%2F15_Passing-22c55e?style=for-the-badge&logo=pytest&logoColor=white)](tests/test_jarvis_backend.py)
[![Segurança](https://img.shields.io/badge/.env-chmod_0600-f59e0b?style=for-the-badge)](backend/config.py)

[Visão Geral](#-visão-geral) · [Showcase do HUD](#-showcase-visual-do-hud-em-produção) · [Arquitetura](#-arquitetura-multimodal-híbrida) · [Pacote de Economia](#-pacote-de-economia--telemetria-real-de-tokens) · [Início Rápido](#-início-rápido) · [Documentação Técnica](#-documentação-técnica)

</div>

---

## ⚡ Visão Geral

O **N.A.N** é um agente pessoal multimodal projetado em **arquitetura híbrida** sobre um **HUD tático de tela única** (`http://127.0.0.1:8765`), unindo conversa por voz bidirecional de baixíssima latência, visão computacional sob consentimento explícito, memória persistente indexada em SQLite FTS5 e despacho seguro de tarefas de engenharia para CLIs locais.

- **Operação Híbrida Inteligente**: converse com áudio nativo 24kHz e *barge-in* via **Gemini 4 Live** (ou sem custo via Web Speech + **planos locais** `gemini-cli`, `agy`, `claude`, `codex`, `opencode`, `ollama`), enquanto tarefas pesadas de código rodam nas suas assinaturas locais com **failover automático**.
- **Economia Máxima Sem Perda de Qualidade**: **Noise Gate RMS** em `AudioWorkletNode`, sessão **Lazy Live** sob demanda, **Auto-Sleep (90s)**, compressão deslizante `12k → 4k` e medidor em tempo real de `usage_metadata` direto no HUD.
- **Privacidade & Safety Gate by Design**: zero captura visual sem autorização explícita (`0600` + remoção física ao revogar), mascaramento estrito de segredos e retenção obrigatória (`pending_approval`) para comandos críticos.

---

## 🖥️ Showcase Visual do HUD em Produção

Capturas reais do HUD em execução local (`1440×900`), com View Transitions espaciais entre os 4 modos sem recarregar a página:

<table>
  <tr>
    <td width="50%" align="center">
      <img src="docs/assets/nan-hud-orbital.png" alt="Modo 01 Orbital do N.A.N" />
      <br />
      <sub><b>01 ORBITAL</b> — Telemetria do host (CPU, RAM, Load), medidor real de tokens/cache, núcleo reativo 60fps e feed de aprendizado.</sub>
    </td>
    <td width="50%" align="center">
      <img src="docs/assets/nan-hud-dev-war-room.png" alt="Modo 03 Dev War Room do N.A.N" />
      <br />
      <sub><b>03 DEV WAR ROOM</b> — Seletor de workspaces, pipeline em 6 estágios, Kanban com Safety Gate e terminal streaming em tempo real.</sub>
    </td>
  </tr>
</table>

### Os 4 Modos do Palco Único

| Modo | Atalho / Comando | O que entrega |
| :--- | :--- | :--- |
| **`01 ORBITAL`** | `"modo orbital"` | Núcleo orbital reativo (`rings` / `reactor` / `minimal`), telemetria `OBSERVED` do Linux, medidor de tokens e feed de atividade. |
| **`02 VISÃO`** | `"modo visão"` | **Dev & Layout Doctor**: captura de tela, webcam ou upload (1 FPS JPEG ≤ 1600px) com diagnóstico e despacho cirúrgico de correção CSS/HTML. |
| **`03 DEV WAR ROOM`** | `"modo dev"` | Orquestração por voz/texto para `gemini-cli`, `agy`, `claude`, `codex`, `opencode` ou `shell`, com classificação de risco e Gate de Segurança. |
| **`04 MEMÓRIA`** | `"modo memória"` | Busca instantânea **SQLite FTS5**, gestão de regras permanentes injetadas no prompt e exportação JSON compatível com `dev-memory`. |

---

## 🧠 Arquitetura Multimodal Híbrida

<div align="center">
  <img src="docs/assets/nan-architecture-visual.jpg" alt="Arquitetura Híbrida N.A.N" width="92%" />
</div>

```mermaid
flowchart LR
    subgraph HUD["Frontend · HUD de Tela Única (Vanilla JS)"]
        MIC["AudioWorkletNode<br/>PCM16 16kHz + Noise Gate RMS"]
        CAM["JarvisVision<br/>Tela · Webcam · Upload (1 FPS)"]
        UI["4 Modos + View Transitions<br/>+ Gestão Token API"]
    end

    subgraph CORE["Backend · FastAPI + WebSocket (127.0.0.1:8765)"]
        ENG["JarvisSessionEngine<br/>Lazy Live + Auto-Sleep + Failover"]
        LRN["self_learning.py<br/>Regras & Personalidade Dinâmica"]
        ORCH["DevOrchestrator<br/>Safety Gate + Terminal Streaming"]
        DB[("SQLite WAL + FTS5<br/>Memórias · Regras · Tokens")]
    end

    subgraph ENGINES["Motores de Inferência"]
        LIVE["Gemini 4 Live (v1beta)<br/>Áudio 24kHz · Compression 12k/4k"]
        CLIS["CLIs Locais de Assinatura<br/>gemini-cli · agy · claude · codex · opencode · ollama"]
    end

    MIC -->|"Zero envio no silêncio"| ENG
    CAM -->|"Consentimento 0600"| ENG
    UI <-->|"WS /ws + REST"| ENG
    ENG <--> LRN
    ENG <--> DB
    ORCH <--> DB
    ENG <-->|"Sob Demanda"| LIVE
    ENG -->|"Tools NON_BLOCKING"| CLIS
    ORCH -->|"killpg isolado"| CLIS
```

---

## 💰 Pacote de Economia & Telemetria Real de Tokens

Na Gemini Live API, cada sessão WebSocket aberta equivale a **1 solicitação** e o contexto de áudio acumula ao longo dos turnos. O **N.A.N** aplica **5 camadas automáticas** para reduzir o consumo em até **50%–80%** mantendo a naturalidade da conversa:

1. **Noise Gate RMS no `AudioWorkletNode`** ([`pcm-worklet.js`](frontend/js/pcm-worklet.js)): bloqueia silêncio ambiente (`RMS < 0.012`), preserva `128ms` de *pre-roll* para não cortar a primeira sílaba, aplica *hangover* de `~640ms` e dispara `audio_stream_end=True` automaticamente nas pausas.
2. **Conexão Sob Demanda (*Lazy Live Session*)**: abrir o navegador em `http://127.0.0.1:8765` consome **0 solicitações**; a sessão Live só abre quando você liga o microfone (`MIC ON` / `Space`) ou envia um comando.
3. **Auto-Sleep de Inatividade (`90s`)**: após 90 segundos sem voz ou comandos, o `_idle_watchdog` encerra a sessão Live de forma limpa — evitando cobrança ociosa e o erro de timeout `1008` (`120s`).
4. **Compressão Deslizante (`12k → 4k` tokens)**: no Modo Econômico (ativo por padrão), `context_window_compression` evita o crescimento composto de tokens em conversas longas (`25k → 8k` quando desativado).
5. **Telemetria Real (`usage_metadata`)**: cada turno persiste `prompt_tokens`, `cached_tokens`, `response_tokens` e `total_tokens` em `token_sessions` (SQLite), exibidos ao vivo no painel **`SISTEMAS (OBSERVED)`** e em `GET /api/usage`.

---

## 🛡️ Segurança & Privacidade by Design

| Camada | Garantia Implementada (`OBSERVED`) |
| :--- | :--- |
| **Credenciais (`.env 0600`)** | `GEMINI_API_KEY` gravada apenas em `.env` local (`chmod 0600`, ignorado no Git) e mascarada via `mask_secret()` em todas as respostas e logs. |
| **Prevenção de XSS** | Todo o frontend constrói listas dinâmicas exclusivamente via `document.createElement` + `textContent` (zero `innerHTML` com dados externos). |
| **Privacidade Visual Estrita** | Capturas sem autorização retornam `403` (REST) ou `vision.denied` (WS); arquivos ficam em `0600` e são **excluídos do disco** ao revogar. |
| **Safety Gate de Engenharia** | Comandos destrutivos (`rm -rf`, `git push`, `git reset --hard`, `DROP`, `TRUNCATE`, `DELETE FROM`, `sudo`, `--force`) ficam retidos em `pending_approval`. |
| **Isolamento de Processos** | Workspaces validados contra `WORKSPACES_ROOT`; subprocessos em `start_new_session=True` com `os.killpg` e reconciliação de tarefas órfãs no startup. |

---

## 🚀 Início Rápido

### Pré-requisitos
- **Linux** com Python `>= 3.12` e [`uv`](https://docs.astral.sh/uv/)
- Opcional: CLIs locais autenticados (`gemini`, `agy`, `claude`, `codex`, `opencode`, `ollama`) e/ou uma `GEMINI_API_KEY` do [Google AI Studio](https://aistudio.google.com/apikey).

### Subir o Servidor Local

```bash
git clone https://github.com/nandinhos/nando-agent.git
cd nando-agent
./run.sh
```

Acesse **`http://127.0.0.1:8765`** no navegador.

### Configurar, Testar ou Trocar o Token API no Próprio HUD

1. Clique em **`API KEY: OFF`** na barra superior direita.
2. Cole sua chave `AIza...` no card **TOKEN GEMINI API** (use **`MOSTRAR`** se quiser conferir).
3. Clique em **`SALVAR / TROCAR TOKEN`** — o motor alterna imediatamente para **`gemini-4-live`** sem reiniciar o servidor.
4. Use **`TESTAR TOKEN`** para validar a autenticação real na Gemini API (`v1beta`) e **`REMOVER TOKEN`** caso queira retornar aos planos locais.

---

## 📚 Documentação Técnica

- **[`docs/ARQUITETURA.md`](docs/ARQUITETURA.md)** — Diagramas Mermaid completos (macro, sequência de voz e ER SQLite), mapa de módulos, endpoints REST, eventos WebSocket e modelo de segurança.
- **[`docs/GUIA_ECONOMIA_E_OPERACAO.md`](docs/GUIA_ECONOMIA_E_OPERACAO.md)** — Comparativo entre planos locais vs. Gemini 4 Live, créditos do AI Pro/Ultra, detalhes do Pacote de Economia e guia de comandos por voz/texto.

---

## ✅ Verificação & Testes

```bash
uv run pytest -v
```

Suíte determinística atual com **15 testes passando** cobrindo mascaramento de segredos, `chmod 0600`, busca FTS5, autoaprendizagem, Safety Gate crítico, failover de provedores, gate de visão, rejeição de base64 inválido, troca/remoção de token, migração `J.A.R.V.I.S → N.A.N`, compressão `12k/4k` e telemetria `usage_metadata`.

---

<div align="center">
  <sub>Versionado em <b>v0.2.1</b> · Construído com FastAPI, Google GenAI SDK e Vanilla Web Platform.</sub>
</div>
