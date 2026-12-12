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
let activeTerminalTaskId = null;
const TERM_PLACEHOLDER = '$ Aguardando despacho de tarefa...';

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

  const agentName = personality.agent_name || 'N.A.N';
  document.title = `${agentName} · Agente Pessoal`;
  document.getElementById('brand-agent-name').textContent = agentName;
  document.getElementById('brand-user-sub').textContent = `ASSISTENTE PESSOAL · ${(personality.user_title || 'NANDO').toUpperCase()}`;
  const activePlan = (providers?.primary_brain || 'gemini-cli').toUpperCase();
  document.getElementById('engine-badge').textContent =
    cfg.active_engine === 'gemini-4-live' ? 'MOTOR: GEMINI-4-LIVE' : `PLANO: ${activePlan}`;

  audio.updateSettings(voice);
  if (cfg.active_engine) {
    audio.setActiveEngine(cfg.active_engine);
  }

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
  const econEl = document.getElementById('cfg-economy-mode');
  if (econEl) econEl.checked = voice.economy_mode !== false;
  const gateEl = document.getElementById('cfg-noise-gate');
  if (gateEl) gateEl.checked = voice.noise_gate !== false;

  document.getElementById('cfg-gemini-masked').textContent = cfg.has_gemini_key
    ? `Chave ativa: ${cfg.gemini_key_masked}`
    : 'Nenhuma chave configurada (usando planos locais)';

  const apiKeyBtn = document.getElementById('btn-api-key');
  if (apiKeyBtn) {
    apiKeyBtn.setAttribute('aria-pressed', String(Boolean(cfg.has_gemini_key)));
    apiKeyBtn.textContent = cfg.has_gemini_key ? 'API KEY: ATIVA' : 'API KEY: OFF';
  }
  const removeKeyBtn = document.getElementById('btn-remove-gemini-key');
  if (removeKeyBtn) {
    removeKeyBtn.disabled = !cfg.has_gemini_key;
  }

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

