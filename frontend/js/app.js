import { JarvisAudio } from './audio.js';
import { JarvisVision } from './vision.js';

const stage = document.getElementById('hud-stage');
const coreStage = document.getElementById('core-stage');
const coreEl = document.getElementById('jarvis-core');
const waveEl = document.getElementById('audio-wave');
const statusText = document.getElementById('core-status-text');
const transcriptBox = document.getElementById('transcript-box');

// Inicializar 24 barras do espectro
for (let i = 0; i < 24; i++) {
  waveEl.appendChild(document.createElement('span'));
}
const waveBars = Array.from(waveEl.children);

const STATUS_LABELS = {
  ocioso: 'EM ESPERA',
  ouvindo: 'OUVINDO',
  pensando: 'PROCESSANDO',
  falando: 'TRANSMITINDO',
  alerta: 'ATENÇÃO',
};

const MODE_HEADINGS = {
  orbital: 'core-heading',
  vision: 'vision-heading',
  dev: 'dev-heading',
  memory: 'mem-heading',
};

const MODE_ORDER = {
  orbital: 0,
  vision: 1,
  dev: 2,
  memory: 3,
};

let glideTimer = null;

function isReducedMotion() {
  return (
    window.matchMedia('(prefers-reduced-motion: reduce)').matches ||
    document.documentElement.dataset.motion === 'reduced'
  );
}

let supportsDisplayTransitionCache;
function canTransitionDisplay() {
  if (supportsDisplayTransitionCache !== undefined) return supportsDisplayTransitionCache;
  if (!window.CSS?.supports?.('transition-behavior', 'allow-discrete') || !document.body) {
    return false;
  }
  const probe = document.createElement('div');
  probe.style.cssText = 'transition: display 1s allow-discrete !important; display: block;';
  document.body.appendChild(probe);
  getComputedStyle(probe).display;
  probe.style.display = 'none';
  supportsDisplayTransitionCache = getComputedStyle(probe).display === 'block';
  probe.remove();
  return supportsDisplayTransitionCache;
}

async function closeDialogSmooth(dialogEl) {
  if (!dialogEl || !dialogEl.open) return;
  const nativeSupported = window.CSS?.supports?.('overlay', 'auto') && canTransitionDisplay();
  if (!nativeSupported && !isReducedMotion()) {
    dialogEl.setAttribute('data-closing', '');
    const anims = dialogEl.getAnimations({ subtree: true });
    if (anims.length > 0) {
      await Promise.race([
        Promise.allSettled(anims.map((a) => a.finished)),
        new Promise((r) => setTimeout(r, 400)),
      ]);
    }
    if (!dialogEl.hasAttribute('data-closing')) return;
    dialogEl.removeAttribute('data-closing');
  }
  dialogEl.close();
}

let ws = null;
let currentSettings = null;
let pendingApprovalTaskId = null;
let visionAuthorized = false;
let pendingVisionSource = 'screen';
let pendingUploadFile = null;

const audio = new JarvisAudio({
  onLevel: (v) => coreEl.style.setProperty('--level', v.toFixed(3)),
  onBands: (bands) => {
    bands.forEach((val, idx) => {
      if (waveBars[idx]) waveBars[idx].style.height = `${Math.round(val * 100)}%`;
    });
  },
  onPcmChunk: (b64) => sendWs({ type: 'audio.chunk', data: b64 }),
  onSpeechEnd: () => sendWs({ type: 'audio.end' }),
  onTranscript: (text) => sendWs({ type: 'text.command', text }),
  onSpeakState: (speaking) => setCoreState(speaking ? 'falando' : 'ocioso'),
});

const vision = new JarvisVision({
  videoEl: document.getElementById('vision-video'),
  imgEl: document.getElementById('vision-preview-img'),
  placeholderEl: document.getElementById('vision-placeholder'),
  sourceLabelEl: document.getElementById('vision-source-label'),
  onFrame: (b64) => sendWs({ type: 'vision.frame', data: b64 }),
});

function sendWs(payload) {
  if (ws && ws.readyState === WebSocket.OPEN) {
    ws.send(JSON.stringify(payload));
  }
}

function setCoreState(state) {
  const s = STATUS_LABELS[state] ? state : 'ocioso';
  coreStage.dataset.state = s;
  statusText.textContent = STATUS_LABELS[s];
  document.querySelectorAll('.state-pill').forEach((pill) => {
    pill.classList.toggle('active', pill.dataset.pill === s);
  });
}

