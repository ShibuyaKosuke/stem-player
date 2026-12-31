// 再生エンジン（web/engine.js）のテスト。実行: node --test tests/*.test.mjs
// 正弦波を鳴らし、出力の周波数（キー）と再生位置（速度）を確かめる。
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { load } from './load.mjs';

const StemEngine = load('engine.js', { footer: 'return StemEngine;' })();
const RATE = 44100, LENGTH = RATE * 8, AMPLITUDE = 12000;

function sine(freq) {
  const out = new Int16Array(LENGTH);
  for (let i = 0; i < LENGTH; i++) out[i] = Math.round(AMPLITUDE * Math.sin(2 * Math.PI * freq * i / RATE));
  return out;
}

/** 零交差の間隔から周波数を測る。 */
function frequency(samples) {
  let first = -1, last = -1, count = 0;
  for (let i = 1; i < samples.length; i++) {
    if (samples[i - 1] < 0 && samples[i] >= 0) { if (first < 0) first = i; last = i; count++; }
  }
  return (count - 1) * RATE / (last - first);
}

function makeEngine(samples = sine(440)) {
  const engine = new StemEngine();
  engine.load([{ l: samples, r: samples, gain: 1, target: 1 }], new Uint8Array(Math.ceil(LENGTH / 256)), LENGTH);
  return engine;
}

/** 音声スレッドと同じ128サンプルずつ鳴らし、左チャンネルを返す。 */
function play(engine, seconds) {
  const out = new Float32Array(Math.round(RATE * seconds));
  for (let at = 0; at < out.length; at += 128) {
    const left = new Float32Array(128), right = new Float32Array(128);
    engine.process(left, right);
    out.set(left.subarray(0, Math.min(128, out.length - at)), at);
  }
  return out;
}

/** 隣り合うサンプルの差の最大値。つなぎ目でプツッと鳴っていないかを見る。 */
const maxStep = samples => samples.reduce((max, v, i) => i ? Math.max(max, Math.abs(v - samples[i - 1])) : 0, 0);

const cases = [[0, 1], [3, 1], [-5, 1], [6, 1], [-6, 1], [2, 0.7], [-3, 1.4], [0, 0.5]];
for (const [semitones, rate] of cases) {
  test(`キー${semitones}・速度${rate}倍で、音程と再生位置が正しい`, () => {
    const engine = makeEngine();
    engine.setRate(rate);
    engine.setPitch(semitones);
    engine.playing = true;
    const out = play(engine, 3);
    const expected = 440 * 2 ** (semitones / 12);
    const measured = frequency(out.subarray(RATE * 0.1));
    assert.ok(Math.abs(measured / expected - 1) < 0.01, `周波数 ${measured.toFixed(1)}Hz（期待値 ${expected.toFixed(1)}Hz）`);
    assert.ok(Math.abs(engine.ideal / RATE - 3 * rate) < 0.01, `本来の位置 ${engine.ideal / RATE}秒`);
    assert.ok(Math.abs(engine.pos - engine.ideal) / RATE < 0.1, '実際に読んでいる位置が本来の位置から離れすぎていない');
    const smooth = AMPLITUDE / 32768 * 2 * Math.PI * expected / RATE; // 正弦波そのものの最大の変化
    assert.ok(maxStep(out) < smooth * 1.6, 'つなぎ目で波形が飛んでいない');
    assert.ok(!out.some(Number.isNaN));
  });
}

test('区間リピート中もキーを変えた音程のまま、区間の中にとどまる', () => {
  const engine = makeEngine();
  engine.setPitch(4);
  engine.setLoop({ start: RATE, end: RATE * 2 });
  engine.seek(RATE);
  engine.playing = true;
  const out = play(engine, 3.3);
  assert.ok(engine.ideal >= RATE && engine.ideal < RATE * 2);
  assert.ok(Math.abs(frequency(out.subarray(RATE * 0.1)) / (440 * 2 ** (4 / 12)) - 1) < 0.01);
});

test('キーを0に戻すと、元の音をそのまま鳴らす位置に戻る', () => {
  const samples = new Int16Array(LENGTH).map((_, i) => Math.round(9000 * Math.sin(i / 7)));
  const engine = makeEngine(samples);
  engine.setPitch(5);
  engine.playing = true;
  play(engine, 1);
  engine.setPitch(0);
  play(engine, 1);
  assert.equal(engine.pos, engine.ideal);
  assert.ok(Number.isInteger(engine.pos));
});

