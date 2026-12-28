// A close-up of one corner: where the driver does what, and two passes replayed in real time.
import { clamp, draw, html, indexAt, metres, outline, pointAt } from './common.js';
import { name } from './losses.js';

const RUN_UP_S = 3; // the replay starts this long before the section
const AFTER_M = 250; // shown after the last marked point
const SHAPE = 16 / 9;
const POINTS = { brake: 'Brake', turn: 'Turn in', slow: 'Slowest point', full: 'Full throttle' };
const ORDER = Object.keys(POINTS);

/** The time at which a lap reaches a position, given as a fractional index. */
function timeAt(lap, u) {
  const i = Math.min(Math.floor(u), lap.clock.length - 1);
  return lap.clock[i] + ((lap.clock[i + 1] ?? lap.time) - lap.clock[i]) * (u - i);
}

/** The passes to show, and the stretch of track to show them on, as fractional indexes. */
function scene(r, corner, { usualLap, points }) {
  const n = r.map.points.length;
  const both = usualLap !== null && usualLap !== corner.quickest;
  const passes = [{ lap: corner.quickest, color: 'orange' }, ...(both ? [{ lap: usualLap, color: 'blue' }] : [])]
    .map((pass) => ({ ...pass, trace: r.laps[pass.lap], points: points[pass.lap] }));
  const start = corner.from * n;
  const last = Math.max(...passes.flatMap((pass) => Object.values(pass.points)));
  const end = Math.min(last + AFTER_M / r.length, corner.to) * n;
  const best = passes[0].trace;
  const begin = indexAt(best.clock, Math.max(timeAt(best, start) - RUN_UP_S, 0), best.time);
  return { n, passes, start, end, begin };
}

/** The part of the map to show, with room around it for the numbers. */
function view(points, { begin, end }) {
  const shown = points.slice(Math.floor(begin), Math.ceil(end) + 1);
  const [xs, ys] = [0, 1].map((axis) => shown.map((p) => p[axis]));
  const middle = (v) => (Math.min(...v) + Math.max(...v)) / 2;
  const size = (v) => Math.max(...v) - Math.min(...v);
  const width = Math.max(size(xs), size(ys) * SHAPE) * 1.5;
  return { x: middle(xs) - width / 2, y: middle(ys) - width / SHAPE / 2, width, height: width / SHAPE };
}

/** Puts each number beside the track, quickest pass on one side and typical on the other. */
function pins(points, { n, passes }, box) {
  const placed = [];
  return passes.flatMap((pass, side) => ORDER.filter((key) => key in pass.points).map((key) => {
    const u = pass.points[key] * n;
    const spot = pointAt(points, u);
    const [a, b] = [pointAt(points, u + n - 2), pointAt(points, u + 2)];
    const size = Math.hypot(b[0] - a[0], b[1] - a[1]) || 1;
    const out = [(b[1] - a[1]) / size, (a[0] - b[0]) / size].map((v) => (side ? -v : v));
    // Points close together would cover each other, so swing the number round or move it out.
    const step = box.width * 0.07;
    const free = (p) => placed.every((other) => Math.hypot(p[0] - other[0], p[1] - other[1]) >= step)
      && p[0] > box.x + step / 2 && p[0] < box.x + box.width - step / 2
      && p[1] > box.y + step / 2 && p[1] < box.y + box.height - step / 2;
    const tries = [1, 1.6, 2.2, 2.8].flatMap((far) => [0, 0.5, -0.5, 1, -1].map((turn) => {
      const [c, d] = [Math.cos(turn) * far * step, Math.sin(turn) * far * step];
      return [spot[0] + out[0] * c - out[1] * d, spot[1] + out[0] * d + out[1] * c];
    }));
    const at = tries.find(free) ?? tries[0];
    placed.push(at);
    return { key, color: pass.color, spot, at };
  }));
}

