const $ = id => document.getElementById(id);
const WINDOWS = navigator.userAgent.includes('Windows'); // 画面の言葉をOSに合わせる（Finder / エクスプローラーなど）
const STEMS = {
  vocals: [T('ボーカル'), '#ef7d95'], drums: [T('ドラム'), '#f2b84b'], bass: [T('ベース'), '#6fb7e9'],
  guitar: [T('ギター'), '#8fce7a'], piano: [T('ピアノ'), '#b79cf0'], other: [T('その他'), '#a9b3bd'],
};
const MODELS = { htdemucs: T('4パート'), htdemucs_ft: T('4パート高音質'), htdemucs_6s: T('6パート'), stem_fission_small: T('4パート最高音質') };
const BEST = 'stem_fission_small'; // 使えるパソコンでだけ選べる（separator.best_unavailable）

/** 分割しているほかのパソコンの名前。 */
const workerName = song => serverText(song.worker_name) || T('別のパソコン');

async function api(path, options = {}, base = '/api/songs') {
  const res = await fetch(base + path, { ...options, headers: { 'X-Stem-Player': '1' } });
  const data = await res.json();
  if (!res.ok) throw Object.assign(new Error(serverText(data.error) || T('通信に失敗しました')), { revision: data.revision });
  return data;
}
/** 手直しを書き換えるか捨てる操作を送る。revision は、画面に出ている内容を表す値。そのあとほかのパソコンで変わっていたら、
   question で確かめてから、もう一度送る。やめたら false を返す。 */
async function sendOver(path, body, revision, question) {
  const send = revision => api(path, { method: 'POST', body: JSON.stringify({ ...body, revision }) });
  try { await send(revision); } catch (e) {
    if (!e.revision) throw e;
    if (!confirm(question)) return false;
    await send(e.revision);
  }
  return true;
}
/** 手直しの全体を保存する。やめたら、直した内容を残したまま、エラーとして知らせる。 */
async function saveEdits(path, editing, body) {
  if (await sendOver(path, body, editing.revision,
    T('直している間に、ほかのパソコンで変更されました。ほかのパソコンでの変更を消して、今の内容で保存しますか？'))) return;
  editing.stale = true; // 直すのをやめたら、届いた内容を読み直す
  throw new Error(T('保存していません。直すのをやめると、ほかのパソコンでの変更を表示します'));
}
/** 手直しを捨てる操作（書き起こし直しなど）を送る。画面に出ていない手直しが届いていたら、確かめる。 */
const discardEdits = (path, revision, body = {}) => sendOver(path, body, revision,
  T('ほかのパソコンで直した内容が届いています。続けると、その手直しは消えます。よろしいですか？'));
