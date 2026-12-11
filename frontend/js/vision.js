// Módulo de Visão Multimodal: Webcam, Compartilhamento de Tela e Upload de Imagem

export class JarvisVision {
  constructor({ videoEl, imgEl, placeholderEl, sourceLabelEl, onFrame }) {
    this.videoEl = videoEl;
    this.imgEl = imgEl;
    this.placeholderEl = placeholderEl;
    this.sourceLabelEl = sourceLabelEl;
    this.onFrame = onFrame;

    this.stream = null;
    this.timerId = null;
    this.canvas = document.createElement('canvas');
    this.activeSource = null;
  }

  async startCamera() {
    this.stop();
    this.stream = await navigator.mediaDevices.getUserMedia({
      video: { width: { ideal: 1280 }, height: { ideal: 720 } },
      audio: false,
    });
    this._attachStream(this.stream, 'Câmera ao vivo');
  }

  async startScreen() {
    this.stop();
    this.stream = await navigator.mediaDevices.getDisplayMedia({
      video: { frameRate: { ideal: 5, max: 10 } },
      audio: false,
    });
    this._attachStream(this.stream, 'Captura de Tela');
  }

  _attachStream(stream, label) {
    this.activeSource = label;
    this.imgEl.hidden = true;
    this.placeholderEl.hidden = true;
    this.videoEl.hidden = false;
    this.videoEl.srcObject = stream;
    this.sourceLabelEl.textContent = label;

    stream.getVideoTracks()[0]?.addEventListener('ended', () => this.stop());
    this.timerId = window.setInterval(() => this.captureFrame(), 1000);
  }

  loadImageFile(file) {
    if (!file) return;
    this.stop();
    const reader = new FileReader();
    reader.onload = () => {
      const dataUrl = String(reader.result || '');
      this.videoEl.hidden = true;
      this.placeholderEl.hidden = true;
      this.imgEl.hidden = false;
      this.imgEl.src = dataUrl;
      this.sourceLabelEl.textContent = `Imagem: ${file.name}`;
      const b64 = dataUrl.split(',')[1];
      if (b64) this.onFrame?.(b64);
    };
    reader.readAsDataURL(file);
  }

  captureFrame() {
    if (!this.stream || this.videoEl.readyState < 2) {
      if (!this.imgEl.hidden && this.imgEl.src.includes(',')) {
        const b64 = this.imgEl.src.split(',')[1];
        this.onFrame?.(b64);
        return b64;
      }
      return null;
    }
    const vw = this.videoEl.videoWidth || 1280;
    const vh = this.videoEl.videoHeight || 720;
    const scale = Math.min(1, 1600 / Math.max(vw, vh));
    this.canvas.width = Math.round(vw * scale);
    this.canvas.height = Math.round(vh * scale);
    const ctx = this.canvas.getContext('2d');
    ctx.drawImage(this.videoEl, 0, 0, this.canvas.width, this.canvas.height);
    const b64 = this.canvas.toDataURL('image/jpeg', 0.88).split(',')[1];
    this.onFrame?.(b64);
    return b64;
  }

  stop() {
    if (this.timerId) {
      clearInterval(this.timerId);
      this.timerId = null;
    }
    if (this.stream) {
      this.stream.getTracks().forEach((t) => t.stop());
      this.stream = null;
    }
    this.videoEl.srcObject = null;
    this.videoEl.hidden = true;
    this.imgEl.hidden = true;
    this.placeholderEl.hidden = false;
    this.activeSource = null;
    this.sourceLabelEl.textContent = 'Nenhuma fonte de vídeo ativa';
  }
}
