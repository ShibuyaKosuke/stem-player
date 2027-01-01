// MIDI ファイルを作る計算のテスト。できたファイルを読み戻して確かめる。実行: node --test tests/*.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import { loadModule } from './load.mjs';

const { chordTones, chordNotes, midiFile } = loadModule('midi.js');
const { chordLines } = loadModule('chords.js');

/** MIDI ファイルを読み、テンポの変化をたどって、音を秒に直す。 */
function read(file) {
  const view = new DataView(file.buffer);
  const name = at => String.fromCharCode(...file.slice(at, at + 4));
  assert.equal(name(0), 'MThd');
  assert.deepEqual([view.getUint32(4), view.getUint16(8)], [6, 1], 'フォーマット1');
  const ppq = view.getUint16(12), tracks = [];
  let at = 14;
  for (let n = 0; n < view.getUint16(10); n++) {
    assert.equal(name(at), 'MTrk');
    const end = at + 8 + view.getUint32(at + 4), track = { events: [] };
    at += 8;
    let tick = 0;
    const number = () => { let value = 0, byte; do { byte = file[at++]; value = value << 7 | byte & 0x7F; } while (byte & 0x80); return value; };
    while (at < end) {
      assert.equal(track.end, undefined, '終わりの印のあとには何もない');
      tick += number();
      const status = file[at++];
      if (status === 0xFF) {
        const type = file[at++], length = number(), data = [...file.slice(at, at += length)];
        if (type === 0x2F) track.end = tick;
        else track.events.push({ tick, type, data });
      } else if (status >> 4 === 0xC) track.program = file[at++];
      else track.events.push({ tick, on: status >> 4 === 9, channel: status & 15, pitch: file[at++], velocity: file[at++] });
    }
    assert.equal(at, end, 'トラックの長さが合う');
    assert.notEqual(track.end, undefined);
    tracks.push(track);
  }
  assert.equal(at, file.length);
  const tempos = tracks[0].events.filter(e => e.type === 0x51).map(e => ({ tick: e.tick, beat: (e.data[0] << 16 | e.data[1] << 8 | e.data[2]) / 1e6 }));
  const seconds = tick => tempos.reduce((sum, { tick: from, beat }, i) =>
    sum + Math.max(0, Math.min(tick, tempos[i + 1]?.tick ?? Infinity) - from) / ppq * beat, 0);
  const sizes = tracks[0].events.filter(e => e.type === 0x58).map(e => [e.tick / ppq, e.data[0]]);
  const keys = tracks[0].events.filter(e => e.type === 0x59).map(e => [e.data[0] << 24 >> 24, e.data[1]]);
  const parts = tracks.slice(1).map(({ events, program, end }) => {
    const notes = [], sounding = new Map();
    for (const e of events.filter(e => 'on' in e)) {
      if (e.on) {
        assert.ok(!sounding.has(e.pitch), '鳴っている音を、もう一度鳴らさない');
        sounding.set(e.pitch, e);
      } else {
        const start = sounding.get(e.pitch);
        assert.ok(start && e.tick > start.tick, '音の長さがある');
        notes.push({ start: seconds(start.tick), end: seconds(e.tick), pitch: e.pitch, beat: start.tick / ppq, velocity: start.velocity, channel: start.channel });
        sounding.delete(e.pitch);
      }
    }
    assert.equal(sounding.size, 0, '鳴りっぱなしの音がない');
    notes.sort((a, b) => a.start - b.start || a.pitch - b.pitch);
    return { name: String.fromCharCode(...events.find(e => e.type === 3).data), program, notes, end: seconds(end) };
  });
  return { tempos: tempos.map(t => ({ at: t.tick / ppq, bpm: 60 / t.beat })), sizes, keys, parts, ends: tracks.map(t => seconds(t.end)) };
}

/** 小節の一覧。beats を size 拍ずつに分ける。 */
const barsOf = (beats, size = 4) => Array.from({ length: Math.ceil(beats.length / size) }, (_, i) => ({ beats: beats.slice(i * size, (i + 1) * size) }));
const steady = (count, gap = 0.5, from = 0) => Array.from({ length: count }, (_, i) => from + i * gap);
const part = (notes, more) => ({ name: 'Guitar', program: 27, notes, ...more });
const near = (actual, expected, message = '', within = 0.0011) =>
  assert.ok(Math.abs(actual - expected) <= within, `${message} ${actual} ≠ ${expected}`);
