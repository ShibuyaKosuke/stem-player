// 再生エンジン（web/engine.js）のテスト。実行: node --test tests/*.test.mjs
// 正弦波を鳴らし、出力の周波数（キー）と再生位置（速度）を確かめる。
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const source = readFileSync(new URL('../web/engine.js', import.meta.url), 'utf8');
const StemEngine = new Function(source + '; return StemEngine')();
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
