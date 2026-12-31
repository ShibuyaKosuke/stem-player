/* 再生エンジン（音声スレッドで動く）。
   全ステムを1つの再生位置から読むので、速度変更や区間リピート中もステム同士はずれない。

   速度変更は時間領域で行う。音は常に元の速さで読み（＝音程は変わらない）、本来の位置
   (ideal) との差がたまったら、波形の形が似た場所へクロスフェードで飛んで差を埋める。
   打音を二重に鳴らしたり飛ばしたりしないよう、アタックを含む範囲では飛ばない。

   キー変更も同じ仕組みで行う。音を読む速さ (step) を変えて音程を上げ下げし、
   それで生じた本来の位置との差を、速度変更と同じつなぎで埋める。

   クリック（メトロノーム）は、曲の時間軸（ideal）で拍を通り過ぎた所で鳴らす。
   速度を変えても、リピートで戻っても、拍に合う。 */
const RATE = 44100;
const JUMP_FADE = 256;    // シークとリピートのつなぎ（約6ms）
const SPLICE_FADE = 768;  // 速度変更のつなぎ（約17ms）
const DRIFT = 700;        // 差がこれを超えたら飛び先を探す（約16ms）
const OVERSHOOT = 350;    // 少し行き過ぎた所を狙い、前後のずれを均等にする
const MAX_DRIFT = 3600;   // アタックを避けて待つ限度（約80ms）
const RADIUS = 450;       // 飛び先を探す幅
const MATCH = 1024;       // 波形の似かたを比べる長さ
const GATE = 256;         // 再生・停止時のフェード
const ONSET_FRAME = 256;
const CLICK = 2646;       // クリックの長さ（60ms）
const ACCENT = 1760, BEAT = 1175; // 小節の1拍目と、ほかの拍のクリックの高さ（Hz）

/** 位置xの値。キー変更中は位置が整数にならないので、前後の値から直線で補う。 */
function read(samples, x) {
  const i = Math.floor(x), f = x - i, a = samples[i] || 0; // 範囲外はundefinedなので0になる
  return f ? a + ((samples[i + 1] || 0) - a) * f : a;
}

/** パン (-1: 左 〜 0: 中央 〜 1: 右) を、左右の出力を作る係数 [左←左, 左←右, 右←左, 右←右] にする。
   ステレオの音の広がりは中央で元のまま。寄せるにつれて反対側の音も寄せた側へ移し、
   端では左右を混ぜた音を片側だけで鳴らす（音が消えないように）。 */
function panMatrix(pan) {
  if (pan >= 0) return [1 - pan, 0, pan / 2, 1 - pan / 2];
  const q = -pan;
  return [1 - q / 2, q / 2, 0, 1 - q];
}

class StemEngine {
  constructor() {
    this.rate = 1;
    this.step = 1; // 音を読む速さ。半音上げるごとに2^(1/12)倍
    this.loop = null;
    this.clickVolume = 1;
    this.load([], new Uint8Array(0), 0);
  }

  load(stems, onsets, length) {
    this.stems = stems.map(s => ({ gain: 1, target: 1, pan: 0, panTarget: 0, ...s })); // l, r: Int16Array
    this.length = length;
    // 累積和にして、範囲内のアタックの有無をすぐ調べられるようにする
    this.onsetSum = new Uint32Array(onsets.length + 1);
    for (let i = 0; i < onsets.length; i++) this.onsetSum[i + 1] = this.onsetSum[i] + onsets[i];
    this.playing = false;
    this.ended = false;
    this.gate = 0;
    this.fade = null;
    this.pending = null;
    this.count = null;
    this.held = null; // 曲の音が消えるのを待っているカウントイン { sample, clicks, looping }
    this.clicks = []; // 鳴っているクリック { from: 鳴り始めからのサンプル数（負ならまだ）, freq }
    this.metronome = null;
    this.loop = null;
    this.place(0);
  }

  /** クリック（メトロノーム）を鳴らす拍。beatsは { at: サンプル位置, number: 小節の何拍目か（1から） } の時刻順。
     nullなら鳴らさない。 */
  setMetronome(beats) {
    this.metronome = beats?.length ? { at: Float64Array.from(beats, b => b.at), accent: beats.map(b => b.number === 1), next: 0, cursor: -1 } : null;
  }

