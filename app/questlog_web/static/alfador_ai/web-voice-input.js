class AlfadorVoiceInput extends AudioWorkletProcessor {
  constructor() {
    super();
    this.size = Math.round(sampleRate * 0.04);
    this.samples = new Float32Array(this.size);
    this.used = 0;
  }

  process(inputs) {
    const input = inputs[0]?.[0];
    if (!input) return true;
    for (const sample of input) {
      this.samples[this.used++] = sample;
      if (this.used === this.size) {
        this.port.postMessage(this.samples, [this.samples.buffer]);
        this.samples = new Float32Array(this.size);
        this.used = 0;
      }
    }
    return true;
  }
}

registerProcessor("alfador-voice-input", AlfadorVoiceInput);
