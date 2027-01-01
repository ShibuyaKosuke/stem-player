/* ドラムとタブ譜とコードから MIDI ファイルを作る計算。画面には触らない。tests/midi.test.mjs でテストする。
   画面の小節と拍を、そのまま MIDI の小節と拍にする。演奏の速さの揺れは、テンポの変化として書く。
   こうすると、音の鳴る時刻（秒）は元の曲と同じまま、音楽ソフトの小節線にも合う。 */
const PPQ = 480;         // 1拍を分ける細かさ（ティック）
const MIDI_EARLY = 0.06; // 検出された拍より、実際の音が少し早く鳴り始めることがある。範囲の端では、これだけ早い音を次の範囲の音とみなす
const EVEN = 0.025;      // 小節の中の拍のずれがこれ以内なら、検出の刻み（20ms）による揺れとみなし、小節の中は同じテンポにする
const HOLE = 4;          // 拍の間隔がふつうの何倍より長ければ、拍を検出できていない所とみなし、ふつうの速さの拍で埋めるか
const LONGEST = 16;      // これより拍の多い小節は、小節の頭を検出できていないとみなす
const VELOCITY = 80;     // 音の強さ。タブ譜とコードには強さがないので、一定にする
const DRUM_CHANNEL = 9;  // ドラムに使うと決まっているチャンネル（10番）
const DRUM_LENGTH = 0.1; // ドラムの音の長さ（秒）。打った時刻だけに意味がある

/** コードの構成音を、ルートからの半音数で低い順に返す。suffix はコードの種類（「m7」「7(♭9)」など）。読み取れない部分は無視する。 */
function chordTones(suffix) {
  // 「-7」はマイナー7、「7-5」「7+9」は♭5・♯9のこと
  let rest = suffix.replace(/[(),]/g, ' ').replace(/^-(?!5)/, 'm').replace(/-(?=\d)/g, '♭').replace(/\+(?=5|9|11|13)/g, '♯');
  const has = pattern => { const found = pattern.test(rest); rest = rest.replace(pattern, ' '); return found; };
  const tones = new Set();
  for (const [name, tone] of Object.entries({ '♭9': 13, '♯9': 15, '♯11': 18, '♭13': 20, '♭6': 8,
    'add(?:2|9)': 14, 'add(?:4|11)': 17, 'add13': 21 })) if (has(new RegExp(name))) tones.add(tone);
  const noThird = has(/omit3|^5$/), noFifth = has(/omit5/), alt = has(/alt/);
  let third = has(/sus2/) ? 2 : has(/sus4?/) ? 5 : 4, fifth = has(/♭5/) ? 6 : has(/♯5/) ? 8 : 7, seventh = 10;
  if (alt) { fifth = 8; tones.add(10).add(13); }
  if (has(/ø7?/)) { third = 3; fifth = 6; tones.add(10); }
  if (has(/dim|°/)) { third = 3; fifth = 6; seventh = 9; }
  if (has(/aug|\+/)) fifth = 8;
  if (has(/△/)) tones.add(seventh = 11);
  if (has(/maj/)) seventh = 11;
  if (has(/m/)) third = 3;
  if (has(/6 *9/)) tones.add(9).add(14);
  if (has(/6/)) tones.add(9);
  const numbers = (rest.match(/13|11|9|7/g) ?? []).map(Number);
  if (numbers.length) tones.add(seventh);
  for (const n of numbers) if (n > 7) tones.add({ 9: 14, 11: 17, 13: 21 }[n]);
  if (numbers.length === 1 && numbers[0] > 9) tones.add(14); // 「13」には9度も入る。「7(13)」には入らない
  if (!noThird) tones.add(third);
  if (!noFifth) tones.add(fifth);
  return [...tones.add(0)].sort((a, b) => a - b);
}

/** コードの行（chords.js の chordLines）を、音符 { start, end, pitch } にする。画面のコード1つを1つの和音にする。
    ルートを C3〜B3 に置いた基本形。分数コードは、その下に低音を足す。beats は検出した拍の時刻（秒）。 */
function chordNotes(lines, beats) {
  return lines.flat().filter(Boolean).flatMap(bar => bar.parts.flatMap(({ chord, start, last }) => {
    if (!chord) return [];
    const end = beats[last + 1] ?? 2 * beats[last] - beats[last - 1], root = 48 + chord.root;
    const pitches = chordTones(chord.suffix).map(tone => root + tone);
    if (chord.bass != null) pitches.unshift(36 + chord.bass);
    return pitches.map(pitch => ({ start, end, pitch }));
  }));
}

