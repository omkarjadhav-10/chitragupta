// The same lens as the map, cropped to a shallow masthead. One static painting
// per mount, independent of search, live data or the number of tickets.
import { useEffect, useRef } from '/vendor/hooks.module.js';
import { html } from './html.js';
import { drawSky } from './singularity.js';

export function TicketSky() {
  const sky = useRef(null);
  useEffect(() => {
    drawSky(sky.current, 900, 360, false);
  }, []);
  return html`<div class="tk-sky" aria-hidden="true"><div>
    <canvas ref=${sky}></canvas>
    <svg viewBox="0 0 1080 576" fill="none">
      <g transform="translate(540 288) rotate(-10)" stroke="#ffe1c6" stroke-width=".8">
        <ellipse rx="221" ry="60" stroke-opacity=".28" />
        <ellipse rx="344" ry="98" stroke-opacity=".2" />
        <circle cx="-188" cy="-31.5" r="3" fill="#65b6ff" />
        <circle cx="139" cy="46.6" r="2.8" fill="#4ff6c8" />
        <circle cx="-275" cy="-59" r="2" fill="#df91ff" />
        <circle cx="-82" cy="58" r="1.5" fill="#ff9865" />
      </g>
      <path fill="#ffddbb" d="M426 195l1.5 8 7 1-7 1.5-1.5 8-1.5-8-7-1.5 7-1zM796 320l1 6 6 1-6 1-1 6-1-6-6-1 6-1z" />
    </svg>
  </div></div>`;
}
