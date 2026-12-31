// 印刷と PDF の譜面の計算（行の割り当て、ページの分け方）のテスト。実行: node --test tests/*.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import { loadModule } from './load.mjs';

const { lyricBar, sheetContent, sheetRows, splitPages } = loadModule('sheet.js');

/** 1小節2秒の、コードの行。first は最初の小節の番号（0以下なら、1小節目より前がある）。 */
function chordRows(count, first = 1) {
  const rows = new Map();
  for (let i = 0; i < count; i++) {
    const number = first + i, row = Math.floor((number - 1) / 4);
    if (!rows.has(row)) rows.set(row, [null, null, null, null]);
    rows.get(row)[number - 1 - row * 4] = { number, start: i * 2, parts: [] };
  }
  return [...rows.values()];
}
const line = (start, end, text = '歌詞') => ({ start, end, text });
/** 行ごとの歌詞を「小節の位置+幅:歌詞」の形で返す。 */
const words = rows => rows.map(row => row.words.map(w => `${w.col}+${w.span}:${w.texts.join('/')}`));
const score = (lyrics, more = {}) => sheetRows({ show: 'both', lines: chordRows(8), lyrics, ...more });

test('歌詞は、歌い始める小節の下に置き、次の歌詞の手前まで使う', () => {
  assert.deepEqual(words(score([line(0.5, 3, 'あ'), line(4, 7, 'い'), line(8, 15, 'う')])), [['0+2:あ', '2+2:い'], ['0+4:う']]);
});

test('小節の終わりから歌い始める行（弱起）は、次の小節に置く', () => {
  assert.deepEqual(words(score([line(7.4, 11, 'つぎの行へ')])), [[], ['0+4:つぎの行へ']]);
  assert.deepEqual(words(score([line(7.4, 8.2, '短い')])), [['3+1:短い'], []], '歌の多くが前の小節にあれば、動かさない');
  assert.deepEqual(words(score([line(6.5, 11, '前半から')])), [['3+1:前半から'], []], '小節の前半から始まるなら、動かさない');
  const bars = chordRows(8).flat();
  assert.equal(lyricBar(line(15.8, 20), bars), 7, '最後の小節より先はない');
  assert.equal(lyricBar(line(3.999, 6), bars), 2, '時刻のわずかなずれは、小節の頭とみなす');
});

test('同じ小節で始まる歌詞は、重ねて並べる', () => {
  assert.deepEqual(words(score([line(0, 0.8, 'ヘイ'), line(1, 1.9, 'ホー'), line(2, 4, 'つづき')]))[0], ['0+1:ヘイ/ホー', '1+3:つづき']);
});

test('長い歌詞は行の終わりまで使い、次の歌詞を下の段に置く', () => {
  const long = 'とても長い歌詞が一小節の間に歌われるので、次の歌詞の手前では折り返しきれない', [row] = score([line(0, 1.9, long), line(2, 4, '次'), line(6, 8, 'その次')]);
  assert.deepEqual(row.words.map(w => [w.line, w.col, w.span]), [[0, 0, 4], [1, 1, 2], [1, 3, 1]]);
  assert.equal(score([line(0, 1.9, 'a'.repeat(40)), line(2, 4, '次')])[0].words[1].line, 0, '半角は、全角の半分ほどの幅');
});

test('最初の小節より前と、最後の小節より後の歌詞も落とさない', () => {
  const late = chordRows(8).map(row => row.map(bar => ({ ...bar, start: bar.start + 10 })));
  assert.deepEqual(words(score([line(1, 3, '前'), line(99, 101, '後')], { lines: late })), [['0+4:前'], ['3+1:後']]);
  assert.deepEqual(words(score([line(0.1, 1.5, 'まえ')], { lines: chordRows(6, 0) }))[0], ['3+1:まえ'], '1小節目より前の小節');
});

test('空の歌詞は載せず、もとの行も変えない', () => {
  const lines = chordRows(4), before = JSON.stringify(lines);
  assert.deepEqual(words(sheetRows({ show: 'both', lines, lyrics: [line(0, 2, '  '), line(2, 4, 'あ')] })), [['1+3:あ']]);
  assert.equal(JSON.stringify(lines), before);
});

test('区間の名前は、始まる小節の上に置く', () => {
  const sections = [{ start: 0, end: 8, name: 'Aメロ' }, { start: 3.99, end: 8, name: '後半' }, { start: 4, end: 6, name: '練習' }];
  assert.deepEqual(score([], { sections })[0].labels, [{ col: 0, text: 'Aメロ' }, { col: 2, text: '後半・練習' }]);
});

test('コードだけなら歌詞を、歌詞だけならコードを載せない', () => {
  const lyrics = [line(0, 2, 'あ'), line(2.5, 4, 'い'), line(9, 11, 'う')];
  assert.deepEqual(words(score(lyrics, { show: 'chords' })), [[], []]);
  assert.deepEqual(score(lyrics, { show: 'lyrics' }), [
    { text: 'あ', label: '', gap: false }, { text: 'い', label: '', gap: false }, { text: 'う', label: '', gap: true }], '間奏のあとは空ける');
});

test('歌詞だけの譜面の、区間の名前', () => {
  const lyrics = [line(0, 2), line(7.5, 9), line(10, 12)];
  const sections = [{ start: 8, end: 12, name: 'サビ' }, { start: 13, end: 20, name: '間奏' }, { start: 2, end: 7, name: 'ソロ' }];
  assert.deepEqual(score(lyrics, { show: 'lyrics', sections }).map(row => row.label), ['', 'サビ', ''], '少し早く歌い始めた行も。歌のない区間は出さない');
});

test('片方しかない曲は、あるほうだけを載せる', () => {
  assert.equal(sheetContent('both', true, true), 'both');
  assert.equal(sheetContent('lyrics', true, false), 'chords');
  assert.equal(sheetContent('chords', false, true), 'lyrics');
  assert.equal(sheetContent('both', false, false), '');
  assert.deepEqual(sheetRows({ show: 'both', lines: [], lyrics: [line(0, 1, 'あ')] }).map(row => row.text), ['あ']);
  assert.deepEqual(sheetRows({ show: 'both', lines: [], lyrics: [line(0, 1, ' ')] }), []);
});

test('ページに分ける', () => {
  assert.deepEqual(splitPages([10, 10, 10], 30, 40), [[0, 3]]);
  assert.deepEqual(splitPages([10, 10, 10, 10, 10, 10], 20, 30), [[0, 2], [2, 5], [5, 6]], '2ページ目からは多く入る');
  assert.deepEqual(splitPages([50, 10], 20, 30), [[0, 1], [1, 2]], '1行でページより高くても進む');
  assert.deepEqual(splitPages([], 20, 30), [[0, 0]]);
});
