/* 書き出す音を作る（Web Worker）。再生と同じエンジン（engine.js）を、音声スレッドの代わりにここで回す。
   速度・キー・音量・パン・クリックが、聞いているとおりに反映される。

   受け取るもの: { stems: [{ l, r, target, panTarget }], onsets, length, rate, semitones,
                  start, end（秒）, beats: [{ at: 秒, number }] | null, clickVolume }
   返すもの: { type: 'progress', percent } を何度か、最後に { type: 'done', l, r }（Float32Array） */
importScripts('engine.js');

const BLOCK = 128;
const FADE_OUT = 441; // 最後の10msをフェードアウトして、プツッと切れないようにする

onmessage = ({ data }) => {
  const engine = new StemEngine();
  // 音量とパンは、始めから目的の値にしておく（少しずつ近づけない）
  engine.load(data.stems.map(s => ({ ...s, gain: s.target, pan: s.panTarget })), data.onsets, data.length);
  engine.setRate(data.rate);
  engine.setPitch(data.semitones);
  engine.clickVolume = data.clickVolume ?? 1;
  engine.setMetronome(data.beats?.map(b => ({ ...b, at: b.at * RATE })) ?? null);
  engine.play(Math.round(data.start * RATE));
  engine.gate = 1; // 頭の音を削らない（再生のときの、鳴らし始めのフェードはしない）

  const frames = Math.max(1, Math.round((data.end - data.start) * RATE / data.rate));
  const l = new Float32Array(frames), r = new Float32Array(frames);
  const left = new Float32Array(BLOCK), right = new Float32Array(BLOCK);
  let reported = 0;
  for (let at = 0; at < frames; at += BLOCK) {
    engine.process(left, right);
    const n = Math.min(BLOCK, frames - at);
    l.set(left.subarray(0, n), at);
    r.set(right.subarray(0, n), at);
    const percent = Math.floor(at / frames * 100);
    if (percent >= reported + 5) { reported = percent; postMessage({ type: 'progress', percent }); }
  }
  for (let i = Math.max(0, frames - FADE_OUT); i < frames; i++) {
    const w = (frames - i) / FADE_OUT;
    l[i] *= w; r[i] *= w;
  }
  postMessage({ type: 'done', l, r }, [l.buffer, r.buffer]);
};