function renderTokenUsage(u) {
  if (!u) return;
  const liveEl = document.getElementById('tel-live-state');
  const sessEl = document.getElementById('tel-tokens-session');
  const todayEl = document.getElementById('tel-tokens-today');
  const reqEl = document.getElementById('tel-requests-today');

  if (liveEl) {
    liveEl.textContent = u.live_connected ? 'CONECTADA' : 'SOB DEMANDA';
    liveEl.style.color = u.live_connected ? 'var(--s-ok)' : 'var(--muted)';
  }
  const s = u.session || {};
  if (sessEl) {
    sessEl.textContent = `${(s.prompt_tokens || 0).toLocaleString('pt-BR')} / ${(s.response_tokens || 0).toLocaleString('pt-BR')}`;
  }
  const td = u.today || {};
  if (todayEl) {
    todayEl.textContent = `${(s.cached_tokens || 0).toLocaleString('pt-BR')} cache · ${(td.total_tokens || 0).toLocaleString('pt-BR')} hoje`;
  }
  if (reqEl) {
    reqEl.textContent = `${td.requests || 0} req`;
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
  if (t.token_usage) renderTokenUsage(t.token_usage);

  const chips = document.getElementById('tel-chips');
  chips.replaceChildren();
  Object.entries(t.connections || {}).forEach(([name, on]) => {
    const span = document.createElement('span');
    span.className = `chip ${on ? 'on' : 'off'}`;
    const dot = document.createElement('span');
    dot.className = 'dot';
    span.append(dot, document.createTextNode(name));
    chips.appendChild(span);
  });
}

function renderActivity(items) {
  const feed = document.getElementById('activity-feed');
  feed.replaceChildren();
  (items || []).forEach((it) => {
    const li = document.createElement('li');
    const timeEl = document.createElement('time');
    timeEl.textContent = (it.created_at || '').slice(11, 16) || '--:--';
    const msgWrap = document.createElement('span');
    const dot = document.createElement('span');
    dot.className = 'dot';
    dot.style.color = it.severity === 'alert' ? 'var(--s-alert)' : it.severity === 'think' ? 'var(--s-think)' : 'var(--s-ok)';
    msgWrap.append(dot, document.createTextNode(` ${it.message || ''}`));
    li.append(timeEl, msgWrap);
    feed.appendChild(li);
  });
}

function renderPipeline(stages) {
  const pipe = document.getElementById('dev-pipeline');
  pipe.replaceChildren();
  (stages || []).forEach((st) => {
    const div = document.createElement('div');
    div.className = `stage ${st.status}`;
    const numEl = document.createElement('div');
    numEl.className = 'n';
    numEl.textContent = st.num;
    const h4 = document.createElement('h4');
    h4.textContent = st.name;
    const p = document.createElement('p');
    p.textContent = st.desc;
    div.append(numEl, h4, p);
    pipe.appendChild(div);
  });
}

function renderKanban(tasks) {
  const todo = document.getElementById('kanban-todo');
  const doing = document.getElementById('kanban-doing');
  const done = document.getElementById('kanban-done');
  todo.replaceChildren();
  doing.replaceChildren();
  done.replaceChildren();

  (tasks || []).forEach((t) => {
    const card = document.createElement('div');
    card.className = 'card';
    card.style.cursor = 'pointer';
    card.title = 'Clique para ver a saída no terminal';

    const titleEl = document.createElement('div');
    titleEl.textContent = `#${t.id} ${t.title}`;
    const metaEl = document.createElement('small');
    metaEl.textContent = `${t.agent_cli} · ${t.status}`;
    card.append(titleEl, metaEl);

    card.addEventListener('click', () => {
      activeTerminalTaskId = t.id;
      const term = document.getElementById('dev-terminal');
      term.textContent = t.output_tail || `$ Tarefa #${t.id} (${t.status}) sem saída registrada.`;
      term.scrollTop = term.scrollHeight;
    });

    if (t.status === 'pending_approval') {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'hud-btn';
      btn.style.marginTop = '6px';
      btn.textContent = 'REVISAR GATE';
      btn.addEventListener('click', (ev) => {
        ev.stopPropagation();
        openApprovalDialog(t);
      });
      card.appendChild(btn);
    } else if (t.status === 'running' || t.status === 'queued') {
      const cancelBtn = document.createElement('button');
      cancelBtn.type = 'button';
      cancelBtn.className = 'hud-btn';
      cancelBtn.style.marginTop = '6px';
      cancelBtn.style.borderColor = 'var(--s-alert)';
      cancelBtn.style.color = 'var(--s-alert)';
      cancelBtn.textContent = 'CANCELAR';
      cancelBtn.addEventListener('click', async (ev) => {
        ev.stopPropagation();
        cancelBtn.disabled = true;
        await fetch(`/api/dev/tasks/${t.id}/cancel`, { method: 'POST' });
        loadDevData();
      });
      card.appendChild(cancelBtn);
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

    const headRow = document.createElement('div');
    headRow.style.cssText = 'display:flex;justify-content:space-between;align-items:center;gap:6px';
    const labelEl = document.createElement('b');
    labelEl.textContent = p.label;
    const statusEl = document.createElement('span');
    statusEl.className = 'mono';
    statusEl.style.fontSize = '10px';
    statusEl.style.color = p.available ? 'var(--s-ok)' : 'var(--s-alert)';
    statusEl.textContent = p.available ? 'ONLINE' : 'AUSENTE';
    headRow.append(labelEl, statusEl);

    const badgeRow = document.createElement('div');
    badgeRow.className = 'mono faint';
    badgeRow.style.fontSize = '10px';
    badgeRow.textContent = `${p.plan_badge} · Auth: ${p.auth_detected ? 'OK' : 'Pendente'}`;

    const actionRow = document.createElement('div');
    actionRow.style.cssText = 'display:flex;justify-content:space-between;align-items:center;gap:6px';
    const outEl = document.createElement('span');
    outEl.className = 'mono muted';
    outEl.style.fontSize = '10px';
    const testBtn = document.createElement('button');
    testBtn.type = 'button';
    testBtn.className = 'hud-btn';
    testBtn.style.cssText = 'padding:3px 8px;font-size:10px';
    testBtn.textContent = 'TESTAR';
    testBtn.addEventListener('click', async () => {
      outEl.textContent = 'Testando...';
      testBtn.disabled = true;
      try {
        const tRes = await fetch(`/api/providers/${p.id}/test`, { method: 'POST' });
        const tData = await tRes.json();
        outEl.textContent = tData.ok ? `OK (${tData.latency_ms || 0}ms)` : `Falha: ${(tData.error || tData.text || '').slice(0, 40)}`;
      } finally {
        testBtn.disabled = false;
      }
    });
    actionRow.append(outEl, testBtn);
    card.append(headRow, badgeRow, actionRow);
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
  memList.replaceChildren();
  (memData.items || []).forEach((m) => {
    const div = document.createElement('div');
    div.className = 'mem-item';

    const header = document.createElement('div');
    header.style.cssText = 'display:flex;justify-content:space-between;align-items:center;gap:8px;margin-bottom:4px';
    const meta = document.createElement('span');
    meta.className = 'mono faint';
    meta.style.fontSize = '10px';
    meta.textContent = `${String(m.kind || 'fact').toUpperCase()} · IMP ${m.importance}/5`;

    const delBtn = document.createElement('button');
    delBtn.type = 'button';
    delBtn.className = 'hud-btn';
    delBtn.style.cssText = 'padding:2px 8px;font-size:10px;border-color:var(--s-alert);color:var(--s-alert)';
    delBtn.textContent = 'EXCLUIR';
    delBtn.addEventListener('click', async () => {
      await fetch(`/api/memories/${m.id}`, { method: 'DELETE' });
      loadMemoryData(document.getElementById('memory-search-input').value);
    });
    header.append(meta, delBtn);

    const body = document.createElement('div');
    body.textContent = m.content;
    div.append(header, body);
    memList.appendChild(div);
  });

  const rulesList = document.getElementById('rules-list');
  rulesList.replaceChildren();
  const activeCount = (rulesData.items || []).filter((r) => r.active).length;
  document.getElementById('rules-badge').textContent = `${activeCount} regras`;

  (rulesData.items || []).forEach((r) => {
    const div = document.createElement('div');
    div.className = 'rule-item';

    const topRow = document.createElement('div');
    topRow.style.cssText = 'display:flex;justify-content:space-between;align-items:center;gap:8px';
    const titleEl = document.createElement('b');
    titleEl.textContent = r.title;

    const btnGroup = document.createElement('div');
    btnGroup.style.cssText = 'display:flex;gap:6px;flex:none';

    const toggleBtn = document.createElement('button');
    toggleBtn.type = 'button';
    toggleBtn.className = 'hud-btn';
    toggleBtn.setAttribute('aria-pressed', String(Boolean(r.active)));
    toggleBtn.textContent = r.active ? 'ATIVA' : 'PAUSADA';
    toggleBtn.addEventListener('click', async () => {
      await fetch(`/api/rules/${r.id}`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ active: !r.active }),
      });
      loadMemoryData(document.getElementById('memory-search-input').value);
    });

    const delRuleBtn = document.createElement('button');
    delRuleBtn.type = 'button';
    delRuleBtn.className = 'hud-btn';
    delRuleBtn.style.cssText = 'padding:4px 8px;font-size:10px;border-color:var(--s-alert);color:var(--s-alert)';
    delRuleBtn.textContent = 'EXCLUIR';
    delRuleBtn.addEventListener('click', async () => {
      await fetch(`/api/rules/${r.id}`, { method: 'DELETE' });
      loadMemoryData(document.getElementById('memory-search-input').value);
    });

    btnGroup.append(toggleBtn, delRuleBtn);
    topRow.append(titleEl, btnGroup);

    const descEl = document.createElement('div');
    descEl.className = 'muted';
    descEl.style.cssText = 'font-size:12px;margin-top:4px';
    descEl.textContent = r.prevention_rule;

    div.append(topRow, descEl);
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
      case 'config.updated':
        if (msg.settings?.appearance) {
          applySettingsToDom(msg);
        } else if (msg.section && msg.settings && currentSettings) {
          applySettingsToDom({
            settings: { ...currentSettings, [msg.section]: msg.settings },
            has_gemini_key: document.getElementById('cfg-gemini-masked').textContent.startsWith('Chave ativa:'),
            gemini_key_masked: document.getElementById('cfg-gemini-masked').textContent.replace('Chave ativa: ', ''),
            active_engine: msg.active_engine,
          });
        }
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
        audio.setActiveEngine(msg.active_engine || '');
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
      case 'usage.updated':
      case 'live.status':
        if (msg.token_usage) renderTokenUsage(msg.token_usage);
        break;
      case 'dev.terminal_chunk': {
        const term = document.getElementById('dev-terminal');
        if (term.textContent.trim() === TERM_PLACEHOLDER) {
          term.textContent = '';
        }
        if (msg.task_id != null && msg.task_id !== activeTerminalTaskId) {
          activeTerminalTaskId = msg.task_id;
          const prefix = term.textContent ? '\n' : '';
          term.textContent += `${prefix}─── [Tarefa #${msg.task_id}] ───\n`;
        }
        term.textContent += msg.chunk || '';
        if (term.textContent.length > 32000) {
          term.textContent = term.textContent.slice(-32000);
        }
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

document.getElementById('btn-mic').addEventListener('click', async () => {
  const micBtn = document.getElementById('btn-mic');
  try {
    const active = await audio.toggleMic();
    micBtn.setAttribute('aria-pressed', String(active));
    micBtn.textContent = active ? 'MIC ON' : 'MIC OFF';
    setCoreState(active ? 'ouvindo' : 'ocioso');
    if (active && audio.activeEngine === 'gemini-4-live') {
      sendWs({ type: 'live.connect' });
    }
  } catch (err) {
    micBtn.setAttribute('aria-pressed', String(audio.micActive));
    micBtn.textContent = audio.micActive ? 'MIC ON' : 'MIC OFF';
    appendTranscript('agent', `Erro no microfone: ${err.message}`);
  }
});

// Push-to-Talk (Espaço) quando activation_mode === 'ptt'
let pttHolding = false;
function isTypingTarget(el) {
  if (!el) return false;
  const tag = el.tagName;
  return tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || tag === 'BUTTON' || el.isContentEditable;
}

window.addEventListener('keydown', async (e) => {
  if (e.code !== 'Space' || e.repeat || pttHolding) return;
  if (currentSettings?.voice?.activation_mode !== 'ptt') return;
  if (isTypingTarget(document.activeElement) || document.querySelector('dialog[open]')) return;
  e.preventDefault();
  pttHolding = true;
  if (!audio.micActive) {
    try {
      await audio.startMic();
      const btn = document.getElementById('btn-mic');
      btn.setAttribute('aria-pressed', 'true');
      btn.textContent = 'MIC ON (PTT)';
      setCoreState('ouvindo');
      if (audio.activeEngine === 'gemini-4-live') {
        sendWs({ type: 'live.connect' });
      }
    } catch (err) {
      pttHolding = false;
      appendTranscript('agent', `Erro no microfone: ${err.message}`);
    }
  }
});

function releasePtt() {
  if (!pttHolding) return;
  pttHolding = false;
  if (audio.micActive) {
    audio.stopMic();
    const btn = document.getElementById('btn-mic');
    btn.setAttribute('aria-pressed', 'false');
    btn.textContent = 'MIC OFF';
    setCoreState('ocioso');
  }
}

window.addEventListener('keyup', (e) => {
  if (e.code === 'Space') releasePtt();
});
window.addEventListener('blur', releasePtt);

// ===== Fluxo de Consentimento de Visão & Dev Doctor =====
const visionConsentDialog = document.getElementById('vision-consent-dialog');

function requestVisionConsent(source = 'screen', reason = '', file = null) {
  pendingVisionSource = source;
  pendingUploadFile = file;
  const label = source === 'camera' ? 'Webcam Pessoal' : source === 'upload' ? 'Envio de Imagem' : 'Captura de Tela (Diagnóstico Dev/Layout)';
  document.getElementById('vision-consent-desc').textContent =
    reason || `O ${currentSettings?.personality?.agent_name || 'N.A.N'} solicita sua autorização explícita para acessar: ${label}.`;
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
  activeTerminalTaskId = null;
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
  const prevention_rule = prompt(`Digite a regra permanente para o ${currentSettings?.personality?.agent_name || 'N.A.N'}:`);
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
  a.download = 'nan-dev-memory-export.json';
  a.click();
  URL.revokeObjectURL(url);
});

// Modal de Configurações (Tabs + Salvar + Gestão de Token API + Fallback de light dismiss)
const settingsDialog = document.getElementById('settings-dialog');

function selectSettingsTab(name) {
  document.querySelectorAll('[data-tab]').forEach((t) => {
    t.setAttribute('aria-pressed', String(t.dataset.tab === name));
  });
  document.querySelectorAll('[data-tab-panel]').forEach((p) => {
    p.hidden = p.dataset.tabPanel !== name;
  });
}

function openSettingsOnTab(tabName = 'appearance', focusId = null) {
  loadProvidersPanel(true);
  selectSettingsTab(tabName);
  if (!settingsDialog.open) settingsDialog.showModal();
  if (focusId) {
    window.setTimeout(() => document.getElementById(focusId)?.focus(), 40);
  }
}

document.getElementById('btn-settings').addEventListener('click', () => openSettingsOnTab('appearance'));
document.getElementById('btn-api-key').addEventListener('click', () => openSettingsOnTab('credentials', 'cfg-gemini-key'));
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
  tab.addEventListener('click', () => selectSettingsTab(tab.dataset.tab));
});

const keyInputEl = document.getElementById('cfg-gemini-key');
const keyFeedbackEl = document.getElementById('cfg-gemini-feedback');

function setKeyFeedback(msg, tone = 'muted') {
  keyFeedbackEl.textContent = msg;
  keyFeedbackEl.style.color =
    tone === 'ok' ? 'var(--s-ok)' : tone === 'alert' ? 'var(--s-alert)' : 'var(--muted)';
}

document.getElementById('btn-toggle-key-visibility').addEventListener('click', (ev) => {
  const show = keyInputEl.type === 'password';
  keyInputEl.type = show ? 'text' : 'password';
  ev.currentTarget.textContent = show ? 'OCULTAR' : 'MOSTRAR';
});

document.getElementById('btn-save-gemini-key').addEventListener('click', async (ev) => {
  const keyVal = keyInputEl.value.trim();
  if (!keyVal) {
    setKeyFeedback('Cole um token AIza... antes de salvar.', 'alert');
    keyInputEl.focus();
    return;
  }
  const btn = ev.currentTarget;
  btn.disabled = true;
  setKeyFeedback('Salvando token em .env (0600) e atualizando motor...');
  try {
    const res = await fetch('/api/config', {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ gemini_api_key: keyVal }),
    });
    const updated = await res.json();
    applySettingsToDom(updated);
    keyInputEl.value = '';
    keyInputEl.type = 'password';
    document.getElementById('btn-toggle-key-visibility').textContent = 'MOSTRAR';
    loadProvidersPanel(false);
    setKeyFeedback(
      `Token salvo com segurança. Motor ativo: ${updated.active_engine}.`,
      'ok',
    );
  } catch (err) {
    setKeyFeedback(`Erro ao salvar token: ${err.message}`, 'alert');
  } finally {
    btn.disabled = false;
  }
});

