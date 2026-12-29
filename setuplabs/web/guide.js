import { ask, count, draw, html, inWords, sentence, shortTrack } from './common.js';

const partsOf = (t) => [['before', 'Your setup'], ['change', t.fix ? 'The change' : 'The other setup'], ['after', 'Your setup again']];
const query = (chosen, more = {}) => new URLSearchParams({ car: chosen.car, track: chosen.track, ...more });

/** General setup advice, and the test drive that shows whether a change works for this driver. */
export function showGuide(page, chosen) {
  const state = { guide: null, problem: 'push', place: 'entry', other: '', note: '' };
  let gone = false;
  let timer = 0;

  async function load() {
    clearTimeout(timer);
    try {
      const found = await ask(`/api/guide?${query(chosen)}`);
      if (gone) return;
      if (found.waiting) {
        if (!state.guide) draw(page, html`<section class="first waiting"><h1>Reading your files</h1><p class="lede" role="status">${found.waiting} to go.</p></section>`);
        timer = setTimeout(load, 800);
        return;
      }
      const changed = JSON.stringify(found) !== JSON.stringify(state.guide);
      state.guide = found;
      if (changed) show();
      if (found.test) timer = setTimeout(load, 10000);
    } catch (error) {
      if (gone) return;
      draw(page, html`<section class="first waiting"><h1>There is no advice to show yet.</h1><p class="lede">${error.message}</p>
        <div class="actions"><a class="go" href="#/files">Go to your files</a></div></section>`);
    }
  }

  async function send(what, more) {
    state.note = '';
    try {
      await ask(`/api/test/${what}?${query(chosen, more)}`, { method: 'POST' });
      if (what === 'start') window.scrollTo(0, 0);
    } catch (error) {
      state.note = error.message;
    }
    if (gone) return;
    state.guide = null;
    load();
  }

  function show() {
    const g = state.guide;
    const focused = document.activeElement?.dataset?.key;
    draw(page, html`<section class="first"><p class="where">${chosen.car} at ${shortTrack(chosen.track)}, ${g.setup || 'setup without a name'} <a href="#/files">Change</a></p>
      ${state.note && html`<p class="warn" role="alert" style="margin-top:14px">${state.note}</p>`}
      ${g.test ? testing(g.test) : advice(g, state)}</section>
      ${!g.test && wholeSetup(g)}${g.done.length > 0 && history(g.done)}${g.others.length > 0 ? comparing(g, state) : noOthers()}`);
    page.querySelectorAll('[data-problem]').forEach((b) => b.addEventListener('click', () => {
      state.problem = b.dataset.problem;
      const { places } = g.problems.find((p) => p.id === state.problem);
      if (!places.some((p) => p.id === state.place)) state.place = places[0].id;
      show();
    }));
    page.querySelectorAll('[data-place]').forEach((b) => b.addEventListener('click', () => { state.place = b.dataset.place; show(); }));
    page.querySelectorAll('[data-fix]').forEach((b) => b.addEventListener('click', () => send('start', { fix: b.dataset.fix })));
    page.querySelector('#finish')?.addEventListener('click', () => send('finish'));
    page.querySelector('#drop')?.addEventListener('click', () => send('drop'));
    const pickOther = page.querySelector('#other');
    pickOther?.addEventListener('change', () => { state.other = pickOther.value; compare(); });
    if (state.other) compare();
    if (focused) [...page.querySelectorAll('[data-key]')].find((b) => b.dataset.key === focused)?.focus();
  }

  async function compare() {
    const name = state.other;
    const box = page.querySelector('#differences');
    if (!name) { draw(box, html``); return; }
    let shown;
    try {
      shown = differences(await ask(`/api/compare?${query(chosen, { with: name })}`));
    } catch (error) {
      shown = html`<p class="lede">${error.message}</p>`;
    }
    if (!gone && name === state.other && box.isConnected) draw(box, shown);
  }

  draw(page, html`<section class="first waiting"><p class="lede">Reading your setup.</p></section>`);
  load();
  return () => { gone = true; clearTimeout(timer); };
}

function advice(g, state) {
  const problem = g.problems.find((p) => p.id === state.problem);
  const place = problem.places.find((p) => p.id === state.place) ?? problem.places[0];
  const first = Math.max(0, place.fixes.findIndex((f) => !f.tried));
  const button = (kind, item, on) => html`<button data-${kind}="${item.id}" data-key="${kind} ${item.id}" aria-pressed="${on}">${item.label}</button>`;
  return html`<h1 style="margin-top:10px">What is the car doing?</h1>
    <p class="lede">Pick what bothers you most. These ideas are general setup knowledge from published guides. Your laps haven't proven them, so test one before you trust it.</p>
    <div class="choices" role="group" aria-label="Problem">${g.problems.map((p) => button('problem', p, p === problem))}</div>
    ${problem.places.length > 1 && html`<h3 style="margin-top:22px">Where?</h3><div class="choices" role="group" aria-label="Where">${problem.places.map((p) => button('place', p, p === place))}</div>`}
    <div class="fixes">${place.fixes.map((fix, i) => card(fix, i === first))}</div>
    ${!place.fixes.length && html`<p class="lede">This car has no setting the guides use for that.</p>`}
    ${g.visible !== null && html`<p class="soft" style="margin-top:22px;max-width:44em">Going by how much your laps vary, a test can show a difference of about ${g.visible.toFixed(1)} s at best. A smaller one will come out as no clear difference.</p>`}`;
}

