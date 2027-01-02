/* 貼り付けた歌詞に、行ごとの時刻を付ける計算（画面に依存しない部分）。tests/lyricfit.test.mjs でテストする。
   書き起こし（聞き間違いや抜けがあるが、時刻がわかる）と、文字の並びで照らし合わせる。
   行は { start, end, text }（秒）。時刻を推定した行には guess: true を付ける。 */

const MAX_FIT = 4e7; // 照らし合わせる表の大きさの上限（どちらも6000文字ほど）

/** 比べるための文字。全角・半角、大文字・小文字、カタカナ・ひらがなの違いをなくし、記号と空白を除く。 */
const lyricChars = text => [...text.normalize('NFKC').toLowerCase()
  .replace(/[\u30a1-\u30f6]/g, c => String.fromCharCode(c.charCodeAt(0) - 0x60)).replace(/[^\p{L}\p{N}]/gu, '')];

/** 貼り付けた文字を行に分ける。空行と、［サビ］のような見出しだけの行は除く。 */
const pastedLines = text => text.split(/\r\n|\r|\n/).map(l => l.trim())
  .filter(l => l && !/^(\[[^\]]*\]|［[^］]*］|【[^】]*】)$/.test(l));

/** 時刻付きの歌詞（LRC）を読む。時刻がなければ null。 */
function parseLrc(text, duration) {
  const entries = [];
  let offset = 0, timed = false;
  for (const raw of text.split(/\r\n|\r|\n/)) {
    const line = raw.trim(), shift = line.match(/^\[offset:\s*([+-]?\d+)\s*\]$/i);
    if (shift) { offset = Number(shift[1]) / 1000; continue; }
    const tags = line.match(/^(?:\[\d+:\d+(?:[.:]\d+)?\]\s*)+/)?.[0];
    const words = line.slice(tags?.length ?? 0).replace(/<\d+:\d+(?:[.:]\d+)?>/g, '').trim();
    if (tags) {
      timed = true;
      for (const [, m, s, f] of tags.matchAll(/\[(\d+):(\d+)(?:[.:](\d+))?\]/g)) {
        entries.push({ start: Math.max(0, m * 60 + +s + (f ? +`0.${f}` : 0) - offset), text: words });
      }
    } else if (words && !/^\[[^\]]*\]$/.test(words) && entries.length) entries.at(-1).text += ` ${words}`; // 時刻のない行は、前の行の続き
  }
  if (!timed) return null;
  entries.sort((a, b) => a.start - b.start);
  return entries.map((e, i) => ({ start: round(e.start), end: round(Math.min(duration, entries[i + 1]?.start ?? e.start + 5)), text: e.text.trim() }))
    .filter(e => e.text && e.start < duration); // 文字のない行は、前の行の終わりを示すだけ
}

const round = t => Math.round(t * 100) / 100;

/** 2つの文字の列を照らし合わせ、a の各文字に対応する b の文字の番号（なければ -1）を返す。 */
function alignChars(a, b) {
  const n = a.length, m = b.length, width = m + 1, from = new Uint8Array((n + 1) * width); // 1: 斜め、2: aだけ進む、3: bだけ進む
  let above = new Int32Array(width).map((_, j) => -j), row = new Int32Array(width);
  from.fill(3, 1, width);
  for (let i = 1; i <= n; i++) {
    row[0] = -i;
    from[i * width] = 2;
    for (let j = 1; j <= m; j++) {
      const both = above[j - 1] + (a[i - 1] === b[j - 1] ? 3 : -1), onlyA = above[j] - 1, onlyB = row[j - 1] - 1;
      const best = Math.max(both, onlyA, onlyB);
      row[j] = best;
      from[i * width + j] = best === both ? 1 : best === onlyA ? 2 : 3;
    }
    [above, row] = [row, above];
  }
  const match = new Int32Array(n).fill(-1);
  for (let i = n, j = m; i > 0 || j > 0;) {
    const step = from[i * width + j];
    if (step === 1) { i--; j--; if (a[i] === b[j]) match[i] = j; } else if (step === 2) i--; else j--;
  }
  return match;
}