  /** 曲の時間軸で from から rate ずつ count サンプル進む間に通る拍に、出力の at サンプル目から数えたクリックを入れる。 */
  scheduleBeats(at, from, count) {
    const m = this.metronome;
    if (!m || !this.playing) return;
    if (Math.abs(from - m.cursor) > 1) { // 移動・リピートで飛んだ。次の拍を探し直す
      let lo = 0, hi = m.at.length;
      while (lo < hi) { const mid = (lo + hi) >> 1; if (m.at[mid] < from - 0.5) lo = mid + 1; else hi = mid; }
      m.next = lo;
    }
    const to = from + count * this.rate;
    while (m.next < m.at.length && m.at[m.next] < to - 0.5) {
      const offset = Math.max(0, Math.round((m.at[m.next] - from) / this.rate));
      this.clicks.push({ from: -(at + offset), freq: m.accent[m.next] ? ACCENT : BEAT });
      m.next++;
    }
    m.cursor = to;
  }

  /** 無音の状態で再生位置を決める。 */
  place(ideal) {
    this.ideal = ideal;
    this.pos = Math.round(ideal);
    this.markLoop();
  }

  markLoop() { this.inLoop = !!this.loop && this.ideal < this.loop.end; }

  seek(sample) {
    // リピートの前に数え始めたことが画面へ伝わる前の移動。数えるのをやめて、移動先から続ける
    if (this.held?.looping || this.count?.looping) { this.playing = true; this.held = this.count = null; }
    this.jump(sample);
  }

  jump(sample) {
    if (this.gate === 0) { this.fade = null; this.pending = null; this.place(sample); }
    else this.pending = sample; // 鳴っている間はクロスフェードで移る
  }

  /** 再生を始める。clicks（{ at: 曲の時間軸での位置, number: 何拍目か }）があれば、先に鳴らしてから曲に入る。
     atは開始位置より前（負でもよい）。曲と同じ時間軸で進めるので、途中で速度を変えても拍は合う。
     loopingは、sampleがリピートの区間の頭のとき。途切れずに戻るときと同じように、鳴らし始めのフェードを
     区間の頭より前に済ませ、頭の打音を削らない。 */
  play(sample, clicks = null, looping = false) {
    this.ended = false;
    this.held = null;
    if (clicks?.length && this.gate > 0) { // 鳴っている途中から数え始めると、音が急に切れてプツッと鳴る。音を絞り、消えてから数える
      this.playing = false;
      this.held = { sample, clicks, looping };
      return;
    }
    this.playing = true;
    if (clicks?.length) {
      this.count = { clicks, next: 0, at: clicks[0].at, end: sample, looping };
    } else this.count = null;
    this.jump(sample);
  }

  pause() { this.playing = false; this.count = null; this.held = null; }

  /** カウントイン中なら、今が何拍目か。それ以外は0。 */
  get counting() { return this.count ? this.count.clicks[Math.max(0, this.count.next - 1)].number : 0; }

  /** カウントを進め、進んだサンプル数を返す。 */
  advanceCount(at, room) {
    const { count } = this, click = count.clicks[count.next];
    const end = count.looping ? count.end - GATE * this.rate : count.end;
    const wait = ((click ? Math.min(click.at, end) : end) - count.at) / this.rate;
    if (wait < 0.5) {
      if (click) { this.clicks.push({ from: -at, freq: click.number === 1 ? ACCENT : BEAT }); count.next++; }
      else {
        this.count = null;
        if (count.looping) this.place(end);
      }
      return 0;
    }
    const step = Math.min(room, Math.round(wait));
    count.at += step * this.rate;
    return step;
  }

  mixClick(left, right) {
    const volume = 0.5 * this.clickVolume;
    for (const click of this.clicks) {
      for (let i = Math.max(0, -click.from); i < left.length; i++) {
        const t = click.from + i;
        if (t >= CLICK) break;
        const v = volume * Math.min(1, t / 40) * Math.exp(-t / 450) * Math.sin(2 * Math.PI * click.freq * t / RATE);
        left[i] += v; right[i] += v;
      }
      click.from += left.length;
    }
    if (this.clicks.length) this.clicks = this.clicks.filter(c => c.from < CLICK);
  }

  /** loopは { start, end, clicks }。clicks（playと同じ形）があれば、くり返すたびに、区間の終わりで曲を止めて数えてから頭に入る。 */
  setLoop(loop) { this.loop = loop; this.markLoop(); }

  setRate(rate) { this.rate = rate; }

  setPitch(semitones) { this.step = 2 ** (semitones / 12); }

  startFade(to, length) {
    this.fade = { from: this.pos, length, done: 0 };
    this.pos = to;
  }

