"""A18 (U02): one next step per task, the same on every surface, and a page that never shows the wrong task.

The states are built with the real actions on a temp home. The dashboard page runs in Node on a small document of its own
(PAGE_CLIENT): its fetch goes to the real companion_api in this process, so a press here is what a press in the browser sends, and
the test decides when an answer arrives. The native pane is drawn by its real renderer. No model, provider or browser.

`python -m tests.test_a18_next_action` writes the action-by-state matrix into docs/changes/A18.md; a test keeps it current.
"""
import copy
import datetime as dt
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock
from urllib.parse import parse_qs, urlsplit

from tests.support import ROOT, write_config
from tests.test_companion_state import HEAD1, HEAD2, JIRA, THREE, criteria, plan_body
from tests.test_companion_views import ViewBase, tree
from chitragupta import (cli, common, companion, companionexecution as execution, companionjobs, companionnav, companionviews as views,
                         configstore, nextaction, planquality, profile, sessionproof, store, verificationstatus, workflowstore)
from chitragupta.dashboard import companion_api, ticketlist

DOC = os.path.join(ROOT, "docs", "changes", "A18.md")
START, END = "<!-- matrix:start -->", "<!-- matrix:end -->"
MAPPING = {"v": 1, "reminders": [{"id": "map:scratch", "kind": "mapping", "repo": "scratch", "severity": "warn",
                                  "text": "Release branch not confirmed"}]}
SECRET = "Move the customer discount table"  # wording that a masked or revoked view must not hold

# ---------------------------------------------------------------- the page in Node

PAGE_LOADER = r"""
import { readFileSync } from 'node:fs';
import { fileURLToPath, pathToFileURL } from 'node:url';
const root = pathToFileURL(process.env.CG_ROOT + '/').href;
export async function resolve(name, context, next) {
  if (name.startsWith('/vendor/')) return { url: root + 'third_party/preact/' + name.slice(8), shortCircuit: true };
  return next(name === 'preact' ? root + 'third_party/preact/preact.module.js' : name, context);
}
export async function load(url, context, next) {
  if (!url.startsWith(root)) return next(url, context);
  return { format: 'module', source: readFileSync(fileURLToPath(url), 'utf8'), shortCircuit: true };
}
"""
PAGE_CLIENT = r"""
import { register } from 'node:module';
import { createInterface } from 'node:readline';
import { pathToFileURL } from 'node:url';
register(process.env.CG_LOADER);

// ---- a document that is just enough for Preact and for reading what a person would see
const BLOCK = new Set(['div', 'p', 'section', 'li', 'ul', 'ol', 'dl', 'dt', 'dd', 'h1', 'h2', 'h3', 'h4', 'fieldset', 'legend', 'details', 'summary',
  'button', 'a', 'label', 'pre', 'main', 'aside', 'select', 'option', 'textarea', 'input']);
class El {
  constructor(tag, text) {
    Object.assign(this, { nodeType: text === undefined ? 1 : 3, localName: tag, tagName: (tag || '').toUpperCase(), data: text, childNodes: [], parentNode: null,
      attrs: {}, heard: {}, style: { setProperty() {} }, value: '', checked: false, open: false, namespaceURI: 'http://www.w3.org/1999/xhtml' });
  }
  get firstChild() { return this.childNodes[0] || null; }
  get nextSibling() { const l = this.parentNode ? this.parentNode.childNodes : []; return l[l.indexOf(this) + 1] || null; }
  get id() { return this.attrs.id || ''; }
  get isConnected() { let n = this; while (n.parentNode) n = n.parentNode; return n === document.body; }
  get textContent() { return this.nodeType === 3 ? String(this.data) : this.childNodes.map((c) => c.textContent).join(''); }
  insertBefore(c, ref) {
    if (c.parentNode) c.parentNode.removeChild(c);
    const at = ref ? this.childNodes.indexOf(ref) : -1;
    if (at < 0) this.childNodes.push(c); else this.childNodes.splice(at, 0, c);
    c.parentNode = this;
    return c;
  }
  appendChild(c) { return this.insertBefore(c, null); }
  removeChild(c) { this.childNodes = this.childNodes.filter((x) => x !== c); c.parentNode = null; return c; }
  remove() { if (this.parentNode) this.parentNode.removeChild(this); }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  removeAttribute(k) { delete this.attrs[k]; }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
  hasAttribute(k) { return k in this.attrs; }
  addEventListener(t, f) { (this.heard[t] = this.heard[t] || new Set()).add(f); }
  removeEventListener(t, f) { if (this.heard[t]) this.heard[t].delete(f); }
  focus() { if (this.isConnected) document.active = this; }
  scrollIntoView() {}
  matches(sel) { return sel.split(',').some((s) => chain(this, s.trim().split(/\s+/))); }
  closest(sel) { let n = this; while (n && n.nodeType === 1) { if (n.matches(sel)) return n; n = n.parentNode; } return null; }
  querySelectorAll(sel) { const out = []; const walk = (n) => n.childNodes.forEach((c) => { if (c.nodeType === 1) { if (c.matches(sel)) out.push(c); walk(c); } }); walk(this); return out; }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
}
['click', 'input', 'change', 'keydown', 'toggle', 'focus', 'blur', 'submit'].forEach((t) => { El.prototype['on' + t] = null; });
function one(el, part) {
  const tag = /^[a-z][a-z0-9]*/i.exec(part), rest = part.slice(tag ? tag[0].length : 0);
  if (tag && el.localName !== tag[0].toLowerCase()) return false;
  return (rest.match(/#[\w-]+|\.[\w-]+|\[[^\]]+\]/g) || []).every((x) => {
    if (x[0] === '#') return el.id === x.slice(1);
    if (x[0] === '.') return (el.getAttribute('class') || '').split(/\s+/).includes(x.slice(1));
    const m = /^\[([\w-]+)(?:=["']?([^"'\]]*)["']?)?\]$/.exec(x);
    return m && el.hasAttribute(m[1]) && (m[2] === undefined || el.getAttribute(m[1]) === m[2]);
  });
}
function chain(el, parts) {
  if (!one(el, parts[parts.length - 1])) return false;
  if (parts.length === 1) return true;
  for (let n = el.parentNode; n && n.nodeType === 1; n = n.parentNode) if (chain(n, parts.slice(0, -1))) return true;
  return false;
}
const doc = new El('html');
const body = new El('body');
globalThis.document = Object.assign(doc, { body, documentElement: doc, head: { appendChild() {} }, visibilityState: 'visible', title: '', active: null,
  createElement: (t) => new El(t), createElementNS: (_, t) => new El(t), createTextNode: (x) => new El(null, x),
  getElementById: (id) => body.querySelectorAll('[id]').find((x) => x.id === id) || null, querySelector: (s) => body.querySelector(s) });
Object.defineProperty(document, 'activeElement', { get: () => (document.active && document.active.isConnected ? document.active : body) });
globalThis.window = globalThis;
const heard = {};
globalThis.addEventListener = (t, f) => { (heard[t] = heard[t] || []).push(f); };
globalThis.removeEventListener = (t, f) => { heard[t] = (heard[t] || []).filter((x) => x !== f); };
globalThis.scrollTo = () => {};
globalThis.scrollY = 0;
let hash = '';
globalThis.location = { get hash() { return hash; }, set hash(v) { hash = v; (heard.hashchange || []).forEach((f) => f()); }, href: 'http://127.0.0.1/' };
globalThis.history = { replaceState: (_, __, h) => { hash = h; } };
const box = () => { const m = new Map(); return { getItem: (k) => (m.has(k) ? m.get(k) : null), setItem: (k, v) => m.set(k, String(v)), removeItem: (k) => m.delete(k), clear: () => m.clear() }; };
globalThis.localStorage = box(); globalThis.sessionStorage = box();
globalThis.matchMedia = () => ({ matches: false, addEventListener() {} });
let answers = [];  // what the person answers to a question of the browser
globalThis.confirm = () => (answers.length ? answers.shift() : true);
const clip = [];
Object.defineProperty(globalThis, 'navigator', { value: { clipboard: { writeText: async (t) => { clip.push(t); } } }, configurable: true });

// ---- time: short timers run, polls and long timers wait for the test
const real = globalThis.setTimeout, every = new Map();
let later = [], ticks = 0;
globalThis.setTimeout = (f, ms = 0, ...a) => { if (ms < 1000) return real(f, Math.min(ms, 5), ...a); const id = 'L' + ++ticks; later.push([id, f, ms]); return id; };
const realClear = globalThis.clearTimeout;
globalThis.clearTimeout = (id) => { if (typeof id === 'string') later = later.filter((x) => x[0] !== id); else realClear(id); };
globalThis.setInterval = (f) => { const id = 'I' + ++ticks; every.set(id, f); return id; };
globalThis.clearInterval = (id) => every.delete(id);
globalThis.requestAnimationFrame = (f) => real(f, 0);
globalThis.cancelAnimationFrame = (id) => realClear(id);

// ---- the server is the test
const waiting = new Map(), held = new Set();
let ids = 0;
const send = (x) => process.stdout.write(JSON.stringify(x) + String.fromCharCode(10));
globalThis.fetch = (path, init = {}) => new Promise((res, rej) => { const id = ++ids; waiting.set(id, [res, rej]); send({ rpc: id, method: init.method || 'GET', path, body: init.body || null }); });
function answer(m) {
  const [res, rej] = waiting.get(m.rpc);
  if (m.hold) { held.add(m.rpc); return; }
  waiting.delete(m.rpc); held.delete(m.rpc);
  if (m.fail) rej(Error('no server'));
  else res({ ok: m.status < 400, status: m.status, text: async () => JSON.stringify(m.body), json: async () => m.body });
}
async function settle() {
  for (let calm = 0; calm < 5;) { await new Promise((r) => real(r, 3)); calm = [...waiting.keys()].some((id) => !held.has(id)) ? 0 : calm + 1; }
}

// ---- reading and pressing
const shut = (n) => { for (let p = n; p && p.nodeType === 1; p = p.parentNode) { if (p.hasAttribute('hidden')) return true;
  const d = p.parentNode; if (d && d.localName === 'details' && !d.open && !(p.localName === 'summary')) return true; } return false; };
function words(n) {
  if (n.nodeType === 3) return String(n.data);
  if (n.hasAttribute('hidden') || n.localName === 'svg') return '';
  const kids = n.localName === 'details' && !n.open ? n.childNodes.filter((c) => c.localName === 'summary') : n.childNodes;
  const t = kids.map(words).join('');
  return BLOCK.has(n.localName) ? ' ' + t + ' ' : t;
}
const tidy = (t) => t.replace(/\s+/g, ' ').trim();
function nameOf(el) {
  if (el.getAttribute('aria-label')) return el.getAttribute('aria-label');
  if (['input', 'select', 'textarea'].includes(el.localName)) {
    const l = body.querySelectorAll('label').find((x) => (el.id && x.getAttribute('for') === el.id) || x.querySelectorAll('input').includes(el));
    return l ? tidy(l.textContent) : '';
  }
  return tidy(el.textContent);
}
const controls = () => body.querySelectorAll('a[href], button, input, select, textarea, summary').filter((el) => !shut(el));
function find(what) {
  const named = what[0] === '#' ? [document.getElementById(what.slice(1))] : controls().filter((x) => nameOf(x) === what);
  const el = named.find((x) => x && x.localName !== 'summary') || named[0];  // a section and its button may share a name
  if (!el || shut(el)) throw Error('not there: ' + what + ' | ' + controls().map(nameOf).join(' | '));
  if (el.hasAttribute('disabled')) throw Error('disabled: ' + what);
  return el;
}
function fire(el, type, more) {
  const e = Object.assign({ type, target: el, defaultPrevented: false, preventDefault() { this.defaultPrevented = true; }, stopPropagation() { this.stopped = true; } }, more || {});
  for (let n = el; n && n.nodeType === 1 && !e.stopped; n = n.parentNode) { e.currentTarget = n; [...(n.heard[type] || [])].forEach((f) => f.call(n, e)); }
  return e;
}
const focusOf = () => { const a = document.activeElement; return { tag: a.localName, id: a.id, name: a === body ? '' : nameOf(a) }; };
function look(inside) {
  const root = inside ? body.querySelector(inside) : body;
  if (!root) return { text: '', controls: [], focus: focusOf(), hash, status: '' };
  return { text: tidy(words(root)), title: String(document.title || ''), hash, focus: focusOf(), clipboard: clip.slice(),
    status: tidy(body.querySelectorAll('[role="status"]').filter((x) => !shut(x) && !x.matches('.skeleton')).map((x) => x.textContent).join(' ')),
    controls: root.querySelectorAll('a[href], button, input, select, textarea, summary').filter((x) => !shut(x)).map((el) => ({ tag: el.localName, name: nameOf(el), id: el.id,
      href: el.getAttribute('href'), off: el.hasAttribute('disabled'), open: el.localName === 'summary' && !!el.parentNode.open, primary: el.matches('.primary'), checked: !!el.checked, value: String(el.value == null ? '' : el.value) })) };
}

// ---- the pages
const root = pathToFileURL(process.env.CG_ROOT + '/').href, app = root + 'chitragupta/dashboard/app/';
const { h, render } = await import(root + 'third_party/preact/preact.module.js');
const { route, useStore, cursor } = await import(app + 'lib/core.js');
const web = await import(app + 'pages/companion.js');
const today = await import(app + 'pages/today.js');
const { pane, band } = await import(root + 'companion/hooks/render.js');
const { MODULES, freshLocal } = await import(root + 'companion/hooks/panes.js');
const { S, readKey, viewReads } = await import(root + 'companion/hooks/session.js');
function App() { const r = useStore(route); return r.name === 'tickets' ? h(web.TicketTask, { ticket: r.arg, params: r.params }) : h(web.CompanionPage); }
let shown = null;
const TABLE = Object.fromEntries(['Box', 'Text', 'Button', 'Input'].map((type) => [type, (props) => ({ type, props, children: props.children })]));
const flat = (n, out = []) => { if (Array.isArray(n)) n.forEach((x) => flat(x, out)); else if (n != null && typeof n !== 'boolean') { out.push(n); if (typeof n === 'object') flat(n.children, out); } return out; };
function draw(m) {
  Object.assign(S, { generation: 'g', snapshot: m.snapshot, problem: null, notice: null, pending: null, select: m.select || null, options: { prompt_band: true } });
  S.reads.clear();
  S.views.set('cg-companion', { id: 'cg-companion', kind: 'companion', open: true, placed: true });
  S.local.set('cg-companion', Object.assign(freshLocal(MODULES.companion), { screen: 'task' }));
  let did = null;
  const act = new Proxy({}, { get: (_, name) => (...a) => () => { did = [name, ...a.filter((x) => !(x && x.kind))]; } });
  const all = flat(pane(TABLE, { surface: 'terminal', props: { bodyColumns: m.columns } }, MODULES.companion, act));
  const text = (n) => flat(n).filter((x) => typeof x === 'string').join(' ');
  const b = all.find((x) => x.type === 'Button' && x.props.key === 'primary');
  if (b) b.props.onPress({});
  const line = (key) => text(all.filter((x) => x.props && x.props.key === key));
  return { label: b ? b.props.label : '', does: did, why: line('next-text'), first: line('next-first'), also: line('next-also'), buttons: all.filter((x) => x.type === 'Button').map((x) => x.props.label),
    text: tidy(text(all) + ' ' + all.filter((x) => x.type === 'Button').map((x) => x.props.label).join(' ')), band: text(flat(band(TABLE, { props: { bodyColumns: 160 } }, null))) };
}
/** Every screen of the pane as text, titles hidden, from the given answers. */
function screens(m) {
  const view = { id: 'cg-companion', kind: 'companion', open: true, placed: true }, out = {};
  Object.assign(S, { generation: 'g', snapshot: m.snapshot, problem: null, notice: null, pending: null, select: m.select, options: { prompt_band: true }, override: { privacy: true } });
  S.views.set(view.id, view); S.reads.clear();
  const act = new Proxy({}, { get: () => () => () => null });
  for (const screen of ['task', 'tasks', 'updates', 'alert', 'evidence', 'changes', 'next_step', 'pr_status', 'plan_details', 'more', 'sources', 'appearance']) {
    const local = Object.assign(freshLocal(MODULES.companion), { screen, alert: m.reads.attention.items[0] || null, taskDetails: 'ABC-1001' });
    S.local.set(view.id, local);
    viewReads(view).forEach((r) => { if (m.reads[r.operation]) S.reads.set(readKey(r), m.reads[r.operation]); });
    const all = flat(pane(TABLE, { surface: 'terminal', props: { bodyColumns: m.columns } }, MODULES.companion, act));
    out[screen] = tidy(all.filter((x) => typeof x === 'string').join(' ') + ' ' + all.filter((x) => x.type === 'Button').map((x) => x.props.label).join(' '));
  }
  out.band = flat(band(TABLE, { props: { bodyColumns: 160 } }, null)).filter((x) => typeof x === 'string').join(' ');
  S.override = {}; S.reads.clear();
  return out;
}
const wallNow = Date.now;
const DO = {
  clock(m) { Date.now = m.now == null ? wallNow : () => m.now; },
  async open(m) { if (shown) location.hash = m.hash; else { hash = m.hash; route.set((await import(app + 'lib/core.js')).parseRoute(m.hash)); shown = new El('div'); body.appendChild(shown); render(h(App), shown); } },
  close() { if (shown) { render(null, shown); shown.remove(); shown = null; } sessionStorage.clear(); later = []; clip.length = 0; answers = []; },
  leave() { (heard.pagehide || []).forEach((f) => f()); render(null, shown); shown.remove(); shown = null; },
  click(m) { const el = find(m.what); el.focus(); const e = fire(el, 'click');
    if (el.localName === 'summary') { const d = el.parentNode; d.open = !d.open; fire(d, 'toggle'); }
    else if (el.localName === 'a' && !e.defaultPrevented) location.hash = el.getAttribute('href'); },
  set(m) { const el = find(m.what); el.focus(); if (typeof m.value === 'boolean') { el.checked = m.value; fire(el, 'change'); } else { el.value = m.value; fire(el, el.localName === 'select' ? 'change' : 'input'); } },
  poll() { [...every.values()].forEach((f) => f()); },
  focus(m) { if (!shown) { shown = new El('div'); body.appendChild(shown); } render(h(today.Focus, { p: m.p }), shown); },
  changed() { cursor.set({ at: Math.random() }); },
  later() { const now = later; later = []; now.forEach(([, f]) => f()); },
  answers(m) { answers = m.list; },
  release(m) { answer(m.answer); },
  look() {},
  point(m) { find(m.what).focus(); },
};
send({ ready: true });
for await (const line of createInterface({ input: process.stdin })) {
  const m = JSON.parse(line);
  if (m.rpc) { answer(m); continue; }
  (async () => {
    if (m.do === 'pane') return draw(m);
    if (m.do === 'screens') return screens(m);
    if (m.do === 'home') return today.taskRows(m.attention);
    if (m.do === 'call') return web[m.name](...m.args);
    await DO[m.do](m);
    if (m.do !== 'look') await settle();
    return Object.assign(look(m.inside), { timers: later.map((x) => x[2]) });
  })().then((done) => send({ done: done === undefined ? null : done }), (e) => send({ crashed: String(e.stack || e) }));
}
"""


