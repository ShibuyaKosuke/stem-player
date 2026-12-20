// 貼り付けた歌詞に時刻を付ける計算のテスト。実行: node --test tests/*.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import { loadModule } from './load.mjs';

const { lyricChars, pastedLines, parseLrc, fitLyrics } = loadModule('lyricfit.js');
const plain = value => JSON.parse(JSON.stringify(value));
const heard = rows => rows.map(([start, end, text]) => ({ start, end, text }));
const fit = (text, rows, duration = 60) => plain(fitLyrics(text, heard(rows), duration));
const near = (actual, expected, message, tolerance = 0.6) => assert.ok(Math.abs(actual - expected) <= tolerance, `${message ?? ''} ${actual} ≒ ${expected}`);
const inOrder = lines => lines.forEach((l, i) => assert.ok(l.start <= l.end && (!i || lines[i - 1].end <= l.start + 0.011), `順に並ぶ: ${JSON.stringify(lines)}`));

test('表記の違いを無視する', () => {
  assert.equal(lyricChars('ＡＢＣ、サビ！ だよ♪').join(''), 'abcさびだよ');
  assert.deepEqual(plain(pastedLines('一行目\r\n\r\n［サビ］\n[Chorus]\n【2番】\n（コーラス）\n 二行目 ')), ['一行目', '（コーラス）', '二行目']);
});

test('聞き間違いを直し、行の始まりを書き起こしに合わせる', () => {
  const { lines, matched } = fit('青い空を見上げて歩いた\n君の声が聞こえる\nどこまでも続く道', [
    [5, 9, '青い空お見上げて歩いた'], [10, 13, '君の小江が聞こえる'], [15, 19, 'どこまでもつづく道']]);
  assert.equal(matched, 3);
  assert.deepEqual(lines.map(l => [l.start, l.text]), [[5, '青い空を見上げて歩いた'], [10, '君の声が聞こえる'], [15, 'どこまでも続く道']]);
  assert.ok(lines.every(l => !l.guess));
  inOrder(lines);
});

test('行の分け方が違っていても合わせる', () => {
  const { lines } = fit('青い空を見上げて\n一人で歩いた\n君の声が\n聞こえる', [[4, 12, '青い空を見上げて一人で歩いた'], [20, 22, '君の声が'], [22, 24, '聞こえる']]);
  near(lines[0].start, 4); near(lines[1].start, 8.5, '1行を2行に分けた'); near(lines[2].start, 20); near(lines[3].start, 22);
  const joined = fit('青い空を見上げて一人で歩いた', [[4, 8, '青い空を見上げて'], [9, 12, '一人で歩いた']]).lines[0];
  assert.deepEqual([joined.start, joined.end], [4, 12], '2行を1行にまとめた');
  inOrder(lines);
});

test('抜けた行は前後から推定し、余計な行は捨てる', () => {
  const { lines, matched } = fit('さくらが咲いている\n遠くまで風が吹く\n夏の夜の花火', [
    [2, 5, 'さくらが咲いている'], [7, 9, 'ご視聴ありがとうございました'], [20, 23, '夏の夜の花火']]);
  assert.equal(matched, 2);
  assert.equal(lines.length, 3);
  assert.equal(lines[1].guess, true);
  assert.ok(lines[1].start >= 5 && lines[1].end <= 20);
  assert.deepEqual([lines[0].start, lines[2].start], [2, 20]);
  inOrder(lines);
});

test('頭と終わりの抜けた行も、曲の中に収める', () => {
  const { lines } = fit('いちばんはじめの行\n真ん中にある歌詞\nおしまいの行です', [[10, 14, '真ん中にある歌詞']], 16);
  assert.ok(lines[0].start >= 0 && lines[0].end <= 10 && lines[0].guess);
  assert.ok(lines[2].start >= 14 && lines[2].end <= 16 && lines[2].guess);
  inOrder(lines);
});

test('くり返しのサビは、それぞれの位置に付く', () => {
  const chorus = '夢を見ていた あの日のように', rows = [[10, 14, chorus], [20, 24, '朝の光がまぶしくて'], [30, 34, chorus], [40, 44, '駅までの道を急いだ'], [50, 54, chorus]];
  const { lines } = fit(rows.map(r => r[2]).join('\n'), rows);
  assert.deepEqual(lines.map(l => l.start), [10, 20, 30, 40, 50]);
});

test('英語の歌詞', () => {
  const { lines } = fit("I'm walking down the road\nWhere did you go", [[3, 6, 'im walkin down a road'], [8, 10, 'where did you go?']]);
  assert.deepEqual(lines.map(l => l.start), [3, 8]);
});

test('合う行がないときと、書き起こしが空のとき', () => {
  assert.deepEqual(fit('まったく違う歌詞', [[1, 3, 'hello world']]), { lines: [], matched: 0 });
  assert.deepEqual(fit('歌詞', []), { lines: [], matched: 0 });
  assert.deepEqual(fit('', [[1, 3, 'あ']]), { lines: [], matched: 0 });
  assert.throws(() => fitLyrics('あ'.repeat(10000), heard([[0, 1, 'い'.repeat(10000)]]), 60), /長すぎます/);
});

test('時刻付きの歌詞（LRC）は、その時刻を使う', () => {
  const lrc = '[ti:曲名]\n[00:05.50]一行目\n[00:10.25][00:30.00]サビ\n[00:14]\n[00:20.5]<00:20.5>二<00:21.0>行目\n[09:00.00]曲より後ろ';
  assert.deepEqual(plain(parseLrc(lrc, 60)), [
    { start: 5.5, end: 10.25, text: '一行目' }, { start: 10.25, end: 14, text: 'サビ' },
    { start: 20.5, end: 30, text: '二行目' }, { start: 30, end: 60, text: 'サビ' }]);
  assert.equal(plain(parseLrc('[offset:500]\n[00:05.50]あ', 60))[0].start, 5);
  assert.equal(parseLrc('[サビ]\nただの歌詞', 60), null);
  assert.equal(fit('[00:01.00]書き起こしと違っていてもよい', [[9, 10, 'abc']]).matched, 1);
});