function appendTranscript(role, text) {
  const div = document.createElement('div');
  div.className = `tx-msg ${role}`;
  div.textContent = text;
  transcriptBox.appendChild(div);
  while (transcriptBox.children.length > 8) {
    transcriptBox.removeChild(transcriptBox.firstChild);
  }
  transcriptBox.scrollTop = transcriptBox.scrollHeight;
}

function switchMode(mode) {
  const target = MODE_HEADINGS[mode] ? mode : 'orbital';
  const current = stage.dataset.mode || 'orbital';
  if (current === target) return;

  let dir = 'forward';
  if (current === 'orbital' && target !== 'orbital') dir = 'expand';
  else if (current !== 'orbital' && target === 'orbital') dir = 'collapse';
  else dir = MODE_ORDER[target] > MODE_ORDER[current] ? 'forward' : 'backward';

  const update = () => {
    stage.dataset.mode = target;
    document.querySelectorAll('[data-mode-btn]').forEach((btn) => {
      btn.setAttribute('aria-pressed', String(btn.dataset.modeBtn === target));
    });
  };
  const focusTarget = () => document.getElementById(MODE_HEADINGS[target])?.focus();

  if (!document.startViewTransition || isReducedMotion()) {
    update();
    focusTarget();
  } else {
    document.documentElement.dataset.vtDir = dir;
    coreEl.classList.add('is-gliding');
    if (glideTimer) clearTimeout(glideTimer);
    glideTimer = window.setTimeout(() => coreEl.classList.remove('is-gliding'), 520);

    let tr;
    try {
      tr = document.startViewTransition({ update, types: [dir] });
    } catch {
      tr = document.startViewTransition(update);
    }
    tr.ready.catch(() => {});
    tr.finished.catch(() => {}).finally(() => {
      delete document.documentElement.dataset.vtDir;
      focusTarget();
    });
  }

  if (target === 'dev') loadDevData();
  if (target === 'vision') loadWorkspacesIntoSelect('vision-workspace-select');
  if (target === 'memory') loadMemoryData();
}

function applySettingsToDom(cfg) {
  currentSettings = cfg.settings;
  const { appearance, personality, voice, providers } = cfg.settings;

  const root = document.documentElement;
  root.dataset.preset = appearance.theme_preset || 'iron-blue';
  root.dataset.orb = appearance.orb_geometry || 'rings';
  root.dataset.density = appearance.hud_density || 'tactical';
  root.dataset.motion = appearance.reduced_motion === 'on' ? 'reduced' : 'normal';

  document.getElementById('brand-agent-name').textContent = personality.agent_name || 'J.A.R.V.I.S';
  document.getElementById('brand-user-sub').textContent = `ASSISTENTE PESSOAL · ${(personality.user_title || 'NANDO').toUpperCase()}`;
  const activePlan = (providers?.primary_brain || 'gemini-cli').toUpperCase();
  document.getElementById('engine-badge').textContent = `PLANO: ${activePlan}`;

  audio.updateSettings(voice);

  // Popular campos do modal
  document.getElementById('cfg-theme-preset').value = appearance.theme_preset;
  document.getElementById('cfg-orb-geometry').value = appearance.orb_geometry;
  document.getElementById('cfg-hud-density').value = appearance.hud_density;
  document.getElementById('cfg-reduced-motion').value = appearance.reduced_motion;

  document.getElementById('cfg-agent-name').value = personality.agent_name;
  document.getElementById('cfg-user-title').value = personality.user_title;
  document.getElementById('cfg-archetype').value = personality.archetype;
  document.getElementById('cfg-humor-level').value = personality.humor_level;
  document.getElementById('cfg-custom-directives').value = personality.custom_directives;

  document.getElementById('cfg-voice-engine').value = voice.engine;
  document.getElementById('cfg-voice-name').value = voice.voice_name;
  document.getElementById('cfg-thinking-level').value = voice.thinking_level;
  document.getElementById('cfg-activation-mode').value = voice.activation_mode;
  document.getElementById('cfg-speech-rate').value = voice.speech_rate;

  document.getElementById('cfg-gemini-masked').textContent = cfg.has_gemini_key
    ? `Chave ativa: ${cfg.gemini_key_masked}`
    : 'Nenhuma chave configurada (usando planos locais)';

  if (providers) {
    document.getElementById('cfg-primary-brain').value = providers.primary_brain || 'gemini-cli';
    document.getElementById('cfg-dev-provider').value = providers.dev_provider || 'gemini-cli';
    document.getElementById('cfg-prefer-plans').checked = Boolean(providers.prefer_subscription_plans);
    document.getElementById('cfg-auto-failover').checked = Boolean(providers.auto_failover);
    const ocModel = providers.provider_models?.opencode || 'opencode/gemini-4-carbon';
    const ocSel = document.getElementById('cfg-opencode-model');
    if (Array.from(ocSel.options).some((o) => o.value === ocModel)) {
      ocSel.value = ocModel;
    }
  }
}

