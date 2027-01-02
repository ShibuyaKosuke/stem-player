// 画面の言葉（web/i18n.js と web/en.json）のテスト。訳し忘れがないかも、ここで確かめる。実行: node --test tests/*.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import { readdirSync, readFileSync } from 'node:fs';
import { loadModule } from './load.mjs';
import { isJapanese, strings } from './strings.mjs';

const web = new URL('../web/', import.meta.url);
const read = name => readFileSync(new URL(name, web), 'utf8');
const words = JSON.parse(read('en.json'));
const english = { lang: 'en', ...words };
const places = text => [...new Set(text.match(/\{\d+/g))].sort(); // {0|song|songs} も {0} とみなす

test('ソースの文字列を、コメントや正規表現と取り違えずに取り出す', () => {
  const code = `// 'コメント'
    const a = T('保存'), b = /['"\`]日本語/.test(x) / 2; /* "コメント" */
    say(T\`\${n}曲を\${on ? T('移す') : \`「\${name}」\`}\`, 'そのまま');`;
  assert.deepEqual(strings(code).map(s => [s.text, s.wrapped]).filter(([text]) => text),
    [['保存', true], ['{0}曲を{1}', true], ['移す', true], ['「{0}」', false], ['そのまま', false]]);
});

test('画面のスクリプトの日本語は、すべて T に渡していて、英語がある', () => {
  const used = new Set();
  for (const name of readdirSync(web).filter(name => name.endsWith('.js'))) {
    const code = read(name);
    for (const { text, at, wrapped } of strings(code)) {
      if (!isJapanese(text)) continue;
      const line = `${name}:${code.slice(0, at).split('\n').length}`;
      assert.ok(wrapped, `${line} の「${text}」を、T に渡していません`);
      assert.ok(text in words.screen, `${line} の「${text}」の英語が、en.json にありません`);
      used.add(text);
    }
  }
  // index.html の言葉。画面で実際に置き換わるかは test_ui.py で確かめる
  const html = read('index.html').replace(/<script.*?<\/script>|<!--.*?-->/gs, '');
  const found = [...html.matchAll(/>([^<]+)</g), ...html.matchAll(/ (?:title|aria-label|placeholder)="([^"]+)"/g)]
    .map(([, text]) => text.trim().replace(/\s+/g, ' ').replace(/&#xFE0E;/g, '\ufe0e')).filter(isJapanese);
  for (const text of found) {
    const keys = Object.keys(words.screen).filter(key => key === text || key.startsWith(`${text}|`));
    assert.ok(keys.length, `index.html の「${text}」の英語が、en.json にありません`);
    keys.forEach(key => used.add(key));
  }
  assert.deepEqual(Object.keys(words.screen).filter(key => !used.has(key)), [], '使っていない英語は消す');
});

test('英語に、日本語の文字や、値の入れ忘れがない', () => {
  for (const [part, list] of Object.entries(words)) {
    for (const [key, text] of Object.entries(list)) {
      assert.ok(!isJapanese(text) || ['言語 / Language', '日本語'].includes(key), `${part} の「${key}」: ${text}`);
      assert.deepEqual(places(text), places(key), `${part} の「${key}」の {0} などが合わない: ${text}`);
      assert.ok(!/[{}]/.test(text.replace(/\{\d+(\|[^|{}]*\|[^|{}]*)?\}/g, '')), `${part} の「${key}」の { } の書き方: ${text}`);
    }
  }
});

test('日本語では、元の文をそのまま出す', () => {
  const { T, serverText } = loadModule('i18n.js');
  assert.equal(T('保存'), '保存');
  assert.equal(T('中止|状態'), '中止', '「|」のあとは、場所を見分けるだけ');
  assert.equal(T`${3}曲を移しました。`, '3曲を移しました。');
  assert.equal(serverText('分割を中止しました。'), '分割を中止しました。');
});

test('英語では、値の場所と、単数・複数を合わせる', () => {
  const { T } = loadModule('i18n.js', english);
  assert.equal(T('中止'), 'Cancel');
  assert.equal(T('中止|状態'), 'Canceled');
  assert.equal(T`${1}曲を移しました。`, 'Moved 1 song.');
  assert.equal(T`${3}曲を移しました。`, 'Moved 3 songs.');
  assert.equal(T`${12}小節目の「${'Am7'}」${''}`, '“Am7” in bar 12', '並びが違ってもよい');
  assert.equal(T`「${'$& {0} さくら'}」`, '“$& {0} さくら”', '曲名などは、そのまま出す');
  assert.equal(T('英語のない文'), '英語のない文');
});

test('保存されている日本語のエラーも、中に入っている理由まで英語にする', () => {
  const { serverText } = loadModule('i18n.js', english);
  assert.equal(serverText('分割を中止しました。'), 'Splitting was canceled.');
  assert.equal(serverText('歌詞のファイル（lyrics_edits.json）を読めません。同期の途中なら、終わってからもう一度試してください'),
    'Can’t read the lyrics file (lyrics_edits.json). If it’s still syncing, try again when that finishes');
  assert.equal(serverText('分割に失敗しました: 終了コード -9'), 'Splitting failed: exit code -9');
  assert.equal(serverText('保存できませんでした（PDF を作れませんでした）'), 'Couldn’t save (the PDF couldn’t be made)');
  assert.equal(serverText('分割に失敗しました: RuntimeError: a\nb'), 'Splitting failed: RuntimeError: a\nb');
  assert.equal(serverText('[Errno 28] No space left on device'), '[Errno 28] No space left on device');
  assert.equal(serverText(''), '');
  assert.equal(serverText(null), null);
});

test('キーの表示と、譜面の区間の名前', () => {
  const { songKeyText } = loadModule('chords.js', english);
  assert.equal(songKeyText({ root: 9, minor: false }, 1), 'Key: A → B♭ major (estimated)');
  assert.equal(songKeyText({ root: 6, minor: true }, 0, true), 'Key: F♯ minor');
});