function sameNotes(actual, expected, within) {
  assert.equal(actual.length, expected.length);
  expected.forEach((n, i) => {
    assert.equal(actual[i].pitch, n.pitch, `${i} 番目の高さ`);
    near(actual[i].start, n.start, `${i} 番目の始まり`, within);
    near(actual[i].end, n.end, `${i} 番目の終わり`, within);
  });
}

test('音の高さ・時刻・長さが元のまま入り、テンポと拍子も付く', () => {
  const notes = [{ start: 0, end: 1, pitch: 40 }, { start: 0.5, end: 0.75, pitch: 64 }, { start: 3.123, end: 7.9, pitch: 45 }];
  const midi = read(midiFile({ parts: [part(notes)], bars: barsOf(steady(16)), key: { root: 9, minor: true }, start: 0, end: 8 }));
  sameNotes(midi.parts[0].notes, notes);
  assert.deepEqual([midi.parts[0].name, midi.parts[0].program], ['Guitar', 27]);
  assert.deepEqual(midi.sizes, [[0, 4]]);
  assert.ok(midi.tempos.every(t => t.bpm === 120));
  assert.deepEqual(midi.keys, [[0, 1]], 'Aマイナー');
  near(midi.parts[0].end, 8, '範囲の終わりまで続く');
});

test('演奏の速さが揺れても、時刻はそのままで、小節線に合う', () => {
  // 1小節ごとに 110〜140 BPM で変わり、検出の刻み（20ms）の揺れもある
  const beats = [];
  let t = 1.37;
  for (let bar = 0; bar < 12; bar++) for (let i = 0; i < 4; i++) { beats.push(Math.round(t * 50) / 50); t += 60 / (110 + bar * 7 % 31); }
  const notes = beats.map((start, i) => ({ start, end: start + 0.2, pitch: 40 + i }));
  const midi = read(midiFile({ parts: [part(notes)], bars: barsOf(beats), start: 0, end: t + 1 }));
  sameNotes(midi.parts[0].notes, notes);
  const lead = Math.round(midi.parts[0].notes[0].beat);
  notes.forEach((_, i) => {
    const { beat } = midi.parts[0].notes[i];
    near(beat, lead + i, '拍の位置', i % 4 ? 0.06 : 0.002);
  });
  assert.ok(midi.tempos.every(({ bpm }) => bpm > 100 && bpm < 150), '検出の刻みの揺れを、大きなテンポの変化にしない');
  assert.ok(midi.tempos.length <= 14, '小節ごとに1つ');
});

test('拍が小節の中で大きく揺れる所は、拍ごとにテンポを変える', () => {
  const beats = [0, 0.5, 1, 1.5, 2, 2.5, 3.1, 3.9, 5, 5.5, 6, 6.5];
  const notes = beats.map(start => ({ start, end: start + 0.1, pitch: 50 }));
  const midi = read(midiFile({ parts: [part(notes)], bars: barsOf(beats), start: 0, end: 7 }));
  sameNotes(midi.parts[0].notes, notes);
  midi.parts[0].notes.forEach((n, i) => near(n.beat, i, '拍の位置', 0.003));
});

test('曲の入りは、ふつうの速さの拍で埋めて、1小節目の頭を小節線に合わせる', () => {
  const beats = steady(16, 0.5, 3.2); // 3.2秒は6拍ぶん。2拍の小節と4拍の小節になる
  const midi = read(midiFile({ parts: [part([{ start: 3.2, end: 3.7, pitch: 60 }])], bars: barsOf(beats), start: 0, end: 12 }));
  assert.deepEqual(midi.sizes, [[0, 2], [2, 4]]);
  near(midi.parts[0].notes[0].beat, 6, '', 0.002);
  near(midi.parts[0].notes[0].start, 3.2);
  // 最初の拍が曲の頭のすぐあとなら、そこを曲の頭から始まる小節にする
  const close = read(midiFile({ parts: [part([{ start: 0.08, end: 0.5, pitch: 60 }])], bars: barsOf(steady(16, 0.5, 0.08)), start: 0, end: 8 }));
  assert.deepEqual(close.sizes, [[0, 4]]);
  near(close.parts[0].notes[0].start, 0.08, '音の時刻はずらさない');
});

