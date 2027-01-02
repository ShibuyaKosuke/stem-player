/* 印刷と PDF の譜面に載せる行を決める計算。画面には触らない。tests/sheet.test.mjs でテストする。
   譜面は1行に4小節。歌詞は、歌い始める小節の下に置く（1文字ごとの時刻はないので、コードの下の文字までは合わせない）。 */
const STANZA = 4;       // 歌詞だけの譜面で、これより長く（秒）歌がなければ、行の間を空ける
const SECTION_LEAD = 1; // 歌詞だけの譜面で、区間の頭よりこれだけ（秒）早く歌い始めた行も、その区間の行とみなす

const BAR_CHARS = 12;   // 標準の大きさで、1小節の幅に入る歌詞の文字数（全角）

/** 歌詞のおよその長さ（全角1文字を1とする）。 */
const textLength = text => [...text].reduce((sum, c) => sum + (c.charCodeAt(0) < 0x250 ? 0.55 : 1), 0);

/** 歌詞の行を置く小節の番号（barsの中の位置）。小節の後ろ半分で歌い始め、歌の多くが次の小節に入る行（弱起）は、次の小節に置く。 */
function lyricBar({ start, end }, bars) {
  const i = Math.max(0, bars.findLastIndex(bar => bar.start <= start + 0.005)), next = bars[i + 1];
  if (!next) return i;
  const before = next.start - start;
  return before < (next.start - bars[i].start) / 2 && end - next.start > before ? i + 1 : i;
}

/** コードの行（chords.js の chordLines）に、歌詞と区間の名前を割り当てる。
    1行は { bars: 4つの小節か null, labels: [{ col, text }], words: [{ col, span, line, texts }] }。colは0〜3。
    wordsは、次の歌詞が始まる小節の手前まで（なければ行の終わりまで）を使う。それでは3段以上に折り返す長い歌詞なら、
    行の終わりまで使い、次の歌詞は下の段（line）に置く。 */
function scoreRows(lines, lyrics, sections) {
  const rows = lines.map(bars => ({ bars, labels: [], words: [] }));
  const places = lines.flatMap((bars, row) => bars.flatMap((bar, col) => bar ? [{ start: bar.start, row, col }] : []));
  const put = (list, col, make, add) => {
    const last = list.at(-1);
    if (last?.col === col) add(last);
    else list.push({ col, ...make });
  };
  for (const line of lyrics) {
    const { row, col } = places[lyricBar(line, places)];
    put(rows[row].words, col, { texts: [line.text] }, last => last.texts.push(line.text));
  }
  for (const { start, name } of sections) {
    const { row, col } = places[Math.max(0, places.findLastIndex(bar => bar.start <= start + 0.02))];
    put(rows[row].labels, col, { text: name }, last => { last.text += T`・${name}`; });
  }
  for (const { words } of rows) {
    let at = 0;
    words.forEach((word, i) => {
      const span = (words[i + 1]?.col ?? 4) - word.col;
      const crowded = i + 1 < words.length && word.texts.some(text => textLength(text) > span * BAR_CHARS * 2);
      Object.assign(word, { line: at, span: crowded ? 4 - word.col : span });
      if (crowded) at++;
    });
  }
  return rows;
}

/** 歌詞だけの行。{ text, label: この行から始まる区間の名前（なければ空）, gap: 前の行との間を空けるか }。 */
function lyricRows(lyrics, sections) {
  const rows = lyrics.map(({ text, start }, i) => ({ text, label: '', gap: i > 0 && start - lyrics[i - 1].end > STANZA }));
  for (const { start, end, name } of sections) {
    const i = lyrics.findIndex(line => line.start >= start - SECTION_LEAD);
    if (i < 0 || lyrics[i].start >= end - SECTION_LEAD) continue; // 歌のない区間
    rows[i].label += (rows[i].label ? T('・') : '') + name;
    rows[i].gap = i > 0;
  }
  return rows;
}

/** 載せるものを決める。無いものは載せられないので、選ばれていても、あるものだけにする。何もなければ空。 */
function sheetContent(show, hasChords, hasLyrics) {
  if (!hasChords || !hasLyrics) return hasChords ? 'chords' : hasLyrics ? 'lyrics' : '';
  return show;
}

/** 譜面の行。lines はコードの行、lyrics は歌詞の行（{ start, end, text }）、sections は保存した区間（{ start, end, name }）。 */
function sheetRows({ show, lines, lyrics, sections = [] }) {
  const sung = lyrics.filter(line => line.text.trim());
  const content = sheetContent(show, lines.length > 0, sung.length > 0);
  if (!content) return [];
  return content === 'lyrics' ? lyricRows(sung, sections) : scoreRows(lines, content === 'chords' ? [] : sung, sections);
}

/** 高さの並びを、1ページ目に first、2ページ目からは rest まで入るように分け、ページごとの [始まり, 終わり) を返す。 */
function splitPages(heights, first, rest) {
  const pages = [];
  let from = 0, used = 0;
  heights.forEach((height, i) => {
    if (i > from && used + height > (pages.length ? rest : first) + 0.01) { pages.push([from, i]); from = i; used = 0; }
    used += height;
  });
  return [...pages, [from, heights.length]];
}

if (typeof module !== 'undefined') module.exports = { lyricBar, sheetContent, sheetRows, splitPages };