export function cornerMap(r, corner, coached) {
  const { points } = r.map;
  const now = scene(r, corner, coached);
  const box = view(points, now);
  const unit = box.width / 1000;
  const marks = pins(points, now, box);
  const road = outline(points);
  const place = ([x, y]) => `left:${((x - box.x) / box.width) * 100}%;top:${((y - box.y) / box.height) * 100}%`;
  const cell = (pass, key) => {
    if (!(key in pass.points)) return 'None';
    const at = pass.points[key];
    return `${metres(at * r.length)}, ${Math.round(pass.trace.speed[Math.min(Math.round(at * now.n), now.n - 1)])}\u00a0km/h`;
  };
  return html`<div class="close-up"><div class="closer"><svg viewBox="${box.x} ${box.y} ${box.width} ${box.height}" role="img" aria-label="Close-up of this section with the points in the table marked">
    <path d="${road}" fill="none" stroke="var(--road)" stroke-width="${34 * unit}" stroke-linejoin="round"/><path d="${road}" fill="none" stroke="var(--centre)" stroke-width="${1.5 * unit}" opacity=".5"/>
    ${marks.map((m) => html`<path d="M${m.spot.join(',')}L${m.at.join(',')}" stroke-width="${2 * unit}" class="to-${m.color}"/><circle cx="${m.spot[0]}" cy="${m.spot[1]}" r="${7 * unit}" class="on-${m.color}"/>`)}
    ${[...now.passes].reverse().map((pass) => html`<circle class="car on-${pass.color}" data-lap="${pass.lap}" r="${13 * unit}" stroke="#fff" stroke-width="${5 * unit}"/>`)}</svg>
    ${marks.map((m) => html`<span class="mark-pin on-${m.color}" style="${place(m.at)}" aria-hidden="true">${ORDER.indexOf(m.key) + 1}</span>`)}</div>
    <div class="replay" style="margin-top:14px"><button class="open" id="drive">Play in real time</button><span id="driving" class="soft"></span></div>
    <div class="scroll" tabindex="0" role="region" aria-label="Marked points"><table class="rows" style="margin-top:14px"><thead><tr><th scope="col">On the map</th>
    ${now.passes.map((pass, i) => html`<th scope="col"><span class="legend"><span><i style="--key:var(--${pass.color})"></i>${i ? 'Typical' : 'Quickest'}, ${name(r, pass.lap)}</span></span></th>`)}</tr></thead>
    <tbody>${ORDER.filter((key) => now.passes.some((pass) => key in pass.points)).map((key) => html`<tr><th scope="row">${ORDER.indexOf(key) + 1}. ${POINTS[key]}</th>${now.passes.map((pass) => html`<td>${cell(pass, key)}</td>`)}</tr>`)}</tbody></table></div>
    <p class="small soft" style="margin-top:10px">${now.passes.length > 1 ? 'Both cars start the section level. They are' : 'The car is'} drawn on the line of your best lap, so the map shows where and when, not the exact line you took.</p></div>`;
}

/** Makes the replay work. `follow` is told the index of the quickest car, or null at rest. */
export function runCornerMap(box, r, corner, coached, follow) {
  const { points } = r.map;
  const { n, passes, start, end, begin } = scene(r, corner, coached);
  const button = box.querySelector('#drive');
  const text = box.querySelector('#driving');
  const cars = passes.map((pass) => ({
    ...pass, element: box.querySelector(`.car[data-lap="${pass.lap}"]`), zero: timeAt(pass.trace, start),
  }));
  const runUp = timeAt(passes[0].trace, start) - timeAt(passes[0].trace, begin);
  const finish = Math.max(...cars.map((car) => timeAt(car.trace, end) - car.zero));
  let t = -runUp; // seconds since the section began, the same for both cars
  let frame = 0;
  let last = null;
  let told = 0;

  function show() {
    const at = cars.map((car) => clamp(indexAt(car.trace.clock, Math.max(car.zero + t, 0), car.trace.time), 0, end));
    cars.forEach((car, i) => car.element.setAttribute('transform', `translate(${pointAt(points, at[i]).join(',')})`));
    return at;
  }

  function say(at) {
    const speeds = cars.map((car, i) => `${Math.round(car.trace.speed[Math.min(Math.floor(at[i]), n - 1)])}`);
    const back = cars.length > 1 ? Math.min(at[1], end) : 0;
    const gap = back > start ? timeAt(cars[1].trace, back) - cars[1].zero - (timeAt(cars[0].trace, back) - cars[0].zero) : 0;
    draw(text, html`<strong class="x" style="font-size:20px">${speeds.join(' and ')}</strong> km/h${cars.length > 1 && html`, typical pass ${Math.abs(gap) < 0.005 ? 'level' : `${Math.abs(gap).toFixed(2)} s ${gap > 0 ? 'behind' : 'ahead'}`}`}`);
    follow(Math.floor(at[0]));
  }

  function rest(label) {
    cancelAnimationFrame(frame);
    frame = 0;
    button.textContent = label;
  }

  function tick(now) {
    // One second of replay is one second of driving, however often the screen redraws.
    if (last !== null) t += Math.min(1, (now - last) / 1000);
    last = now;
    const over = t >= finish;
    if (over) t = finish;
    const at = show();
    if (over || now - told > 90) { told = now; say(at); }
    if (over) rest('Play again'); else frame = requestAnimationFrame(tick);
  }

  button.addEventListener('click', () => {
    if (frame) { rest('Play'); return; }
    if (t >= finish) t = -runUp;
    last = null;
    button.textContent = 'Pause';
    frame = requestAnimationFrame(tick);
  });
  show();
  return () => cancelAnimationFrame(frame);
}
