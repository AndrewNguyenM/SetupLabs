// Your laps against one from a faster driver: where it is quicker, and what it does there.
import { ask, draw, html, lapTime, listed, metres, sampleAt } from './common.js';
import { name } from './losses.js';
import { point, span, traces } from './traces.js';

const WORTH = 0.03; // seconds. A smaller gap in one section is a tie
const HOW = html`On Garage 61, open a lap in this car at this track, download it as a CSV, and add it on the <a href="#/files">Files screen</a>. Keep the file's name.`;

const secs = (v) => `${Math.abs(v).toFixed(2)}\u00a0s`;
const kmh = (v) => `${Math.round(v)}\u00a0km/h`;

export const referenceSection = () => html`<section class="panel" id="reference"><h2>Compare with a faster lap.</h2><div id="against" aria-live="polite"></div></section>`;

export function runReference(page, r) {
  const box = page.querySelector('#against');
  const query = (more = {}) => new URLSearchParams({ car: r.car, track: r.track, ...more });
  let gone = false;
  let asked = 0;

  async function start() {
    try {
      const laps = await ask(`/api/references?${query()}`);
      if (gone) return;
      if (!laps.length) {
        draw(box, html`<p class="lede">See where another driver gains on you, and what they do differently there. ${HOW}</p>`);
        return;
      }
      draw(box, html`<label class="pick">Lap<select>${laps.map((lap) => html`<option value="${lap.name}">${lapTime(lap.time)}, ${lap.driver}</option>`)}</select></label><div id="gaps"></div>`);
      const select = box.querySelector('select');
      select.addEventListener('change', () => show(select.value));
      show(select.value);
    } catch (error) {
      if (!gone) draw(box, html`<p class="lede">${error.message}</p>`);
    }
  }

  async function show(lap) {
    const mine = ++asked;
    const gaps = box.querySelector('#gaps');
    let found;
    try {
      found = await ask(`/api/reference?${query({ with: lap })}`);
    } catch (error) {
      if (!gone && mine === asked) draw(gaps, html`<p class="lede">${error.message}</p>`);
      return;
    }
    if (gone || mine !== asked) return;
    draw(gaps, overview(r, found));
    const buttons = [...gaps.querySelectorAll('[data-gap]')];
    const choose = (index) => {
      for (const b of buttons) b.setAttribute('aria-pressed', String(Number(b.dataset.gap) === index));
      showGap(gaps.querySelector('#gap'), r, found, index);
    };
    for (const b of buttons) b.addEventListener('click', () => choose(Number(b.dataset.gap)));
    choose(found.corners.reduce((best, c, i) => (c.gap > found.corners[best].gap ? i : best), 0));
  }

  start();
  return () => { gone = true; };
}

function overview(r, { gap, corners }) {
  const most = Math.max(...corners.map((c) => Math.abs(c.gap)), 0.01);
  const top = corners.map((c, index) => ({ ...c, index })).filter((c) => c.gap >= WORTH)
    .sort((a, b) => b.gap - a.gap).slice(0, 3);
  const places = listed(top.map((c) => `section ${c.index + 1} (${secs(c.gap)})`));
  const total = Math.abs(gap) < WORTH ? 'This lap is as quick as your typical lap.'
    : `This lap is ${secs(gap)} ${gap > 0 ? 'quicker' : 'slower'} than your typical lap.${gap < 0 ? ' A faster one would show you more.' : ''}`;
  return html`<p class="lede">${total} ${top.length ? `It ${gap < 0 ? 'still ' : ''}gains most in ${places}.` : 'It gains nothing worth copying in any section.'}</p>
    <p class="soft" style="margin-top:10px;max-width:48em">The file doesn't say which setup, fuel or weather it was driven with. Those can explain part of a gap, above all on the straights.</p>
    <div class="braking"><div class="list">${corners.map((c, i) => html`<button class="stop" data-gap="${i}"><span class="x">${i + 1}</span>
    <span class="what"><span class="split"><strong>${metres(r.losses.corners[i].metres)}</strong><span>${verdict(c.gap)}</span></span>
    <span class="bar" aria-hidden="true"><span class="${c.gap >= WORTH ? 'hot' : ''}" style="width:${(Math.abs(c.gap) / most) * 100}%"></span></span></span></button>`)}
    <p class="small soft" style="margin-top:14px">Behind and ahead are about you: your typical time in each section, against this lap.</p></div>
    <div class="chart" id="gap" style="position:static"></div></div>`;
}

const verdict = (gap) => (Math.abs(gap) < WORTH ? 'Level' : `${secs(gap)} ${gap > 0 ? 'behind' : 'ahead'}`);

const ROWS = [['arrive', 'Speed on arrival', kmh], ['brake', 'Starts braking at', metres], ['slowest', 'Slowest speed', kmh], ['full', 'Back to full throttle at', metres]];

function showGap(box, r, found, index) {
  const corner = r.losses.corners[index];
  const { gap, mine, theirs, usualLap } = found.corners[index];
  const passes = [{ trace: found.trace, label: 'The other lap' }, { trace: r.laps[usualLap], label: `A typical pass of yours, ${name(r, usualLap)}` }];
  const rows = ROWS.filter(([key]) => mine[key] !== null || theirs[key] !== null);
  draw(box, html`<h3>Section ${index + 1}, slowest at ${metres(corner.metres)}</h3><p style="margin-top:6px">${words(gap, mine, theirs)}</p>
    <div class="scroll" tabindex="0" role="region" aria-label="Both drivers in this section"><table class="rows" style="margin-top:18px"><thead><tr><th scope="col">In this section</th><th scope="col">The other lap</th><th scope="col">You, typically</th></tr></thead>
    <tbody>${rows.map(([key, label, unit]) => html`<tr><th scope="row">${label}</th>${[theirs, mine].map((d) => html`<td>${d[key] === null ? 'Not here' : unit(d[key])}</td>`)}</tr>`)}</tbody></table></div>
    ${traces(r, corner, passes)}`);
  const plots = [...box.querySelectorAll('.plot')];
  for (const plot of plots) {
    plot.addEventListener('pointermove', (e) => point(plots, r, corner, passes, sampleAt(e, span(r, corner).n)));
    plot.addEventListener('pointerleave', () => point(plots, r, corner, passes, null));
  }
}

/** What the other driver does differently, in driving order. */
function words(gap, mine, theirs) {
  if (gap < WORTH) return gap > -WORTH ? 'You are level here.' : `You are ${secs(gap)} quicker here. There is nothing to copy.`;
  const by = (key) => (mine[key] === null || theirs[key] === null ? 0 : theirs[key] - mine[key]);
  const seen = [
    Math.abs(by('arrive')) >= 2 && `arrives ${kmh(Math.abs(by('arrive')))} ${by('arrive') > 0 ? 'faster' : 'slower'}`,
    Math.abs(by('brake')) >= 3 && `brakes ${metres(Math.abs(by('brake')))} ${by('brake') > 0 ? 'later' : 'earlier'}`,
    Math.abs(by('slowest')) >= 2 && `is ${kmh(Math.abs(by('slowest')))} ${by('slowest') > 0 ? 'faster' : 'slower'} at the slowest point`,
    Math.abs(by('full')) >= 5 && `is back to full throttle ${metres(Math.abs(by('full')))} ${by('full') < 0 ? 'sooner' : 'later'}`,
  ].filter(Boolean);
  return `The other lap gains ${secs(gap)} here. ${seen.length ? `Its driver ${listed(seen)}.` : 'No single difference stands out, so compare the lines below.'}`;
}
