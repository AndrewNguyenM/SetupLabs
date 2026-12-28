import {
  count, draw, html, indexAt, lapTime, line, listed, metres, outline, pointAt, sampleAt,
  sentence, shortTrack, signed,
} from './common.js';
import { lossSection, runLosses } from './losses.js';

const RUN_UP_S = 3; // how long before a braking zone the replay starts when its number is picked
const LIGHTS_S = 2.1;

export function showResult(page, r) {
  const state = { zone: 0, race: false, at: null };
  draw(page, html`${hero(r)}${facts(r)}${lossSection(r)}${braking(r)}${rideHeight(r)}`);
  const $ = (selector) => page.querySelector(selector);
  const $$ = (selector) => [...page.querySelectorAll(selector)];

  const showFacts = () => {
    draw($('#facts'), html`${factList(r, state.race)}`);
    $$('.toggle button').forEach((b, i) => b.setAttribute('aria-pressed', String(state.race === (i === 1))));
  };
  $$('.toggle button').forEach((b, i) => b.addEventListener('click', () => { state.race = i === 1; showFacts(); }));
  showFacts();

  const showZone = () => {
    for (const el of $$('[data-zone]')) {
      const on = Number(el.dataset.zone) === state.zone;
      if (el.matches('path')) el.classList.toggle('on', on); else el.setAttribute('aria-pressed', String(on));
    }
    draw($('#zone'), zoneChart(r, state.zone));
    const plot = $('#zone .plot');
    plot.addEventListener('pointermove', (e) => showTip(r, state, plot, sampleAt(e, r.zones[state.zone].pedal[0].length)));
    plot.addEventListener('pointerleave', () => showTip(r, state, plot, null));
  };
  if (r.zones.length) {
    for (const el of $$('button[data-zone]')) {
      el.addEventListener('click', () => { state.zone = Number(el.dataset.zone); showZone(); });
    }
    showZone();
  }
  runLosses(page, r);
  $('#to-losses')?.addEventListener('click', () => $('#losses').scrollIntoView());
  $('#to-braking')?.addEventListener('click', () => $('#braking').scrollIntoView());
  return r.map ? replay(r, $, $$) : undefined;
}

function verdict(r) {
  const tests = r.ideas.filter((idea) => idea.testIt);
  if (tests.length) {
    const best = tests.reduce((a, b) => (b.gain > a.gain ? b : a));
    return ['Worth a test drive.', `Try this: ${best.change}. The predicted gain is ${best.gain.toFixed(2)}\u00a0s a lap. Drive your current setup, then the change, then your current setup again, so that learning the track doesn't look like a gain.`];
  }
  if (r.ideas.length) {
    const tried = listed(r.ideas.map((idea) => idea.name.toLowerCase()));
    const spare = r.losses ? r.laps[r.best].time - r.losses.ideal : 0;
    const instead = spare >= 0.1 ? ` Your own best corners add up to a lap ${spare.toFixed(2)}\u00a0s quicker, so look there first.`
      : r.brakes?.timeToFind ? ' You may find time in how you brake instead.' : '';
    return ['Keep your setup.', `It tried changes to ${tried}. None is proven faster on your laps.${instead}`];
  }
  return ['Too little to go on yet.', `It can't judge the setup yet. ${sentence(r.problem ?? 'this car has no settings it can judge')}`];
}

function hero(r) {
  const [title, text] = verdict(r);
  return html`<section class="hero"><div class="words">
    <p class="where">${r.car} at ${shortTrack(r.track)} <a href="#/files">Change</a></p>
    <h1>${title}</h1><p class="lede">${text}</p>
    <div class="actions">${r.losses ? html`<a class="go" href="#/driving">${r.driving ? 'See how to drive faster' : 'See your driving'}</a><button class="open" id="to-losses">See where time goes</button>`
      : r.zones.length > 0 && html`<button class="go" id="to-braking">See your braking</button>`}
    <a class="open" href="#/setup">${r.ideas.some((idea) => idea.testIt) ? 'See the checks' : 'Why no change?'}</a></div>
    </div>${r.map && trackMap(r)}</section>`;
}

