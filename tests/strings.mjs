// JavaScript のソースから、文字列とテンプレートを取り出す。翻訳の漏れを見つけるテスト（i18n.test.mjs）で使う。
// 正規表現とコメントを読み飛ばせればよいので、文法をすべては見ない。

/** 日本語の文字か、全角の記号（「」（）…など、英語の画面に残るとおかしいもの）があるか。 */
export const isJapanese = text => /[\u3000-\u30ff\u4e00-\u9fff\uff00-\uffef]/.test(text);

/** コードの中の文字列 [{ text, at, end, wrapped }]。テンプレートの ${} は {0}・{1}… にする（web/i18n.js の T と同じ）。
    wrapped は、T に渡しているか（T`…` か T('…')）。 */
export function strings(code) {
  const found = [];
  /** i から読み、stop（テンプレートの ${ } の終わりの「}」）が来たら、その位置を返す。 */
  const read = (i, nested) => {
    let depth = 0, before = ''; // before: 直前の、空白でない文字。/ が割り算か正規表現かを見分ける
    while (i < code.length) {
      const c = code[i], two = code.slice(i, i + 2);
      if (two === '//') { i = code.indexOf('\n', i); if (i < 0) return code.length; continue; }
      if (two === '/*') { i = code.indexOf('*/', i) + 2; continue; }
      if (c === "'" || c === '"') {
        let end = i + 1;
        while (code[end] !== c) end += code[end] === '\\' ? 2 : 1;
        found.push({ text: JSON.parse(`"${code.slice(i + 1, end).replace(/\\'/g, "'").replace(/(?<!\\)"/g, '\\"')}"`
          .replace(/\\u([0-9a-f]{4})/g, (_, hex) => `\\u${hex}`)), at: i, end: end + 1, wrapped: /(^|[^\w$.])T\($/.test(code.slice(0, i)) });
        i = end + 1; before = c; continue;
      }
      if (c === '`') {
        const at = i, item = { text: '', at, end: 0, wrapped: /(^|[^\w$.])T$/.test(code.slice(0, i)) };
        found.push(item);
        let count = 0;
        for (i++; code[i] !== '`';) {
          if (code.slice(i, i + 2) === '${') { item.text += `{${count++}}`; i = read(i + 2, true) + 1; continue; }
          if (code[i] === '\\') { item.text += { n: '\n' }[code[i + 1]] ?? code[i + 1]; i += 2; continue; }
          item.text += code[i++];
        }
        item.end = ++i; before = '`'; continue;
      }
      if (c === '/' && (before === '' || '(,=:[!&|?{};>'.includes(before))) { // 正規表現
        for (let set = false, k = i + 1; ; k++) {
          if (code[k] === '\\') k++;
          else if (code[k] === '[') set = true;
          else if (code[k] === ']') set = false;
          else if (code[k] === '/' && !set) { i = k + 1; break; }
        }
        before = '/'; continue;
      }
      if (c === '{') depth++;
      if (c === '}' && depth-- === 0 && nested) return i;
      if (!/\s/.test(c)) before = c;
      i++;
    }
    return i;
  };
  read(0, false);
  return found;
}