/** 左右で別の音を持つステムを、パンを決めて鳴らし、左右の出力を返す。 */
function playStereo(pan, { seconds = 0.5, changeTo = null } = {}) {
  const l = new Int16Array(LENGTH).fill(10000), r = new Int16Array(LENGTH).fill(2000);
  const engine = new StemEngine();
  engine.load([{ l, r }], new Uint8Array(Math.ceil(LENGTH / 256)), LENGTH);
  engine.stems[0].pan = engine.stems[0].panTarget = pan;
  engine.playing = true;
  const left = [], right = [];
  for (let at = 0; at < RATE * seconds; at += 128) {
    if (changeTo != null && at >= RATE * seconds / 2) engine.stems[0].panTarget = changeTo;
    const L = new Float32Array(128), R = new Float32Array(128);
    engine.process(L, R);
    left.push(...L); right.push(...R);
  }
  return { left, right };
}
const near = (actual, expected) => assert.ok(Math.abs(actual - expected) < 1e-3, `${actual} ≠ ${expected}`);
const L = 10000 / 32768, R = 2000 / 32768; // 左右それぞれの元の大きさ

test('パンが中央なら、左右の音はそのまま', () => {
  const { left, right } = playStereo(0);
  near(left.at(-1), L); near(right.at(-1), R);
});

test('右いっぱいなら、左右を混ぜた音を右だけで鳴らす', () => {
  const { left, right } = playStereo(1);
  near(left.at(-1), 0); near(right.at(-1), (L + R) / 2);
});

test('左いっぱいなら、左右を混ぜた音を左だけで鳴らす', () => {
  const { left, right } = playStereo(-1);
  near(left.at(-1), (L + R) / 2); near(right.at(-1), 0);
});

test('右へ半分寄せると、左の音の一部が右へ移る', () => {
  const { left, right } = playStereo(0.5);
  near(left.at(-1), L * 0.5); near(right.at(-1), L * 0.25 + R * 0.75);
});

test('パンを変えると、急に飛ばず少しずつ移る', () => {
  const { left, right } = playStereo(0, { seconds: 1, changeTo: 1 });
  const step = Math.max(...left.slice(1).map((v, i) => Math.abs(v - left[i])), ...right.slice(1).map((v, i) => Math.abs(v - right[i])));
  assert.ok(step < 0.01, `1サンプルでの変化 ${step}`);
  near(left.at(-1), 0); near(right.at(-1), (L + R) / 2);
});

test('読み込んだパートは、音量1・パン中央から始まる', () => {
  const engine = makeEngine();
  engine.stems.push({ ...engine.stems[0] });
  engine.load(engine.stems, new Uint8Array(1), LENGTH);
  assert.deepEqual(engine.stems.map(s => [s.pan, s.panTarget, s.target]), [[0, 0, 1], [0, 0, 1]]);
});

/** 1サンプルごとの音の有無から、音が鳴り始めた位置（秒）を並べる。 */
function attacks(samples) {
  const out = [];
  let silent = RATE;
  samples.forEach((v, i) => {
    if (Math.abs(v) > 0.01) { if (silent > RATE * 0.05) out.push(i / RATE); silent = 0; } else silent++;
  });
  return out;
}
const clicksBefore = (start, gap) => [4, 3, 2, 1].map((n, i) => ({ at: (start - n * gap) * RATE, number: i + 1 }));

for (const rate of [1, 0.5]) {
  test(`速度${rate}倍のカウントインは、拍の間隔で4回鳴ってから指定の位置で曲に入る`, () => {
    const engine = makeEngine();
    engine.setRate(rate);
    engine.play(RATE, clicksBefore(1, 0.5));
    const out = play(engine, 2 / rate + 0.5);
    const times = attacks(out);
    assert.equal(times.length, 5);
    times.forEach((t, i) => assert.ok(Math.abs(t - i * 0.5 / rate) < 0.005, `${i + 1}番目の音 ${t}秒`));
    assert.ok(Math.abs(engine.ideal / RATE - (1 + 0.5 * rate)) < 0.01, `位置 ${engine.ideal / RATE}秒`);
    assert.equal(engine.counting, 0);
  });
}

test('カウント中は位置が進まず、一時停止すると曲は鳴らない', () => {
  const engine = makeEngine();
  engine.play(0, clicksBefore(0, 0.5));
  play(engine, 0.7);
  assert.equal(engine.counting, 2);
  assert.equal(engine.ideal, 0);
  engine.pause();
  play(engine, 0.1);
  assert.ok(play(engine, 2).every(v => v === 0));
  assert.equal(engine.ideal, 0);
});

