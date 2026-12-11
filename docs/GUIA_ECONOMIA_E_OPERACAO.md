# Guia Operacional & Pacote de Economia de Tokens · N.A.N

Este guia explica como operar o **N.A.N** no dia a dia com máxima fluidez de voz, segurança e controle total de consumo de tokens.

---

## 1. Modos de Operação (Com ou Sem API Key)

O **N.A.N** foi projetado com arquitetura híbrida para nunca depender de um único provedor:

| Modo | Requisito | Voz | Engenharia / Dev War Room | Custo de API |
| :--- | :--- | :--- | :--- | :--- |
| **Planos Locais (Padrão sem chave)** | CLIs locais autenticados (`gemini-cli`, `agy`, `claude`, `codex`, `opencode`, `ollama`) | Web Speech API (`pt-BR`) | Assinatura local + Failover automático | **\$0 na API** |
| **Híbrido Premium (`gemini-4-live` + CLIs)** | `GEMINI_API_KEY` configurada no HUD (Free Tier ou créditos Pro/Ultra no AI Studio) | **Gemini 4 Live WebSocket** (áudio 24kHz nativo + *barge-in*) | Ferramentas `NON_BLOCKING` despacham para `agy` / `gemini-cli` | **Apenas tokens de conversa na Live API** |

---

## 2. Configurando, Testando e Trocando o Token no HUD

1. Abra `http://127.0.0.1:8765`.
2. Clique em **`API KEY: OFF`** no canto superior direito (ao lado de `CONFIGURAÇÕES`).
3. No card **TOKEN GEMINI API**:
   - Cole sua chave do [Google AI Studio](https://aistudio.google.com/apikey) (use **`MOSTRAR`** para conferir se desejar).
   - Clique em **`SALVAR / TROCAR TOKEN`** — a chave é salva localmente em `.env` (`chmod 0600`) e o motor muda imediatamente para `gemini-4-live`.
   - Clique em **`TESTAR TOKEN`** para validar a autenticação real na Gemini API (`v1beta`) e medir a latência.
   - Para trocar por outra chave depois, basta colar a nova e clicar em **`SALVAR / TROCAR TOKEN`**.
   - Para voltar aos planos locais a qualquer momento, clique em **`REMOVER TOKEN`**.

> **Dica de Créditos do Google AI Plan**: assinantes individuais **Google AI Pro** (\$10/mês) e titulares **Google AI Ultra** (\$40/mês 5x ou \$100/mês 20x) podem resgatar créditos mensais promocionais direto no menu **Claim free API credits** do Google AI Studio (com validade de 12 meses cada) e configurar um **Spend Cap** em `aistudio.google.com/spend`.

---

## 3. Como o Pacote de Economia Reduz Tokens Sem Perder Qualidade

Na Gemini Live API, cada sessão WebSocket aberta conta como **1 solicitação**, e os tokens de áudio de entrada acumulam na janela de contexto ao longo dos turnos. O N.A.N aplica **5 camadas automáticas de economia**:

1. **Noise Gate RMS no `AudioWorkletNode`** (`frontend/js/pcm-worklet.js`):
   - Calcula a energia RMS de cada bloco de `128ms` (`2048` amostras a `16kHz`).
   - Silêncio abaixo de `0.012` **não é transmitido** (0 tokens gastos no silêncio).
   - Mantém *pre-roll* de `128ms` antes da voz e *hangover* de `~640ms` após a pausa — nunca corta sílabas e dispara `audio_stream_end=True` ao concluir a frase.
2. **Conexão Sob Demanda (*Lazy Live Session*)**:
   - Abrir a página do HUD **não abre** conexão na Gemini Live API.
   - A sessão só é estabelecida quando você ativa o microfone (`MIC ON` / Push-to-Talk) ou envia um comando de texto.
3. **Auto-Sleep de Inatividade (90s)**:
   - Se você ficar 90 segundos sem falar nem enviar comandos, o `_idle_watchdog` encerra a sessão Live com segurança, evitando cobranças ociosas e o erro de timeout `1008` (120s) do servidor.
4. **Compressão de Janela (`12k → 4k` tokens)**:
   - Com o **Modo Econômico** ativo (padrão), o `context_window_compression` compacta o histórico ao atingir `12.000` tokens mantendo `4.000` tokens deslizantes recentes — reduzindo drasticamente o efeito composto de reprocessamento em sessões longas.
   - Se preferir retenção de histórico mais longa, desmarque **Modo Econômico** em **Configurações → Voz & Cérebro** para usar `25.000 → 8.000`.
5. **Telemetria Real (`usage_metadata`)**:
   - A cada turno respondido pela Live API, o painel **SISTEMAS (OBSERVED)** atualiza em tempo real:
     - Estado da sessão (`SOB DEMANDA` vs `CONECTADA`)
     - Tokens da sessão atual (`Entrada / Saída`)
     - Tokens reaproveitados em cache + total do dia
     - Total de solicitações (sessões) no dia
   - Também acessível via `GET /api/usage`.

---

## 4. Boas Práticas de Uso Diário

- **Fones de ouvido** em modo VAD contínuo evitam retorno de áudio do alto-falante no microfone e garantem *barge-in* limpo.
- **Push-to-Talk (`Space`)**: em ambientes barulhentos, selecione `Push-to-Talk (Espaço)` em **Configurações → Voz & Cérebro** para transmitir apenas enquanto segura a barra de espaço.
- **Visão sob demanda**: prefira o escopo **`Captura sob demanda (Snapshot pontual)`** ao diagnosticar bugs/layout em vez de `Sessão 5 minutos (1 FPS)` para economizar dezenas de milhares de tokens de vídeo.
- **Comandos rápidos de voz/texto**:
  - `"N.A.N, aprenda que sempre rodamos pytest antes do commit"` → grava regra ativa no prompt.
  - `"N.A.N, lembre-se que o projeto principal usa FastAPI e SQLite"` → salva memória indexada em FTS5.
  - `"modo orbital"` / `"modo visão"` / `"modo dev"` / `"modo memória"` → alterna o HUD.
  - `"use o agy"` / `"use o gemini"` / `"use o claude"` / `"use o codex"` / `"use o opencode"` → troca o conector principal na hora.
  - `"agy: revise o arquivo backend/app.py"` ou `"rode pytest -q"` → despacha direto no Dev War Room.
  - `"aprovar tarefa 3"` → libera tarefa retida no Gate de Segurança.
