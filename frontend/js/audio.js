// Módulo de Áudio Real: FFT 60fps, captura PCM16 16kHz, fila PCM24kHz e Web Speech STT/TTS

export class JarvisAudio {
  constructor({ onLevel, onBands, onPcmChunk, onSpeechEnd, onTranscript, onSpeakState }) {
    this.onLevel = onLevel;
    this.onBands = onBands;
    this.onPcmChunk = onPcmChunk;
    this.onSpeechEnd = onSpeechEnd;
    this.onTranscript = onTranscript;
    this.onSpeakState = onSpeakState;

    this.audioCtx = null;
    this.analyser = null;
    this.micStream = null;
    this.processor = null;
    this.workletNode = null;
    this.silentGain = null;
    this.recognition = null;
    this.micActive = false;
    this.rafId = null;
    this.activeEngine = '';

    this.playCtx = null;
    this.nextPlayTime = 0;
    this.activeSources = [];

    // Anti-eco: ignora o microfone enquanto o TTS local fala (+ cauda de reverberação)
    this.localSpeaking = false;
    this.muteUntil = 0;

    this.voiceSettings = {
      engine: 'auto',
      activation_mode: 'vad',
      wake_word: 'nan',
      speech_rate: 1.05,
      pitch: 1.0,
      economy_mode: true,
      noise_gate: true,
    };
    this._fallbackSpeaking = false;
    this._fallbackSilentChunks = 0;
  }

  updateSettings(voiceSettings) {
    this.voiceSettings = { ...this.voiceSettings, ...voiceSettings };
    if (this.workletNode) {
      this.workletNode.port.postMessage({
        type: 'config',
        vadEnabled: this.voiceSettings.noise_gate !== false,
      });
    }
  }

  setActiveEngine(engineName) {
    this.activeEngine = engineName || '';
    if (!this.micActive) return;
    if (this.activeEngine === 'gemini-4-live' && this.recognition) {
      try {
        this.recognition.stop();
      } catch {}
      this.recognition = null;
    } else if (this.activeEngine !== 'gemini-4-live' && !this.recognition) {
      this._startWebSpeechRecognition();
    }
  }

  async toggleMic() {
    if (this.micActive) {
      this.stopMic();
      return false;
    }
    await this.startMic();
    return true;
  }