  hasOnset(from, to) {
    const last = this.onsetSum.length - 1;
    const a = Math.min(last, Math.max(0, Math.floor(from / ONSET_FRAME)));
    const b = Math.min(last, Math.max(0, Math.floor(to / ONSET_FRAME) + 1));
    return this.onsetSum[b] > this.onsetSum[a];
  }

  mono(start, length) {
    start = Math.round(start);
    const out = new Float32Array(length);
    const a = Math.max(0, -start), b = Math.min(length, this.length - start);
    for (const { l, r, target } of this.stems) {
      if (target < 0.001) continue;
      for (let i = a; i < b; i++) out[i] += (l[start + i] + r[start + i]) * target;
    }
    return out;
  }

  /** 必要なら、本来の位置に近く波形の似た場所へ飛ぶ。 */
  splice() {
    const drift = this.ideal - this.pos, size = Math.abs(drift);
    if (this.rate === 1 && this.step === 1) { // 等速・元のキーに戻ったら、ずれを解消して元の音をそのまま鳴らす
      if (size >= 1) this.startFade(Math.round(this.ideal), SPLICE_FADE);
      else this.ideal = this.pos;
      return;
    }
    if (size < DRIFT) return;
    if (this.inLoop && this.ideal > this.loop.end - 2 * SPLICE_FADE * this.rate) return;
    const centre = Math.round(drift + Math.sign(drift) * OVERSHOOT);
    if (size < MAX_DRIFT && this.hasOnset(Math.min(this.pos, this.pos + centre), Math.max(this.pos, this.pos + centre) + SPLICE_FADE)) return;

    const reference = this.mono(this.pos, MATCH);
    const area = this.mono(this.pos + centre - RADIUS, MATCH + 2 * RADIUS);
    const score = (shift, step) => {
      let dot = 0, energy = 1;
      for (let i = 0; i < MATCH; i += step) {
        const v = area[shift + i];
        dot += reference[i] * v;
        energy += v * v;
      }
      return dot / Math.sqrt(energy);
    };
    let best = RADIUS, top = score(RADIUS, 4) + 1e-6;
    for (let shift = 0; shift <= 2 * RADIUS; shift += 4) {
      const s = score(shift, 4);
      if (s > top) { top = s; best = shift; }
    }
    let fine = best;
    top = -Infinity;
    for (let shift = Math.max(0, best - 3); shift <= Math.min(2 * RADIUS, best + 3); shift++) {
      const s = score(shift, 1);
      if (s > top) { top = s; fine = shift; }
    }
    this.startFade(this.pos + centre - RADIUS + fine, SPLICE_FADE);
  }

  process(left, right) {
    left.fill(0); right.fill(0);
    this.render(left, right);
    this.mixClick(left, right);
  }

  render(left, right) {
    const total = left.length;
    let at = 0;
    while (at < total) {
      if (!this.playing && this.gate === 0) {
        if (!this.held) return;
        this.play(this.held.sample, this.held.clicks, this.held.looping);
      }
      if (this.count) { at += this.advanceCount(at, total - at); continue; }
      if (this.pending != null && !this.fade) {
        this.startFade(Math.round(this.pending), JUMP_FADE);
        this.ideal = this.pending;
        this.pending = null;
        this.markLoop();
      }
      let count = total - at;
      if (this.held?.looping) count = Math.min(count, Math.ceil(this.gate * GATE)); // 消えた瞬間から数える
      if (this.inLoop && this.pending == null && this.loop.clicks?.length) {
        // 音がちょうど区間の終わりで消えるよう、少し手前から絞り始める。最初のクリックが区間の終わりに来る
        const left = (this.loop.end - GATE * this.rate - this.ideal) / this.rate;
        if (this.playing && left < 0.5) { this.play(this.loop.start, this.loop.clicks, true); continue; }
        if (this.playing) count = Math.min(count, Math.max(1, Math.round(left)));
      } else if (this.inLoop && this.pending == null) {
        // つなぎが終わった瞬間に区間の頭が来るよう、少し手前から移り始める
        const left = (this.loop.end - JUMP_FADE * this.rate - this.ideal) / this.rate;
        if (left < 0.5) {
          const late = Math.max(0, Math.round(-left));
          this.startFade(this.loop.start + (late - JUMP_FADE) * this.step, JUMP_FADE);
          this.ideal = this.loop.start + (late - JUMP_FADE) * this.rate;
        } else count = Math.min(count, Math.max(1, Math.round(left)));
      }
      if (!this.fade && (this.rate !== 1 || this.step !== 1 || this.ideal !== this.pos)) this.splice();
      if (this.fade) count = Math.min(count, this.fade.length - this.fade.done);
      this.scheduleBeats(at, this.ideal, count);
      this.mix(left, right, at, count);
      this.pos += count * this.step;
      this.ideal += count * this.rate;
      at += count;
      if (this.ideal >= this.length) {
        this.playing = false; this.ended = !this.held; this.gate = 0; this.fade = null;
        this.place(this.length);
      }
    }
  }

