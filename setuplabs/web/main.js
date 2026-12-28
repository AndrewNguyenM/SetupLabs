import { ask, draw, html, resultPath, sentence, shortTrack } from './common.js';
import { showDriving } from './driving.js';
import { showFiles } from './files.js';
import { showGuide } from './guide.js';
import { showLaps } from './laps.js';
import { showResult } from './result.js';
import { showSetup } from './setup.js';

const SCREENS = { result: showResult, driving: showDriving, laps: showLaps, setup: showSetup };
const TITLES = { result: 'Result', driving: 'Driving', laps: 'Laps', setup: 'Setup', guide: 'Guide', files: 'Files' };
const KEY = 'setuplabs-pick';

export const pick = {
  get() {
    try { return JSON.parse(localStorage.getItem(KEY)); } catch { return this.kept ?? null; }
  },
  set(value) {
    this.kept = value;
    try { localStorage.setItem(KEY, JSON.stringify(value)); } catch { /* kept until reload */ }
  },
};

const page = document.getElementById('page');
let leave = () => {};
let visit = 0;

async function show() {
  const name = location.hash.slice(2).split('?')[0] || (pick.get() ? 'result' : 'files');
  const screen = TITLES[name] ? name : 'files';
  const mine = ++visit;
  const current = () => mine === visit;
  leave();
  leave = () => {};
  for (const link of document.querySelectorAll('nav a')) {
    if (link.hash === `#/${screen}`) link.setAttribute('aria-current', 'page');
    else link.removeAttribute('aria-current');
  }
  document.title = `${TITLES[screen]} | SetupLabs`;
  window.scrollTo(0, 0);
  if (screen === 'files') {
    leave = showFiles(page, pick);
    return;
  }
  const chosen = pick.get();
  if (!chosen) {
    message(chosen, 'Pick a car and track first.', 'The Files screen shows what you have driven.');
    return;
  }
  if (screen === 'guide') {
    leave = showGuide(page, chosen);
    return;
  }
  const result = await waitFor(chosen, current);
  if (result && current()) leave = SCREENS[screen](page, result, new URLSearchParams(location.hash.split('?')[1])) ?? leave;
}

/** Shows how the analysis is going until there is a result. Gives up if the person leaves. */
async function waitFor(chosen, current) {
  try {
    let answer = await ask(resultPath(chosen));
    while (current()) {
      if (answer.state === 'ready') return answer.result;
      if (answer.state === 'failed') {
        message(chosen, 'The analysis stopped.', sentence(answer.error), 'Try again');
        return null;
      }
      if (answer.state === 'new') {
        message(chosen, 'Not analyzed yet.', 'It usually takes a minute or two.', 'Analyze');
        return null;
      }
      progress(chosen, answer);
      await new Promise((done) => { setTimeout(done, 700); });
      if (current()) answer = await ask(resultPath(chosen));
    }
  } catch (error) {
    if (current()) message(chosen, 'There is no result to show.', error.message);
  }
  return null;
}

const where = (chosen) => chosen && html`<p class="where">${chosen.car} at ${shortTrack(chosen.track)} <a href="#/files">Change</a></p>`;

function progress(chosen, answer) {
  const step = answer.step ? sentence(answer.step) : 'Waiting for another analysis to finish.';
  if (!page.querySelector('.pulse')) {
    draw(page, html`<section class="first waiting">${where(chosen)}
      <h1>Analyzing your laps</h1><p class="lede" role="status"></p><div class="pulse"></div></section>`);
  }
  const status = page.querySelector('[role=status]');
  if (status.textContent !== step) status.textContent = step;
}

function message(chosen, title, text, action) {
  draw(page, html`<section class="first waiting">${where(chosen)}<h1>${title}</h1><p class="lede">${text}</p>
    <div class="actions">${action && html`<button class="go">${action}</button>`}
    <a class="${action ? 'open' : 'go'}" href="#/files">Go to your files</a></div></section>`);
  page.querySelector('button')?.addEventListener('click', async () => {
    try {
      await ask(resultPath(chosen), { method: 'POST' });
      show();
    } catch (error) {
      message(chosen, 'There is no result to show.', error.message);
    }
  });
}

window.addEventListener('hashchange', () => { show(); page.focus(); });
show();
