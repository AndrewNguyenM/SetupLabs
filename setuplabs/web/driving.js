// The driving coach: the weakest corners, how good the braking is, and what to try.
import { count, draw, html, line, listed, metres, outline, sampleAt, shortTrack } from './common.js';
import { cornerMap, runCornerMap } from './cornermap.js';
import { name, ranked } from './losses.js';

const WORTH = 0.05; // typical loss, in seconds, below which a corner is fine as it is
const GRADES = { good: 'Good', close: 'Close', work: 'Needs work' };
const PARTS = {
  steady: ['Same braking point', 'brake at the same place every lap'],
  build: ['Quick first press', 'get to full pressure quickly'],
  pressure: ['Pressure in a straight line', 'press as hard as in your best stops'],
  trail: ['Braking into the turn', 'use the tires fully while you brake and turn'],
};
const PHASES = { entry: 'Before you turn in', middle: 'From turn-in to the slowest point', exit: 'On the way out' };

/** For a corner that no habit explains: where to look, by the part that costs most. */
const LOOK = {
  entry: ['Work on your braking here.', 'Compare the brake lines below. Look at where the pedal goes down, and how quickly it reaches its peak.'],
  middle: ['Work on the turn itself.', 'Compare the speed lines below up to their lowest point. Letting the brake off gradually, and turning in at the same place, keeps more speed.'],
  exit: ['Work on the way out.', 'Compare the throttle lines below. Look for a late start, or a second lift after you are already on the throttle. Both cost speed all the way to the next corner.'],
};

const kmh = (v) => `${Math.round(v)}\u00a0km/h`;
const percent = (v) => `${Math.min(Math.round(v * 100), 100)}%`;
const secs = (v) => `${v.toFixed(2)}\u00a0s`;

/** What each piece of advice says: a title, what was seen, and how to do it. */
const ADVICE = {
  arrive: (a, b, i) => ['Work on the corner before this one.', `You usually arrive at ${kmh(a.rest)}, against ${kmh(a.quick)} on your quicker passes.`,
    i > 0 ? `That speed was lost on the way out of section ${i}. Get back to full throttle sooner there.` : 'That speed was lost on the way out of the last corner of the lap before.'],
  early: (a) => ['Brake a little later.', `Your quicker passes brake about ${metres(a.quick - a.rest)} later.`, 'Move your braking point in steps of about 3 m, and stop when you start missing the corner.'],
  late: (a) => ['Brake a little earlier.', `Your quicker passes brake about ${metres(a.rest - a.quick)} earlier.`, 'Braking too late makes you miss the best line, and costs more on the way out than it wins going in.'],
  build: (a, b) => ['Press the brake faster.', a.proven ? `You usually take ${secs(a.rest)} to press the pedal properly, against ${secs(a.quick)} on your quicker passes.` : `You usually take ${secs(b.build)} to press the pedal properly.`,
    'Press hard at once while the car is straight, then ease off as it slows. The car can take the most braking at high speed, where it has the most downforce.'],
  pressure: (a, b) => ['Brake harder in a straight line.', a.proven ? `You usually use ${percent(a.rest)} of the grip, against ${percent(a.quick)} on your quicker passes.` : `You reach ${percent(b.pressure)} of what you manage in your best stops.`,
    b?.room >= 3 ? `First press harder from the same place. Once that feels safe, brake later in steps of about 3 m. There may be up to ${metres(b.room)} to gain.` : 'Press harder from the same place first, and only then move your braking point.'],
  trail: (a, b) => ['Use more grip as you turn in.', a.proven ? `Between turn-in and letting go of the brake you usually use ${percent(a.rest)} of the grip, against ${percent(a.quick)} on your quicker passes.` : `Between turn-in and letting go of the brake you use about ${percent(b.trail)} of the grip.`,
    'Carry a little more speed in, and let the brake off gradually as you add steering. If the rear steps out, let it off sooner.'],
  overslow: (a) => ['Carry more speed through the corner.', `You usually slow to ${kmh(a.rest)}. Your quicker passes only slow to ${kmh(a.quick)}.`, 'Come off the brake slightly sooner from the same braking point. Add speed in small steps, and keep the same line.'],
  rush: (a) => ['Slow down more before the corner.', `Your quicker passes slow to ${kmh(a.quick)}. You usually only slow to ${kmh(a.rest)}.`, 'Get the car turned first. A slower middle lets you go to full throttle sooner.'],
  coast: (a) => ['Spend less time off both pedals.', `You usually coast for ${secs(a.rest)}, against ${secs(a.quick)} on your quicker passes.`, 'Brake slightly later, or let the brake off more gradually, so that one pedal hands over to the other.'],
  power: (a) => ['Get to full throttle sooner.', `You usually get there ${metres(a.rest)} after the slowest point, against ${metres(a.quick)} on your quicker passes.`, 'Turn the car a little more before you press the throttle, so that you can press it once and keep it down.'],
  steady: (a, b) => ['Brake at the same place every lap.', `Half of your braking points fall within ${metres(b.spread)}, and the other half are further out.`, 'Pick something fixed beside the track and brake there every lap. Only then try moving it.'],
};

