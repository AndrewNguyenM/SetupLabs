import { askTwice } from './account.js';
import { ask, count, draw, html, resultPath, sendFile, sentence, shortTrack } from './common.js';

export function showFiles(page, pick, hosted) {
  const state = { library: null, chosen: pick.get(), answer: null, note: '', adding: false };
  let gone = false;
  let timer = 0;
  let asked = 0;

  draw(page, html`<section class="first"><h1 id="total">Looking for your laps</h1>
    <div class="add"><div><p style="font-size:19px;font-weight:700">Add telemetry, a garage export or a Garage 61 lap</p><p class="soft" id="folder"></p></div>
    <label class="go">Choose files<input type="file" multiple accept=".ibt,.htm,.html,.csv"></label><p class="said" role="status" hidden></p></div>
    <div id="library"></div></section>`);
  const $ = (selector) => page.querySelector(selector);

  async function refresh() {
    clearTimeout(timer);
    try {
      state.library = await ask('/api/files');
    } catch (error) {
      if (!gone) $('#total').textContent = error.message;
      return;
    }
    if (gone) return;
    const usable = state.library.files.filter((f) => f.usable);
    if (!usable.some((f) => f.car === state.chosen?.car && f.track === state.chosen?.track)) {
      if (!state.library.waiting) choose(usable[0] ?? null);
    } else if (!state.answer) check();
    show();
    timer = setTimeout(next, state.library.waiting ? 800 : 10000);
  }

  /** A hidden page stops asking, so that a server with nothing to do can go to sleep. */
  function next() {
    if (gone) return;
    if (document.hidden) document.addEventListener('visibilitychange', next, { once: true });
    else refresh();
  }

  function choose(file) {
    state.chosen = file && { car: file.car, track: file.track };
    state.answer = null;
    if (file) { pick.set(state.chosen); check(); }
  }

  /** Follows the analysis of the chosen car and track. */
  async function check(start = false) {
    const mine = ++asked;
    const chosen = state.chosen;
    const current = () => !gone && mine === asked;
    try {
      let answer = await ask(resultPath(chosen), start ? { method: 'POST' } : {});
      while (current()) {
        state.answer = answer;
        showChosen();
        if (!['waiting', 'working'].includes(answer.state)) return;
        await new Promise((done) => { setTimeout(done, 700); });
        if (current()) answer = await ask(resultPath(chosen));
      }
    } catch (error) {
      if (current()) { state.answer = { state: 'failed', error: error.message }; showChosen(); }
    }
  }

  function show() {
    const { files, waiting, folder, folderFound, sheets, others } = state.library;
    const laps = files.reduce((sum, f) => sum + f.usable, 0);
    const cars = new Set(files.filter((f) => f.car).map((f) => f.car)).size;
    $('#total').textContent = waiting ? `Reading your files. ${waiting} to go.`
      : files.length ? `${count(files.length, 'file')}, ${count(laps, 'usable lap')}, ${count(cars, 'car')}.` : 'No telemetry yet.';
    $('#folder').textContent = hosted ? 'iRacing saves telemetry in Documents\\iRacing\\telemetry. Press Alt+L in the car to record. Files you add are kept in your account.'
      : folderFound ? `New files in ${folder} show up by themselves. You can also add .ibt files from anywhere else.`
      : `There is no folder at ${folder}. Add .ibt files here, or start the app with --folder.`;
    // Redrawing would lose the keyboard focus, so only do it when something changed.
    const key = JSON.stringify([files, sheets, others, state.chosen]);
    if (key === show.last && $('#chosen')) return;
    show.last = key;
    const focused = document.activeElement?.dataset?.cell;
    draw($('#library'), html`${files.length > 0 && grid(files, state.chosen)}<div id="chosen" style="margin-top:40px"></div>${broken(files)}${extras([...sheets, ...others])}`);
    removable($('#library'));
    page.querySelectorAll('[data-cell]').forEach((cell) => cell.addEventListener('click', () => {
      const [car, track] = JSON.parse(cell.dataset.cell);
      choose({ car, track });
      show();
      showChosen();
    }));
    if (focused) [...page.querySelectorAll('[data-cell]')].find((c) => c.dataset.cell === focused)?.focus();
    showChosen();
  }
  show.last = '';

  function showChosen() {
    const box = $('#chosen');
    if (!box || !state.chosen) return;
    const { car, track } = state.chosen;
    const files = state.library.files.filter((f) => f.car === car && f.track === track);
    if (!files.length) return;
    const [text, action] = status(state.answer, files);
    draw(box, html`<div class="split" style="align-items:center"><div><h3 class="x" style="font-size:26px">${car} at ${shortTrack(track)}</h3><p class="soft" style="margin-top:6px" role="status">${text}</p></div>
      ${action === 'open' ? html`<a class="go" href="#/result">Open the result</a>` : action && html`<button class="go" id="analyze">${action}</button>`}</div>
      <div class="scroll" tabindex="0" role="region" aria-label="Files" style="margin-top:16px"><table class="rows" style="min-width:560px"><thead><tr><th scope="col" style="width:30%">Recorded</th><th scope="col" style="width:34%">Setup</th><th scope="col">Laps</th><th scope="col">Usable</th><th scope="col"><span class="unseen">Remove</span></th></tr></thead>
      <tbody>${files.map((f) => html`<tr><th scope="row">${f.when}</th><td>${f.setup || 'None in the file'}</td><td>${f.laps}</td><td>${f.usable}</td><td>${f.added && remover(f.name)}</td></tr>`)}</tbody></table></div>`);
    removable(box);
    $('#analyze')?.addEventListener('click', () => check(true));
  }

  function removable(box) {
    box.querySelectorAll('[data-remove]').forEach((button) => {
      if (button.dataset.ready) return;
      button.dataset.ready = '1';
      askTwice(button, 'Delete it?', async () => {
        try {
          await ask(`/api/files/remove?${new URLSearchParams({ name: button.dataset.remove })}`, { method: 'POST' });
          say('');
          state.answer = null;
        } catch (error) {
          say(error.message);
        }
        if (!gone) refresh();
      });
    });
  }

  async function add(files) {
    if (state.adding || !files.length) return;
    state.adding = true;
    const problems = [];
    let done = 0;
    let sheets = 0;
    let laps = 0;
    for (const [i, file] of files.entries()) {
      const what = `Adding ${i + 1} of ${files.length}: ${file.name}`;
      say(what);
      try {
        const added = await sendFile(file, (part) => say(part < 1 ? `${what} (${Math.floor(part * 100)}%)` : `${what} (reading it)`));
        done += 1;
        if (added.sheet) sheets += 1;
        else if (added.lap) laps += 1;
        else if (added.usable) choose(added);
      } catch (error) {
        problems.push(`${file.name}: ${error.message}`);
      }
      if (gone) return;
    }
    state.adding = false;
    say([done && `Added ${count(done, 'file')}.`, sheets && 'Compare garage exports on the Guide screen.', laps && 'Compare Garage 61 laps on the Driving screen.', ...problems].filter(Boolean).join(' '));
    refresh();
  }

  function say(text) {
    if (gone) return;
    $('.said').hidden = !text;
    $('.said').textContent = text;
  }

  $('input').addEventListener('change', (e) => { add([...e.target.files]); e.target.value = ''; });
  const zone = $('.add');
  for (const kind of ['dragover', 'dragleave', 'drop']) {
    zone.addEventListener(kind, (e) => {
      e.preventDefault();
      zone.classList.toggle('over', kind === 'dragover');
      if (kind === 'drop') add([...e.dataTransfer.files]);
    });
  }
  refresh();
  return () => { gone = true; clearTimeout(timer); };
}

