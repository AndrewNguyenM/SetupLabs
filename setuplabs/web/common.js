// Helpers shared by the screens.

class Markup {
  constructor(text) { this.text = text; }
  toString() { return this.text; }
}

const ESCAPES = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };

function write(value) {
  if (value instanceof Markup) return value.text;
  if (Array.isArray(value)) return value.map(write).join('');
  if (value === null || value === undefined || value === false) return '';
  return String(value).replace(/[&<>"']/g, (c) => ESCAPES[c]);
}

/** Builds HTML. Everything put into it is escaped, because names come from files. */
export function html(parts, ...values) {
  return new Markup(parts.reduce((out, part, i) => out + write(values[i - 1]) + part));
}

export function draw(element, markup) {
  element.innerHTML = markup.text;
}

export const lapTime = (t) => `${Math.floor(t / 60)}:${(t % 60).toFixed(3).padStart(6, '0')}`;
export const metres = (m) => `${Math.round(m).toLocaleString('en-US')} m`;
export const signed = (x, digits = 2) => (x < 0 ? '\u2212' : '+') + Math.abs(x).toFixed(digits);
export const count = (n, one, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;
export const clamp = (x, low, high) => Math.max(low, Math.min(high, x));
export const sentence = (text) => text.charAt(0).toUpperCase() + text.slice(1) + (/[.!?]$/.test(text) ? '' : '.');

const WORDS = ['none', 'one', 'two', 'three', 'four', 'five', 'six'];
export const inWords = (n) => WORDS[n] ?? String(n);
export const listed = (words) => new Intl.ListFormat('en', { type: 'conjunction' }).format(words);

/** An SVG path through points given by index. */
export function line(n, x, y) {
  let d = 'M';
  for (let i = 0; i < n; i++) d += `${i ? 'L' : ''}${x(i).toFixed(1)},${y(i).toFixed(1)}`;
  return d;
}

export const outline = (points) => `M${points.map((p) => p.join(',')).join('L')}Z`;

const TRACKS = {
  'Autodromo Enzo e Dino Ferrari': 'Imola',
  'Circuit des 24 Heures du Mans': 'Le Mans',
  'WeatherTech Raceway Laguna Seca': 'Laguna Seca',
  'Circuit de Spa-Francorchamps': 'Spa',
  'Nordschleife Industriefahrten': 'Nordschleife',
};
const FILLER = /\b(Autodromo|Aut\u00f3dromo|Circuit|Circuito|International|Internazionale|Internacional|Nazionale|Raceway|Speedway|Motor|Motorsports?|Racing|Course|Park|de|del|di)\b/g;

/** The name people use for a track, where dropping the generic words leaves one. */
export function shortTrack(name) {
  if (TRACKS[name]) return TRACKS[name];
  const place = name.split(' - ')[0].replace(FILLER, '').replace(/\s+/g, ' ').trim();
  return place.length >= 3 ? place : name;
}

export async function ask(path, options = {}) {
  let answer;
  try {
    answer = await fetch(path, { ...options, headers: { 'X-SetupLabs': '1' } });
  } catch {
    throw new Error(UNREACHABLE);
  }
  return read(answer.status, await answer.text());
}

const UNREACHABLE = 'SetupLabs can\u2019t be reached. Check that it is running and that you are online, then reload this page.';

function read(status, text) {
  let body;
  try { body = JSON.parse(text); } catch { throw new Error(UNREACHABLE); }
  if (status === 401) window.dispatchEvent(new Event('signedout'));
  if (status !== 200) throw new Error(body.error);
  return body;
}

/** Sends a file, and says how much of it has arrived. */
export function sendFile(file, onProgress) {
  return new Promise((done, failed) => {
    const request = new XMLHttpRequest();
    request.open('POST', `/api/files?${new URLSearchParams({ name: file.name })}`);
    request.setRequestHeader('X-SetupLabs', '1');
    request.upload.addEventListener('progress', (e) => onProgress(e.loaded / e.total));
    request.addEventListener('load', () => {
      try { done(read(request.status, request.responseText)); } catch (error) { failed(error); }
    });
    request.addEventListener('error', () => failed(new Error(UNREACHABLE)));
    request.send(file);
  });
}

export const resultPath = ({ car, track }) => `/api/result?${new URLSearchParams({ car, track })}`;

/** Which sample of an evenly spaced plot the pointer is over. */
export function sampleAt(event, n) {
  const box = event.currentTarget.getBoundingClientRect();
  return clamp(Math.round(((event.clientX - box.left) / box.width) * (n - 1)), 0, n - 1);
}

/** Finds a time in a rising list and returns a fractional index. The end of the lap is n. */
export function indexAt(clock, t, end) {
  if (t >= end) return clock.length;
  let low = 0;
  let high = clock.length - 1;
  while (low < high) {
    const middle = (low + high + 1) >> 1;
    if (clock[middle] <= t) low = middle; else high = middle - 1;
  }
  const next = low + 1 < clock.length ? clock[low + 1] : end;
  return low + clamp((t - clock[low]) / Math.max(0.001, next - clock[low]), 0, 1);
}

export function pointAt(points, u) {
  const i = Math.floor(u) % points.length;
  const j = (i + 1) % points.length;
  const k = u % 1;
  return [0, 1].map((axis) => points[i][axis] + (points[j][axis] - points[i][axis]) * k);
}