test('鳴っている途中から数え始めても、音が急に切れず、4つ数えてから曲に入る', () => {
  const engine = makeEngine();
  engine.play(3 * RATE);
  play(engine, 0.5);
  engine.play(RATE, clicksBefore(1, 0.5));
  // 絞っている間（クリックが鳴る前）の波形が、曲の波形より急に変わらない
  const fade = play(engine, 256 / RATE);
  assert.ok(maxStep(fade) < AMPLITUDE / 32768 * 2 * Math.PI * 440 / RATE * 1.6);
  assert.ok(Math.abs(fade.at(-1)) < 0.01);
  play(engine, 0.7);
  assert.equal(engine.counting, 2);
  assert.equal(engine.ideal, RATE);
  play(engine, 1.8);
  assert.equal(engine.counting, 0);
  assert.ok(Math.abs(engine.ideal / RATE - 1.5) < 0.02, `位置 ${engine.ideal / RATE}秒`);
});

test('数え始める前に止めたら、数えない', () => {
  const engine = makeEngine();
  engine.play(3 * RATE);
  play(engine, 0.5);
  engine.play(RATE, clicksBefore(1, 0.5));
  engine.pause();
  play(engine, 0.1);
  assert.ok(play(engine, 1).every(v => v === 0));
});

test('カウントインなしの再生は、すぐに曲が始まる', () => {
  const engine = makeEngine();
  engine.play(RATE);
  assert.ok(attacks(play(engine, 0.5))[0] < 0.005);
});

/* ---------- クリック（メトロノーム） ---------- */
/** 無音の曲（クリックだけが聞こえる）。 */
const silentEngine = () => makeEngine(new Int16Array(LENGTH));
/** 0.5秒ごとの拍。4拍で1小節。 */
const everyHalf = (from = 0, to = 8) => Array.from({ length: Math.round((to - from) / 0.5) }, (_, i) =>
  ({ at: (from + i * 0.5) * RATE, number: i % 4 + 1 }));
/** 零交差から、鳴り始めの音の高さを測る。 */
const pitchAt = (out, t) => frequency(out.subarray(Math.round(t * RATE) + 40, Math.round(t * RATE) + 1500));

for (const rate of [1, 0.75, 1.5]) {
  test(`速度${rate}倍でも、クリックは拍の位置で鳴る`, () => {
    const engine = silentEngine();
    engine.setRate(rate);
    engine.setMetronome(everyHalf());
    engine.play(0.25 * RATE);
    const times = attacks(play(engine, 2.2 / rate));
    const expected = [0.5, 1, 1.5, 2].map(t => (t - 0.25) / rate);
    assert.deepEqual(times.length, expected.length, `${times}`);
    times.forEach((t, i) => assert.ok(Math.abs(t - expected[i]) < 0.004, `${i + 1}番目 ${t}秒（${expected[i]}秒のはず）`));
  });
}

test('小節の1拍目は高い音', () => {
  const engine = silentEngine();
  engine.setMetronome(everyHalf());
  engine.play(0);
  const out = play(engine, 1.2);
  assert.ok(Math.abs(pitchAt(out, 0) - 1760) < 30, `${pitchAt(out, 0)}Hz`);
  assert.ok(Math.abs(pitchAt(out, 0.5) - 1175) < 30, `${pitchAt(out, 0.5)}Hz`);
});

test('リピートで戻っても、区間の頭の拍で鳴る', () => {
  const engine = silentEngine();
  engine.setMetronome(everyHalf());
  engine.setLoop({ start: 1 * RATE, end: 2 * RATE });
  engine.play(1 * RATE);
  const times = attacks(play(engine, 3.1));
  const expected = [0, 0.5, 1, 1.5, 2, 2.5, 3];
  assert.equal(times.length, expected.length, `${times}`);
  times.forEach((t, i) => assert.ok(Math.abs(t - expected[i]) < 0.008, `${i + 1}番目 ${t}秒`));
});

test('移動すると、移動先の拍から鳴る', () => {
  const engine = silentEngine();
  engine.setMetronome(everyHalf());
  engine.play(0);
  play(engine, 0.2);
  engine.seek(3.3 * RATE);
  const times = attacks(play(engine, 0.6));
  assert.ok(times.length === 1 && Math.abs(times[0] - 0.2) < 0.01, `${times}`);
});

test('止めているとき・切ったときは鳴らない', () => {
  const engine = silentEngine();
  engine.setMetronome(everyHalf());
  assert.ok(play(engine, 1).every(v => v === 0), '止めている');
  engine.play(0);
  engine.setMetronome(null);
  assert.ok(play(engine, 1).every(v => v === 0), '切った');
});