  async startMic() {
    if (this.micActive) return;
    if (!navigator.mediaDevices?.getUserMedia) {
      throw new Error('Navegador sem suporte a captura de microfone.');
    }
    this.micStream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
    });
    this.audioCtx = new AudioContext({ sampleRate: 16000 });
    const src = this.audioCtx.createMediaStreamSource(this.micStream);

    this.analyser = this.audioCtx.createAnalyser();
    this.analyser.fftSize = 128;
    src.connect(this.analyser);

    // Captura PCM16 16kHz para Gemini Live via AudioWorkletNode com Noise Gate RMS
    if (this.audioCtx.audioWorklet) {
      try {
        await this.audioCtx.audioWorklet.addModule('/static/js/pcm-worklet.js');
        this.workletNode = new AudioWorkletNode(this.audioCtx, 'pcm16-capture-processor');
        this.workletNode.port.postMessage({
          type: 'config',
          vadEnabled: this.voiceSettings.noise_gate !== false,
          rmsThreshold: 0.012,
          hangoverChunks: 5,
        });
        this.workletNode.port.onmessage = (ev) => {
          if (!this.micActive || this._isEchoWindow()) return;
          const payload = ev.data;
          if (payload instanceof ArrayBuffer) {
            this.onPcmChunk?.(this._bytesToBase64(new Uint8Array(payload)));
          } else if (payload?.type === 'pcm' && payload.buffer instanceof ArrayBuffer) {
            this.onPcmChunk?.(this._bytesToBase64(new Uint8Array(payload.buffer)));
          } else if (payload?.type === 'vad' && payload.speaking === false) {
            this.onSpeechEnd?.();
          }
        };
        src.connect(this.workletNode);
      } catch {
        this.workletNode = null;
      }
    }

    if (!this.workletNode) {
      this._fallbackSpeaking = false;
      this._fallbackSilentChunks = 0;
      this.processor = this.audioCtx.createScriptProcessor(2048, 1, 1);
      this.silentGain = this.audioCtx.createGain();
      this.silentGain.gain.value = 0;
      this.processor.onaudioprocess = (ev) => {
        if (!this.micActive || this._isEchoWindow()) return;
        const input = ev.inputBuffer.getChannelData(0);
        if (this.voiceSettings.noise_gate !== false) {
          let sumSq = 0;
          for (let i = 0; i < input.length; i++) sumSq += input[i] * input[i];
          const rms = Math.sqrt(sumSq / input.length);
          if (rms >= 0.012) {
            this._fallbackSpeaking = true;
            this._fallbackSilentChunks = 0;
          } else if (this._fallbackSpeaking) {
            this._fallbackSilentChunks += 1;
            if (this._fallbackSilentChunks > 5) {
              this._fallbackSpeaking = false;
              this._fallbackSilentChunks = 0;
              this.onSpeechEnd?.();
              return;
            }
          } else {
            return;
          }
        }
        const pcm = this._floatToPcm16Base64(input);
        this.onPcmChunk?.(pcm);
      };
      src.connect(this.processor);
      this.processor.connect(this.silentGain);
      this.silentGain.connect(this.audioCtx.destination);
    }

    this.micActive = true;
    this._startMeterLoop();
    if (this.activeEngine !== 'gemini-4-live') {
      this._startWebSpeechRecognition();
    }
  }

  stopMic() {
    this.micActive = false;
    if (this.rafId) cancelAnimationFrame(this.rafId);
    this.rafId = null;
    if (this.workletNode) {
      this.workletNode.port.onmessage = null;
      this.workletNode.disconnect();
    }
    this.processor?.disconnect();
    this.silentGain?.disconnect();
    this.micStream?.getTracks().forEach((t) => t.stop());
    this.audioCtx?.close();
    this.workletNode = null;
    this.processor = null;
    this.silentGain = null;
    this.micStream = null;
    this.audioCtx = null;
    this.analyser = null;
    if (this.recognition) {
      try {
        this.recognition.stop();
      } catch {}
      this.recognition = null;
    }
    this.onLevel?.(0.2);
    this.onBands?.(new Array(24).fill(0.14));
    this.onSpeechEnd?.();
  }

  _isEchoWindow() {
    return this.localSpeaking || performance.now() < this.muteUntil;
  }

  _startMeterLoop() {
    const data = new Uint8Array(this.analyser.frequencyBinCount);
    const tick = () => {
      if (!this.micActive || !this.analyser) return;
      this.analyser.getByteFrequencyData(data);
      let sum = 0;
      const bands = [];
      const step = Math.max(1, Math.floor(data.length / 24));
      for (let i = 0; i < 24; i++) {
        const val = data[Math.min(data.length - 1, i * step)] / 255;
        bands.push(Math.max(0.12, val));
        sum += val;
      }
      const avg = sum / 24;
      this.onLevel?.(Math.min(1, avg * 2.2));
      this.onBands?.(bands);
      this.rafId = requestAnimationFrame(tick);
    };
    this.rafId = requestAnimationFrame(tick);
  }

  _startWebSpeechRecognition() {
    const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SR) return;
    const rec = new SR();
    rec.lang = 'pt-BR';
    rec.continuous = true;
    rec.interimResults = false;
    rec.onresult = (event) => {
      if (this._isEchoWindow()) return;
      const last = event.results[event.results.length - 1];
      if (!last?.isFinal) return;
      const text = last[0]?.transcript?.trim();
      if (!text) return;
      if (this.voiceSettings.activation_mode === 'wake-word') {
        const wake = (this.voiceSettings.wake_word || 'nan').toLowerCase().replace(/\./g, '');
        const normalizedText = text.toLowerCase().replace(/\./g, '');
        if (!normalizedText.includes(wake)) return;
      }
      this.onTranscript?.(text);
    };
    rec.onend = () => {
      if (this.micActive && this.recognition === rec) {
        try {
          rec.start();
        } catch {}
      }
    };
    try {
      rec.start();
      this.recognition = rec;
    } catch {}
  }

  playPcm24kChunk(base64Data) {
    if (!this.playCtx) {
      this.playCtx = new AudioContext({ sampleRate: 24000 });
      this.nextPlayTime = this.playCtx.currentTime;
    }
    const raw = atob(base64Data);
    const bytes = new Uint8Array(raw.length);
    for (let i = 0; i < raw.length; i++) bytes[i] = raw.charCodeAt(i);
    const view = new Int16Array(bytes.buffer);
    const floats = new Float32Array(view.length);
    for (let i = 0; i < view.length; i++) floats[i] = view[i] / 32768;

    const buffer = this.playCtx.createBuffer(1, floats.length, 24000);
    buffer.copyToChannel(floats, 0);

    const src = this.playCtx.createBufferSource();
    src.buffer = buffer;
    src.connect(this.playCtx.destination);
    const startAt = Math.max(this.playCtx.currentTime, this.nextPlayTime);
    src.start(startAt);
    this.nextPlayTime = startAt + buffer.duration;
    this.activeSources.push(src);
    src.onended = () => {
      this.activeSources = this.activeSources.filter((s) => s !== src);
    };
  }

  interruptPlayback() {
    for (const src of this.activeSources) {
      try {
        src.stop();
      } catch {}
    }
    this.activeSources = [];
    if (this.playCtx) {
      this.nextPlayTime = this.playCtx.currentTime;
    }
    window.speechSynthesis?.cancel();
    this.localSpeaking = false;
  }

  static cleanForSpeech(text) {
    return String(text || '')
      .replace(/```[\s\S]*?```/g, ' ')
      .replace(/`([^`]*)`/g, '$1')
      .replace(/!\[[^\]]*\]\([^)]*\)/g, ' ')
      .replace(/\[([^\]]+)\]\([^)]*\)/g, '$1')
      .replace(/^\s{0,3}#{1,6}\s+/gm, '')
      .replace(/^\s*>\s?/gm, '')
      .replace(/^\s*[-*+]\s+/gm, '')
      .replace(/^\s*[-*_]{3,}\s*$/gm, ' ')
      .replace(/[*_~#`|^\\]+/g, '')
      .replace(/\s{2,}/g, ' ')
      .trim();
  }

  speakLocal(text) {
    text = JarvisAudio.cleanForSpeech(text);
    if (!('speechSynthesis' in window) || !text) return;
    window.speechSynthesis.cancel();
    const utter = new SpeechSynthesisUtterance(text);
    utter.lang = 'pt-BR';
    utter.rate = Number(this.voiceSettings.speech_rate || 1.05);
    utter.pitch = Number(this.voiceSettings.pitch || 1.0);
    const voices = window.speechSynthesis.getVoices();
    const ptVoice = voices.find((v) => v.lang.toLowerCase().startsWith('pt'));
    if (ptVoice) utter.voice = ptVoice;
    const done = () => {
      this.localSpeaking = false;
      this.muteUntil = performance.now() + 700;
      this.onSpeakState?.(false);
    };
    utter.onstart = () => {
      this.localSpeaking = true;
      this.onSpeakState?.(true);
    };
    utter.onend = done;
    utter.onerror = done;
    window.speechSynthesis.speak(utter);
  }

  _bytesToBase64(bytes) {
    let bin = '';
    for (let i = 0; i < bytes.length; i++) bin += String.fromCharCode(bytes[i]);
    return btoa(bin);
  }

  _floatToPcm16Base64(float32) {
    const pcm = new Int16Array(float32.length);
    for (let i = 0; i < float32.length; i++) {
      const s = Math.max(-1, Math.min(1, float32[i]));
      pcm[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
    }
    return this._bytesToBase64(new Uint8Array(pcm.buffer));
  }
}