function updateVisionStatusUi(st) {
  visionAuthorized = Boolean(st?.authorized);
  const btn = document.getElementById('btn-vision-privacy');
  if (visionAuthorized) {
    btn.setAttribute('aria-pressed', 'true');
    btn.textContent = `VISÃO ATIVA (${(st.source || 'tela').toUpperCase()}) · REVOGAR`;
  } else {
    btn.setAttribute('aria-pressed', 'false');
    btn.textContent = 'VISÃO: BLOQUEADA';
  }
}

function renderTelemetry(t) {
  if (!t) return;
  document.getElementById('tel-cpu').textContent = `${t.cpu_percent}%`;
  document.getElementById('tel-cpu-bar').style.width = `${t.cpu_percent}%`;
  document.getElementById('tel-ram').textContent = `${t.memory.percent}% (${t.memory.used_gb}/${t.memory.total_gb} GB)`;
  document.getElementById('tel-ram-bar').style.width = `${t.memory.percent}%`;
  document.getElementById('tel-load').textContent = String(t.load_1m);
  document.getElementById('tel-turns').textContent = String(t.session_turns);
  document.getElementById('tel-conns').textContent = `${t.connections_online}/${t.connections_total}`;
  document.getElementById('tel-latency').textContent = t.last_latency_ms != null ? `${t.last_latency_ms} ms` : '-- ms';

  const chips = document.getElementById('tel-chips');
  chips.innerHTML = '';
  Object.entries(t.connections || {}).forEach(([name, on]) => {
    const span = document.createElement('span');
    span.className = `chip ${on ? 'on' : 'off'}`;
    span.innerHTML = `<span class="dot"></span>${name}`;
    chips.appendChild(span);
  });
}

function renderActivity(items) {
  const feed = document.getElementById('activity-feed');
  feed.innerHTML = '';
  (items || []).forEach((it) => {
    const li = document.createElement('li');
    const time = (it.created_at || '').slice(11, 16) || '--:--';
    const color = it.severity === 'alert' ? 'var(--s-alert)' : it.severity === 'think' ? 'var(--s-think)' : 'var(--s-ok)';
    li.innerHTML = `<time>${time}</time><span><span class="dot" style="color:${color}"></span> ${it.message}</span>`;
    feed.appendChild(li);
  });
}

function renderPipeline(stages) {
  const pipe = document.getElementById('dev-pipeline');
  pipe.innerHTML = '';
  (stages || []).forEach((st) => {
    const div = document.createElement('div');
    div.className = `stage ${st.status}`;
    div.innerHTML = `<div class="n">${st.num}</div><h4>${st.name}</h4><p>${st.desc}</p>`;
    pipe.appendChild(div);
  });
}

function renderKanban(tasks) {
  const todo = document.getElementById('kanban-todo');
  const doing = document.getElementById('kanban-doing');
  const done = document.getElementById('kanban-done');
  todo.innerHTML = '';
  doing.innerHTML = '';
  done.innerHTML = '';

  (tasks || []).forEach((t) => {
    const card = document.createElement('div');
    card.className = 'card';
    card.innerHTML = `<div>#${t.id} ${t.title}</div><small>${t.agent_cli} · ${t.status}</small>`;
    if (t.status === 'pending_approval') {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'hud-btn';
      btn.style.marginTop = '6px';
      btn.textContent = 'REVISAR GATE';
      btn.addEventListener('click', () => openApprovalDialog(t));
      card.appendChild(btn);
    }
    if (t.status === 'running') doing.appendChild(card);
    else if (t.status === 'done' || t.status === 'failed' || t.status === 'cancelled') done.appendChild(card);
    else todo.appendChild(card);
  });
}