export function showDriving(page, r, asked) {
  if (!r.driving) {
    const few = r.laps.length < 3;
    draw(page, html`<section class="first waiting">${where(r)}<h1>${few ? 'Three laps are needed to coach you.' : 'There is too little here to coach you on.'}</h1>
      <p class="lede">${few ? `It compares your own laps with each other. You have ${count(r.laps.length, 'usable lap')} on this setup.` : 'It needs laps with hard braking, cornering and full throttle to measure how much grip the car has.'}</p></section>`);
    return;
  }
  const order = ranked(r);
  const picked = Number(asked.get('corner') ?? NaN);
  draw(page, html`${hero(r, order)}${corners(r, order, picked)}${braking(r)}
    <section class="panel"><h2>What this can and can't tell you.</h2><p class="lede">It compares you with yourself, not with a faster driver. A corner that you always drive the same way, but slowly, can look fine here. The grip figures are also your own: the most this car has shown on these laps.</p></section>`);

  const buttons = [...page.querySelectorAll('[data-corner]')];
  let stop = () => {};
  const choose = (index) => {
    stop();
    for (const b of buttons) b.setAttribute('aria-pressed', String(Number(b.dataset.corner) === index));
    for (const p of page.querySelectorAll('path[data-part]')) p.classList.toggle('on', Number(p.dataset.part) === index);
    stop = showCorner(page.querySelector('#corner'), r, index);
  };
  for (const b of buttons) b.addEventListener('click', () => choose(Number(b.dataset.corner)));
  for (const b of page.querySelectorAll('[data-go]')) {
    b.addEventListener('click', () => { choose(Number(b.dataset.go)); page.querySelector('#corners').scrollIntoView(); });
  }
  const start = r.losses.corners[picked] ? picked : order[0].index;
  choose(start);
  if (start === picked) page.querySelector('#corners').scrollIntoView();
  return () => stop();
}

const where = (r) => html`<p class="where">${r.car} at ${shortTrack(r.track)} <a href="#/files">Change</a></p>`;

function hero(r, order) {
  const top = order.filter((c) => c.typical >= WORTH).slice(0, 3);
  const places = top.map((c) => `section ${c.index + 1} (${secs(c.typical)})`);
  return html`<section class="hero"><div class="words">${where(r)}
    <h1>${top.length ? `Section ${top[0].index + 1} costs you most.` : 'No weak corners.'}</h1>
    <p class="lede">${top.length ? `You usually lose most time in ${listed(places)}, against your own quickest clean pass through each.` : 'You drive every corner about as well as your own best pass, every lap.'} ${brakingLine(r)}</p>
    <div class="actions"><button class="go" data-go="${order[0].index}">See what to work on</button></div></div>${r.map && trackMap(r, top)}</section>`;
}

function trackMap(r, top) {
  const { points, height } = r.map;
  const n = points.length;
  const stretch = (c) => points.slice(Math.floor(c.from * n), Math.ceil(c.to * n) + 1).map((p) => p.join(',')).join('L');
  const pins = top.map((c) => {
    const p = points[Math.round((c.metres / r.length) * n) % n];
    return html`<button class="pin weak" data-corner="${c.index}" aria-label="Show section ${c.index + 1}" style="left:${p[0] / 10}%;top:${(p[1] / height) * 100}%"><span>${c.index + 1}</span></button>`;
  });
  return html`<div class="map"><svg viewBox="0 0 1000 ${height}" role="img" aria-label="Map of the track with your weakest sections marked"><path class="road" d="${outline(points)}"/><path class="centre" d="${outline(points)}"/>
    ${top.map((c) => html`<path class="zone" data-part="${c.index}" d="M${stretch(c)}"/>`)}</svg>${pins}</div>`;
}

