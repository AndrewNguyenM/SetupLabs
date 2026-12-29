// Speed and pedals through one section, on one or two passes.
import { html, line, metres } from './common.js';

const PLOTS = [['Speed', 'speed', 'km/h', 150], ['Brake pedal', 'brake', '%', 120], ['Throttle', 'throttle', '%', 80]];
const COLORS = ['orange', 'blue'];

export function span(r, corner) {
  const size = r.laps[0].speed.length;
  const from = Math.floor(corner.from * size);
  return { size, from, n: Math.min(Math.ceil(corner.to * size), size - 1) - from + 1 };
}

/** `passes` holds a trace and a label for each. The first is the one to copy. */
export function traces(r, corner, passes) {
  const { from, n } = span(r, corner);
  const x = (i) => (i / (n - 1)) * 1000;
  return html`<div style="margin-top:32px"><div class="legend">${passes.map((pass, i) => html`<span><i style="--key:var(--${COLORS[i]})"></i>${pass.label}</span>`)}</div>
    ${PLOTS.map(([title, key, unit, height]) => {
      const shown = passes.map((pass) => pass.trace[key].slice(from, from + n));
      const [low, high] = key === 'speed' ? [Math.min(...shown.flat()) - 5, Math.max(...shown.flat()) + 5] : [0, 104];
      const y = (v) => height - ((v - low) / (high - low)) * height;
      const paths = shown.map((values, i) => html`<path class="${'ab'[i]}" d="${line(n, x, (at) => y(values[at]))}"/>`);
      return html`<div class="split small" style="margin-top:14px"><strong>${title}</strong><span class="read soft" data-key="${key}" data-unit="${unit}"></span></div>
        <div class="plot" style="height:${height}px;background:var(--ground)"><svg viewBox="0 0 1000 ${height}" preserveAspectRatio="none" role="img" aria-label="${title} by distance on ${passes.length > 1 ? 'both passes' : 'this pass'}">
        ${paths.reverse()}<path class="cross"/></svg></div>`;
    })}<div class="split small soft" style="margin-top:6px" aria-hidden="true"><span>${metres(corner.from * r.length)}</span><span>Distance round the lap</span><span>${metres(corner.to * r.length)}</span></div></div>`;
}

/** Marks one place on every plot, and reads out the values there. */
export function point(plots, r, corner, passes, at) {
  const { size, from, n } = span(r, corner);
  for (const plot of plots) {
    plot.querySelector('.cross').setAttribute('d', at === null ? '' : `M${(at / (n - 1)) * 1000},0V200`);
    const read = plot.previousElementSibling.querySelector('.read');
    const values = passes.map((pass) => Math.round(pass.trace[read.dataset.key][from + at]));
    read.textContent = at === null ? '' : `${metres(((from + at) / size) * r.length)}: ${values.join(' and ')} ${read.dataset.unit}`;
  }
}
