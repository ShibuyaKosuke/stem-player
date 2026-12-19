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

/** module.exports で公開しているスクリプト（chords.js・tabedit.js）を読み込む。 */
export function loadModule(name) {
  const module = { exports: {} };
  load(name, { params: ['module'] })(module);
  return module.exports;
}
