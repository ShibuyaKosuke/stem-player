// コードの表記・移調と、小節への割り当てのテスト。実行: node --test tests/*.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import { loadModule } from './load.mjs';

const { chordName, songKeyName, songKeyText, parseChord, chordLines } = loadModule('chords.js');
const chord = (root, suffix = '', bass = null) => ({ root, suffix, bass });

test('キーに合わせて♯と♭を使い分ける', () => {
  assert.equal(chordName(chord(10, 'maj7'), { root: 5, minor: false }), 'B♭maj7');
  assert.equal(chordName(chord(6, 'm7♭5'), { root: 7, minor: false }), 'F♯m7♭5');
  assert.equal(chordName(chord(8), { root: 5, minor: true }), 'A♭');
  assert.equal(chordName(chord(1), null), 'C♯');
  assert.equal(chordName(null, null), 'N.C.');
});

test('分数コードの低音は、ルートからの度数に合う文字で書く', () => {
  const F = { root: 5, minor: false };
  assert.equal(chordName(chord(2, '7', 6), F), 'D7/F♯');
  assert.equal(chordName(chord(0, '7', 10), null), 'C7/B♭');
  assert.equal(chordName(chord(5, '', 7), F), 'F/G');
  assert.equal(chordName(chord(6, 'dim'), F), 'F♯dim');
});

test('移調すると、ルートと分数コードの低音が動く', () => {
  assert.equal(chordName(chord(0, '', 4), { root: 0, minor: false }, 1), 'D♭/F');
  assert.equal(chordName(chord(0, 'm7'), { root: 0, minor: false }, -3), 'Am7');
});

test('キーの名前は、そのキーのコード名と同じ♯・♭で書く', () => {
  const names = minor => Array.from({ length: 12 }, (_, root) => songKeyName({ root, minor }));
  assert.deepEqual(names(false), ['C', 'D♭', 'D', 'E♭', 'E', 'F', 'F♯', 'G', 'A♭', 'A', 'B♭', 'B'].map(n => `${n} メジャー`));
  assert.deepEqual(names(true), ['C', 'C♯', 'D', 'D♯', 'E', 'F', 'F♯', 'G', 'G♯', 'A', 'B♭', 'B'].map(n => `${n} マイナー`));
  for (let root = 0; root < 12; root++) for (const minor of [false, true]) for (let shift = -6; shift <= 6; shift++) {
    const key = { root, minor };
    assert.equal(songKeyName(key, shift).split(' ')[0] + (minor ? 'm' : ''), chordName(chord(root, minor ? 'm' : ''), key, shift));
  }
});

test('曲のキーは、推定か直したものかと、移調したあとのキーを書く', () => {
  const A = { root: 9, minor: false }, Fsm = { root: 6, minor: true };
  assert.equal(songKeyText(A), 'キー: A メジャー（推定）');
  assert.equal(songKeyText(A, -1), 'キー: A → A♭ メジャー（推定）');
  assert.equal(songKeyText(Fsm, 1, true), 'キー: F♯ → G マイナー');
  assert.equal(songKeyText(null, 2), '');
  assert.equal(songKeyText(undefined), '');
});

test('入力されたコード名を読み取る', () => {
  assert.deepEqual(parseChord('F#m7b5'), chord(6, 'm7♭5'));
  assert.deepEqual(parseChord(' Bbmaj7 '), chord(10, 'maj7'));
  assert.deepEqual(parseChord('CM7/E'), chord(0, 'maj7', 4));
  assert.deepEqual(parseChord('Ａｍ７'), chord(9, 'm7'));
  assert.deepEqual(parseChord('C/C'), chord(0));
  assert.deepEqual(parseChord('Bb7(b9)'), chord(10, '7(♭9)'));
  assert.equal(parseChord('N.C.'), null);
  for (const bad of ['', 'H7', 'Cabc', 'C/', 'm7', 'C<b>']) assert.equal(parseChord(bad), undefined, bad);
});

test('移調中に表示された名前を読み取ると、元のコードに戻る', () => {
  for (let shift = -6; shift <= 6; shift++) {
    for (let root = 0; root < 12; root++) {
      const c = chord(root, 'm7', (root + 3) % 12);
      assert.deepEqual(parseChord(chordName(c, { root: 0, minor: false }, shift), shift), c);
    }
  }
});

test('小節ごとにコードをまとめ、1小節目を行の頭に置く', () => {
  const beats = [0, 1, 2, 3, 4, 5, 6, 7, 8], C = chord(0), G = chord(7);
  const bars = [{ number: 0, beats: [0] }, { number: 1, beats: [1, 2, 3, 4] }, { number: 2, beats: [5, 6, 7, 8] }];
  const lines = chordLines(bars, beats, [C, C, C, G, G, G, G, G, null]);
  assert.equal(lines.length, 2);
  assert.deepEqual(lines[0].map(b => b?.number), [undefined, undefined, undefined, 0]);
  assert.deepEqual(lines[1][0].parts.map(p => [p.chord, p.first, p.last, p.start]), [[C, 1, 2, 1], [G, 3, 4, 3]]);
  assert.deepEqual(lines[1][1].parts.map(p => [p.chord, p.first, p.last]), [[G, 5, 7], [null, 8, 8]]);
  assert.deepEqual(chordLines([], beats, [C]), []);
});
