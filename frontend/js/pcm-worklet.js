// AudioWorkletProcessor para captura PCM16 16kHz de baixa latência
class Pcm16CaptureProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    this.buffer = new Float32Array(2048);
    this.offset = 0;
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
        const pcm = new Int16Array(this.buffer.length);
        for (let i = 0; i < this.buffer.length; i++) {
          const s = Math.max(-1, Math.min(1, this.buffer[i]));
          pcm[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
        }
        this.port.postMessage(pcm.buffer, [pcm.buffer]);
        this.offset = 0;
      }
    }
    return true;
  }
}

registerProcessor('pcm16-capture-processor', Pcm16CaptureProcessor);
