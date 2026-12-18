// 書き出す音を作る Worker（web/render.js）のテスト。実行: node --test tests/*.test.mjs
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { load } from './load.mjs';

const RATE = 44100;
const StemEngine = load('engine.js', { footer: 'return StemEngine;' })();
// Worker の中と同じように、engine.js の StemEngine・RATE と postMessage が見える所で render.js を動かす
const worker = load('render.js', { params: ['scope'], prefix: 'with (scope) { ', suffix: '\nscope.onmessage = onmessage; }' });

/** Worker として動かし、送られたメッセージを返す。 */
function render(data) {
  const messages = [];
  const scope = { postMessage: m => messages.push(m), importScripts: () => {}, StemEngine, RATE, onmessage: null };
  worker(scope);
  scope.onmessage({ data });
  return messages;
}

const tone = (freq, seconds, amplitude = 8000) => Int16Array.from({ length: seconds * RATE }, (_, i) => Math.round(amplitude * Math.sin(2 * Math.PI * freq * i / RATE)));
const rms = (a, from = 0, to = a.length) => Math.sqrt(a.subarray(from, to).reduce((s, v) => s + v * v, 0) / (to - from));
const base = (stems, extra = {}) => ({ stems, onsets: new Uint8Array(Math.ceil(4 * RATE / 256)), length: 4 * RATE,
  rate: 1, semitones: 0, start: 0, end: 4, beats: null, clickVolume: 1, ...extra });

test('範囲の長さで作り、進み具合を知らせる', () => {
  const s = tone(440, 4);
  const messages = render(base([{ l: s, r: s, target: 1, panTarget: 0 }], { start: 1, end: 3 }));
  const done = messages.at(-1);
  assert.equal(done.type, 'done');
  assert.equal(done.l.length, 2 * RATE);
  assert.ok(messages.some(m => m.type === 'progress'));
});

test('頭から音が鳴り、最後はフェードアウトする', () => {
  const s = tone(440, 4);
  const { l } = render(base([{ l: s, r: s, target: 1, panTarget: 0 }])).at(-1);
  assert.ok(Math.abs(rms(l, 0, 200) - rms(l, RATE, RATE + 200)) < 0.03, '頭の音を削らない');
  assert.ok(Math.abs(l.at(-1)) < 0.001, '最後は無音');
});

test('音量とパンは、始めから設定のとおり', () => {
  const s = tone(440, 4);
  const full = render(base([{ l: s, r: s, target: 1, panTarget: 0 }])).at(-1);
  const half = render(base([{ l: s, r: s, target: 0.5, panTarget: 1 }])).at(-1);
  assert.ok(Math.abs(rms(half.r, 0, 1000) / rms(full.r, 0, 1000) - 0.5) < 0.02, '右は半分の音量');
  assert.ok(rms(half.l, 0, 1000) < 1e-6, '右いっぱいなら左は鳴らない');
});

test('速度を落とすと長くなり、パートを混ぜる', () => {
  const a = tone(440, 4), b = tone(660, 4);
  const { l } = render(base([{ l: a, r: a, target: 1, panTarget: 0 }, { l: b, r: b, target: 1, panTarget: 0 }], { rate: 0.5, end: 2 })).at(-1);
  assert.equal(l.length, 4 * RATE, '2秒ぶんを半分の速さで4秒');
  assert.ok(rms(l, RATE, 2 * RATE) > 0.22, '2つのパートを足している（1つなら0.17ほど）');
});

test('クリックを入れられる', () => {
  const silent = new Int16Array(4 * RATE);
  const beats = [0, 0.5, 1, 1.5].map((at, i) => ({ at, number: i + 1 }));
  const { l } = render(base([{ l: silent, r: silent, target: 1, panTarget: 0 }], { end: 2, beats })).at(-1);
  for (const at of [0, 0.5, 1, 1.5]) assert.ok(rms(l, at * RATE, at * RATE + 1000) > 0.05, `${at}秒にクリック`);
  assert.ok(rms(l, 0.3 * RATE, 0.45 * RATE) < 1e-6, '拍のあいだは無音');
});