function card(fix, first) {
  return html`<article class="fix"><div class="split"><span class="badge">${fix.tried ? `Tested: ${fix.tried.says}` : 'Not proven on your laps'}</span>${first && html`<span class="soft small">${fix.tried ? 'Try it again' : 'Try this first'}</span>`}</div>
    <h2>${fix.setting}</h2><p class="do">${fix.do}</p>
    <p class="soft">${fix.target ? html`${fix.now} now, so try <strong>${fix.target}</strong> or the nearest step.` : `${fix.now} now. Use the garage to see which way is ${fix.do.split(' ').pop()}.`}</p>
    <p><strong>Why:</strong> ${fix.why}</p><p><strong>Watch for:</strong> ${fix.cost}</p>
    ${fix.warning && html`<p class="warn">${fix.warning}</p>`}
    <p class="small soft">From ${fix.sources.map((s, n) => html`${n > 0 && ' and '}<a href="${s.url}" target="_blank" rel="noreferrer">${s.name}</a>`)}</p>
    <button class="${first ? 'go' : 'open'}" data-fix="${fix.id}">Test this</button></article>`;
}

/** Starts a test of a setup from anywhere, against the one last driven here. */
function wholeSetup(g) {
  return html`<section class="panel"><h2>Test a whole setup</h2><p class="lede">Find out if a setup you bought or downloaded is faster for you. Drive four laps on yours, eight on the other one, then four on yours again.</p>
    <p class="soft" style="margin-top:14px;max-width:48em">Yours is ${g.setup ? html`<strong>${g.setup}</strong>` : 'the setup without a name'}, the one you last drove here on ${g.when}. To use another as yours, drive a few laps on it first. You don\u2019t need to add the other one. An .sto file is fine: load it in iRacing, and SetupLabs reads its settings from your telemetry.${g.visible !== null && ` Your laps vary, so only a difference of about ${g.visible.toFixed(1)} s or more is likely to show.`}</p>
    <div class="actions" style="margin-top:24px"><button class="go" data-fix="whole" data-key="whole">Start this test</button></div></section>`;
}

function testing(t) {
  const parts = partsOf(t);
  const next = parts.find(([part]) => t.laps[part] < t.goal[part]);
  const what = t.fix ? changeName(t.fix) : t.other?.name || 'another setup';
  return html`<h1 style="margin-top:10px">${t.verdict && t.complete ? headline(t.verdict, t.fix) : `Testing: ${what}`}</h1>
    ${t.verdict && html`<p class="lede">${t.complete ? `You tested: ${what}. ` : 'So far: '}${range(t.verdict, t.fix)}</p>`}
    ${t.other?.fuel && html`<p class="warn" style="margin-top:20px">${fuelNote(t.other.fuel)}</p>`}
    ${next && html`<p class="lede">${step(next[0], t)}</p>`}
    <div class="parts">${parts.map(([part, label], i) => html`<div class="part ${next?.[0] === part ? 'now' : ''}"><div class="split"><strong>${i + 1}. ${label}</strong><span>${t.laps[part] > t.goal[part] ? `${t.laps[part]} laps, ${t.goal[part]} needed` : `${t.laps[part]} of ${t.goal[part]} laps`}</span></div>
      <span class="bar" aria-hidden="true"><span class="${next?.[0] === part ? 'hot' : ''}" style="width:${Math.min(100, (t.laps[part] / t.goal[part]) * 100)}%"></span></span>
      <p class="soft small">${part !== 'change' ? 'Exactly as you saved it.' : t.fix ? `${t.fix.now} now${t.fix.target ? `, then ${t.fix.target}` : ''}. ${t.fix.do}.` : t.other?.name || 'Load it in iRacing as it came, and don\u2019t adjust it between runs.'}</p></div>`)}</div>
    ${t.fix?.warning && html`<p class="warn" style="margin-top:20px">${t.fix.warning}</p>`}
    <ul class="tips"><li>Keep the weather fixed, and start each part with the same fuel.</li>
      <li>A telemetry file holds only one setup. Press Alt+L in iRacing to stop recording before you change it, then again to start a new file.</li>
      <li>${'Usable laps are counted by themselves as the files appear. If you drive on another computer, add them on the Files screen.'}</li></ul>
    ${t.runs.length > 0 && html`<table class="rows" style="margin-top:22px;max-width:760px"><thead><tr><th scope="col">Recorded</th><th scope="col">Usable laps</th><th scope="col">Counts as</th></tr></thead><tbody>
      ${t.runs.map((run) => html`<tr><th scope="row">${run.when}</th><td>${run.laps}</td><td>${run.part === 'other' ? `Left out: ${run.note}` : run.part === 'between' ? 'Your setup, in the middle of the test' : parts.find(([p]) => p === run.part)[1]}</td></tr>`)}</tbody></table>`}
    <div class="actions" style="margin-top:28px">${t.verdict && html`<button class="go" id="finish">Finish and keep the result</button>`}<button class="open" id="drop">Drop this test</button></div>
    ${t.other && html`<h2 style="margin-top:48px">What the other setup changes</h2>${differences(t.other.differences, WHOLE_ADVICE)}`}`;
}