function trackMap(r) {
  const { points, height } = r.map;
  const n = points.length;
  const box = `0 0 1000 ${height}`;
  const road = outline(points);
  const spot = (p) => `left:${p[0] / 10}%;top:${(p[1] / height) * 100}%`;
  const stretch = ([a, b]) => `M${points.slice(Math.floor(a * n), Math.max(Math.ceil(b * n), Math.floor(a * n) + 2)).map((p) => p.join(',')).join('L')}`;
  return html`<div><div class="map ${r.zones.length > 16 ? 'many' : ''}">
    <svg viewBox="${box}" role="img" aria-label="Map of the track with ${count(r.zones.length, 'braking zone')}">
    <path class="road" d="${road}"/><path class="centre" d="${road}"/>
    ${r.zones.map((z, i) => html`<path class="zone" data-zone="${i}" d="${stretch(z.span)}"/>`)}
    ${startLine(points)}</svg>
    <svg class="over" viewBox="${box}" aria-hidden="true"><defs><radialGradient id="beam">
    <stop offset="0" stop-color="#fff" stop-opacity=".2"/><stop offset=".35" stop-color="#fff" stop-opacity=".07"/><stop offset="1" stop-color="#fff" stop-opacity="0"/></radialGradient></defs>
    <g fill="none" stroke="var(--orange)" stroke-linecap="round"><path class="trail" stroke-width="5" opacity=".35"/><path class="trail" stroke-width="8" opacity=".6"/><path class="trail" stroke-width="11"/></g>
    <g id="car" transform="translate(${points[0].join(',')})"><circle r="230" fill="url(#beam)" style="opacity:var(--beam)"/><circle r="12" fill="#fff" stroke="var(--orange)" stroke-width="4"/></g></svg>
    ${r.zones.map((z, i) => html`<button class="pin" data-zone="${i}" aria-label="Show zone ${i + 1}" style="${spot(z.pin)}"><span>${i + 1}</span></button>`)}
    </div>
    <div class="replay"><button class="open" id="play">Play</button>
    <div class="lights" aria-hidden="true"><span></span><span></span><span></span><span></span><span></span></div>
    <div class="x" id="clock" style="min-width:124px">0:00.0</div>
    <div style="min-width:116px"><span class="x" id="speed">0</span> km/h</div>
    <div class="pedals" aria-hidden="true"><span>Brake</span><span class="bar"><span class="hot" id="brake" style="transform:scaleX(0)"></span></span>
    <span>Throttle</span><span class="bar"><span id="throttle" style="transform:scaleX(0)"></span></span></div></div>
    <p class="small soft" style="margin-top:10px">Your best lap in real time. Pick a number to jump to that braking zone.</p></div>`;
}

function startLine(points) {
  const [x, y] = points[0];
  const [a, b] = [points.at(-3), points[3]];
  const size = Math.hypot(b[0] - a[0], b[1] - a[1]) || 1;
  const [ux, uy] = [(b[0] - a[0]) / size, (b[1] - a[1]) / size];
  const [ax, ay] = [x - uy * 44, y + ux * 44];
  const [tx, ty] = [ax + ux * 70, ay + uy * 70];
  const wing = (side) => `L${tx - ux * 14 + side * uy * 11},${ty - uy * 14 - side * ux * 11}`;
  return html`<path d="M${x - uy * 20},${y + ux * 20}L${x + uy * 20},${y - ux * 20}" stroke="var(--ink)" stroke-width="6"/>
    <path d="M${ax},${ay}L${tx},${ty}${wing(1)}M${tx},${ty}${wing(-1)}" fill="none" stroke="var(--soft)" stroke-width="4"/>`;
}

/** Drives the best lap round the map. Returns a function that stops it. */
function replay(r, $, $$) {
  const lap = r.laps[r.best];
  const { points } = r.map;
  const [car, clock, speed, brake, throttle] = ['#car', '#clock', '#speed', '#brake', '#throttle'].map($);
  const trails = $$('.trail');
  const lights = $$('.lights span');
  const lengths = [38, 22, 10].map((share) => Math.round((share / 600) * points.length));
  let frame = 0;
  let last = null;
  let t = 0;
  let wait = 0;

  function tick(now) {
    const dt = last === null ? 0 : Math.min(1, (now - last) / 1000);
    last = now;
    if (t === 0 && wait < LIGHTS_S) {
      wait += dt;
      lights.forEach((light, i) => light.classList.toggle('on', wait > 0.2 + i * 0.28 && wait < LIGHTS_S));
    } else {
      t = (t + dt) % lap.time;
    }
    const running = t > 0;
    const u = indexAt(lap.clock, t, lap.time);
    const i = Math.floor(u) % points.length;
    const spot = pointAt(points, u).map((v) => v.toFixed(1)).join(',');
    car.setAttribute('transform', `translate(${spot})`);
    trails.forEach((trail, k) => {
      let d = `M${spot}`;
      for (let q = 0; running && q < lengths[k]; q++) d += `L${points.at((i - q) % points.length)}`;
      trail.setAttribute('d', d);
    });
    clock.textContent = `${Math.floor(t / 60)}:${(t % 60).toFixed(1).padStart(4, '0')}`;
    speed.textContent = running ? Math.round(lap.speed[i]) : 0;
    brake.style.transform = `scaleX(${running ? lap.brake[i] / 100 : 0})`;
    throttle.style.transform = `scaleX(${running ? lap.throttle[i] / 100 : 0})`;
    frame = requestAnimationFrame(tick);
  }

  const stop = () => { cancelAnimationFrame(frame); frame = 0; $('#play').textContent = 'Play'; };
  const go = () => { last = null; frame = requestAnimationFrame(tick); $('#play').textContent = 'Pause'; };
  for (const pin of $$('.pin')) {
    pin.addEventListener('click', () => {
      if (!frame) return;
      const at = Math.floor(r.zones[Number(pin.dataset.zone)].at * points.length);
      t = Math.max(0.01, lap.clock[at] - RUN_UP_S);
      lights.forEach((light) => light.classList.remove('on'));
    });
  }
  $('#play').addEventListener('click', () => (frame ? stop() : go()));
  if (!matchMedia('(prefers-reduced-motion: reduce)').matches) go();
  return () => cancelAnimationFrame(frame);
}