class PageCrashed(AssertionError):
    pass


@unittest.skipUnless(shutil.which("node"), "Node is not installed")
class PageBase(ViewBase):
    """The Companion page and the pane in one Node process, served by the real API of this process."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.dir = tempfile.mkdtemp(prefix="cg-a18-")
        cls.addClassCleanup(shutil.rmtree, cls.dir, ignore_errors=True)
        paths = {}
        for name, text in (("loader.mjs", PAGE_LOADER), ("client.mjs", PAGE_CLIENT)):
            paths[name] = os.path.join(cls.dir, name)
            with open(paths[name], "w", encoding="utf-8") as f:
                f.write(text)
        # Render the frozen UTC timestamps in the same local zone on every test host.
        env = dict(os.environ, TZ="Asia/Kolkata", CG_ROOT=ROOT.replace("\\", "/"),
                   CG_LOADER="file:///" + paths["loader.mjs"].replace("\\", "/").lstrip("/"))
        cls.node = subprocess.Popen([shutil.which("node"), "--no-warnings", paths["client.mjs"]], env=env, stdin=subprocess.PIPE,
                                    stdout=subprocess.PIPE, encoding="utf-8")

        def end():
            cls.node.stdin.close()
            cls.node.wait(20)
            cls.node.stdout.close()
        cls.addClassCleanup(end)
        assert json.loads(cls.node.stdout.readline()) == {"ready": True}

    def setUp(self):
        super().setUp()
        self.asked, self.posts, self.held = [], [], {}
        self.hold = self.down = lambda path: False
        self.addCleanup(self.tell, "close")

    # ---- the server's side
    def serve(self, m):
        path, query = urlsplit(m["path"]).path, {k: v[0] for k, v in parse_qs(urlsplit(m["path"]).query).items()}
        if m["method"] == "GET":
            self.asked.append(query.get("operation") or path)
        if self.down(m["path"]):
            return {"rpc": m["rpc"], "fail": True}
        if path == "/api/companion":
            try:
                status, body = 200, companion_api.read(query.get("operation", "snapshot"), query.get("workflow", ""), query.get("ticket", ""),
                                                       query.get("cursor", ""), query.get("status", ""))
            except PermissionError as exc:
                status, body = 403, {"error": str(exc), "revoke": True}
            except ValueError as exc:
                status, body = 400, {"error": str(exc)}
        elif path == "/api/actions/companion":
            sent = json.loads(m["body"])
            self.posts.append(sent)
            status, body = companion_api.mutate(sent)
        else:
            status, body = 404, {"error": "not part of this test: " + path}
        return {"rpc": m["rpc"], "status": status, "body": json.loads(json.dumps(body))}

    def tell(self, do, **more):
        if self.node.poll() is not None:
            return None
        self.write(dict(more, do=do))
        while True:
            line = self.node.stdout.readline()
            if not line:
                raise PageCrashed("the page's process ended")
            m = json.loads(line)
            if "rpc" in m:
                if self.hold(m["path"]):
                    self.held[m["path"]] = self.serve(m)  # answered now, delivered later: an old answer
                    self.write({"rpc": m["rpc"], "hold": True})
                else:
                    self.write(self.serve(m))
            elif "crashed" in m:
                raise PageCrashed(m["crashed"])
            else:
                return m["done"]

    def write(self, m):
        self.node.stdin.write(json.dumps(m) + "\n")
        self.node.stdin.flush()

    # ---- the person's side
    def open(self, address, **more):
        return self.tell("open", hash=address, **more)

    def task(self, wid, view="", section=""):
        return self.open("#/companion?w=%s%s%s" % (wid, "&view=" + view if view else "", "&section=" + section if section else ""))

    def click(self, what, **more):
        return self.tell("click", what=what, **more)

    def fill(self, **fields):
        out = None
        for what, value in fields.items():
            out = self.tell("set", what="#" + what.replace("__", "-"), value=value)
        return out

    def look(self, inside=None):
        return self.tell("look", inside=inside)

    def deliver(self, part):
        """Let the held answers whose address contains `part` arrive."""
        out = None
        for path in [p for p in self.held if part in p]:
            out = self.tell("release", answer=self.held.pop(path))
        return out

    def primaries(self, seen):
        return [c for c in seen["controls"] if c["primary"]]


# ---------------------------------------------------------------- the states

class States(ViewBase):
    """Every state of a task the matrix lists, built with the real actions. Each `s_…` returns the arguments of a snapshot."""

    def save(self, rec, change):
        rec = workflowstore.load(rec["id"])
        change(rec)
        return workflowstore.save(rec, rec["revision"], lambda r: None)

    def job(self, rec, state, kind="improve", stage=None, **more):
        jid = "cj_" + "1" * 32
        job = dict({"id": jid, "workflow": rec["id"], "kind": kind, "purpose": "companion_plan", "state": state, "seq": 1, "attempt": "at_1",
                    "baseline": rec["baseline"], "plan": rec["selected_plan"], "created_at": self.stamp(), "updated_at": self.stamp(),
                    "reservation_usd": 0.05, "history": [], "result": {}}, **more)

        def change(r):
            r["jobs"][jid] = companionjobs.ref(job)
            if stage:
                r["stage"] = stage
        rec = self.save(rec, change)
        os.makedirs(os.path.dirname(companionjobs.path(rec["id"], jid)), exist_ok=True)
        common.write_json(companionjobs.path(rec["id"], jid), job)
        return rec

    def dispatch(self, rec, outcome):
        return execution.record_dispatch(rec["id"], rec["revision"], rec["approvals"][-1]["attempt"], outcome)

    def older_plan(self, rec):
        """A plan of an earlier version: a step without text, which no version since can save."""
        def change(r):
            p = dict(r["plans"][r["selected_plan"]], id="p_" + "0" * 64,
                     steps=[{"id": "prepare", "text": "  ", "kind": "implementation", "criteria": [], "depends_on": []}])
            r["plans"][p["id"]] = p
            r["selected_plan"] = p["id"]
        return self.save(rec, change)

    def jira(self, text="New words", key="ABC-1001"):
        common.write_json(common.hp("data", "jira", key + ".json"), {"instance": JIRA, "fetched_at": self.stamp(), "card": {
            "key": key, "summary": "x", "status": "To Do", "description": text}})

    def checked(self, scope="complete", settle=True, prove=True):
        """A task in verification with one criterion and one listed check, on a fully recorded state of the code."""
        rec = self.started(scope=scope)
        rec = companion.request_verification(rec["id"], rec["revision"], ["Run the UAT checklist"])
        rec = self.observe(rec)
        if prove:
            mapping = {"criteria": ["ac1"], "coverage": "complete", "manual": {
                "kind": "acceptance", "outcome": "passed", "text": "Changed the page twice", "limits": "Chrome only", "revision": HEAD1}}
            if settle:
                mapping["checks"] = [c["id"] for c in companion.resume(rec["id"])["closure"]["checks"]]
            rec = companion.record_evidence(rec["id"], rec["revision"], mapping)
        return rec

    def close(self, rec, how="verified"):
        return companion.complete(rec["id"], rec["revision"], "Checked what is listed", "Local training task", how,
                                  "The rest waits for the importer" if how == "known_work" else None)

    def cli(self, *argv):
        out = io.StringIO()
        with redirect_stdout(out):
            code = cli.main(["companion", *argv])
        return code, out.getvalue()

    # ---- scope
    def s_nothing_selected(self):
        self.planned()
        return {}

    def s_ticket_without_a_task(self):
        return {"ticket": "ABC-1001"}

    # ---- conflict
    def s_two_attempts(self):
        self.planned()
        self.planned(repo=self.repo_b)
        return {"ticket": "ABC-1001"}

    def s_repository_missing(self):
        rec = self.planned()
        os.rename(self.repo, self.repo + "-moved")
        return {"workflow": rec["id"]}

    def s_branch_unknown(self):
        rec = self.started(steps=THREE, n=3)
        return {"workflow": self.observe(rec, detached=True)["id"]}

    def s_paused_and_the_tree_is_taken(self):
        rec = self.started(steps=THREE, n=3)
        rec = companion.pause(rec["id"], rec["revision"], "Lunch")
        self.started("ABC-1002", self.repo, sid="sess-2")
        return {"workflow": rec["id"]}

    def s_copied(self):
        return {"workflow": self.dispatch(self.approve(self.planned()), "copied")["id"]}

    def s_copied_then_expired(self):
        rec = self.dispatch(self.approve(self.planned()), "copied")
        self.advance(minutes=6)
        return {"workflow": rec["id"]}

    def s_copied_and_work_captured(self):
        rec = self.dispatch(self.approve(self.planned()), "copied")
        self.session()
        self.advance(minutes=6)
        return {"workflow": rec["id"]}

    def s_outcome_unknown(self):
        return {"workflow": self.dispatch(self.approve(self.planned()), "unknown")["id"]}

    def s_outcome_unknown_and_requirements_changed(self):
        rec = self.dispatch(self.approve(self.planned()), "unknown")
        self.jira()
        return {"workflow": rec["id"]}

    # ---- changed
    def s_requirements_changed(self):
        rec = self.approve(self.planned())
        self.jira()
        return {"workflow": rec["id"]}

    def s_plan_for_earlier_requirements(self):
        rec = self.planned(n=2)
        rec = execution.requirements(rec["id"], rec["revision"], criteria(1), "partial", "One is enough")
        return {"workflow": rec["id"]}

    def s_paused_work_for_earlier_requirements(self):
        rec = self.started(steps=THREE, n=3)
        rec = companion.pause(rec["id"], rec["revision"], "Lunch")
        rec = execution.requirements(rec["id"], rec["revision"], criteria(2), "partial", "Two are enough")
        return {"workflow": rec["id"]}

    def s_approval_expired(self):
        rec = self.approve(self.planned())
        self.advance(minutes=6)
        return {"workflow": rec["id"]}

    def s_approval_expired_with_release_question_and_news(self):
        rec = self.approve(self.planned())
        self.put(release=MAPPING, commits={"c1": {"sha": "c1", "subject": "Work", "date": self.stamp(), "repo_name": "scratch"}})
        self.advance(minutes=6)
        self.tick()
        return {"workflow": rec["id"]}

    def s_not_submitted(self):
        return {"workflow": self.dispatch(self.approve(self.planned()), "rejected")["id"]}

    def s_proof_out_of_date(self):
        return {"workflow": self.observe(self.checked(), head=HEAD2)["id"]}

    def s_reopened(self):
        rec = self.close(self.checked())
        return {"workflow": companion.reopen(rec["id"], rec["revision"], "awaiting_verification", "UAT found a regression")["id"]}

    def s_closed_and_contradicted(self):
        rec = self.close(self.checked())
        rec = companion.record_evidence(rec["id"], rec["revision"], {"criteria": ["ac1"], "coverage": "complete", "manual": {
            "kind": "acceptance", "outcome": "failed", "text": "Page three loses it", "limits": "Chrome only", "revision": HEAD1}})
        return {"workflow": rec["id"]}

    # ---- job
    def s_plan_being_written(self):
        return {"workflow": self.job(self.create(), "running", "generate", "planning")["id"]}

    def s_improvement_running(self):
        return {"workflow": self.job(self.planned(), "running")["id"]}

    def s_improvement_cancelling(self):
        return {"workflow": self.job(self.planned(), "cancel_requested")["id"]}

    def s_improvement_of_unknown_cost(self):
        return {"workflow": self.job(self.planned(), "outcome_unknown")["id"]}

    # ---- notice
    def s_release_question(self):
        rec = self.planned()
        self.put(release=MAPPING)
        return {"workflow": rec["id"]}

    def s_in_development_with_news(self):
        rec = self.started(steps=THREE, n=3)
        self.put(commits={"c1": {"sha": "c1", "subject": "Work", "date": self.stamp(), "repo_name": "scratch"}})
        self.tick()
        return {"workflow": rec["id"]}

    # ---- stage
    def s_new(self):
        return {"workflow": self.create()["id"]}

    def s_plan_saved(self):
        return {"workflow": self.planned(scope="complete")["id"]}

    def s_plan_with_a_gap(self):
        return {"workflow": self.planned(n=2, scope="complete")["id"]}

    def s_plan_nobody_can_follow(self):
        return {"workflow": self.older_plan(self.planned())["id"]}

    def s_plan_reviewed(self):
        rec = self.planned(scope="complete")
        return {"workflow": companion.review(rec["id"], rec["revision"], "Looks right")["id"]}

    def s_approved(self):
        return {"workflow": self.approve(self.planned())["id"]}

    def s_in_development(self):
        return {"workflow": self.started(steps=THREE, n=3)["id"]}

    def s_every_step_done(self):
        rec = self.observe(self.started())
        return {"workflow": companion.record_evidence(rec["id"], rec["revision"], {"steps": ["one"], "coverage": "complete", "manual": {
            "kind": "acceptance", "outcome": "passed", "text": "Works", "limits": "Chrome only", "revision": HEAD1}})["id"]}

    def s_paused(self):
        rec = self.started(steps=THREE, n=3)
        return {"workflow": companion.pause(rec["id"], rec["revision"], "Lunch")["id"]}

    def s_state_of_the_code_unknown(self):
        rec = self.started()
        return {"workflow": companion.request_verification(rec["id"], rec["revision"], ["Run it"])["id"]}

    def s_checks_remain(self):
        return {"workflow": self.checked(prove=False)["id"]}

    def s_linked_run_taken_back(self):
        """A captured run proved ac1; later the ticket's own record of that run says that it failed."""
        rec = self.checked(prove=False)
        self.captured_test(rec, "t1")
        rec = self.map(rec, evidence="test:t1", criteria=["ac1"], coverage="complete")
        self.captured_test(rec, "t1", status="failed")
        return {"workflow": rec["id"]}

    def s_listed_check_open(self):
        return {"workflow": self.checked(settle=False)["id"]}

    def s_pull_request_open(self):
        rec = self.observe(self.started())
        self.pr()
        self.tick()
        rec = companion.get(rec["id"])
        return {"workflow": companion.acknowledge(rec["id"], rec["revision"], list(rec["ingested"]))["id"]}

    def s_everything_proven(self):
        return {"workflow": self.checked()["id"]}

    def s_known_part_proven(self):
        return {"workflow": self.checked("partial")["id"]}

    # ---- closed
    def s_closed_as_verified(self):
        return {"workflow": self.close(self.checked())["id"]}

    def s_closed_for_its_known_work(self):
        return {"workflow": self.close(self.checked("partial"), "known_work")["id"]}

    def s_archived(self):
        rec = self.planned()
        return {"workflow": companion.archive(rec["id"], rec["revision"], "No longer needed")["id"]}