function openApprovalDialog(task) {
  pendingApprovalTaskId = task.id;
  document.getElementById('approval-desc').textContent = `A tarefa #${task.id} (${task.title}) foi classificada como risco CRÍTICO em ${task.workspace_path}. Confirma a execução?`;
  document.getElementById('approval-cmd').textContent = `${task.agent_cli}: ${task.command_preview}`;
  document.getElementById('approval-dialog').showModal();
}

async function loadWorkspacesIntoSelect(selectId) {
  const sel = document.getElementById(selectId);
  if (!sel || sel.options.length > 0) return;
  const wsRes = await fetch('/api/dev/workspaces');
  const wsData = await wsRes.json();
  (wsData.items || []).forEach((w) => {
    const opt = document.createElement('option');
    opt.value = w.path;
    opt.textContent = w.name;
    if (w.name === 'nando-agent') opt.selected = true;
    sel.appendChild(opt);
  });
}

async function loadDevData() {
  const [, tasksRes] = await Promise.all([
    loadWorkspacesIntoSelect('dev-workspace-select'),
    fetch('/api/dev/tasks'),
  ]);
  const tasksData = await tasksRes.json();
  renderPipeline(tasksData.pipeline);
  renderKanban(tasksData.items);
}

async function loadProvidersPanel(includeModels = false) {
  const res = await fetch(`/api/providers?include_models=${includeModels ? 1 : 0}`);
  const data = await res.json();
  const list = document.getElementById('providers-list');
  list.innerHTML = '';

  const ocSel = document.getElementById('cfg-opencode-model');
  const currentOc = ocSel.value;

  (data.items || []).forEach((p) => {
    if (p.id === 'opencode' && p.default_models?.length) {
      ocSel.innerHTML = '';
      p.default_models.forEach((m) => {
        const opt = document.createElement('option');
        opt.value = m;
        opt.textContent = m;
        ocSel.appendChild(opt);
      });
      if (Array.from(ocSel.options).some((o) => o.value === currentOc)) {
        ocSel.value = currentOc;
      }
    }

    const card = document.createElement('div');
    card.className = 'provider-card';
    const statusColor = p.available ? 'var(--s-ok)' : 'var(--s-alert)';
    card.innerHTML = `
      <div style="display:flex;justify-content:space-between;align-items:center;gap:6px">
        <b>${p.label}</b>
        <span class="mono" style="font-size:10px;color:${statusColor}">${p.available ? 'ONLINE' : 'AUSENTE'}</span>
      </div>
      <div class="mono faint" style="font-size:10px">${p.plan_badge} · Auth: ${p.auth_detected ? 'OK' : 'Pendente'}</div>
      <div style="display:flex;justify-content:space-between;align-items:center;gap:6px">
        <span class="mono muted" style="font-size:10px" data-test-out="${p.id}"></span>
        <button type="button" class="hud-btn" data-test-provider="${p.id}" style="padding:3px 8px;font-size:10px">TESTAR</button>
      </div>
    `;
    card.querySelector('[data-test-provider]').addEventListener('click', async (ev) => {
      const outEl = card.querySelector(`[data-test-out="${p.id}"]`);
      outEl.textContent = 'Testando...';
      ev.currentTarget.disabled = true;
      try {
        const tRes = await fetch(`/api/providers/${p.id}/test`, { method: 'POST' });
        const tData = await tRes.json();
        outEl.textContent = tData.ok ? `OK (${tData.latency_ms || 0}ms)` : `Falha: ${(tData.error || tData.text || '').slice(0, 40)}`;
      } finally {
        ev.currentTarget.disabled = false;
      }
    });
    list.appendChild(card);
  });
}

