import { count, draw, html, inWords, sentence, shortTrack, signed } from './common.js';

const CROSS = html`<svg width="15" height="15" viewBox="0 0 16 16" aria-hidden="true"><path d="M3,3L13,13M13,3L3,13" stroke="var(--orange)" stroke-width="3"/></svg>`;
const TICK = html`<svg width="15" height="15" viewBox="0 0 16 16" aria-hidden="true"><path d="M2,9L6,13L14,3" fill="none" stroke="var(--ink)" stroke-width="3"/></svg>`;

export function showSetup(page, r) {
  draw(page, html`<section class="first"><p class="where">${r.car} at ${shortTrack(r.track)}${r.setup && `, ${r.setup}`}</p>
    <h1 style="margin-top:10px">${title(r)}</h1>
    <p class="lede">${r.problem ? sentence(r.problem) : 'A change is only worth a test drive if it passes every check that applies to it. Until then, the answer is to keep what you have.'}</p>
    ${r.ideas.length > 0 && checks(r)}</section>${r.problem ? null : simulator(r)}${garage(r)}`);
}

function title(r) {
  const n = r.ideas.length;
  const good = r.ideas.filter((idea) => idea.testIt).length;
  if (!n) return 'It could not judge any change yet.';
  if (good) return `It tried ${count(n, 'idea').replace(n, inWords(n))}. ${sentence(inWords(good)).slice(0, -1)} ${good === 1 ? 'is' : 'are'} worth a test drive.`;
  if (n === 1) return 'It tried one idea and rejected it.';
  return `It tried ${inWords(n)} ideas and rejected ${n === 2 ? 'both' : `all ${inWords(n)}`}.`;
}

function answer({ passed, note }) {
  if (passed === null) return html`<span class="soft">${note}</span>`;
  return html`<span class="answer">${passed ? TICK : CROSS}<span>${passed ? 'Yes' : 'No'}${note && `, ${note}`}</span></span>`;
}

function checks(r) {
  const physics = [...new Set(r.ideas.flatMap((idea) => idea.checks[0].reasons))];
  return html`<div class="scroll" tabindex="0" role="region" aria-label="Checks on each idea" style="margin-top:32px"><table class="rows" style="min-width:${360 + r.ideas.length * 170}px">
    <thead><tr><th scope="col" style="width:34%">Check</th>${r.ideas.map((idea) => html`<th scope="col">${idea.name}</th>`)}</tr></thead><tbody>
    <tr><th scope="row">Its best idea</th>${r.ideas.map((idea) => html`<td>${idea.change ? sentence(idea.change).slice(0, -1) : 'No change helps'}</td>`)}</tr>
    ${r.ideas[0].checks.map((check, i) => html`<tr><th scope="row">${check.name}</th>${r.ideas.map((idea) => html`<td>${answer(idea.checks[i])}</td>`)}</tr>`)}
    </tbody></table></div>${physics.length > 0 && html`<p class="lede">The spring readings look wrong: ${physics.join('; ')}.</p>`}`;
}

function simulator(r) {
  const sessions = [...r.sessions].sort((a, b) => Math.abs(a.error) - Math.abs(b.error));
  const missed = sessions.filter((s) => Math.abs(s.error) > r.maxError);
  if (!sessions.length) {
    return html`<section class="panel"><h2>The simulator hasn't been checked yet.</h2><p class="lede">It is tuned on your best lap here. To know if it can be trusted, it has to predict a session it wasn't tuned on. Drive another run with this car and the same wing.</p></section>`;
  }
  const errors = sessions.map((s) => s.error);
  const low = Math.min(-r.maxError * 1.6, ...errors.map((e) => e * 1.15));
  const high = Math.max(r.maxError * 1.6, ...errors.map((e) => e * 1.15));
  const x = (e) => ((e - low) / (high - low)) * 100;
  const places = [...new Set(missed.map((s) => s.track))];
  const heading = !missed.length ? 'The simulator held up on your other sessions.'
    : places.length === 1 && missed.length > 1 ? `The simulator isn't reliable at ${shortTrack(places[0])} yet.`
      : `The simulator missed on ${missed.length} of ${count(sessions.length, 'session')}.`;
  return html`<section class="panel"><div class="halves"><div><h2>${heading}</h2>
    <p style="margin-top:16px;max-width:34em">It is tuned on your best lap here, then has to predict your quickest lap in ${count(sessions.length, 'session')} it wasn't tuned on. It needs to be within ${r.maxError} s on every one.</p></div>
    <div><div class="split small soft" style="margin-bottom:8px"><span>Session</span><span>Simulator error. The shaded band is within ${r.maxError} s.</span></div>
    ${sessions.map((s) => {
      const bad = Math.abs(s.error) > r.maxError;
      const name = s.name.replace(s.track, shortTrack(s.track));
      return html`<div class="session"><span class="name">${name}</span><span class="line" aria-hidden="true"><span class="band" style="left:${x(-r.maxError)}%;width:${x(r.maxError) - x(-r.maxError)}%"></span><span class="mark ${bad ? 'bad' : ''}" style="left:${x(s.error)}%"></span></span>
        <span class="error">${bad ? html`<strong>${signed(s.error)} s</strong>` : `${signed(s.error)} s`}</span></div>`;
    })}</div></div></section>`;
}

const table = (columns, rows) => html`<table class="rows"><thead><tr>${columns.map((c, i) => html`<th scope="col" style="width:${i ? '' : '46%'}">${c}</th>`)}</tr></thead>
  <tbody>${rows.map(([name, ...values]) => html`<tr><th scope="row">${name}</th>${values.map((v) => html`<td>${v}</td>`)}</tr>`)}</tbody></table>`;

function garage(r) {
  if (!r.garage) return html`<section><h2>Your garage sheet</h2><p class="lede">There is no setup in this telemetry file.</p></section>`;
  const { judged, axles, car } = r.garage;
  const part = (name, columns, rows) => rows.length > 0 && html`<div><h3 style="margin-bottom:8px">${name}</h3>${table(columns, rows)}</div>`;
  const sides = ['Setting', 'Front', 'Rear'];
  return html`<section><h2>Your garage sheet</h2><div class="halves" style="margin-top:28px;align-items:start">
    <div style="display:grid;gap:36px">${part('It can judge these', sides, judged)}${part('Whole car, not judged yet', ['Setting', 'Value'], car)}</div>
    <div>${part('Front and rear, not judged yet', sides, axles)}
    <p class="soft" style="margin-top:14px">It won't suggest changes to the settings it can't judge, because the simulator doesn't model them.</p></div></div></section>`;
}