test('クリックの音量', () => {
  const peak = volume => {
    const engine = silentEngine();
    engine.clickVolume = volume;
    engine.setMetronome(everyHalf());
    engine.play(0);
    return Math.max(...play(engine, 0.1).map(Math.abs));
  };
  assert.ok(Math.abs(peak(0.5) / peak(1) - 0.5) < 0.01);
  assert.equal(peak(0), 0);
});

test('カウントインのあと、曲の拍でもクリックが続く', () => {
  const engine = silentEngine();
  engine.setMetronome(everyHalf(1));
  engine.play(RATE, clicksBefore(1, 0.5));
  const times = attacks(play(engine, 3.1));
  assert.equal(times.length, 7, `${times}`);
  times.forEach((t, i) => assert.ok(Math.abs(t - i * 0.5) < 0.005, `${i + 1}番目 ${t}秒`));
});

/* ---------- リピートの前のカウント ---------- */
/** 1〜2秒の区間を、0.5秒の拍で4つ数えてからくり返す。 */
const countedLoop = (start = 1, end = 2, gap = 0.5) => ({ start: start * RATE, end: end * RATE, clicks: clicksBefore(start, gap) });
const assertTimes = (times, expected, tolerance = 0.003) => {
  assert.equal(times.length, expected.length, `${times}`);
  times.forEach((t, i) => assert.ok(Math.abs(t - expected[i]) < tolerance, `${i + 1}番目 ${t}秒（${expected[i]}秒のはず）`));
};

for (const rate of [1, 0.5, 1.5]) {
  test(`速度${rate}倍で、くり返すたびに、区間の終わりから拍の間隔で数えて頭に入る`, () => {
    const engine = silentEngine();
    engine.setRate(rate);
    engine.setMetronome(everyHalf()); // 曲の中の拍も鳴らし、数えるクリックと合わせて等間隔に並ぶかを見る
    engine.setLoop(countedLoop());
    engine.play(1 * RATE);
    // 曲2拍 → 数える4拍 を3回
    const out = play(engine, (18 * 0.5 - 0.1) / rate);
    assertTimes(attacks(out), Array.from({ length: 18 }, (_, i) => i * 0.5 / rate));
    // 高い音は、区間の頭（曲の3拍目なので低い）ではなく、数える1つ目だけ
    const high = Array.from({ length: 18 }, (_, i) => pitchAt(out, i * 0.5 / rate) > 1500 ? i : -1).filter(i => i >= 0);
    assert.deepEqual(high, [2, 8, 14]);
  });
}

test('数えている間は曲が鳴らず、位置は区間の頭で待つ', () => {
  const engine = makeEngine();
  engine.clickVolume = 0;
  engine.setLoop(countedLoop());
  engine.play(1 * RATE);
  const out = play(engine, 1.7);
  assert.equal(engine.counting, 2);
  assert.equal(engine.ideal, 1 * RATE);
  assert.ok(out.subarray(Math.round(RATE * 0.95), Math.round(RATE * 0.99)).some(v => Math.abs(v) > 0.3), '区間の終わりまで鳴る');
  assert.ok(out.subarray(1 * RATE).every(v => v === 0), '区間の終わりを過ぎたら鳴らない');
  play(engine, 1.4);
  assert.equal(engine.counting, 0);
  assert.ok(Math.abs(engine.ideal / RATE - 1.1) < 0.006, `位置 ${engine.ideal / RATE}秒`);
});

for (const [semitones, rate] of [[0, 1], [3, 1], [-4, 0.7], [0, 1.4]]) {
  test(`キー${semitones}・速度${rate}倍で、止まるときも入るときも波形が飛ばない`, () => {
    const engine = makeEngine();
    engine.clickVolume = 0;
    engine.setRate(rate);
    engine.setPitch(semitones);
    engine.setLoop(countedLoop());
    engine.play(1 * RATE);
    const out = play(engine, 9 / rate);
    const smooth = AMPLITUDE / 32768 * 2 * Math.PI * 440 * 2 ** (semitones / 12) / RATE;
    assert.ok(maxStep(out) < smooth * 1.6, `最大の変化 ${maxStep(out) / smooth}`);
    const measured = frequency(out.subarray(Math.round(3.1 / rate * RATE), Math.round(3.9 / rate * RATE)));
    assert.ok(Math.abs(measured / (440 * 2 ** (semitones / 12)) - 1) < 0.01, `数えたあとの高さ ${measured}Hz`);
  });
}

