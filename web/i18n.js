/* 画面の言葉（日本語・英語）。元の文は、コードと index.html に日本語で書く。英語は en.json にある。
   どちらの言葉で出すかは language.py が決め、/language.js の LANGUAGE（{ lang, screen, server }）で受け取る。
   英語がない文は、日本語のまま出す（tests/i18n.test.mjs が、漏れがないかを確かめる）。 */
const WORDS = typeof LANGUAGE === 'undefined' ? { lang: 'ja' } : LANGUAGE;
const ENGLISH = WORDS.lang === 'en';

/** {0}・{1}… に値を入れる。{0|song|songs} は、値が1なら前、ほかは後ろの言葉になる。 */
const fillWords = (text, values) => text.replace(/\{(\d+)(?:\|([^|}]*)\|([^}]*))?\}/g,
  (_, n, one, many) => one === undefined ? values[n] : Number(values[n]) === 1 ? one : many);

/** 画面に出す文。T`${n}曲を移しました。` か T('保存') の形で使う。
    同じ日本語を、場所によって違う英語にするときは、T('中止|状態') のように「|」のあとに場所を書く（日本語では出さない）。 */
function T(text, ...values) {
  const key = typeof text === 'string' ? text : text.reduce((all, part, i) => `${all}{${i - 1}}${part}`);
  return fillWords(WORDS.screen?.[key] ?? key.split('|')[0], values);
}

/** サーバー（Python）から届いた文。エラーは曲の情報にも保存され、ほかのパソコンや、あとで言葉を変えた画面でも読むので、
    いつも日本語で届く。出すときに、en.json の server の型（「{0}のファイル（{1}）を読めません。…」など）に合わせて英語にする。 */
function serverText(text) {
  if (!ENGLISH || !text) return text;
  if (text in WORDS.server) return WORDS.server[text];
  serverText.patterns ??= Object.keys(WORDS.server).filter(key => key.includes('{0}'))
    .sort((a, b) => b.length - a.length) // 長い（決まった文字の多い）型から試す
    .map(key => [new RegExp(`^${key.replace(/[.*+?^$()|[\]\\]/g, '\\$&').replace(/\{\d+\}/g, '([^]*)')}$`), WORDS.server[key]]);
  for (const [pattern, english] of serverText.patterns) {
    const found = text.match(pattern);
    if (found) return fillWords(english, found.slice(1).map(serverText)); // 中に入っている理由も英語にする
  }
  return text; // OS やライブラリが出した文など
}

/** index.html に書いてある言葉を、英語にする。data-words は、「|」のあとに書く場所。 */
function translatePage(root) {
  const english = (text, element) => {
    const words = text.trim().replace(/\s+/g, ' '), place = element.closest('[data-words]')?.dataset.words;
    const found = WORDS.screen[`${words}|${place}`] ?? WORDS.screen[words];
    return found === undefined ? text : text.replace(text.trim(), () => found);
  };
  const texts = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  while (texts.nextNode()) {
    const node = texts.currentNode, text = english(node.data, node.parentElement);
    if (text !== node.data) node.data = text;
  }
  for (const element of root.querySelectorAll('[title], [aria-label], [placeholder]')) {
    for (const name of ['title', 'aria-label', 'placeholder']) {
      if (element.hasAttribute(name)) element.setAttribute(name, english(element.getAttribute(name), element));
    }
  }
}

if (typeof document !== 'undefined') {
  if (ENGLISH) translatePage(document.body);
  document.documentElement.classList.add('ready'); // 英語にするまでは、画面を出さない（style.css）
}
if (typeof module !== 'undefined') module.exports = { T, serverText };