# state: (action ID, label, short label in the pane, where the page goes, what a press in the pane does)
EXPECT = {
    "nothing_selected": ("use_suggestion", "Use ABC-1001", "Use task", "select", "select"),
    "ticket_without_a_task": ("setup_task", "Set up task", "Set up task", "#/companion?ticket=ABC-1001", "browser setup_ticket"),
    "two_attempts": ("choose_attempt", "Choose an attempt", "Choose attempt", "the list of attempts", "go attempts"),
    "repository_missing": ("resolve_location", "Resolve repository location", "Resolve location", "resume/recovery", "browser task"),
    "branch_unknown": ("confirm_branch", "Confirm intended branch", "Confirm branch", "resume/context", "browser task"),
    "paused_and_the_tree_is_taken": ("review_owner", "Review other task", "Review owner", "resume/actions of the other task", "browser task"),
    "copied": ("check_attempt", "Check last handoff", "Check handoff", "handoff/sessions", "browser handoff"),
    "copied_then_expired": ("record_outcome", "Record handoff outcome", "Record outcome", "handoff/outcome", "browser handoff"),
    "copied_and_work_captured": ("associate_session", "Associate session", "Associate", "handoff/sessions", "browser handoff"),
    "outcome_unknown": ("record_outcome", "Record handoff outcome", "Record outcome", "handoff/outcome", "browser handoff"),
    "outcome_unknown_and_requirements_changed": ("record_outcome", "Record handoff outcome", "Record outcome", "handoff/outcome",
                                                 "browser handoff"),
    "requirements_changed": ("review_requirements", "Review changed requirements", "Review criteria", "plan/requirements", "browser plan"),
    "plan_for_earlier_requirements": ("revise_plan", "Revise plan", "Revise plan", "plan/steps", "browser plan"),
    "paused_work_for_earlier_requirements": ("revise_plan", "Revise plan", "Revise plan", "plan/steps", "browser plan"),
    "approval_expired": ("review_handoff", "Review handoff", "Review handoff", "review/approval", "browser review"),
    "approval_expired_with_release_question_and_news": ("review_handoff", "Review handoff", "Review handoff", "review/approval",
                                                        "browser review"),
    "not_submitted": ("review_handoff", "Review handoff", "Review handoff", "review/approval", "browser review"),
    "proof_out_of_date": ("recheck_evidence", "Recheck evidence", "Recheck evidence", "verify/ledger", "go evidence"),
    "reopened": ("recheck_evidence", "Recheck evidence", "Recheck evidence", "verify/ledger", "go evidence"),
    "closed_and_contradicted": ("reopen_task", "Reopen task", "Reopen task", "resume/actions", "browser task"),
    "plan_being_written": ("plan_progress", "View plan progress", "View progress", "plan/job", "browser plan"),
    "improvement_running": ("plan_progress", "View plan progress", "View progress", "plan/job", "browser plan"),
    "improvement_cancelling": ("plan_progress", "View plan progress", "View progress", "plan/job", "browser plan"),
    "improvement_of_unknown_cost": ("check_job", "Check plan job", "Check plan job", "plan/job", "browser plan"),
    "release_question": ("resolve_release", "Resolve release mapping", "Resolve release", "#/tickets/ABC-1001?tab=branches",
                         "browser delivery"),
    "in_development_with_news": ("review_changes", "Review changes", "Review changes", "resume/changes", "go changes"),
    "new": ("create_plan", "Create plan", "Create plan", "plan/manual", "browser plan"),
    "plan_saved": ("review_plan", "Review plan", "Review plan", "review/approval", "browser review"),
    "plan_with_a_gap": ("review_plan", "Review plan", "Review plan", "review/approval", "browser review"),
    "plan_nobody_can_follow": ("repair_plan", "Repair plan", "Repair plan", "plan/steps", "browser plan"),
    "plan_reviewed": ("prepare_handoff", "Prepare coding handoff", "Prepare handoff", "review/approval", "browser review"),
    "approved": ("copy_handoff", "Copy approved handoff", "Copy handoff", "handoff/copy", "copyHandoff"),
    "in_development": ("review_next_step", "Review next step", "Review next step", "resume/continuation", "go next_step"),
    "every_step_done": ("request_verification", "Request verification", "Request checks", "resume/actions", "browser task"),
    "paused": ("review_next_step", "Review next step", "Review next step", "resume/continuation", "go next_step"),
    "state_of_the_code_unknown": ("record_context", "Record current context", "Record context", "verify/context", "browser evidence"),
    "checks_remain": ("review_checks", "Review checks", "Review checks", "verify/ledger", "go evidence"),
    "linked_run_taken_back": ("review_checks", "Review checks", "Review checks", "verify/ledger", "go evidence"),
    "listed_check_open": ("review_checks", "Review checks", "Review checks", "verify/checks", "go evidence"),
    "pull_request_open": ("review_pr", "Review PR status", "Review PR status", "#/tickets/ABC-1001?tab=branches", "go pr_status"),
    "everything_proven": ("complete_task", "Complete as verified", "Complete", "verify/closure", "browser evidence"),
    "known_part_proven": ("close_known_work", "Close the known work", "Close known work", "verify/closure", "browser evidence"),
    "closed_as_verified": ("view_completion", "View evidence", "View evidence", "verify/closure", "go evidence"),
    "closed_for_its_known_work": ("view_completion", "View evidence", "View evidence", "verify/closure", "go evidence"),
    "archived": ("view_archived", "View archived task", "View archive", "resume", "browser task"),
}


def place(n):
    """Where the page goes for a step, as the matrix writes it."""
    at = n["place"]
    if n["gesture"] == "select":
        return "select"
    if n["id"] == "choose_attempt":
        return "the list of attempts"
    if at["view"]:
        return at["view"] + ("/" + at["section"] if at["section"] else "") + (
            " of the other task" if n["workflow"] and at["workflow"] != n["workflow"] else "")
    return at["href"]


class Matrix(PageBase, States):
    """AC01: per state one action ID, label, reason and place on the snapshot, detail, card, command line, page and pane."""
    maxDiff = None

    def pane(self, snap, columns=80):
        ctx = snap["context"]
        chosen = {"ticket": ctx["ticket"], "workflow": ctx.get("workflow")} if ctx["state"] in ("explicit", "ambiguous") and ctx.get("ticket") else None
        return self.tell("pane", snapshot=snap, select=chosen, columns=columns)

    def again(self):
        self.tell("close")
        self.tearDown()
        self.doCleanups()
        self.setUp()

    def test_every_state_reads_the_same_everywhere(self):
        self.assertEqual(sorted(EXPECT), sorted(n[2:] for n in dir(States) if n.startswith("s_")))
        for name in EXPECT:
            with self.subTest(name):
                self.one_state(name)
            self.again()

    def one_state(self, name):
        action, label, short, where, press = EXPECT[name]
        args = getattr(self, "s_" + name)()
        before = tree(self.home, self.user_dir)
        stack, calls = self.side_effect_free()
        with stack:
            snap = self.read("snapshot", **args)
            n, wid = snap["next_action"], args.get("workflow")
            self.assertEqual((n["id"], n["label"], n["short"], place(n)), (action, label, short, where))
            self.assertTrue(n["text"].endswith((".", "!", "?", "…")) and n["enabled"], n["text"])
            self.assertLessEqual(len(short), 16)
            wide, opens = self.pane(snap), press.startswith("browser")
            self.assertEqual(wide["label"], label + (" (browser)" if opens else ""))
            for columns in (40, 28, 20):  # the whole label when it fits, else the short one with the same verb; never cut
                narrow = self.pane(snap, columns)
                full = label + " (browser)" if opens and len(label) + 14 <= columns else label if len(label) + 4 <= columns else short
                self.assertEqual(narrow["label"], full, columns)
                self.assertEqual("Opens in browser" in narrow["text"], opens and "(browser)" not in full, columns)
            self.assertEqual(" ".join(str(x) for x in wide["does"][:1 if press == "copyHandoff" else 2]) if press != "select" else "select", press)
            if action not in ("use_suggestion", "choose_attempt", "setup_task"):
                self.assertEqual(wide["why"], n["text"], "the pane gives the same reason")
                self.assertIn("next: " + label, wide["band"])
            if n["first"]:
                self.assertIn(n["first"], wide["first"])
            if not wid:
                return
            detail = self.read("detail", workflow=wid)
            self.assertEqual(detail["next_action"], n, "the task's own page gives the same answer")
            self.assertEqual(snap["workflow_context"]["stage_label"], detail["stage_label"])
            judged = {r["criterion"]: r["status"] == "Verified" for r in detail["verification"]["rows"]}
            for c in (detail["closure"] or {}).get("criteria") or []:
                self.assertEqual(c["state"] == "verified", judged[c["id"]], "the ledger and the closing decision judge alike")
            code, text = self.cli("resume", wid)
            self.assertEqual(code, 0)
            self.assertIn("Next action: %s. %s" % (n["label"], n["text"]), text)
            shown = self.task(wid)
            [main] = self.primaries(self.look(".cmp-nextstep")) or [None]
            if where == "resume/recovery" or n["gesture"] == "select":
                self.assertIsNone(main, "you are there already: no button that leads nowhere")
            else:
                self.assertEqual(main["name"], n["opens"])
            self.assertIn("Next action: " + label + " " + n["text"], shown["text"])
            embedded = self.open("#/tickets/ABC-1001?tab=plan&w=" + wid)
            guide = self.look(".cmp-guide")
            self.assertIn(label + ". " + n["text"], guide["text"])
            self.assertEqual([c["name"] for c in self.primaries(guide)], [n["opens"]])
            self.assertEqual([c["name"] for c in self.primaries(embedded) if c["name"] == n["opens"]], [n["opens"]], "one filled button for the step")
        self.assertEqual((calls, self.posts), ([], []), "reading, drawing and opening start nothing")
        self.assertEqual(tree(self.home, self.user_dir), before, "and write nothing")

    def test_a_run_that_was_taken_back_proves_nothing_on_any_surface(self):
        """The ledger, the three measures, the closing decision and the next step judge the saved results as they stand now, before and
        after a closure. What was linked stays saved as it was."""
        why = "the run it came from is now recorded as failed"
        for closed in (False, True):
            with self.subTest(closed=closed):
                rec = self.checked(prove=False)
                self.captured_test(rec, "t1")
                rec = self.map(rec, evidence="test:t1", criteria=["ac1"], coverage="complete",
                               checks=[c["id"] for c in companion.resume(rec["id"])["closure"]["checks"]])
                rec = self.close(rec) if closed else rec
                self.assertEqual(self.read("detail", workflow=rec["id"])["measures"]["functional_verification"]["percent"], 100.0)
                self.captured_test(rec, "t1", status="failed")
                detail, ver = (self.read(op, workflow=rec["id"]) for op in ("detail", "verification"))
                for got, rows in ((detail, detail["verification"]["rows"]), (ver, ver["rows"])):
                    self.assertEqual([(r["criterion"], r["status"], r["failing"]) for r in rows], [("ac1", "Missing", True)])
                    self.assertIn(why, rows[0]["applicability"] + rows[0]["evidence"][0]["reason"])
                    m = got["measures"]["functional_verification"]
                    self.assertEqual((m["percent"], m["numerator"], m["denominator"]), (0.0, 0, 1))
                    self.assertEqual((got["closure"]["criteria"][0]["state"], got["closure"]["counts"]["verified"]), ("failing", 0))
                self.assertEqual(detail["verification"]["percent"], 0.0)
                self.assertEqual(detail["next_action"]["id"], "reopen_task" if closed else "review_checks")
                self.assertIn(why, detail["next_action"]["text"])
                page = self.task(rec["id"], "verify")["text"]
                self.assertIn("ac1 · Missing", page)
                self.assertIn("0.0% (0/1)", page)
                self.assertNotIn("100.0%", page)
                code, text = self.cli("verification", rec["id"])
                self.assertEqual((code, "0.0% (0/1)" in text, re.search(r"ac1\W+Missing", text) is not None), (0, True, True), text)
                reads = {op: self.read(op, workflow=rec["id"]) for op in ("detail", "review", "verification", "changes")}
                reads.update(planner=self.read("planner"), attention=self.read("attention"))
                pane = self.tell("screens", snapshot=self.read("snapshot", workflow=rec["id"]), select={"ticket": "ABC-1001", "workflow": rec["id"]},
                                 reads=reads, columns=80)["evidence"]
                self.assertIn("Functional verification (weighted): 0 of 1 (0%)", pane)
                self.assertIn("ac1 · Missing", pane)
                self.assertEqual([(e["id"], e["outcome"]) for e in companion.get(rec["id"])["evidence"] if e["id"] == "test:t1"], [("test:t1", "passed")])
            self.again()

    def test_a_press_on_the_step_lands_on_its_place(self):
        """The one button of each state opens the section the matrix names, and the focus goes there."""
        for name, (action, label, _, where, _) in EXPECT.items():
            if "/" not in where or where.startswith("#") or where in ("resume/recovery",) or "other task" in where:
                continue
            with self.subTest(name):
                args = getattr(self, "s_" + name)()
                self.task(args["workflow"])
                n = self.read("detail", workflow=args["workflow"])["next_action"]
                seen = self.click(n["opens"])
                view, section = where.split("/")
                self.assertIn("view=%s&section=%s" % (view, section), seen["hash"])
                self.assertNotIn("not shown at its current stage", seen["text"])
                self.assertNotEqual(seen["focus"]["tag"], "body", "the focus is on what the step is about")
                self.assertEqual(self.posts, [])
            self.again()

    # ---- without a task
    def test_no_identity_no_work_and_a_task_that_is_gone(self):
        rec = self.planned()
        self.put(title=SECRET, title_source="jira")
        cfg = copy.deepcopy(self.cfg)
        cfg["profile"].update(repos=[self.repo_b])
        write_config(common.home(), cfg)
        gone = self.read("snapshot", workflow=rec["id"])
        self.assertEqual((gone["next_action"]["id"], gone["next_action"]["target"], gone["next_action"]["group"]),
                         ("choose_task", "#/companion", "scope"))
        self.assertNotIn(SECRET, json.dumps(gone["next_action"]))
        self.assertNotIn(rec["id"], json.dumps(gone))
        write_config(common.home(), {"profile": {"repos": [self.repo]}, "watched_repos": [self.repo]})
        out = self.read("snapshot")
        self.assertEqual((out["next_action"]["id"], out["next_action"]["target"]), ("setup_profile", "#/profile?section=identity"))
        self.assertNotIn(SECRET, json.dumps(out))
        self.assertEqual(self.pane(out)["label"], "Set up profile (browser)")

    def test_a_home_without_work_says_what_setup_needs_first(self):
        for key in ("ABC-1001", "ABC-1002"):
            os.remove(store.ticket_path(key))
        cfg = copy.deepcopy(self.cfg)
        cfg["profile"]["include_tickets"] = {}
        write_config(common.home(), cfg)
        from chitragupta import readiness
        ready = readiness.read(common.load_config())["next"]
        n = self.read("snapshot")["next_action"]
        self.assertEqual((n["id"], n["label"], n["target"]), ("open_setup", "Open setup", "#/setup"))
        self.assertIn(ready["title"], n["text"])
        self.assertIn(ready["reason"].rstrip("."), n["text"])

    def test_the_documented_matrix_is_current(self):
        with open(DOC, encoding="utf-8") as f:
            doc = f.read()
        self.assertIn(START + "\n" + self.matrix() + "\n" + END, doc, "run: python -m tests.test_a18_next_action")

    def matrix(self):
        """One row per state, every cell from the answer itself; the press from what the pane does with it."""
        say = {"copyHandoff": "copies after a fresh check", "select": "selects it for viewing"}
        rows = ["| State | Group | Action ID | Label (pane, when narrow) | Opens on the page | A press in the pane | Reason |",
                "| --- | --- | --- | --- | --- | --- | --- |"]
        for name in EXPECT:
            snap = self.read("snapshot", **getattr(self, "s_" + name)())
            n, where = snap["next_action"], place(snap["next_action"])
            did = self.pane(snap)["does"]
            press = say.get(did[0]) or ("opens in the browser: " if did[0] == "browser" else "own screen: ") + str(did[1])
            rows.append("| %s | %s | `%s` | %s%s | %s | %s | %s |" % (
                name.replace("_", " ").capitalize(), n["group"], n["id"], n["label"], "" if n["short"] == n["label"] else " (%s)" % n["short"],
                "`%s`" % where if where[0] == "#" else "nothing; it selects the task" if where == "select" else where, press.replace("_", " "),
                n["text"].replace("|", "/")))
            self.again()
        used = {row[0] for row in EXPECT.values()}
        rows += ["", "Steps without a row, because they need no task, or a repository or release state other tests build:", "",
                 "| Action ID | Group | Label (pane, when narrow) | Opens |", "| --- | --- | --- | --- |"]
        for name, a in nextaction.ACTIONS.items():
            if name not in used:
                rows.append("| `%s` | %s | %s%s | %s |" % (name, a.group, a.label, "" if a.short == a.label else " (%s)" % a.short,
                                                           "/".join(x for x in (nextaction.VIEW.get(a.dest, a.dest or "own screen: " + str(a.screen)), a.section) if x)))
        return "\n".join(rows)


