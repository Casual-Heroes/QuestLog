"use strict";

class AlfadorVoiceTurn {
  constructor(sampleRate) {
    this.rate = sampleRate;
    this.noise = 0.005;
    this.reset();
  }

  reset() {
    this.preRoll = [];
    this.frames = null;
    this.loudFrames = 0;
    this.quiet = 0;
    this.voiced = 0;
    this.length = 0;
  }

  accept(samples) {
    const rms = Math.sqrt(samples.reduce((sum, value) => sum + value * value, 0) / samples.length);
    const threshold = Math.max(0.012, Math.min(0.055, this.noise * 3));
    const loud = rms >= threshold;
    if (!this.frames) {
      this.preRoll.push(samples);
      if (this.preRoll.length > 7) this.preRoll.shift();
      if (!loud) this.noise = this.noise * 0.98 + rms * 0.02;
      this.loudFrames = loud ? this.loudFrames + 1 : 0;
      if (this.loudFrames < 3) return null;
      this.frames = this.preRoll;
      this.length = this.frames.reduce((sum, frame) => sum + frame.length, 0);
      this.voiced = this.loudFrames * samples.length;
      return { started: true };
    }

    this.frames.push(samples);
    this.length += samples.length;
    this.quiet = loud ? 0 : this.quiet + samples.length;
    if (loud) this.voiced += samples.length;
    if (this.quiet < 0.76 * this.rate && this.length < 18 * this.rate) return null;
    const recording = this.voiced >= 0.2 * this.rate ? this.wav() : null;
    this.reset();
    return { finished: true, recording };
  }

  wav() {
    // Resample to mono 16 kHz PCM to keep all supported hardware rates bounded.
    const source = new Float32Array(this.length);
    let offset = 0;
    for (const frame of this.frames) {
      source.set(frame, offset);
      offset += frame.length;
    }
    const rate = 16000;
    const ratio = this.rate / rate;
    const size = Math.floor(source.length / ratio);
    const buffer = new ArrayBuffer(44 + size * 2);
    const view = new DataView(buffer);
    const id = (at, name) => Array.from(name).forEach((char, index) => view.setUint8(at + index, char.charCodeAt(0)));
    id(0, "RIFF");
    view.setUint32(4, buffer.byteLength - 8, true);
    id(8, "WAVE");
    id(12, "fmt ");
    view.setUint32(16, 16, true);
    view.setUint16(20, 1, true);
    view.setUint16(22, 1, true);
    view.setUint32(24, rate, true);
    view.setUint32(28, rate * 2, true);
    view.setUint16(32, 2, true);
    view.setUint16(34, 16, true);
    id(36, "data");
    view.setUint32(40, size * 2, true);
    for (let index = 0; index < size; index++) {
      const start = Math.floor(index * ratio);
      const end = Math.min(source.length, Math.max(start + 1, Math.floor((index + 1) * ratio)));
      let sum = 0;
      for (let at = start; at < end; at++) sum += source[at];
      const sample = Math.max(-1, Math.min(1, sum / (end - start)));
      view.setInt16(44 + index * 2, Math.round(sample * (sample < 0 ? 32768 : 32767)), true);
    }
    return new Blob([buffer], { type: "audio/wav" });
  }
}
