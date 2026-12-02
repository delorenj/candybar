#!/usr/bin/env node
// Consume Pilot's maintained Board API. This adapter has no ordinary mutation path.
import { readFileSync, realpathSync } from 'node:fs';
import { homedir } from 'node:os';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';
import { createHash } from 'node:crypto';

const ROOT = process.env.PM_RECONCILE_PILOT_ROOT || join(homedir(), 'code', '33GOD', 'pilot');
const own = (v) => v && typeof v === 'object' && !Array.isArray(v);
const hash = (v) => createHash('sha256').update(JSON.stringify(v)).digest('hex');
const version = (t) => Object.fromEntries(['id', 'sequence_id', 'project', 'state', 'labels', 'updated_at', 'name', 'priority', 'sort_order', 'description_html', 'archived_at'].map(k => [k, t[k] ?? null]));
const monitorTicket = (t) => Object.fromEntries(Object.entries(t).filter(([k]) => k !== 'updated_at'));
const MAX_READS = 32, MAX_ROWS = 5000, DETAIL_CAP = 6, DEADLINE_MS = 12000;
const HOLDS = ['lifecycle:needs-input', 'lifecycle:blocked', 'agent:failed'];

export async function consume(board, request) {
  // The real PX-34 contract is returned verbatim. No fallback, preparatory label,
  // refusal comment, operation lookup or retry is permitted, even after support drift.
  const capabilities = board.protectedPM.capabilities();
  const receipt = request === undefined ? null : capabilities.execution === 'refusal_only'
    ? await board.protectedPM.mutate(request)
    : { ok: false, refused: true, reason: 'capability contract changed; automatic writer stays disabled', attempted: false, effects: 'none', effects_scope: 'this_invocation_only' };
  return { automatic_writes: 'disabled', capabilities, receipt };
}

