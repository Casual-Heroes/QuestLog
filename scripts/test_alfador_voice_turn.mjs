import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";

const code = readFileSync(new URL("../app/questlog_web/static/alfador_ai/web-voice-turn.js", import.meta.url), "utf8");
const Turn = vm.runInNewContext(code + "\nAlfadorVoiceTurn", { Blob });

for (const rate of [16000, 44100, 48000, 96000]) {
  const frameSize = Math.round(rate * .04);
  const frame = (level) => new Float32Array(frameSize).fill(level);
  const detector = new Turn(rate);
  const results = [];
  const feed = (count, level) => {
    for (let index = 0; index < count; index++) {
      const item = detector.accept(frame(level));
      if (item) results.push(item);
    }
  };
  feed(30, 0.002);
  assert.equal(results.length, 0);
  feed(1, 0.22);
  feed(6, 0.001);
  assert.equal(results.length, 0, "Single transient never starts voice mode");

  for (let turn = 0; turn < 2; turn++) {
    feed(12, 0.06);
    feed(25, 0.001);
  }
  assert.deepEqual(results.map(({ started, finished }) => started ? "start" : finished ? "end" : "unknown"),
    ["start", "end", "start", "end"]);
  for (const result of results.filter((item) => item.recording)) {
    const wav = Buffer.from(await result.recording.arrayBuffer());
    assert.equal(result.recording.type, "audio/wav");
    assert.equal(wav.toString("ascii", 0, 4), "RIFF");
    assert.equal(wav.readUInt32LE(24), 16000);
    assert.equal(wav.readUInt32LE(40), wav.length - 44);
    assert.ok(wav.length < 2 * 1024 * 1024);
  }
  results.length = 0;
  feed(500, 0.07);
  assert.ok(results.some((result) => result.recording?.size < 600000), "Long speech ends at a bounded turn");
}
console.log("Alfador hands-free voice turn checks passed.");
