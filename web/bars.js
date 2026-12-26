/* 検出した小節頭の乱れを直す計算。画面には触らない。tests/bars.test.mjs でテストする。 */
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

if (typeof module !== 'undefined') module.exports = { regularDowns };