async function loadMemoryData(query = '') {
  const [memRes, rulesRes] = await Promise.all([
    fetch(`/api/memories?q=${encodeURIComponent(query)}`),
    fetch('/api/rules'),
  ]);
  const memData = await memRes.json();
  const rulesData = await rulesRes.json();

  const memList = document.getElementById('memory-list');
  memList.innerHTML = '';
  (memData.items || []).forEach((m) => {
    const div = document.createElement('div');
    div.className = 'mem-item';
    div.innerHTML = `<div class="mono faint" style="font-size:10px">${m.kind.toUpperCase()} · IMP ${m.importance}/5</div><div>${m.content}</div>`;
    memList.appendChild(div);
  });

  const rulesList = document.getElementById('rules-list');
  rulesList.innerHTML = '';
  const activeCount = (rulesData.items || []).filter((r) => r.active).length;
  document.getElementById('rules-badge').textContent = `${activeCount} regras`;

  (rulesData.items || []).forEach((r) => {
    const div = document.createElement('div');
    div.className = 'rule-item';
    div.innerHTML = `
      <div style="display:flex;justify-content:space-between;align-items:center;gap:8px">
        <b>${r.title}</b>
        <button type="button" class="hud-btn" data-toggle-rule="${r.id}" aria-pressed="${Boolean(r.active)}">${r.active ? 'ATIVA' : 'PAUSADA'}</button>
      </div>
      <div class="muted" style="font-size:12px;margin-top:4px">${r.prevention_rule}</div>
    `;
    div.querySelector('[data-toggle-rule]').addEventListener('click', async () => {
      await fetch(`/api/rules/${r.id}`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ active: !r.active }),
      });
      loadMemoryData(document.getElementById('memory-search-input').value);
    });
    rulesList.appendChild(div);
  });
}

function connectWs() {
  const proto = location.protocol === 'https:' ? 'wss' : 'ws';
  ws = new WebSocket(`${proto}://${location.host}/ws`);

  ws.onmessage = (event) => {
    const msg = JSON.parse(event.data);
    switch (msg.type) {
      case 'session.ready':
        applySettingsToDom(msg);
        updateVisionStatusUi(msg.vision_status);
        renderTelemetry(msg.telemetry);
        renderActivity(msg.activity);
        renderPipeline(msg.pipeline);
        renderKanban(msg.tasks);
        loadMemoryData();
        break;
      case 'config.synced':
        applySettingsToDom(msg);
        break;
      case 'vision.status':
        updateVisionStatusUi(msg.status);
        break;
      case 'vision.request_consent':
        requestVisionConsent(msg.source || 'screen', msg.reason || '');
        break;
      case 'vision.denied':
        appendTranscript('agent', msg.reason || 'Acesso visual bloqueado por privacidade.');
        break;
      case 'engine.changed':
        document.getElementById('engine-badge').textContent = `MOTOR: ${(msg.active_engine || '').toUpperCase()}`;
        break;
      case 'core.state':
        setCoreState(msg.state);
        break;
      case 'audio.chunk':
        audio.playPcm24kChunk(msg.data);
        break;
      case 'audio.interrupt':
        audio.interruptPlayback();
        break;
      case 'tts.speak':
        audio.speakLocal(msg.text);
        break;
      case 'transcript.user':
        appendTranscript('user', msg.text);
        break;
      case 'transcript.agent':
        appendTranscript('agent', msg.text);
        break;
      case 'hud.mode':
        switchMode(msg.mode);
        break;
      case 'telemetry.update':
        renderTelemetry(msg.telemetry);
        break;
      case 'dev.terminal_chunk': {
        const term = document.getElementById('dev-terminal');
        term.textContent += msg.chunk;
        term.scrollTop = term.scrollHeight;
        break;
      }
      case 'dev.task_updated':
        loadDevData();
        break;
      case 'dev.approval_required':
        openApprovalDialog(msg.task);
        break;
      case 'learning.batch':
      case 'learning.updated':
      case 'memory.updated':
        loadMemoryData();
        fetch('/api/activity').then((r) => r.json()).then((d) => renderActivity(d.items));
        break;
    }
  };

  ws.onclose = () => {
    window.setTimeout(connectWs, 2500);
  };
}

// ===== Bindings de UI =====
document.querySelectorAll('[data-mode-btn]').forEach((btn) => {
  btn.addEventListener('click', () => switchMode(btn.dataset.modeBtn));
});

document.getElementById('command-form').addEventListener('submit', (e) => {
  e.preventDefault();
  const input = document.getElementById('command-input');
  const text = input.value.trim();
  if (!text) return;
  sendWs({ type: 'text.command', text, include_vision: stage.dataset.mode === 'vision' });
  input.value = '';
});