const post = (id, action) => api(`/${id}/${action}`, { method: 'POST' });
// 中身を書き換えると、WebKitでは押している途中のボタンのclickが消える。変化したときだけ更新する
const setText = (id, text) => { if ($(id).textContent !== text) $(id).textContent = text; };
const clock = s => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, '0')}`;
const clockTenth = s => `${Math.floor(s / 60)}:${(s % 60).toFixed(1).padStart(4, '0')}`;

/* ---------- 再生 ----------
   音を作るのは engine.js（音声スレッド）。ここでは指示を送り、報告された位置を表示に使う。 */
// Demucsの出力と同じ44.1kHzに固定し、リサンプリングを避ける
const ctx = new AudioContext({ sampleRate: 44100 });
const master = ctx.createGain();
master.connect(ctx.destination);
const engineReady = ctx.audioWorklet.addModule('engine.js').then(() => {
  const node = new AudioWorkletNode(ctx, 'stem-engine', { numberOfInputs: 0, outputChannelCount: [2] });
  node.port.onmessage = ({ data }) => {
    if (data.ticket !== player.ticket || !player.playing) return; // 操作前の古い報告
    player.position = data.at;
    player.count = data.count;
    if (data.ended) player.playing = false;
  };
  node.connect(master);
  return node;
});

const MAX_KEY = 6; // 半音。これ以上ずらすと音質の劣化が目立つ
const player = {
  node: null, ticket: 0, tracks: [], duration: 0, position: 0, playing: false, rate: 1, key: 0,
  loop: null, // { start, end, on } 秒
  countIn: false, count: 0, // カウントインを使うか / 今カウント中の拍（0: カウント中でない）
  loopCount: false, // リピートの区間の頭に入る前に、くり返しのたびに数えるか
  metronome: false, // クリックを鳴らすか。曲を切り替えても引き継ぐ
  send(type, data = {}, transfer = []) {
    this.node?.postMessage({ type, ticket: ++this.ticket, ...data }, transfer);
  },
  async toggle() {
    if (!this.tracks.length) return;
    if (this.playing) { this.playing = false; this.count = 0; this.send('pause'); return; }
    const tracks = this.tracks;
    await ctx.resume();
    if (this.playing || tracks !== this.tracks) return;
    if (this.position >= this.duration - 0.05) this.position = this.loop?.on ? this.loop.start : 0;
    this.playing = true;
    this.start();
  },
  start() {
    const looping = this.loopCount && this.atLoopStart(this.position) ? this.loopPlan() : null;
    const plan = looping ?? (this.countIn ? planCountIn(this.position) : null);
    if (plan) this.position = plan.start;
    this.count = plan ? 1 : 0;
    this.send('play', { at: this.position, clicks: plan?.clicks, looping: !!looping });
  },
  atLoopStart(t) { return !!this.loop?.on && Math.abs(t - this.loop.start) < 0.05; },
  /** リピートの区間の頭に入る前の、数え方と入る位置（planCountIn と同じ形）。 */
  loopPlan() {
    const clicks = loopClicks(bars.list, this.loop.start);
    return clicks && { start: this.loop.start, clicks };
  },
  /** 戻る操作。再生中に曲やリピートの区間の頭まで戻ったら、頭から再生するときと同じように数えてから入る。 */
  back(seconds) { this.seek(seconds, (this.countIn && seconds <= 0) || (this.loopCount && this.atLoopStart(Math.max(0, seconds)))); },
  seek(seconds, countingIn = false) {
    this.position = Math.max(0, Math.min(this.duration, seconds));
    if (this.playing && (this.count || countingIn)) this.start(); // カウント中に移動したら、移動先に合わせて数え直す
    else this.send('seek', { at: this.position });
  },
  setRate(rate) { this.rate = rate; this.send('rate', { rate }); mixerChanged(); },
  /** クリックを鳴らす拍を送る。切っているときや拍がわからないときは止める。 */
  sendMetronome() {
    const beats = this.metronome ? bars.list.flatMap(b => b.beats.map((at, i) => ({ at, number: i + 1 }))) : [];
    this.send('metronome', { beats: beats.length ? beats : null });
  },
  setClickVolume(volume) { this.send('click-volume', { volume }); },
  setKey(key) {
    this.key = Math.max(-MAX_KEY, Math.min(MAX_KEY, key));
    this.send('pitch', { semitones: this.key });
    mixerChanged();
  },
  setLoop(loop) {
    this.loop = loop;
    this.sendLoop();
    if (loop?.on && (this.position < loop.start || this.position >= loop.end)) this.seek(loop.start, this.loopCount);
  },
  sendLoop() {
    const { loop } = this;
    this.send('loop', { loop: loop?.on ? { start: loop.start, end: loop.end, clicks: this.loopCount ? this.loopPlan()?.clicks : null } : null });
  },
  setLoopCount(on) { this.loopCount = on; this.sendLoop(); },
  unload() {
    if (!this.tracks.length) return;
    saveMixer(); // 動かした直後に曲を切り替えても残す
    mixer.song = null;
    setText('mixer-error', '');
    this.playing = false;
    this.count = 0;
    this.send('load', { stems: [], onsets: new Uint8Array(0), length: 0 }); // メモリを解放する
    this.tracks = []; this.position = this.duration = 0; this.loop = null;
  },
  mix() {
    const solo = this.tracks.some(t => t.solo);
    const gains = this.tracks.map(t => {
      const silent = t.mute || (solo && !t.solo);
      t.lane.classList.toggle('silent', silent);
      return silent ? 0 : t.volume;
    });
    this.send('gains', { gains, pans: this.tracks.map(t => t.pan) });
    mixerChanged();
  },
};

/* ---------- 曲ごとのミキサーの保存 ----------
   速度・キーと、パートの音量・パン・ミュートを曲ごとに覚える。ソロは一時的に聴くためのものなので、保存しない。 */
// song: 保存先の曲（読み込み中はnull）。{ id, saved: 最後に読み込んだか保存した状態, sent: 最後に送った状態, error: 読めないか、保存できない理由 }
const mixer = { song: null, timer: 0, queue: Promise.resolve() };

const mixerState = () => JSON.stringify({ rate: player.rate, key: player.key,
  tracks: Object.fromEntries(player.tracks.map(({ stem, volume, pan, mute }) => [stem, { volume, pan, mute }])) });

/** つまみを動かしている間は、止まるまで待ってから保存する。 */
function mixerChanged() {
  if (!mixer.song) return;
  clearTimeout(mixer.timer);
  mixer.timer = setTimeout(saveMixer, 300);
}

function saveMixer() {
  clearTimeout(mixer.timer);
  const { song } = mixer, state = song && mixerState();
  if (!song || state === (song.sent ?? song.saved)) return;
  song.sent = state;
  mixer.queue = mixer.queue.then(async () => {
    // 最後の状態から変えたところだけを、サーバーが保存する。あとから届いた、ほかのパソコンの設定を消さない
    const body = JSON.stringify({ ...JSON.parse(state), base: JSON.parse(song.saved) });
    try {
      await api(`/${song.id}/mixer`, { method: 'POST', body, keepalive: true });
      song.saved = state;
      showMixerError(song, '');
    } catch (e) {
      song.sent = null; // 次の更新で再試行する
      showMixerError(song, e.message);
    }
  });
}

function showMixerError(song, error) {
  song.error = error;
  if (mixer.song !== song) return;
  $('mixer-error').title = error;
  setText('mixer-error', !error ? '' : mixerState() === song.saved
    ? T('保存した音量や速度を読めないので、初期値で開いています。同期の途中なら、終わると自動で読み込みます。')
    : T('音量や速度の変更を、まだ保存できていません。自動で試し直しています。'));
}

/** 設定を読めないか保存できない間、くり返し試す。何も変えていなければ読み込み、変えていれば保存する。 */
async function syncMixer() {
  const { song } = mixer;
  if (!song?.error) return;
  if (mixerState() !== song.saved) return saveMixer();
  try {
    const { mixer: saved, error } = await api(`/${song.id}/mixer`);
    if (mixer.song !== song || error || mixerState() !== song.saved) return;
    if (saved) restoreMixer(saved);
    song.saved = song.sent = mixerState();
    showMixerError(song, '');
  } catch { /* 次の更新で再試行する */ }
}

/** 保存した速度・キーと、パートの音量・パン・ミュートにする。savedがnullなら速度とキーを初期値にする。 */
function restoreMixer(saved) {
  for (const track of player.tracks) if (saved?.tracks[track.stem]) track.restore(saved.tracks[track.stem]);
  player.setRate(saved?.rate ?? 1); // 前の曲の速度とキーは引き継がない
  player.setKey(saved?.key ?? 0);
  showTempo();
  showKey();
  player.mix();
}

/** 打音などのアタックがある場所を256サンプルごとに印す。速度変更のつなぎ目を避けるのに使う。 */
function findOnsets(stems, length) {
  const frames = Math.ceil(length / 256), energy = new Float64Array(frames), onsets = new Uint8Array(frames);
  for (const { l, r } of stems) {
    let previous = 0;
    for (let i = 0; i < length; i++) {
      const v = l[i] + r[i], d = v - previous; // 差分をとって高い音（アタック）を強調する
      energy[i >> 8] += d * d;
      previous = v;
    }
  }
  for (let i = 4; i < frames; i++) {
    const before = (energy[i - 1] + energy[i - 2] + energy[i - 3] + energy[i - 4]) / 4;
    if (energy[i] > 256 * 90000 && energy[i] > before * 4) onsets[i] = 1;
  }
  return onsets;
}

/* ---------- 小節 ---------- */
const bars = { songId: null, data: null, list: [], bpm: 0 };

/** 検出結果と手動補正から小節の一覧を作る。各小節は { number, beats: [秒] }。 */
function buildBars({ beats, downbeats }, first, scale) {
  if (beats.length < 2 || !downbeats.length) return { list: [], bpm: 0 };
  const nearest = t => beats.reduce((best, b, i) => Math.abs(b - t) < Math.abs(beats[best] - t) ? i : best, 0);
  const downs = regularDowns([...new Set(downbeats.map(nearest))]);
  const origin = first == null ? downs[0] : nearest(first);
  // 指定された拍が小節頭でなければ、全体の小節頭を同じ拍数だけずらす
  const shift = origin - (downs.findLast(i => i <= origin) ?? downs[0]);
  const starts = downs.map(i => i + shift).filter(i => i >= 0 && i < beats.length);
  let groups = starts.map((s, i) => beats.slice(s, starts[i + 1] ?? beats.length));
  let start = starts.indexOf(origin);

  if (scale === 2) { // 拍の間を補って、1小節を2小節に分ける
    groups = groups.flatMap((g, i) => {
      const last = g.at(-1), next = groups[i + 1]?.[0] ?? last + (g.length > 1 ? last - g.at(-2) : beats.at(-1) - beats.at(-2));
      const fine = g.flatMap((t, k) => [t, (t + (g[k + 1] ?? next)) / 2]);
      return [fine.slice(0, g.length), fine.slice(g.length)];
    });
    start *= 2;
  } else if (scale === 0.5) { // 1小節目を起点に2小節ずつまとめ、拍を1つおきにする
    const merged = [];
    for (let i = start % 2 ? -1 : 0; i < groups.length; i += 2) {
      merged.push([...(groups[i] ?? []), ...(groups[i + 1] ?? [])].filter((_, k) => k % 2 === 0));
    }
    start = Math.ceil(start / 2);
    groups = merged;
  }
  // 検出時刻は20ms刻みなので、外れ値を除いた平均からテンポを出す
  const gaps = beats.slice(1).map((b, i) => b - beats[i]).sort((a, b) => a - b);
  const middle = gaps.slice(Math.floor(gaps.length * 0.1), Math.ceil(gaps.length * 0.9));
  return {
    list: groups.map((g, i) => ({ number: i - start + 1, beats: g })),
    bpm: 60 * scale * middle.length / middle.reduce((a, b) => a + b, 0),
  };
}

const currentSong = () => songs.find(s => s.id === selected);
const barAt = t => bars.list.findLast(b => b.beats[0] <= t + 0.005);

/** 位置t以降で、最初に音が鳴る位置。 */
function firstSound(t) {
  const channels = player.tracks.flatMap(({ peaks }) => [peaks.l, peaks.r]), perFrame = 256 / ctx.sampleRate;
  for (let i = Math.floor(t / perFrame); i * perFrame < player.duration; i++) {
    if (channels.some(c => c[i] > 0.03)) return Math.max(t, i * perFrame);
  }
  return t;
}

/** 位置tから再生するときの、先に鳴らすクリックと曲の開始位置を決める。
   数えるのは曲の入りだけ。1小節目の頭より後ろから再生するときや、拍がわからないときはnull。
   クリックが曲に重ならないよう、曲は必ず拍の頭から、最後のクリックの1拍あとに始める（拍の途中なら、その拍の頭へ戻す）。
   数えるのは4つ。 */
function planCountIn(t) {
  const EARLY = 0.06; // 検出された拍より、実際の音が少し早く鳴り始めることがある
  const beats = bars.list.flatMap(b => b.beats);
  if (beats.length < 2 || t > bars.list.find(b => b.number >= 1).beats[0] + EARLY) return null;
  // 曲の冒頭の無音は飛ばして考える
  const from = (t < beats[0] ? Math.min(firstSound(t), beats[0]) : t) + EARLY;
  const k = Math.max(0, beats.findLastIndex(b => b <= from));
  // 検出時刻は20ms刻みなので、近くの8拍を平均してテンポを出す
  const a = Math.max(0, Math.min(k, beats.length - 9)), z = Math.min(beats.length - 1, a + 8);
  const gap = (beats[z] - beats[a]) / (z - a);
  // 最初の拍より前や、拍が検出されていない部分では、同じテンポの拍が続いているとみなす
  const near = k + 1 < beats.length && beats[k + 1] - beats[k] < gap * 1.5;
  const extra = beats[k] <= from && near ? 0 : Math.floor((from - beats[k]) / gap);
  const entry = beats[k] + extra * gap;
  return {
    start: entry > t ? Math.max(t, entry - EARLY) : Math.max(0, entry),
    clicks: [1, 2, 3, 4].map(number => ({ at: entry - (5 - number) * gap, number })),
  };
}

function rebuildBars() {
  const song = currentSong();
  Object.assign(bars, bars.data && song ? buildBars(bars.data, song.first_beat, song.bar_scale) : { list: [], bpm: 0 });
  if (song) {
    $('scale').value = song.bar_scale;
    $('reset-bars').hidden = song.first_beat == null && song.bar_scale === 1;
  }
  showTempo();
  setText('bar-total', T`/ ${bars.list.at(-1)?.number ?? 0} 小節`);
  showBars();
  player.sendMetronome();
  if (player.loop?.on) player.sendLoop(); // 数える拍を、新しい小節に合わせる
  showLoop();
  if (sections.list) showSections(); // 区間の小節番号を表示し直す
  rebuildChords();
  drawAll();
}

function showTempo() {
  setText('bpm', T`約${Math.round(bars.bpm * player.rate)} BPM`);
  setText('speed-value', `${Math.round(player.rate * 100)}%`);
  $('speed').value = Math.round(player.rate * 100);
}

function showKey() {
  const { key } = player;
  setText('key-value', key > 0 ? `+${key}` : key < 0 ? `−${-key}` : '0');
  $('key-down').disabled = key <= -MAX_KEY;
  $('key-up').disabled = key >= MAX_KEY;
  showSongKey();
}
/** 曲のキー。推定したキー（直していれば、直したキー）が、今の移調でどのキーになるかを出す。わからない曲では出さない。 */
function showSongKey() {
  const text = songKeyText(chords.data?.key, player.key, chords.data?.key_edited);
  $('song-key').hidden = !text;
  setText('song-key', text);
}
function changeKey(key) { player.setKey(key); showKey(); syncTab(); }

function showBars() {
  const song = currentSong(), ready = bars.list.length > 0;
  $('bars-ready').hidden = !ready;
  $('analyze').hidden = song?.beats !== 'error';
  $('count-in').disabled = $('loop-count').disabled = !ready;
  $('metronome').disabled = !ready;
  $('metronome').title = ready ? T('クリック（K）。拍に合わせてクリックを鳴らします。小節の1拍目は高い音です')
    : T('クリック（K）。拍を検出できた曲で使えます');
  setText('bars-note', ready ? '' : song?.beats === 'error' ? T('小節を解析できませんでした。')
    : bars.data ? T('拍を検出できない曲のため、小節は表示できません。') : T('小節を解析しています…'));
}

/** 解析が終わっていれば結果を読み込む。再生は止めない。 */
async function syncBars() {
  const song = currentSong();
  if (!song || !player.tracks.length) return;
  if (bars.songId !== song.id) { bars.songId = song.id; bars.data = null; rebuildBars(); }
  if (song.beats === 'done' && !bars.data) {
    try {
      const data = await api(`/${song.id}/beats`);
      if (bars.songId === song.id && !bars.data) { bars.data = data; rebuildBars(); }
    } catch { /* 次回の更新で再試行する */ }
  } else showBars();
}

async function adjustBars(first, scale) {
  const song = currentSong();
  try {
    await api(`/${song.id}/adjust?scale=${scale}${first == null ? '' : `&first=${first}`}`, { method: 'POST' });
    await refresh();
  } catch (e) { alert(e.message); }
  rebuildBars();
}

function moveBar(direction) {
  const now = player.position;
  if (!bars.list.length) return player.seek(now + direction * 5);
  if (direction > 0) {
    const next = bars.list.find(b => b.beats[0] > now + 0.01);
    if (next) player.seek(next.beats[0]);
  } else { // 小節の途中ならその頭へ、頭の直後なら前の小節へ
    player.back(bars.list.findLast(b => b.beats[0] < now - 0.4)?.beats[0] ?? 0);
  }
}

/* ---------- コード ----------
   コードは拍ごとに並ぶ。表記と、小節への割り当ては chords.js。 */
const chords = { songId: null, data: null, lines: [], shown: null, current: null, editing: null };

async function loadChords(song) {
  const data = await api(`/${song.id}/chords`);
  if (chords.songId === song.id) { chords.data = data; rebuildChords(); }
}

/** 解析の状態を表示し、終わっていれば結果を読み込む。 */
async function syncChords() {
  const song = currentSong();
  if (!song || !player.tracks.length) return;
  if (chords.songId !== song.id) { chords.songId = song.id; chords.data = null; $('chord-dialog').close(); $('key-dialog').close(); rebuildChords(); }
  if (song.chords !== 'done' && chords.data) { chords.data = null; rebuildChords(); }
  const ready = chords.lines.length > 0;
  $('chords').hidden = song.beats !== 'done' || (!!chords.data && !ready);
  $('chord-lines').hidden = $('chord-edit').hidden = !ready;
  $('chords-retry').hidden = song.chords !== 'error';
  setText('chords-note', ready ? '' : song.chords === 'error' ? T('コードを解析できませんでした。') : T('コードを解析しています…'));
  if (song.chords === 'done' && !chords.data) {
    try { await loadChords(song); syncChords(); } catch { /* 次回の更新で再試行する */ }
  }
}

/** 小節やコードが変わったときに、4小節ずつの行を作り直す。 */
function rebuildChords() {
  chords.lines = chords.data && bars.data ? chordLines(bars.list, bars.data.beats, chords.data.chords) : [];
  chords.shown = chords.current = null;
  showPrintButton();
  showSongKey();
}

/** 今の行と次の行を表示し、今のコードを目立たせる。 */
function showChords() {
  const { lines } = chords;
  if (!lines.length) { if (chords.shown) { chords.shown = null; $('chord-lines').replaceChildren(); } return; }
  const now = player.position + 0.005;
  const at = Math.max(0, lines.findLastIndex(line => line.some(bar => bar && bar.start <= now)));
  const key = `${at}:${player.key}`;
  if (key !== chords.shown) {
    chords.shown = key;
    chords.current = null;
    $('chord-lines').replaceChildren(...[lines[at], lines[at + 1]].flatMap(line => (line ?? Array(4).fill(null)).map(makeChordBar)));
  }
  const parts = [...$('chord-lines').querySelectorAll('button')];
  const current = parts.findLast(b => +b.dataset.start <= now) ?? null;
  if (current === chords.current) return;
  chords.current = current;
  for (const b of parts) b.setAttribute('aria-current', b === current);
}

function makeChordBar(bar) {
  const cell = document.createElement('div');
  cell.className = 'chord-bar';
  if (!bar) return cell;
  const number = document.createElement('small');
  number.textContent = bar.number;
  cell.append(number, ...bar.parts.map(part => {
    const b = document.createElement('button');
    b.textContent = b.title = chordName(part.chord, chords.data.key, player.key);
    b.style.flexGrow = part.last - part.first + 1;
    b.dataset.start = part.start;
    b.classList.toggle('edited', chords.data.edited.some(i => i >= part.first && i <= part.last));
    b.onclick = () => player.seek(part.start);
    return b;
  }));
  return cell;
}

function openChordEdit() {
  const now = player.position + 0.005, list = chords.lines.flat().filter(Boolean);
  const bar = list.findLast(b => b.start <= now) ?? list[0];
  const part = bar.parts.findLast(p => p.start <= now) ?? bar.parts[0];
  const beat = Math.max(part.first, Math.min(part.last, bars.data.beats.findLastIndex(t => t <= now)));
  const all = chords.data.chords, same = i => sameChord(all[i], part.chord);
  let first = part.first, last = part.last;
  while (first > 0 && same(first - 1)) first--;
  while (last + 1 < all.length && same(last + 1)) last++;
  chords.editing = {
    songId: chords.songId, key: player.key,
    ranges: { part: [part.first, part.last], all: [first, last], rest: [beat, bar.parts.at(-1).last], beat: [beat, beat] },
  };
  const name = chordName(part.chord, chords.data.key, player.key);
  $('chord-where').textContent = T`${bar.number}小節目の「${name}」${player.key ? T('（表示中のキーで入力）') : ''}`;
  $('chord-name').value = name;
  $('chord-range').value = 'part';
  $('chord-error').textContent = '';
  $('chord-dialog').showModal();
  $('chord-name').select();
}

/** 曲のキーを直す。選ぶのは、移調する前の元のキー。 */
function openKeyEdit() {
  const { key, key_edited: edited } = chords.data;
  $('song-key-select').value = `${key.root}:${key.minor ? 1 : 0}`;
  $('song-key-reset').disabled = !edited;
  $('song-key-error').textContent = '';
  $('key-dialog').showModal();
}

async function saveKey(mode) {
  const { songId } = chords, [root, minor] = $('song-key-select').value.split(':');
  try {
    await api(`/${songId}/key?${new URLSearchParams(mode === 'set' ? { mode, root, minor } : { mode })}`, { method: 'POST' });
    $('key-dialog').close();
    if (currentSong()?.id === songId) await loadChords(currentSong());
  } catch (e) { $('song-key-error').textContent = e.message; }
}

async function saveChord(mode) {
  const { songId, key, ranges } = chords.editing, [from, to] = ranges[$('chord-range').value];
  const query = new URLSearchParams({ mode, from, to });
  if (mode === 'set') {
    const chord = parseChord($('chord-name').value, key);
    if (chord === undefined) { $('chord-error').textContent = T('コード名を読み取れません。例: Am7、B♭maj7、C/E、N.C.'); return; }
    if (chord) {
      query.set('root', chord.root); query.set('suffix', chord.suffix);
      if (chord.bass != null) query.set('bass', chord.bass);
    } else query.set('mode', 'none');
  }
  try {
    await api(`/${songId}/chords?${query}`, { method: 'POST' });
    $('chord-dialog').close();
    if (currentSong()?.id === songId) await loadChords(currentSong());
  } catch (e) { $('chord-error').textContent = e.message; }
}

/* ---------- 歌詞 ---------- */
/** 書き起こし・採譜を中止できる状態か。ほかのパソコンで行っているものは止められない。 */
const canCancel = (song, state) => ['queued', 'processing'].includes(state) && !song.elsewhere;

const lyrics = { songId: null, data: null, error: '', shown: null, hidden: false, draft: null }; // hiddenは曲を切り替えても引き継ぐ。draftは直している途中の行

/** 再生位置の行（歌い始めた最後の行）の番号。まだ1行目より前なら-1。 */
const lyricIndex = t => lyrics.data ? lyrics.data.lines.findLastIndex(l => l.start <= t + 0.1) : -1;

/** 書き起こしの状態を表示し、終わっていれば結果を読み込む。 */
async function syncLyrics() {
  const song = currentSong();
  if (!song || !player.tracks.length) return;
  if (lyrics.songId !== song.id) { lyrics.songId = song.id; lyrics.data = null; lyrics.error = ''; lyrics.shown = null; lyrics.draft = null; $('paste-dialog').close(); $('lyrics-dialog').close(); }
  if (song.lyrics !== 'done') lyrics.data = null;
  const state = song.lyrics;
  $('transcribe').hidden = state != null || !song.stems.includes('vocals');
  $('lyrics').hidden = state == null || lyrics.hidden;
  $('lyrics-toggle').hidden = state == null;
  setText('lyrics-toggle', lyrics.hidden ? T('歌詞を表示') : T('歌詞を隠す'));
  $('lyrics-all').hidden = !lyrics.data;
  $('lyrics-stop').hidden = !canCancel(song, state);
  showPrintButton();
  $('lyrics-retry').hidden = state !== 'error';
  setText('lyrics-note', {
    queued: T('歌詞の書き起こしを待っています…'),
    processing: song.lyrics_progress ? T`歌詞を書き起こしています… ${song.lyrics_progress}%`
      : T('歌詞を書き起こす準備をしています。初回はモデル（約1.6GB）をダウンロードするため時間がかかります。'),
    error: T`歌詞を書き起こせませんでした${song.lyrics_error ? T`（${serverText(song.lyrics_error)}）` : ''}`,
    done: !lyrics.data ? lyrics.error : song.lyrics_error ? T`書き起こし直せなかったので、前の歌詞です（${serverText(song.lyrics_error)}）`
      : !lyrics.data.lines.length ? T('歌詞を聞き取れませんでした。') : '',
  }[state] ?? '');
  if (state === 'done' && !lyrics.data) {
    try {
      const data = await api(`/${song.id}/lyrics`);
      if (lyrics.songId === song.id && !lyrics.data) { lyrics.data = data; lyrics.error = ''; lyrics.shown = null; syncLyrics(); }
    } catch (e) { if (lyrics.songId === song.id) lyrics.error = e.message; } // 次回の更新で再試行する
  }
}

function showLyrics() {
  if (!lyrics.data) { setText('lyric-now', ''); setText('lyric-next', ''); return; }
  const { lines } = lyrics.data, i = lyricIndex(player.position);
  const key = `${i}:${player.position > lines[i]?.end + 1}`;
  if (key === lyrics.shown) return;
  lyrics.shown = key;
  const now = lines[i], next = lines[i + 1];
  setText('lyric-now', now?.text ?? '');
  setText('lyric-next', next?.text ?? '');
  $('lyric-now').classList.toggle('past', !!now && player.position > now.end + 1); // 間奏中は薄くする
  $('lyrics-list').querySelectorAll('button').forEach((b, k) => b.setAttribute('aria-current', k === i));
}

/* 歌詞を直す。全体を下書き（lyrics.draft）にコピーして直し、保存で丸ごと送る。 */

function editLyrics(focus = null) {
  lyrics.draft = lyrics.data.lines.map(l => ({ ...l }));
  lyrics.editing = { songId: lyrics.songId, revision: lyrics.data.revision };
  setText('lyrics-error', '');
  setText('lyrics-fit', '');
  $('lyrics-revert').hidden = !lyrics.data.edited;
  $('lyrics-dialog').classList.add('is-editing');
  if (!$('lyrics-dialog').open) $('lyrics-dialog').showModal();
  renderLyricsEditor(focus ?? Math.max(0, lyricIndex(player.position)));
}

function renderLyricsEditor(focus = null) {
  const now = lyrics.draft.findLastIndex(l => l.start <= player.position + 0.1);
  $('lyrics-editor').replaceChildren(...lyrics.draft.map((line, k) => {
    const li = document.createElement('li');
    li.setAttribute('aria-current', k === now);
    li.innerHTML = `<button class="time" title="${T('この行の頭から再生')}"></button>
      <button class="set" title="${T`この行の始まりを、再生位置（${clockTenth(player.position)}）に合わせる`}" aria-label="${T('始まりを再生位置に合わせる')}">⏱</button>
      <input type="text" aria-label="${T`${k + 1}行目の歌詞`}" spellcheck="false">
      <button class="remove" title="${T('この行を消す')}" aria-label="${T`${k + 1}行目を消す`}">×</button>`;
    const [time, set, input, remove] = li.children;
    time.textContent = (line.guess ? T('約') : '') + clockTenth(line.start);
    time.classList.toggle('guess', !!line.guess);
    if (line.guess) time.title = T('前後の行から推定した時刻です。クリックするとその位置から聞けます');
    time.onclick = () => player.seek(line.start);
    input.value = line.text;
    input.oninput = () => { line.text = input.value; };
    input.onkeydown = e => { // Enterで次の行へ
      if (e.key !== 'Enter' || e.isComposing) return;
      e.preventDefault();
      $('lyrics-editor').querySelectorAll('input')[k + 1]?.focus();
    };
    set.onclick = () => {
      line.start = Math.round(player.position * 100) / 100;
      delete line.guess;
      if (line.end < line.start + 0.5) line.end = line.start + 2;
      sortDraft(line);
    };
    remove.onclick = () => { lyrics.draft.splice(k, 1); renderLyricsEditor(Math.min(k, lyrics.draft.length - 1)); };
    return li;
  }));
  if (focus != null && focus >= 0) {
    const input = $('lyrics-editor').querySelectorAll('input')[focus];
    input?.focus();
    input?.scrollIntoView({ block: 'center' });
  }
}

/** 歌詞を貼り付ける画面を開く。結果は下書きに入れ、保存するまで元の歌詞は変えない。 */
function openPaste() {
  if (!lyrics.draft) editLyrics();
  $('paste-text').value = '';
  setText('paste-error', '');
  $('paste-dialog').showModal();
  $('paste-text').focus();
}

function applyPaste() {
  if (!lyrics.draft) return;
  let result;
  try { result = fitLyrics($('paste-text').value, lyrics.draft, player.duration); } catch (e) { setText('paste-error', e.message); return; }
  const { lines, matched } = result, guessed = lines.filter(l => l.guess).length;
  if (!lines.length) {
    setText('paste-error', $('paste-text').value.trim() ? T('今の歌詞と合う行が見つかりません。この曲の歌詞か確かめてください。') : T('歌詞を貼り付けてください。'));
    return;
  }
  lyrics.draft = lines;
  $('paste-dialog').close();
  renderLyricsEditor(0);
  setText('lyrics-fit', guessed ? T`${lines.length}行のうち${matched}行の時刻を合わせました。「約」の付いた${guessed}行は推定なので、聞いて確かめてください。`
    : T`${lines.length}行の時刻を合わせました。`);
}

/** 始まりを変えた行を、時刻の順に並べ直して表示し直す。 */
function sortDraft(line) {
  lyrics.draft.sort((a, b) => a.start - b.start);
  renderLyricsEditor(lyrics.draft.indexOf(line));
}

function addLyricLine() {
  const start = Math.round(player.position * 100) / 100;
  const next = lyrics.draft.find(l => l.start > start);
  const line = { start, end: next ? Math.max(start + 0.5, next.start) : start + 3, text: '' };
  lyrics.draft.push(line);
  sortDraft(line);
}

function stopEditingLyrics() {
  lyrics.draft = lyrics.editing = null;
  $('lyrics-dialog').classList.remove('is-editing');
}

async function saveLyrics() {
  const { songId } = lyrics.editing;
  try {
    await saveEdits(`/${songId}/lyrics`, lyrics.editing, { lines: lyrics.draft });
  } catch (e) { setText('lyrics-error', e.message); return; }
  stopEditingLyrics();
  await reloadLyrics(songId);
}

async function revertLyrics() {
  if (!confirm(T('手で直したところをすべて取り消して、書き起こした結果に戻しますか？'))) return;
  const { songId, revision } = lyrics.editing;
  try { await discardEdits(`/${songId}/reset-lyrics`, revision); } catch (e) { setText('lyrics-error', e.message); return; }
  stopEditingLyrics();
  await reloadLyrics(songId);
}

async function reloadLyrics(songId) {
  try {
    const data = await api(`/${songId}/lyrics`);
    if (lyrics.songId !== songId) return;
    lyrics.data = data;
    lyrics.shown = null;
    if ($('lyrics-dialog').open) openLyrics();
    syncLyrics();
  } catch (e) { alert(e.message); }
}

/** 直している途中なら、捨ててよいか確かめる。 */
function leaveLyricsEditor() {
  if (!lyrics.draft) return true;
  const changed = JSON.stringify(lyrics.draft) !== JSON.stringify(lyrics.data.lines);
  if (changed && !confirm(T('直した歌詞を保存せずに閉じますか？'))) return false;
  const { songId, stale } = lyrics.editing;
  stopEditingLyrics();
  if (stale) reloadLyrics(songId);
  return true;
}

function openLyrics() {
  $('lyrics-list').replaceChildren(...lyrics.data.lines.map(line => {
    const li = document.createElement('li'), button = document.createElement('button');
    const time = document.createElement('small'), text = document.createElement('span');
    time.textContent = clock(line.start);
    text.textContent = line.text;
    button.append(time, text);
    button.onclick = () => player.seek(line.start);
    li.append(button);
    return li;
  }));
  lyrics.shown = null;
  setText('lyrics-hint', `${lyrics.data.edited ? T('手で直した歌詞です。') : T('Whisperによる自動の書き起こしです。')}${T('行をクリックするとその位置へ移動します。')}`);
  if (!$('lyrics-dialog').open) $('lyrics-dialog').showModal();
  showLyrics();
  $('lyrics-list').querySelector('[aria-current=true]')?.scrollIntoView({ block: 'center' });
}

async function transcribe() {
  if (lyrics.data?.edited && !confirm(T('書き起こし直すと、手で直した歌詞は消えます。よろしいですか？'))) return;
  lyrics.hidden = false; // 進み具合が見えるようにする
  try {
    if (!await discardEdits(`/${selected}/transcribe`, lyrics.data?.revision)) lyrics.data = null; // 届いた手直しを読み込む
  } catch (e) { alert(e.message); }
  await refresh();
}

/* ---------- タブ譜 ----------
   tab.py が採譜した音符を、2小節ずつのタブ譜に描く。再生位置を追いかけ、鳴っている音を目立たせる。 */
// open: 欄を出すか（nullなら、採譜を始めた楽器があれば出す）。openとinstrumentは曲を切り替えても引き継ぐ
// errorは、読めない理由（同期の途中など）
const tab = { songId: null, instrument: 'guitar', open: null, loaded: {}, error: '', data: null, page: null };
// 楽器ごとの、曲の情報のキー・APIの名前・表示名
const TAB_KINDS = {
  guitar: { field: 'tab', path: 'tab', label: T('ギター'), frets: 22 },
  bass: { field: 'bass_tab', path: 'bass-tab', label: T('ベース'), frets: 20 },
};
const NOTE_NAMES = ['C', 'C♯', 'D', 'E♭', 'E', 'F', 'F♯', 'G', 'A♭', 'A', 'B♭', 'B'];
let tunings = null; // 楽器ごとの選べるチューニング { guitar: [{ id, name, tuning }] }、max_capo

/** チューニングとカポの選択肢を、今の楽器・タブ譜に合わせる。 */
async function showTuning(instrument, data) {
  $('tab-tuning-row').hidden = !data;
  if (!data) return;
  if (!tunings) {
    try { tunings = await api('/tunings', {}, '/api'); } catch { return; }
  }
  const list = tunings.tunings[instrument], select = $('tab-tuning'), capo = $('tab-capo');
  if (select.dataset.instrument !== instrument) {
    select.dataset.instrument = instrument;
    select.replaceChildren(...list.map(t => Object.assign(document.createElement('option'), {
      value: t.id, textContent: T`${serverText(t.name)}（${t.tuning.map(n => NOTE_NAMES[n % 12]).join(' ')}）` })));
  }
  if (!capo.options.length) {
    capo.replaceChildren(...Array.from({ length: tunings.max_capo + 1 }, (_, n) =>
      Object.assign(document.createElement('option'), { value: n, textContent: n ? T`カポ ${n}` : T('カポなし') })));
  }
  select.value = data.tuning_name ?? 'standard';
  capo.value = data.capo ?? 0;
}

/** チューニングかカポを変え、弦とフレットを割り当て直す。 */
async function retuneTab() {
  const song = currentSong(), instrument = tab.instrument, data = tab.loaded[instrument];
  if (!song || !data) return;
  const body = { instrument, tuning: $('tab-tuning').value, capo: Number($('tab-capo').value) };
  if (data.edited && !confirm(T('チューニングやカポを変えると、弦とフレットを割り当て直すので、手で直したタブ譜は消えます。よろしいですか？'))) {
    showTuning(instrument, data);
    return;
  }
  try {
    await discardEdits(`/${song.id}/tab-tuning`, data.revision, body); // やめたときも、届いた手直しを読み込む
  } catch (e) { alert(e.message); showTuning(instrument, data); return; }
  delete tab.loaded[instrument];
  syncTab();
}

/** チューニングとカポの説明（レギュラー・カポなしなら空）。 */
function tuningNote(data) {
  const name = tunings?.tunings[tab.instrument]?.find(t => t.id === data.tuning_name)?.name ?? '';
  const parts = [data.tuning_name && data.tuning_name !== 'standard' ? serverText(name) : '', data.capo ? T`カポ${data.capo}` : ''].filter(Boolean);
  return parts.length ? T`（${parts.join(T('・'))}）` : '';
}

/** 採譜の状態を表示し、終わっていれば結果を読み込む。 */
async function syncTab() {
  const song = currentSong();
  if (!song || !player.tracks.length) return;
  if (tab.editing && tab.editing.songId !== song.id) stopTabEdit();
  if (tab.songId !== song.id) { tab.songId = song.id; tab.loaded = {}; tab.error = ''; tab.page = null; $('tab-notes').replaceChildren(); }
  const available = Object.keys(TAB_KINDS).filter(i => song.stems.includes(i));
  $('tab-toggle').hidden = !available.length;
  if (!available.length) { $('tab').hidden = true; tab.data = null; return; }
  const instrument = available.includes(tab.instrument) ? tab.instrument : available[0];
  const { field, path, label } = TAB_KINDS[instrument];
  const state = song[field] ?? null;
  // 直している途中に、ほかのパソコンで採譜し直されたときなどは、編集をやめる
  if (tab.editing && (tab.editing.instrument !== instrument || state !== 'done')) {
    stopTabEdit();
    alert(T('タブ譜が採譜し直されたため、直している途中の内容を保存できませんでした。'));
  }
  // 採譜し直している楽器は、表示していなくても古い結果を捨てる（戻ったときに読み込み直す）
  for (const [i, { field: f }] of Object.entries(TAB_KINDS)) if (song[f] !== 'done') delete tab.loaded[i];
  const data = tab.loaded[instrument] ?? null;
  if (tab.data !== data) { tab.data = data; tab.page = null; }
  const open = tab.open ?? available.some(i => song[TAB_KINDS[i].field] != null);
  $('tab').hidden = !open;
  setText('tab-toggle', open ? T('タブ譜を隠す') : T('タブ譜を表示'));
  for (const i of Object.keys(TAB_KINDS)) {
    $(`tab-${i}`).hidden = !available.includes(i) || available.length < 2;
    $(`tab-${i}`).setAttribute('aria-pressed', i === instrument);
  }
  $('tab-staff').hidden = !data?.notes.length && !tab.editing;
  $('tab-start').hidden = state != null;
  $('tab-stop').hidden = !canCancel(song, state);
  $('tab-stop').onclick = () => act(song.id, `cancel?job=${field}`);
  $('tab-retry').hidden = state !== 'error';
  $('tab-redo').hidden = !data;
  $('tab-edit').hidden = !data;
  showTuning(instrument, data);
  const error = serverText(song[`${field}_error`]);
  setText('tab-note', {
    null: T`${label}のタブ譜はまだありません。`,
    queued: T`${label}のタブ譜の採譜を待っています…`,
    processing: T`${label}の音を聞き取っています… ${song[`${field}_progress`] ?? 0}%`,
    error: T`${label}のタブ譜を作れませんでした${error ? T`（${error}）` : ''}`,
    done: !data ? tab.error : error ? T`採譜し直せなかったので、前のタブ譜です（${error}）` : !data.notes.length ? (data.edited ? T`${label}の音をすべて消しました。` : T`${label}の音を聞き取れませんでした。`)
      : `${data.edited ? T('手で直したタブ譜です。') : T('自動の採譜です。間違いもあります。')}${tuningNote(data)}${player.key ? T('（キーを変えても、元のキーのままです）') : ''}`,
  }[state] ?? '');
  if (state === 'done' && !data) {
    try {
      const loaded = await api(`/${song.id}/${path}`);
      if (tab.songId === song.id && !tab.loaded[instrument]) { tab.loaded[instrument] = loaded; tab.error = ''; syncTab(); }
    } catch (e) { if (tab.songId === song.id) tab.error = e.message; } // 次回の更新で再試行する
  }
}

function chooseTab(instrument) {
  if (instrument === tab.instrument || !leaveTabEditor()) return;
  tab.instrument = instrument;
  tab.error = '';
  tab.page = null; // 読み上げ用の一覧を作り直させる
  $('tab-notes').replaceChildren();
  syncTab();
}

/** 位置tを含むページ（2小節ぶん）の範囲。小節がなければ4秒ずつ。 */
function tabPage(t) {
  if (!bars.list.length) {
    const start = Math.floor(t / 4) * 4;
    return { start, end: start + 4, bars: [] };
  }
  const index = Math.max(0, bars.list.findLastIndex(b => b.beats[0] <= t + 0.005));
  const first = index - index % 2;
  const list = bars.list.slice(first, first + 2);
  // 1小節目より前（曲の入り）は、1小節目の頭までを1ページにする
  if (t < bars.list[0].beats[0]) return { start: 0, end: bars.list[0].beats[0], bars: [] };
  return { start: list[0].beats[0], end: barEnd(first + list.length - 1), bars: list };
}

function drawTab() {
  const canvas = $('tab-staff');
  if (!tab.data || canvas.hidden || $('tab').hidden) return;
  const scale = devicePixelRatio, w = canvas.clientWidth, h = canvas.clientHeight;
  if (!w) return;
  if (canvas.width !== Math.round(w * scale)) canvas.width = Math.round(w * scale);
  if (canvas.height !== Math.round(h * scale)) canvas.height = Math.round(h * scale);
  const g = canvas.getContext('2d'), now = player.position, editing = tab.editing;
  // 直している間は、再生位置を追いかけてページを送らない
  const page = editing ? editing.page : tabPage(now);
  if (tab.page?.start !== page.start || tab.page?.end !== page.end || editing?.listed === false) listTabNotes(page);
  tab.page = page;
  g.setTransform(scale, 0, 0, scale, 0, 0);
  g.clearRect(0, 0, w, h);
  const { tuning } = tab.data, strings = tuning.length;
  const left = TAB_LEFT, right = w - 4, top = 18;
  const { x, y } = tabScale(w, h, page, strings);
  const lowest = y(strings);
  // 弦と、開放弦の音の名前
  g.font = '11px -apple-system, sans-serif';
  g.textAlign = 'center'; g.textBaseline = 'middle';
  for (let s = 1; s <= strings; s++) {
    g.fillStyle = '#3d454e';
    g.fillRect(left, Math.round(y(s)), right - left, 1);
    g.fillStyle = '#9aa3ad';
    g.fillText(NOTE_NAMES[tuning[strings - s] % 12], 10, y(s));
  }
  // 小節線と拍、小節番号
  for (const bar of page.bars) {
    g.fillStyle = '#6b7580';
    g.fillRect(Math.round(x(bar.beats[0])), y(1), 1, lowest - y(1) + 1);
    g.textAlign = 'left';
    g.fillText(bar.number, x(bar.beats[0]) + 3, 7);
    g.fillStyle = '#2f353c';
    for (const beat of bar.beats.slice(1)) g.fillRect(Math.round(x(beat)), y(1), 1, lowest - y(1) + 1);
  }
  // 音符。弦の線を消してからフレットの数字を書く
  g.font = '600 12px -apple-system, sans-serif';
  g.textAlign = 'center';
  const notes = tabNotes().filter(n => onPage(n, page));
  if (editing) { // 直している間は、音の長さも線で描く
    for (const note of notes) {
      g.fillStyle = note.edited ? '#8ecbff55' : '#e8eaec33';
      g.fillRect(x(note.start), y(note.string) - 1.5, Math.max(2, x(Math.min(note.end, page.end)) - x(note.start)), 3);
    }
  }
  for (const note of notes) {
    const cx = x(note.start), cy = y(note.string), text = String(note.fret);
    const half = g.measureText(text).width / 2 + 2;
    const sounding = note.start <= now && now < note.end;
    g.fillStyle = '#16191d';
    g.fillRect(cx - half, cy - 7, half * 2, 14);
    g.fillStyle = sounding ? '#f2b84b' : note.edited && editing ? '#8ecbff' : '#e8eaec';
    g.fillText(text, cx, cy + 0.5);
    if (note === editing?.selected) {
      g.strokeStyle = '#f2b84b'; g.lineWidth = 1.5;
      g.strokeRect(cx - half - 1.5, cy - 8.5, half * 2 + 3, 17);
    }
  }
  // 再生位置
  if (now >= page.start && now <= page.end) {
    g.fillStyle = '#f2b84bcc';
    g.fillRect(Math.round(x(now)), top - 9, 1.5, lowest - top + 18);
  }
}

const TAB_LEFT = 26;
/** タブ譜の、時刻→横の位置と、弦→縦の位置。 */
function tabScale(w, h, page, strings) {
  const right = w - 4, top = 18, gap = (h - top - 10) / (strings - 1);
  return {
    x: t => TAB_LEFT + (t - page.start) / (page.end - page.start) * (right - TAB_LEFT),
    time: px => page.start + Math.max(0, Math.min(1, (px - TAB_LEFT) / (right - TAB_LEFT))) * (page.end - page.start),
    y: string => top + (string - 1) * gap, // 1弦が上
    string: py => Math.max(1, Math.min(strings, Math.round((py - top) / gap) + 1)),
  };
}
const onPage = (note, page) => note.start >= page.start - 0.01 && note.start < page.end;
/** 表示する音符。直している間は、直している途中のもの。 */
const tabNotes = () => tab.editing?.draft ?? tab.data?.notes ?? [];
const describeTabNote = note =>
  T`${clockTenth(note.start)} ${note.string}弦 ${note.fret}フレット（${NOTE_NAMES[note.pitch % 12]}${Math.floor(note.pitch / 12) - 1}）`;

/** 画面に描いた音を、読み上げとキーボードで使えるボタンの一覧にもする。直している間は、押すとその音を選ぶ。 */
function listTabNotes(page) {
  const notes = tabNotes().filter(n => onPage(n, page));
  if (tab.editing) tab.editing.listed = true;
  $('tab-notes').replaceChildren(...notes.map(note => {
    const li = document.createElement('li'), button = document.createElement('button');
    button.textContent = describeTabNote(note) + (note.edited && tab.editing ? T('（直した音）') : '');
    button.onclick = () => tab.editing ? (selectTabNote(note), $('tab-staff').focus()) : player.seek(note.start);
    li.append(button);
    return li;
  }));
}

/* ---------- タブ譜を直す ----------
   直している途中の音符（draft）を画面で変え、保存するとまとめて送る。計算は tabedit.js。 */
function startTabEdit() {
  if (!tab.data || tab.editing) return;
  const draft = sortTabNotes(structuredClone(tab.data.notes));
  const page = tabPage(player.position);
  // 採譜の結果のままの音。直したあと元と同じになった音は、直した音として扱わない
  const original = new Set(tab.data.notes.filter(n => !n.edited).map(tabKey));
  tab.editing = { songId: tab.songId, instrument: tab.instrument, revision: tab.data.revision, draft, saved: JSON.stringify(draft),
    history: [], page, selected: null, listed: false, digits: null, original };
  $('tab').classList.add('is-editing');
  $('tab-editor').hidden = false;
  const canvas = $('tab-staff');
  canvas.hidden = false;
  canvas.tabIndex = 0;
  canvas.setAttribute('role', 'application');
  canvas.setAttribute('aria-label', T('タブ譜の編集。') + $('tab-help').firstChild.textContent);
  canvas.removeAttribute('aria-hidden');
  canvas.title = T('音をクリックで選ぶ。空いた所をダブルクリックで音を足す');
  setText('tab-error', '');
  selectTabNote(draft.find(n => onPage(n, page) && n.end > player.position) ?? draft.find(n => onPage(n, page)) ?? null);
  canvas.focus();
}

function stopTabEdit() {
  tab.editing = null;
  $('tab').classList.remove('is-editing');
  $('tab-editor').hidden = true;
  const canvas = $('tab-staff');
  canvas.removeAttribute('tabindex');
  canvas.removeAttribute('role');
  canvas.removeAttribute('aria-label');
  canvas.setAttribute('aria-hidden', 'true');
  canvas.title = T('クリックでその位置へ移動');
  tab.page = null;
  syncTab();
}

const tabChanged = () => tab.editing && JSON.stringify(tab.editing.draft) !== tab.editing.saved;

/** 直している途中なら、捨ててよいか確かめる。 */
function leaveTabEditor() {
  if (!tab.editing) return true;
  if (tabChanged() && !confirm(T('直したタブ譜を保存せずにやめますか？'))) return false;
  if (tab.editing.stale) delete tab.loaded[tab.editing.instrument];
  stopTabEdit();
  return true;
}

function selectTabNote(note) {
  const editing = tab.editing;
  editing.selected = note;
  if (note && !onPage(note, editing.page)) { editing.page = tabPage(note.start); editing.listed = false; }
  setText('tab-selected', note ? `${describeTabNote(note)}${note.edited ? T('・直した音') : ''}` : T('音を選んでいません'));
  $('tab-delete').disabled = !note;
  $('tab-undo').disabled = !editing.history.length;
  drawTab();
}

/** 音符を変える。fnは新しいdraftと選ぶ音を返す（変えられなければnull）。元に戻せるよう前の状態を残す。 */
function changeTab(fn) {
  const editing = tab.editing, before = editing.draft, index = before.indexOf(editing.selected);
  const result = fn(before.slice(), index);
  if (!result) {
    setText('tab-selected', T`${editing.selected ? describeTabNote(editing.selected) : T('音を選んでいません')}（その操作はできません）`);
    return;
  }
  editing.history.push({ draft: before, index });
  if (editing.history.length > 200) editing.history.shift();
  editing.draft = sortTabNotes(result.draft);
  editing.listed = false;
  selectTabNote(result.selected);
}

const tabKey = n => `${n.start}/${n.end}/${n.string}/${n.fret}`;

/** 選んだ音を、fn（tabedit.js の計算）で変えた音に置き換える。 */
function replaceTabNote(fn) {
  changeTab((draft, i) => {
    if (i < 0) return null;
    const note = fn(draft[i]);
    if (!note) return null;
    if (tab.editing.original.has(tabKey(note))) delete note.edited;
    draft[i] = note;
    return { draft, selected: note };
  });
}

function undoTab() {
  const editing = tab.editing, last = editing.history.pop();
  if (!last) return;
  editing.draft = last.draft;
  editing.listed = false;
  selectTabNote(last.draft[last.index] ?? null);
}

/** 弦とフレットから音の高さを出すときの開放弦（カポの位置の音）と、カポから数えたフレットの数。 */
const tabTuning = () => tab.data.tuning.map(t => t + (tab.data.capo ?? 0));
const tabFrets = () => TAB_KINDS[tab.editing.instrument].frets - (tab.data.capo ?? 0);
const tabGridNow = () => tabGrid(bars.list.flatMap(b => b.beats), player.duration);

/** 時刻tの、string弦に音を足す。同じ時刻・同じ弦の音があれば、それを選ぶだけ。 */
function addTabNote(t, string) {
  const grid = tabGridNow(), fret = tab.editing.selected?.fret ?? 0;
  const note = newTabNote(t, string, Math.min(fret, tabFrets()), grid, tabTuning(), player.duration);
  if (!note) return;
  const same = tab.editing.draft.find(n => Math.abs(n.start - note.start) < 0.005 && n.string === string);
  if (same) return selectTabNote(same);
  changeTab(draft => ({ draft: [...draft, note], selected: note }));
}

function deleteTabNote() {
  changeTab((draft, i) => {
    if (i < 0) return null;
    draft.splice(i, 1);
    return { draft, selected: draft[i] ?? draft[i - 1] ?? null };
  });
}

function stepTabNote(dir) {
  const { draft, selected, page } = tab.editing;
  const i = draft.indexOf(selected);
  const next = i < 0 ? (dir > 0 ? draft.find(n => n.start >= page.start) : draft.findLast(n => n.start < page.end)) : draft[i + dir];
  if (next) selectTabNote(next);
}

function turnTabPage(dir) {
  const editing = tab.editing, { page } = editing;
  const next = tabPage(dir > 0 ? page.end + 0.001 : Math.max(0, page.start - 0.001));
  if (next.start === page.start || next.start >= player.duration) return;
  editing.page = next;
  editing.listed = false;
  // 選んでいる音がページの外になったら、そのページの最初の音を選ぶ
  selectTabNote(onPage(editing.selected ?? {}, next) ? editing.selected : editing.draft.find(n => onPage(n, next)) ?? null);
}

/** 数字キーでフレットを打つ。続けて打てば2桁（1秒以内）。 */
function typeTabFret(digit) {
  const editing = tab.editing, now = performance.now();
  const prev = editing.digits && now - editing.digits.time < 1000 && editing.digits.note === editing.selected ? editing.digits.text : '';
  let text = prev + digit;
  if (Number(text) > tabFrets()) text = digit;
  if (prev && text !== digit) undoTab(); // 1桁目の変更を、2桁の変更1回にまとめる
  replaceTabNote(n => setFret(n, Number(text), tabTuning(), tabFrets()));
  editing.digits = { text, time: now, note: editing.selected };
}

function tabKeydown(e) {
  const editing = tab.editing;
  if (!editing || e.altKey) return;
  const note = editing.selected, tuning = tabTuning(), frets = tabFrets();
  if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'z') undoTab();
  else if (e.metaKey || e.ctrlKey) return;
  else if (/^[0-9]$/.test(e.key)) typeTabFret(e.key);
  else if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
    const dir = e.key === 'ArrowRight' ? 1 : -1;
    if (e.shiftKey) replaceTabNote(n => shiftNote(n, tabGridNow(), dir));
    else stepTabNote(dir);
  } else if (e.key === 'ArrowUp' || e.key === 'ArrowDown') {
    const dir = e.key === 'ArrowUp' ? -1 : 1;
    if (e.shiftKey) replaceTabNote(n => setFret(n, n.fret - dir, tuning, frets));
    else replaceTabNote(n => moveString(n, dir, tuning, frets));
  } else if (e.key === '[' || e.key === ']') replaceTabNote(n => resizeNote(n, tabGridNow(), e.key === ']' ? 1 : -1, player.duration));
  else if (e.key === 'Delete' || e.key === 'Backspace') deleteTabNote();
  else if (e.code === 'KeyN') addTabNote(player.position, note?.string ?? 1);
  else if (e.key === 'Enter' && note) player.seek(note.start);
  else if (e.key === 'PageDown' || e.key === 'PageUp') turnTabPage(e.key === 'PageDown' ? 1 : -1);
  else if (e.key === 'Escape') { if (leaveTabEditor()) $('tab-edit').focus(); }
  else return;
  e.preventDefault();
  e.stopPropagation(); // ←→で小節を移動するなど、ほかのキー操作をさせない
}

/** 直している間に、タブ譜をクリックした位置の音。なければnull。 */
function tabNoteAt(e) {
  const canvas = $('tab-staff'), box = canvas.getBoundingClientRect();
  const { x, y, time, string } = tabScale(box.width, box.height, tab.editing.page, tab.data.tuning.length);
  const px = e.clientX - box.left, py = e.clientY - box.top;
  let best = null, distance = 12;
  for (const note of tab.editing.draft) {
    if (!onPage(note, tab.editing.page)) continue;
    const d = Math.hypot(x(note.start) - px, (y(note.string) - py) * 1.5);
    if (d < distance) { best = note; distance = d; }
  }
  return { note: best, time: time(px), string: string(py) };
}

async function saveTab() {
  const { songId, instrument, draft } = tab.editing;
  const notes = draft.map(({ start, end, string, fret, amplitude }) => ({ start, end, string, fret, amplitude: amplitude ?? 0.5 }));
  try {
    await saveEdits(`/${songId}/edit-${TAB_KINDS[instrument].path}`, tab.editing, { notes });
  } catch (e) { setText('tab-error', e.message); return; }
  delete tab.loaded[instrument];
  stopTabEdit();
  $('tab-edit').focus();
}

async function revertTab() {
  if (!confirm(T('手で直したところをすべて取り消して、採譜した結果に戻しますか？'))) return;
  const { songId, instrument, revision } = tab.editing;
  try { await discardEdits(`/${songId}/reset-${TAB_KINDS[instrument].path}`, revision); } catch (e) { setText('tab-error', e.message); return; }
  delete tab.loaded[instrument];
  stopTabEdit();
  $('tab-edit').focus();
}

async function startTab() {
  const song = currentSong(), available = Object.keys(TAB_KINDS).filter(i => song.stems.includes(i));
  const instrument = available.includes(tab.instrument) ? tab.instrument : available[0];
  if (tab.loaded[instrument]?.edited && !confirm(T('採譜し直すと、手で直したタブ譜は消えます。よろしいですか？'))) return;
  tab.open = true; // 進み具合が見えるようにする
  try {
    if (!await discardEdits(`/${selected}/${TAB_KINDS[instrument].path}`, tab.loaded[instrument]?.revision)) delete tab.loaded[instrument]; // 届いた手直しを読み込む
  } catch (e) { alert(e.message); }
  await refresh();
}

/* ---------- 区間リピート ---------- */
const barEnd = i => bars.list[i + 1]?.beats[0] ?? player.duration;
const clampIndex = i => Math.max(0, Math.min(bars.list.length - 1, i));
/** 区間を小節の並び順（先頭と末尾、両端を含む）で表す。 */
function loopBars() {
  const { start, end } = player.loop;
  const at = t => clampIndex(bars.list.findLastIndex(b => b.beats[0] <= t));
  return [at(start + 0.02), at(end - 0.02)];
}

function setLoopBars(a, b) {
  const [from, to] = [clampIndex(Math.min(a, b)), clampIndex(Math.max(a, b))];
  changeLoop({ start: bars.list[from].beats[0], end: barEnd(to), on: true });
}

function changeLoop(loop) { player.setLoop(loop); showLoop(); }

/* ---------- 保存した区間（ブックマーク） ----------
   名前を付けたリピートの区間。曲のフォルダの sections.json に秒で保存する。 */
const sections = { songId: null, list: null, error: '' }; // error: 読めない理由（同期の途中など）。読めるまで、変更はできない

async function syncSections() {
  const song = currentSong();
  if (!song || !player.tracks.length) return;
  if (sections.songId === song.id) return;
  sections.songId = song.id;
  sections.list = null;
  showSections();
  try {
    const { sections: list } = await api(`/${song.id}/sections`);
    if (sections.songId === song.id) { Object.assign(sections, { list, error: '' }); showSections(); }
  } catch (e) {
    if (sections.songId !== song.id) return;
    Object.assign(sections, { songId: null, error: e.message }); // 次回の更新で再試行する
    showSections();
  }
}

/** 区間の範囲を、小節がわかれば小節で、わからなければ時刻で表す。 */
function sectionRange({ start, end }) {
  if (!bars.list.length) return T`${clock(start)}〜${clock(end)}`;
  const at = t => bars.list[clampIndex(bars.list.findLastIndex(b => b.beats[0] <= t))].number;
  return T`${at(start + 0.02)}〜${at(end - 0.02)}小節`;
}

const sameRange = (a, b) => !!a && !!b && Math.abs(a.start - b.start) < 0.01 && Math.abs(a.end - b.end) < 0.01;

function showSections() {
  const list = sections.list ?? [], select = $('section'), loop = player.loop;
  const current = list.findIndex(s => sameRange(s, loop));
  const option = (value, text, disabled = false) => Object.assign(document.createElement('option'), { value, textContent: text, disabled });
  select.replaceChildren(
    option('', sections.error ? T('区間を読めません') : list.length ? T('区間を選ぶ') : T('区間')),
    ...list.map((s, i) => option(String(i), T`${i < 9 ? `${i + 1}. ` : ''}${s.name}（${sectionRange(s)}）`)),
    option('save', T('＋ 今の区間を保存…'), !loop),
    option('manage', T('区間の管理…'), !list.length),
  );
  select.value = current >= 0 ? String(current) : '';
  select.disabled = sections.list == null;
  select.title = sections.error || T('名前を付けて保存した区間（1〜9 キーでも呼び出せます）');
  const ruler = $('ruler'), rows = list.length ? Math.max(...sectionRows()) + 1 : 0;
  if (ruler) { // 区間の段のぶん、目盛りを高くする
    ruler.style.height = rows ? `${26 + rows * SECTION_ROW}px` : '';
    ruler.querySelector('canvas').style.height = rows ? `${25 + rows * SECTION_ROW}px` : '';
  }
  if ($('sections-dialog').open) renderSectionsDialog();
  drawRuler();
}

function applySection(i) {
  const section = sections.list?.[i];
  if (!section) return;
  changeLoop({ start: section.start, end: section.end, on: true });
  player.seek(section.start, player.loopCount);
}

/** 区間を変える。change は保存されている最新の一覧を受け取って、新しい一覧を返す。
   画面の一覧は曲を開いたときのものなので、そのまま送ると、あとからほかのパソコンで足された区間を消してしまう。 */
async function saveSections(change) {
  const songId = sections.songId;
  const show = list => { if (sections.songId === songId) { sections.list = list; showSections(); } };
  const { sections: latest } = await api(`/${songId}/sections`);
  const list = change(latest);
  if (!list) {
    show(latest);
    throw new Error(T('この区間は、ほかのパソコンで変更か削除がされています'));
  }
  await api(`/${songId}/sections`, { method: 'POST', body: JSON.stringify({ sections: list }) });
  show(list.map(s => ({ ...s, name: s.name.trim() })).sort((a, b) => a.start - b.start || a.end - b.end));
}

/** 1つの区間を変える（valuesがなければ削除する）。 */
const changeSection = (section, values) => saveSections(latest => {
  const at = latest.findIndex(s => s.name === section.name && sameRange(s, section));
  return at < 0 ? null : latest.flatMap((s, i) => i !== at ? [s] : values ? [{ ...s, ...values }] : []);
});

function addSection() {
  const loop = player.loop;
  if (!loop) return;
  askNames(T('区間を保存'), [{ label: T('名前'), value: '', placeholder: T`例: サビ（${sectionRange(loop)}）` }],
    async ([name]) => {
      if (!name.trim()) throw new Error(T('名前を入れてください'));
      await saveSections(latest => [...latest, { name, start: loop.start, end: loop.end }]);
    });
}

function openSections() {
  setText('sections-error', '');
  renderSectionsDialog();
  $('sections-dialog').showModal();
}

function renderSectionsDialog() {
  const list = sections.list ?? [];
  $('sections-empty').hidden = list.length > 0;
  const button = (text, label, onclick) => Object.assign(document.createElement('button'), { textContent: text, onclick, ariaLabel: label });
  const run = async (section, values) => {
    setText('sections-error', '');
    try { await changeSection(section, values); } catch (e) { setText('sections-error', e.message); }
  };
  $('sections-list').replaceChildren(...list.map((section, i) => {
    const li = document.createElement('li'), row = document.createElement('div'), range = document.createElement('small');
    row.className = 'row';
    range.textContent = sectionRange(section);
    const name = button(section.name, T`${section.name}をリピートする`, () => { applySection(i); $('sections-dialog').close(); });
    name.className = 'name';
    const rename = button(T('名前|変える'), T`${section.name}の名前を変更`, () => askNames(T('区間の名前を変更'), [{ label: T('名前'), value: section.name }],
      async ([value]) => {
        if (!value.trim()) throw new Error(T('名前を入れてください'));
        await changeSection(section, { name: value });
      }));
    const update = button(T('今の区間にする'), T`${section.name}の範囲を今のリピートの区間にする`,
      () => run(section, { start: player.loop.start, end: player.loop.end }));
    update.disabled = !player.loop || sameRange(section, player.loop);
    const remove = button(T('削除'), T`${section.name}を削除`, () => run(section));
    row.append(name, range, rename, update, remove);
    li.append(row);
    return li;
  }));
}

function toggleMetronome() {
  if ($('metronome').disabled) return;
  player.metronome = !player.metronome;
  $('metronome').setAttribute('aria-pressed', player.metronome);
  player.sendMetronome();
}

function toggleCountIn() {
  if ($('count-in').disabled) return;
  player.countIn = !player.countIn;
  $('count-in').setAttribute('aria-pressed', player.countIn);
}

function toggleLoopCount() {
  if ($('loop-count').disabled) return;
  player.setLoopCount(!player.loopCount);
  $('loop-count').setAttribute('aria-pressed', player.loopCount);
}

function toggleLoop() {
  const { loop } = player;
  if (loop) changeLoop({ ...loop, on: !loop.on });
  else if (bars.list.length) { // 区間が未指定なら、今の小節から4小節
    const i = clampIndex(bars.list.indexOf(barAt(player.position)));
    setLoopBars(i, i + 3);
  } else changeLoop({ start: Math.min(player.position, Math.max(0, player.duration - 1)), end: Math.min(player.duration, player.position + 8), on: true });
}

function showLoop() {
  const { loop, duration } = player;
  if (sections.list) { // 保存した区間と同じなら、区間の選択にその名前を出す
    const current = sections.list.findIndex(s => sameRange(s, loop));
    $('section').value = current >= 0 ? String(current) : '';
    $('section').querySelector('[value=save]').disabled = !loop;
  }
  $('loop').setAttribute('aria-pressed', !!loop?.on);
  $('region').hidden = !loop;
  $('loop-range').hidden = !loop || !bars.list.length;
  if (!loop) return;
  $('region').classList.toggle('off', !loop.on);
  $('region').style.setProperty('--from', loop.start / duration);
  $('region').style.setProperty('--size', (loop.end - loop.start) / duration);
  if (!bars.list.length) return;
  const [from, to] = loopBars();
  $('loop-from').value = bars.list[from].number;
  $('loop-to').value = bars.list[to].number;
}

function typeLoop(edited) {
  const index = id => clampIndex($(id).valueAsNumber - bars.list[0].number);
  let from = index('loop-from'), to = index('loop-to');
  if (Number.isNaN(from) || Number.isNaN(to)) return showLoop();
  if (from > to) edited === 'loop-from' ? to = from : from = to;
  setLoopBars(from, to);
}

/** 線と番号が詰まりすぎない間隔で、表示する小節を選ぶ。 */
function markedBars(width) {
  if (!bars.list.length) return [];
  const perBar = width / player.duration * (bars.list.at(-1).beats[0] - bars.list[0].beats[0]) / Math.max(1, bars.list.length - 1);
  let every = 1;
  while (perBar * every < 44 && every < 1024) every *= 2;
  return bars.list.filter(b => (b.number - 1) % every === 0);
}

function drawRuler() {
  const canvas = $('ruler')?.querySelector('canvas');
  if (!canvas) return;
  const scale = devicePixelRatio, width = canvas.clientWidth;
  canvas.width = width * scale; canvas.height = canvas.clientHeight * scale;
  const g = canvas.getContext('2d');
  g.scale(scale, scale);
  g.font = '11px -apple-system, sans-serif';
  for (const bar of markedBars(width)) {
    const x = bar.beats[0] / player.duration * width;
    g.fillStyle = '#59626c'; g.fillRect(x, 0, 1, 24);
    g.fillStyle = '#c3cad1'; g.fillText(bar.number, x + 4, 15);
  }
  // 保存した区間を、小節番号の下の段に名前付きで描く。重なる区間は段を分ける
  const rows = sectionRows();
  for (const [i, section] of (sections.list ?? []).entries()) {
    const x = section.start / player.duration * width, w = Math.max(2, (section.end - section.start) / player.duration * width);
    const current = sameRange(section, player.loop), top = 25 + rows[i] * SECTION_ROW;
    g.fillStyle = current ? '#f2b84b55' : '#4f8fd633';
    g.fillRect(x, top, w - 1, SECTION_ROW - 1);
    g.fillStyle = current ? '#f2b84b' : '#4f8fd6';
    g.fillRect(x, top, 2, SECTION_ROW - 1);
    g.save();
    g.beginPath(); g.rect(x, top, w - 2, SECTION_ROW - 1); g.clip();
    g.fillStyle = '#e8eaec';
    g.fillText(`${i < 9 ? `${i + 1} ` : ''}${section.name}`, x + 5, top + 10);
    g.restore();
  }
}

const SECTION_ROW = 14, MAX_SECTION_ROWS = 3;
/** 保存した区間ごとの段。重ならない区間は同じ段に、重なる区間は下の段に置く（3段まで）。 */
function sectionRows() {
  const ends = [];
  return (sections.list ?? []).map(s => {
    let row = ends.findIndex(end => end <= s.start + 0.01);
    if (row < 0) row = ends.length < MAX_SECTION_ROWS ? ends.length : MAX_SECTION_ROWS - 1;
    ends[row] = Math.max(ends[row] ?? 0, s.end);
    return row;
  });
}

function makeRuler() {
  const ruler = document.createElement('div');
  ruler.id = 'ruler';
  ruler.innerHTML = `<span>${T('小節')}</span><canvas title="${T('クリック: その小節の頭へ移動 / ドラッグ: リピート区間を指定 / 下の段の区間をクリック: その区間をリピート')}"></canvas>`;
  const canvas = ruler.querySelector('canvas');
  const timeAt = e => {
    const box = canvas.getBoundingClientRect();
    return Math.max(0, Math.min(1, (e.clientX - box.left) / box.width)) * player.duration;
  };
  let press = null;
  canvas.onpointerdown = e => {
    if (e.button !== 0) return;
    canvas.setPointerCapture(e.pointerId);
    press = { x: e.clientX, from: timeAt(e), range: null };
  };
  canvas.onpointermove = e => {
    if (!press || (!press.range && Math.abs(e.clientX - press.x) < 4)) return;
    const now = timeAt(e), index = t => clampIndex(bars.list.indexOf(barAt(t)));
    if (bars.list.length) {
      const [a, b] = [index(press.from), index(now)].sort((x, y) => x - y);
      press.range = { start: bars.list[a].beats[0], end: barEnd(b), on: true };
    } else {
      const start = Math.min(press.from, now, player.duration - 0.3);
      press.range = { start, end: Math.max(press.from, now, start + 0.3), on: true };
    }
    player.loop = press.range; // 表示だけ更新し、離したときに再生へ反映する
    showLoop();
  };
  canvas.onpointerup = e => {
    if (!press) return;
    const { range } = press;
    press = null;
    if (range) changeLoop(range);
    else {
      const t = timeAt(e), box = canvas.getBoundingClientRect();
      // 下の段の保存した区間をクリックしたら、その区間をリピートする
      const rows = sectionRows(), row = Math.floor((e.clientY - box.top - 25) / SECTION_ROW);
      const section = row >= 0 ? (sections.list ?? []).findIndex((s, i) => rows[i] === row && s.start <= t && t < s.end) : -1;
      if (section >= 0) applySection(section);
      else player.seek(barAt(t)?.beats[0] ?? t);
    }
  };
  canvas.onpointercancel = () => { if (press?.range) changeLoop(press.range); press = null; };
  return ruler;
}

/* ---------- 曲リスト ---------- */
let unavailable = null; // ライブラリの場所を使えないとき（外付けディスクを外したなど）の説明
let songs = [], selected = null, shown = null, listed = null, notice = '', adding = 0; // adding: フォルダを調べている間も含む、追加の途中の数

/* ---------- 曲の整理（検索・並べ替え・セットリスト） ---------- */
const library = { setlists: [], setlist: '', search: '', sort: 'new' }; // setlist: 表示中のセットリストのid（''ならすべての曲）

/** 検索用に、全角・半角、大文字・小文字、カタカナ・ひらがなの違いをなくす。 */
const fold = text => text.normalize('NFKC').toLowerCase()
  .replace(/[\u30a1-\u30f6]/g, c => String.fromCharCode(c.charCodeAt(0) - 0x60));

const currentSetlist = () => library.setlists.find(s => s.id === library.setlist) ?? null;

/** 一覧に出す曲。セットリストならその並び、そうでなければ選んだ並べ方。 */
function visibleSongs() {
  const setlist = currentSetlist();
  let list = setlist ? setlist.songs.map(id => songs.find(s => s.id === id)).filter(Boolean) : [...songs];
  const words = fold(library.search).split(/\s+/).filter(Boolean);
  if (words.length) list = list.filter(s => words.every(w => fold(`${s.title} ${s.artist ?? ''}`).includes(w)));
  if (!setlist) {
    const byText = key => (a, b) => (a[key] || '\uffff').localeCompare(b[key] || '\uffff', 'ja', { numeric: true })
      || b.created - a.created;
    list.sort({
      new: (a, b) => b.created - a.created,
      old: (a, b) => a.created - b.created,
      title: byText('title'),
      artist: (a, b) => byText('artist')(a, b) || byText('title')(a, b),
    }[library.sort]);
  }
  return list;
}

let setlistLoads = 0; // 操作のあとの読み直しの回数。その前に始めた定期の読み直しの、古い結果を捨てるのに使う
async function loadSetlists() {
  setlistLoads++;
  try { useSetlists(await api('/setlists', {}, '/api')); } catch { /* 次の更新で読み直す */ }
  showSetlists();
}

function useSetlists(list) {
  library.setlists = list;
  if (library.setlist && !currentSetlist()) library.setlist = '';
}

/** ほかのパソコンでの変更を取り込む。開いている選択を閉じないよう、変わったときだけ表示し直す。 */
async function syncSetlists() {
  const loads = setlistLoads;
  try {
    const list = await api('/setlists', {}, '/api');
    if (loads !== setlistLoads || JSON.stringify(list) === JSON.stringify(library.setlists)) return;
    useSetlists(list);
    showSetlists();
  } catch { /* 次の更新で読み直す */ }
}

function showSetlists() {
  const select = $('setlist');
  const options = [new Option(T('すべての曲'), ''), ...library.setlists.map(s => new Option(T`${s.name}（${s.songs.length}曲）`, s.id))];
  select.replaceChildren(...options);
  select.value = library.setlist;
  $('setlist-rename').hidden = $('setlist-delete').hidden = !library.setlist;
  $('sort').hidden = !!library.setlist; // セットリストは自分の並び順で出す
  listed = null;
  renderSongs();
}

let setlistQueue = Promise.resolve();

/** セットリストを変える。changeは最新の内容を受け取って、送る変更（{ name } や { songs }）を返す。
   続けて操作しても前の保存の結果から計算するよう、1つずつ順に行う。 */
function saveSetlist(setlistId, change) {
  const run = setlistQueue.then(async () => {
    await syncSetlists(); // ほかのパソコンで変わったばかりの内容を、上書きしない
    const latest = library.setlists.find(s => s.id === setlistId);
    if (!latest) return;
    const changes = change({ ...latest, songs: [...latest.songs] });
    if (!changes) return;
    try {
      await api(`/setlists/${setlistId}`, { method: 'POST', body: JSON.stringify(changes) }, '/api');
    } finally {
      await loadSetlists(); // 失敗しても、表示を保存されている内容に合わせる
    }
  });
  setlistQueue = run.catch(() => {});
  return run;
}

/** セットリストの中で曲を動かす（step: -1で上、1で下）か、外す（step: null）。 */
async function moveInSetlist(song, step) {
  const shown = visibleSongs().map(s => s.id), at = shown.indexOf(song.id);
  try {
    await saveSetlist(library.setlist, setlist => {
      const list = setlist.songs, from = list.indexOf(song.id), to = from + (step ?? 0);
      if (from < 0 || to < 0 || to >= list.length) return null;
      if (step == null) list.splice(from, 1);
      else [list[from], list[to]] = [list[to], list[from]];
      return { songs: list };
    });
  } catch (e) { alert(e.message); }
  // キーボードで続けて操作できるよう、フォーカスを置き直す
  const find = (id, tool) => $('songs').querySelector(tool ? `[data-tool="${tool}"][data-for="${id}"]` : `[data-song="${id}"]`);
  if (step != null) {
    const same = find(song.id, step < 0 ? 'up' : 'down');
    (same && !same.disabled ? same : find(song.id))?.focus();
  } else {
    const next = visibleSongs()[Math.min(at, visibleSongs().length - 1)];
    (next ? find(next.id) : $('setlist')).focus();
  }
}

/* ---------- ライブラリの場所（同期フォルダで他のパソコンと共有する） ---------- */
let settingsInfo = null;

async function showLibraryPlace() {
  try { settingsInfo = await api('/settings', {}, '/api'); } catch { return; }
  const cloud = settingsInfo.clouds.find(c => c.path === settingsInfo.library);
  setText('library-name', cloud ? T`ライブラリ: ${cloud.name}` : settingsInfo.library === settingsInfo.default ? T('ライブラリ: このパソコン') : T('ライブラリ: 指定したフォルダ'));
  $('library-name').title = settingsInfo.library;
}

/* ---------- スマホ・タブレットに送る ----------
   画面を開いている間だけ、share.py が LAN にサーバーを出す。開いている間は確認を続けて、閉じたことを伝える。 */
let shareTimer = 0;

async function openShare() {
  $('settings-dialog').close();
  $('share-code').replaceChildren();
  setText('share-status', T('準備しています…'));
  $('share-dialog').showModal();
  try {
    const { svg } = await api('/start', { method: 'POST' }, '/api/share');
    if (!$('share-dialog').open) { stopShare(); return; } // 準備の間に閉じた
    $('share-code').innerHTML = svg;
    setText('share-status', T('読み取りを待っています…'));
    shareTimer = setInterval(syncShare, 2000);
  } catch (e) { setText('share-status', e.message); }
}

async function syncShare() {
  try {
    const { active, sent } = await api('', {}, '/api/share');
    if (!$('share-dialog').open) return;
    if (!active) { $('share-code').replaceChildren(); clearInterval(shareTimer); }
    setText('share-status', !active ? T('しばらく使われなかったので、終わりました。送るときは開き直してください。')
      : sent.length ? T`${sent.length}曲を送りました（${sent.at(-1)}）` : T('読み取りを待っています…'));
  } catch { /* 次の確認で */ }
}

function stopShare() {
  clearInterval(shareTimer);
  $('share-code').replaceChildren();
  api('/stop', { method: 'POST' }, '/api/share').catch(() => { /* 確認が届かなくなれば、自動で閉じる */ });
}

/* ---------- 新しい版のお知らせ ----------
   確かめるのは updates.py（自動では1日1回まで）。演奏の邪魔をしないよう、自動のお知らせは左下に出すだけにする。 */
let update = null; // { current, latest, enabled, available, notify }

function showUpdate(status) {
  update = status;
  $('update').hidden = !status.notify;
  setText('update-text', status.notify ? T`新しい版 ${status.latest} があります（今は ${status.current}）` : '');
  $('settings-update').checked = status.enabled;
  setText('settings-version', status.current ? T`今の版は ${status.current} です。` : '');
}

async function syncUpdate() {
  try { showUpdate(await api('', {}, '/api/update')); } catch { /* 次の機会に確かめる */ }
}

const updateAction = (action, body = {}) => api(`/${action}`, { method: 'POST', body: JSON.stringify(body) }, '/api/update');
async function openUpdate() {
  try { await updateAction('open'); } catch (e) { alert(e.message); }
}

/** メニューの「新しい版を確かめる」。 */
async function checkUpdate() {
  try {
    const status = await updateAction('check');
    showUpdate(status);
    if (!status.available) alert(status.current ? T`お使いの ${status.current} は最新です。` : T`公開されている最新の版は ${status.latest} です。`);
    else if (confirm(T`新しい版 ${status.latest} があります（今は ${status.current}）。ダウンロードのページを開きますか？`)) await openUpdate();
  } catch (e) { alert(e.message); }
}

async function openSettings() {
  await showLibraryPlace();
  if (!settingsInfo) return;
  const info = settingsInfo;
  setText('settings-library', info.library);
  setText('settings-count', info.songs);
  setText('settings-error', '');
  $('settings-fixed').hidden = !info.fixed;
  $('settings-choices').hidden = $('settings-apply').hidden = $('settings-default').hidden = info.fixed;
  $('settings-choose').hidden = !info.can_choose;
  $('settings-path').value = '';
  $('settings-language').value = info.language;
  setText('settings-language-note', WINDOWS ? T('ファイルを選ぶ画面などは、Windows の言語で出ます。')
    : T('ファイルを選ぶ画面などの言語は、次に起動したときに変わります。'));
  const pick = path => {
    $('settings-path').value = path;
    $('settings-clouds').querySelectorAll('button').forEach(b => b.setAttribute('aria-pressed', b.dataset.path === path));
  };
  $('settings-clouds').replaceChildren(...info.clouds.map(cloud => {
    const button = document.createElement('button');
    button.type = 'button';
    button.textContent = T`${cloud.name} に置く`;
    button.title = cloud.path;
    button.dataset.path = cloud.path;
    button.setAttribute('aria-pressed', false);
    button.onclick = () => pick(cloud.path);
    return button;
  }));
  $('settings-path').oninput = () => pick($('settings-path').value);
  $('settings-choose').onclick = async () => {
    try { const { path } = await api('/settings/choose', { method: 'POST' }, '/api'); if (path) pick(path); } catch (e) { setText('settings-error', e.message); }
  };
  $('settings-dialog').showModal();
}

/** 画面の言語を変える。画面を読み込み直すので、開いている曲を開き直す。 */
async function changeLanguage(language) {
  $('settings-language').disabled = true; // 保存を待つ間に選び直すと、どちらが残るか決まらない
  try {
    if (adding) throw new Error(T('曲を追加しています。終わってから変えてください'));
    // 直している途中のタブ譜は、読み込み直すまで残す（言語を保存できなければ、続けて直せる）
    if (tabChanged() && !confirm(T('直したタブ譜を保存せずにやめますか？'))) throw new Error('');
    saveMixer();
    await mixer.queue;
    if (mixer.song && mixerState() !== mixer.song.saved) throw new Error(T('音量や速度の変更を、まだ保存できていません。少し待ってから変えてください'));
    await api('/settings/language', { method: 'POST', body: JSON.stringify({ language }) }, '/api');
  } catch (e) {
    $('settings-language').value = settingsInfo.language;
    $('settings-language').disabled = false;
    setText('settings-error', e.message);
    return;
  }
  try { if (selected) sessionStorage.setItem('reopen', selected); } catch { /* 開き直さない */ }
  location.reload();
}

async function changeLibrary(path) {
  path = path.trim();
  if (!path) { setText('settings-error', T('場所を選んでください')); return; }
  const move = $('settings-move').checked && settingsInfo.songs > 0;
  if (!confirm(move ? T`ライブラリを「${path}」にして、今の${settingsInfo.songs}曲を移します。曲が多いと時間がかかります。よろしいですか？`
    : T`ライブラリを「${path}」にします。今の曲は元の場所に残ります。よろしいですか？`)) return;
  setText('settings-error', move ? T('移しています…（閉じずにお待ちください）') : '');
  $('settings-apply').disabled = $('settings-language').disabled = true;
  try {
    const result = await api('/settings/library', { method: 'POST', body: JSON.stringify({ path, move }) }, '/api');
    $('settings-dialog').close();
    selected = null;
    library.setlist = '';
    await refresh();
    await loadSetlists();
    await showLibraryPlace();
    const kept = result.kept ? T`${result.kept}曲は、新しい場所に同じ曲があるため移していません（元の場所に残っています）。` : '';
    if (result.moved || kept) alert([result.moved ? T`${result.moved}曲を移しました。` : '', kept].filter(Boolean).join('\n'));
  } catch (e) { setText('settings-error', e.message); }
  $('settings-apply').disabled = $('settings-language').disabled = false;
}

/** 名前を入れる画面。fieldsは [{ label, value }]（1つか2つ）。保存なら値の配列、キャンセルならnullを返す。 */
function askNames(title, fields, save) {
  const dialog = $('name-dialog');
  setText('name-dialog-title', title);
  setText('name-error', '');
  ['first', 'second'].forEach((key, k) => {
    $(`name-${key}-label`).hidden = !fields[k];
    if (!fields[k]) return;
    $(`name-${key}-label`).querySelector('span').textContent = fields[k].label;
    $(`name-${key}`).value = fields[k].value ?? '';
    $(`name-${key}`).placeholder = fields[k].placeholder ?? '';
  });
  $('name-form').onsubmit = async e => {
    e.preventDefault();
    try {
      await save(fields.map((_, k) => $(`name-${['first', 'second'][k]}`).value));
      dialog.close();
    } catch (error) { setText('name-error', error.message); }
  };
  dialog.showModal();
  $('name-first').select();
}

function renameSong(song) {
  const base = { title: song.title, artist: song.artist }; // 入れている間に、ほかのパソコンで変わった欄を消さない
  askNames(T('名前を変更'), [{ label: T('曲名'), value: song.title }, { label: T('アーティスト'), value: song.artist, placeholder: T('なくてもかまいません') }],
    async ([title, artist]) => {
      await api(`/${song.id}/rename`, { method: 'POST', body: JSON.stringify({ title, artist, base }) });
      await refresh();
      if (song.id === selected) $('title').textContent = currentSong()?.title ?? title;
    });
}

function newSetlist(addSong = null) {
  askNames(T('新しいセットリスト'), [{ label: T('名前'), value: '', placeholder: T('例: 12月のライブ') }], async ([name]) => {
    const setlist = await api('/setlists', { method: 'POST', body: JSON.stringify({ name }) }, '/api');
    if (addSong) await api(`/setlists/${setlist.id}`, { method: 'POST', body: JSON.stringify({ songs: [addSong.id] }) }, '/api');
    library.setlist = setlist.id;
    await loadSetlists();
  });
}

function renameSetlist() {
  const setlist = currentSetlist();
  askNames(T('セットリストの名前を変更'), [{ label: T('名前'), value: setlist.name }], ([name]) => saveSetlist(setlist.id, () => ({ name })));
}

async function deleteSetlist() {
  const setlist = currentSetlist();
  if (!confirm(T`セットリスト「${setlist.name}」を削除しますか？ 中の曲は消えません。`)) return;
  try { await api(`/setlists/${setlist.id}/delete`, { method: 'POST' }, '/api'); } catch (e) { alert(e.message); }
  library.setlist = '';
  await loadSetlists();
}

/** 曲を入れるセットリストを選ぶ画面。チェックを変えるとすぐ保存する。 */
function openSongSetlists(song) {
  setText('setlists-error', '');
  $('setlists-new-name').value = '';
  const render = () => {
    $('setlists-empty').hidden = library.setlists.length > 0;
    $('setlists-checks').replaceChildren(...library.setlists.map(setlist => {
      const li = document.createElement('li'), label = document.createElement('label'), box = document.createElement('input');
      box.type = 'checkbox';
      box.checked = setlist.songs.includes(song.id);
      box.onchange = async () => {
        const checked = box.checked;
        try {
          await saveSetlist(setlist.id, latest => {
            const list = latest.songs.filter(id => id !== song.id);
            if (checked) list.push(song.id); // 最後に入れる
            return { songs: list };
          });
          setText('setlists-error', '');
        } catch (e) { setText('setlists-error', e.message); }
        render(); // 保存された内容に合わせる
        $('setlists-checks').querySelectorAll('input')[library.setlists.findIndex(s => s.id === setlist.id)]?.focus();
      };
      label.append(box, document.createTextNode(T`${setlist.name}（${setlist.songs.length}曲）`));
      li.append(label);
      return li;
    }));
  };
  $('setlists-create').onsubmit = async e => {
    e.preventDefault();
    try {
      const setlist = await api('/setlists', { method: 'POST', body: JSON.stringify({ name: $('setlists-new-name').value }) }, '/api');
      await api(`/setlists/${setlist.id}`, { method: 'POST', body: JSON.stringify({ songs: [song.id] }) }, '/api');
      $('setlists-new-name').value = '';
      setText('setlists-error', '');
      await loadSetlists();
      render();
    } catch (error) { setText('setlists-error', error.message); }
  };
  render();
  $('setlists-dialog').showModal();
}

/* 曲のメニュー。一覧は更新のたびに作り直すので、メニューは一覧の外に1つだけ置く */
const songMenu = { song: null };
const moreButton = id => $('songs').querySelector(`[data-tool="more"][data-for="${id}"]`);

function openSongMenu(song, x, y) {
  closeSongMenu();
  songMenu.song = song;
  const menu = $('song-menu');
  menu.setAttribute('aria-label', T`「${song.title}」のメニュー`);
  $('rename').disabled = song.status !== 'done' || !!song.syncing; // 分割中や同期の途中は、曲の情報がほかから書き換わる
  menu.hidden = false;
  menu.style.left = `${Math.max(8, Math.min(x, innerWidth - menu.offsetWidth - 8))}px`;
  menu.style.top = `${Math.max(8, Math.min(y, innerHeight - menu.offsetHeight - 8))}px`;
  moreButton(song.id)?.setAttribute('aria-expanded', 'true');
  menu.querySelector('button:not(:disabled)').focus();
}

function closeSongMenu(refocus = false) {
  const { song } = songMenu;
  if (!song) return;
  songMenu.song = null;
  $('song-menu').hidden = true;
  moreButton(song.id)?.setAttribute('aria-expanded', 'false');
  if (refocus) moreButton(song.id)?.focus();
}

/** メニューを閉じてから、選んだ操作をその曲（開いている曲とは限らない）に行う。 */
const fromSongMenu = run => () => {
  const id = songMenu.song?.id, song = songs.find(s => s.id === id);
  closeSongMenu(true);
  if (song) run(song);
};

function renderSongs() {
  const state = JSON.stringify([songs, selected, library]);
  if (state === listed) return; // 毎秒作り直すとクリックが消える（setText参照）
  listed = state;
  const { song: focused, tool: focusedTool, for: focusedFor } = document.activeElement?.dataset ?? {};
  const list = visibleSongs(), setlist = currentSetlist();
  if (!list.length && songs.length) {
    const li = document.createElement('li');
    li.className = 'empty';
    li.textContent = library.search ? T('見つかりません。') : T('このセットリストにはまだ曲がありません。「すべての曲」で、曲の ⋯ の「セットリスト」から入れられます。');
    $('songs').replaceChildren(li);
    return;
  }
  $('songs').replaceChildren(...list.map((song, index) => {
    const li = document.createElement('li'), button = document.createElement('button');
    const title = document.createElement('b'), note = document.createElement('small');
    title.textContent = song.title;
    button.title = song.artist ? `${song.title} / ${song.artist}` : song.title;
    const state = song.elsewhere && ['queued', 'processing'].includes(song.status) ? T`${workerName(song)}で分割中`
      : song.syncing ? T('同期を待っています')
        : { queued: T('順番待ち'), processing: song.progress ? T`分割中 ${song.progress}%`
          : song.download_progress != null ? T`モデルをダウンロード中 ${song.download_progress}%` : T('分割の準備中…'),
          done: MODELS[song.model], error: song.cancelled ? T('中止|状態') : T('失敗') }[song.status];
    note.textContent = song.artist ? `${song.artist} · ${state}` : state;
    note.className = song.status;
    button.dataset.song = song.id;
    button.setAttribute('aria-current', song.id === selected);
    button.append(title, note);
    if (song.status === 'processing') {
      const bar = document.createElement('progress');
      bar.max = 100;
      if (song.progress || song.download_progress) bar.value = song.progress || song.download_progress;
      button.append(bar);
    }
    button.onclick = () => { if (song.id !== selected && !leaveTabEditor()) return; selected = song.id; notice = ''; render(); };
    li.append(button);
    li.oncontextmenu = e => { e.preventDefault(); openSongMenu(song, e.clientX, e.clientY); };
    const tools = document.createElement('span');
    tools.className = 'row-tools';
    if (setlist) { // セットリストの中での並べ替えと、外す操作
      for (const [tool, text, label, step, disabled] of [
        ['up', '↑', T('上へ'), -1, index === 0], ['down', '↓', T('下へ'), 1, index === list.length - 1],
        ['remove', '×', T('セットリストから外す'), null, false]]) {
        const b = document.createElement('button');
        b.textContent = text;
        b.title = label;
        b.setAttribute('aria-label', T`「${song.title}」を${label}`);
        b.dataset.tool = tool;
        b.dataset.for = song.id;
        b.disabled = disabled || !!library.search; // 絞り込み中は並びが分かりにくいので動かさない
        b.onclick = () => moveInSetlist(song, step);
        tools.append(b);
      }
    }
    const more = document.createElement('button');
    more.textContent = '⋯';
    more.title = T('この曲のメニュー（右クリックでも開けます）');
    more.setAttribute('aria-label', T`「${song.title}」のメニュー`);
    more.setAttribute('aria-haspopup', 'menu');
    more.setAttribute('aria-expanded', songMenu.song?.id === song.id);
    more.dataset.tool = 'more';
    more.dataset.for = song.id;
    more.onclick = () => {
      if (songMenu.song?.id === song.id) return closeSongMenu();
      const box = more.getBoundingClientRect();
      openSongMenu(song, box.left, box.bottom + 4);
    };
    tools.append(more);
    li.append(tools);
    return li;
  }));
  if (focused) document.querySelector(`[data-song="${focused}"]`)?.focus();
  if (focusedTool) $('songs').querySelector(`[data-tool="${focusedTool}"][data-for="${focusedFor}"]`)?.focus();
}

function say(text, ...actions) {
  $('message').replaceChildren(text, ...(actions.length ? [document.createElement('br')] : []), ...actions.map(([label, run]) => {
    const b = document.createElement('button'); b.textContent = label; b.onclick = run; return b;
  }));
}

function render() {
  renderSongs();
  const song = songs.find(s => s.id === selected);
  const key = notice || !song ? `${notice}|${unavailable ?? ''}` : `${song.id}:${song.status}:${song.progress}:${song.download_progress}:${song.syncing}:${song.elsewhere}`;
  if (key === shown) return;
  shown = key;
  $('print-dialog').close();
  player.unload();
  $('mixer').hidden = true;
  if (notice) say(notice);
  else if (!song && unavailable) say(unavailable, [T('設定を開く'), openSettings]);
  else if (!song) say(T('曲を追加すると、楽器ごとに分割して再生できます。フォルダごとまとめて追加したり、ウィンドウにドロップして追加したりもできます。'));
  else if (song.status === 'done' && song.syncing) say(T('この曲は、ほかのパソコンからの同期が終わるのを待っています。同期が終わると開けます。'));
  else if (song.status === 'done') load(song);
  else if (song.elsewhere && ['queued', 'processing'].includes(song.status)) {
    say(T`「${song.title}」は、${workerName(song)}で分割しています。終わると、同期されてここでも開けます。`);
  }
  else if (song.status === 'error') say(serverText(song.error), [T('もう一度分割する'), () => act(song.id, 'retry')], [T('削除'), () => remove(song)]);
  else say(song.status === 'queued' ? T('前の曲の分割が終わるのを待っています。')
    : song.progress ? T`「${song.title}」を分割しています… ${song.progress}%`
      : song.download_progress != null ? T`「最高音質」のモデル（約1.8GB）をダウンロードしています… ${song.download_progress}%　初回だけです。中止しても、次は続きから取ってきます。`
      : T('分割の準備をしています。初回はモデルをダウンロードするため時間がかかります。'), [T('中止'), () => act(song.id, 'cancel?job=separate')], [T('中止して削除'), () => remove(song)]);
}

async function refresh() {
  try {
    const list = await api('');
    unavailable = list.length ? null : serverText((await api('/library', {}, '/api')).unavailable);
    songs = list;
    render(); syncBars(); syncChords(); syncLyrics(); syncTab(); syncSections(); syncMixer(); syncSetlists();
  } catch { /* 次回の更新で復帰する */ }
}
async function act(id, action) {
  try { await post(id, action); } catch (e) { alert(e.message); }
  await refresh();
}
async function remove(song) {
  if (!confirm(T`「${song.title}」と分割したステムを${WINDOWS ? T('ごみ箱') : T('ゴミ箱')}に入れますか？`)) return;
  await act(song.id, 'delete');
  loadSetlists(); // セットリストからも外れる
}

/** 「最高音質」は、使えるパソコンでだけ選択肢に足す（WebKit は option の hidden を無視するので、あとから足す）。 */
api('/models', {}, '/api').then(({ models }) => {
  if (models.includes(BEST)) $('model').append(new Option(T('4パート（最高音質・約5倍の時間）'), BEST));
}).catch(() => { /* ほかの分け方は使える */ });
$('model').onchange = () => setText('model-note', $('model').value === BEST
  ? T('メモリを約11GB使うので、ほかの重いアプリは閉じてください。4分の曲で約3分かかります（M5 の Mac の場合）。初めて使うときは、モデル（約1.8GB）をダウンロードします。') : '');

const PROTECTED = /\.(m4p|aax?)$/i; // 著作権保護（DRM）付きの形式

/** files: 追加するもの [{ name, add(model) }]。add は曲を作って返す。 */
async function addSongs(files) {
  const model = $('model').value, failed = [];
  let first = true;
  adding += 1;
  for (const [i, file] of files.entries()) {
    notice = T`「${file.name}」を追加しています…${files.length > 1 ? T`（${i + 1} / ${files.length}）` : ''}`; render();
    try {
      const song = await file.add(model);
      if (first) selected = song.id; // まとめて追加したときは、先に分割が始まる1曲目を選ぶ
      first = false;
    } catch (e) { failed.push(T`「${file.name}」: ${e.message}`); }
    notice = '';
  }
  adding -= 1;
  await refresh();
  if (failed.length) alert(T`追加できなかったファイルがあります。\n\n${listSome(failed)}`);
}
const listSome = lines => lines.slice(0, 10).join('\n') + (lines.length > 10 ? T`\nほか${lines.length - 10}個` : '');
const upload = file => ({ name: file.name, add: model => api(`?model=${model}&name=${encodeURIComponent(file.name)}`, { method: 'POST', body: file }) });

async function addFiles(files) {
  if (!files.length || !leaveTabEditor()) return; // 追加した曲を選ぶので、直している途中のタブ譜を確かめる
  // 著作権保護付きの形式は、送る前に知らせる（中身で見分けるものは、受け取ったあとにサーバーが断る）
  const locked = files.filter(f => PROTECTED.test(f.name));
  if (locked.length) {
    alert(T`次のファイルは著作権保護（DRM）付きなので、分割できません。CDから取り込んだ曲や、保護のない形式で購入した曲（iTunes Storeの.m4aなど）を使ってください。\n\n${listSome(locked.map(f => T`「${f.name}」`))}`);
  }
  await addSongs(files.filter(f => !PROTECTED.test(f.name)).map(upload));
}

/** フォルダの中のファイル（相対パス）から、追加する曲を選ぶ。 */
function folderSongs(paths) {
  const dir = path => path.slice(0, path.lastIndexOf('/') + 1);
  // このアプリのライブラリが中にあると、分割済みのステムまで追加してしまうので、曲のフォルダ（meta.json と source.* がある）を除く
  const meta = new Set(paths.filter(p => /(^|\/)meta\.json$/.test(p)).map(dir));
  const stored = new Set(paths.filter(p => /(^|\/)source\.[^/]*$/.test(p)).map(dir).filter(d => meta.has(d)));
  const inLibrary = path => {
    for (let i = path.lastIndexOf('/'); i >= 0; i = i ? path.lastIndexOf('/', i - 1) : -1) if (stored.has(path.slice(0, i + 1))) return true;
    return stored.has('');
  };
  const usable = paths.filter(p => !/(^|\/)\./.test(p) && !inLibrary(p));
  const order = new Intl.Collator('ja', { numeric: true }); // 「2」を「10」より先にする
  return {
    songs: usable.filter(p => /\.(mp3|wav|m4a|flac|aac|ogg|opus|aiff?|wma)$/i.test(p)).sort(order.compare),
    locked: usable.filter(p => PROTECTED.test(p)).length,
  };
}

/** フォルダの中の曲を、数を確かめてからまとめて追加する。files: [{ path, name, add(model) }] */
async function addFolder(name, files) {
  const { songs: paths, locked } = folderSongs(files.map(f => f.path));
  const note = locked ? T`\n\n著作権保護（DRM）付きの${locked}個は、分割できないので追加しません。` : '';
  if (!paths.length) return alert(T`「${name}」の中に、追加できる曲がありません。${note}`);
  if (!confirm(T`「${name}」の中の${paths.length}曲を追加しますか？${paths.length > 1 ? T('1曲ずつ順番に分割します。') : ''}${note}`) || !leaveTabEditor()) return;
  const byPath = new Map(files.map(f => [f.path, f]));
  await addSongs(paths.map(p => byPath.get(p)));
}

async function chooseFolder() {
  $('add-folder').disabled = true;
  adding += 1;
  try {
    const { can_choose: native, folder } = await api('/choose', { method: 'POST' }, '/api/folder');
    if (!native) return $('folder').click(); // ブラウザで開いているとき
    if (folder) {
      await addFolder(folder.name, folder.files.map(path => ({
        path, name: path.split('/').pop(),
        add: model => api('/add', { method: 'POST', body: JSON.stringify({ path, model }) }, '/api/folder'),
      })));
    }
  } catch (e) { alert(T`フォルダを開けませんでした: ${e.message}`); } finally { $('add-folder').disabled = false; adding -= 1; }
}

/** ドロップされたフォルダの中のファイルを、サブフォルダも含めて集める。 */
async function readFolder(entry, prefix = '') {
  const reader = entry.createReader(), files = [];
  for (;;) { // 1回で全部は返らないので、空になるまで読む
    const entries = await new Promise((resolve, reject) => { reader.readEntries(resolve, reject); });
    if (!entries.length) return files;
    for (const child of entries) {
      if (child.name.startsWith('.')) continue;
      const path = prefix + child.name;
      if (child.isDirectory) files.push(...await readFolder(child, `${path}/`));
      else files.push({ path, name: child.name, add: async model => upload(await new Promise((resolve, reject) => { child.file(resolve, reject); })).add(model) });
    }
  }
}

async function addDropped(transfer) {
  // どちらもドロップの処理が終わると読めなくなるので、待つ前に取り出す
  const entries = [...transfer.items].map(item => item.webkitGetAsEntry?.()).filter(Boolean);
  const folders = entries.filter(e => e.isDirectory), names = new Set(folders.map(f => f.name));
  adding += 1;
  try {
    await addFiles([...transfer.files].filter(f => !names.has(f.name)));
    for (const folder of folders) {
      try { await addFolder(folder.name, await readFolder(folder)); } catch (e) { alert(T`「${folder.name}」を開けませんでした: ${e.message}`); }
    }
  } finally { adding -= 1; }
}

/* ---------- ステージ ----------
   ライブやリハーサル用の全画面。今と次のコード、今と次の歌詞の行を大きく出し、
   フットスイッチ（ページめくり用のペダルは ←→ や PageUp / PageDown として届く）で曲を送る。 */
const stage = { open: false, shown: null, wakeLock: null, settings: { scale: 1, show: 'both', brightness: 1 } };
try { Object.assign(stage.settings, JSON.parse(localStorage.getItem('stage') || '{}')); } catch { /* 保存できない環境 */ }
const saveStageSettings = () => { try { localStorage.setItem('stage', JSON.stringify(stage.settings)); } catch { /* 同上 */ } };

function openStage() {
  if (stage.open || !leaveTabEditor()) return;
  stage.open = true;
  stage.shown = null;
  const el = $('stage');
  el.hidden = false;
  applyStageSettings();
  el.requestFullscreen?.().catch(() => { /* 全画面にできなければ、ウィンドウいっぱいに出す */ });
  keepAwake();
  $('stage-play').focus();
  showStage();
}

function closeStage() {
  if (!stage.open) return;
  stage.open = false;
  $('stage').hidden = true;
  if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
  stage.wakeLock?.release().catch(() => {});
  stage.wakeLock = null;
  $('stage-open').focus();
}

/** 画面が暗くなったりスリープしたりしないようにする（対応している環境だけ）。 */
async function keepAwake() {
  if (!stage.open || stage.wakeLock || !navigator.wakeLock) return;
  try {
    stage.wakeLock = await navigator.wakeLock.request('screen');
    stage.wakeLock.addEventListener('release', () => { stage.wakeLock = null; });
  } catch { /* 許可されなければそのまま */ }
}

function applyStageSettings() {
  const { scale, show, brightness } = stage.settings, el = $('stage');
  el.style.setProperty('--s', scale);
  el.style.filter = brightness < 1 ? `brightness(${brightness})` : '';
  el.classList.toggle('chords-only', show === 'chords');
  el.classList.toggle('lyrics-only', show === 'lyrics');
  $('stage-show').value = show;
  $('stage-brightness').value = String(brightness);
  $('stage-smaller').disabled = scale <= 0.5;
  $('stage-larger').disabled = scale >= 2;
}

function changeStage(change) {
  Object.assign(stage.settings, change);
  stage.settings.scale = Math.round(Math.max(0.5, Math.min(2, stage.settings.scale)) * 10) / 10;
  saveStageSettings();
  applyStageSettings();
}

/** 曲を送る順。曲の一覧の並び（セットリストを選んでいれば、その並び）。 */
function stageOrder() {
  const list = visibleSongs().filter(s => s.status === 'done');
  return { list, at: list.findIndex(s => s.id === selected) };
}

function moveStageSong(direction) {
  const { list, at } = stageOrder(), next = list[at + direction];
  if (!next || !leaveTabEditor()) return;
  if (player.playing) player.toggle();
  selected = next.id;
  notice = '';
  render();
  stage.shown = null;
}

/** 今の小節と、その後の3小節のコード。 */
function stageBars() {
  const list = chords.lines.flat().filter(Boolean), now = player.position + 0.005;
  const at = Math.max(0, list.findLastIndex(bar => bar.start <= now));
  return { bar: list[at], upcoming: list.slice(at + 1, at + 4) };
}

function showStage() {
  if (!stage.open) return;
  const song = currentSong(), { list, at } = stageOrder(), ready = !!song && player.tracks.length > 0;
  const setlist = currentSetlist();
  setText('stage-list', `${setlist ? T`${setlist.name}　` : ''}${at >= 0 ? `${at + 1} / ${list.length}` : ''}`);
  setText('stage-title', song?.title ?? '');
  setText('stage-next', list[at + 1] ? T`次: ${list[at + 1].title}` : T('これが最後の曲です'));
  setText('stage-clock', new Date().toLocaleTimeString(ENGLISH ? 'en-US' : 'ja-JP', { hour: '2-digit', minute: '2-digit' }));
  setText('stage-time', ready ? `${clock(player.position)} / ${clock(player.duration)}` : '');
  setText('stage-state', !ready ? '' : player.count ? T`カウント ${player.count}` : player.playing ? T('再生中') : T('停止中'));
  setText('stage-play', player.playing ? T('停止') : T('再生'));
  $('stage-prev').disabled = at <= 0;
  $('stage-following').disabled = at < 0 || at >= list.length - 1;
  setText('stage-message', !song ? T('曲を選んでください。') : !ready ? T('ステムを読み込んでいます…') : '');

  // コード: 今の小節は大きく、今のコードを目立たせる。後の3小節は小さく
  const { bar, upcoming } = ready ? stageBars() : {};
  const now = player.position + 0.005;
  const current = bar?.parts.findLast(p => p.start <= now);
  const name = part => chordName(part.chord, chords.data.key, player.key);
  const key = `${song?.id}:${bar?.number}:${current?.start}:${player.key}:${ready}:${chords.lines.length}`;
  if (key !== stage.shown) {
    stage.shown = key;
    if (bar) {
      const number = Object.assign(document.createElement('small'), { textContent: bar.number });
      $('stage-bar').replaceChildren(number, ...bar.parts.map(part =>
        Object.assign(document.createElement('span'), { textContent: name(part), className: part === current ? 'now' : '' })));
      $('stage-upcoming').replaceChildren(...upcoming.map(next => {
        const div = document.createElement('div');
        div.append(Object.assign(document.createElement('small'), { textContent: next.number }), next.parts.map(name).join(' '));
        return div;
      }));
    } else {
      $('stage-bar').replaceChildren(Object.assign(document.createElement('small'), {
        textContent: ready ? (bars.list.length ? T('コードはまだありません') : T('小節がわからない曲です')) : '' }));
      $('stage-upcoming').replaceChildren();
    }
  }
  // 歌詞: 今の行と次の行。間奏中は今の行を薄くする
  const lines = ready ? lyrics.data?.lines ?? [] : [], i = lyricIndex(player.position);
  setText('stage-lyric-now', lines[i]?.text ?? '');
  setText('stage-lyric-next', lines[i + 1]?.text ?? (i < 0 ? lines[0]?.text ?? '' : ''));
  $('stage-lyric-now').classList.toggle('past', !!lines[i] && player.position > lines[i].end + 1);
}

/** ステージを開いている間のキー。フットスイッチで曲を送り、再生・停止する。 */
function stageKeydown(e) {
  if (!stage.open || e.metaKey || e.ctrlKey || e.altKey || e.target.tagName === 'SELECT') return;
  if (['ArrowRight', 'PageDown', 'ArrowDown'].includes(e.key)) moveStageSong(1);
  else if (['ArrowLeft', 'PageUp', 'ArrowUp'].includes(e.key)) moveStageSong(-1);
  else if (e.code === 'Space' || e.key === 'Enter') player.toggle();
  else if (e.key === 'Escape') closeStage();
  else if (e.key === '-' || e.key === '_') changeStage({ scale: stage.settings.scale - 0.1 });
  else if (e.key === '+' || e.key === '=' || e.key === ';') changeStage({ scale: stage.settings.scale + 0.1 });
  else return; // L（リピート）、K（クリック）、1〜9（保存した区間）などは、いつもの操作のまま
  e.preventDefault();
  e.stopImmediatePropagation();
}

/* ---------- 書き出し ----------
   選んだパートを、聞いているとおりに混ぜて書き出す。音は render.js（Web Worker）で再生と同じエンジンを回して作り、
   ファイルの形式への変換と保存はアプリ側（/api/export、PyAV）で行う。
   MIDI は音ではなく、採譜した音符とコードから作る（midi.js）。ミュートや音量は関係しない。 */
let exporting = null; // 書き出し中なら { worker, cancelled }

/** 鳴っているパート（ミュート・ソロを反映）。 */
function audibleTracks() {
  const solo = player.tracks.some(t => t.solo);
  return player.tracks.filter(t => !(t.mute || (solo && !t.solo)) && t.volume > 0);
}

const exportFormat = () => document.querySelector('[name=export-format]:checked').value;
// MIDI に入れられるもの。program は音色の番号（27: エレキギター、33: エレキベース、0: ピアノ。ドラムは標準のセット）。
// field と path は、採譜の結果の、曲の情報のキーと API の名前（コードは採譜がいらない）
const MIDI_PARTS = {
  drums: { label: T('ドラム'), name: 'Drums', program: 0, drums: true, field: 'drums', path: 'drums' },
  bass: { label: T('ベース'), name: 'Bass', program: 33, field: TAB_KINDS.bass.field, path: TAB_KINDS.bass.path },
  guitar: { label: T('ギター'), name: 'Guitar', program: 27, field: TAB_KINDS.guitar.field, path: TAB_KINDS.guitar.path },
  chords: { label: T('コード'), name: 'Chords', program: 0, held: true },
};
const chosenMidi = () => Object.keys(MIDI_PARTS).filter(part => $(`export-midi-${part}`).checked);

/** 選んだ形式に合わせて、音と MIDI で違う項目を出し分ける。 */
function showExportFormat() {
  const midi = exportFormat() === 'mid', audible = audibleTracks(), silent = player.tracks.filter(t => !audible.includes(t));
  const names = tracks => tracks.map(t => STEMS[t.stem][0]).join(T('・'));
  setText('export-parts', midi ? T('採譜した音符とコードを、小節とテンポを付けて保存します。ミュートや音量は関係しません。')
    : !audible.length ? T('鳴っているパートがありません。ミュートやソロを見直してください。')
      : T`${names(audible)}を、今の音量とパンで混ぜます。${silent.length ? T`（${names(silent)}は入れません）` : ''}`);
  $('export-midi').hidden = !midi;
  $('export-click-row').hidden = midi;
  $('export-start').disabled = !!exporting || !(midi ? chosenMidi() : audible).length;
}

function openExport() {
  const song = currentSong();
  if (!song || !player.tracks.length) return;
  for (const [part, { field }] of Object.entries(MIDI_PARTS)) {
    const usable = field ? song.stems.includes(part) : chords.lines.length > 0, ready = !field || song[field] === 'done';
    $(`export-midi-${part}`).disabled = !usable;
    $(`export-midi-${part}`).checked = usable && (ready || part !== 'guitar'); // ドラムとベースは、採譜していなくても入れる
    setText(`export-midi-${part}-note`, !usable ? (field ? T('（6パートで分けた曲だけ）') : T('（コードがありません）')) : ready ? '' : T('（書き出すときに採譜します）'));
  }
  const loop = player.loop;
  $('export-loop').disabled = !loop;
  if (!loop) document.querySelector('[name=export-range][value=all]').checked = true;
  setText('export-loop-text', loop ? T`（${sectionRange(loop)}）` : T('（区間を選んでいません）'));
  const changed = player.rate !== 1 || player.key !== 0;
  $('export-tempo').disabled = !changed;
  $('export-tempo').checked = changed;
  setText('export-tempo-text', changed
    ? T`今の速度（${Math.round(player.rate * 100)}%）とキー（${player.key > 0 ? '+' : ''}${player.key}）で書き出す`
    : T('速度とキーは元のまま（変えていません）'));
  $('export-click').disabled = !bars.list.length;
  $('export-click').checked = player.metronome && bars.list.length > 0;
  setText('export-progress', '');
  setText('export-error', '');
  showExportFormat();
  $('export-dialog').showModal();
}

/** 入れないパートがあれば、ファイル名に付ける「〇〇抜き」など。 */
function mixName(audible) {
  const silent = player.tracks.filter(t => !audible.includes(t));
  return !silent.length ? '' : audible.length === 1 ? T`${STEMS[audible[0].stem][0]}のみ`
    : T`${silent.map(t => STEMS[t.stem][0]).join(T('・|抜き'))}抜き`;
}

/** MIDI に入れられるものの一部だけを選んだときに、ファイル名に付ける「ギター・コード」など。 */
function midiName(chosen) {
  const all = Object.keys(MIDI_PARTS).filter(part => !$(`export-midi-${part}`).disabled);
  return chosen.length < all.length ? chosen.map(part => MIDI_PARTS[part].label).join(T('・')) : '';
}

/** ファイル名（拡張子なし）。parts は、入れたパートの説明。 */
function exportName(song, parts, rate, key, range) {
  const extra = [parts, rate !== 1 ? `${Math.round(rate * 100)}%` : '', key ? T`キー${key > 0 ? '+' : ''}${key}` : '',
    range ? sectionRange(range) : ''].filter(Boolean);
  return `${song.title}${extra.length ? T`（${extra.join(T('・'))}）` : ''}`;
}

/** 鳴っているパートを再生と同じ音に混ぜ、WAV にする。やめたときは null。 */
async function makeMix(job, song, audible, { start, end, rate, key, click }, progress) {
  // 再生用の音はエンジン側へ渡してあるので、鳴っているパートだけ読み直す
  const stems = [];
  for (const [k, track] of audible.entries()) {
    progress(T`パートを読み込んでいます…（${k + 1} / ${audible.length}）`);
    const res = await fetch(`/api/songs/${song.id}/stems/${track.stem}`);
    if (!res.ok) throw new Error(T('ステムのファイルが見つかりません'));
    const buffer = await ctx.decodeAudioData(await res.arrayBuffer());
    if (job.cancelled) return null;
    stems.push({ l: toInt16(buffer.getChannelData(0)), r: toInt16(buffer.getChannelData(buffer.numberOfChannels - 1)),
      target: track.volume, panTarget: track.pan });
  }
  const length = Math.max(...stems.map(s => s.l.length));
  const beats = click ? bars.list.flatMap(b => b.beats.map((at, i) => ({ at, number: i + 1 }))) : null;
  progress(T('音を作っています… 0%'));
  const { l, r } = await new Promise((resolve, reject) => {
    const worker = job.worker = new Worker('render.js');
    worker.onmessage = ({ data }) => {
      if (data.type === 'progress') progress(T`音を作っています… ${data.percent}%`);
      else { worker.terminate(); resolve(data); }
    };
    worker.onerror = event => { worker.terminate(); reject(new Error(event.message || T('音を作れませんでした'))); };
    worker.postMessage({ stems, onsets: findOnsets(stems, length), length, rate, semitones: key, start, end, beats,
      clickVolume: Number($('click-volume').value) }, stems.flatMap(s => [s.l.buffer, s.r.buffer]));
  });
  return wavFile(l, r);
}

/** まだ採譜していないパートを採譜し、終わるまで待つ。画面を閉じても、始めた採譜は続ける（次に使える）。 */
async function transcribePart(job, id, { label, field, path }, progress) {
  const song = () => songs.find(s => s.id === id);
  const working = () => ['queued', 'processing'].includes(song()?.[field]);
  if (song()?.[field] === 'done') return;
  if (!working()) { await api(`/${id}/${path}`, { method: 'POST' }); await refresh(); }
  while (working() && !job.cancelled) {
    progress(song()[field] === 'queued' ? T`${label}の採譜の順番を待っています…` : T`${label}の音を聞き取っています… ${song()[`${field}_progress`] ?? 0}%`);
    await new Promise(resolve => setTimeout(resolve, 300));
  }
  if (!job.cancelled && song()?.[field] !== 'done') throw new Error(T`${label}を採譜できませんでした${song()?.[`${field}_error`] ? T`（${serverText(song()[`${field}_error`])}）` : ''}`);
}

/** 選んだパートとコードから、MIDI ファイルの中身を作る。やめたときは null。 */
async function makeMidi(job, song, chosen, { start, end, duration, rate, key }, progress) {
  const options = { bars: bars.list, key: chords.data?.key, start, end, duration, rate, shift: key };
  const harmony = chosen.includes('chords') ? chordNotes(chords.lines, bars.data.beats) : [];
  const parts = [];
  for (const part of chosen) {
    const about = MIDI_PARTS[part];
    if (about.field) await transcribePart(job, song.id, about, progress);
    if (job.cancelled) return null;
    // タブ譜は、表示していない楽器のものは手元にないので、読み直す
    parts.push({ ...about, notes: about.field ? (await api(`/${song.id}/${about.path}`)).notes : harmony });
  }
  const file = midiFile({ parts, ...options });
  if (!file) throw new Error(T('選んだ範囲に、MIDI にできる音がありません'));
  return file;
}

async function startExport(e) {
  e.preventDefault();
  const song = currentSong(), audible = audibleTracks();
  const range = document.querySelector('[name=export-range]:checked').value === 'loop' ? { ...player.loop } : null;
  const format = exportFormat(), midi = format === 'mid' ? chosenMidi() : null;
  const tempo = $('export-tempo').checked, rate = tempo ? player.rate : 1, key = tempo ? player.key : 0;
  const how = { start: range?.start ?? 0, end: range?.end ?? player.duration, duration: player.duration, rate, key, click: $('export-click').checked };
  const name = exportName(song, midi ? midiName(midi) : mixName(audible), rate, key, range);
  const job = exporting = { worker: null, cancelled: false };
  $('export-start').disabled = true;
  setText('export-error', '');
  const progress = text => { if (exporting === job) setText('export-progress', text); };
  try {
    const body = await (midi ? makeMidi(job, song, midi, how, progress) : makeMix(job, song, audible, how, progress));
    if (job.cancelled) return;
    progress(T`${midi ? 'MIDI' : format.toUpperCase()} にしています…`);
    const res = await fetch(`/api/export?format=${format}&name=${encodeURIComponent(name)}&title=${encodeURIComponent(song.title)}`,
      { method: 'POST', headers: { 'X-Stem-Player': '1' }, body });
    if (job.cancelled) return;
    if (!res.ok) throw new Error(serverText((await res.json()).error) || T('書き出せませんでした'));
    if (res.headers.get('Content-Type')?.startsWith('application/json')) { // アプリの画面: 保存先を選んで保存した
      const data = await res.json();
      progress(data.cancelled ? T('保存をやめました。') : T`保存しました: ${data.saved}`);
    } else { // ブラウザで開いているとき: ダウンロードする
      const link = Object.assign(document.createElement('a'), { href: URL.createObjectURL(await res.blob()), download: `${name}.${format}` });
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 60000);
      progress(T('書き出しました（ダウンロード）。'));
    }
  } catch (error) {
    if (exporting === job) { setText('export-progress', ''); setText('export-error', error.message); }
  } finally {
    if (exporting === job) { exporting = null; showExportFormat(); }
  }
}

function cancelExport() {
  if (exporting) { exporting.cancelled = true; exporting.worker?.terminate(); exporting = null; }
  $('export-start').disabled = false;
  $('export-dialog').close();
}

/** 左右の音（-1〜1）を、44.1kHz・16bit・ステレオの WAV にする。 */
function wavFile(l, r) {
  const frames = l.length, bytes = frames * 4, view = new DataView(new ArrayBuffer(44 + bytes));
  const text = (at, s) => [...s].forEach((c, i) => view.setUint8(at + i, c.charCodeAt(0)));
  text(0, 'RIFF'); view.setUint32(4, 36 + bytes, true); text(8, 'WAVE');
  text(12, 'fmt '); view.setUint32(16, 16, true); view.setUint16(20, 1, true); view.setUint16(22, 2, true);
  view.setUint32(24, 44100, true); view.setUint32(28, 44100 * 4, true); view.setUint16(32, 4, true); view.setUint16(34, 16, true);
  text(36, 'data'); view.setUint32(40, bytes, true);
  const pcm = new Int16Array(view.buffer, 44);
  for (let i = 0; i < frames; i++) {
    pcm[2 * i] = Math.max(-32768, Math.min(32767, Math.round(l[i] * 32768)));
    pcm[2 * i + 1] = Math.max(-32768, Math.min(32767, Math.round(r[i] * 32768)));
  }
  return view.buffer;
}

/* ---------- ミキサー ---------- */
/* ---------- 印刷と PDF ----------
   コードと歌詞を、A4縦の譜面にまとめる。どの行に何を載せるかは sheet.js。
   紙と同じ大きさのページを #print-sheet（画面の外）に作り、高さを測って分ける。印刷ではこれだけを出し、見本にはその写しを出す。
   印刷の画面と PDF の保存は、アプリ側（/api/print と /api/pdf、paper.py）で行う。ブラウザで開いているときは window.print() を使う。 */
// 文字の大きさと、行の間を詰めるか。1枚に収めるときは、前から順に試す
const SHEET_SIZES = { normal: [[1]], large: [[1.25]], fit: [[1], ...[1, 0.95, 0.9, 0.85, 0.8, 0.75, 0.7, 0.65].map(scale => [scale, true])] };
const sheet = { settings: { show: 'both', size: 'normal', sections: true } };
try { Object.assign(sheet.settings, JSON.parse(localStorage.getItem('print') || '{}')); } catch { /* 保存できない環境 */ }

const element = (tag, className, ...children) => {
  const el = document.createElement(tag);
  el.className = className;
  el.append(...children);
  return el;
};

/** 譜面にできるもの（コードか歌詞）があるときだけ、ボタンを押せるようにする。 */
function showPrintButton() {
  $('print').disabled = !chords.lines.length && !lyrics.data?.lines.some(l => l.text.trim());
}

/** 小節の線は下の歌詞まで通さず、コードの行だけに引く。小節番号は、行の頭の左に出す。 */
function makeScoreRow({ bars: line, labels, words }) {
  const row = element('div', 'sheet-row'), { number } = line.find(Boolean); // 1小節目より前の番号は、紙には出さない
  const cell = (className, col, span, ...children) => {
    const el = element('div', className, ...children);
    el.style.gridColumn = `${col + 1} / span ${span}`;
    return el;
  };
  row.append(element('small', 'sheet-number', number > 0 ? String(number) : ''));
  row.append(...labels.map(({ col, text }) => cell('sheet-label', col, 4 - col, element('span', '', text))));
  row.append(...line.map((bar, col) => cell(`sheet-bar${bar ? '' : ' none'}`, col, 1, ...(bar?.parts ?? []).map(part => {
    const name = element('span', '', chordName(part.chord, chords.data.key, player.key));
    name.style.flexGrow = part.last - part.first + 1;
    return name;
  }))));
  row.append(...words.map(({ col, span, line: at, texts }) => {
    const el = cell('sheet-words', col, span, ...texts.map(text => element('div', '', text)));
    el.style.gridRow = 3 + at;
    return el;
  }));
  return row;
}

function makeLyricRow({ text, label, gap }) {
  const row = element('div', `sheet-line${gap ? ' gap' : ''}`);
  if (label) row.append(element('div', 'sheet-label', element('span', '', label)));
  row.append(text);
  return row;
}

/** 譜面を作り、{ pages, scale } を返す。sizes の順に試して、はじめて1枚に収まった大きさにする。収まらなければ最初の大きさにする。 */
function layoutSheet(rows, sizes) {
  const song = currentSong(), root = $('print-sheet');
  const about = [songKeyText(chords.data?.key, player.key, chords.data?.key_edited), bars.bpm ? T`約${Math.round(bars.bpm)} BPM` : ''];
  if (!chords.data?.key && player.key) about[0] = T`キー: 元から ${$('key-value').textContent}`;
  const makePage = first => {
    const head = first ? element('header', 'sheet-head', element('div', '', element('h1', '', song.title), song.artist || ''),
      element('div', 'sheet-about', ...about.filter(Boolean).map(text => element('span', '', text))))
      : element('header', 'sheet-head next', [song.title, song.artist].filter(Boolean).join(' / '));
    return element('section', 'sheet-page', head, element('div', 'sheet-body'), element('footer', ''));
  };
  const elements = rows.map(row => 'bars' in row ? makeScoreRow(row) : makeLyricRow(row));
  const measure = ([scale, tight = false]) => {
    const pages = [makePage(true), makePage(false)], bodies = pages.map(page => page.querySelector('.sheet-body'));
    root.style.setProperty('--size', scale);
    for (const el of elements) el.classList.toggle('tight', tight);
    root.replaceChildren(...pages);
    const room = bodies.map(body => body.getBoundingClientRect().height);
    bodies[0].append(...elements);
    for (const bar of root.querySelectorAll('.sheet-bar')) { // コードの多い小節は、入りきるまで文字を縮める
      bar.style.fontSize = '';
      const names = [...bar.children].reduce((sum, name) => sum + name.scrollWidth, 0), width = bar.clientWidth;
      if (names > width) bar.style.fontSize = `${width / names * 0.98}em`;
    }
    return splitPages(elements.map(el => el.getBoundingClientRect().height), ...room);
  };
  let size = sizes[0], pages;
  for (size of sizes) if ((pages = measure(size)).length === 1) break;
  if (pages.length > 1 && size !== sizes[0]) pages = measure(size = sizes[0]);
  root.replaceChildren(...pages.map(([from, to], i) => {
    const page = makePage(i === 0);
    page.querySelector('.sheet-body').append(...elements.slice(from, to));
    if (pages.length > 1) page.querySelector('footer').textContent = `${i + 1} / ${pages.length}`;
    return page;
  }));
  return { pages: pages.length, scale: size[0] };
}

function showSheet() {
  const { show, size, sections: named } = sheet.settings;
  const sung = lyrics.data?.lines ?? [], hasLyrics = sung.some(l => l.text.trim()), list = sections.list ?? [];
  const content = sheetContent(show, chords.lines.length > 0, hasLyrics);
  $('print-show').value = content;
  $('print-show').disabled = !chords.lines.length || !hasLyrics;
  $('print-size').value = size;
  $('print-sections').checked = named;
  $('print-sections-row').hidden = !list.length;
  const { pages, scale } = layoutSheet(sheetRows({ show, lines: chords.lines, lyrics: sung, sections: named ? list : [] }), SHEET_SIZES[size]);
  setText('print-pages', T`A4 縦・${pages}枚${scale < 1 ? T`（文字は標準の${Math.round(scale * 100)}%）` : ''}`);
  setText('print-note', [
    size === 'fit' && pages > 1 ? T('これ以上小さくすると読みにくいので、標準の大きさで分けました。') : '',
    chords.lines.length && !hasLyrics ? T('歌詞のない曲なので、コードだけを載せます。') : !chords.lines.length ? T('コードのない曲なので、歌詞だけを載せます。') : '',
    content !== 'lyrics' && player.key ? T`キーを変えているので（${$('key-value').textContent}）、変えたキーのコード名で載せます。` : '',
  ].filter(Boolean).join(''));
  $('print-preview').replaceChildren(...[...$('print-sheet').children].map(page => element('div', 'paper', page.cloneNode(true))));
  $('print-preview').style.setProperty('--size', scale);
  scalePreview();
}

/** 見本を、欄の幅に合わせて縮める。 */
function scalePreview() {
  const page = $('print-sheet').firstElementChild;
  if (page) $('print-preview').style.setProperty('--zoom', Math.min(1, ($('print-preview').clientWidth - 40) / page.offsetWidth));
}

function openPrint() {
  if ($('print').disabled) return;
  setText('print-error', '');
  $('print-dialog').showModal();
  showSheet();
}

function changeSheet(change) {
  Object.assign(sheet.settings, change);
  try { localStorage.setItem('print', JSON.stringify(sheet.settings)); } catch { /* 同上 */ }
  showSheet();
}

/** 印刷の画面を出すか、PDF に保存する（path は /print か /pdf）。題名は、印刷の画面から PDF に保存するときのファイル名になる。 */
async function printSheet(path) {
  const { title } = currentSong(), content = $('print-show').value;
  const name = `${title}${player.key && content !== 'lyrics' ? T`（キー${$('key-value').textContent}）` : ''}`;
  setText('print-error', '');
  $('print-start').disabled = $('print-pdf').disabled = true;
  document.title = name;
  try {
    const { browser, saved } = await api(`${path}?${new URLSearchParams({ name })}`, { method: 'POST' }, '/api');
    if (browser) print();
    if (saved) $('print-dialog').close();
  } catch (e) {
    setText('print-error', e.message);
  } finally {
    $('print-start').disabled = $('print-pdf').disabled = false;
  }
}

function closePrint() {
  if ($('print-dialog').open) return; // 閉じた知らせは遅れて届くので、もう開き直している
  $('print-sheet').replaceChildren();
  $('print-preview').replaceChildren();
  document.title = 'Stem Player';
}

async function load(song) {
  const key = shown;
  say(T('ステムを読み込んでいます…'));
  const stems = [];
  let saved = null, mixerError = '';
  try {
    player.node = (await engineReady).port;
    await mixer.queue; // 同じ曲を開き直したとき、保存が終わってから読む
    try { ({ mixer: saved, error: mixerError = '' } = await api(`/${song.id}/mixer`)); } catch { /* 初期値で開く */ }
    for (const stem of song.stems) { // 1つずつ展開し、メモリの山を小さくする
      const res = await fetch(`/api/songs/${song.id}/stems/${stem}`);
      if (!res.ok) throw new Error(T('ステムのファイルが見つかりません'));
      const buffer = await ctx.decodeAudioData(await res.arrayBuffer());
      if (shown !== key) return; // 読み込み中に別の曲が選ばれた
      stems.push({ l: toInt16(buffer.getChannelData(0)), r: toInt16(buffer.getChannelData(buffer.numberOfChannels - 1)) });
    }
  } catch (e) {
    if (shown === key) say(T`読み込めませんでした: ${e.message}`, [T('削除'), () => remove(song)]);
    return;
  }
  $('message').replaceChildren();
  $('title').textContent = song.title;
  const length = Math.max(...stems.map(s => s.l.length));
  player.duration = length / ctx.sampleRate;
  laneEvents.abort();
  laneEvents = new AbortController();
  player.tracks = song.stems.map((stem, i) => makeTrack(stem, { l: findPeaks(stems[i].l), r: findPeaks(stems[i].r) }, song.id));
  player.send('load', { stems, onsets: findOnsets(stems, length), length }, stems.flatMap(s => [s.l.buffer, s.r.buffer]));
  player.sendMetronome(); // 読み込むとエンジンの拍は消えるので送り直す
  $('lanes').replaceChildren($('playhead'), $('region'), makeRuler(), ...inStemOrder(player.tracks, song.stem_order).map(t => t.lane));
  Object.assign(sections, { songId: null, error: '' });
  syncSections();
  $('mixer').hidden = false;
  restoreMixer(saved);
  mixer.song = { id: song.id, saved: mixerState(), sent: mixerState() }; // ここから先の変更を保存する
  showMixerError(mixer.song, serverText(mixerError));
  bars.songId = null;
  syncBars();
  chords.songId = null;
  syncChords();
  lyrics.songId = null;
  syncLyrics();
  tab.songId = null;
  syncTab();
  drawAll();
}

// ステムは16bitなので、Int16で持てば音質はそのままでメモリが半分になる
function toInt16(samples) {
  const out = new Int16Array(samples.length);
  for (let i = 0; i < out.length; i++) out[i] = Math.max(-32768, Math.min(32767, Math.round(samples[i] * 32768)));
  return out;
}

function findPeaks(samples) {
  const peaks = new Float32Array(Math.ceil(samples.length / 256));
  for (let i = 0; i < samples.length; i++) peaks[i >> 8] = Math.max(peaks[i >> 8], Math.abs(samples[i]) / 32768);
  return peaks;
}

/** パンの表示。-1〜1を L100〜C〜R100 にする。 */
const panLabel = pan => Math.abs(pan) < 0.005 ? 'C' : `${pan < 0 ? 'L' : 'R'}${Math.round(Math.abs(pan) * 100)}`;

/* ---------- パートの並べ替え ----------
   並べ替えるのは画面のレーンだけ。player.tracks は音声側（engine.js）と同じ順のままにする。並びは曲ごとに保存する。 */
/** 曲に保存した順に並べる。保存した順にないパートは、元の順のまま後ろに置く。 */
function inStemOrder(tracks, order) {
  const rank = t => { const i = (order ?? []).indexOf(t.stem); return i < 0 ? tracks.length : i; };
  return [...tracks].sort((a, b) => rank(a) - rank(b));
}

const laneList = () => [...$('lanes').querySelectorAll('.lane')];

/** 今のレーンの並びを、その曲に保存する。 */
async function saveStemOrder(songId) {
  const song = songs.find(s => s.id === songId), order = laneList().map(l => l.dataset.stem);
  if (!song || order.join() === (song.stem_order ?? song.stems).join()) return;
  song.stem_order = order;
  try { await api(`/${songId}/stem-order`, { method: 'POST', body: JSON.stringify({ stems: order }) }); } catch (e) { alert(e.message); }
}

/** 隣のレーンと入れ替える（step: -1 で上、1 で下）。動かすのは隣の方なので、lane のフォーカスやドラッグは続く。 */
function swapLane(lane, step) {
  const other = step < 0 ? lane.previousElementSibling : lane.nextElementSibling;
  if (!other?.classList.contains('lane')) return false;
  if (step < 0) lane.after(other); else lane.before(other);
  if (!matchMedia('(prefers-reduced-motion: reduce)').matches) {
    other.animate([{ translate: `0 ${step * lane.offsetHeight}px` }, { translate: '0 0' }], { duration: 140, easing: 'ease-out' });
  }
  return true;
}

function makeLaneDraggable(lane, songId) {
  const head = lane.querySelector('.lane-head'), box = $('lanes');
  let drag = null; // { id, startY, y, grab, before, moving }
  const slotTop = l => box.getBoundingClientRect().top + box.clientTop + l.offsetTop - box.scrollTop;
  const follow = () => {
    if (!drag?.moving) return;
    if (!lane.isConnected) { drag = null; return; } // ドラッグ中に曲が切り替わった
    const view = box.getBoundingClientRect(), edge = 40;
    if (drag.y < view.top + edge) box.scrollTop -= 8;
    else if (drag.y > view.bottom - edge) box.scrollTop += 8;
    const top = drag.y - drag.grab;
    while (top - slotTop(lane) > lane.offsetHeight / 2 && swapLane(lane, 1));
    while (top - slotTop(lane) < -lane.offsetHeight / 2 && swapLane(lane, -1));
    const lanes = laneList();
    const y = Math.max(slotTop(lanes[0]), Math.min(slotTop(lanes.at(-1)), top)) - slotTop(lane); // 端からはみ出さない
    lane.style.translate = `0 ${y}px`;
    requestAnimationFrame(follow);
  };
  const finish = keep => {
    if (!drag) return;
    const { moving, before } = drag;
    drag = null;
    if (!moving) return;
    lane.classList.remove('dragging');
    lane.style.translate = '';
    if (!lane.isConnected) return;
    if (keep) saveStemOrder(songId); else box.append(...before);
  };
  head.onpointerdown = e => {
    if (e.button !== 0 || e.target.closest('.toggle')) return;
    head.setPointerCapture(e.pointerId);
    drag = { id: e.pointerId, startY: e.clientY, y: e.clientY, grab: e.clientY - slotTop(lane), before: laneList(), moving: false };
  };
  head.onpointermove = e => {
    if (drag?.id !== e.pointerId) return;
    drag.y = e.clientY;
    if (drag.moving || Math.abs(e.clientY - drag.startY) < 4) return;
    drag.moving = true;
    lane.classList.add('dragging');
    follow();
  };
  head.onpointerup = () => finish(true);
  head.onpointercancel = () => finish(false);
  addEventListener('keydown', e => { // Esc で元の並びに戻す
    if (e.key === 'Escape' && drag?.moving) { e.preventDefault(); finish(false); }
  }, { signal: laneEvents.signal });
  lane.querySelector('.grip').onkeydown = e => {
    if ((e.key !== 'ArrowUp' && e.key !== 'ArrowDown') || drag) return;
    e.preventDefault();
    if (!swapLane(lane, e.key === 'ArrowUp' ? -1 : 1)) return;
    lane.scrollIntoView({ block: 'nearest' });
    saveStemOrder(songId);
  };
}

let laneEvents = new AbortController(); // 曲を開き直したら、前の曲のレーンの受け取りをやめる

function makeTrack(stem, peaks, songId) {
  const [label, color] = STEMS[stem];
  const lane = document.createElement('div');
  lane.className = 'lane';
  lane.style.setProperty('--c', color);
  lane.innerHTML = `<div class="strip"><div class="lane-head" title="${T('ドラッグで並べ替え')}">
    <button class="grip" aria-label="${T`${label}を並べ替え（上下の矢印キーで移動）`}" title="${T('ドラッグで並べ替え（↑↓ キーでも動かせます）')}"></button><strong>${label}</strong>
    <button class="toggle mute" aria-pressed="false" aria-label="${T`${label}をミュート`}" title="${T('ミュート')}">M</button>
    <button class="toggle solo" aria-pressed="false" aria-label="${T`${label}をソロ`}" title="${T('ソロ')}">S</button></div>
    <input class="volume" type="range" min="0" max="1" step="0.01" value="1" aria-label="${T`${label}の音量`}" title="${T('音量。ダブルクリックで元に戻す')}">
    <div class="pan"><input type="range" min="-1" max="1" step="0.05" value="0" aria-label="${T`${label}のパン`}" title="${T('パン（左右の位置）。ダブルクリックで中央に戻す')}">
    <button class="pan-value" title="${T('クリックで中央に戻す')}">C</button></div></div>
    <div class="wave"><canvas></canvas></div>`;
  const track = { stem, peaks, lane, color, volume: 1, pan: 0, mute: false, solo: false };
  for (const kind of ['mute', 'solo']) {
    const button = lane.querySelector('.' + kind);
    button.onclick = () => { track[kind] = !track[kind]; button.setAttribute('aria-pressed', track[kind]); player.mix(); };
  }
  const volume = lane.querySelector('.volume');
  volume.oninput = () => { track.volume = +volume.value; player.mix(); };
  volume.ondblclick = () => { volume.value = 1; volume.oninput(); };
  const pan = lane.querySelector('.pan input'), panValue = lane.querySelector('.pan-value');
  const showPan = value => {
    track.pan = value;
    pan.value = value;
    panValue.textContent = panLabel(value);
    pan.setAttribute('aria-valuetext', panValue.textContent);
  };
  const setPan = value => { showPan(value); player.mix(); };
  /** 保存した設定に戻す（音への反映は、読み込みの最後にまとめて行う）。 */
  track.restore = saved => {
    volume.value = track.volume = saved.volume;
    showPan(saved.pan);
    track.mute = saved.mute;
    lane.querySelector('.mute').setAttribute('aria-pressed', saved.mute);
  };
  pan.oninput = () => setPan(+pan.value);
  pan.ondblclick = panValue.onclick = () => setPan(0);
  lane.dataset.stem = stem;
  makeLaneDraggable(lane, songId);
  const wave = lane.querySelector('.wave');
  const seek = e => {
    const box = wave.getBoundingClientRect();
    player.seek((e.clientX - box.left) / box.width * player.duration);
  };
  wave.onpointerdown = e => { if (e.button === 0) { wave.setPointerCapture(e.pointerId); seek(e); } };
  wave.onpointermove = e => { if (wave.hasPointerCapture(e.pointerId)) seek(e); };
  return track;
}

function drawAll() {
  drawRuler();
  for (const { peaks, lane, color } of player.tracks) {
    const canvas = lane.querySelector('canvas'), scale = devicePixelRatio;
    const w = canvas.width = Math.round(canvas.clientWidth * scale), h = canvas.height = Math.round(canvas.clientHeight * scale);
    const g = canvas.getContext('2d'), step = player.duration * ctx.sampleRate / 256 / w;
    // 中央線を共有し、左チャンネルは上向き、右チャンネルは下向きに描いて1つの波形に見せる
    const half = Math.round(h / 2);
    for (const [channel, up] of [[peaks.l, true], [peaks.r, false]]) {
      g.fillStyle = color;
      for (let x = 0; x < w; x++) {
        let peak = 0;
        const end = Math.min(channel.length, (x + 1) * step);
        for (let i = Math.floor(x * step); i < end; i++) peak = Math.max(peak, channel[i]);
        const bar = Math.max(scale / 2, peak * half * 0.94);
        g.fillRect(x, up ? half - bar : half, 1, bar);
      }
    }
    g.font = `${10 * scale}px -apple-system, sans-serif`;
    g.fillStyle = '#c3cad1b0';
    g.fillText('L', 4 * scale, 12 * scale);
    g.fillText('R', 4 * scale, h - 5 * scale);
    g.fillStyle = '#ffffff2e';
    for (const bar of markedBars(canvas.clientWidth)) g.fillRect(Math.round(bar.beats[0] / player.duration * w), 0, scale, h);
  }
}

function frame() {
  if (player.tracks.length) {
    const wave = player.tracks[0].lane.querySelector('.wave');
    const ratio = player.duration ? player.position / player.duration : 0;
    $('playhead').style.transform = `translateX(${ratio * wave.clientWidth}px)`;
    setText('time-now', clock(player.position));
    setText('time-total', clock(player.duration));
    if (bars.list.length) {
      const now = player.position, bar = barAt(now);
      setText('bar', bar ? String(bar.number) : '–');
      setText('beat', player.count ? T`カウント ${player.count}` : bar ? T`${bar.beats.findLastIndex(t => t <= now + 0.005) + 1}拍目` : '');
    }
    setText('play', player.playing ? T('一時停止') : T('再生')); // 画面にはアイコンで出し、文字は読み上げに使う
    $('play').classList.toggle('playing', player.playing);
    showChords();
    showLyrics();
    drawTab();
  }
  showStage();
  requestAnimationFrame(frame);
}

/* ---------- 操作 ---------- */
$('play').onclick = () => player.toggle();
$('rewind').onclick = () => player.back(0);
$('master').oninput = e => master.gain.setTargetAtTime(+e.target.value, ctx.currentTime, 0.01);
$('count-in').onclick = toggleCountIn;
$('loop-count').onclick = toggleLoopCount;
// 音量のつまみの左側を塗る（標準の見た目を使わないので、割合をCSSへ渡す）
for (const id of ['master', 'click-volume']) {
  const input = $(id), fill = () => input.style.setProperty('--fill', (input.value - input.min) / (input.max - input.min));
  input.addEventListener('input', fill);
  fill();
}
$('export').onclick = openExport;
$('print').onclick = openPrint;
$('print-show').onchange = () => changeSheet({ show: $('print-show').value });
$('print-size').onchange = () => changeSheet({ size: $('print-size').value });
$('print-sections').onchange = () => changeSheet({ sections: $('print-sections').checked });
$('print-form').onsubmit = e => { e.preventDefault(); printSheet('/print'); };
$('print-pdf').onclick = () => printSheet('/pdf');
$('print-close').onclick = () => $('print-dialog').close();
$('print-dialog').addEventListener('close', closePrint); // Esc で閉じたときも
addEventListener('resize', scalePreview);
$('stage-open').onclick = openStage;
$('stage-close').onclick = closeStage;
$('stage-prev').onclick = () => moveStageSong(-1);
$('stage-following').onclick = () => moveStageSong(1);
$('stage-play').onclick = () => player.toggle();
$('stage-smaller').onclick = () => changeStage({ scale: stage.settings.scale - 0.1 });
$('stage-larger').onclick = () => changeStage({ scale: stage.settings.scale + 0.1 });
// 選んだら選択から離れ、フットスイッチの←→が選択の操作にならないようにする
$('stage-show').onchange = () => { changeStage({ show: $('stage-show').value }); $('stage-show').blur(); };
$('stage-brightness').onchange = () => { changeStage({ brightness: Number($('stage-brightness').value) }); $('stage-brightness').blur(); };
addEventListener('keydown', stageKeydown, true); // いつものキー操作より先に受け取る
document.addEventListener('fullscreenchange', () => { if (!document.fullscreenElement) closeStage(); }); // Esc で全画面をやめたとき
document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible') keepAwake(); });
$('export-form').onsubmit = startExport;
$('export-form').onchange = showExportFormat;
$('export-cancel').onclick = cancelExport;
$('export-dialog').oncancel = e => { e.preventDefault(); cancelExport(); };
$('section').onchange = () => {
  const value = $('section').value;
  if (value === 'save') addSection();
  else if (value === 'manage') openSections();
  else if (value) applySection(Number(value));
  showLoop(); // 選択の表示を、今の区間に合わせて戻す
};
$('sections-close').onclick = () => $('sections-dialog').close();
$('metronome').onclick = toggleMetronome;
$('click-volume').oninput = () => player.setClickVolume(Number($('click-volume').value));
$('loop').onclick = toggleLoop;
for (const id of ['loop-from', 'loop-to']) $(id).onchange = () => typeLoop(id);
$('speed').oninput = e => { player.setRate(+e.target.value / 100); showTempo(); };
$('speed-value').onclick = () => { player.setRate(1); showTempo(); };
$('key-down').onclick = () => changeKey(player.key - 1);
$('key-up').onclick = () => changeKey(player.key + 1);
$('key-value').onclick = () => changeKey(0);
$('analyze').onclick = () => act(selected, 'analyze');
$('set-first').onclick = () => adjustBars(player.position, currentSong().bar_scale);
$('scale').onchange = e => adjustBars(currentSong().first_beat, +e.target.value);
$('reset-bars').onclick = () => adjustBars(null, 1);
$('chords-retry').onclick = () => act(selected, 'analyze-chords');
$('chord-edit').onclick = openChordEdit;
$('chord-form').onsubmit = e => { e.preventDefault(); saveChord('set'); };
$('chord-reset').onclick = () => saveChord('reset');
$('chord-cancel').onclick = () => $('chord-dialog').close();
for (const [label, minor] of [[T('メジャー'), 0], [T('マイナー'), 1]]) {
  const group = Object.assign(document.createElement('optgroup'), { label });
  for (let root = 0; root < 12; root++) group.append(new Option(songKeyName({ root, minor: !!minor }), `${root}:${minor}`));
  $('song-key-select').append(group);
}
$('song-key').onclick = openKeyEdit;
$('key-form').onsubmit = e => { e.preventDefault(); saveKey('set'); };
$('song-key-reset').onclick = () => saveKey('reset');
$('song-key-cancel').onclick = () => $('key-dialog').close();
$('transcribe').onclick = transcribe;
$('lyrics-toggle').onclick = () => { lyrics.hidden = !lyrics.hidden; syncLyrics(); };
$('lyrics-retry').onclick = transcribe;
$('lyrics-stop').onclick = () => act(selected, 'cancel?job=lyrics');
$('lyrics-redo').onclick = () => { $('lyrics-dialog').close(); transcribe(); };
$('lyrics-edit').onclick = () => editLyrics();
$('lyrics-add').onclick = addLyricLine;
$('lyrics-paste').onclick = $('lyrics-paste-again').onclick = openPaste;
$('paste-form').onsubmit = e => { e.preventDefault(); applyPaste(); };
$('paste-cancel').onclick = () => $('paste-dialog').close();
$('lyrics-save').onclick = saveLyrics;
$('lyrics-revert').onclick = revertLyrics;
$('lyrics-cancel').onclick = () => { if (leaveLyricsEditor()) $('lyrics-dialog').close(); };
// Escキーで閉じるときも、直している途中なら確かめる
$('lyrics-dialog').oncancel = e => { if (!leaveLyricsEditor()) e.preventDefault(); };
$('lyrics-all').onclick = openLyrics;
$('lyrics-close').onclick = () => $('lyrics-dialog').close();
for (const id of ['lyric-now', 'lyric-next']) {
  const index = () => lyricIndex(player.position) + (id === 'lyric-next');
  $(id).onclick = () => {
    const line = lyrics.data?.lines[index()];
    if (line) player.seek(line.start);
  };
  // ダブルクリックの前の2回のクリックで、その行の頭へ移動している
  $(id).ondblclick = () => { if (lyrics.data) { const k = lyricIndex(player.position); openLyrics(); editLyrics(k); } };
}
$('tab-start').onclick = startTab;
$('tab-retry').onclick = startTab;
$('tab-redo').onclick = startTab;
$('tab-toggle').onclick = () => { tab.open = $('tab').hidden; syncTab(); };
$('tab-guitar').onclick = () => chooseTab('guitar');
$('tab-bass').onclick = () => chooseTab('bass');
$('tab-staff').onpointerdown = e => {
  if (!tab.page) return;
  if (tab.editing) { // 音を選ぶ。空いた所なら、選ぶのをやめてその位置へ移動する
    const hit = tabNoteAt(e);
    selectTabNote(hit.note);
    if (!hit.note) player.seek(hit.time);
    return;
  }
  const box = $('tab-staff').getBoundingClientRect();
  player.seek(tabScale(box.width, box.height, tab.page, 2).time(e.clientX - box.left));
};
$('tab-staff').ondblclick = e => {
  if (!tab.editing) return;
  const hit = tabNoteAt(e);
  if (!hit.note) addTabNote(hit.time, hit.string);
};
$('tab-staff').onkeydown = tabKeydown;
$('tab-edit').onclick = startTabEdit;
$('tab-tuning').onchange = retuneTab;
$('tab-capo').onchange = retuneTab;
$('tab-save').onclick = saveTab;
$('tab-cancel').onclick = () => { if (leaveTabEditor()) $('tab-edit').focus(); };
$('tab-revert').onclick = revertTab;
$('tab-add').onclick = () => addTabNote(player.position, tab.editing.selected?.string ?? 1);
$('tab-delete').onclick = deleteTabNote;
$('tab-undo').onclick = undoTab;
$('tab-prev').onclick = () => turnTabPage(-1);
$('tab-next').onclick = () => turnTabPage(1);
$('settings').onclick = openSettings;
$('update-open').onclick = openUpdate;
$('update-skip').onclick = async () => {
  try { await updateAction('skip', { version: update.latest }); } catch (e) { alert(e.message); }
  syncUpdate();
};
$('settings-update').onchange = async () => {
  try { await updateAction('enable', { on: $('settings-update').checked }); } catch (e) { setText('settings-error', e.message); }
  syncUpdate();
};
$('settings-language').onchange = () => changeLanguage($('settings-language').value);
$('settings-cancel').onclick = () => $('settings-dialog').close();
$('share-open').onclick = openShare;
$('share-about').onclick = () => api('/about', { method: 'POST' }, '/api/share').catch(e => setText('settings-error', e.message));
$('share-close').onclick = () => $('share-dialog').close();
$('share-dialog').addEventListener('close', stopShare); // Esc で閉じたときも
$('settings-apply').onclick = () => changeLibrary($('settings-path').value);
$('settings-default').onclick = () => changeLibrary(settingsInfo.default);
$('rename').onclick = fromSongMenu(renameSong);
$('song-setlists').onclick = fromSongMenu(openSongSetlists);
$('reveal').onclick = fromSongMenu(song => act(song.id, 'reveal'));
$('delete').onclick = fromSongMenu(remove);
$('song-menu').onkeydown = e => {
  const items = [...$('song-menu').querySelectorAll('button:not(:disabled)')], i = items.indexOf(document.activeElement);
  if (e.key === 'ArrowDown') items[(i + 1) % items.length].focus();
  else if (e.key === 'ArrowUp') items.at(i <= 0 ? -1 : i - 1).focus();
  else if (e.key === 'Escape' || e.key === 'Tab') closeSongMenu(true);
  else return;
  e.preventDefault();
};
addEventListener('pointerdown', e => { if (!e.target.closest('#song-menu, [data-tool="more"]')) closeSongMenu(); });
addEventListener('blur', () => closeSongMenu());
addEventListener('resize', () => closeSongMenu());
$('songs').onscroll = () => closeSongMenu();
$('name-cancel').onclick = () => $('name-dialog').close();
$('setlists-close').onclick = () => $('setlists-dialog').close();
$('setlist').onchange = () => { library.setlist = $('setlist').value; showSetlists(); };
$('setlist-new').onclick = () => newSetlist();
$('setlist-rename').onclick = renameSetlist;
$('setlist-delete').onclick = deleteSetlist;
$('search').oninput = () => { library.search = $('search').value; renderSongs(); };
$('sort').onchange = () => { library.sort = $('sort').value; renderSongs(); };
if (WINDOWS) $('reveal').textContent = T('エクスプローラーで表示');
$('add').onclick = () => $('file').click();
$('file').onchange = e => { const files = [...e.target.files]; e.target.value = ''; addFiles(files); };
$('add-folder').onclick = chooseFolder;
$('folder').onchange = e => {
  const files = [...e.target.files]; e.target.value = '';
  if (files.length) addFolder(files[0].webkitRelativePath.split('/')[0], files.map(f => ({ ...upload(f), path: f.webkitRelativePath.split('/').slice(1).join('/') })));
};
addEventListener('keydown', e => {
  if (e.metaKey || e.ctrlKey || e.altKey || !player.tracks.length || e.target.tagName === 'SELECT' || e.target.type === 'number') return;
  if (e.target.closest('aside, #key-dialog, #name-dialog, #setlists-dialog, #settings-dialog, #sections-dialog, #export-dialog, #paste-dialog, #print-dialog')) return; // 曲の一覧や各画面の操作の邪魔をしない
  if ($('chord-dialog').open) return; // 文字入力の邪魔をしない
  // 矢印キーなどは一覧のスクロールに、文字の入力中はスペースも文字に使う
  if ($('lyrics-dialog').open && (e.code !== 'Space' || e.target.tagName === 'INPUT')) return;
  const slider = e.target.type === 'range';
  if (e.code === 'Space') player.toggle();
  else if (e.key === 'ArrowLeft' && !slider) e.shiftKey ? player.back(player.position - 5) : moveBar(-1);
  else if (e.key === 'ArrowRight' && !slider) e.shiftKey ? player.seek(player.position + 5) : moveBar(1);
  else if (e.code === 'KeyL') toggleLoop();
  else if (e.code === 'KeyC') e.shiftKey ? toggleLoopCount() : toggleCountIn();
  else if (/^Digit[1-9]$/.test(e.code) && !e.shiftKey && sections.list?.[e.code.slice(5) - 1]) applySection(e.code.slice(5) - 1);
  else if (e.code === 'KeyK') toggleMetronome();
  else if (e.key === 'Home' && !slider) player.back(0);
  else return;
  e.preventDefault();
});
// ボタンにフォーカスがあるとき、スペースのkeyupでclickも発火するのを防ぐ
addEventListener('keyup', e => {
  if (e.code === 'Space' && stage.open && e.target.tagName === 'BUTTON') return e.preventDefault(); // ステージでは、スペースは再生・停止だけ
  if (e.code === 'Space' && player.tracks.length && e.target.tagName === 'BUTTON' && !$('chord-dialog').open
    && !e.target.closest('aside, #key-dialog, #name-dialog, #setlists-dialog, #settings-dialog, #sections-dialog, #export-dialog, #paste-dialog, #print-dialog')) e.preventDefault();
});

addEventListener('pagehide', saveMixer);
addEventListener('dragover', e => { e.preventDefault(); $('drop').hidden = false; });
addEventListener('dragleave', e => { if (!e.relatedTarget) $('drop').hidden = true; });
addEventListener('drop', e => { e.preventDefault(); $('drop').hidden = true; addDropped(e.dataTransfer); });
let resizing;
// 操作欄の折り返しでも波形の高さが変わるので、ウィンドウではなく波形の領域を監視する
new ResizeObserver(() => {
  const lanes = laneList(); // 画面の並び
  const height = lanes.length ? lanes.at(-1).offsetTop + lanes.at(-1).offsetHeight + 'px' : '0';
  $('playhead').style.height = $('region').style.height = height;
  clearTimeout(resizing);
  resizing = setTimeout(drawAll, 100);
}).observe($('lanes'));

/* ---------- メニューバー（Mac と Windows） ----------
   項目は macmenu.py と winmenu.py にある。ここでは、今できるか（can）・入っているか（on）・名前（title）を答え、選ばれた操作を行う。
   なるべく画面のボタンに任せ、ボタンが押せないときはメニューも選べないようにする。 */
const canPress = id => !$(id).disabled && $(id).getClientRects().length > 0;
const press = (id, more = {}) => ({ can: () => canPress(id), run: () => $(id).click(), ...more });
const pressed = id => () => $(id).getAttribute('aria-pressed') === 'true';
const playing = run => ({ can: () => player.tracks.length > 0 && canPress('play'), run });
const withSong = (run, can = () => true) => ({ can: () => !!currentSong() && can(currentSong()), run: () => run(currentSong()) });
const changeRate = step => { player.setRate(Math.max(50, Math.min(150, Math.round(player.rate * 100) + step)) / 100); showTempo(); };
const MENU = {
  settings: press('settings'),
  add: press('add'), 'add-folder': press('add-folder'), 'setlist-new': press('setlist-new'), export: press('export'), print: press('print'),
  'check-update': { can: () => true, run: checkUpdate },
  search: { can: () => true, run: () => { $('search').focus(); $('search').select(); } },
  rename: withSong(renameSong, song => song.status === 'done' && !song.syncing),
  'song-setlists': withSong(openSongSetlists), reveal: withSong(song => act(song.id, 'reveal')), delete: withSong(remove),
  'set-first': press('set-first'), 'reset-bars': press('reset-bars'), 'chord-edit': press('chord-edit'),
  transcribe: { can: () => canPress('transcribe') || canPress('lyrics-retry'), run: transcribe },
  'lyrics-edit': { can: () => canPress('lyrics-toggle') && !!lyrics.data, run: () => { openLyrics(); editLyrics(); } },
  'tab-start': { can: () => ['tab-start', 'tab-retry', 'tab-redo'].some(canPress), run: startTab, title: () => canPress('tab-redo') ? T('採譜し直す…') : T('採譜する|メニュー') },
  'tab-edit': press('tab-edit'),
  play: { ...playing(() => player.toggle()), title: () => player.playing ? T('一時停止') : T('再生') },
  rewind: playing(() => player.back(0)),
  'bar-back': playing(() => moveBar(-1)), 'bar-forward': playing(() => moveBar(1)),
  back: playing(() => player.back(player.position - 5)), forward: playing(() => player.seek(player.position + 5)),
  loop: press('loop', { on: pressed('loop') }), 'loop-count': press('loop-count', { on: pressed('loop-count') }),
  section: { can: () => canPress('section') },
  'section-save': { can: () => canPress('section') && !!player.loop, run: addSection },
  'section-manage': { can: () => canPress('section') && sections.list?.length > 0, run: openSections },
  'count-in': press('count-in', { on: pressed('count-in') }), metronome: press('metronome', { on: pressed('metronome') }),
  slower: { can: () => canPress('speed') && player.rate > 0.5, run: () => changeRate(-5) },
  faster: { can: () => canPress('speed') && player.rate < 1.5, run: () => changeRate(5) },
  'speed-reset': { can: () => canPress('speed') && player.rate !== 1, run: () => $('speed-value').click() },
  'key-down': press('key-down'), 'key-up': press('key-up'),
  'key-reset': { can: () => canPress('key-value') && player.key !== 0, run: () => changeKey(0) },
  'lyrics-toggle': press('lyrics-toggle', { on: () => canPress('lyrics-toggle') && !lyrics.hidden }),
  'lyrics-all': { can: () => canPress('lyrics-toggle') && !!lyrics.data, run: openLyrics },
  'tab-toggle': press('tab-toggle', { on: () => canPress('tab-toggle') && !$('tab').hidden }),
  'tab-guitar': press('tab-guitar', { on: () => canPress('tab-guitar') && pressed('tab-guitar')() }),
  'tab-bass': press('tab-bass', { on: () => canPress('tab-bass') && pressed('tab-bass')() }),
  stage: { can: () => stage.open || canPress('stage-open'), on: () => stage.open, run: () => stage.open ? closeStage() : openStage() },
};
const IN_STAGE = new Set(['play', 'rewind', 'bar-back', 'bar-forward', 'back', 'forward', 'loop', 'loop-count', 'section', 'count-in', 'metronome', 'stage']);

/** 今、その操作をできるか。名前の入力などの画面を開いている間は、後ろの操作をさせない。 */
const canRun = name => !document.querySelector('dialog[open]') && (!stage.open || IN_STAGE.has(name)) && !!MENU[name].can();

function menuState() {
  const items = Object.fromEntries(Object.entries(MENU).map(([name, item]) =>
    [name, { can: canRun(name), on: !!item.on?.(), title: item.title?.() ?? '' }]));
  return { items, sections: (player.tracks.length ? sections.list ?? [] : []).map(s => ({ name: s.name, on: sameRange(s, player.loop) })) };
}

/** メニューで選ばれた操作を行う（macmenu.py・winmenu.py から呼ぶ）。 */
function runMenu(name) {
  closeSongMenu();
  const [kind, index] = name.split(':');
  if (!MENU[kind] || !canRun(kind)) return;
  if (kind === 'section') applySection(Number(index));
  else MENU[kind].run();
}

/** 押したキーの名前（「Ctrl+Shift+[」など）。Shift で変わる文字は、元のキーの名前にする。 */
function keyName(e) {
  const key = { '{': '[', '}': ']', '<': ',' }[e.key] ?? (e.key.length === 1 ? e.key.toUpperCase() : e.key);
  return [e.ctrlKey && 'Ctrl', e.shiftKey && 'Shift', e.altKey && 'Alt', key].filter(Boolean).join('+');
}

let sentMenu = null;
/** 状態が変わるたびに、メニューへ知らせる（アプリのウィンドウから、読み込み後に呼ばれる）。
    keys は、画面で受け取るショートカット（Windows。{ "Ctrl+O": "add" }）。Mac はメニューバーが受け取る。 */
function connectMenu(keys = {}) {
  if (Object.keys(keys).length) addEventListener('keydown', e => {
    const name = keys[keyName(e)];
    if (!name) return;
    e.preventDefault(); // ブラウザの操作（Ctrl+F の検索、Ctrl+N の新しいウインドウなど）をさせない
    e.stopPropagation();
    if (name.startsWith('window:')) api('/window', { method: 'POST', body: JSON.stringify({ action: name.slice(7) }) }, '/api').catch(() => {});
    else runMenu(name);
  }, true);
  setInterval(() => {
    const state = JSON.stringify(menuState());
    if (state === sentMenu) return;
    sentMenu = state;
    api('/menu', { method: 'POST', body: state }, '/api').catch(() => { sentMenu = null; }); // 次の回にもう一度送る
  }, 200);
}

try { // 言語を変えて、読み込み直したとき
  selected = sessionStorage.getItem('reopen');
  sessionStorage.removeItem('reopen');
} catch { /* 選び直してもらう */ }
refresh();
loadSetlists();
showLibraryPlace();
setInterval(refresh, 1000);
syncUpdate();
setInterval(syncUpdate, 3600 * 1000); // 開いたままでも気づけるように。実際に確かめるのは1日1回まで
frame();