const facts = (r) => html`<section class="panel facts"><div class="toggle" role="group" aria-label="Pace to judge">
  <button>Single lap</button><button>Race pace</button></div><div class="facts" id="facts"></div></section>`;

function factList(r, race) {
  const best = r.laps[r.best];
  const variation = r.noise === null ? [] : [[`${r.noise.toFixed(2)} s`, 'Typical lap-to-lap variation']];
  const list = race
    ? r.race ? [[lapTime(r.race.mean), `Average of your best run, ${count(r.race.laps, 'lap')}`], [`${signed(r.race.dropOff)} s`, 'Change per lap in that run']]
      : [['Not yet', 'Race pace needs three usable laps in one run']]
    : [[lapTime(best.time), `Best lap, ${r.runs[best.run]}`], [r.laps.length, r.laps.length === 1 ? 'Usable lap on this setup' : 'Usable laps on this setup']];
  return [...list, ...variation].map(([value, name]) => html`<div><div class="x">${value}</div><div class="soft">${name}</div></div>`);
}

function braking(r) {
  const { count: total, hits, elsewhere, absEver } = r.stops;
  if (!r.zones.length) {
    return html`<section id="braking"><h2>No hard stops to judge here.</h2><p class="lede">A hard stop starts above 160 km/h. ${total > 0 && 'Yours are too scattered to group into braking zones.'}</p></section>`;
  }
  const title = absEver ? `You reach the ABS before turning in on ${hits} of ${total} hard stops.` : `Your ${total} hard stops, zone by zone.`;
  const text = [r.brakes?.finding, !absEver && 'The ABS never worked on these laps. Either this car has none, or you never pressed hard enough to need it.'].filter(Boolean).join(' ');
  return html`<section id="braking"><h2 style="max-width:20em">${title}</h2><p class="lede">${text}</p>
    <div class="braking"><div class="list">${r.zones.map((z, i) => html`<button class="stop" data-zone="${i}"><span class="x">${i + 1}</span>
    <span class="what"><span class="split"><strong>${metres(z.metres)}</strong><span>${absEver ? `${z.hits} of ${z.count}` : `${z.peak}% pedal`}</span></span>
    <span class="bar" aria-hidden="true"><span class="${(absEver ? z.hits : z.peak) > 0 ? 'hot' : ''}" style="width:${absEver ? (z.hits / z.count) * 100 : z.peak}%"></span></span></span></button>`)}
    <p class="small soft" style="margin-top:14px">${absEver ? 'Stops where the ABS worked before turn-in.' : 'Typical peak pedal.'} A hard stop starts above 160 km/h.
    ${elsewhere > 0 && `${count(elsewhere, 'stop')} elsewhere on the lap ${elsewhere === 1 ? 'is' : 'are'} not shown.`}</p></div>
    <div class="chart" id="zone"></div></div></section>`;
}