document.getElementById('btn-mic').addEventListener('click', async (e) => {
  try {
    const active = await audio.toggleMic();
    e.currentTarget.setAttribute('aria-pressed', String(active));
    e.currentTarget.textContent = active ? 'MIC ON' : 'MIC OFF';
    setCoreState(active ? 'ouvindo' : 'ocioso');
  } catch (err) {
    appendTranscript('agent', `Erro no microfone: ${err.message}`);
  }
});

// ===== Fluxo de Consentimento de Visão & Dev Doctor =====
const visionConsentDialog = document.getElementById('vision-consent-dialog');

function requestVisionConsent(source = 'screen', reason = '', file = null) {
  pendingVisionSource = source;
  pendingUploadFile = file;
  const label = source === 'camera' ? 'Webcam Pessoal' : source === 'upload' ? 'Envio de Imagem' : 'Captura de Tela (Diagnóstico Dev/Layout)';
  document.getElementById('vision-consent-desc').textContent =
    reason || `O J.A.R.V.I.S solicita sua autorização explícita para acessar: ${label}.`;
  if (!visionConsentDialog.open) visionConsentDialog.showModal();
}

async function revokeAllVision() {
  vision.stop();
  const res = await fetch('/api/vision/revoke', { method: 'POST' });
  const st = await res.json();
  updateVisionStatusUi(st);
  document.getElementById('btn-cam').setAttribute('aria-pressed', 'false');
  document.getElementById('btn-screen').setAttribute('aria-pressed', 'false');
}

document.getElementById('vision-consent-deny').addEventListener('click', () => {
  pendingUploadFile = null;
  closeDialogSmooth(visionConsentDialog);
});

visionConsentDialog.addEventListener('cancel', (e) => {
  e.preventDefault();
  pendingUploadFile = null;
  closeDialogSmooth(visionConsentDialog);
});

document.getElementById('vision-consent-allow').addEventListener('click', async () => {
  const scope = document.getElementById('vision-consent-scope').value;
  visionConsentDialog.close();

  // Inicia captura no gesto do usuário imediatamente para não perder user-activation
  const consentPromise = fetch('/api/vision/consent', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ source: pendingVisionSource, scope }),
  }).then((r) => r.json());

  try {
    if (pendingVisionSource === 'camera') {
      await vision.startCamera();
      document.getElementById('btn-cam').setAttribute('aria-pressed', 'true');
    } else if (pendingVisionSource === 'screen') {
      await vision.startScreen();
      document.getElementById('btn-screen').setAttribute('aria-pressed', 'true');
    } else if (pendingVisionSource === 'upload' && pendingUploadFile) {
      vision.loadImageFile(pendingUploadFile);
      pendingUploadFile = null;
    }
    const st = await consentPromise;
    updateVisionStatusUi(st);
    switchMode('vision');
  } catch (err) {
    await revokeAllVision();
    appendTranscript('agent', `Captura cancelada ou negada pelo navegador: ${err.message}`);
  }
});

document.getElementById('btn-vision-privacy').addEventListener('click', async () => {
  if (visionAuthorized) {
    await revokeAllVision();
  } else {
    requestVisionConsent('screen');
  }
});

document.getElementById('btn-cam').addEventListener('click', async () => {
  if (visionAuthorized && vision.activeSource === 'Câmera ao vivo') {
    await revokeAllVision();
    return;
  }
  requestVisionConsent('camera');
});

document.getElementById('btn-screen').addEventListener('click', async () => {
  if (visionAuthorized && vision.activeSource === 'Captura de Tela') {
    await revokeAllVision();
    return;
  }
  requestVisionConsent('screen');
});

document.getElementById('vision-stop-btn').addEventListener('click', revokeAllVision);

document.getElementById('vision-snap-btn').addEventListener('click', async () => {
  if (!visionAuthorized) {
    requestVisionConsent('screen');
    return;
  }
  const b64 = vision.captureFrame();
  const reportEl = document.getElementById('vision-report');
  reportEl.textContent = 'Analisando quadro com o conector selecionado...';
  setCoreState('pensando');
  try {
    const res = await fetch('/api/vision/diagnose', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        frame_b64: b64,
        hint: document.getElementById('vision-hint-input').value.trim(),
        workspace_path: document.getElementById('vision-workspace-select').value,
        provider_id: document.getElementById('vision-provider-select').value,
      }),
    });
    const data = await res.json();
    if (!res.ok) {
      reportEl.textContent = `Erro: ${data.detail || 'Falha ao diagnosticar.'}`;
    } else {
      const header = data.provider_used ? `[Conector: ${data.provider_used}]\n\n` : '';
      reportEl.textContent = header + (data.text || data.error || 'Sem retorno.');
    }
  } finally {
    setCoreState('ocioso');
  }
});

