/* 検出した小節頭の乱れを直す計算と、リピートの前に数える拍の計算。画面には触らない。tests/bars.test.mjs でテストする。 */
const ODD_BAR = 2;  // 曲の基本と違う拍数の小節を置く損
const MISMATCH = 1; // 検出した小節頭を小節の途中に置く損と、検出していない所を小節頭にする損

/** 小節頭の拍の番号の並びを、曲の基本の拍数（4拍子なら4）になるべく揃える。
    検出では、3拍目も小節頭とみなして1小節が2つに割れることがある。
    前後の小節頭がそこからずれていくなら、曲の途中の2拍の小節や拍の検出漏れとみなして残す。 */
function regularDowns(downs) {
  const counts = new Map();
  downs.slice(1).forEach((d, i) => counts.set(d - downs[i], (counts.get(d - downs[i]) ?? 0) + 1));
  const [size, count] = [...counts].reduce((a, b) => b[1] > a[1] ? b : a, [0, 0]);
  if (size < 3 || count * 2 < downs.length - 1) return downs; // 基本の拍数がはっきりしない

  // 最初の小節頭から最後の小節頭までの区切り方のうち、損の合計が最小のものを選ぶ
  const first = downs[0], length = downs.at(-1) - first;
  const detected = new Array(length + 1).fill(false);
  for (const d of downs) detected[d - first] = true;
  const best = [{ cost: 0, from: -1 }];
  for (let end = 1; end <= length; end++) {
    best[end] = { cost: Infinity, from: -1 };
    let inside = 0; // この小節の途中に入る、検出した小節頭の数
    for (let from = end - 1; from >= Math.max(0, end - size * 2 + 1); from--) {
      const cost = best[from].cost + (end - from === size ? 0 : ODD_BAR) + MISMATCH * (inside + !detected[end]);
      // 同じ損なら基本の拍数を後ろに置く。乱れは、拍のとりにくい曲の入りの側に寄る
      if (cost < best[end].cost || (cost === best[end].cost && end - from === size)) best[end] = { cost, from };
      if (detected[from]) inside++;
    }
  }
  const result = [];
  for (let at = length; at >= 0; at = best[at].from) result.unshift(at + first);
  return result;
}

/** リピートの区間の頭（start 秒）に入る前に鳴らすクリック { at: 秒, number }。list は小節の一覧（{ beats: [秒] }）。
    数えるのは1小節ぶん（3拍子なら3つ）。短すぎる2拍子などは、3つ以上になるまで小節を足す。
    区間の頭が拍に合っていないときも、入る位置は変えず、クリックのほうを曲の拍に合わせる。拍がわからないときは null。 */
function loopClicks(list, start) {
  const CLOSE = 0.06; // 検出された拍と区間の頭が、これより近ければ同じとみなす
  const beats = list.flatMap(b => b.beats);
  if (beats.length < 2) return null;
  // 拍子は、いちばん多い小節の長さ。曲の終わりの途切れた小節や、検出の乱れに左右されない
  const sizes = new Map();
  for (const b of list) sizes.set(b.beats.length, (sizes.get(b.beats.length) ?? 0) + 1);
  let count = [...sizes].reduce((a, b) => b[1] > a[1] ? b : a)[0];
  if (count > 8) count = 4; // 小節がうまく検出できていない
  while (count < 3) count *= 2;
  // 検出時刻は20ms刻みなので、これから弾く所の8拍を平均してテンポを出す（planCountIn と同じ）
  const k = Math.max(0, beats.findLastIndex(b => b <= start + CLOSE));
  const a = Math.max(0, Math.min(k, beats.length - 9)), z = Math.min(beats.length - 1, a + 8);
  const gap = (beats[z] - beats[a]) / (z - a);
  // 数え終わりの次の拍。区間の頭と同じか、頭のすぐあとの拍になる
  const next = beats[k] + Math.ceil((start - CLOSE - beats[k]) / gap) * gap;
  return Array.from({ length: count }, (_, i) => ({ at: next - (count - i) * gap, number: i + 1 }));
}

if (typeof module !== 'undefined') module.exports = { regularDowns, loopClicks };