/** 書き出す範囲の、小節とテンポの並び [{ tick, time, beat, size }]。time と beat（1拍の長さ）は書き出したあとの秒。
    size は小節の拍数で、小節の途中でテンポが変わるときの2つ目からは null。拍がわからない曲は 120 BPM とする。
    toEnd は、範囲が曲の終わりまでか。 */
function midiGrid(bars, start, end, rate, toEnd) {
  // 小節の頭をほとんど検出できなかった曲では、1小節がとても長くなる。そのままでは拍子にできないので、4拍ずつに分ける
  const split = size => size > LONGEST ? 4 : size;
  const beats = bars.flatMap(bar => bar.beats.map((t, i) => ({ t, head: i % split(bar.beats.length) === 0 })));
  const from = beats.findIndex(b => b.t > start - MIDI_EARLY);
  const gaps = beats.slice(1).map((b, i) => b.t - beats[i].t).sort((a, b) => a - b);
  if (from < 0 || !gaps.length) return [{ tick: 0, time: 0, beat: 0.5, size: null }];
  const gap = gaps[gaps.length >> 1]; // ふつうの拍の間隔
  const counts = new Map();
  for (const size of bars.map(bar => split(bar.beats.length))) counts.set(size, (counts.get(size) ?? 0) + 1);
  const usual = [...counts].reduce((a, b) => b[1] > a[1] ? b : a)[0]; // いちばん多い小節の拍数

  /** a から b までを、ふつうの速さに近い等間隔の拍で埋める。半端な小節は先に置く。 */
  const fill = (a, b) => {
    const count = Math.max(1, Math.round((b - a) / gap)), rest = count % usual;
    return Array.from({ length: count }, (_, i) => ({ t: a + (b - a) * i / count, head: i === 0 || (i - rest) % usual === 0 }));
  };
  // 範囲に入る拍と、そのあとの最初の拍（最後の拍の長さを決める）。範囲の終わりの直前の拍は、次の範囲の拍とみなす。
  // 曲の終わりには次の範囲がないので、最後の小節の拍に数える（そこから小節が始まるなら、曲が終わったとみなし、1拍だけの小節を足さない）
  const opens = i => beats[i].head || beats[i].t - beats[i - 1].t > gap * HOLE;
  let to = beats.findIndex((b, i) => i > from && b.t >= (toEnd && !opens(i) ? end : end - MIDI_EARLY));
  if (to < 0) { to = beats.length; beats.push({ t: beats.at(-1).t + gap }); }
  const points = [{ ...beats[from], head: true }];
  if (points[0].t - start < gap / 2) points[0].t = start; // 範囲の頭とほとんど同じなら、最初の拍を範囲の頭から始める
  else points.unshift(...fill(start, points[0].t));
  for (const beat of beats.slice(from + 1, to + 1)) {
    const hole = beat.t - points.at(-1).t > gap * HOLE;
    if (hole) points.push(...fill(points.at(-1).t + gap, beat.t));
    points.push(hole ? { ...beat, head: true } : beat);
  }

  const grid = [], at = t => (t - start) / rate;
  const heads = points.flatMap((p, i) => p.head && i < points.length - 1 ? [i] : []);
  let tick = 0;
  heads.forEach((first, k) => {
    const last = heads[k + 1] ?? points.length - 1, size = last - first;
    const step = (points[last].t - points[first].t) / size;
    const even = points.slice(first, last).every((p, i) => Math.abs(p.t - points[first].t - step * i) <= EVEN);
    for (let i = 0; i < (even ? 1 : size); i++) {
      const { t } = points[first + i];
      grid.push({ tick: tick + i * PPQ, time: at(t), beat: (even ? step : points[first + i + 1].t - t) / rate, size: i ? null : size });
    }
    tick += size * PPQ;
  });
  return grid.filter(g => g.time < (end - start) / rate); // 拍のない所で終わる範囲では、埋めた拍や次の拍が範囲の外まで続いている
}

/** 曲のキーの♯の数（♭は負）。♯と♭は、画面のコード名（chords.js）と同じ側で書く。 */
const keySharps = (key, shift) => [0, -5, 2, -3, 4, -1, 6, 1, -4, 3, -2, 5][(((key.root + (key.minor ? 3 : 0) + shift) % 12) + 12) % 12];

/** MIDI ファイルの中身（Uint8Array）を作る。
    parts は [{ name, program, notes: [{ start, end, pitch, velocity }], held, drums }]。
    held は、範囲の前から続く音も頭から鳴らすか（コード）。drums なら、pitch は楽器の番号（キーで変えない）で、end はなくてよい。
    start・end は書き出す範囲（元の曲の秒）、duration は曲の長さ（秒）、rate は速度、shift は上げ下げする半音数、key は元の曲のキー（わからなければ null）。
    範囲に長さがないか、音が1つもなければ null。 */