test('拍を検出できていない所は、ふつうの速さの拍で埋める', () => {
  const beats = [...steady(8), ...steady(8, 0.5, 30)];
  const notes = [{ start: 3.5, end: 20, pitch: 60 }, { start: 30, end: 31, pitch: 61 }];
  const midi = read(midiFile({ parts: [part(notes)], bars: barsOf(beats), start: 0, end: 34 }));
  sameNotes(midi.parts[0].notes, notes);
  assert.ok(midi.tempos.every(({ bpm }) => bpm > 110 && bpm < 130));
  near(midi.parts[0].notes[1].beat, 60, '', 0.002);
});

test('3拍子、途中の2拍の小節、小節の頭を検出できなかった曲', () => {
  const play = bars => read(midiFile({ parts: [part([{ start: 0, end: 1, pitch: 60 }])], bars, start: 0, end: 10 }));
  assert.deepEqual(play(barsOf(steady(12), 3)).sizes, [[0, 3]]);
  const t = steady(14);
  assert.deepEqual(play([{ beats: t.slice(0, 4) }, { beats: t.slice(4, 6) }, { beats: t.slice(6, 10) }, { beats: t.slice(10) }]).sizes, [[0, 4], [4, 2], [6, 4]]);
  assert.deepEqual(play([{ beats: steady(300) }]).sizes, [[0, 4]]);
});

test('拍がわからない曲は、120 BPM で時刻どおりに置く', () => {
  const notes = [{ start: 1.234, end: 2.345, pitch: 60 }];
  const midi = read(midiFile({ parts: [part(notes)], bars: [], start: 0, end: 5 }));
  sameNotes(midi.parts[0].notes, notes);
  assert.deepEqual([midi.tempos, midi.sizes, midi.keys], [[{ at: 0, bpm: 120 }], [], []]);
});

test('速度とキーを反映する', () => {
  const notes = [{ start: 2, end: 3, pitch: 40 }, { start: 4, end: 4.5, pitch: 125 }, { start: 5, end: 6, pitch: 47 }];
  const midi = read(midiFile({ parts: [part(notes)], bars: barsOf(steady(16)), key: { root: 9, minor: false }, start: 0, end: 8, rate: 0.5, shift: 3 }));
  sameNotes(midi.parts[0].notes, [{ start: 4, end: 6, pitch: 43 }, { start: 10, end: 12, pitch: 50 }]); // MIDI にない高さの音は除く
  assert.ok(midi.tempos.every(t => t.bpm === 60));
  assert.deepEqual(midi.keys, [[0, 0]], 'A から3つ上げて C メジャー');
  const key = (root, minor, shift = 0) => read(midiFile({ parts: [part(notes)], bars: [], key: { root, minor }, start: 0, end: 8, shift })).keys[0];
  assert.deepEqual([key(5, false), key(6, false), key(1, false), key(4, true), key(0, true), key(0, false, -1)],
    [[-1, 0], [6, 0], [-5, 0], [1, 1], [-3, 1], [5, 0]], '♯と♭は画面のコード名と同じ側');
});

test('範囲だけを書き出すと、範囲の頭が1小節目の頭になる', () => {
  const notes = [{ start: 3, end: 5, pitch: 50 }, { start: 3.96, end: 4.4, pitch: 52 }, { start: 5, end: 9, pitch: 54 }, { start: 7.97, end: 8.5, pitch: 56 }];
  const midi = read(midiFile({ parts: [part(notes), part([{ start: 2, end: 6, pitch: 60 }], { name: 'Chords', held: true })],
    bars: barsOf(steady(40)), start: 4, end: 8 }));
  // 前から鳴っている音と、次の区間の音は入れない。少し早い音は頭にそろえ、はみ出す音は範囲の終わりで止める
  sameNotes(midi.parts[0].notes, [{ start: 0, end: 0.4, pitch: 52 }, { start: 1, end: 4, pitch: 54 }]);
  sameNotes(midi.parts[1].notes, [{ start: 0, end: 2, pitch: 60 }]); // コードは、前から続いていれば頭から鳴らす
  assert.deepEqual(midi.sizes, [[0, 4]]);
  near(midi.parts[0].end, 4);
  // 小節の途中から
  const inside = read(midiFile({ parts: [part(notes)], bars: barsOf(steady(40)), start: 5, end: 8 }));
  assert.deepEqual(inside.sizes, [[0, 2], [2, 4]]);
  assert.equal(midiFile({ parts: [part(notes)], bars: barsOf(steady(40)), start: 12, end: 14 }), null, '音がない');
  // 小節を2倍に分けると、曲の終わりより後ろに小節ができることがある。その小節の区間は、終わりが頭より前になる
  for (const end of [5, 4.9]) assert.equal(midiFile({ parts: [part([{ start: 2, end: 6, pitch: 60 }], { held: true })], bars: barsOf(steady(40)), start: 5, end, duration: end }), null, '長さのない範囲');
});