class Lists(States):
    """A list names the same step as the task's own page, without opening a checkpoint."""
    IN_FULL_ONLY = ("proof_out_of_date", "linked_run_taken_back", "reopened", "closed_and_contradicted", "state_of_the_code_unknown", "checks_remain",
                    "listed_check_open", "everything_proven", "known_part_proven", "archived")

    def without_facts(self):
        """A summary whose facts this version can't read: without `next`, as a later format of nextaction.saved would look."""
        real = workflowstore.slim
        patch = mock.patch.object(workflowstore, "slim", lambda rec: {k: v for k, v in real(rec).items() if k != "next"})
        patch.start()
        self.addCleanup(patch.stop)

    def card(self, wid):
        views._SLIM.clear()
        for group in ("all", "completed"):
            for c in self.read("planner", group=group)["items"]:
                if c["workflow"] == wid:
                    return c
        return None

    def ticket_step(self, card):
        rows = ticketlist.read(common.load_config(), {"q": card["ticket"]})["tickets"]
        task = next(r["task"] for r in rows if r["key"] == card["ticket"])
        self.assertEqual((task["action"], task["stage_label"], task["why"]),
                         (card["action"], card["stage_label"], views.scrub(card["next"]["text"])))
        return task

    def test_a_card_names_the_step_of_the_task(self):
        for name, (action, label, *_rest) in EXPECT.items():
            if name in self.IN_FULL_ONLY or name in ("nothing_selected", "ticket_without_a_task", "two_attempts"):
                continue
            with self.subTest(name):
                wid = getattr(self, "s_" + name)()["workflow"]
                n = self.read("snapshot", workflow=wid)["next_action"]
                with mock.patch.object(workflowstore, "_checkpoint", side_effect=AssertionError("a list opened a checkpoint")):
                    c = self.card(wid)
                    task = self.ticket_step(c)
                if n["place"]["workflow"] == wid and n["place"]["view"]:
                    self.assertIn("w=" + wid + "&view=" + n["place"]["view"], task["link"])
                elif n["place"]["href"]:
                    self.assertEqual(task["link"], n["place"]["href"])
                self.assertEqual((c["next"]["id"], c["action"]), (action, label))
                there = dict({"workflow": wid}, **c["next"])  # it names a task only where the step is done on another one
                self.assertEqual({k: there[k] for k in ("view", "section", "workflow")}, {k: n["place"][k] for k in ("view", "section", "workflow")})
                # A list keeps no plan wording and works out no closure: there its reason is the shorter one.
                if action == "review_next_step" or name == "pull_request_open":
                    self.assertTrue(c["next"]["text"])
                elif action == "view_completion":
                    self.assertTrue(n["text"].startswith(c["next"]["text"]), n["text"])
                else:
                    self.assertEqual(c["next"]["text"], n["text"])
            self.tearDown()
            self.doCleanups()
            self.setUp()

    def test_a_card_stays_small(self):
        """One answer holds as many cards as fit in 64 KiB (A09): the step repeats nothing the card already has."""
        wid = self.s_plan_with_a_gap()["workflow"]
        card = self.card(wid)
        self.assertEqual(sorted(card["next"]), ["id", "label", "section", "text", "view"])
        self.assertNotIn(wid, json.dumps(card["next"]))
        self.assertLess(len(json.dumps(card["next"])) - len(card["next"]["text"]), 120)
        self.assertLess(len(json.dumps(card)), 1310, "50 of them fit")

    def test_what_only_the_full_record_shows_is_the_step_of_the_stage(self):
        """Proof is judged against what is recorded now, which a list doesn't read: it names the stage's own step there."""
        for name in self.IN_FULL_ONLY[:-1]:
            with self.subTest(name):
                wid = getattr(self, "s_" + name)()["workflow"]
                c = self.card(wid)
                self.ticket_step(c)
                self.assertEqual(c["next"]["id"], "view_completion" if name.startswith("closed") else "review_checks")
                self.assertEqual(c["next"]["view"], "verify")
                if not name.startswith("closed"):
                    self.assertEqual(c["next"]["text"], nextaction.IN_A_LIST, "a list doesn't say that nobody can tell")
            self.tearDown()
            self.doCleanups()
            self.setUp()

    def test_an_approval_that_no_longer_fits_is_never_called_ready(self):
        """Within its five minutes: something came in for the ticket, or you recorded another state of the code."""
        came_in = {"c1": {"sha": "c1", "subject": "Work", "date": self.stamp(), "repo_name": "scratch"}}
        for name, change in (("evidence", lambda rec: self.put(commits=came_in)), ("requirements", lambda rec: self.jira()),
                             ("observation", lambda rec: self.observe(rec, HEAD2)), ("nothing", lambda rec: None)):
            with self.subTest(name):
                rec = self.approve(self.observe(self.planned()))
                change(rec)
                with mock.patch.object(workflowstore, "_checkpoint", side_effect=AssertionError("a list opened a checkpoint")):
                    c = self.card(rec["id"])
                    self.ticket_step(c)
                page = self.read("detail", workflow=rec["id"])
                want = ("Handoff ready; not submitted", "Copy approved handoff") if name == "nothing" else (
                    "Approval no longer fits; not submitted", "Review changed requirements" if name == "requirements" else "Review handoff")
                self.assertEqual((c["stage_label"], c["next"]["label"]), want)
                self.assertEqual((page["stage_label"], page["next_action"]["label"], page["next_action"]["text"]), want + (c["next"]["text"],))
            self.tearDown()
            self.doCleanups()
            self.setUp()

    def test_a_summary_without_the_facts_never_promises_more_than_the_stage(self):
        for name, want in (("approved", "review_handoff"), ("copied", "review_handoff"), ("outcome_unknown", "record_outcome"),
                           ("in_development_with_news", "review_next_step"), ("release_question", "resolve_release"),
                           ("paused_and_the_tree_is_taken", "review_owner"), ("improvement_running", "plan_progress"),
                           ("closed_for_its_known_work", "view_completion")):
            with self.subTest(name):
                self.without_facts()
                wid = getattr(self, "s_" + name)()["workflow"]
                c = self.card(wid)
                self.ticket_step(c)
                self.assertEqual((c["next"]["id"], c["next"]["text"]), (want, ""))
            self.tearDown()
            self.doCleanups()
            self.setUp()

    def test_the_saved_facts_hold_no_wording(self):
        rec = self.started(steps=THREE, n=3)
        text = json.dumps(nextaction.saved(workflowstore.load(rec["id"])))
        for hidden in (plan_body()["text"], "Expected behavior", "Add order filter", "Recorded design detail", self.repo.replace("\\", "\\\\")):
            self.assertNotIn(hidden, text)
        rec = self.planned("ABC-1002", self.repo_b, n=2)
        text = json.dumps(nextaction.saved(workflowstore.load(rec["id"])))
        self.assertIn("ac2 has no implementation", text)
        for hidden in ("Expected behavior", "Implement behavior", "Recorded design detail"):
            self.assertNotIn(hidden, text)

    def test_a_gap_that_names_a_file_is_saved_without_the_name(self):
        rec = self.create(scope="complete")
        rec = companion.save_plan(rec["id"], rec["revision"], dict(plan_body(), details={"relabelled": ["src/discounts/gold_customers.py"]}))
        self.assertIn("gold_customers", self.read("detail", workflow=rec["id"])["next_action"]["text"], "the task's own page names it")
        self.assertEqual(self.card(rec["id"])["next"]["text"], "A file the plan names is not known from recorded work.")
        with open(workflowstore._shard(rec["id"]), encoding="utf-8") as f:
            self.assertNotIn("gold_customers", f.read())

    def test_one_task_that_cannot_be_read_that_way_leaves_the_lists_standing(self):
        """A record of another version: its card names the step of the stage, and the other tasks keep theirs."""
        odd, good = self.approve(self.planned()), self.planned("ABC-1002", self.repo_b)
        real = nextaction.saved
        with mock.patch.object(nextaction, "saved", lambda rec: real(rec if rec["id"] == good["id"] else {})):
            for summaries in (True, False):
                with self.subTest(summaries=summaries):
                    if not summaries:
                        shutil.rmtree(os.path.dirname(workflowstore._shard(odd["id"])))
                    else:
                        self.save(odd, lambda r: None)
                    self.assertEqual([self.card(r["id"])["next"]["label"] for r in (odd, good)], ["Review handoff", "Review plan"])

    def test_a_closed_task_says_how_it_was_closed_in_every_list(self):
        wid = self.s_closed_for_its_known_work()["workflow"]
        c = self.card(wid)
        self.assertEqual((c["group_label"], c["stage_label"], c["action"]), ("Closed", "Known work closed", "View evidence"))
        snap = self.read("snapshot", workflow=wid)
        self.assertEqual(snap["workflow_context"]["stage_label"], "Known work closed")
        self.assertIn("full scope unconfirmed", snap["workflow_context"]["closure"]["label"])
        self.assertNotIn("Completed", json.dumps([snap["workflow_context"], snap["next_action"], c]))

    def test_updates_names_the_step_of_the_task_beside_each_alert(self):
        wid = self.s_outcome_unknown()["workflow"]
        n = self.read("snapshot", workflow=wid)["next_action"]
        rows = [i for i in self.read("attention")["items"] if i.get("task")]
        self.assertEqual({(i["next"]["id"], i["next"]["opens"]) for i in rows}, {(n["id"], n["opens"])})
        for i in rows:
            self.assertEqual(i["links"]["next"], "#/tickets/ABC-1001?tab=plan&w=%s&view=%s&section=%s" % (wid, n["place"]["view"], n["place"]["section"]))

    def test_one_row_per_task_on_home(self):
        rec = self.dispatch(self.approve(self.planned()), "unknown")
        self.job(rec, "outcome_unknown")
        att = self.read("attention")
        rows = [i for i in att["items"] if i.get("task")]
        self.assertEqual(len(rows), 2, "two facts are recorded about the task")
        self.assertEqual({(i["next"]["label"], i["links"]["next"]) for i in rows},
                         {("Record handoff outcome", "#/tickets/ABC-1001?tab=plan&w=%s&view=handoff&section=outcome" % rec["id"])})


class Checkouts(PageBase, States):
    """Two attempts of one ticket (T4): each says which checkout it is, how far it is and what it needs, before anybody chooses."""

    def two(self):
        one = self.observe(self.started(), branch="fix/filter")
        self.planned(repo=self.repo_b)
        return one["id"]

    def test_each_attempt_says_what_tells_it_from_the_other(self):
        wid = self.two()
        snap = self.read("snapshot", ticket="ABC-1001")
        rows = {c["repository"]: (c["branch"], c["stage_label"], c["next"]["label"], bool(c["saved_at"])) for c in snap["context"]["candidates"]}
        self.assertEqual(rows, {"scratch": ("fix/filter", "In development", "Review next step", True), "other": (None, "Plan saved; review needed", "Review plan", True)})
        seen = self.open("#/companion?ticket=ABC-1001")
        self.assertIn("Attempt in scratch · In development branch fix/filter · saved 8 Nov 15:30 · next: Review next step", seen["text"])
        self.assertIn("Attempt in other · Plan saved; review needed no branch recorded", seen["text"])
        self.assertEqual(len([c for c in seen["controls"] if "scratch" in c["name"]]), 1, "offered once, not twice")
        self.assertIn("w=" + wid, self.click("Attempt in scratch · In development")["hash"])
        code, text = self.cli("resume", "ABC-1001")
        self.assertEqual(code, 0)
        self.assertRegex(text, r"In development · scratch · branch fix/filter · next: Review next step · cli companion resume " + wid)
        self.assertEqual(self.posts, [])

    def test_a_branch_is_a_name_somebody_gave(self):
        self.two()
        bare = self.read("snapshot", ticket="ABC-1001", privacy=True)
        self.assertNotIn("fix/filter", json.dumps(bare))
        self.assertEqual({c["repository"]: c["branch"] for c in bare["context"]["candidates"]}, {"scratch": views.VEILED, "other": None})

    def test_with_the_summary_s_own_facts_no_record_is_read(self):
        self.two()  # each save keeps its summary
        with mock.patch.object(workflowstore, "load", side_effect=AssertionError("a record was read")):
            rows = self.read("snapshot", ticket="ABC-1001")["context"]["candidates"]
        self.assertEqual({c["branch"] for c in rows}, {"fix/filter", None})


class Attempts(States):
    """The answer about the last handoff is companionexecution.attempt_status's, without its search through every task."""

    def test_equal_to_attempt_status(self):
        seen = set()
        for name in ("approved", "approval_expired", "copied", "copied_then_expired", "copied_and_work_captured", "outcome_unknown", "not_submitted"):
            with self.subTest(name):
                rec = companion.get(getattr(self, "s_" + name)()["workflow"])
                want = execution.attempt_status(rec)
                got = views._standing(rec, False)
                self.assertEqual(got, {k: want[k] for k in got})
                seen.add(got["code"])
            self.tearDown()
            self.doCleanups()
            self.setUp()
        rec = self.dispatch(self.approve(self.planned()), "copied")
        self.started("ABC-1002", self.repo, sid="sess-2")
        self.assertEqual(views._standing(rec, True)["code"], execution.attempt_status(rec)["code"])
        self.assertLessEqual({"matched", "dispatch_unknown", "handoff_closed", "index_missing"}, seen)

    def test_every_allowed_action_has_words_and_a_place(self):
        rec = self.s_copied()["workflow"]
        a = self.read("detail", workflow=rec)["attempt"]
        self.assertEqual([w["action"] for w in a["ways"]], sessionproof.REASONS[a["code"]][2] and list(sessionproof.REASONS[a["code"]][2]))
        self.assertTrue(all(w["label"] == sessionproof.ACTIONS[w["action"]] for w in a["ways"]))


class Decision(unittest.TestCase):
    """The rules themselves, on plain facts."""

    def task(self, **more):
        return dict({"ticket": "ABC-1001", "workflow": "w_" + "1" * 64, "stage": "planned", "revision": 3, "recovery": [], "owners": [],
                     "plan": {"saved": True, "current": True, "errors": [], "gaps": [], "parts": 1, "candidates": 0}}, **more)

    def test_the_order_of_everything_at_once(self):
        """Every blocker is recorded; each one leads as soon as the ones before it are settled, and names what waits."""
        t = self.task(stage="approved", unread=2, release="Release branch not confirmed", owners=[],
                      handoff={"dispatch": "prepared", "copied": True, "problem": nextaction.EXPIRED, "code": "expired"},
                      attempt={"result": "waiting", "code": "no_session", "text": "No captured session shows it yet.", "action": "wait"},
                      recovery=[{"state": "requirements_changed", "reason": "Jira requirements changed", "action": "Record a new baseline", "blocking": True},
                                {"state": "repository_missing", "reason": "No repository folder", "action": "Map it", "blocking": True}])
        order = []
        while True:
            n = nextaction.decide({"task": t})
            order.append(n["id"])
            if n["group"] == "stage":
                break
            self.assertTrue(n["first"], n["id"])
            if n["id"] == "resolve_location":
                self.assertEqual([x["id"] for x in n["also"]], ["record_outcome", "review_requirements", "resolve_release"])
                t["recovery"] = t["recovery"][:1]
            elif n["id"] == "record_outcome":
                t["handoff"]["copied"] = False
            elif n["id"] == "review_requirements":
                t["recovery"] = []
            elif n["id"] == "review_handoff":
                self.assertIsNone(n["waits"], "a copy that can't be made is not promised")
                t["handoff"].update(problem=None, code=None)
            elif n["id"] == "resolve_release":
                self.assertEqual(n["waits"]["label"], "Copy approved handoff")
                t["release"] = None
            elif n["id"] == "review_changes":
                t["unread"] = 0
        self.assertEqual(order, ["resolve_location", "record_outcome", "review_requirements", "review_handoff", "resolve_release", "review_changes",
                                 "copy_handoff"])

    def test_one_label_per_action_and_a_short_one_with_the_same_verb(self):
        verbs = {"record_outcome": "Record", "complete_task": "Complete"}
        for aid, a in nextaction.ACTIONS.items():
            self.assertLessEqual(len(a.short), 16, aid)
            self.assertEqual(a.short.split()[0], verbs.get(aid, a.label.split()[0]), aid)
            self.assertIn(a.group, nextaction.GROUPS)
            self.assertIn(a.gesture, ("open", "copy", "select"))
            if a.dest in nextaction.VIEW and a.section:
                self.assertIn(a.section, companionnav.DESTINATIONS[a.dest][3], aid + ": the pane can open it")
        self.assertEqual(len({a.label for a in nextaction.ACTIONS.values()}), len(nextaction.ACTIONS), "no label means two things")
        self.assertEqual(set(nextaction.VIEW.items()), set(companionnav.VIEW.items()))

    def test_the_addresses_are_the_navigation_actions_own(self):
        w = "w_" + "1" * 64
        for aid, a in nextaction.ACTIONS.items():
            if not a.dest:
                continue
            given = {"workflow": w, "ticket": "ABC-1001", "section": a.section} if a.dest in nextaction.VIEW else {"ticket": "ABC-1001"}
            self.assertEqual(nextaction.href(a.dest, a.section, "ABC-1001", w), "#/" + companionnav.route(a.dest, given), aid)

    def test_facts_it_cannot_read_never_offer_an_action(self):
        for facts in (None, [], {}, {"task": 3}, {"task": {}}, {"task": {"stage": "approved"}}, {"task": self.task(recovery=[{"blocking": True}])},
                      {"task": self.task(stage="awaiting_verification", closure={"v": 9})}, {"task": self.task(plan=7)},
                      {"task": self.task(stage="no such stage")}, {"selection": 5}):
            n = nextaction.decide(facts)
            self.assertIn((n or {}).get("id"), (None, "view_task", "choose_task", "review_checks", "resolve_blocker", "review_handoff"), str(facts)[:80])

    def test_a_list_judges_no_proof_and_says_so(self):
        t = self.task(stage="awaiting_verification", listed=True)
        n = nextaction.decide({"task": t})
        self.assertEqual((n["id"], n["text"], n["closing"]), ("review_checks", nextaction.IN_A_LIST, None))
        self.assertEqual(nextaction.decide({"task": dict(t, listed=False)})["text"], nextaction.NO_CLOSURE)

    def test_a_closure_nobody_can_read_allows_nothing_and_says_why(self):
        for closure in (None, {}, {"v": 2, "allowed": {"verified": True}, "blockers": []}, {"v": 1}, "yes"):
            n = nextaction.decide({"task": self.task(stage="awaiting_verification", closure=closure)})
            self.assertEqual((n["id"], n["closing"]["allowed"], n["text"]), ("review_checks", [], nextaction.NO_CLOSURE))

    def test_later_news_leads_only_when_it_contradicts_the_proof(self):
        from tests.test_a17_verification_scope import decision
        n = nextaction.decide({"task": self.task(stage="completed", closure=decision("contradicted"))})
        self.assertEqual((n["id"], n["group"], n["place"]["section"]), ("reopen_task", "changed", "actions"))
        n = nextaction.decide({"task": self.task(stage="completed", closure=decision("news"))})
        self.assertEqual((n["id"], [w["id"] for w in n["ways"]]), ("view_completion", ["reopen_task"]))
        self.assertIn("Something came in since", n["text"])

    def test_every_closure_fixture_gets_one_step(self):
        from tests.test_a17_verification_scope import FIXTURES, decision
        want = {"complete": "complete_task", "partial": "review_checks", "partial_settled": "close_known_work", "unavailable": "close_known_work",
                "stale": "recheck_evidence", "failed": "review_checks", "reopened": "recheck_evidence", "closed_verified": "view_completion",
                "closed_known_work": "view_completion", "closed_earlier": "view_completion", "contradicted": "reopen_task", "news": "view_completion"}
        self.assertEqual(set(want), set(FIXTURES))
        for name, action in want.items():
            c = decision(name)
            stage = "completed" if c["closed"] else "awaiting_verification"
            n = nextaction.decide({"task": self.task(stage=stage, closure=c)})
            self.assertEqual(n["id"], action, name)
            self.assertEqual(n["closing"]["allowed"] if n["closing"] else [], {"complete": ["complete_task"], "partial_settled": ["close_known_work"],
                                                                               "unavailable": ["close_known_work"]}.get(name, []), name)

    def test_every_blocker_leads_somewhere(self):
        from chitragupta import verificationstatus as status
        for code in status.BLOCKERS:
            s = nextaction.settling(code, "ABC-1001", "w_" + "1" * 64)
            if code in ("unreadable", "archived", "closed", "wrong_stage", "scope_complete"):
                self.assertIsNone(s)
            else:
                self.assertTrue(s["place"]["href"], code)
                if s["place"]["view"] == "verify":
                    self.assertIn(s["place"]["section"], companionnav.DESTINATIONS["evidence"][3], code)