function zoneChart(r, index) {
  const z = r.zones[index];
  const n = z.pedal[0].length;
  const x = (i) => (i / (n - 1)) * 1000;
  const y = (pedal) => 340 - pedal * 3.4;
  const trace = (pedal) => line(n, x, (i) => y(pedal[i]));
  let abs = '';
  z.abs.forEach((on, lap) => {
    for (let i = 0; i < n; i++) {
      if (!on[i]) continue;
      const next = Math.min(n - 1, i + 1);
      if (i === 0 || !on[i - 1]) abs += `M${x(i).toFixed(1)},${y(z.pedal[lap][i]).toFixed(1)}`;
      abs += `L${x(next).toFixed(1)},${y(z.pedal[lap][next]).toFixed(1)}`;
    }
  });
  const from = r.brakes?.pedalAtAbs;
  return html`<div class="split"><h3>Zone ${index + 1}: brake pedal on every lap</h3><p class="soft">About ${z.entry} km/h when you brake. Typical peak pedal ${z.peak}%.</p></div>
    <div style="display:flex;gap:10px;margin-top:16px"><div class="axis" aria-hidden="true"><span style="top:-2px">100%</span><span style="top:calc(50% - 10px)">50%</span><span style="bottom:-2px">0%</span></div>
    <div class="plot"><svg viewBox="0 0 1000 340" preserveAspectRatio="none" role="img" aria-label="Brake pedal against distance in zone ${index + 1} for ${count(r.laps.length, 'lap')}">
    <path d="M0,170H1000" stroke="var(--rule)"/><path d="${z.pedal.map(trace).join('')}" stroke="var(--faint)" opacity=".6"/>
    ${abs && html`<path class="a" d="${abs}"/>`}${from && html`<path d="M0,${y(from * 100)}H1000" stroke="var(--ink)" stroke-dasharray="3 5"/>`}
    <path d="${trace(z.pedal[r.best])}" stroke="var(--ink)" stroke-width="3"/><path class="cross" id="tip-line"/></svg>
    ${from && html`<span class="tag" style="top:${from > 0.9 ? y(from * 100) + 5 : y(from * 100) - 26}px">ABS starts, about ${Math.round(from * 100)}%</span>`}<div class="tip" hidden></div></div></div>
    <div class="split small soft" style="margin:6px 0 0 54px" aria-hidden="true"><span>${metres(z.from)}</span><span>Distance round the lap</span><span>${metres(z.to)}</span></div>
    <div class="legend" style="margin:14px 0 0 54px"><span><i style="--key:var(--ink)"></i>Your best lap</span><span><i style="--key:var(--faint)"></i>All ${count(r.laps.length, 'lap')}</span>${r.stops.absEver && html`<span><i style="--key:var(--orange)"></i>ABS working</span>`}</div>`;
}

function showTip(r, state, plot, at) {
  const z = r.zones[state.zone];
  const n = z.pedal[0].length;
  const tip = plot.querySelector('.tip');
  tip.hidden = at === null;
  plot.querySelector('#tip-line').setAttribute('d', at === null ? '' : `M${(at / (n - 1)) * 1000},0V340`);
  if (at === null) return;
  const share = (at / (n - 1)) * 100;
  tip.style.left = share > 50 ? '' : `calc(${share}% + 10px)`;
  tip.style.right = share > 50 ? `calc(${100 - share}% + 10px)` : '';
  draw(tip, html`<strong>${metres(z.from + ((z.to - z.from) * at) / n)}</strong><br>Best lap: ${z.pedal[r.best][at]}% pedal
    ${r.stops.absEver && html`<br>ABS working: ${z.abs.filter((on) => on[at]).length} of ${count(r.laps.length, 'lap')}`}`);
}

/** How to get the ride-height data that normal laps don't contain. */
function rideHeight(r) {
  const idea = r.ideas.find((i) => i.name === 'Ride height');
  if (!idea || r.spread === null || r.spread >= r.needSpread) return null;
  const guess = idea.change && idea.checks.some((c) => c.name.startsWith('You have driven') && c.passed === false);
  const car = (front, rear) => {
    const [f, b] = [front, rear].map((high) => (high ? 46 : 66));
    return html`<div><svg viewBox="0 0 220 96" aria-hidden="true"><path d="M8,90H212" stroke="var(--soft)" stroke-width="2"/><path d="M22,${f}L198,${b}" stroke="var(--ink)" stroke-width="12"/><path d="M22,${f + 8}V88M198,${b + 8}V88" stroke="var(--orange)" stroke-width="3"/></svg></div>`;
  };
  return html`<section class="panel"><div class="halves" style="align-items:center"><div>
    <h2>Four short runs would show it what ride height does.</h2>
    ${guess && html`<p class="lede">Its favorite idea is ${idea.change}, for a predicted ${idea.gain.toFixed(2)}\u00a0s. You haven't driven heights like that, so it is still a guess.</p>`}
    <p style="margin-top:16px;max-width:36em">Drive each mix at ${shortTrack(r.track)} and change nothing else. Front and rear need to move at least ${r.needSpread} mm independently. So far they have moved ${r.spread.toFixed(1)} mm.</p></div>
    <div class="heights" role="img" aria-label="Four runs: front low or high, combined with rear low or high"><span></span><strong>Rear low</strong><strong>Rear high</strong>
    <strong>Front low</strong>${car(false, false)}${car(false, true)}<strong>Front high</strong>${car(true, false)}${car(true, true)}</div></div></section>`;
}
