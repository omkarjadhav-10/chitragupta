// Only the static Tickets and Evidence graph mastheads use this illustration.
import { drawSky } from './starfield.js';

export function drawMasthead(canvas) {
  const w = 900, h = 360, tau = Math.PI * 2;
  const sky = drawSky(canvas, w, h);
  if (!sky) return;
  const { c, random, glow, dot } = sky;

  // In units of the event horizon radius, the far side of the disc bends over
  // the lens. Paint the near side a second time across the dark centre.
  const r = Math.min(h * .196, w * .128);
  c.rotate(-.175);
  c.scale(r, r);
  c.globalCompositeOperation = 'lighter';
  const ink = ['#e66432', '#ee8e3b', '#efe7ff', '#f8652c', '#ffad6c'];
  function filament(far, x, z) {
    if (!far) return .033 + .24 * z + (.21 + .08 * z) * Math.exp(-x * x * .55);
    const q = 1 - (x / (1.18 + z * .39)) ** 2;
    return -(.053 + z * .17) - Math.pow(.5 * (q + Math.sqrt(q * q + .021)), .66) * (.99 + z * .13);
  }
  glow(0, 0, 2.75, '#fc6124', .34);
  glow(0, 0, 1.66, '#ffa451', .46);
  c.save();
  c.scale(6, .54);
  glow(0, .08, 1.17, '#ff6821', .35);
  c.restore();
  for (const far of [true, false]) {
    for (let k = 0; k < 440; k++) {
      const z = random() ** 2 * 1.16 - .14, extent = 1.28 + random() * 5.55, shift = random() * tau;
      c.beginPath();
      for (let x = -extent; x < extent; x += .046) {
        const y = filament(far, x, z) + .003 * Math.sin(17 * x + shift) +
          .017 * z * Math.cos(5 * x + shift) + .015 * x * x * z * (far ? -1 : 1);
        c.lineTo(x, y);
      }
      c.lineWidth = .0015 + random() ** 6 * .015;
      c.strokeStyle = ink[k % ink.length];
      c.globalAlpha = (.017 + random() ** 4 * .17) * (1 - Math.min(.82, Math.abs(z) * .8));
      c.stroke();
    }
  }
  for (let n = 0; n < 11000; n++) {
    const x = (random() - .5) * 10.5, z = random() * 1.4 - .24;
    const y = filament(n % 2 === 0, x, z) + (.065 + Math.abs(x) * .015) * (random() + random() - 1);
    dot(x, y, random() ** 3 * .009 + .001, ink[n % ink.length], random() * .52);
  }
  for (let k = 0; k < 110; k++) {
    const d = .991 + random() ** 2 * .2;
    c.beginPath();
    c.ellipse(0, 0, d * 1.025, d * .974, 0, .26, Math.PI - .45);
    c.lineWidth = .002 + random() * .006;
    c.globalAlpha = .072;
    c.strokeStyle = ink[k % ink.length];
    c.stroke();
  }
  c.globalAlpha = 1;
  c.globalCompositeOperation = 'source-over';
  const center = c.createRadialGradient(0, -.03, 0, 0, 0, 1.08);
  center.addColorStop(0, '#03040a');
  center.addColorStop(.8, '#07040b');
  center.addColorStop(.88, '#190e17');
  center.addColorStop(.91, '#472129');
  center.addColorStop(.926, '#ffcb87');
  center.addColorStop(.938, '#ec862aa6');
  center.addColorStop(1, '#e85a0300');
  c.beginPath();
  c.arc(0, 0, 1.08, 0, tau);
  c.fillStyle = center;
  c.fill();
  c.globalCompositeOperation = 'lighter';
  const front = ink.map(col => {
    const g = c.createLinearGradient(-1.5, 0, 1.5, 0);
    g.addColorStop(0, col + '00');
    g.addColorStop(.3, col);
    g.addColorStop(.7, col);
    g.addColorStop(1, col + '00');
    return g;
  });
  for (let k = 0; k < 330; k++) {
    const z = random() ** 2 * 1.2 - .22;
    c.beginPath();
    for (let x = -1.5; x <= 1.51; x += .03) c.lineTo(x, filament(false, x, z) + random() * .003);
    c.lineWidth = .002 + random() * .008;
    c.globalAlpha = .036 + random() ** 3 * .14;
    c.strokeStyle = front[k % front.length];
    c.stroke();
  }
}