class Choosing(PageBase, States):
    """AC02: only the chosen task wins, a failed choice keeps the earlier view, and nothing of it is lost on the way."""

    def two(self):
        """Two attempts of one ticket in different checkouts, and a task of another ticket."""
        a = self.started(steps=THREE, n=3)
        b = self.planned(repo=self.repo_b)
        c = self.planned("ABC-1002", self.repo_b)
        self.put(title="Keep the filter", title_source="jira")
        self.put("ABC-1002", title="Export orders", title_source="jira")
        return a["id"], b["id"], c["id"]

    def about(self, seen):
        """The task the page is about: its heading, its address and the bar above it."""
        head = re.search(r"Viewing (ABC-\d+) · (\w+)", seen["text"])
        return (head.group(1), head.group(2)) if head else None

    def test_the_last_choice_wins_whatever_arrives_when(self):
        a, b, c = self.two()
        seen = self.task(a)
        self.assertEqual(self.about(seen), ("ABC-1001", "scratch"))
        self.hold = lambda path: b in path
        seen = self.open("#/companion?w=" + b)
        self.assertEqual(self.about(seen), ("ABC-1001", "scratch"), "the first task stays while the second is read")
        self.assertIn("Next unfinished step: one", seen["text"])
        self.hold = lambda path: False
        seen = self.open("#/companion?w=" + c)
        self.assertEqual(self.about(seen), ("ABC-1002", "other"))
        self.assertTrue(self.held, "the second task's answer is still on its way")
        seen = self.deliver(b)
        self.assertEqual((self.about(seen), seen["hash"]), (("ABC-1002", "other"), "#/companion?w=" + c), "its late answer changes nothing")
        self.assertIn("Export orders", seen["text"])
        self.assertNotIn("Keep the filter", seen["text"])

    def test_a_failed_choice_keeps_the_earlier_view_its_address_and_its_text(self):
        a, b, _ = self.two()
        self.task(a)
        self.fill(cmp__pause="Stopped at the badge")
        self.click("Change task")
        self.down = lambda path: b in path
        seen = self.open("#/companion?w=" + b)
        self.assertEqual((self.about(seen), seen["hash"]), (("ABC-1001", "scratch"), "#/companion?w=%s&view=resume" % a))
        self.assertIn("Could not open that task.", seen["status"])
        self.assertIn("Still viewing ABC-1001 · scratch.", seen["status"])
        self.assertIn("Stopped at the badge", [x["value"] for x in seen["controls"]])
        self.click("Pause task (capture keeps running)")
        self.assertEqual((self.posts[-1]["workflow"], self.posts[-1]["summary"]), (a, "Stopped at the badge"), "its actions still act on it")
        self.down = lambda path: False
        self.open("#/companion?w=" + a)
        self.down = lambda path: b in path
        self.open("#/companion?w=" + b)
        self.down = lambda path: False
        seen = self.click("Try again")
        self.assertEqual(self.about(seen), ("ABC-1001", "other"))

    def test_a_task_you_may_not_see_is_refused_and_the_view_stays(self):
        a, b, _ = self.two()
        self.task(a)
        seen = self.open("#/companion?w=w_" + "9" * 64)
        self.assertEqual(self.about(seen), ("ABC-1001", "scratch"))
        self.assertIn("Could not open that task.", seen["status"])

    def test_a_choice_in_the_list_opens_it_and_takes_the_focus_along(self):
        a, _, c = self.two()
        self.open("#/companion")
        seen = self.click("ABC-1002 Export orders")
        self.assertEqual((self.about(seen), seen["focus"]["id"]), (("ABC-1002", "other"), "cmp-task-h"))
        self.assertNotIn("Opening", seen["status"])
        self.click("Change task")
        self.hold = lambda path: "ABC-1001" in path
        seen = self.click("ABC-1001 Keep the filter")
        self.assertEqual(self.about(seen), ("ABC-1002", "other"), "the task on screen stays while the choice is read")
        self.assertIn("Opening ABC-1001", seen["status"])
        self.hold = lambda path: False
        seen = self.deliver("ABC-1001")
        self.assertIn("ABC-1001: choose an attempt", seen["text"])
        self.assertEqual(seen["focus"]["id"], "cmp-choose-h")
        seen = self.click("Attempt in scratch · In development")
        self.assertEqual((self.about(seen), seen["focus"]["id"]), (("ABC-1001", "scratch"), "cmp-task-h"))
        self.assertEqual(self.posts, [], "choosing writes nothing")

    def test_a_poll_from_before_an_action_never_puts_the_old_state_back(self):
        a, *_ = self.two()
        self.task(a)
        self.hold = lambda path: path.startswith("/api/companion?") and "fresh=" not in path
        self.tell("poll")
        self.assertTrue(self.held)
        seen = self.click("Pause task (capture keeps running)")
        self.assertIn("scratch · Paused", seen["text"])
        seen = self.deliver("")
        self.assertIn("scratch · Paused", seen["text"], "the poll read the task before it was paused")

    def test_an_answer_belongs_to_the_task_it_was_asked_for(self):
        a, _, c = self.two()
        self.task(a)
        self.hold = lambda path: "/actions/" in path
        self.click("Pause task (capture keeps running)")
        seen = self.open("#/companion?w=" + c)
        self.assertEqual(self.about(seen), ("ABC-1002", "other"))
        seen = self.deliver("/actions/")
        self.assertEqual(self.about(seen), ("ABC-1002", "other"))
        self.assertIn("ABC-1001: Saved.", seen["status"], "it says which task it was")
        self.assertEqual(companion.get(a)["stage"], "paused")

    def test_after_an_interruption_the_right_task_its_step_and_the_typed_text_are_there(self):
        a, _, c = self.two()
        self.task(c)
        self.task(a)
        self.fill(cmp__pause="Stopped at the badge")
        address = self.look()["hash"]
        self.tell("leave")  # the browser reloads the page
        seen = self.open(address)
        self.assertEqual(self.about(seen), ("ABC-1001", "scratch"))
        self.assertIn("Next unfinished step: one", seen["text"])
        self.assertIn("(revision %d)" % companion.get(a)["revision"], self.click("Plan, checkpoint and working tree")["text"])
        self.assertIn("Remaining one, two, three", seen["text"])
        self.assertIn("Stopped at the badge", [x["value"] for x in seen["controls"]])

    def test_a_revoked_account_leaves_nothing(self):
        a = self.planned(steps=THREE, n=3)["id"]
        self.put(title=SECRET, title_source="jira", ownership={"state": "you", "account": "dev-a", "checked_at": self.stamp(), "history": []})
        seen = self.task(a)
        self.assertIn(SECRET, seen["text"])
        self.task(a, "plan")
        self.click("Edit a new version")
        self.fill(cmp__ed__approach="A private note")
        cfg = copy.deepcopy(self.cfg)  # another account on this machine: the ticket was the earlier one's
        cfg["profile"].update(include_tickets={"ABC-1002": "Mine"}, accounts=[{"provider": "jira", "instance": JIRA, "id": "dev-b"}])
        write_config(common.home(), cfg)
        seen = self.tell("poll")
        for gone in (SECRET, "A private note", "ABC-1001", "Add order filter", a):
            self.assertNotIn(gone, json.dumps(seen), gone)
        self.assertIn("Your view was cleared", seen["status"])
        self.tell("leave")
        self.assertNotIn("A private note", json.dumps(self.open("#/companion")))

    def test_a_silent_server_labels_what_is_shown_and_keeps_the_text(self):
        a, *_ = self.two()
        self.task(a)
        self.fill(cmp__pause="Stopped at the badge")
        self.down = lambda path: True
        first = self.tell("poll")
        self.assertIn("The dashboard does not answer. You see what was read before", first["status"])
        self.assertEqual(self.about(first), ("ABC-1001", "scratch"))
        again = self.tell("poll")
        self.assertEqual((again["status"], again["focus"]), (first["status"], first["focus"]), "said once, and the focus stays")
        self.down = lambda path: False
        seen = self.click("Retry")
        self.assertIn("Saved data reloaded.", seen["status"])
        self.assertIn("Stopped at the badge", [x["value"] for x in seen["controls"]])

    def test_when_the_approval_runs_out_one_read_changes_the_step(self):
        rec = self.approve(self.planned())
        real = dt.datetime.now(dt.timezone.utc)
        self.now = real  # the page waits by the browser's clock
        rec = self.approve(execution.review_again(rec["id"], rec["revision"]))
        seen = self.task(rec["id"])
        self.assertIn("Next action: Copy approved handoff", seen["text"])
        self.assertIn("the approval holds until", seen["text"])
        [wait] = [ms for ms in seen["timers"] if ms > 60000]
        self.assertTrue(290000 < wait < 302000, wait)
        self.advance(minutes=6)
        n = len(self.asked)
        seen = self.tell("later")
        self.assertIn("Next action: Review handoff", seen["text"])
        self.assertIn("Next action changed: Review handoff.", seen["status"])
        self.assertNotIn("Copy approved handoff", seen["text"])
        self.assertLessEqual(len(self.asked) - n, 3, "one read of the view")
        quiet = self.tell("poll")
        self.assertEqual((quiet["status"], quiet["focus"]), (seen["status"], seen["focus"]))


class Trouble(PageBase, States):
    """AC03: what is safe to do next, said once, and a blocker that stays reachable."""

    def test_updates_shows_where_an_alert_s_task_goes_on(self):
        wid = self.s_outcome_unknown()["workflow"]
        n = self.read("snapshot", workflow=wid)["next_action"]
        seen = self.open("#/companion?view=updates")
        self.assertIn("Next step of the task in scratch: " + n["opens"], seen["text"])
        seen = self.click(n["opens"])
        self.assertIn("#/tickets/ABC-1001?tab=plan&w=%s&view=%s&section=%s" % (wid, n["place"]["view"], n["place"]["section"]), seen["hash"])
        reads = {"attention": self.read("attention"), "planner": self.read("planner")}
        pane = self.tell("screens", snapshot=self.read("snapshot", workflow=wid), select={"ticket": "ABC-1001", "workflow": wid}, reads=reads, columns=80)
        self.assertIn("Next: " + n["opens"], pane["updates"])
        self.assertIn("Next step of its task: " + n["opens"], pane["alert"])
        self.assertEqual(self.posts, [])

    def test_a_poll_without_news_says_nothing_moves_nothing_and_starts_nothing(self):
        # Hold the job age still across polls, just like the server's fixture clock.
        self.addCleanup(self.tell, "clock")
        self.tell("clock", now=int(self.now.timestamp() * 1000))
        rec = self.job(self.planned(), "running")
        self.put(release=MAPPING)
        first = self.task(rec["id"])
        self.click("View plan progress")
        before, files = self.look(), tree(self.home, self.user_dir)
        self.assertEqual((first["status"], before["status"]), ("", ""), "the same step is not announced as a new one")
        for _ in range(5):
            seen = self.tell("poll")
        self.assertEqual((seen["status"], seen["focus"], seen["text"], seen["hash"]), (before["status"], before["focus"], before["text"], before["hash"]))
        self.assertEqual((self.posts, tree(self.home, self.user_dir)), ([], files))
        self.assertIn("ABC-1001", first["text"])

    def test_a_running_a_cancelling_and_an_unknown_job_say_time_state_and_cost(self):
        rec = self.job(self.planned(), "running", created_at=(dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=3)).isoformat())
        seen = self.task(rec["id"], "plan", "job")
        self.assertIn("Running in the background. For 3 minutes. Up to $0.05 is reserved for it.", seen["text"])
        self.click("Cancel job")
        self.assertEqual((self.posts[-1]["action"], self.posts[-1]["job"]), ("cancel_job", "cj_" + "1" * 32))
        seen = self.look()
        self.assertIn("Cancelling. The call was already sent and can’t be recalled; its answer will not be used. For 3 minutes. $0.05 stays reserved until "
                      "the call ends.", seen["text"])
        self.assertNotIn("Cancel job", [c["name"] for c in seen["controls"]], "a second cancel can do nothing")
        n = self.read("detail", workflow=rec["id"])["next_action"]
        self.assertEqual(n["id"], "plan_progress")
        self.assertIn("Cancelling", n["text"])
        self.assertIn("You can write a plan yourself meanwhile", n["text"])
        self.assertEqual(n["job"]["reserved"], 0.05)

    def test_a_silent_job_and_one_that_never_started(self):
        rec = self.job(self.planned(), "running", deadline_epoch=1.0)
        n = self.read("detail", workflow=rec["id"])["next_action"]
        self.assertEqual(n["id"], "check_job")
        self.assertIn("it may have been accepted", n["text"])
        self.job(rec, "queued", reservation_expires=1.0)
        n = self.read("detail", workflow=rec["id"])["next_action"]
        self.assertEqual((n["id"], n["text"]), ("check_job", "The job never started, so nothing was sent."))

    def test_an_unknown_cost_asks_for_no_second_payment_and_leaves_the_free_way_open(self):
        rec = self.job(self.planned(), "outcome_unknown")
        seen = self.task(rec["id"])
        self.assertIn("Review plan stays possible.", seen["text"])
        self.assertIn("Review plan", [c["name"] for c in self.look(".cmp-nextstep")["controls"]])
        seen = self.click("Check plan job")
        self.assertIn("$0.05 counts as used today.", seen["text"])
        self.assertIn("Nothing is retried automatically", seen["text"])
        self.assertEqual([c["name"] for c in seen["controls"] if c["name"].startswith("Retry:") and not c["off"]], [], "a second paid call is never one press away")
        self.advance(minutes=1)
        rec = companion.get(rec["id"])
        companion.review(rec["id"], rec["revision"], "Goes without it")
        self.assertEqual(self.read("detail", workflow=rec["id"])["next_action"]["id"], "prepare_handoff", "your decision settles it")

    def test_a_failing_reviewer_and_an_offline_source_never_stand_in_the_way(self):
        rec = self.planned(scope="complete")

        def failed(r):
            r["jobs"]["cj_" + "2" * 32] = {"kind": "gemini_plan", "status": "failed", "attempt": "at_2", "at": self.stamp(), "result": {}}
            r["jobs"]["cj_" + "3" * 32] = {"kind": "evaluate", "status": "outcome_unknown", "attempt": "at_3", "at": self.stamp(), "result": {}}
        rec = self.save(rec, failed)
        n = self.read("snapshot", workflow=rec["id"])["next_action"]
        self.assertEqual((n["id"], n["also"]), ("review_plan", []))
        seen = self.task(rec["id"], "review")
        self.assertIn("Your manual assessment below stays available.", seen["text"])
        snap = self.read("snapshot", workflow=rec["id"])
        self.assertTrue(all(s["recovery"] for s in snap["sources"] if s["state"] not in ("Connected",)), "every source that is not connected says what to do")

    def test_a_blocker_is_the_step_also_when_its_alert_is_put_away_or_the_eleventh(self):
        from chitragupta import companionattention as att
        rec = self.planned()
        self.put(release=MAPPING)
        for i in range(12):  # required alerts of other tasks fill the first page
            key = "ABC-%d" % (900 + i)
            self.cfg["profile"]["include_tickets"][key] = "Mine"
            common.write_json(store.ticket_path(key), dict(store.new_ticket(key), release=MAPPING))
        write_config(common.home(), self.cfg)
        rec = companion.reconcile_profile() and companion.get(rec["id"])
        for state in ("active", "acknowledged", "snoozed"):
            snap = self.read("snapshot", workflow=rec["id"])
            self.assertNotIn("ABC-1001", [i["ticket"] for i in snap["attention_summary"]["items"]])
            self.assertEqual(snap["next_action"]["id"], "resolve_release", state)
            item = next(i for i in views.attention_items(common.load_config()) if i["ticket"] == "ABC-1001")
            att.action({"action": "attention_ack" if state == "active" else "attention_snooze", "item": item["id"], "generation": item["generation"],
                        "duration": "1w"})
        quiet = self.read("attention", status="quiet", ticket="ABC-1001")
        self.assertEqual([(i["label"], i["required"]) for i in quiet["items"]], [("Resolve release mapping", True)])

    def test_an_alert_put_away_comes_back_with_new_evidence_only(self):
        from chitragupta import companionattention as att
        rec = self.dispatch(self.approve(self.planned()), "unknown")
        item = next(i for i in views.attention_items(common.load_config()) if i["kind"] == "workflow")
        att.action({"action": "attention_ack", "item": item["id"], "generation": item["generation"]})
        self.assertEqual(self.read("attention")["items"], [])
        self.assertEqual(self.read("snapshot", workflow=rec["id"])["next_action"]["id"], "record_outcome")
        self.advance(minutes=1)
        self.save(rec, lambda r: r["overlays"]["execution_status_unknown"].update(at=self.stamp(), reason="Asked again"))
        [back] = self.read("attention")["items"]
        self.assertEqual((back["presentation"]["changed"], back["next"]["label"]), (True, "Record handoff outcome"))

    def test_an_unknown_handoff_says_what_is_safe_and_sends_nothing_again(self):
        rec = self.dispatch(self.approve(self.planned()), "copied")
        seen = self.task(rec["id"], "handoff", "sessions")
        self.assertIn("Not linked yet", seen["text"])
        self.assertIn("What you can do now:", seen["text"])
        self.assertEqual(seen["focus"]["name"], "Associate captured session")
        n = self.read("snapshot", workflow=rec["id"])["next_action"]
        self.assertEqual([w["id"] for w in n["ways"] or n["also"]], [] if not n["ways"] else [w["id"] for w in n["ways"]])
        self.assertIn("so no work is done twice", n["first"])
        self.assertEqual(self.posts, [])


class Privacy(PageBase, States):
    """AC01: a masked view keeps the step and loses every wording."""

    def test_masked_reasons_hold_ids_only(self):
        for name in ("in_development", "archived", "listed_check_open", "closed_for_its_known_work", "reopened", "closed_and_contradicted"):
            with self.subTest(name):
                self.put(title=SECRET, title_source="jira")
                wid = getattr(self, "s_" + name)()["workflow"]
                bare = self.read("snapshot", workflow=wid, privacy=True)
                full = self.read("snapshot", workflow=wid)
                self.assertEqual(bare["next_action"]["id"], full["next_action"]["id"])
                text = json.dumps([bare["next_action"], bare["workflow_context"]["closure"], bare["focus"]])
                for hidden in (SECRET, "Add order filter", "No longer needed", "Run the UAT checklist", "The rest waits", "UAT found a regression",
                               "Page three loses it"):
                    self.assertNotIn(hidden, text)
                self.assertTrue(bare["next_action"]["text"])
                self.assertNotIn("None", bare["next_action"]["text"])
            self.tell("close")
            self.tearDown()
            self.doCleanups()
            self.setUp()

    def test_after_expiry_no_surface_promises_or_holds_a_copy(self):
        rec = self.approve(self.planned())
        self.advance(minutes=6)
        seen = self.task(rec["id"], "handoff")
        self.assertNotIn("Copy approved handoff", [c["name"] for c in seen["controls"]])
        self.assertNotIn(plan_body()["text"], seen["text"])
        self.assertEqual(seen["clipboard"], [])
        snap = self.read("snapshot", workflow=rec["id"])
        self.assertNotIn("Copy", json.dumps(snap["next_action"]))
        self.assertEqual(snap["workflow_context"]["stage_label"], "Approval ran out; not submitted")