document.getElementById('vision-fix-btn').addEventListener('click', async () => {
  if (!visionAuthorized) {
    requestVisionConsent('screen');
    return;
  }
  const b64 = vision.captureFrame();
  const reportEl = document.getElementById('vision-report');
  reportEl.textContent = 'Despachando correção visual para o Dev War Room...';
  const res = await fetch('/api/vision/fix-layout', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      frame_b64: b64,
      hint: document.getElementById('vision-hint-input').value.trim(),
      workspace_path: document.getElementById('vision-workspace-select').value,
      provider_id: document.getElementById('vision-provider-select').value,
    }),
  });
  const data = await res.json();
  if (!res.ok) {
    reportEl.textContent = `Erro: ${data.detail || 'Falha ao despachar correção.'}`;
    return;
  }
  switchMode('dev');
});

document.getElementById('vision-file-input').addEventListener('change', (e) => {
  const file = e.target.files?.[0];
  if (!file) return;
  if (!visionAuthorized) {
    requestVisionConsent('upload', `Autoriza enviar a imagem "${file.name}" para análise?`, file);
    return;
  }
  vision.loadImageFile(file);
});

document.getElementById('dev-dispatch-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  const input = document.getElementById('dev-command-input');
  const cmd = input.value.trim();
  if (!cmd) return;
  const cli = document.getElementById('dev-cli-select').value;
  const wsPath = document.getElementById('dev-workspace-select').value;
  await fetch('/api/dev/dispatch', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      title: `${cli}: ${cmd.slice(0, 40)}`,
      agent_cli: cli,
      command_or_prompt: cmd,
      workspace_path: wsPath,
    }),
  });
  input.value = '';
  loadDevData();
});

document.getElementById('dev-clear-term').addEventListener('click', () => {
  document.getElementById('dev-terminal').textContent = '';
});

document.getElementById('memory-search-input').addEventListener('input', (e) => {
  loadMemoryData(e.target.value);
});

document.getElementById('btn-add-memory').addEventListener('click', async () => {
  const content = prompt('Digite a memória ou preferência a salvar:');
  if (!content) return;
  await fetch('/api/memories', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ content, kind: 'fact', importance: 4 }),
  });
  loadMemoryData();
});

document.getElementById('btn-add-rule').addEventListener('click', async () => {
  const prevention_rule = prompt('Digite a regra permanente para o J.A.R.V.I.S:');
  if (!prevention_rule) return;
  await fetch('/api/rules', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      title: prevention_rule.slice(0, 56),
      prevention_rule,
      trigger_pattern: 'Adicionada manualmente',
    }),
  });
  loadMemoryData();
});

document.getElementById('btn-export-dev-memory').addEventListener('click', async () => {
  const res = await fetch('/api/memory/export-dev-memory');
  const data = await res.json();
  const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = 'jarvis-dev-memory-export.json';
  a.click();
  URL.revokeObjectURL(url);
});

// Modal de Configurações (Tabs + Salvar + Fallback de light dismiss)
const settingsDialog = document.getElementById('settings-dialog');
document.getElementById('btn-settings').addEventListener('click', () => {
  loadProvidersPanel(true);
  if (!settingsDialog.open) settingsDialog.showModal();
});
document.getElementById('settings-close').addEventListener('click', () => closeDialogSmooth(settingsDialog));
settingsDialog.addEventListener('cancel', (e) => {
  e.preventDefault();
  closeDialogSmooth(settingsDialog);
});

if (!('closedBy' in HTMLDialogElement.prototype)) {
  const outside = (e, d) => {
    const r = d.getBoundingClientRect();
    return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
  };
  let pressedOutside = false;
  settingsDialog.addEventListener('pointerdown', (e) => { pressedOutside = outside(e, settingsDialog); });
  settingsDialog.addEventListener('pointerup', (e) => { if (pressedOutside && outside(e, settingsDialog)) closeDialogSmooth(settingsDialog); });
}