function corners(r, order, picked) {
  // A link from the Result screen can ask for a corner too small to be listed.
  const list = order.some((c) => c.index === picked) || !r.losses.corners[picked] ? order
    : [...order, { ...r.losses.corners[picked], index: picked }];
  const most = Math.max(order[0].typical, 0.01);
  return html`<section class="panel" id="corners"><h2>Your corners, weakest first.</h2>
    <div class="braking"><div class="list">${list.map((c) => html`<button class="stop" data-corner="${c.index}"><span class="x">${c.index + 1}</span>
    <span class="what"><span class="split"><strong>${metres(c.metres)}</strong><span>${secs(c.typical)}</span></span>
    <span class="bar" aria-hidden="true"><span class="hot" style="width:${(c.typical / most) * 100}%"></span></span></span></button>`)}
    <p class="small soft" style="margin-top:14px">Typical loss against your quickest clean pass. The distance is the slowest point of the section, and the numbers follow the lap.</p></div>
    <div class="chart" id="corner" style="position:static"></div></div></section>`;
}

function showCorner(box, r, index) {
  const corner = r.losses.corners[index];
  const coached = r.driving.corners[index];
  draw(box, html`<h3>Section ${index + 1}, slowest at ${metres(corner.metres)}</h3><p style="margin-top:6px">${summary(corner, coached)}</p>
    ${r.map && cornerMap(r, corner, coached)}
    ${advice(corner, coached, index)}
    <div class="halves" style="margin-top:32px;gap:28px 40px;grid-template-columns:repeat(auto-fit,minmax(min(300px,100%),1fr))">${phases(coached.phases)}${aims(coached.aims)}</div>
    ${traces(r, corner, coached)}`);
  const plots = [...box.querySelectorAll('.plot')];
  for (const plot of plots) {
    plot.addEventListener('pointermove', (e) => point(plots, r, corner, coached, sampleAt(e, span(r, corner).n)));
    plot.addEventListener('pointerleave', () => point(plots, r, corner, coached, null));
  }
  if (!r.map) return () => {};
  const { from, n } = span(r, corner);
  return runCornerMap(box, r, corner, coached, (at) => {
    point(plots, r, corner, coached, at === null || at < from || at >= from + n ? null : at - from);
  });
}

/** The part of the corner that costs most, if any stands out. */
function costliest(parts) {
  const worst = Object.entries(parts).sort((a, b) => b[1] - a[1])[0];
  return worst && worst[1] >= 0.03 ? worst : null;
}

function summary(corner, coached) {
  if (corner.typical < WORTH) return 'You drive this section about as well as your quickest pass on most laps. Leave it as it is.';
  const worst = costliest(coached.phases);
  const place = worst ? ` Most of it goes ${{ entry: 'before you turn in', middle: 'between turn-in and the slowest point', exit: 'on the way out' }[worst[0]]}.` : '';
  return `You usually lose ${secs(corner.typical)} here.${place}${coached.advice.length ? '' : ' No single habit explains it on these laps.'}`;
}

function advice(corner, coached, index) {
  if (coached.advice.length) return html`<div class="fixes">${coached.advice.map((a) => card(a, coached.braking, index))}</div>`;
  const worst = costliest(coached.phases);
  if (!worst || corner.typical < WORTH) return null;
  const [title, how] = LOOK[worst[0]];
  return html`<div class="fixes"><div class="fix"><div><span class="badge">Where to look</span></div><h2>${title}</h2><p>Your other passes lose ${secs(worst[1])} there against your quicker ones.</p><p class="soft">${how}</p></div></div>`;
}

function card(a, brakes, index) {
  const [title, seen, how] = ADVICE[a.key](a, brakes, index);
  return html`<div class="fix"><div><span class="badge">${a.proven ? 'Your laps show this' : 'General advice'}</span></div><h2>${title}</h2><p>${seen}</p><p class="soft">${how}</p></div>`;
}