class Closing(PageBase, States):
    """From a new task to a closed one with nothing but the page's own controls: every write below is what the page posted."""

    def stage(self, wid):
        return companion.get(wid)["stage"]

    def to_development(self, all_read):
        """A new task, its plan, the approval, the copy and the associated session, all on the page."""
        self.open("#/companion?ticket=ABC-1001")
        self.fill(cmp__extra="The list filter stays after a page change")
        self.assertFalse(next(c for c in self.look()["controls"] if c["id"] == "cmp-all")["checked"], "nothing is ticked beforehand")
        if all_read:
            self.fill(cmp__all=True)
        seen = self.click("Confirm baseline")
        wid = re.search(r"w=(w_[0-9a-f]{64})", seen["hash"]).group(1)
        self.assertEqual(seen["focus"]["name"], "Write a plan manually")
        self.click("Write a plan manually")
        for k in ("text", "approach", "components", "database", "risks", "testing", "verification"):
            self.fill(**{"cmp__ed__" + k: "Keep the filter in the address"})
        self.click("Save new plan version")
        self.click("Review")
        self.tell("set", what=self.read("review", workflow=wid)["execute"]["acknowledgement"], value=True)
        self.click("Prepare coding handoff")
        seen = self.click("Copy approved handoff")
        self.assertEqual(seen["clipboard"], [companion.packet(wid)])
        self.click("Record as copied")
        self.session()  # the person pasted it; the background run read what was captured
        self.click("Refresh saved data")
        seen = self.click("Associate session sess-1")
        self.assertEqual(self.stage(wid), "in_development")
        return wid

    def verify(self, wid):
        self.click("Overview")
        self.fill(cmp__ask__0="Run the UAT checklist")
        self.click("Add another check")
        self.fill(cmp__ask__1="Compare the old export")
        boxes = [c for c in self.look()["controls"] if c["name"] == "May not be needed (optional)"]
        self.assertEqual((len(boxes), [b["checked"] for b in boxes]), (2, [False, False]), "mandatory unless you say so")
        self.click("Request verification")
        return self.stage(wid)

    def context(self, seen, missing="commit, clean working tree, configuration and environment"):
        self.assertIn("Missing: " + missing, seen["text"])
        self.fill(cmp__ev__head=HEAD1, cmp__ev__worktree="clean")
        self.click("Use “default settings”")
        seen = self.click("Use “local”")
        self.assertNotIn("Not enough for a proof", self.look('[data-section="context"]')["text"])
        self.assertEqual([p for p in self.posts if p["action"] == "observe_context"], [], "a suggestion fills the field, it sends nothing")
        self.tell("click", what="Record current context")
        sent = self.posts[-1]["observation"]
        self.assertEqual(sent, {"head": HEAD1, "worktree": "clean", "config": "default settings", "environment": "local"})

    def prove(self, wid):
        self.click("Record a result for AC-1")
        for k in self.read("verification", workflow=wid)["closure"]["checks"]:
            self.tell("set", what="Listed check: " + k["text"], value=True)
        self.fill(cmp__ob__t="Changed the page twice", cmp__ob__l="Chrome only")
        self.assertNotIn("This will not count as proof", self.look()["text"])
        return self.click("Record result")

    def test_from_a_new_task_to_completed(self):
        wid = self.to_development(all_read=True)
        self.assertEqual(self.verify(wid), "awaiting_verification")
        seen = self.click("Evidence")
        self.assertIn("2 checks open", seen["text"])
        self.context(seen)
        seen = self.prove(wid)
        self.assertIn("1 criterion verified", seen["text"])
        close = self.look('[data-close="verified"]')
        self.assertIn("Still to write: your decision and why no pull request is needed.", close["text"])
        self.assertIn("Not possible now", self.look('[data-close="known_work"]')["text"])
        self.fill(cmp__done__verified="The filter stays", cmp__nopr__verified="Local training task")
        seen = self.click("Complete as verified")
        rec = companion.get(wid)
        self.assertEqual((rec["stage"], rec["completions"][-1]["closure"]["as"]), ("completed", "verified"))
        self.assertIn("Completed · 1 criterion verified", seen["text"])
        self.assertIn("Your own observation is the proof of 1 criterion and 2 listed checks", seen["text"], "what stays unconfirmed is still shown")
        self.assertEqual([p["action"] for p in self.posts], ["create", "save_plan", "approve", "record_dispatch", "associate_execution",
                                                             "request_verification", "observe_context", "record_evidence", "complete"])
        self.assertEqual(self.posts[0]["completeness"], "complete")
        self.assertEqual(self.posts[-1]["digest"], rec["completions"][-1]["closure"]["digest"], "closed on exactly what was shown")
        self.assertEqual(rec["jobs"], {}, "no model call was asked for")
        card = next(c for c in self.read("planner", group="completed")["items"] if c["workflow"] == wid)
        self.assertEqual(card["stage_label"], "Completed")

    def test_from_a_new_task_to_known_work_closed(self):
        wid = self.to_development(all_read=False)
        self.verify(wid)
        self.context(self.click("Evidence"))
        self.prove(wid)
        verified = self.look('[data-close="verified"]')["text"]
        self.assertIn("Not possible now", verified)
        self.assertRegex(verified, "requirements (are partial|were not available)")
        self.fill(cmp__done__known_work="Closing what is known", cmp__nopr__known_work="Local training task")
        close = self.look('[data-close="known_work"]')
        self.assertIn("Still to write: why the rest may stay open.", close["text"])
        self.assertTrue(next(c for c in close["controls"] if c["tag"] == "button")["off"])
        self.fill(cmp__rest="The ticket has no written criteria")
        seen = self.click("Close the known work")
        rec = companion.get(wid)
        self.assertEqual((rec["stage"], rec["completions"][-1]["closure"]["as"]), ("completed", "known_work"))
        self.assertIn("Known work closed · 1 known criterion verified", seen["text"])
        self.assertIn("Why the rest stayed open: The ticket has no written criteria", seen["text"])
        self.assertIn("What stays unconfirmed", seen["text"])
        self.assertNotIn("Completed ·", seen["text"])
        self.assertEqual((rec["jobs"], self.posts[0]["completeness"] != "complete"), ({}, True))

    def test_a_result_that_cannot_count_is_said_before_it_is_recorded(self):
        rec = self.started()
        rec = companion.observe_context(rec["id"], rec["revision"], {"head": HEAD1, "worktree": "clean"})
        seen = self.task(rec["id"], "verify", "observation")
        self.assertIn("The recorded state of the code lacks configuration and environment.", seen["text"])
        self.assertIn("a result recorded before that never counts", seen["text"])
        names = [c["name"] for c in seen["controls"]]
        self.assertIn("Record it anyway", names)
        self.assertNotIn("Record result", names)
        seen = self.click("Go to the current context")
        self.assertEqual(seen["focus"]["id"], "cmp-ev-head")
        self.assertEqual([c["value"] for c in seen["controls"] if c["id"] in ("cmp-ev-head", "cmp-ev-worktree")], [HEAD1, "clean"],
                         "what was recorded last is there")
        self.fill(cmp__ev__config="default settings", cmp__ev__environment="QA")
        self.click("Record current context")
        seen = self.click("Record a result for AC-1")
        self.assertNotIn("This will not count as proof", seen["text"])
        self.fill(cmp__ob__r=HEAD2)
        self.assertIn("The recorded commit is %s. A result for another commit does not count for it." % HEAD1, self.look()["text"])
        self.assertEqual([p["action"] for p in self.posts], ["observe_context"])

    def test_what_changed_meanwhile_stops_the_closure_and_the_text_stays(self):
        wid = self.s_everything_proven()["workflow"]
        self.task(wid, "verify", "closure")
        self.fill(cmp__done__verified="The filter stays", cmp__nopr__verified="Local training task")
        rec = companion.get(wid)
        companion.record_evidence(wid, rec["revision"], {"criteria": ["ac1"], "coverage": "complete", "manual": {
            "kind": "acceptance", "outcome": "failed", "text": "Page three loses it", "limits": "Chrome only", "revision": HEAD1}})
        seen = self.click("Complete as verified")
        self.assertEqual(self.stage(wid), "awaiting_verification")
        self.assertIn("ac1 fails", seen["text"], "the reload shows what came in")
        self.assertIn("Your entered text is kept", seen["status"])
        self.save(companion.get(wid), lambda r: r["evidence"].pop())
        seen = self.click("Refresh saved data")
        values = {c["id"]: c["value"] for c in seen["controls"]}
        self.assertEqual((values["cmp-done-verified"], values["cmp-nopr-verified"]), ("The filter stays", "Local training task"))
        self.click("Complete as verified")
        self.assertEqual(self.stage(wid), "completed")

    def test_a_decision_on_an_outdated_answer_is_refused_beside_the_form(self):
        wid = self.s_everything_proven()["workflow"]
        self.task(wid, "verify", "closure")
        self.fill(cmp__done__verified="The filter stays", cmp__nopr__verified="Local training task")
        self.put(commits={"c1": {"sha": "c1", "subject": "Work", "date": self.stamp(), "repo_name": "scratch"}})
        tk = self.tk()
        tk["tests"]["t9"] = {"id": "t9", "at": self.stamp(minutes=2), "day": "2026-11-08", "session": "sess-1", "command": "python -m unittest tests.test_other",
                             "status": "failed"}
        common.write_json(store.ticket_path("ABC-1001"), tk)  # the same revision, another answer
        seen = self.click("Complete as verified")
        self.assertEqual(self.stage(wid), "awaiting_verification")
        form = self.look('[data-close="verified"]')
        self.assertIn("Not closed", form["text"])
        self.assertIn("Your text is kept", form["text"])
        self.assertEqual({c["id"]: c["value"] for c in form["controls"]}["cmp-done-verified"], "The filter stays")
        self.assertIn("A captured run failed", seen["text"])
        self.click("Complete as verified")
        self.assertEqual(self.stage(wid), "completed", "what is shown now is what it was closed on")

    def test_checks_listed_long_ago_say_what_to_do_with_each(self):
        rec = self.observe(self.started(scope="complete"))

        def earlier(r):  # as a version before this rule saved it: texts only
            r["stage"] = "awaiting_verification"
            r["verification_request"] = {"checks": ["Run the UAT checklist", "Ask the support team"], "at": self.stamp(), "implementation": "not claimed"}
        rec = self.save(rec, earlier)
        self.task(rec["id"], "verify", "checks")
        seen = self.look('[data-section="checks"]')
        self.assertIn("2 checks still need a result before this task can be closed, also when they were listed long ago.", seen["text"])
        self.assertEqual(seen["text"].count("What to do: Record its result: a test or CI run, or your own acceptance observation."), 2)
        self.assertEqual(seen["text"].count("It is mandatory, so it can’t be set aside."), 2)
        seen = self.click("Record a result for the check: Ask the support team")
        self.assertTrue(next(c for c in seen["controls"] if c["name"] == "Listed check: Ask the support team")["checked"])
        self.fill(cmp__ob__t="They agree", cmp__ob__l="One team")
        self.click("Record result")
        states = {c["text"]: c["state"] for c in self.read("verification", workflow=rec["id"])["closure"]["checks"]}
        self.assertEqual(states, {"Run the UAT checklist": "open", "Ask the support team": "verified"})

    def test_an_optional_check_can_be_set_aside_with_a_reason(self):
        rec = self.observe(self.started(scope="complete"))
        rec = companion.request_verification(rec["id"], rec["revision"], ["Run the UAT checklist"], optional=["Compare the old export"])
        self.task(rec["id"], "verify", "checks")
        seen = self.look('[data-section="checks"]')
        self.assertEqual(seen["text"].count("This check is not needed"), 1, "only the optional one offers it")
        self.click("This check is not needed")
        kid = next(c["id"] for c in self.read("verification", workflow=rec["id"])["closure"]["checks"] if c["optional"])
        self.tell("set", what="#cmp-nn-" + kid, value="The export is gone")
        self.click("Set this check aside")
        self.assertEqual(self.posts[-1]["mapping"], {"checks": [kid], "not_needed": "The export is gone"})
        self.assertIn("Not needed", self.look('[data-section="checks"]')["text"])

    def test_later_news_is_shown_apart_and_reopening_is_never_sent_by_itself(self):
        wid = self.s_closed_and_contradicted()["workflow"]
        seen = self.task(wid, "verify")
        self.assertIn("A later result contradicts the proof", seen["text"])
        self.assertNotIn("It does not contradict the proof", seen["text"])
        seen = self.click("Look at reopening it")
        values = {c["id"]: c["value"] for c in seen["controls"]}
        self.assertEqual(values["cmp-ro-t"], "awaiting_verification")
        self.assertIn("ac1 fails", values["cmp-ro-e"])
        self.assertEqual((self.posts, self.stage(wid)), ([], "completed"))
        self.fill(cmp__ro__e="UAT found it on page three")
        seen = self.click("Reopen task")
        self.assertEqual((self.posts[-1]["explanation"], self.stage(wid)), ("UAT found it on page three", "awaiting_verification"))
        self.assertIn("Next action: Recheck evidence", seen["text"])
        self.tell("close")
        self.tearDown()
        self.doCleanups()
        self.setUp()
        wid = self.s_closed_as_verified()["workflow"]
        self.pr(8)
        seen = self.task(wid, "verify")
        self.assertIn("Something came in since. It does not contradict the proof", seen["text"])
        self.assertNotIn("A later result contradicts", seen["text"])
        n = self.read("detail", workflow=wid)["next_action"]
        self.assertEqual((n["id"], [w["id"] for w in n["ways"]]), ("view_completion", ["reopen_task"]))

    def test_what_the_forms_send(self):
        call = lambda name, *args: self.tell("call", name=name, args=list(args))  # noqa: E731
        card = {"available": True, "confirmable": {"criteria": [{"id": "ac1", "text": "A"}, {"id": "ac2", "text": "B"}], "completeness": "unavailable",
                                                   "coverage": {"gaps": ["No acceptance criteria heading"], "state": "x"}}}
        rows = card["confirmable"]["criteria"]
        out = call("newTask", card, rows, " Own one \n\n", False)
        self.assertEqual((out["completeness"], [c["id"] for c in out["criteria"]], out["coverage"]["gaps"]),
                         ("unavailable", ["ac1", "ac2", "ac3"], ["No acceptance criteria heading"]), "without the statement the card's value stays")
        out = call("newTask", card, rows, "", True)
        self.assertEqual((out["completeness"], out["coverage"]["gaps"], out["coverage"]["card_gaps"]), ("complete", [], ["No acceptance criteria heading"]))
        self.assertIn("I have read the ticket", out["coverage"]["stated"])
        self.assertEqual(call("askBody", [{"text": " A "}, {"text": ""}, {"text": "B", "optional": True}]), {"checks": ["A"], "optional": ["B"]})
        last = {"head": HEAD1, "worktree": "clean", "config": "cfg-1", "environment": None, "branch": None}
        self.assertEqual(call("contextBody", {}, last), {"head": HEAD1, "worktree": "clean", "config": "cfg-1"})
        self.assertEqual(call("contextBody", {"config": ""}, last), {"head": HEAD1, "worktree": "clean"}, "a value you removed is not sent")
        self.assertEqual(call("contextBody", {}, None), {"worktree": "unknown"}, "nothing nobody saw")
        c = {"digest": "d" * 64, "needs": {"verified": ["decision"], "known_work": ["decision", "rationale", "pr_not_required"]}}
        f = {"decision": "Done", "rationale": "Rest later", "nopr": "Training"}
        self.assertEqual(call("closeBody", "verified", f, c), {"as": "verified", "decision": "Done", "pr_not_required": None, "digest": "d" * 64})
        self.assertEqual(call("closeBody", "known_work", f, c), {"as": "known_work", "decision": "Done", "pr_not_required": "Training", "digest": "d" * 64,
                                                                 "rationale": "Rest later"})
        self.assertEqual(call("mappingOf", {"checks": {"k_1": True, "k_2": False}, "how": "run", "run": "test:t1"}, HEAD1), {"checks": ["k_1"], "evidence": "test:t1"})