  mix(left, right, at, count) {
    const { fade, pos, step } = this;
    const smoothing = 1 - Math.exp(-count / 441);
    // 音量とパンは、急に変えるとプツッと鳴るので少しずつ近づける
    const approach = (from, to) => { const v = from + (to - from) * smoothing; return Math.abs(v - to) < 1e-4 ? to : v; };
    for (const stem of this.stems) {
      const g0 = stem.gain, g1 = stem.gain = approach(g0, stem.target);
      const p0 = stem.pan, p1 = stem.pan = approach(p0, stem.panTarget);
      if (g0 === 0 && g1 === 0) continue;
      const { l, r } = stem, slope = (g1 - g0) / count / 32768, base = g0 / 32768;
      const centred = p0 === 0 && p1 === 0;
      const m0 = panMatrix(p0), m1 = panMatrix(p1), dm = m1.map((v, k) => (v - m0[k]) / count);
      for (let i = 0; i < count; i++) {
        const gain = base + slope * i, p = pos + i * step;
        let a = read(l, p), b = read(r, p);
        if (fade) {
          const w = 0.5 - 0.5 * Math.cos(Math.PI * (fade.done + i + 0.5) / fade.length), q = fade.from + i * step;
          a = a * w + read(l, q) * (1 - w);
          b = b * w + read(r, q) * (1 - w);
        }
        if (centred) {
          left[at + i] += a * gain;
          right[at + i] += b * gain;
        } else {
          left[at + i] += ((m0[0] + dm[0] * i) * a + (m0[1] + dm[1] * i) * b) * gain;
          right[at + i] += ((m0[2] + dm[2] * i) * a + (m0[3] + dm[3] * i) * b) * gain;
        }
      }
    }
    if (fade) {
      fade.from += count * step;
      fade.done += count;
      if (fade.done >= fade.length) this.fade = null;
    }
    const goal = this.playing ? 1 : 0;
    if (this.gate !== goal) {
      const step = (goal ? 1 : -1) / GATE;
      for (let i = at; i < at + count; i++) {
        this.gate = Math.min(1, Math.max(0, this.gate + step));
        left[i] *= this.gate; right[i] *= this.gate;
      }
    }
  }
}

if (typeof registerProcessor === 'function') {
  const scaled = beats => beats?.map(b => ({ ...b, at: b.at * RATE })); // 秒からサンプル位置へ
  registerProcessor('stem-engine', class extends AudioWorkletProcessor {
    constructor() {
      super();
      this.engine = new StemEngine();
      this.ticket = 0; // どの操作まで反映済みの位置かを画面側へ伝える
      this.blocks = 0;
      this.port.onmessage = ({ data }) => {
        const e = this.engine;
        if (data.ticket) this.ticket = data.ticket;
        if (data.type === 'load') e.load(data.stems, data.onsets, data.length);
        else if (data.type === 'gains') e.stems.forEach((s, i) => { s.target = data.gains[i]; s.panTarget = data.pans?.[i] ?? 0; });
        else if (data.type === 'play') e.play(data.at * RATE, scaled(data.clicks), data.looping);
        else if (data.type === 'pause') e.pause();
        else if (data.type === 'seek') e.seek(data.at * RATE);
        else if (data.type === 'rate') e.setRate(data.rate);
        else if (data.type === 'pitch') e.setPitch(data.semitones);
        else if (data.type === 'metronome') e.setMetronome(scaled(data.beats));
        else if (data.type === 'click-volume') e.clickVolume = data.volume;
        else if (data.type === 'loop') e.setLoop(data.loop && { start: data.loop.start * RATE, end: data.loop.end * RATE, clicks: scaled(data.loop.clicks) });
      };
    }
    process(_, [out]) {
      const e = this.engine;
      e.process(out[0], out[1]);
      if (e.ended || (e.playing && ++this.blocks % 4 === 0)) {
        this.port.postMessage({ at: (e.pending ?? e.ideal) / RATE, ended: e.ended, count: e.counting, ticket: this.ticket });
        e.ended = false;
      }
      return true;
    }
  });
}
