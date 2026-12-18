/* タブ譜を手で直すときの計算（画面に依存しない部分）。tests/tabedit.test.mjs でテストする。
   音符は { start, end, string, fret, pitch }（秒。1弦がいちばん高い弦）。tuning は低い弦から順の開放弦の音（MIDI）。 */

/** string弦のfretフレットの音の高さ。 */
const tabPitch = (string, fret, tuning) => tuning[tuning.length - string] + fret;

/** 同じ音の高さのまま、別の弦へ移す。dirが-1なら高い弦（番号の小さい弦）へ、+1なら低い弦へ。
    弾けない弦は飛ばす。移せなければnull。 */
function moveString(note, dir, tuning, frets) {
  for (let string = note.string + dir; string >= 1 && string <= tuning.length; string += dir) {
    const fret = note.pitch - tuning[tuning.length - string];
    if (fret >= 0 && fret <= frets) return { ...note, string, fret, edited: true };
  }
  return null;
}

/** フレットを変える（音の高さも変わる）。範囲外ならnull。 */
function setFret(note, fret, tuning, frets) {
  if (!Number.isInteger(fret) || fret < 0 || fret > frets) return null;
  return { ...note, fret, pitch: tabPitch(note.string, fret, tuning), edited: true };
}

/** 時刻をそろえる目盛り。拍と、拍のあいだの真ん中（8分音符）。拍がなければ0.125秒ごと。 */
function tabGrid(beats, duration) {
  if (beats.length < 2) {
    return Array.from({ length: Math.ceil(duration / 0.125) + 1 }, (_, i) => Math.round(i * 125) / 1000);
  }
  const grid = [];
  beats.forEach((beat, i) => {
    grid.push(beat);
    const next = beats[i + 1] ?? (i ? beat + (beat - beats[i - 1]) : null);
    if (next != null) grid.push((beat + next) / 2);
  });
  if (beats[0] > 0) grid.unshift(0);
  return grid.filter((t, i) => t <= duration && (i === 0 || t > grid[i - 1]));
}

/** 目盛りの中で、tより後（dir=1）か前（dir=-1）のいちばん近い点。なければnull。 */
function gridStep(grid, t, dir) {
  const eps = 0.005;
  if (dir > 0) return grid.find(g => g > t + eps) ?? null;
  return grid.findLast(g => g < t - eps) ?? null;
}

/** tにいちばん近い目盛り。 */
function gridNearest(grid, t) {
  let best = grid[0] ?? t;
  for (const g of grid) if (Math.abs(g - t) < Math.abs(best - t)) best = g;
  return best;
}

const round3 = t => Math.round(t * 1000) / 1000;

/** 長さを変えずに、目盛り1つぶん前後へ動かす。 */
function shiftNote(note, grid, dir) {
  const start = gridStep(grid, note.start, dir);
  if (start == null) return null;
  return { ...note, start: round3(start), end: round3(start + (note.end - note.start)), edited: true };
}

/** 終わりを目盛り1つぶん延ばす（dir=1）か縮める（dir=-1）。始まりより前にはしない。 */
function resizeNote(note, grid, dir, duration) {
  let end = gridStep(grid, note.end, dir);
  if (end == null && dir > 0) end = Math.min(duration, note.end + 0.125);
  if (end == null || end <= note.start + 0.005 || end === note.end) return null;
  return { ...note, end: round3(end), edited: true };
}

/** 時刻tの近くに足す音。始まりは目盛りにそろえ、長さは次の目盛り（8分音符）まで。 */
function newTabNote(t, string, fret, grid, tuning, duration) {
  const start = round3(gridNearest(grid, t));
  const next = gridStep(grid, start, 1);
  const end = round3(next ?? Math.min(duration, start + 0.25));
  if (end <= start) return null;
  return { start, end, string, fret, pitch: tabPitch(string, fret, tuning), amplitude: 0.5, edited: true };
}

/** 音符を時刻の順（同じ時刻は1弦から）に並べる。 */
const sortTabNotes = notes => notes.sort((a, b) => a.start - b.start || a.string - b.string);

if (typeof module !== 'undefined') {
  module.exports = { tabPitch, moveString, setFret, tabGrid, gridStep, gridNearest, shiftNote, resizeNote, newTabNote, sortTabNotes };
}