document.querySelectorAll('[data-tab]').forEach((tab) => {
  tab.addEventListener('click', () => {
    const name = tab.dataset.tab;
    document.querySelectorAll('[data-tab]').forEach((t) => t.setAttribute('aria-pressed', String(t === tab)));
    document.querySelectorAll('[data-tab-panel]').forEach((p) => {
      p.hidden = p.dataset.tabPanel !== name;
    });
  });
});

document.getElementById('btn-test-voice').addEventListener('click', () => {
  audio.updateSettings({
    speech_rate: Number(document.getElementById('cfg-speech-rate').value || 1.05),
  });
  audio.speakLocal('Sistemas de voz do Jarvis calibrados e prontos, Nando.');
});

document.getElementById('settings-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  const keyVal = document.getElementById('cfg-gemini-key').value.trim();
  const payload = {
    appearance: {
      theme_preset: document.getElementById('cfg-theme-preset').value,
      orb_geometry: document.getElementById('cfg-orb-geometry').value,
      hud_density: document.getElementById('cfg-hud-density').value,
      reduced_motion: document.getElementById('cfg-reduced-motion').value,
    },
    personality: {
      agent_name: document.getElementById('cfg-agent-name').value.trim() || 'J.A.R.V.I.S',
      user_title: document.getElementById('cfg-user-title').value.trim() || 'Nando',
      archetype: document.getElementById('cfg-archetype').value,
      humor_level: Number(document.getElementById('cfg-humor-level').value),
      custom_directives: document.getElementById('cfg-custom-directives').value.trim(),
    },
    voice: {
      engine: document.getElementById('cfg-voice-engine').value,
      voice_name: document.getElementById('cfg-voice-name').value,
      thinking_level: document.getElementById('cfg-thinking-level').value,
      activation_mode: document.getElementById('cfg-activation-mode').value,
      speech_rate: Number(document.getElementById('cfg-speech-rate').value),
    },
    providers: {
      primary_brain: document.getElementById('cfg-primary-brain').value,
      dev_provider: document.getElementById('cfg-dev-provider').value,
      prefer_subscription_plans: document.getElementById('cfg-prefer-plans').checked,
      auto_failover: document.getElementById('cfg-auto-failover').checked,
      provider_models: {
        ...(currentSettings?.providers?.provider_models || {}),
        opencode: document.getElementById('cfg-opencode-model').value,
      },
    },
  };
  if (keyVal) payload.gemini_api_key = keyVal;

  const res = await fetch('/api/config', {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  const updated = await res.json();
  applySettingsToDom(updated);
  document.getElementById('cfg-gemini-key').value = '';
  closeDialogSmooth(settingsDialog);
});

// Modal de Aprovação Crítica
const approvalDialog = document.getElementById('approval-dialog');
approvalDialog.addEventListener('cancel', (e) => {
  e.preventDefault();
  closeDialogSmooth(approvalDialog);
});
document.getElementById('approval-cancel').addEventListener('click', async () => {
  if (pendingApprovalTaskId != null) {
    await fetch(`/api/dev/tasks/${pendingApprovalTaskId}/cancel`, { method: 'POST' });
    pendingApprovalTaskId = null;
  }
  closeDialogSmooth(approvalDialog);
  loadDevData();
});
document.getElementById('approval-confirm').addEventListener('click', async () => {
  if (pendingApprovalTaskId != null) {
    await fetch(`/api/dev/tasks/${pendingApprovalTaskId}/approve`, { method: 'POST' });
    pendingApprovalTaskId = null;
  }
  closeDialogSmooth(approvalDialog);
  loadDevData();
});

// Carregar lista de vozes disponíveis
fetch('/api/voices').then((r) => r.json()).then((d) => {
  const sel = document.getElementById('cfg-voice-name');
  (d.voices || []).forEach((v) => {
    const opt = document.createElement('option');
    opt.value = v.name;
    opt.textContent = `${v.name} — ${v.tone}`;
    sel.appendChild(opt);
  });
});

// API global retrocompatível com jarvis_nando.html
window.jarvis = {
  setState: setCoreState,
  setLevel: (v) => coreEl.style.setProperty('--level', Math.max(0, Math.min(1, v))),
  setMode: switchMode,
  speak: (text) => audio.speakLocal(text),
  captureSnapshot: () => vision.captureFrame(),
};

connectWs();
window.setInterval(() => sendWs({ type: 'telemetry.ping' }), 5000);