test('曲の終わりの直前の拍も、最後の小節に数える', () => {
  const play = (beats, end, duration = end) => read(midiFile({ parts: [part([{ start: 0, end: 1, pitch: 60 }])], bars: barsOf(beats), start: 0, end, duration }));
  assert.deepEqual(play(steady(8), 3.55).sizes, [[0, 4]], '最後の拍の50ミリ秒あとで曲が終わる');
  near(play(steady(8), 3.55).parts[0].end, 3.55);
  assert.deepEqual(play(steady(9), 4.03).sizes, [[0, 4]], '小節の頭で曲が終わるときは、1拍だけの小節を足さない');
  const lone = [...steady(7), 10]; // 拍を検出できていない所のあとに、終わりの直前の拍が1つだけある
  assert.deepEqual(play(lone, 10.03).sizes, [[0, 4], [4, 3], [7, 1], [8, 4]], 'そのときも、1拍だけの小節を足さない');
  assert.deepEqual(play(steady(16), 3.55, 8).sizes, [[0, 4], [4, 3]], '曲の途中で終わる区間では、少し早い拍を次の区間のものとみなす');
});

test('曲の終わりの直前に始まる音も入れる', () => {
  const hits = [{ start: 1, pitch: 36 }, { start: 7.97, pitch: 38 }, { start: 8.01, pitch: 42 }], notes = [{ start: 7.95, end: 8.4, pitch: 50 }];
  const play = (start, end, duration) => {
    const file = midiFile({ parts: [part(hits, { name: 'Drums', drums: true }), part(notes), part(notes, { name: 'Chords', held: true })],
      bars: barsOf(steady(32)), start, end, duration });
    return file ? read(file).parts.map(p => p.notes) : [];
  };
  const whole = play(0, 8, 8);
  sameNotes(whole[0], [{ start: 1, end: 1.1, pitch: 36 }, { start: 7.97, end: 8, pitch: 38 }]);
  for (const track of whole.slice(1)) sameNotes(track, [{ start: 7.95, end: 8, pitch: 50 }]);
  sameNotes(play(4, 8, 8)[0], [{ start: 3.97, end: 4, pitch: 38 }]); // 曲の終わりまでの区間
  sameNotes(play(4, 8.01, 8.0104)[0], [{ start: 3.97, end: 4.0104, pitch: 38 }, { start: 4.01, end: 4.0104, pitch: 42 }]); // 保存した区間の終わりは、ミリ秒に丸めてある
  assert.deepEqual(play(4, 8, 8.04), [], '曲の終わりの直前の小節線で終わる区間では、次の区間の音とみなす');
  assert.equal(play(0, 8, 16).length, 1, '曲の途中で終わる区間では、次の区間の音とみなす');
});

test('拍のない所だけを書き出しても、範囲の終わりより後ろに何も書かない', () => {
  const play = (bars, start, end) => {
    const midi = read(midiFile({ parts: [part([{ start: start + 0.5, end: start + 1, pitch: 60 }])], bars, start, end, duration: 40 }));
    sameNotes(midi.parts[0].notes, [{ start: 0.5, end: 1, pitch: 60 }]);
    for (const at of midi.ends) near(at, end - start, 'どのトラックも範囲の終わりまで');
    assert.ok(midi.tempos.every(({ bpm }) => bpm > 100 && bpm < 140));
    return midi;
  };
  play(barsOf(steady(16, 0.5, 3.2)), 0, 2);  // 最初の拍より前
  const hole = barsOf([...steady(8), ...steady(8, 0.5, 30)]);
  play(hole, 2, 10);  // 途中から拍がない
  play(hole, 10, 15); // 拍を検出できていない所の中
});

