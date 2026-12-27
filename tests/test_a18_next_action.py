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
                         configstore, nextaction, planquality, profile, sessionproof, store, workflowstore)
from chitragupta.dashboard import companion_api

DOC = os.path.join(ROOT, "docs", "changes", "A18.md")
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
  const el = what[0] === '#' ? document.getElementById(what.slice(1)) : controls().find((x) => nameOf(x) === what);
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
  return { text: tidy(words(root)), hash, focus: focusOf(), clipboard: clip.slice(),
    status: tidy(body.querySelectorAll('[role="status"]').filter((x) => !shut(x) && !x.matches('.skeleton')).map((x) => x.textContent).join(' ')),
    controls: root.querySelectorAll('a[href], button, input, select, textarea, summary').filter((x) => !shut(x)).map((el) => ({ tag: el.localName, name: nameOf(el), id: el.id,
      href: el.getAttribute('href'), off: el.hasAttribute('disabled'), primary: el.matches('.primary'), checked: !!el.checked, value: String(el.value == null ? '' : el.value) })) };
}

// ---- the pages
const root = pathToFileURL(process.env.CG_ROOT + '/').href, app = root + 'chitragupta/dashboard/app/';
const { h, render } = await import(root + 'third_party/preact/preact.module.js');
const { route, useStore } = await import(app + 'lib/core.js');
const web = await import(app + 'pages/companion.js');
const today = await import(app + 'pages/today.js');
const { pane, band } = await import(root + 'companion/hooks/render.js');
const { MODULES, freshLocal } = await import(root + 'companion/hooks/panes.js');
const { S } = await import(root + 'companion/hooks/session.js');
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
const DO = {
  async open(m) { if (shown) location.hash = m.hash; else { hash = m.hash; route.set((await import(app + 'lib/core.js')).parseRoute(m.hash)); shown = new El('div'); body.appendChild(shown); render(h(App), shown); } },
  close() { if (shown) { render(null, shown); shown.remove(); shown = null; } sessionStorage.clear(); later = []; clip.length = 0; answers = []; },
  leave() { (heard.pagehide || []).forEach((f) => f()); render(null, shown); shown.remove(); shown = null; },
  click(m) { const el = find(m.what); el.focus(); const e = fire(el, 'click');
    if (el.localName === 'summary') { const d = el.parentNode; d.open = !d.open; fire(d, 'toggle'); }
    else if (el.localName === 'a' && !e.defaultPrevented) location.hash = el.getAttribute('href'); },
  set(m) { const el = find(m.what); el.focus(); if (typeof m.value === 'boolean') { el.checked = m.value; fire(el, 'change'); } else { el.value = m.value; fire(el, el.localName === 'select' ? 'change' : 'input'); } },
  poll() { [...every.values()].forEach((f) => f()); },
  later() { const now = later; later = []; now.forEach(([, f]) => f()); },
  answers(m) { answers = m.list; },
  release(m) { answer(m.answer); },
  look() {},
};
send({ ready: true });
for await (const line of createInterface({ input: process.stdin })) {
  const m = JSON.parse(line);
  if (m.rpc) { answer(m); continue; }
  (async () => {
    if (m.do === 'pane') return draw(m);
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
        env = dict(os.environ, CG_ROOT=ROOT.replace("\\", "/"), CG_LOADER="file:///" + paths["loader.mjs"].replace("\\", "/").lstrip("/"))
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

    def cli(self, *argv):
        out = io.StringIO()
        with redirect_stdout(out):
            code = cli.main(["companion", *argv])
        return code, out.getvalue()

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
            wide, narrow = self.pane(snap), self.pane(snap, 24)
            opens = press.startswith("browser")
            self.assertEqual(wide["label"], label + (" (browser)" if opens else ""))
            self.assertEqual(narrow["label"], label if len(label) + 4 <= 24 else short)
            self.assertEqual(" ".join(str(x) for x in wide["does"][:1 if press == "copyHandoff" else 2]) if press != "select" else "select", press)
            self.assertEqual("Opens in browser" in narrow["text"], opens)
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
        self.assertIn(self.matrix(), doc, "run: python -m tests.test_a18_next_action")

    def matrix(self):
        rows = ["| State | Action ID | Label (pane, when narrow) | Page opens | A press in the pane | Reason |", "| --- | --- | --- | --- | --- | --- |"]
        for name, (action, label, short, where, press) in EXPECT.items():
            n = self.read("snapshot", **getattr(self, "s_" + name)())["next_action"]
            press = {"copyHandoff": "copies after a fresh check", "select": "selects it for viewing"}.get(press, press.replace(
                "browser ", "opens in the browser: ").replace("go ", "own screen: ")).replace("_", " ")
            rows.append("| %s | `%s` | %s%s | %s | %s | %s |" % (name.replace("_", " ").capitalize(), action, label, "" if short == label else " (%s)" % short,
                                                                  "`%s`" % where if where[0] == "#" else where, press, n["text"]))
            self.again()
        return "\n".join(rows)
