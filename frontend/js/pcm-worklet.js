// AudioWorkletProcessor para captura PCM16 16kHz com Noise Gate RMS e pre-roll
class Pcm16CaptureProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    this.buffer = new Float32Array(2048);
    this.offset = 0;
    this.vadEnabled = true;
    this.rmsThreshold = 0.012;
    this.hangoverChunks = 5; // ~640ms a 16kHz (2048 amostras = 128ms)
    this.speaking = false;
    this.silentChunks = 0;
    this.preRoll = null;

    this.port.onmessage = (ev) => {
      const msg = ev.data;
      if (msg && msg.type === 'config') {
        if (typeof msg.vadEnabled === 'boolean') this.vadEnabled = msg.vadEnabled;
        if (typeof msg.rmsThreshold === 'number') this.rmsThreshold = msg.rmsThreshold;
        if (typeof msg.hangoverChunks === 'number') this.hangoverChunks = msg.hangoverChunks;
      }
    };
  }

  _toPcm16(floatBuf) {
    const pcm = new Int16Array(floatBuf.length);
    for (let i = 0; i < floatBuf.length; i++) {
      const s = Math.max(-1, Math.min(1, floatBuf[i]));
      pcm[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
    }
    return pcm;
  }

  _emitChunk(floatBuf) {
    const pcm = this._toPcm16(floatBuf);
    this.port.postMessage({ type: 'pcm', buffer: pcm.buffer }, [pcm.buffer]);
  }

  process(inputs) {
    const channel = inputs?.[0]?.[0];
    if (!channel) return true;

    let idx = 0;
    while (idx < channel.length) {
      const space = this.buffer.length - this.offset;
      const count = Math.min(space, channel.length - idx);
      this.buffer.set(channel.subarray(idx, idx + count), this.offset);
      this.offset += count;
      idx += count;

      if (this.offset >= this.buffer.length) {
        if (!this.vadEnabled) {
          this._emitChunk(this.buffer);
        } else {
          let sumSq = 0;
          for (let i = 0; i < this.buffer.length; i++) {
            sumSq += this.buffer[i] * this.buffer[i];
          }
          const rms = Math.sqrt(sumSq / this.buffer.length);

          if (rms >= this.rmsThreshold) {
            if (!this.speaking) {
              this.speaking = true;
              this.port.postMessage({ type: 'vad', speaking: true });
              if (this.preRoll) {
                this._emitChunk(this.preRoll);
                this.preRoll = null;
              }
            }
            this.silentChunks = 0;
            this._emitChunk(this.buffer);
          } else if (this.speaking) {
            this.silentChunks += 1;
            if (this.silentChunks <= this.hangoverChunks) {
              this._emitChunk(this.buffer);
            } else {
              this.speaking = false;
              this.silentChunks = 0;
              this.port.postMessage({ type: 'vad', speaking: false });
              this.preRoll = new Float32Array(this.buffer);
            }
          } else {
            this.preRoll = new Float32Array(this.buffer);
          }
        }
        this.offset = 0;
      }
    }
    return true;
  }
}

registerProcessor('pcm16-capture-processor', Pcm16CaptureProcessor);