function midiFile({ parts, bars, key = null, start, end, duration = Infinity, rate = 1, shift = 0 }) {
  const toEnd = end > duration - 0.001; // 保存した区間の終わりは、ミリ秒に丸めてある
  if (toEnd) end = duration;
  if (end <= start) return null;
  const until = toEnd ? end : end - MIDI_EARLY; // これより前に始まる音を入れる
  const grid = midiGrid(bars, start, end, rate, toEnd), length = (end - start) / rate;
  const tickAt = time => {
    const { tick, time: from, beat } = grid.findLast(g => g.time <= time) ?? grid[0];
    return Math.round(tick + (time - from) / beat * PPQ);
  };
  const tracks = parts.map(({ name, program, notes: source, held, drums }, i) => {
    const channel = drums ? DRUM_CHANNEL : i, up = drums ? 0 : shift;
    const notes = drums ? source.map(n => ({ ...n, end: n.start + DRUM_LENGTH * rate })) : source;
    const ranges = notes.filter(n => n.start < until && (held ? n.end > start + MIDI_EARLY : n.start > start - MIDI_EARLY && n.end > start))
      .map(n => ({ pitch: n.pitch + up, velocity: n.velocity ?? VELOCITY, on: tickAt(Math.max(0, n.start - start) / rate), off: tickAt((Math.min(n.end, end) - start) / rate) }))
      .filter(n => n.pitch >= 0 && n.pitch <= 127).sort((a, b) => a.on - b.on || b.off - a.off);
    const events = [], sounding = new Map(); // 鳴っている音。高さごと
    for (const note of ranges) {
      const before = sounding.get(note.pitch);
      if (before?.on === note.on) continue; // 同じ高さの音が同時に鳴る（別の弦など）
      if (before) before.off = Math.min(before.off, note.on); // 鳴っている間に弾き直したら、前の音を止める
      note.off = Math.max(note.off, note.on + 1);
      sounding.set(note.pitch, note);
      events.push(note);
    }
    return events.length && [{ tick: 0, bytes: midiText(3, name) }, { tick: 0, bytes: [0xC0 | channel, program] },
      ...events.flatMap(({ pitch, velocity, on, off }) => [
        { tick: on, order: 2, bytes: [0x90 | channel, pitch, velocity] }, { tick: off, order: 1, bytes: [0x80 | channel, pitch, 0] }])];
  }).filter(Boolean);
  if (!tracks.length) return null;

  const conductor = key ? [{ tick: 0, bytes: [0xFF, 0x59, 2, keySharps(key, shift) & 0xFF, key.minor ? 1 : 0] }] : [];
  let size = null;
  for (const g of grid) {
    if (g.size && g.size !== size) conductor.push({ tick: g.tick, bytes: [0xFF, 0x58, 4, size = g.size, 2, 24, 8] });
    const tempo = Math.round(g.beat * 1e6);
    conductor.push({ tick: g.tick, bytes: [0xFF, 0x51, 3, tempo >> 16 & 0xFF, tempo >> 8 & 0xFF, tempo & 0xFF] });
  }
  const last = tickAt(length);
  const chunks = [conductor, ...tracks].map(events => midiChunk('MTrk', midiTrack(events, last)));
  return Uint8Array.from([...midiChunk('MThd', [0, 1, 0, chunks.length, PPQ >> 8, PPQ & 0xFF]), ...chunks.flat()]);
}

/** 文字の情報（3はトラックの名前）。音楽ソフトによって文字コードの扱いが違うので、英数字だけにする。 */
const midiText = (type, value) => [0xFF, type, value.length, ...[...value].map(c => c.charCodeAt(0))];

const midiChunk = (name, bytes) => [...[...name].map(c => c.charCodeAt(0)),
  ...[24, 16, 8, 0].map(shift => bytes.length >>> shift & 0xFF), ...bytes];

/** できごとを時刻の順（同じ時刻なら、音を止めるのが先）に並べ、前からの間隔を付けてつなぐ。last で終わる。 */
function midiTrack(events, last) {
  const out = [];
  let now = 0;
  for (const { tick, bytes } of [...events].sort((a, b) => a.tick - b.tick || (a.order ?? 0) - (b.order ?? 0))) {
    out.push(...midiNumber(tick - now), ...bytes);
    now = tick;
  }
  out.push(...midiNumber(Math.max(0, last - now)), 0xFF, 0x2F, 0);
  return out;
}

/** 可変長の数（7ビットずつ。続きがあるバイトは最上位のビットを立てる）。 */
function midiNumber(value) {
  const out = [value & 0x7F];
  while ((value >>= 7)) out.unshift(value & 0x7F | 0x80);
  return out;
}

if (typeof module !== 'undefined') module.exports = { chordTones, chordNotes, midiFile };