document.getElementById('btn-test-gemini-key').addEventListener('click', async (ev) => {
  const btn = ev.currentTarget;
  btn.disabled = true;
  setKeyFeedback('Testando conexão com Gemini Live API...');
  try {
    const res = await fetch('/api/providers/gemini-live-api/test', { method: 'POST' });
    const data = await res.json();
    if (data.ok) {
      setKeyFeedback(`${data.text} (${data.latency_ms || 0}ms)`, 'ok');
    } else {
      setKeyFeedback(`Falha: ${data.error || data.text || 'Chave inválida ou ausente.'}`, 'alert');
    }
  } catch (err) {
    setKeyFeedback(`Erro de rede ao testar: ${err.message}`, 'alert');
  } finally {
    btn.disabled = false;
  }
});

document.getElementById('btn-remove-gemini-key').addEventListener('click', async (ev) => {
  const btn = ev.currentTarget;
  btn.disabled = true;
  setKeyFeedback('Removendo token do .env...');
  try {
    const res = await fetch('/api/config', {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ gemini_api_key: '' }),
    });
    const updated = await res.json();
    applySettingsToDom(updated);
    keyInputEl.value = '';
    loadProvidersPanel(false);
    setKeyFeedback(`Token removido. Motor ativo: ${updated.active_engine}.`, 'muted');
  } catch (err) {
    setKeyFeedback(`Erro ao remover token: ${err.message}`, 'alert');
  }
});

document.getElementById('btn-test-voice').addEventListener('click', () => {
  audio.updateSettings({
    speech_rate: Number(document.getElementById('cfg-speech-rate').value || 1.05),
  });
  const agentName = currentSettings?.personality?.agent_name || 'N.A.N';
  const userTitle = currentSettings?.personality?.user_title || 'Nando';
  audio.speakLocal(`Sistemas de voz do ${agentName} calibrados e prontos, ${userTitle}.`);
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
      agent_name: document.getElementById('cfg-agent-name').value.trim() || 'N.A.N',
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
      economy_mode: document.getElementById('cfg-economy-mode').checked,
      noise_gate: document.getElementById('cfg-noise-gate').checked,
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
window.nan = window.jarvis;

connectWs();
window.setInterval(() => sendWs({ type: 'telemetry.ping' }), 5000);
