import {
  clamp, count, draw, html, indexAt, lapTime, line, metres, outline, pointAt, sampleAt, shortTrack, signed,
} from './common.js';

const CAMERA = 200; // width of the map shown while racing, out of 1000
const LOSS_SHARE = 1 / 12; // length of the stretch marked as the biggest loss

export function showLaps(page, r, asked) {
  const n = r.laps[r.best].clock.length;
  const best = r.laps[r.best];
  const others = r.laps.map((_, i) => i).filter((i) => i !== r.best).sort((a, b) => r.laps[a].time - r.laps[b].time);
  // Start on a typical lap rather than the slowest or a near copy of the best.
  const state = { lap: others[others.length >> 1] ?? r.best, at: Math.floor(n * 0.13) };
  if (r.laps[asked.get('lap') ?? -1]) state.lap = Number(asked.get('lap'));
  if (asked.has('at')) state.at = clamp(Math.floor(Number(asked.get('at')) * n) || 0, 0, n - 1);
  let frame = 0;

  draw(page, html`<section class="first"><p class="where">${r.car} at ${shortTrack(r.track)}</p>
    <h1 style="margin-top:10px" id="headline"></h1>
    <p class="lede">${others.length ? `Pick any lap to compare it with your best, ${lapTime(best.time)}.` : 'There is only one usable lap here, so there is nothing to compare it with yet.'}
    ${r.otherSetupLaps > 0 && `${count(r.otherSetupLaps, 'usable lap')} on other setups ${r.otherSetupLaps === 1 ? 'is' : 'are'} left out.`}</p>
    <div class="runs">${runs(r)}</div>
    <div class="compare"><div class="charts"><div class="legend"><span><i style="--key:var(--orange)"></i><strong>Best lap, ${lapTime(best.time)}</strong></span>
    <span><i style="--key:var(--blue)"></i><strong id="picked"></strong></span></div>
    <div id="strips" style="touch-action:pan-y"></div>
    <label class="soft" style="display:block;margin-top:12px">Position on the lap<input type="range" min="0" max="${n - 1}"></label></div>
    <div class="side">${r.map && html`${map(r)}<button class="go" id="race"></button>`}
    <div><div class="x" style="font-size:34px" id="gap"></div><p class="soft" id="gap-at"></p></div>
    <div class="note" id="loss"></div>
    ${others.length > 0 && html`<p class="note soft">Both laps used the same setup, so the setup doesn't explain the gap. ${r.noise !== null && `Your laps typically vary by about ${r.noise.toFixed(2)}\u00a0s.`}</p>`}</div></div></section>`);
  const $ = (selector) => page.querySelector(selector);
  const slider = $('input');
  let strips = [];
  let gap = [];

  function showLap() {
    const lap = r.laps[state.lap];
    const same = state.lap === r.best;
    gap = lap.clock.map((t, i) => t - best.clock[i]);
    $('#headline').textContent = same ? 'This is your best lap.' : `This lap was ${(lap.time - best.time).toFixed(2)} s off your best.`;
    $('#picked').textContent = same ? 'Same lap' : `${r.runs[lap.run]}, lap ${lap.number}, ${lapTime(lap.time)}`;
    page.querySelectorAll('.dot').forEach((dot) => dot.setAttribute('aria-pressed', String(Number(dot.dataset.lap) === state.lap)));
    strips = charts(best, lap, gap, n);
    draw($('#strips'), html`${strips.map((s) => html`<div class="strip"><div class="split"><strong>${s.name}</strong><span class="read"></span></div>
      <svg viewBox="0 0 1200 100" preserveAspectRatio="none" height="${s.height}" role="img" aria-label="${s.name} by distance">
      ${s.zero !== undefined && html`<path class="zero" d="M0,${s.zero}H1200"/>`}<path class="b" d="${s.b}"/>${s.a && html`<path class="a" d="${s.a}"/>`}<path class="cross"/></svg></div>`)}`);
    showLoss(same);
    if ($('#race')) {
      $('#race').disabled = same;
      $('#race').textContent = same ? 'Pick another lap to race' : 'Race your best from here, in real time';
    }
    showPosition();
  }

  function showLoss(same) {
    const span = Math.round(n * LOSS_SHARE);
    let from = 0;
    for (let i = 0; i + span < n; i++) if (gap[i + span] - gap[i] > gap[from + span] - gap[from]) from = i;
    const lost = gap[from + span] - gap[from];
    const found = !same && lost > 0;
    const at = (i) => metres(Math.round((i / n) * r.length / 10) * 10);
    draw($('#loss'), found
      ? html`<strong>It lost most between ${at(from)} and ${at(from + span)}.</strong><p class="soft">${lost.toFixed(2)} s went there${r.map && ', marked in blue on the map'}.</p>`
      : html`<strong>Pick another lap to see where it lost time.</strong>`);
    $('#worst')?.setAttribute('d', found ? `M${r.map.points.slice(from, from + span).map((p) => p.join(',')).join('L')}` : '');
  }

  function showPosition() {
    const { at } = state;
    slider.value = at;
    page.querySelectorAll('.cross').forEach((el) => el.setAttribute('d', `M${(at / (n - 1)) * 1200},0V100`));
    page.querySelectorAll('.read').forEach((el, i) => { el.textContent = strips[i].read(at); });
    $('#gap').textContent = `${signed(gap[at])} s`;
    $('#gap-at').textContent = `Gap to your best at ${metres((at / n) * r.length)}`;
    if (r.map) $('#here').setAttribute('transform', `translate(${r.map.points[at].join(',')})`);
  }

  function setRacing(on) {
    $('#follow').classList.toggle('racing', on);
    $('#here').style.display = on ? 'none' : '';
    $('#pair').style.display = on ? '' : 'none';
    $('#worst').setAttribute('stroke-width', on ? 6 : 20);
    if (!on) $('#follow').setAttribute('viewBox', `0 0 1000 ${r.map.height}`);
  }

  function stop(at) {
    if (!frame) return;
    cancelAnimationFrame(frame);
    frame = 0;
    setRacing(false);
    $('#race').textContent = 'Race your best from here, in real time';
    if (at !== undefined) { state.at = at; showPosition(); }
  }

  function race() {
    const lap = r.laps[state.lap];
    const end = Math.max(best.time, lap.time);
    const height = (CAMERA * r.map.height) / 1000;
    let t = state.at < n - 5 ? lap.clock[state.at] : 0;
    let last = null;
    let shown = 0;
    setRacing(true);
    $('#race').textContent = 'Stop';
    const tick = (now) => {
      t += last === null ? 0 : Math.min(1, (now - last) / 1000);
      last = now;
      if (t >= end) { stop(n - 1); return; }
      const where = indexAt(lap.clock, t, lap.time);
      const [a, b] = [pointAt(r.map.points, indexAt(best.clock, t, best.time)), pointAt(r.map.points, where)];
      $('#lead').setAttribute('transform', `translate(${a.join(',')})`);
      $('#chase').setAttribute('transform', `translate(${b.join(',')})`);
      $('#follow').setAttribute('viewBox', `${(a[0] + b[0] - CAMERA) / 2} ${(a[1] + b[1] - height) / 2} ${CAMERA} ${height}`);
      if (now - shown > 90) { shown = now; state.at = clamp(Math.floor(where), 0, n - 1); showPosition(); }
      frame = requestAnimationFrame(tick);
    };
    frame = requestAnimationFrame(tick);
  }

  page.querySelectorAll('.dot').forEach((dot) => dot.addEventListener('click', () => { stop(); state.lap = Number(dot.dataset.lap); showLap(); }));
  $('#race')?.addEventListener('click', () => (frame ? stop() : race()));
  slider.addEventListener('input', () => { stop(); state.at = Number(slider.value); showPosition(); });
  $('#strips').addEventListener('pointermove', (e) => {
    if (!frame) { state.at = sampleAt(e, n); showPosition(); }
  });
  if (r.map) setRacing(false);
  showLap();
  return () => cancelAnimationFrame(frame);
}

function runs(r) {
  const times = r.laps.map((lap) => lap.time);
  const spread = Math.max(Math.max(...times) - Math.min(...times), 0.4);
  const low = Math.min(...times) - spread * 0.12;
  const high = Math.max(...times) + spread * 0.12;
  const top = (t) => ((t - low) / (high - low)) * 100;
  const step = [0.1, 0.2, 0.5, 1, 2, 5, 10, 20, 60].find((s) => (high - low) / s <= 4) ?? 120;
  const ticks = [];
  for (let t = Math.ceil(low / step) * step; t < high; t += step) if (top(t) > 9) ticks.push(t);
  const tickText = (t) => `${Math.floor((t + 1e-6) / 60)}:${((t + 1e-6) % 60).toFixed(step < 1 ? 1 : 0).padStart(step < 1 ? 4 : 2, '0')}`;
  return r.runs.map((name, run) => {
    const laps = r.laps.map((lap, i) => ({ ...lap, i })).filter((lap) => lap.run === run);
    const mean = laps.reduce((sum, lap) => sum + lap.time, 0) / laps.length;
    const left = (k) => (laps.length > 1 ? 14 + (k / (laps.length - 1)) * 82 : 55);
    return html`<div class="run"><div class="split"><strong>${name}</strong><span class="soft">Average ${lapTime(mean)}</span></div>
      <div class="dots">${ticks.map((t) => html`<span class="tick" aria-hidden="true" style="top:${top(t)}%">${tickText(t)}</span>`)}
      ${laps.map((lap, k) => {
        const text = `Lap ${lap.number}, ${lapTime(lap.time)}${lap.i === r.best ? ', your best' : ''}`;
        return html`<button class="dot ${lap.i === r.best ? 'best' : ''}" data-lap="${lap.i}" aria-label="${text}" title="${text}" style="left:${left(k)}%;top:${top(lap.time)}%"><span></span></button>`;
      })}</div><div class="split small soft"><span>First lap</span><span>Higher is faster</span><span>Last lap</span></div></div>`;
  });
}

function map(r) {
  const road = outline(r.map.points);
  return html`<svg id="follow" class="follow" viewBox="0 0 1000 ${r.map.height}" role="img" aria-label="Where you are on the track">
    <path class="road" d="${road}"/><path class="centre" style="stroke-width:1.6" d="${road}"/>
    <path id="worst" fill="none" stroke="var(--blue)" style="filter:var(--glow-blue)"/>
    <circle id="here" r="24" fill="var(--ink)" stroke="var(--ground)" stroke-width="6"/>
    <g id="pair"><circle id="chase" r="4.5" fill="var(--blue)" style="filter:var(--glow-blue)"/><circle id="lead" r="4.5" fill="var(--orange)" style="filter:var(--glow-line)"/></g></svg>`;
}

function charts(best, lap, gap, n) {
  const x = (i) => (i / (n - 1)) * 1200;
  const path = (values, y) => line(n, x, (i) => y(values[i]));
  const slow = Math.floor((Math.min(...best.speed, ...lap.speed) - 5) / 10) * 10;
  const fast = Math.ceil((Math.max(...best.speed, ...lap.speed) + 5) / 10) * 10;
  const speed = (v) => 98 - ((v - slow) / (fast - slow)) * 96;
  const pedal = (p) => 98 - p * 0.96;
  const most = Math.max(0.2, ...gap) * 1.1;
  const least = Math.min(-0.1, ...gap) * 1.1;
  const ahead = (g) => 100 - ((g - least) / (most - least)) * 100;
  const both = (key, y) => ({ a: path(best[key], y), b: path(lap[key], y) });
  return [
    { name: `Speed, ${slow} to ${fast} km/h`, height: 210, ...both('speed', speed), read: (i) => `${Math.round(best.speed[i])} and ${Math.round(lap.speed[i])} km/h` },
    { name: 'Time gap to your best', height: 110, b: path(gap, ahead), zero: ahead(0), read: (i) => `${signed(gap[i])} s` },
    { name: 'Brake pedal, 0 to 100%', height: 110, ...both('brake', pedal), read: (i) => `${best.brake[i]}% and ${lap.brake[i]}%` },
    { name: 'Throttle, 0 to 100%', height: 80, ...both('throttle', pedal), read: (i) => `${best.throttle[i]}% and ${lap.throttle[i]}%` },
  ];
}