function phases(parts) {
  const rows = Object.entries(parts);
  if (!rows.length) return null;
  const most = Math.max(...rows.map(([, lost]) => lost), 0.05);
  return html`<div><strong>Where in the corner the time goes</strong>${rows.map(([part, lost]) => html`<div style="margin-top:12px"><div class="split small"><span>${PHASES[part]}</span><span>${lost < 0.005 ? 'None' : secs(lost)}</span></div>
    <span class="bar" aria-hidden="true"><span class="hot" style="width:${(Math.max(lost, 0) / most) * 100}%"></span></span></div>`)}
    <p class="small soft" style="margin-top:12px">Average of your other passes against the quicker third. A slow exit is often caused earlier in the corner.</p></div>`;
}

const AIMS = {
  arrive: ['Speed on arrival', kmh], brake_at: ['Braking point', metres], peak: ['Hardest brake pedal', percent],
  slowest: ['Slowest speed', kmh], power: ['Full throttle after slowest point', metres],
};

function aims(found) {
  const rows = Object.entries(found).filter(([, pair]) => pair);
  return html`<div><table class="rows"><thead><tr><th scope="col">What to aim for</th><th scope="col">Quicker passes</th><th scope="col">Others</th></tr></thead>
    <tbody>${rows.map(([key, pair]) => html`<tr><th scope="row">${AIMS[key][0]}</th>${pair.map((v, i) => html`<td>${i ? AIMS[key][1](v) : html`<strong>${AIMS[key][1](v)}</strong>`}</td>`)}</tr>`)}</tbody></table></div>`;
}

function span(r, corner) {
  const size = r.laps[0].speed.length;
  const from = Math.floor(corner.from * size);
  return { size, from, n: Math.min(Math.ceil(corner.to * size), size - 1) - from + 1 };
}

const PLOTS = [['Speed', 'speed', 'km/h', 150], ['Brake pedal', 'brake', '%', 120], ['Throttle', 'throttle', '%', 80]];

function traces(r, corner, { usualLap }) {
  const { from, n } = span(r, corner);
  const cut = (lap, key) => r.laps[lap][key].slice(from, from + n);
  const pair = usualLap !== null && usualLap !== corner.quickest;
  const x = (i) => (i / (n - 1)) * 1000;
  return html`<div style="margin-top:32px"><div class="legend"><span><i style="--key:var(--orange)"></i>Quickest clean pass, ${name(r, corner.quickest)}</span>${pair && html`<span><i style="--key:var(--blue)"></i>A typical pass, ${name(r, usualLap)}</span>`}</div>
    ${PLOTS.map(([title, key, unit, height]) => {
      const best = cut(corner.quickest, key);
      const usual = pair ? cut(usualLap, key) : best;
      const [low, high] = key === 'speed' ? [Math.min(...best, ...usual) - 5, Math.max(...best, ...usual) + 5] : [0, 104];
      const y = (v) => height - ((v - low) / (high - low)) * height;
      const path = (values) => line(n, x, (i) => y(values[i]));
      return html`<div class="split small" style="margin-top:14px"><strong>${title}</strong><span class="read soft" data-key="${key}" data-unit="${unit}"></span></div>
        <div class="plot" style="height:${height}px;background:var(--ground)"><svg viewBox="0 0 1000 ${height}" preserveAspectRatio="none" role="img" aria-label="${title} by distance on both passes">
        ${pair && html`<path class="b" d="${path(usual)}"/>`}<path class="a" d="${path(best)}"/><path class="cross"/></svg></div>`;
    })}<div class="split small soft" style="margin-top:6px" aria-hidden="true"><span>${metres(corner.from * r.length)}</span><span>Distance round the lap</span><span>${metres(corner.to * r.length)}</span></div></div>`;
}

function point(plots, r, corner, { usualLap }, at) {
  const { size, from, n } = span(r, corner);
  for (const plot of plots) {
    plot.querySelector('.cross').setAttribute('d', at === null ? '' : `M${(at / (n - 1)) * 1000},0V200`);
    const read = plot.previousElementSibling.querySelector('.read');
    const value = (lap) => Math.round(r.laps[lap][read.dataset.key][from + at]);
    read.textContent = at === null ? '' : `${metres(((from + at) / size) * r.length)}: ${value(corner.quickest)}${usualLap === null ? '' : ` and ${value(usualLap)}`} ${read.dataset.unit}`;
  }
}

