// タブ譜を手で直すときの計算のテスト。実行: node --test tests/*.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const module = { exports: {} };
new Function('module', readFileSync(new URL('../web/tabedit.js', import.meta.url), 'utf8'))(module);
const { tabPitch, moveString, setFret, tabGrid, gridStep, gridNearest, shiftNote, resizeNote, newTabNote, sortTabNotes } = module.exports;

const GUITAR = [40, 45, 50, 55, 59, 64]; // E2 A2 D3 G3 B3 E4
const BASS = [28, 33, 38, 43];
const note = (string, fret, start = 1, end = 1.5, tuning = GUITAR) => ({ start, end, string, fret, pitch: tabPitch(string, fret, tuning) });

test('弦とフレットから音の高さ', () => {
  assert.equal(tabPitch(1, 0, GUITAR), 64);
  assert.equal(tabPitch(6, 3, GUITAR), 43);
  assert.equal(tabPitch(4, 5, BASS), 33);
});

test('同じ音のまま弦を移す', () => {
  const g = note(1, 5); // A4
  assert.deepEqual(pick(moveString(g, 1, GUITAR, 22)), [2, 10], '低い弦へ');
  assert.deepEqual(pick(moveString(moveString(g, 1, GUITAR, 22), -1, GUITAR, 22)), [1, 5], '戻せる');
  assert.equal(moveString(g, -1, GUITAR, 22), null, '1弦より上はない');
  assert.equal(moveString(note(2, 10), 1, GUITAR, 22).pitch, 69, '音の高さは変えない');
  // 6弦の開放（E2）は、ほかの弦では弾けない
  assert.equal(moveString(note(6, 0), -1, GUITAR, 22), null);
  // 1弦の22フレットは、2弦では27フレットになるので弾けない
  assert.equal(moveString(note(1, 22), 1, GUITAR, 22), null);
  // 弾けない弦は飛ばす: 3弦の0フレット（D3）は、4弦なら5フレット
  assert.deepEqual(pick(moveString(note(3, 0), 1, GUITAR, 22)), [4, 5]);
  assert.equal(moveString(note(3, 0), 1, GUITAR, 22).edited, true);
});
const pick = n => [n.string, n.fret];

test('フレットを変えると音の高さも変わる', () => {
  const n = setFret(note(2, 1), 3, GUITAR, 22);
  assert.deepEqual([n.fret, n.pitch, n.edited], [3, 62, true]);
  assert.equal(setFret(note(2, 1), 23, GUITAR, 22), null);
  assert.equal(setFret(note(2, 1), -1, GUITAR, 22), null);
  assert.equal(setFret(note(1, 1, 1, 1.5, BASS), 21, BASS, 20), null, 'ベースは20フレットまで');
});

test('目盛りは拍と8分音符', () => {
  const grid = tabGrid([1, 2, 3], 10);
  assert.deepEqual(grid, [0, 1, 1.5, 2, 2.5, 3, 3.5]);
  assert.equal(gridStep(grid, 1.5, 1), 2);
  assert.equal(gridStep(grid, 1.5, -1), 1);
  assert.equal(gridStep(grid, 1.498, -1), 1, '少しずれていても目盛りの上とみなす');
  assert.equal(gridStep(grid, 3.5, 1), null);
  assert.equal(gridNearest(grid, 1.7), 1.5);
  assert.deepEqual(tabGrid([], 0.5), [0, 0.125, 0.25, 0.375, 0.5], '拍がなければ0.125秒ごと');
  assert.deepEqual(tabGrid([0, 0.5], 0.6), [0, 0.25, 0.5], '曲の長さを超えない');
});

test('音を前後に動かすと長さはそのまま', () => {
  const grid = tabGrid([1, 2, 3], 10);
  const moved = shiftNote(note(1, 0, 1.5, 1.8), grid, 1);
  assert.deepEqual([moved.start, moved.end], [2, 2.3]);
  assert.deepEqual([shiftNote(note(1, 0, 1.5, 1.8), grid, -1).start], [1]);
  assert.equal(shiftNote(note(1, 0, 0, 0.5), grid, -1), null, '曲の頭より前には動かさない');
});

test('音の長さを変える', () => {
  const grid = tabGrid([1, 2, 3], 10);
  assert.equal(resizeNote(note(1, 0, 1, 1.5), grid, 1, 10).end, 2);
  assert.equal(resizeNote(note(1, 0, 1, 2), grid, -1, 10).end, 1.5);
  assert.equal(resizeNote(note(1, 0, 1, 1.5), grid, -1, 10), null, '始まりより前にはしない');
  assert.equal(resizeNote(note(1, 0, 3, 3.5), grid, 1, 10).end, 3.625, '目盛りの外は0.125秒ずつ');
});

test('足す音は目盛りにそろえ、8分音符の長さ', () => {
  const grid = tabGrid([1, 2, 3], 10);
  const n = newTabNote(1.9, 2, 3, grid, GUITAR, 10);
  assert.deepEqual(n, { start: 2, end: 2.5, string: 2, fret: 3, pitch: 62, amplitude: 0.5, edited: true });
});

test('時刻、同じ時刻は1弦からの順に並べる', () => {
  const notes = [note(3, 0, 2), note(1, 0, 1), note(2, 0, 1)];
  assert.deepEqual(sortTabNotes(notes).map(n => [n.start, n.string]), [[1, 1], [1, 2], [2, 3]]);
});