test('ドラムは10番のチャンネルに、打った強さで入れ、キーを変えても楽器は変えない', () => {
  const hits = [{ start: 1, pitch: 36, velocity: 100 }, { start: 1, pitch: 42, velocity: 60 }, { start: 1.05, pitch: 38, velocity: 30 }, { start: 1.1, pitch: 38, velocity: 127 }];
  const midi = read(midiFile({ parts: [part(hits, { name: 'Drums', program: 0, drums: true }), part([{ start: 1, end: 2, pitch: 40 }], { name: 'Bass' })],
    bars: barsOf(steady(16)), start: 0, end: 8, rate: 0.5, shift: 2 }));
  sameNotes(midi.parts[0].notes, [{ start: 2, end: 2.1, pitch: 36 }, { start: 2, end: 2.1, pitch: 42 }, { start: 2.1, end: 2.2, pitch: 38 }, { start: 2.2, end: 2.3, pitch: 38 }]);
  assert.deepEqual(midi.parts[0].notes.map(n => n.velocity), [100, 60, 30, 127]);
  assert.ok(midi.parts[0].notes.every(n => n.channel === 9));
  assert.deepEqual(midi.parts[1].notes.map(n => [n.pitch, n.channel, n.velocity]), [[42, 1, 80]], 'ほかのパートはキーに合わせる');
});

test('同じ高さの音が重なるときは、弾き直した所で前の音を止める', () => {
  const notes = [{ start: 0, end: 2, pitch: 60 }, { start: 1, end: 3, pitch: 60 }, { start: 4, end: 4.5, pitch: 60 }, { start: 4, end: 5, pitch: 60 }, { start: 6, end: 6, pitch: 61 }];
  const midi = read(midiFile({ parts: [part(notes), part([])], bars: [], start: 0, end: 8 }));
  assert.equal(midi.parts.length, 1, '音のないトラックは作らない');
  sameNotes(midi.parts[0].notes, [{ start: 0, end: 1, pitch: 60 }, { start: 1, end: 3, pitch: 60 }, { start: 4, end: 5, pitch: 60 }, { start: 6, end: 6, pitch: 61 }], 0.0012);
});

test('コードの構成音', () => {
  // chords.py の QUALITIES（自動の推定で出るコード）と同じ
  const detected = { '': [0, 4, 7], m: [0, 3, 7], 7: [0, 4, 7, 10], maj7: [0, 4, 7, 11], m7: [0, 3, 7, 10], 'm7♭5': [0, 3, 6, 10], dim: [0, 3, 6], sus4: [0, 5, 7] };
  // 手で入力できるコード
  const typed = { sus2: [0, 2, 7], '7sus4': [0, 5, 7, 10], dim7: [0, 3, 6, 9], aug: [0, 4, 8], '+7': [0, 4, 8, 10], 'm(maj7)': [0, 3, 7, 11], '△7': [0, 4, 7, 11],
    6: [0, 4, 7, 9], m6: [0, 3, 7, 9], 69: [0, 4, 7, 9, 14], add9: [0, 4, 7, 14], 9: [0, 4, 7, 10, 14], maj9: [0, 4, 7, 11, 14], 13: [0, 4, 7, 10, 14, 21],
    '7(13)': [0, 4, 7, 10, 21], '7(♭9,♯11)': [0, 4, 7, 10, 13, 18], '7-5': [0, 4, 6, 10], '7+9': [0, 4, 7, 10, 15], '-7': [0, 3, 7, 10], ø: [0, 3, 6, 10],
    5: [0, 7], '7alt': [0, 4, 8, 10, 13], '♯5': [0, 4, 8], '7omit3': [0, 7, 10] };
  for (const [suffix, tones] of Object.entries({ ...detected, ...typed })) assert.deepEqual(chordTones(suffix), tones, suffix);
});

test('画面のコード1つを1つの和音にする', () => {
  const beats = steady(8), C = { root: 0, suffix: '', bass: null }, G = { root: 7, suffix: '', bass: 11 };
  const lines = chordLines(barsOf(beats).map((bar, i) => ({ ...bar, number: i + 1 })), beats, [C, C, G, G, G, G, null, null]);
  const at = (start, end, pitches) => pitches.map(pitch => ({ start, end, pitch }));
  assert.deepEqual(chordNotes(lines, beats), [...at(0, 1, [48, 52, 55]), ...at(1, 2, [47, 55, 59, 62]), ...at(2, 3, [47, 55, 59, 62])]);
  const held = chordLines([{ number: 1, beats: beats.slice(0, 4) }], beats.slice(0, 4), [C, C, C, C]);
  assert.deepEqual(chordNotes(held, beats.slice(0, 4)), at(0, 2, [48, 52, 55]), '最後のコードは、1拍ぶん先まで');
});
