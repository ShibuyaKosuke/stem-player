// 検出した小節頭の乱れを直す計算のテスト。実行: node --test tests/*.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import { loadModule } from './load.mjs';

const { regularDowns, loopClicks } = loadModule('bars.js');
/** 小節ごとの拍数の並びを直した結果を、同じ形で返す。 */
function fix(sizes, first = 0) {
  const downs = [first];
  for (const n of sizes) downs.push(downs.at(-1) + n);
  const result = regularDowns(downs);
  assert.equal(result[0], first, '最初の小節頭は動かさない');
  return result.slice(1).map((d, i) => d - result[i]);
}
const four = n => new Array(n).fill(4);

test('2拍ずつに割れた小節を1小節に戻す', () => {
  assert.deepEqual(fix([...four(6), 2, 2, ...four(6), 2, 2, 2, 2, ...four(4)], 3), four(19));
  assert.deepEqual(fix([...four(6), 1, 3, 1, 3, ...four(6)]), four(14));
});

test('見落とした小節頭を補う', () => {
  assert.deepEqual(fix([...four(4), 8, ...four(4)]), four(10));
});

test('曲の途中の2拍の小節や、拍の数が合わない所は残す', () => {
  assert.deepEqual(fix([...four(5), 2, ...four(5)]), [...four(5), 2, ...four(5)]);
  assert.deepEqual(fix([...four(5), 5, ...four(5)]), [...four(5), 5, ...four(5)]);
});

test('2拍の小節の位置が決まらないときは、前に寄せる', () => {
  assert.deepEqual(fix([...four(3), 2, 2, 2, 2, 2, ...four(6)]), [...four(3), 2, ...four(8)]);
});

test('3拍子も揃える', () => {
  assert.deepEqual(fix([3, 3, 3, 1, 2, 3, 3, 3]), new Array(7).fill(3));
});

test('基本の拍数がはっきりしない曲や、小節頭が1つの曲は変えない', () => {
  for (const sizes of [[], [2, 2, 2, 2], [4, 3, 5, 2, 4, 6]]) assert.deepEqual(fix(sizes), sizes);
});

/* ---------- リピートの前に数える拍 ---------- */
/** size拍子でcount小節。拍の間隔はgap秒、1拍目はfirst秒。 */
const song = (size, count, gap = 0.5, first = 0) => Array.from({ length: count }, (_, i) => ({
  number: i + 1, beats: Array.from({ length: size }, (_, k) => first + (i * size + k) * gap) }));
const round = clicks => clicks.map(c => [Math.round(c.at * 1000) / 1000, c.number]);

test('区間の頭の1小節前から、拍の間隔で1小節ぶん数える', () => {
  assert.deepEqual(round(loopClicks(song(4, 8), 4)), [[2, 1], [2.5, 2], [3, 3], [3.5, 4]]);
  assert.deepEqual(round(loopClicks(song(4, 8), 0)), [[-2, 1], [-1.5, 2], [-1, 3], [-0.5, 4]], '曲の頭');
});

test('3拍子は3つ、6拍子は6つ、2拍子は2小節で4つ数える', () => {
  const numbers = size => loopClicks(song(size, 8), size).map(c => c.number);
  assert.deepEqual(numbers(3), [1, 2, 3]);
  assert.deepEqual(numbers(6), [1, 2, 3, 4, 5, 6]);
  assert.deepEqual(numbers(2), [1, 2, 3, 4]);
  assert.equal(loopClicks(song(16, 2), 0).length, 4, '小節がうまく検出できていない曲');
});

test('曲の終わりの途切れた小節でも、曲の拍子で数える', () => {
  const list = song(4, 8);
  list.at(-1).beats.length = 1;
  assert.deepEqual(round(loopClicks(list, 14)), [[12, 1], [12.5, 2], [13, 3], [13.5, 4]]);
});

test('区間の頭が拍に合っていなければ、すぐあとの拍へ向けて数える', () => {
  // 4.2秒から入ると、次の拍は4.5秒。クリックは曲の拍の上に並び、最後のクリックのあと、拍の途中で曲に入る
  assert.deepEqual(round(loopClicks(song(4, 8), 4.2)), [[2.5, 1], [3, 2], [3.5, 3], [4, 4]]);
  for (const start of [3.97, 4.03]) assert.equal(loopClicks(song(4, 8), start).at(-1).at, 3.5, '検出のずれは、合っているとみなす');
});

test('拍が検出されていない所の区間でも、続きの拍で数える', () => {
  assert.deepEqual(round(loopClicks(song(4, 4, 0.5, 5), 2)), [[0, 1], [0.5, 2], [1, 3], [1.5, 4]], '最初の拍より前');
  assert.deepEqual(round(loopClicks(song(4, 4), 12)), [[10, 1], [10.5, 2], [11, 3], [11.5, 4]], '最後の拍よりあと');
});

test('拍がわからない曲では数えない', () => {
  assert.equal(loopClicks([], 0), null);
  assert.equal(loopClicks([{ number: 1, beats: [1] }], 1), null);
});