export async function observe(board, auth, { offset = 0 } = {}) {
  if (!Number.isSafeInteger(offset) || offset < 0) throw new Error('invalid observation offset');
  const plane = board.plane;
  const states = await board.lanes();
  const labels = await plane.collection('labels');
  const issues = await plane.issues();
  const index = (rows, field) => {
    if (!Array.isArray(rows) || rows.length > MAX_ROWS || rows.some((r) => !own(r) || typeof r.id !== 'string' || !r.id || typeof r[field] !== 'string') || new Set(rows.map((r) => r.id)).size !== rows.length) throw new Error('incomplete provider index');
    return new Map(rows.map((r) => [r.id, r]));
  };
  const lanes = index(states, 'name'), names = index(labels, 'name');
  if (new Set(states.map((s) => s.name)).size !== 5 || ['Backlog', 'Todo', 'In Progress', 'Done', 'Cancelled'].some((n) => !states.some((s) => s.name === n))) throw new Error('not the five stock lanes');
  if (!Array.isArray(issues) || issues.length > MAX_ROWS) throw new Error('board row bound exceeded');
  const seen = new Set(), records = [];
  for (const issue of issues) {
    if (!own(issue) || typeof issue.id !== 'string' || !issue.id || seen.has(issue.id) || !Number.isSafeInteger(issue.sequence_id) || issue.sequence_id < 1 || !lanes.has(issue.state) || !Array.isArray(issue.labels) || issue.project !== board.cfg.board) throw new Error('incomplete provider ticket');
    seen.add(issue.id);
    const labelNames = issue.labels.map((v) => names.get(typeof v === 'string' ? v : v?.id)?.name);
    if (labelNames.some((n) => typeof n !== 'string')) throw new Error('unknown provider label');
    const scopes = labelNames.filter((n) => n.toLowerCase().startsWith('repo:'));
    const scope = scopes.length === 1 ? scopes[0] : scopes.length === 0 ? '(unlabeled)' : '(ambiguous)';
    const lane = lanes.get(issue.state).name;
    if (['Done', 'Cancelled'].includes(lane) || issue.archived_at) continue;
    const selectedOwner = auth.claimants.find((c) => c.scopeLabels.some((s) => labelNames.map((n) => n.toLowerCase()).includes(s))) ?? auth.claimants[0];
    const reason = scopes.some((s) => s !== s.toLowerCase()) ? 'noncanonical scope label'
      : selectedOwner?.id !== auth.employee || !selectedOwner?.eligible ? 'foreign or unavailable selected owner'
      : !auth.scopes.includes(scope) ? 'foreign or ambiguous owner scope'
      : labelNames.includes('lifecycle:human') ? 'human hold: no writes including comments'
      : labelNames.includes('agent:working') ? 'worker label: no duplicate turn'
      : labelNames.includes('lifecycle:review') ? 'review owned by verdict path'
      : HOLDS.some((h) => labelNames.includes(h)) ? 'owning PM hold recheck required'
      : lane === 'Backlog' ? 'owning PM accept/reject disposition required'
      : lane === 'Todo' && !labelNames.includes('lifecycle:triaged') ? 'Todo awaits triage; Krebs owns catch-up'
      : lane === 'Todo' ? 'Todo awaits Krebs only' : 'implementation owned by Krebs';
    records.push({ ref: `${auth.board}-${issue.sequence_id}`, id: issue.id, scope, lane, labels: labelNames.sort(), reason,
      priority: issue.priority ?? 'unknown', sort_order: issue.sort_order ?? null,
      // No prefix-based own-comment filtering. All persisted list facts remain visible.
      fingerprint: hash(monitorTicket(issue)), observed: issue });
  }
  const priorities = ['urgent', 'high', 'medium', 'low', 'none'];
  const rank = (r) => priorities.includes(r.priority) ? priorities.indexOf(r.priority) : 5;
  records.sort((a, b) => (a.lane === 'Backlog' ? 0 : 1) - (b.lane === 'Backlog' ? 0 : 1) || rank(a) - rank(b) || (a.sort_order ?? Infinity) - (b.sort_order ?? Infinity) || a.ref.localeCompare(b.ref, 'en', { numeric: true }));
  const candidates = records.filter((r) => /owning PM/.test(r.reason));
  const selected = candidates.slice(offset, offset + DETAIL_CAP);
  for (const record of selected) {
    // Native comments and relations, not a second fictional ticket schema. Do not
    // infer resolved dependencies, authority, no live turn or an answer from absence.
    const fresh = await board.issueById(record.id);
    if (hash(version(fresh)) !== hash(version(record.observed))) throw new Error('ticket changed during observation');
    const relations = await plane.relations(record.id);
    const comments = await plane.pages(`${plane.boardUrl()}/issues/${record.id}/comments/`);
    if (!own(relations) || !Array.isArray(comments)) throw new Error('unavailable relations/comments');
    if (Object.values(relations).some(v => !Array.isArray(v)) || comments.length > MAX_ROWS) throw new Error('incomplete native relations/comments');
    const confirmed = await board.issueById(record.id);
    if (hash(version(confirmed)) !== hash(version(fresh))) throw new Error('ticket changed during detail read');
    record.detail = { ticket: fresh, relations, comments, liveness: 'unknown: not probed by read-only discovery',
      authority: 'owner judgement required; observation is not authorization' };
    record.fingerprint = hash({ ...record.detail, ticket: monitorTicket(fresh) });
  }
  return { status: 'observation_only', automatic_writes: 'disabled', owner: auth.employee, board: auth.board,
    records: records.map(({ observed, ...r }) => r),
    page: { offset, cap: DETAIL_CAP, total_candidates: candidates.length, next_offset: offset + DETAIL_CAP < candidates.length ? offset + DETAIL_CAP : null,
      detail_complete: selected.length === candidates.length, reason: 'explicit bounded detail window; uninspected tickets remain unknown' },
    eligible_backlog: 'unknown: owning PM must verify request authority, restrictions, criteria, dependencies, files and launch cut',
    replenishment: 'held/review tickets consume zero slots; accept and triage independent authorized Backlog without waiting on held answers; only Krebs starts implementation' };
}

