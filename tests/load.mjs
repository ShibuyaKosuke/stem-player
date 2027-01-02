// 画面のスクリプト（web/*.js）を、テストから読み込む。ブラウザ用のファイルなので import はできない。
// vm でファイル名を付けて実行するので、カバー率（--experimental-test-coverage）がそのファイルの行として数えられる。
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import vm from 'node:vm';

/** web/<name> を関数の中で実行する関数を返す。params はその関数の引数、footer は最後に足すコード（return など）。
    先頭を同じ行に置くので、行番号はファイルのとおり。 */
export function load(name, { params = [], footer = '', prefix = '', suffix = '' } = {}) {
  const url = new URL(`../web/${name}`, import.meta.url);
  const code = readFileSync(url, 'utf8');
  return vm.runInThisContext(`(function (${params.join(', ')}) {${prefix}${code}\n${footer}${suffix}\n})`,
    { filename: fileURLToPath(url) });
}

/** module.exports で公開しているスクリプト（chords.js・tabedit.js）を読み込む。
    画面では先に読み込む i18n.js の T も渡す。words は LANGUAGE（language.py が作るもの。なければ日本語）。 */
export function loadModule(name, words = { lang: 'ja' }) {
  const run = (name, T) => {
    const module = { exports: {} };
    load(name, { params: ['module', 'LANGUAGE', ...(T ? ['T'] : [])] })(module, words, T);
    return module.exports;
  };
  return name === 'i18n.js' ? run(name) : run(name, run('i18n.js').T);
}