const changeName = (fix) => `${fix.setting}, ${fix.do.charAt(0).toLowerCase()}${fix.do.slice(1)}`;
const WHOLE_ADVICE = 'The test judges them together, so it can\u2019t say which one helped.';

const fuelNote = ([mine, theirs]) => `The two setups carry different fuel: ${Math.round(mine)} L in yours and ${Math.round(theirs)} L in the other. Extra fuel makes a car slower, so set both to the same amount for a fair test.`;

function step(part, t) {
  const left = t.goal[part] - t.laps[part];
  const laps = `${inWords(left)} ${t.laps[part] ? 'more ' : ''}clean ${left === 1 ? 'lap' : 'laps'}`;
  if (part === 'before') return `Next: drive ${laps} on your setup, without changing anything.`;
  if (part === 'change') return `Next: ${t.fix ? 'make this one change' : 'load the other setup'}, then drive ${laps}.`;
  return `Next: go back to your setup and drive ${laps}. This shows how much of the gap was you getting quicker.`;
}

const headline = (v, fix) => (v.says === 'no clear difference' ? 'No clear difference.' : `The ${fix ? 'change' : 'other setup'} was ${v.says}.`);

function range(v, fix) {
  const edge = (x) => `${Math.abs(x).toFixed(2)}\u00a0s ${x < 0 ? 'slower' : 'faster'}`;
  const about = `The ${fix ? 'change' : 'other setup'} was about ${edge(v.gain)} per lap, and could be anywhere from ${edge(v.low)} to ${edge(v.high)}.`;
  return v.says === 'no clear difference' ? `${about} That's too close to call.` : about;
}

function history(done) {
  return html`<section class="panel"><h2>What you have tested here</h2><table class="rows" style="margin-top:20px"><thead><tr><th scope="col">Change</th><th scope="col">Result</th><th scope="col">Details</th></tr></thead><tbody>
    ${done.map(({ what, name, result }) => html`<tr><th scope="row">${what ? changeName(what) : `Whole setup: ${name || 'no name'}`}</th><td>${sentence(result.says)}</td><td>${range(result, what)}${result.fuel && ` ${fuelNote(result.fuel)}`}</td></tr>`)}</tbody></table></section>`;
}

const HOW = 'To add one, open it in iRacing\u2019s garage, export it, and add the .htm file on the Files screen. A telemetry file from another driver works too. iRacing encrypts .sto files, so those can\u2019t be read.';

const noOthers = () => html`<section class="panel"><h2>Compare with another setup</h2><p class="lede">There is no other setup for this car yet. ${HOW}</p></section>`;

function comparing(g, state) {
  return html`<section class="panel"><h2>Compare with another setup</h2><p class="lede">See what a setup you downloaded, or drove elsewhere, does differently. ${HOW}</p>
    <label class="pick">Setup<select id="other" data-key="other"><option value="">Pick one</option>${g.others.map((o) => html`<option value="${o.name}" ${o.name === state.other && 'selected'}>${[o.setup || 'No name', o.track && shortTrack(o.track), o.when].filter(Boolean).join(', ')}</option>`)}</select></label>
    <div id="differences" aria-live="polite"></div></section>`;
}

function differences({ rows, otherUnits, missing }, advice = 'Try them one at a time, or you won\u2019t know which one helped.') {
  const notes = [otherUnits > 0 && `${count(otherUnits, 'setting')} left out because the units differ.`, missing > 0 && `${count(missing, 'setting')} not found in the other setup.`].filter(Boolean).join(' ');
  if (!rows.length) return html`<p class="lede">${notes ? 'The settings they share are the same.' : 'They are the same.'} ${notes}</p>`;
  return html`<p style="margin-top:22px">${count(rows.length, 'setting differs', 'settings differ')}. ${advice} ${notes}</p>
    <table class="rows" style="margin-top:12px;max-width:760px"><thead><tr><th scope="col">Setting</th><th scope="col">Yours</th><th scope="col">Theirs</th></tr></thead>
    <tbody>${rows.map(([name, a, b]) => html`<tr><th scope="row">${name}</th><td>${a}</td><td>${b}</td></tr>`)}</tbody></table>`;
}