/** 1行の文字の対応から、その行の始まりと終わりを決める。合う文字が少なければ null。 */
function lineTimes(match, heard) {
  const found = match.map((j, k) => ({ k, at: heard[j] })).filter(f => f.at);
  if (!found.length || found.length < match.length * 0.35 || (found.length === 1 && match.length > 2)) return null;
  // 離れた行の1文字だけにたまたま合ったものに、引っ張られないようにする
  const counts = new Map();
  for (const { at } of found) counts.set(at.line, (counts.get(at.line) ?? 0) + 1);
  const solid = found.filter(({ at }) => counts.get(at.line) >= Math.max(1, Math.max(...counts.values()) * 0.3));
  const first = solid[0], last = solid.at(-1), after = match.length - 1 - last.k;
  // 行の頭どうしなら、書き起こしの行の始まりに合わせる。途中からなら、文字の数だけさかのぼる
  const start = first.k <= 2 && first.at.index <= 2 ? first.at.line.start
    : Math.max(first.at.line.start, first.at.time - first.k * first.at.step);
  return { start, end: Math.max(start + 0.3, Math.min(last.at.line.end, last.at.time + (after + 1) * last.at.step)) };
}

/** 貼り付けた歌詞 text の各行に、書き起こし heardLines から時刻を付ける。
    返すのは { lines, matched }。matched は、書き起こしと合った行（LRC なら全部の行）の数。 */
function fitLyrics(text, heardLines, duration) {
  const timed = parseLrc(text, duration);
  if (timed) return { lines: timed, matched: timed.length };
  const lines = pastedLines(text).map(t => ({ text: t, chars: lyricChars(t) }));
  const heard = heardLines.flatMap(line => {
    const chars = lyricChars(line.text), step = (line.end - line.start) / Math.max(1, chars.length);
    return chars.map((char, index) => ({ char, line, index, step, time: line.start + index * step }));
  });
  const all = lines.flatMap(l => l.chars);
  if (all.length * heard.length > MAX_FIT) throw new Error(T('歌詞が長すぎます'));
  const match = alignChars(all, heard.map(h => h.char));
  let at = 0, matched = 0, previous = 0;
  for (const line of lines) {
    const times = lineTimes([...match.slice(at, at + line.chars.length)], heard);
    at += line.chars.length;
    if (!times) continue;
    matched++;
    line.start = previous = Math.max(previous, times.start);
    line.end = Math.max(line.start, times.end);
  }
  if (!matched) return { lines: [], matched };
  // 合わなかった行は、前後の行のすきまに、文字の数に応じて並べる
  for (let i = 0; i < lines.length; i++) {
    if (lines[i].start != null) continue;
    let j = i;
    while (j < lines.length && lines[j].start == null) j++;
    const run = lines.slice(i, j), before = lines[i - 1], next = lines[j]?.start ?? duration;
    const size = l => Math.max(1, l.chars.length), total = run.reduce((sum, l) => sum + size(l), 0);
    let from = before?.end ?? 0;
    if (before && next - from < 0.3 * run.length) // すきまがなければ、前の行の時間を分け合う
      from = before.start + (next - before.start) * size(before) / (size(before) + total);
    const pace = Math.max(0, Math.min(0.3, (next - from) / total));
    if (!before) from = Math.max(0, next - pace * total); // 曲の頭なら、次の行のすぐ前に置く
    for (const line of run) {
      line.start = from;
      line.end = from += pace * size(line);
      line.guess = true;
    }
    i = j - 1;
  }
  return { matched, lines: lines.map((l, i) => {
    const start = round(Math.min(l.start, duration)), limit = lines[i + 1]?.start ?? duration;
    return { start, end: Math.max(start, round(Math.min(l.end, limit))), text: l.text, ...(l.guess && { guess: true }) };
  }) };
}

if (typeof module !== 'undefined') module.exports = { lyricChars, pastedLines, parseLrc, fitLyrics };