class Plans(PageBase, States):
    """A14 on the page: errors before gaps, parts opened as drafts, steps added, and a revised plan for started work."""

    def test_a_plan_check_nobody_can_read_is_one_named_problem(self):
        rec, good = self.planned(), planquality.report

        def broken(kind):
            def report(*a, **kw):
                if kind == "raises":
                    raise RuntimeError("no")
                out = good(*a, **kw)
                return {"none": None, "newer": dict(out, v=99), "other plan": dict(out, plan="p_" + "0" * 64), "no rows": dict(out, errors=None),
                        "bare row": dict(out, state="blocked", errors=[{"code": "x", "text": "Step one has no text."}])}[kind]
            return mock.patch.object(planquality, "report", report)
        for kind in ("raises", "none", "newer", "other plan", "no rows", "bare row"):
            with self.subTest(kind), broken(kind):
                views._SLIM.clear()
                want = "Step one has no text." if kind == "bare row" else nextaction.UNJUDGED["text"]
                for n in (self.read("snapshot", workflow=rec["id"])["next_action"], self.read("detail", workflow=rec["id"])["next_action"],
                          nextaction.decide({"task": {"ticket": "ABC-1001", "workflow": rec["id"], "stage": "planned", "plan": nextaction.saved(rec)["plan"]}})):
                    self.assertEqual(n["id"], "repair_plan")
                    self.assertTrue(n["text"].startswith(want), n["text"])
                got = self.read("review", workflow=rec["id"])
                self.assertEqual([(e["text"], e["step"]) for e in got["quality"]["errors"]], [(want, None)])
                self.assertFalse(next(c for c in got["choices"] if c["action"] == "Execute Plan")["available"], "and nothing can be approved on it")

    def test_the_plan_s_problems_come_before_its_gaps_and_can_be_repaired(self):
        wid = self.s_plan_nobody_can_follow()["workflow"]
        seen = self.task(wid, "review")
        box = self.look('[data-section="quality"]')["text"]
        self.assertLess(box.index("to repair before an approval"), box.index("open gap"))
        seen = self.click("Repair the plan yourself")
        self.assertEqual(seen["focus"]["id"], "cmp-step-prepare", "the step that has to be repaired")
        self.assertIn("Step prepare has no text.", seen["text"])
        self.fill(cmp__step__prepare="Keep the filter")
        self.tell("set", what="AC-1 Expected behavior 1", value=True)
        self.assertEqual(self.posts, [])
        self.click("Save new plan version")
        report = planquality.report(*self.selected(wid))
        self.assertEqual((report["state"], report["errors"]), ("gaps", []))

    def selected(self, wid):
        rec = companion.get(wid)
        return rec["plans"][rec["selected_plan"]], rec["baselines"][rec["baseline"]]

    def test_add_a_step_with_the_keyboard_s_focus_and_let_it_wait_for_another(self):
        wid = self.s_plan_with_a_gap()["workflow"]
        self.task(wid, "plan", "steps")
        seen = self.click("Add verification step")
        self.assertEqual(seen["focus"]["id"], "cmp-step-step-3")
        self.fill(**{"cmp__step__step__3": "Check the second behavior"})
        before = [x["depends_on"] for x in self.selected(wid)[0]["steps"]]
        self.click("Waits for no other step")
        self.tell("set", what="Waits for one", value=True)
        self.assertEqual(self.posts, [], "nothing is saved while you edit")
        self.click("Save new plan version")
        saved = self.selected(wid)[0]["steps"]
        self.assertEqual([x["id"] for x in saved], ["one", "two", "step-3"])
        self.assertEqual(saved[2]["text"], "Check the second behavior")
        self.assertNotEqual([x["depends_on"] for x in saved][:len(before)] + [saved[2]["depends_on"]], before + [[]], "one of them waits now")
        self.assertIn(["one"], [x["depends_on"] for x in saved])

    def test_a_suggested_part_opens_as_a_draft_and_is_saved_only_by_you(self):
        steps = [{"id": "s%d" % i, "text": "Do part %d of the work" % i, "criteria": ["ac%d" % (1 + i % 3)]} for i in range(30)]
        rec = self.planned(steps=steps, n=3, scope="complete")
        q = self.read("review", workflow=rec["id"])["quality"]
        self.assertGreater(q["parts_total"], 1)
        self.task(rec["id"], "review", "parts")
        seen = self.click("Open part 1 in the editor")
        self.assertIn("Part 1 of %d. Read it, change what you want, then save it as a version of its own." % q["parts_total"], seen["text"])
        self.assertIn("Not saved yet", seen["text"])
        self.assertEqual((self.posts, len(companion.get(rec["id"])["plans"])), ([], 1), "nothing is saved by opening it")
        self.click("Save new plan version")
        rec = companion.get(rec["id"])
        saved = rec["plans"][rec["selected_plan"]]
        self.assertEqual([x["id"] for x in saved["steps"]], q["parts"][0]["steps"])
        self.assertEqual(saved["part"]["of"], next(p for p in rec["plans"] if p != rec["selected_plan"]))
        self.assertEqual(saved["text"], planquality.part_body(rec["plans"][saved["part"]["of"]], rec["baselines"][rec["baseline"]],
                                                              planquality.report(rec["plans"][saved["part"]["of"]], rec["baselines"][rec["baseline"]])["parts"][0]["id"])["text"])
        self.assertEqual(rec["stage"], "review_incomplete", "it still has to be reviewed and approved")

    def test_a_part_of_an_older_plan_asks_for_a_reload(self):
        steps = [{"id": "s%d" % i, "text": "Do part %d of the work" % i, "criteria": ["ac1"]} for i in range(30)]
        rec = self.planned(steps=steps, scope="complete")
        old = self.read("review", workflow=rec["id"])["quality"]["parts"][1]["cursor"]
        self.assertEqual(self.read("part", workflow=rec["id"], cursor=old)["number"], 2)
        for bad in (None, "x.y", old[:-1] + ("0" if old[-1] != "0" else "1")):
            with self.assertRaises(ValueError):
                self.read("part", workflow=rec["id"], **({"cursor": bad} if bad else {}))
        companion.save_plan(rec["id"], rec["revision"], plan_body(steps[:20]))
        with self.assertRaisesRegex(ValueError, "reload"):
            self.read("part", workflow=rec["id"], cursor=old)

    def test_work_paused_for_new_requirements_goes_on_with_the_revised_plan(self):
        wid = self.s_paused_work_for_earlier_requirements()["workflow"]
        seen = self.task(wid)
        self.assertIn("Next action: Revise plan", seen["text"])
        self.assertIn("The approved plan can’t be continued.", seen["text"])
        self.assertNotIn("Prepare continuation", [c["name"] for c in seen["controls"]])
        rec = companion.get(wid)
        rec = companion.save_plan(wid, rec["revision"], plan_body([
            {"id": "one", "text": "Add order filter", "criteria": ["ac1"]}, {"id": "two", "text": "Persist it", "criteria": ["ac2"]},
            {"id": "check", "text": "Verify", "kind": "verification", "criteria": ["ac1", "ac2"], "depends_on": ["one", "two"]}]))
        self.click("Refresh saved data")
        seen = self.look()
        self.assertIn("Your revised plan is saved. Preparing the continuation approves it.", seen["text"])
        self.assertIn("Goes on with your revised version 2", seen["text"])
        self.tell("set", what="I reviewed the continuation, repository differences and unresolved risks.", value=True)
        self.click("Prepare continuation")
        self.assertEqual(self.posts[-1]["plan_id"], rec["child_plan"])
        self.assertEqual(companion.get(wid)["approved_plan"], rec["child_plan"])


class CommandLine(States):
    """The text commands say the same step, where it is done, and what a closure claims."""

    def run_(self, *argv):
        out = io.StringIO()
        with redirect_stdout(out):
            code = cli.main(["companion", *argv])
        self.assertEqual(code, 0, out.getvalue())
        return out.getvalue()

    def test_a_task_without_work_and_several_attempts(self):
        text = self.run_("resume", "ABC-1001")
        self.assertIn("Next action: Set up task. No task is saved for ABC-1001 yet.", text)
        self.assertIn("Where: the dashboard (/cg:dashboard), #/companion?ticket=ABC-1001", text)
        self.s_two_attempts()
        text = self.run_("resume", "ABC-1001")
        self.assertIn("Next action: Choose an attempt. ABC-1001 has 2 saved attempts in different repositories.", text)
        self.assertEqual(text.count("cli companion resume w_"), 2)
        self.assertEqual(self.run_("planner").count("Next: Choose an attempt."), 1)

    def test_what_comes_first_and_what_waits(self):
        wid = self.s_approval_expired_with_release_question_and_news()["workflow"]
        text = self.run_("resume", wid)
        self.assertIn("Task stage: Approval ran out; not submitted ·", text)
        self.assertIn("Why this comes first: An approval that ran out or no longer fits can't be copied.", text)
        self.assertIn("Also to settle: Resolve release mapping, Review changes", text)
        self.assertIn("&view=review&section=approval", text)
        self.assertNotIn("Copy approved", text.split("Actions here")[0])

    def test_the_approved_copy_is_named_with_its_command_and_its_end(self):
        wid = self.s_approved()["workflow"]
        text = self.run_("resume", wid)
        self.assertIn("Next action: Copy approved handoff.", text)
        self.assertIn("Print the approved text here: cli companion handoff " + wid, text)
        self.assertIn("The approval holds until 2026-11-08T10:05:00+00:00", text)

    def test_closing_says_what_is_open_and_what_stays_unconfirmed(self):
        wid = self.s_listed_check_open()["workflow"]
        text = self.run_("verification", wid)
        self.assertIn("Check, open: Run the UAT checklist", text)
        self.assertIn("It can't be closed now. A listed check is open", text)
        self.tearDown()
        self.doCleanups()
        self.setUp()
        wid = self.s_known_part_proven()["workflow"]
        self.assertIn("It can be closed for its known work now.", self.run_("resume", wid))
        rec = self.close(companion.get(wid), "known_work")
        text = self.run_("resume", rec["id"])
        self.assertIn("Task stage: Known work closed ·", text)
        self.assertIn("Closing: Known work closed · 1 known criterion verified · full scope unconfirmed", text)
        self.assertIn("Unconfirmed: What else the ticket asks is not confirmed.", text)
        self.assertNotIn("Completed", text)
        planner = self.run_("planner")
        self.assertIn("Closed: 1 (collapsed", planner)
        self.assertIn("Known work closed · priority", self.run_("planner", "--group", "completed"))


class Masked(PageBase, States):
    """Privacy mode: a mark in every text a person, Jira or a tool can write, and a walk through every string of every answer."""
    WORDS = ("title", "summary", "description", "comment", "criterion", "excluded", "assumed", "lineage", "gap", "plantext", "section", "step", "supporting",
             "disposition", "risk", "reviewnote", "paused", "check", "optional", "aside", "saw", "limits", "config", "environment", "branch", "decision",
             "rationale", "nopr", "reopen", "cancel", "archive", "commit", "command", "prtitle", "item", "alert", "reminder", "jobreason", "omitted", "assess")

    @staticmethod
    def mark(word):
        return "ZQ%sQZ" % word.upper()

    def everywhere(self):
        """The ticket, its card and its history, each text with its own mark."""
        m = self.mark
        self.put(title=m("title"), title_source="jira", summary=m("summary"), branches=["feature/ABC-1001-" + m("branch")],
                 commits={"c1": {"sha": "c1c1c1c1", "subject": m("commit"), "date": self.stamp(), "repo_name": "scratch"}},
                 release=dict(MAPPING, reminders=[dict(MAPPING["reminders"][0], text=m("reminder"))]),
                 git={"alerts": [{"kind": "gap", "repo": "scratch", "text": m("alert")}], "repos": {"scratch": {"branches": [], "prs": [
                     {"number": 7, "state": "closed", "source": "feature/ABC-1001", "target": "main", "title": m("prtitle"), "head": HEAD1}]}}})
        tk = self.tk()
        tk["tests"]["t1"] = {"id": "t1", "at": self.stamp(), "day": "2026-11-08", "session": "sess-1", "command": "python " + m("command"), "status": "failed"}
        tk["items"]["it-d"] = {"id": "it-d", "kind": "decision", "title": m("item"), "detail": m("item"), "date": "2026-11-08", "ref": "raw/2026-11-08/s.jsonl:1"}
        common.write_json(store.ticket_path("ABC-1001"), tk)
        common.write_json(common.hp("data", "jira", "ABC-1001.json"), {"instance": JIRA, "fetched_at": self.stamp(), "card": {
            "key": "ABC-1001", "summary": m("title"), "status": "To Do", "description": m("description"),
            "comments": [{"id": "1", "text": m("comment"), "at": "2026-11-01"}]}})

    def body(self):
        m = self.mark
        return {"text": m("plantext"), **{k: m("section") for k in ("approach", "components", "database", "testing", "verification")}, "risks": "- " + m("risk"),
                "assumptions": [m("assumed")], "dispositions": {"ac3": {"state": "deferred", "reason": m("disposition")}},
                "steps": [{"id": "one", "text": m("step"), "criteria": ["ac1"]}, {"id": "help", "text": m("step"), "supporting": m("supporting"), "criteria": []},
                          {"id": "two", "text": m("step"), "kind": "verification", "criteria": ["ac1"], "depends_on": ["one", "help"]}]}

    def planned_(self):
        m = self.mark
        rows = [{"id": "ac1", "text": m("criterion")}, {"id": "ac2", "text": m("criterion"), "excluded": True, "rationale": m("excluded")},
                {"id": "ac3", "text": m("criterion")}]
        rec = companion.create("ABC-1001", self.repo, JIRA, rows[:1], "partial", [m("assumed")], {"gaps": [m("gap")]})
        rec = execution.requirements(rec["id"], rec["revision"], rows, "partial", m("lineage"), [m("assumed")])
        rec = companion.save_plan(rec["id"], rec["revision"], self.body())
        rec = self.job(rec, "failed", reason=m("jobreason"), omitted=[m("omitted")], history=[{"state": "failed", "at": self.stamp(), "reason": m("jobreason")}])
        rec = companionjobs.manual_assessment(rec["id"], rec["revision"], rec["selected_plan"], {"ac1": "Partial"}, m("assess"))
        return companion.review(rec["id"], rec["revision"], m("reviewnote"))

    def tasks(self):
        """One task after another in the states whose answers hold the most texts."""
        m = self.mark
        self.everywhere()
        rec = self.planned_()
        yield "reviewed", rec["id"]
        rec = self.save(rec, lambda r: r["overlays"].update(blocked={"reason": m("cancel"), "recovery": m("cancel"), "at": self.stamp(), "stage": r["stage"]}))
        yield "blocked", rec["id"]
        rec = self.save(rec, lambda r: r["overlays"].update(blocked=None))
        rec = self.approve(rec)
        self.advance(minutes=6)
        yield "expired", rec["id"]
        rec = companion.approve(rec["id"], rec["revision"], rec["selected_plan"], companion.resume(rec["id"])["context_digest"], True, "reviewed-copy")
        rec = self.associate(rec)
        rec = companion.checkpoint(rec["id"], rec["revision"], m("paused"))
        rec = companion.observe_context(rec["id"], rec["revision"], {"head": HEAD1, "worktree": "clean", "branch": m("branch"), "config": m("config"),
                                                                     "environment": m("environment")})
        yield "working", rec["id"]
        rec = companion.request_verification(rec["id"], rec["revision"], [m("check")], optional=[m("optional")])
        yield "checks open", rec["id"]
        checks = [c["id"] for c in companion.resume(rec["id"])["closure"]["checks"]]
        rec = companion.record_evidence(rec["id"], rec["revision"], {"criteria": ["ac1", "ac3"], "checks": checks[:1], "coverage": "complete", "manual": {
            "kind": "acceptance", "outcome": "passed", "text": m("saw"), "limits": m("limits"), "revision": HEAD1}})
        rec = companion.record_evidence(rec["id"], rec["revision"], {"checks": checks[1:], "not_needed": m("aside")})
        yield "provable", rec["id"]
        rec = companion.complete(rec["id"], rec["revision"], m("decision"), m("nopr"), "known_work", m("rationale"))
        yield "closed", rec["id"]
        rec = companion.reopen(rec["id"], rec["revision"], "awaiting_verification", m("reopen"))
        yield "reopened", rec["id"]
        rec = companion.archive(rec["id"], rec["revision"], m("archive"))
        yield "archived", rec["id"]

    def leaks(self, value, path=""):
        if isinstance(value, dict):
            return [x for k, v in value.items() for x in self.leaks(k, path + ".key") + self.leaks(v, "%s.%s" % (path, k))]
        if isinstance(value, (list, tuple)):
            return [x for v in value for x in self.leaks(v, path + "[]")]
        return ["%s: %s" % (path, w) for w in re.findall(r"ZQ([A-Z]+)QZ", value)] if isinstance(value, str) else []

    def screens(self, wid, snap):
        """Every screen of the pane with titles hidden, from the reads it makes (two of them can't ask for a masked answer)."""
        detail, review = (self.read(op, workflow=wid, privacy=True) for op in ("detail", "review"))
        reads = {"detail": detail, "review": review, "verification": self.read("verification", workflow=wid), "changes": self.read("changes", workflow=wid),
                 "planner": self.read("planner", privacy=True), "attention": self.read("attention", privacy=True)}
        return self.tell("screens", snapshot=snap, select={"ticket": "ABC-1001", "workflow": wid}, reads=reads, columns=80)

    def test_no_answer_holds_a_word_somebody_wrote(self):
        found, seen = [], set()
        for name, wid in self.tasks():
            for op in ("snapshot", "planner", "detail", "review", "verification", "changes", "jobs", "attention", "handoff"):
                args = {} if op in ("planner", "attention") else {"workflow": wid}
                if op == "handoff":
                    self.assertEqual(self.read(op, **args)["state"], "unavailable", "a copy itself holds the approved text")
                found += ["%s %s%s" % (name, op, x) for x in self.leaks(self.read(op, privacy=True, **args))]
                seen |= {x.split(": ")[1] for x in self.leaks(self.read(op, **args))}
            for argv in (("resume", wid), ("review", wid), ("verification", wid), ("changes", wid), ("handoff", wid), ("planner",)):
                out = io.StringIO()
                with redirect_stdout(out):
                    self.assertEqual(cli.main(["companion", *argv, "--privacy"]), 0)
                found += ["%s cli %s: %s" % (name, argv[0], x) for x in re.findall(r"ZQ([A-Z]+)QZ", out.getvalue())]
            for screen, text in self.screens(wid, self.read("snapshot", workflow=wid, privacy=True)).items():
                found += ["%s pane %s: %s" % (name, screen, x) for x in re.findall(r"ZQ([A-Z]+)QZ", text)]
        self.assertEqual(sorted(set(found)), [])
        # The marks are really in the answers without privacy: this test looks at what it claims to look at.
        self.assertLessEqual({"TITLE", "CRITERION", "GAP", "STEP", "RISK", "REVIEWNOTE", "PAUSED", "CHECK", "OPTIONAL", "ASIDE", "SAW", "LIMITS", "CONFIG",
                              "ENVIRONMENT", "BRANCH", "DECISION", "RATIONALE", "NOPR", "REOPEN", "CANCEL", "COMMIT", "COMMAND", "PRTITLE", "ITEM",
                              "ALERT", "REMINDER", "JOBREASON", "OMITTED", "ASSESS", "EXCLUDED", "LINEAGE", "DISPOSITION", "ARCHIVE"}, seen)

    def test_a_masked_closing_decision_keeps_only_what_is_listed(self):
        """Whatever verificationstatus adds later is left out until somebody says it holds no words."""
        from tests.test_a17_verification_scope import FIXTURES, decision

        def grown(v):
            if isinstance(v, dict):
                return dict({k: grown(x) for k, x in v.items()}, added_later=self.mark("later"))
            return [grown(x) for x in v] if isinstance(v, list) else v
        for name in FIXTURES:
            d = decision(name)
            bare = views._quiet(grown(d))
            self.assertNotIn("LATER", json.dumps(bare), name)
            self.assertEqual((bare["digest"], bare["allowed"], bare["counts"], bare["label"], bare["needs"]),
                             (d["digest"], d["allowed"], d["counts"], d["label"], d["needs"]), "the closing forms still work")
            self.assertEqual([(c["id"], c["state"]) for c in bare["checks"]], [(c["id"], c["state"]) for c in d["checks"]])
            self.assertEqual([b["code"] for b in bare["blockers"]], [b["code"] for b in d["blockers"]])
            for row in bare["blockers"] + bare["limits"] + ((bare["closed"] or {}).get("limits") or []):
                self.assertTrue(row["text"][:1].isupper() or row["ref"], row)
                self.assertTrue(row["repair"], "what to do stays: it is the rule's own advice")
                self.assertNotIn("{", row["text"] + row["repair"])
            for words in ("Changed the page twice", "Searched for a word", "Chrome, two accounts", "Run the UAT checklist", "UAT reported a regression",
                          "I checked what is listed", "Local training task", "waits for the importer", "Description cut"):
                self.assertNotIn(words, json.dumps(bare), name)

    # ---- the dashboard itself with companion.privacy on
    def masked(self):
        write_config(common.home(), dict(self.cfg, companion={"privacy": True}))

    def test_the_page_shows_no_wording_and_says_so(self):
        found = []
        for name, wid in self.tasks():
            self.masked()
            for view in ("resume", "plan", "review", "verify", "handoff"):
                seen = self.task(wid, view)
                self.assertIn("Privacy mode: words that you, Jira or a tool wrote are hidden here.", seen["text"])
                found += ["%s page %s: %s" % (name, view, x) for x in self.leaks([seen["text"], seen["title"], seen["controls"]])]
            found += ["%s page list: %s" % (name, x) for x in self.leaks(self.open("#/companion?view=updates")["text"])]
        self.assertEqual(sorted(set(found)), [])
        self.assertEqual(self.posts, [], "looking at a task writes nothing")
        self.task(wid, "handoff", "drafts")
        self.assertIn(self.mark("title"), self.click("Show draft text")["text"], "a text somebody asks for is shown")

    def test_an_approval_names_the_risks_it_hides(self):
        wid = next(self.tasks())[1]
        self.masked()
        seen = self.task(wid, "review", "approval")
        self.assertIn("1 risk recorded, hidden here (privacy mode). Read the saved version before you approve it.", seen["text"])
        self.assertIn("view=plan&section=versions", self.click("Read it on Plan")["hash"])
        self.assertIn(self.mark("plantext"), self.click("View version 1")["text"], "a text somebody asks for is shown")

    def test_no_placeholder_is_ever_sent_back(self):
        m = self.mark
        states = self.tasks()
        wid = next(w for name, w in states if name == "working")
        self.masked()
        seen = self.task(wid)
        off = {c["name"]: c["off"] for c in seen["controls"]}
        self.assertTrue(off["Pause task (capture keeps running)"] and off["Save checkpoint"], "either would replace a note nobody can see")
        self.assertIn("Your saved note is hidden", seen["text"])
        self.assertEqual(companion.get(wid)["summary"], m("paused"))
        self.fill(cmp__pause="Stopped at the export")
        self.click("Save checkpoint")
        self.assertEqual((self.posts[-1]["summary"], companion.get(wid)["summary"]), ("Stopped at the export", "Stopped at the export"))
        # What was recorded and is hidden is neither filled in nor sent; the form says it is missing.
        seen = self.task(wid, "resume", "context")
        self.assertIn("configuration hidden · environment hidden", seen["text"])
        self.assertIn("Not enough for a proof", seen["text"])
        self.assertEqual([c["value"] for c in seen["controls"] if c["id"] in ("cmp-oc-branch", "cmp-oc-config", "cmp-oc-environment")], ["", "", ""])
        self.fill(cmp__oc__config="defaults", cmp__oc__environment="local")
        self.click("Record current context")
        self.assertEqual(self.posts[-1]["observation"], {"head": HEAD1, "worktree": "clean", "config": "defaults", "environment": "local"})
        self.assertNotRegex(json.dumps(self.posts), "(?i)hidden|privacy mode")

    def test_a_task_closes_on_the_masked_decision_too(self):
        wid = next(w for name, w in self.tasks() if name == "provable")
        self.masked()
        self.task(wid, "verify", "closure")
        self.fill(cmp__done__known_work="Closing what is known", cmp__rest="The rest is with another team", cmp__nopr__known_work="Local training task")
        self.click("Close the known work")
        rec = companion.get(wid)
        self.assertEqual((rec["stage"], rec["completions"][-1]["closure"]["as"]), ("completed", "known_work"))
        self.assertEqual(self.posts[-1]["digest"], rec["completions"][-1]["closure"]["digest"])
        self.assertNotRegex(json.dumps(self.posts), "(?i)hidden|privacy mode")
        # Reopening starts from an empty reason: the prepared one would hold the wording.
        card = self.read("detail", workflow=wid)
        self.assertEqual(card["closure"]["closed"]["reopen"], None)

    def test_a_refusal_never_quotes_the_plan(self):
        """A plan with something that looks like a secret: the refusal quotes a masked line, which stays out in privacy mode."""
        rec = self.planned()
        rec = self.save(rec, lambda r: r["plans"][r["selected_plan"]].update(text="ZQPLANTEXTQZ password = hunter2hunter2 ZQSTEPQZ"))
        full, bare = (self.read("review", workflow=rec["id"], privacy=p) for p in (False, True))
        self.assertEqual([x["execute"]["text"]["code"] for x in (full, bare)], ["sensitive_content"] * 2)
        self.assertNotEqual(self.leaks(full["execute"]["text"]), [], "without privacy the line is named, masked")
        self.assertEqual(self.leaks(bare), [])
        self.assertEqual(bare["execute"]["text"]["reason"], "the approved text can't be handed over as it is (sensitive content)")


