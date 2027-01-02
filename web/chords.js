/* コード名の表記・移調と、小節への割り当て。画面には触らない。
   コードは { root, suffix, bass }（rootとbassはCを0とする音の番号）、コードなしはnull。 */
const SHARP_NAMES = ['C', 'C♯', 'D', 'D♯', 'E', 'F', 'F♯', 'G', 'G♯', 'A', 'A♯', 'B'];
const FLAT_NAMES = ['C', 'D♭', 'D', 'E♭', 'E', 'F', 'G♭', 'G', 'A♭', 'A', 'B♭', 'B'];
const FLAT_KEYS = [1, 3, 5, 8, 10]; // ♭で書くメジャーキー（D♭ E♭ F A♭ B♭）。マイナーは平行調で見る
const mod12 = n => ((n % 12) + 12) % 12;

/** 表示名。keyは曲のキー（{ root, minor }、不明ならnull）、shiftは移調する半音数。 */
function chordName(chord, key, shift = 0) {
  if (!chord) return 'N.C.';
  const major = key ? mod12(key.root + (key.minor ? 3 : 0) + shift) : 0;
  const names = FLAT_KEYS.includes(major) ? FLAT_NAMES : SHARP_NAMES;
  const at = mod12(chord.root + shift);
  // C♯・F♯・G♯のディミニッシュは、♭のキーでも半音上へ進む経過音として使われることが多い
  const root = /^(dim|m7♭5)/.test(chord.suffix) && [1, 6, 8].includes(at) ? SHARP_NAMES[at] : names[at];
  return root + chord.suffix + (chord.bass == null ? '' : '/' + bassName(root, mod12(chord.bass + shift), names));
}

/** キーの名前。「A メジャー」「F♯ マイナー」。♯と♭は、そのキーのコード名と同じ書き方にする。 */
function songKeyName(key, shift = 0) {
  const root = mod12(key.root + shift), major = mod12(root + (key.minor ? 3 : 0));
  return (FLAT_KEYS.includes(major) ? FLAT_NAMES : SHARP_NAMES)[root] + (key.minor ? T(' マイナー') : T(' メジャー'));
}

/** 画面に出す曲のキー。移調していれば元のキーも書く（「キー: A → B♭ メジャー」）。editedは手で直したキーか。わからなければ空。 */
function songKeyText(key, shift = 0, edited = false) {
  if (!key) return '';
  const from = shift ? `${songKeyName(key).split(' ')[0]} → ` : '';
  return T`キー: ${from}${songKeyName(key, shift)}${edited ? '' : T('（推定）')}`;
}

/** 分数コードの低音の名前。D7の3度ならG♭でなくF♯のように、ルートから数えた度数に合う文字で書く。 */
function bassName(root, bass, names) {
  const letters = 'CDEFGAB', pitch = [0, 2, 4, 5, 7, 9, 11];
  const from = letters.indexOf(root[0]);
  const rootPitch = pitch[from] + (root[1] === '♯' ? 1 : root[1] === '♭' ? -1 : 0);
  const steps = [0, 1, 1, 2, 2, 3, 4, 4, 5, 5, 6, 6][mod12(bass - rootPitch)];
  const letter = (from + steps) % 7, mark = mod12(bass - pitch[letter] + 1) - 1;
  return mark >= -1 && mark <= 1 ? letters[letter] + ['♭', '', '♯'][mark + 1] : names[bass];
}

/** 入力されたコード名を読み取る。shiftは表示中の移調で、その分を戻して返す。読み取れなければundefined。 */
function parseChord(text, shift = 0) {
  const input = text.normalize('NFKC').replace(/\s/g, '').replace(/#/g, '♯');
  if (/^(n\.?c\.?)$/i.test(input)) return null;
  const match = input.match(/^([A-G])([♯♭b]?)(.*?)(?:\/([A-G])([♯♭b]?))?$/);
  if (!match) return undefined;
  const note = (letter, mark) => mod12({ C: 0, D: 2, E: 4, F: 5, G: 7, A: 9, B: 11 }[letter] + (mark === '♯' ? 1 : mark ? -1 : 0) - shift);
  const suffix = match[3].replace(/b/g, '♭').replace(/M(?!aj)|Maj/g, 'maj').replace(/^min/, 'm');
  if (suffix.length > 16 || !/^(?:maj|min|dim|aug|sus|add|omit|alt|m|[0-9♭♯+\-ø°△(),])*$/.test(suffix)) return undefined;
  const root = note(match[1], match[2]), bass = match[4] ? note(match[4], match[5]) : null;
  return { root, suffix, bass: bass === root ? null : bass };
}

const sameChord = (a, b) => a === b || (!!a && !!b && a.root === b.root && a.suffix === b.suffix && a.bass === b.bass);

/** 小節を4つずつの行に分け、拍ごとのコードを割り当てる。1小節目が行の頭に来る。
    行は4つの { number, start, parts } で、小節のない所はnull。partsは同じコードが続く拍の範囲（first〜last）。 */
function chordLines(bars, beats, chords) {
  if (!bars.length || !chords.length) return [];
  const lines = new Map();
  bars.forEach((bar, i) => {
    const end = bars[i + 1]?.beats[0] ?? Infinity, parts = [];
    beats.forEach((t, k) => {
      if (t < bar.beats[0] - 0.005 || t >= end - 0.005 || k >= chords.length) return;
      const last = parts.at(-1);
      if (last && sameChord(last.chord, chords[k])) last.last = k;
      else parts.push({ chord: chords[k], first: k, last: k, start: t });
    });
    if (!parts.length) return;
    const line = Math.floor((bar.number - 1) / 4);
    if (!lines.has(line)) lines.set(line, [null, null, null, null]);
    lines.get(line)[bar.number - 1 - line * 4] = { number: bar.number, start: bar.beats[0], parts };
  });
  return [...lines.keys()].sort((a, b) => a - b).map(k => lines.get(k));
}

if (typeof module !== 'undefined') module.exports = { chordName, songKeyName, songKeyText, parseChord, sameChord, chordLines };