async function main() {
  process.env.PILOT_READ_ONLY = '1';
  process.env.PLANE_READ_MAX_ATTEMPTS = '1';
  process.env.PLANE_REQUEST_TIMEOUT_MS = '3000';
  const { openBoard } = await import(pathToFileURL(join(ROOT, 'src/providers/index.js')));
  const { Plane } = await import(pathToFileURL(join(ROOT, 'src/plane.js')));
  const { loadConfig } = await import(pathToFileURL(join(ROOT, 'src/config.js')));
  const input = JSON.parse(readFileSync(0, 'utf8'));
  const cfg = loadConfig({}, { cwd: input.repo });
  const local = JSON.parse(readFileSync(join(input.repo, '.project.json'), 'utf8')).ticket_provider;
  if (cfg.provider !== 'plane' || cfg.identifier !== input.board || cfg.board !== local?.board_id || cfg.board !== input.board_id || cfg.workspace !== local?.workspace) throw new Error('Pilot binding differs from owning repository');
  // Capabilities/refusal must not resolve credentials or touch any transport.
  class NoTransport { constructor() {} request() { throw new Error('protected transport forbidden'); } }
  if (process.argv.includes('--protected')) return consume(openBoard(cfg, NoTransport), input.request);
  const started = Date.now();
  let reads = 0;
  class BoundedPlane extends Plane {
    async request(method, url, body) {
      const remaining = DEADLINE_MS - (Date.now() - started);
      const allowed = new URL(`${this.boardUrl()}/`), requested = new URL(url);
      if (method !== 'GET' || body !== undefined || !['http:', 'https:'].includes(requested.protocol) || requested.origin !== allowed.origin || !requested.pathname.startsWith(allowed.pathname) || /%(?:2e|2f|5c)/iu.test(requested.pathname) || requested.username || requested.password || requested.hash || reads >= MAX_READS || remaining <= 0) throw new Error('observation read/deadline/binding bound');
      // Pilot owns resource methods and credential resolution. Override only this
      // scoped read transport: its shared sender follows redirects by default.
      // One budget increment is one fetch, with no redirect hop or retry allowed.
      reads++;
      const response = await fetch(requested, {
        method: 'GET', redirect: 'error', credentials: 'omit', referrerPolicy: 'no-referrer',
        headers: { 'X-API-Key': this.key, 'User-Agent': 'pilot' },
        signal: AbortSignal.timeout(Math.max(1, Math.min(3000, remaining))),
      });
      if (!response.ok || response.redirected) throw new Error('observation HTTP source unavailable');
      const text = await response.text();
      if (Date.now() - started >= DEADLINE_MS || text.length > 2_000_000) throw new Error('observation response/deadline bound');
      return JSON.parse(text);
    }
  }
  const board = openBoard(cfg, BoundedPlane);
  const capability = await consume(board);
  const result = await observe(board, input, { offset: input.offset ?? 0 });
  return { ...result, capability, reads, bounds: { max_reads: MAX_READS, max_rows: MAX_ROWS, deadline_ms: DEADLINE_MS } };
}

if (process.argv[1] && realpathSync(process.argv[1]) === realpathSync(new URL(import.meta.url))) {
  const timer = setTimeout(() => { console.log(JSON.stringify({ status: 'unavailable', automatic_writes: 'disabled', reason: 'observation deadline' })); process.exit(2); }, DEADLINE_MS + 1000);
  try { console.log(JSON.stringify(await main())); }
  catch { console.log(JSON.stringify({ status: 'unavailable', automatic_writes: 'disabled', reason: 'Pilot observation/capability source unavailable; no eligibility inferred' })); process.exitCode = 2; }
  finally { clearTimeout(timer); }
}
