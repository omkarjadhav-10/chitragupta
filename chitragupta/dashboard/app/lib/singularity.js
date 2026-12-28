// The sky is painted once per viewport size, independent of the ticket data.
// Only the DOM stars and the SVG paths above it are interactive.
const tau = Math.PI * 2;
const tilt = -.175;
const horizon = (w, h) => Math.min(h * .196, w * .128);

function generator(seed) {
  return () => (seed = seed * 16807 % 2147483647) / 2147483647;
}

export function drawSky(canvas, w, h, spread) {
  const scale = Math.min(devicePixelRatio || 1, 2800 / w, 2000 / h);
  canvas.width = Math.round(w * scale * 1.2);
  canvas.height = Math.round(h * scale * 1.6);
  const c = canvas.getContext('2d');
  if (!c) return;
  c.translate(canvas.width / 2, canvas.height / 2);
  c.scale(scale, scale);
  const random = generator(645);
  function glow(x, y, radius, color, opacity) {
    const g = c.createRadialGradient(x, y, 0, x, y, radius);
    g.addColorStop(0, color);
    g.addColorStop(1, color + '00');
    c.globalAlpha = opacity;
    c.fillStyle = g;
    c.fillRect(x - radius, y - radius, radius * 2, radius * 2);
    c.globalAlpha = 1;
  }
  function dot(x, y, radius, color, opacity) {
    c.globalAlpha = opacity;
    c.fillStyle = color;
    c.beginPath();
    c.arc(x, y, radius, 0, tau);
    c.fill();
  }
  glow(0, 0, w * .62, '#353066', .47);
  glow(w * .3, -h * .27, w * .39, '#501943', .35);
  glow(-w * .28, h * .13, w * .4, '#2041a1', .28);
  for (let i = 0; i < Math.min(12000, w * h / 148); i++) {
    const x = (random() - .5) * w * 1.18, y = (random() - .5) * h * 1.53;
    const br = random() ** 5;
    if (br > .98) glow(x, y, 3.8, '#dfedff', .19);
    dot(x, y, .24 + .62 * br, random() > .4 ? '#dde4ff' : '#ffcd9b', .12 + .59 * br);
  }
  if (spread) return;

  // In units of the event horizon radius, the far side of the disc bends over
  // the lens. Paint the near side a second time across the dark centre.
  const r = horizon(w, h);
  c.rotate(tilt);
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

// Walk connected tickets together. For a large component start a new cluster
// every few dozen visits. Unconnected tickets still get the entire sky.
function clusters(nodes, edges) {
  const adjacent = new Map(nodes.map(n => [n.key, []]));
  for (const { a, b } of edges) {
    adjacent.get(a).push(b);
    adjacent.get(b).push(a);
  }
  const order = [...adjacent.keys()].sort((a, b) => adjacent.get(b).length - adjacent.get(a).length);
  const seen = new Set(), anchors = new Map();
  let group = 0;
  for (const key of order) {
    if (seen.has(key)) continue;
    const queue = [key];
    seen.add(key);
    for (let i = 0; i < queue.length; i++) {
      if (i && i % 18 === 0) group++;
      anchors.set(queue[i], group);
      for (const other of adjacent.get(queue[i])) {
        if (!seen.has(other)) { seen.add(other); queue.push(other); }
      }
    }
    group++;
  }
  return anchors;
}

// Pick a well-separated spot near each group's anchor. The local grid keeps
// candidate checks bounded even with hundreds of small or isolated tickets.
export function arrange(nodes, edges, peak, w, h, spread) {
  const points = new Map();
  if (!nodes.length) return points;
  const random = generator(733);
  const anchors = clusters(nodes, edges);
  const scale = Math.min(1.45, w / 940, h / 490);
  const spacing = Math.sqrt(w * h / nodes.length) * .56;
  const largest = Math.min(12 * scale + 5, spacing * .46);
  const smallest = Math.min(largest * .52, Math.max(2.6, 3.4 * scale));
  const cell = spacing * 1.5, stride = Math.ceil(w / cell) + 4, grid = new Map();
  const address = (x, y) => Math.floor(y / cell) * stride + Math.floor(x / cell);
  const disc = spread ? 0 : horizon(w, h);
  const sin = Math.sin(tilt), cos = Math.cos(tilt);
  const pad = Math.min(12, w / 10, h / 10);
  for (const n of [...nodes].sort((a, b) => b.minutes - a.minutes)) {
    const angle = anchors.get(n.key) * 2.4 + 2.65;
    const ax = .5 + .34 * Math.cos(angle), ay = .5 + .31 * Math.sin(angle);
    const r = Math.sqrt(smallest ** 2 + (largest ** 2 - smallest ** 2) * ((n.minutes || 0) / peak));
    let best = Infinity, point;
    const candidates = nodes.length > 300 ? 100 : 320;
    for (let i = 0; i < candidates; i++) {
      const x = pad + r + random() * (w - 2 * (pad + r));
      const y = pad + r + random() * (h - 2 * (pad + r));
      const dx = x - w / 2, dy = y - h / 2;
      if (disc && i && point && (Math.hypot(dx, dy) < 1.36 * disc + r ||
          Math.abs(dy * cos - dx * sin) < .21 * disc + r)) continue;
      const id = address(x, y);
      let distance = cell;
      for (let row = id - stride; row <= id + stride; row += stride) {
        for (let col = row - 1; col <= row + 1; col++) {
          const bucket = grid.get(col);
          if (!bucket) continue;
          for (const p of bucket) distance = Math.min(distance, Math.hypot(p.x - x, p.y - y) - p.r - r);
        }
      }
      const local = Math.hypot((x / w - ax) * 1.45, y / h - ay);
      const cost = local + random() * .11 + Math.max(0, .92 - distance / spacing) ** 2 * 2 +
        Math.max(0, 4 - distance) + (disc && i === 0 ? 1000 : 0);
      if (cost < best) { best = cost; point = { x, y, r }; }
    }
    const id = address(point.x, point.y);
    if (!grid.has(id)) grid.set(id, []);
    grid.get(id).push(point);
    points.set(n.key, point);
  }
  return points;
}

// Move only the selected neighbourhood. Multiple rings keep high-degree hubs usable.
export function orbit(points, key, neighbours, w, h) {
  const result = new Map(points);
  const center = points.get(key);
  result.set(key, { x: w / 2, y: h / 2, r: Math.max(9, center.r) });
  const rings = Math.max(1, Math.ceil(Math.sqrt(neighbours.length * 31 / (Math.min(w, h) * 1.9))));
  let i = 0;
  for (let ring = 1; ring <= rings; ring++) {
    const count = Math.round(neighbours.length * ring * (ring + 1) / (rings * (rings + 1))) - i;
    const rx = w * .36 * ring / rings, ry = h * .36 * ring / rings;
    for (let j = 0; j < count; j++) {
      const angle = tau * j / count - .23 * ring;
      const k = neighbours[i++];
      const r = Math.min(points.get(k).r * 1.22, Math.min(rx, ry) * .42, Math.min(rx, ry) * 2.55 / count);
      result.set(k, { x: w / 2 + rx * Math.cos(angle), y: h / 2 + ry * Math.sin(angle), r });
    }
  }
  return result;
}