function status(answer, files) {
  if (!files.some((f) => f.usable)) return ['No usable laps in these files.'];
  if (!answer) return ['Checking for a result.'];
  if (answer.state === 'ready') {
    const { ideas } = answer.result;
    if (!ideas.length) return ['Analyzed. There is too little to judge the setup.', 'open'];
    return [ideas.some((i) => i.testIt) ? 'Analyzed. There is a change worth a test drive.' : 'Analyzed. The answer is to keep your setup.', 'open'];
  }
  if (answer.state === 'new') return [`Not analyzed yet. It will read ${count(answer.files, 'file')} from this car and usually takes a minute or two.`, 'Analyze'];
  if (answer.state === 'failed') return [sentence(answer.error), 'Try again'];
  return [answer.step ? sentence(answer.step) : 'Waiting for another analysis to finish.'];
}

function grid(files, chosen) {
  const laps = new Map();
  for (const f of files) {
    if (!f.car) continue;
    const key = JSON.stringify([f.car, f.track]);
    laps.set(key, (laps.get(key) ?? 0) + f.usable);
  }
  const most = Math.max(1, ...laps.values());
  const byLaps = (index) => {
    const totals = new Map();
    for (const [key, n] of laps) { const name = JSON.parse(key)[index]; totals.set(name, (totals.get(name) ?? 0) + n); }
    return [...totals].sort((a, b) => b[1] - a[1]).map(([name]) => name);
  };
  const [cars, tracks] = [byLaps(0), byLaps(1)];
  return html`<h2 style="margin-top:52px">Pick a car and track</h2><p class="soft" style="margin-top:10px">Each number is how many usable laps you have there. Stronger orange means more.</p>
    <div class="scroll" tabindex="0" role="region" aria-label="Usable laps by car and track" style="margin-top:20px"><table class="grid" style="width:100%;max-width:${190 + tracks.length * 160}px;min-width:${190 + tracks.length * 86}px"><thead><tr><th scope="col" style="width:190px;text-align:left" class="soft">Car</th>
    ${tracks.map((t) => html`<th scope="col" title="${t}">${shortTrack(t)}</th>`)}</tr></thead><tbody>
    ${cars.map((car) => html`<tr><th scope="row">${car}</th>${tracks.map((track) => {
      const key = JSON.stringify([car, track]);
      const n = laps.get(key);
      if (n === undefined) return html`<td></td>`;
      const on = car === chosen?.car && track === chosen?.track;
      return html`<td><button data-cell="${key}" aria-pressed="${on}" aria-label="${car} at ${track}, ${count(n, 'usable lap')}" style="background:color-mix(in srgb, var(--orange) ${Math.round((n / most) * 55)}%, var(--panel))">${n}</button></td>`;
    })}</tr>`)}</tbody></table></div>`;
}

function broken(files) {
  const bad = files.filter((f) => f.error);
  return bad.length > 0 && html`<p class="soft" style="margin-top:28px">Skipped ${count(bad.length, 'file')} it can't read: ${bad.map((f) => f.name).join(', ')}.</p>`;
}

const remover = (name) => html`<button class="link" data-remove="${name}" aria-label="Remove ${name}">Remove</button>`;

function extras(names) {
  return names.length > 0 && html`<h3 style="margin-top:40px">Garage exports and laps to compare with</h3>
    <table class="rows" style="margin-top:8px"><tbody>${names.map((name) => html`<tr><th scope="row" style="overflow-wrap:anywhere">${name}</th><td>${remover(name)}</td></tr>`)}</tbody></table>`;
}