const zones = (r) => r.driving.corners.map((c, index) => ({ ...c.braking, index })).filter((z) => z.grade);

/** The part of braking that falls short where most time is lost, or nothing if none does. */
function weakest(r, found) {
  const cost = { good: 0, close: 0.4, work: 1 };
  const score = (part) => found.reduce((sum, z) => sum + (cost[z.grades[part]] ?? 0) * (r.losses.corners[z.index].typical + 0.01), 0);
  const part = Object.keys(PARTS).reduce((a, b) => (score(b) > score(a) ? b : a));
  return score(part) > 0 ? part : null;
}

function brakingLine(r) {
  const found = zones(r);
  if (!found.length) return '';
  const work = found.filter((z) => z.grade === 'work').length;
  const part = weakest(r, found);
  if (!work) return `Your braking holds up${part ? `. The part to polish is to ${PARTS[part][1]}` : ' everywhere'}.`;
  return `Your braking needs work in ${work} of ${count(found.length, 'braking zone')}. The first thing to work on is to ${PARTS[part][1]}.`;
}

function braking(r) {
  const found = zones(r);
  if (!found.length) return html`<section id="braking"><h2>There is too little braking to judge.</h2><p class="lede">You brake in no section on most of these laps.</p></section>`;
  const work = found.filter((z) => z.grade === 'work').length;
  const good = found.filter((z) => z.grade === 'good').length;
  const parts = Object.keys(PARTS).filter((part) => found.some((z) => z.grades[part]));
  const title = work ? `Your braking needs work in ${work} of ${count(found.length, 'zone')}.`
    : good === found.length ? 'Your braking is good everywhere.' : 'Your braking is close to good everywhere.';
  const value = { steady: (z) => `within ${metres(z.spread)}`, build: (z) => secs(z.build), pressure: (z) => percent(z.pressure), trail: (z) => percent(z.trail) };
  return html`<section id="braking"><h2>${title}</h2>
    ${!r.driving.limitSeen && html`<p class="lede warn">These laps may never have reached this car's braking limit, so pressure is not graded. In a practice session, press harder in a straight line until the ABS works or a wheel locks. That shows you how much is left.</p>`}
    <div class="scroll" tabindex="0" role="region" aria-label="Braking in each section" style="margin-top:28px"><table class="rows" style="min-width:${220 + parts.length * 170}px"><thead><tr><th scope="col">Section</th>${parts.map((part) => html`<th scope="col">${PARTS[part][0]}</th>`)}</tr></thead>
    <tbody>${found.map((z) => html`<tr><th scope="row"><button class="link" data-go="${z.index}">${z.index + 1}, ${metres(r.losses.corners[z.index].metres)}</button></th>
      ${parts.map((part) => html`<td>${z.grades[part] ? html`<span class="grade ${z.grades[part]}">${GRADES[z.grades[part]]}</span> <span class="soft small">${value[part](z)}</span>` : html`<span class="soft">Not judged</span>`}</td>`)}</tr>`)}</tbody></table></div>
    <div class="halves" style="margin-top:28px;gap:12px 48px"><p><strong>Same braking point.</strong> <span class="soft">How far apart the middle half of your braking points are. Within 6 m is good.</span></p>
    <p><strong>Quick first press.</strong> <span class="soft">Time from touching the pedal to pressing it properly. Under 0.35 s is good.</span></p>
    ${parts.includes('pressure') && html`<p><strong>Pressure in a straight line.</strong> <span class="soft">Grip used before you turn, as a share of your own best stops on this track. Only judged where you slow by 70 km/h or more, because lighter braking can be right elsewhere.</span></p>`}
    <p><strong>Braking into the turn.</strong> <span class="soft">Share of the tires' grip you use while you brake and turn together. 90% is good. Not judged where you slow by less than 45 km/h.</span></p></div>
    <p class="soft small" style="margin-top:18px;max-width:52em">The lines between good, close and needs work are rules of thumb, not iRacing's. Start with the sections that lose most time.</p></section>`;
}
