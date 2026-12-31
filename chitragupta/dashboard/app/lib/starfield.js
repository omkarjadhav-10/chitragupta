// Ticket layout is independent of the static forest backdrop.
const tau = Math.PI * 2;
export const GROUP_WIDTH = 110, GROUP_HEIGHT = 50;

function generator(seed) {
  return () => (seed = seed * 16807 % 2147483647) / 2147483647;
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
export function arrange(nodes, edges, peak, w, h, groups) {
  const points = new Map();
  if (!nodes.length) return points;
  const random = generator(733);
  const anchors = clusters(nodes.concat(groups), edges);
  const scale = Math.min(1.45, w / 940, h / 490);
  const spacing = Math.sqrt(w * h / anchors.size) * .56;
  const largest = Math.min(12 * scale + 5, spacing * .46);
  const smallest = Math.min(largest * .52, Math.max(2.6, 3.4 * scale));
  const cell = spacing * 1.5, stride = Math.ceil(w / cell) + 4, grid = new Map();
  const address = (x, y) => Math.floor(y / cell) * stride + Math.floor(x / cell);
  const pad = Math.min(12, w / 10, h / 10);
  // Place the few visible rectangles before the stars. Crowded views keep groups in a scrollable row.
  const labels = [];
  const ordered = groups.concat([...nodes].sort((a, b) => b.minutes - a.minutes));
  for (const n of ordered) {
    const angle = anchors.get(n.key) * 2.4 + 2.65;
    const ax = .5 + .34 * Math.cos(angle), ay = .5 + .31 * Math.sin(angle);
    const r = n.tickets ? GROUP_WIDTH / 2 : Math.sqrt(smallest ** 2 + (largest ** 2 - smallest ** 2) * ((n.minutes || 0) / peak));
    const ry = n.tickets ? GROUP_HEIGHT / 2 : r;
    let best = Infinity, point;
    const candidates = nodes.length > 300 ? 100 : 320;
    for (let i = 0; i < candidates; i++) {
      const x = pad + r + random() * (w - 2 * (pad + r));
      const y = pad + ry + random() * (h - 2 * (pad + ry));
      const id = address(x, y);
      let distance = cell;
      for (const p of labels) {
        const gap = Math.max(Math.abs(p.x - x) - GROUP_WIDTH / 2 - r, Math.abs(p.y - y) - GROUP_HEIGHT / 2 - ry);
        distance = Math.min(distance, gap);
      }
      for (let row = id - stride; row <= id + stride; row += stride) {
        for (let col = row - 1; col <= row + 1; col++) {
          const bucket = grid.get(col);
          if (!bucket) continue;
          for (const p of bucket) distance = Math.min(distance, Math.hypot(p.x - x, p.y - y) - p.r - r);
        }
      }
      const local = Math.hypot((x / w - ax) * 1.45, y / h - ay);
      const cost = local + random() * .11 + Math.max(0, .92 - distance / spacing) ** 2 * 2 +
        Math.max(0, 4 - distance);
      if (cost < best) { best = cost; point = { x, y, r }; }
    }
    if (n.tickets) labels.push(point);
    else {
      const id = address(point.x, point.y);
      if (!grid.has(id)) grid.set(id, []);
      grid.get(id).push(point);
    }
    points.set(n.key, point);
  }
  return points;
}

// A focused group has a label in the centre instead of a ticket. Leave room for it on the inner rings.
export function orbit(points, key, neighbours, w, h) {
  const result = new Map(points);
  const center = points.get(key);
  result.set(key, { x: w / 2, y: h / 2, r: center ? Math.max(9, center.r) : GROUP_WIDTH / 2 });
  // An ellipse through the rectangle's four corners keeps even a dense inner ring outside the label.
  const innerX = center ? 0 : GROUP_WIDTH / Math.SQRT2 + 4;
  const innerY = center ? 0 : GROUP_HEIGHT / Math.SQRT2 + 4;
  const rings = Math.max(1, Math.ceil(Math.sqrt(neighbours.length * 31 / (Math.min(w, h) * 1.9))));
  let i = 0;
  for (let ring = 1; ring <= rings; ring++) {
    const count = Math.round(neighbours.length * ring * (ring + 1) / (rings * (rings + 1))) - i;
    const progress = ring / rings;
    const rx = w * .36 * progress + innerX * (1 - progress);
    const ry = h * .36 * progress + innerY * (1 - progress);
    for (let j = 0; j < count; j++) {
      const angle = tau * j / count - .23 * ring;
      const k = neighbours[i++];
      const r = Math.min(points.get(k).r * 1.22, Math.min(rx, ry) * .42, Math.min(rx, ry) * 2.55 / count);
      result.set(k, { x: w / 2 + rx * Math.cos(angle), y: h / 2 + ry * Math.sin(angle), r });
    }
  }
  return result;
}
