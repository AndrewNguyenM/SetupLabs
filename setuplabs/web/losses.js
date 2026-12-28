// Where the time goes: each corner's loss against the driver's own best pass.
import { count, draw, html, lapTime, line, listed, metres, outline, sampleAt } from './common.js';

const MOST = 8; // corners listed. A long track has many, and the small ones don't matter
const TALL = 260;

export function lossSection(r) {
  if (!r.losses) {
    if (r.laps.length >= 3) return null;
    return html`<section id="losses"><h2>Three laps would show where your time goes.</h2><p class="lede">It compares each corner with your own best pass. That takes three usable laps on the same setup, and you have ${r.laps.length}.</p></section>`;
  }
  const gain = r.laps[r.best].time - r.losses.ideal; // a best lap that ran wide can beat the ideal
  const top = ranked(r);
  const worth = top.filter((c) => c.typical >= 0.05).slice(0, 2);
  const text = worth.length > 0 && `You usually lose most around ${listed(worth.map((c) => `${metres(c.metres)} (${c.typical.toFixed(2)}\u00a0s)`))}.`;
  const hidden = r.losses.corners.length - top.length;
  return html`<section id="losses"><h2 style="max-width:20em">${gain > 0 ? `Your best corners add up to ${lapTime(r.losses.ideal)}.` : 'Where your time goes.'}</h2>
    <p class="lede">${gain > 0 && `That is ${gain.toFixed(2)}\u00a0s quicker than your best lap. It's an optimistic target, because speed carried out of one corner can spoil the next.`} ${text}</p>
    <div class="braking"><div class="list">${top.map((c) => html`<button class="stop" data-corner="${c.index}"><span class="x">${c.index + 1}</span>
    <span class="what"><span class="split"><strong>${metres(c.metres)}</strong><span>${c.typical.toFixed(2)} s</span></span>
    <span class="bar" aria-hidden="true"><span class="hot" style="width:${(c.typical / Math.max(top[0].typical, 0.01)) * 100}%"></span></span></span></button>`)}
    <p class="small soft" style="margin-top:14px">Typical loss against your quickest clean pass, biggest first. The distance is the slowest point of the corner, and the numbers follow the lap. ${hidden > 0 && `${count(hidden, 'smaller one')} not shown.`}</p></div>
    <div class="chart" id="corner"></div></div></section>`;
}

export const ranked = (r) => r.losses.corners.map((c, index) => ({ ...c, index }))
  .sort((a, b) => b.typical - a.typical).slice(0, MOST);

/** Makes the section work. Call it once the page has been drawn. */
export function runLosses(page, r) {
  if (!r.losses) return;
  const buttons = [...page.querySelectorAll('[data-corner]')];
  const choose = (index) => {
    for (const b of buttons) b.setAttribute('aria-pressed', String(Number(b.dataset.corner) === index));
    const { laps } = r.losses.corners[index];
    const worst = laps.reduce((w, lap, i) => (lap.loss > laps[w].loss ? i : w), 0);
    showCorner(page.querySelector('#corner'), r, index, worst);
  };
  for (const b of buttons) b.addEventListener('click', () => choose(Number(b.dataset.corner)));
  choose(ranked(r)[0].index);
}

function showCorner(box, r, index, lap) {
  const corner = r.losses.corners[index];
  const size = r.laps[0].speed.length;
  const from = Math.floor(corner.from * size);
  const to = Math.min(Math.ceil(corner.to * size), size - 1);
  const n = to - from + 1;
  const speeds = r.laps.map((l) => l.speed.slice(from, to + 1));
  const low = Math.floor((Math.min(...speeds.map((s) => Math.min(...s))) - 5) / 10) * 10;
  const high = Math.ceil((Math.max(...speeds.map((s) => Math.max(...s))) + 5) / 10) * 10;
  const x = (i) => (i / (n - 1)) * 1000;
  const y = (v) => TALL - ((v - low) / (high - low)) * TALL;
  const path = (s) => line(n, x, (i) => y(s[i]));
  const same = lap === corner.quickest;

  draw(box, html`<div class="split" style="flex-wrap:nowrap"><div><h3>Section ${index + 1}: speed on every lap</h3><p style="margin-top:6px" id="verdict">${verdict(r, corner, lap)}</p>
    <a href="#/laps?lap=${lap}&amp;at=${corner.from.toFixed(4)}">Compare the whole lap</a>${r.driving && html`<br><a href="#/driving?corner=${index}">How to improve here</a>`}</div>${r.map && spot(r.map, corner)}</div>
    <div style="display:flex;gap:10px;margin-top:16px"><div class="axis" aria-hidden="true"><span style="top:-2px">${high}</span><span style="bottom:-2px">${low}</span></div>
    <div class="plot" style="height:${TALL}px"><svg viewBox="0 0 1000 ${TALL}" preserveAspectRatio="none" role="img" aria-label="Speed in km/h against distance for ${count(r.laps.length, 'lap')}">
    <path d="${speeds.map(path).join('')}" stroke="var(--faint)" opacity=".6"/>${!same && html`<path class="b" style="stroke-width:3" d="${path(speeds[lap])}"/>`}
    <path class="a" style="stroke-width:3" d="${path(speeds[corner.quickest])}"/><path class="cross"/></svg><div class="tip" hidden></div></div></div>
    <div class="split small soft" style="margin:6px 0 0 54px" aria-hidden="true"><span>${metres(corner.from * r.length)}</span><span>Speed in km/h, by distance</span><span>${metres(corner.to * r.length)}</span></div>
    <div class="legend" style="margin:14px 0 0 54px"><span><i style="--key:var(--orange)"></i>Quickest clean pass, ${name(r, corner.quickest)}</span>${!same && html`<span><i style="--key:var(--blue)"></i>${title(r, lap)}</span>`}<span><i style="--key:var(--faint)"></i>All ${count(r.laps.length, 'lap')}</span></div>
    <div style="margin:26px 0 0 54px"><strong>Time lost here on each lap</strong>${dots(r, corner, lap)}
    <div class="split small soft"><span>First lap</span><span>Pick a lap to see it above</span><span>Last lap</span></div></div>`);

  for (const dot of box.querySelectorAll('.dot')) {
    dot.addEventListener('click', () => {
      showCorner(box, r, index, Number(dot.dataset.lap));
      box.querySelector(`.dot[data-lap="${dot.dataset.lap}"]`).focus({ preventScroll: true });
    });
  }
  const plot = box.querySelector('.plot');
  const tip = plot.querySelector('.tip');
  const cross = plot.querySelector('.cross');
  plot.addEventListener('pointerleave', () => { tip.hidden = true; cross.setAttribute('d', ''); });
  plot.addEventListener('pointermove', (e) => {
    const i = sampleAt(e, n);
    const share = (i / (n - 1)) * 100;
    tip.hidden = false;
    cross.setAttribute('d', `M${x(i)},0V${TALL}`);
    tip.style.left = share > 50 ? '' : `calc(${share}% + 10px)`;
    tip.style.right = share > 50 ? `calc(${100 - share}% + 10px)` : '';
    draw(tip, html`<strong>${metres(((from + i) / size) * r.length)}</strong><br>Quickest pass: ${Math.round(speeds[corner.quickest][i])} km/h${!same && html`<br>${name(r, lap)}: ${Math.round(speeds[lap][i])} km/h`}`);
  });
}

/** Lap numbers repeat between runs, so say which run when there are several. */
export const name = (r, i) => `lap ${r.laps[i].number}${r.runs.length > 1 ? ` (${r.runs[r.laps[i].run]})` : ''}`;
const title = (r, i) => name(r, i).replace('lap', 'Lap');

function verdict(r, corner, i) {
  const lap = corner.laps[i];
  const best = corner.laps[corner.quickest];
  const label = title(r, i);
  if (i === corner.quickest) return `${label} is your quickest clean pass, with a slowest point of ${best.slowest} km/h.`;
  const wide = lap.wide ? ' A wheel left the track here.' : '';
  return `${label} lost ${lap.loss.toFixed(2)}\u00a0s here. Its slowest point was ${lap.slowest} km/h, against ${best.slowest} on your quickest clean pass.${wide}`;
}

export function spot(map, corner) {
  const n = map.points.length;
  const part = map.points.slice(Math.floor(corner.from * n), Math.ceil(corner.to * n) + 1);
  const road = outline(map.points);
  return html`<svg class="spot" viewBox="0 0 1000 ${map.height}" role="img" aria-label="Where this section is on the track">
    <path d="${road}" fill="none" stroke="var(--faint)" stroke-width="14" stroke-linejoin="round"/>
    <path d="M${part.map((p) => p.join(',')).join('L')}" fill="none" stroke="var(--orange)" stroke-width="36" stroke-linejoin="round"/></svg>`;
}

function dots(r, corner, chosen) {
  const most = Math.max(...corner.laps.map((lap) => lap.loss), 0.1);
  const step = [0.05, 0.1, 0.2, 0.5, 1, 2, 5, 10].find((s) => most / s <= 3.5) ?? 30;
  const top = (loss) => 12 + (loss / most) * 78;
  const ticks = [];
  for (let t = 0; t <= most + 1e-9; t += step) ticks.push(t);
  return html`<div class="dots" style="height:150px">${ticks.map((t) => html`<span class="tick" aria-hidden="true" style="top:${top(t)}%">${t ? `${t.toFixed(step < 0.1 ? 2 : 1)} s` : 'None'}</span>`)}
    ${corner.laps.map((lap, i) => {
      const text = `${name(r, i)}, ${lap.loss.toFixed(2)} s lost${lap.wide ? ', a wheel off the track' : ''}`;
      const left = 10 + (i / (corner.laps.length - 1)) * 87;
      return html`<button class="dot ${i === corner.quickest ? 'best' : ''}" data-lap="${i}" aria-pressed="${i === chosen}" aria-label="${text}" title="${text}" style="left:${left}%;top:${top(lap.loss)}%"><span></span></button>`;
    })}</div>`;
}
