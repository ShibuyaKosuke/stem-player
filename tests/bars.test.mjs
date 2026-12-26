// 検出した小節頭の乱れを直す計算のテスト。実行: node --test tests/*.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import { loadModule } from './load.mjs';

const { regularDowns } = loadModule('bars.js');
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