test('区間の頭の打音が、数えたあとも途切れないリピートと同じ強さで鳴る', () => {
  const hit = new Int16Array(LENGTH);
  for (let i = 0; i < 400; i++) hit[RATE + i] = 20000 * Math.exp(-i / 60);
  const peakAfter = (loop, from) => {
    const engine = makeEngine(hit);
    engine.clickVolume = 0;
    engine.setLoop(loop);
    engine.play(1.5 * RATE);
    return Math.max(...play(engine, from + 0.1).subarray(Math.round((from - 0.05) * RATE)));
  };
  const seamless = peakAfter({ start: RATE, end: 2 * RATE }, 0.5), counted = peakAfter(countedLoop(), 2.5);
  assert.ok(seamless > 0.55);
  assert.ok(Math.abs(counted / seamless - 1) < 0.02, `${counted} / ${seamless}`);
});

test('曲の終わりまでの区間でも、数えてから戻る', () => {
  const engine = silentEngine();
  engine.setMetronome(everyHalf());
  engine.setLoop(countedLoop(7, 8));
  engine.play(7 * RATE);
  assertTimes(attacks(play(engine, 5.9)), Array.from({ length: 12 }, (_, i) => i * 0.5));
  assert.equal(engine.ended, false);
  assert.equal(engine.playing, true);
});

test('曲の頭からの区間でも、数えてから入る', () => {
  const engine = silentEngine();
  engine.setMetronome(everyHalf());
  engine.setLoop(countedLoop(0, 1));
  engine.play(0, clicksBefore(0, 0.5), true);
  assertTimes(attacks(play(engine, 5.9)), Array.from({ length: 12 }, (_, i) => i * 0.5));
});

test('数えている途中で速度を変えても、残りの拍と入る位置が合う', () => {
  const engine = silentEngine();
  engine.setMetronome(everyHalf());
  engine.setLoop(countedLoop());
  engine.play(1 * RATE);
  const times = [...attacks(play(engine, 2))]; // 曲2拍、数える2拍
  assert.equal(times.length, 4);
  engine.setRate(0.5);
  assertTimes(attacks(play(engine, 3.9)), [0, 1, 2, 3], 0.006);
});

test('数えている間に止めると、曲もクリックも鳴らない', () => {
  for (const at of [0.997, 1.7]) { // 音を絞っている間と、数えている間
    const engine = makeEngine();
    engine.setLoop(countedLoop());
    engine.play(1 * RATE);
    play(engine, at);
    engine.pause();
    play(engine, 0.1);
    assert.ok(play(engine, 4).every(v => v === 0), `${at}秒で止めた`);
  }
});

test('区間の終わりの直前で止めても、数え始めない', () => {
  const engine = makeEngine();
  engine.setLoop(countedLoop());
  engine.play(1 * RATE);
  play(engine, 0.992);
  engine.pause();
  play(engine, 0.1);
  assert.ok(play(engine, 3).every(v => v === 0));
  assert.equal(engine.counting, 0);
});

test('数えている間に移動すると、数えるのをやめて移動先から鳴る', () => {
  for (const at of [0.997, 1.7]) {
    const engine = makeEngine();
    engine.clickVolume = 0;
    engine.setLoop(countedLoop(1, 2));
    engine.play(1 * RATE);
    play(engine, at);
    engine.seek(1.3 * RATE);
    const out = play(engine, 0.3);
    assert.equal(engine.counting, 0);
    assert.ok(Math.abs(engine.ideal / RATE - 1.6) < 0.01, `位置 ${engine.ideal / RATE}秒`);
    assert.ok(out.subarray(RATE * 0.02).some(v => Math.abs(v) > 0.3));
  }
});

test('数えている間にリピートを切ると、数え終わってから入り、そのまま先へ進む', () => {
  const engine = makeEngine();
  engine.setLoop(countedLoop());
  engine.play(1 * RATE);
  play(engine, 1.7);
  engine.setLoop(null);
  play(engine, 2.8); // 残りの1.3秒 + 曲1.5秒
  assert.equal(engine.counting, 0);
  assert.ok(Math.abs(engine.ideal / RATE - 2.5) < 0.01, `位置 ${engine.ideal / RATE}秒`);
});

test('再生中に切ると、次からは途切れずにくり返す', () => {
  const engine = makeEngine(), plain = makeEngine();
  engine.setLoop(countedLoop());
  for (const e of [engine, plain]) { e.play(1 * RATE); if (e === plain) e.setLoop({ start: RATE, end: 2 * RATE }); play(e, 0.5); }
  engine.setLoop({ start: RATE, end: 2 * RATE, clicks: null });
  assert.deepEqual(play(engine, 3), play(plain, 3), '数えないリピートと同じ音');
});