class Bounded(PageBase, States):
    """An answer has a size limit. Every surface that shows a list says how much of it is missing."""
    CUT = {"criteria": 11, "checks": 12, "blockers": 13, "limits": 14, "gaps": 15, "left_out": 16, "closed_limits": 17, "contradicted": 18}

    def everywhere(self, wid):
        """What the Evidence tab, the command line and the pane's Evidence screen say about closing this task."""
        self.task(wid, "verify")
        self.click("Refresh saved data")
        self.open_all()
        page = self.look()["text"]
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(cli.main(["companion", "verification", wid]), 0)
        reads = {op: self.read(op, workflow=wid) for op in ("detail", "review", "verification", "changes")}
        reads.update(planner=self.read("planner"), attention=self.read("attention"))
        screens = self.tell("screens", snapshot=self.read("snapshot", workflow=wid), select={"ticket": "ABC-1001", "workflow": wid}, reads=reads, columns=80)
        return page, out.getvalue(), screens["evidence"]

    def open_all(self):
        for name in ("Left out on purpose", "Record a result (your own check or a captured run)"):
            for c in self.look()["controls"]:
                if c["tag"] == "summary" and not c["open"] and c["name"].startswith(name):
                    self.click(c["name"])

    def test_each_cut_list_is_counted_on_each_surface(self):
        real = verificationstatus.trim

        def cut(found, **limits):
            return dict(real(found, **limits), more=dict(self.CUT))
        rec = companion.create("ABC-1001", self.repo, JIRA, [{"id": "ac1", "text": "Expected behavior 1"},
                                                             {"id": "ac2", "text": "Not here", "excluded": True, "rationale": "Another ticket"}],
                               "partial", [], {"gaps": ["The description was cut"]})
        rec = companion.save_plan(rec["id"], rec["revision"], plan_body([{"id": "one", "text": "Step one", "criteria": ["ac1"]}]))
        rec = self.associate(self.approve(companion.review(rec["id"], rec["revision"], "Reviewed")))
        rec = self.observe(rec)
        rec = companion.request_verification(rec["id"], rec["revision"], ["Run the UAT checklist"])
        with mock.patch.object(views.verificationstatus, "trim", cut):
            page, text, pane = self.everywhere(rec["id"])
            for said in ("What proves 11 more criteria is not shown beside them", "12 more listed checks not shown here: the answer has a size limit. The open ones come first",
                         "13 more things that stop it not shown here", "14 more things unconfirmed not shown here", "15 more gaps in the requirements not shown here",
                         "16 more entries not shown here", "Left out on purpose (17)"):
                self.assertIn(said, page)
            for said in ("12 more listed checks: see", "more things stop it: see", "14 more things unconfirmed: see", "15 more gaps in the requirements: see",
                         "16 more left out on purpose: see", "Left out on purpose, criterion excluded from the requirements: ac2 (Another ticket)",
                         "Requirements: The description was cut"):
                self.assertIn(said, text)
            self.assertRegex(pane, r"1[4-9] more limits in the browser")
            self.assertIn("Left out on purpose: criterion excluded from the requirements (ac2). 16 more entries in the browser.", pane)
        checks = [c["id"] for c in companion.resume(rec["id"])["closure"]["checks"]]
        rec = companion.record_evidence(rec["id"], rec["revision"], {"criteria": ["ac1"], "checks": checks, "coverage": "complete", "manual": {
            "kind": "acceptance", "outcome": "passed", "text": "Changed the page twice", "limits": "Chrome only", "revision": HEAD1}})
        rec = companion.complete(rec["id"], rec["revision"], "Done", "Local training task", "known_work", "The rest waits")
        with mock.patch.object(views.verificationstatus, "trim", cut):
            page, text, pane = self.everywhere(rec["id"])
            for said in ("17 more things unconfirmed not shown here", "18 more results that came in since not shown here", "16 more entries not shown here"):
                self.assertIn(said, page)
            for said in ("17 more things unconfirmed: see", "18 more came in since: see", "16 more left out on purpose: see"):
                self.assertIn(said, text)
            self.assertIn("18 more results came in since; see them in the browser.", pane)
            self.assertRegex(pane, r"1[7-9] more limits in the browser")

    def test_a_task_with_a_long_list_of_everything(self):
        """120 criteria, 40 of them left out for a reason, and the longest list of checks: nothing is missing without a word."""
        rows = [{"id": "ac%d" % i, "text": "Expected behavior %d" % i} for i in range(1, 121)]
        rows = [dict(r, excluded=True, rationale="Goes with another ticket " * 20) if i >= 80 else r for i, r in enumerate(rows)]
        rec = companion.create("ABC-1001", self.repo, JIRA, rows, "partial")
        steps = [{"id": "s%d" % n, "text": "Step %d" % n, "criteria": ["ac%d" % i for i in range(n * 10 + 1, n * 10 + 11)]} for n in range(8)]
        rec = companion.save_plan(rec["id"], rec["revision"], plan_body(steps))
        rec = self.associate(self.approve(companion.review(rec["id"], rec["revision"], "Reviewed")))
        rec = self.observe(rec)
        rec = companion.request_verification(rec["id"], rec["revision"], ["Check %d %s" % (i, "x" * 400) for i in range(50)])
        found = companion.resume(rec["id"])["closure"]
        got = self.read("verification", workflow=rec["id"])
        self.assertEqual(len(found["checks"]), 50)
        cut = got["closure"]["more"]
        self.assertEqual(len(got["closure"]["checks"]) + cut["checks"], 50)
        self.assertEqual(got["closure"]["counts"]["open_checks"], 50)
        page, text, pane = self.everywhere(rec["id"])
        self.assertIn("50 checks still need a result before this task can be closed", page)
        self.assertIn("%d more listed checks not shown here" % cut["checks"], page)
        self.assertIn("%d more criteria can be ticked here after More criteria" % (got["total"] - len(got["rows"])), page)
        self.assertIn("and 20 more", page, "one entry stands for all left-out criteria")
        self.assertIn("%d more listed checks: see" % cut["checks"], text)
        self.assertIn("and 20 more", text)
        self.assertIn("50 checks open", pane)
        self.assertLessEqual(len(json.dumps(got, ensure_ascii=False).encode()), views.MAX_BYTES)


class Home(PageBase, States):
    """Home's one item: the same step as the task's page, never the text of a task that is no longer yours to see."""
    NOTHING_RANKED = {"next_actions": {"actions": []}, "status": {"state": "ok"}, "title": ""}

    def stuck(self):
        """A copied handoff whose outcome nobody recorded: the kind of task Home names when nothing else is ranked."""
        return self.s_outcome_unknown()["workflow"]

    def homepage(self):
        return self.tell("focus", p=self.NOTHING_RANKED)

    def test_a_step_that_changes_is_said_in_place_and_keeps_the_focus(self):
        wid = self.stuck()
        n = self.read("snapshot", workflow=wid)["next_action"]
        seen = self.homepage()
        self.assertIn(n["opens"], seen["text"])
        self.assertIn("Open task", [c["name"] for c in seen["controls"]])
        self.assertIn("w=%s&view=%s&section=%s" % (wid, n["place"]["view"], n["place"]["section"]),
                      next(c["href"] for c in seen["controls"] if c["name"] == "Open task"))
        self.assertEqual(self.tell("point", what="Open task")["focus"]["name"], "Open task")
        same = self.tell("changed")
        self.assertEqual((same["text"], same["focus"]), (seen["text"], self.look()["focus"]), "the same answer moves nothing")
        rec = companion.get(wid)
        rec = self.save(rec, lambda r: r["overlays"].update(blocked={"reason": "The importer is down", "recovery": "Ask the owner of the importer",
                                                                     "at": self.stamp(), "stage": r["stage"]}))
        step = self.read("snapshot", workflow=wid)["next_action"]
        self.assertNotEqual(step["id"], n["id"])
        later = self.tell("changed")
        self.assertIn(step["opens"], later["text"])
        self.assertNotIn(n["opens"], later["text"])
        self.assertEqual(later["focus"]["name"], "Open task", "the focus stays where it was")

    def test_a_refused_read_takes_the_task_with_it(self):
        wid = self.stuck()
        self.assertIn("ABC-1001", self.homepage()["text"])
        self.tell("point", what="Open task")  # the focus is inside the item, so it would be kept
        write_config(common.home(), {"profile": {"repos": [self.repo]}, "watched_repos": [self.repo]})
        with self.assertRaises(PermissionError):
            self.read("attention")
        seen = self.tell("changed")
        self.assertNotIn("ABC-1001", seen["text"])
        self.assertNotIn(wid, json.dumps(seen))
        self.assertIn("Task updates unavailable", seen["text"])
        self.assertEqual(self.posts, [])

    def test_a_task_outside_the_new_scope_is_not_kept_for_the_focus(self):
        wid = self.stuck()
        self.homepage()
        self.tell("point", what="Open task")
        cfg = copy.deepcopy(self.cfg)
        cfg["profile"].update(repos=[self.repo_b])
        write_config(common.home(), cfg)
        self.assertEqual([i for i in self.read("attention")["items"] if i.get("task")], [])
        seen = self.tell("changed")
        self.assertNotIn(wid, json.dumps(seen))
        self.assertIn("All caught up", seen["text"])

    def test_a_settled_task_is_not_kept_for_the_focus_when_another_one_waits(self):
        wid = self.stuck()
        other = self.dispatch(self.approve(self.planned("ABC-1002", self.repo_b)), "unknown")["id"]
        self.assertIn("ABC-1001", self.homepage()["text"])
        self.tell("point", what="Open task")
        self.dispatch(companion.get(wid), "rejected")
        self.assertEqual({i["task"]["workflow"] for i in self.read("attention")["items"] if i.get("task")}, {other})
        seen = self.tell("changed")
        self.assertNotIn(wid, json.dumps(seen))
        self.assertIn(other, json.dumps(seen))
        self.assertEqual((seen["text"].count("ABC-1001"), "ABC-1002" in seen["text"]), (0, True))

    def test_a_failed_read_keeps_what_was_there(self):
        self.stuck()
        before = self.homepage()["text"]
        self.down = lambda path: "attention" in path
        self.assertEqual(self.tell("changed")["text"], before)


class Styles(unittest.TestCase):
    @staticmethod
    def ratio(a, b):
        def light(h):
            parts = [int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)]
            parts = [x / 12.92 if x <= .03928 else ((x + .055) / 1.055) ** 2.4 for x in parts]
            return .2126 * parts[0] + .7152 * parts[1] + .0722 * parts[2]
        a, b = sorted((light(a), light(b)), reverse=True)
        return (a + .05) / (b + .05)

    def test_copied_is_readable_on_a_filled_button(self):
        """The same button on every page (lib/ui.js CopyBtn): the wave-4 check saw it on the Companion page only."""
        with open(os.path.join(ROOT, "chitragupta", "dashboard", "app", "app.css"), encoding="utf-8") as f:
            css = f.read()
        full = lambda c: "#" + "".join(x * 2 for x in c[1:]) if len(c) == 4 else c  # noqa: E731
        schemes = [{k: full(v) for k, v in re.findall(r"--(accent|on-accent|ok): (#[0-9A-Fa-f]{3,6})", part)}
                   for part in re.split(r"(?=--accent: )", css)[1:] if "--on-accent: " in part]
        self.assertGreaterEqual(len(schemes), 3, "light, dark and the exported page")
        for c in schemes:
            self.assertGreaterEqual(self.ratio(c["on-accent"], c["accent"]), 4.5)
            if "ok" in c:  # the panel of Home and Setup sets its own accent and no green
                self.assertLess(self.ratio(c["ok"], c["accent"]), 3, "why the green can't stay")
        done = css.index(".btn.primary.copy.done { color: var(--on-accent)")
        self.assertGreater(done, css.index(".btn.copy.done { color: var(--ok)"), "after the rule it overrides")


def write_matrix():
    """Put the table of every state between the two marks of docs/changes/A18.md."""
    case = Matrix("matrix")
    Matrix.setUpClass()
    case.setUp()
    try:
        table = case.matrix()
    finally:
        case.tearDown()
        case.doCleanups()
        Matrix.doClassCleanups()
    with open(DOC, encoding="utf-8") as f:
        doc = f.read()
    head, rest = doc.split(START)
    with open(DOC, "w", encoding="utf-8", newline="\n") as f:
        f.write(head + START + "\n" + table + "\n" + END + rest.split(END)[1])
    print("%d states written to %s" % (len(EXPECT), os.path.relpath(DOC, ROOT)))


if __name__ == "__main__":
    write_matrix()
