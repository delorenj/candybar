"""Weekly triage reconciles actual source shapes, identities and window boundaries."""
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import threading
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from candybar.token_sweep import sweep
from candybar.triage_weekly import weekly_triage

END = datetime(2026, 12, 9, tzinfo=UTC)
START = END - timedelta(days=7)


def stamp(dt):
    return dt.isoformat().replace('+00:00', 'Z')


def receipt(at, sid, nonce, tokens, key='33GOD-1'):
    return {'ts': stamp(at), 'profile': 'pm', 'key': key, 'size': 'S', 'outcome': 'triaged',
            'runs': [{'session_id': sid, 'nonce': nonce, 'size': 'S', 'tokens': tokens}]}


def database(home):
    folder = home / 'profiles' / 'pm'
    folder.mkdir(parents=True)
    con = sqlite3.connect(folder / 'state.db')
    con.executescript('''create table sessions (id text, source text, started_at real, input_tokens int,
      cache_read_tokens int, cache_write_tokens int, output_tokens int, api_call_count int,
      tool_call_count int, title text);
      create table messages (id integer primary key, session_id text, role text, content text);''')
    def add(sid, at, source, message, tokens):
        con.execute('insert into sessions values (?,?,?,?,?,?,?,?,?,?)',
                    (sid, source, at.timestamp(), tokens, 0, 0, 3, 1, 1, None))
        con.execute('insert into messages (session_id, role, content) values (?, ?, ?)', (sid, 'user', message))
    add('session1', START, 'oneshot', 'Triage the ticket 33GOD-1 at size S (policy x, run nonce1)', 90)
    add('legacy', START + timedelta(seconds=1), 'bloodbank',
        'Triage the ticket that just entered Todo on the x board: 33GOD-1', 50)
    add('missing', START + timedelta(seconds=2), 'tool',
        'Triage the ticket 33GOD-1 at size S (policy x, run nonce2)', None)
    add('atend', END, 'bloodbank', 'Triage the ticket that just entered Todo on the x board: 33GOD-1', 500)
    con.commit()
    con.close()


def test_dedup_boundaries_unknown_and_replay(tmp_path, monkeypatch):
    database(tmp_path)
    state = tmp_path / 'triage'
    state.mkdir()
    path = state / 'receipts.jsonl'
    r1 = receipt(START, 'session1', 'nonce1', {'input_side': 100, 'total': 110})
    r1_old = receipt(START, None, 'nonce1', None)
    r2 = receipt(START + timedelta(seconds=3), None, 'nonce3', None)
    r3 = receipt(END, 'atend2', 'nonce4', {'input_side': 999, 'total': 1000})
    records = [r1_old, r1, r1, r2, r3]
    path.write_text('\n'.join(json.dumps(r) for r in records) + '\n')
    monkeypatch.setenv('TRIAGE_STATE_DIR', str(state))
    first = weekly_triage(tmp_path, START.timestamp(), END.timestamp())
    path.write_text('\n'.join(json.dumps(r) for r in reversed(records)) + '\n')
    assert weekly_triage(tmp_path, START.timestamp(), END.timestamp()) == first
    assert first['runs'] == 4
    assert first['input_tokens'] == 140
    assert first['measured_runs'] == 2 and first['unknown_runs'] == 2
    assert first['mean_input_tokens'] == 70
    assert first['sized']['runs'] == 3
    assert first['coverage']['duplicate_receipt_runs'] == 2
    a = sweep(home=tmp_path, now=END.timestamp(), rows=[], gateway={})
    b = sweep(home=tmp_path, now=END.timestamp(), rows=[], gateway={})
    assert a == b
    assert a['window']['bounds'] == '[start,end)' and a['window']['timezone'] == 'UTC'
    assert a['triage_weekly'] == first


def test_session_fallback_and_unavailable_receipts(tmp_path):
    database(tmp_path)
    missing = tmp_path / 'absent'
    report = weekly_triage(tmp_path, START.timestamp(), END.timestamp(), missing)
    assert not report['coverage']['receipts']['available']
    assert report['runs'] == 3 and report['unknown_runs'] == 1
    path = tmp_path / 'receipts'
    path.write_text(json.dumps(receipt(START, 'session1', 'nonce1', None)) + '\n')
    report = weekly_triage(tmp_path, START.timestamp(), END.timestamp(), path)
    assert report['runs'] == 3 and report['input_tokens'] == 140
    assert report['by_source']['sized_session_fallback']['input_tokens'] == 90


def test_unverified_receipt_usage_and_verified_zero(tmp_path):
    database(tmp_path)
    path = tmp_path / 'receipts'
    path.write_text(json.dumps(receipt(START, 'missing', 'nonce2', {
        'input_side': 0, 'total': 0, 'source': 'sessions', 'calls': 1})) + '\n' +
        json.dumps(receipt(START, 'absent', 'absent', {'input_side': 0, 'total': 0})) + '\n')
    report = weekly_triage(tmp_path, START.timestamp(), END.timestamp(), path)
    assert report['runs'] == 4 and report['unknown_runs'] == 2
    con = sqlite3.connect(tmp_path / 'profiles' / 'pm' / 'state.db')
    con.execute("update sessions set input_tokens=0 where id='missing'")
    con.commit()
    con.close()
    report = weekly_triage(tmp_path, START.timestamp(), END.timestamp(), path)
    assert report['measured_runs'] == 3 and report['unknown_runs'] == 1
    assert report['input_tokens'] == 140


def test_conflict_and_time_attribution_are_order_independent(tmp_path):
    path = tmp_path / 'receipts'
    one = receipt(START - timedelta(seconds=1), 's', 'n', {'input_side': 100, 'total': 110})
    two = receipt(START, 's', 'n', {'input_side': 200, 'total': 210})
    def report(records):
        path.write_text(''.join(json.dumps(r) + '\n' for r in records))
        return weekly_triage(tmp_path, START.timestamp(), END.timestamp(), path)
    a = report([one, two])
    assert a == report([two, one])
    assert a['runs'] == 0
    assert a['coverage']['conflicting_usage_versions'] == 1
    assert a['coverage']['conflicting_timestamps'] == 1
    one['ts'] = stamp(START)
    two['ts'] = stamp(END)
    a = report([one, two])
    assert a == report([two, one])
    assert a['runs'] == 1 and a['unknown_runs'] == 1 and a['input_tokens'] is None


def test_preflight_excluded_but_launched_failure_counted(tmp_path):
    path = tmp_path / 'receipts'
    planned = receipt(START, None, None, None)
    planned.update(outcome='failed', error_code='route_unavailable')
    planned['runs'] = [{'size': 'S', 'route': 'x', 'token_budget': 100}]
    launched = receipt(START, None, None, None)
    launched.update(outcome='failed', error_code='model_failed')
    launched['runs'][0]['exit'] = 1
    path.write_text(''.join(json.dumps(r) + '\n' for r in (planned, launched)))
    result = weekly_triage(tmp_path, START.timestamp(), END.timestamp(), path)
    assert result['runs'] == 1 and result['unknown_runs'] == 1
    assert result['coverage']['receipts']['preflight_records'] == 1


def test_same_nonce_distinct_sessions_not_suppressed(tmp_path):
    database(tmp_path)
    con = sqlite3.connect(tmp_path / 'profiles' / 'pm' / 'state.db')
    con.execute("update messages set content=replace(content, 'nonce2', 'nonce1') where session_id='missing'")
    con.commit()
    con.close()
    path = tmp_path / 'receipts'
    path.write_text(json.dumps(receipt(START, 'session1', 'nonce1', None)) + '\n')
    result = weekly_triage(tmp_path, START.timestamp(), END.timestamp(), path)
    assert result['runs'] == 3 and result['coverage']['ambiguous_nonces'] == 1


@pytest.mark.parametrize('field', [
    'receipt', 'ts', 'profile', 'key', 'size', 'mode', 'outcome', 'error_code', 'dry_run',
    'tokens_total', 'calls_total', 'runs', 'run', 'run.session_id', 'run.nonce', 'run.size',
    'run.token_budget', 'run.over_budget', 'run.tokens', 'run.tokens.input_side',
    'run.tokens.output', 'run.tokens.total', 'run.tokens.calls',
])
@pytest.mark.parametrize('value', [None, False, 17, 'text', [], [1], {}, {'bad': 'shape'}])
def test_sweep_receipt_shape_boundary(tmp_path, monkeypatch, field, value):
    path = tmp_path / 'receipts.jsonl'
    rec = receipt(START, 's', 'n', {'input_side': 10, 'total': 11})
    if field == 'receipt':
        rec = value
    elif field == 'run':
        rec['runs'] = [value]
    elif field.startswith('run.tokens.'):
        rec['runs'][0]['tokens'][field.split('.')[-1]] = value
    elif field.startswith('run.'):
        rec['runs'][0][field.split('.')[1]] = value
    else:
        rec[field] = value
    path.write_text(json.dumps(rec) + '\n')
    monkeypatch.setenv('TRIAGE_STATE_DIR', str(tmp_path))
    result = sweep(home=tmp_path, now=END.timestamp(), rows=[], gateway={})
    quality = result['triage_weekly']['coverage']['receipts']
    assert result['totals']['hermes_tokens'] == 0
    # All invalid shapes are made visible and cannot reach the legacy collector.
    if quality.get('invalid_shape_records') or quality.get('invalid_lines'):
        assert not result['sized_triage']['available']
    if field == 'run.tokens' and value is not None and not isinstance(value, dict):
        assert quality['invalid_shape_records'] == 1
    if field == 'run.size' and value is not None and not isinstance(value, str):
        assert quality['invalid_shape_records'] == 1


def test_nonce_only_ambiguous_is_not_a_third_run(tmp_path):
    database(tmp_path)
    con = sqlite3.connect(tmp_path / 'profiles' / 'pm' / 'state.db')
    con.execute("update messages set content=replace(content, 'nonce2', 'nonce1') where session_id='missing'")
    con.commit()
    con.close()
    path = tmp_path / 'receipts'
    path.write_text(json.dumps(receipt(START, None, 'nonce1', {'input_side': 100})) + '\n')
    report = weekly_triage(tmp_path, START.timestamp(), END.timestamp(), path)
    assert report['runs'] == 3 and report['sized']['runs'] == 2
    assert report['coverage']['unresolved_identity_groups'] == 1


def test_real_cli_with_local_registry_and_receipt(tmp_path):
    database(tmp_path)
    state = tmp_path / 'triage'
    state.mkdir()
    (state / 'receipts.jsonl').write_text(json.dumps(
        receipt(START, 'session1', 'nonce1', {'input_side': 100, 'total': 110})) + '\n')

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'[]')
        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        env = dict(os.environ, TRIAGE_STATE_DIR=str(state), CANDYBAR_RESULT_FILE='')
        # The gateway is an independent live ledger; keep its CLI fixture local and deterministic.
        bin_dir = tmp_path / 'bin'
        bin_dir.mkdir()
        tokies = bin_dir / 'tokies'
        tokies.write_text('#!/bin/sh\nprintf \'%s\\n\' \'{"data":{"consumers":[],"token_share":[]}}\'\n')
        tokies.chmod(0o755)
        env['PATH'] = str(bin_dir) + os.pathsep + env['PATH']
        argv = [sys.executable, '-m', 'candybar.token_sweep', '--hermes-home', str(tmp_path),
                '--base', f'http://127.0.0.1:{server.server_port}', '--until', stamp(END), '--no-write', '--json']
        one = subprocess.run(argv, env=env, text=True, capture_output=True, check=True)
        two = subprocess.run(argv, env=env, text=True, capture_output=True, check=True)
        assert json.loads(one.stdout) == json.loads(two.stdout)
        assert json.loads(one.stdout)['triage_weekly']['input_tokens'] == 140
        receipt_file = state / 'receipts.jsonl'
        # A missing scope never invents a run, even for a unique matching identity.
        for profile in ('missing', None, '', '   '):
            for sid, nonce in (('session1', 'nonce1'), (None, 'nonce1'), ('session1', None),
                               ('receipt-only', 'unmatched')):
                unscoped = receipt(START, sid, nonce, {'input_side': 100})
                if profile == 'missing':
                    del unscoped['profile']
                else:
                    unscoped['profile'] = profile
                receipt_file.write_text(json.dumps(unscoped) + '\n')
                actual = json.loads(subprocess.run(argv, env=env, text=True, capture_output=True, check=True).stdout)
                tw = actual['triage_weekly']
                assert tw['runs'] == 3 and tw['sized']['runs'] == 2
                assert tw['coverage']['unresolved_identity_groups'] == 1
                assert tw['coverage']['receipts']['available']
        # Identical IDs in two profiles remain distinct; unscoped match cannot choose either.
        other = tmp_path / 'profiles' / 'other'
        other.mkdir()
        shutil.copyfile(tmp_path / 'profiles' / 'pm' / 'state.db', other / 'state.db')
        scoped = receipt(START, 'session1', 'nonce1', None)
        scoped_other = receipt(START, 'session1', 'nonce1', None)
        scoped_other['profile'] = 'other'
        unscoped = receipt(START, 'session1', 'nonce1', None)
        unscoped['profile'] = None
        receipt_file.write_text(''.join(json.dumps(r) + '\n' for r in (scoped, scoped_other, unscoped)))
        actual = json.loads(subprocess.run(argv, env=env, text=True, capture_output=True, check=True).stdout)
        tw = actual['triage_weekly']
        assert tw['runs'] == 6 and tw['sized']['runs'] == 4 and tw['input_tokens'] == 280
        assert tw['coverage']['unresolved_identity_groups'] == 1
        shutil.rmtree(other)
        # A properly scoped distinct receipt-only identity remains an observed unknown run.
        distinct = receipt(START, 'receipt-only', 'unmatched', {'input_side': 100})
        receipt_file.write_text(json.dumps(distinct) + '\n')
        actual = json.loads(subprocess.run(argv, env=env, text=True, capture_output=True, check=True).stdout)
        assert actual['triage_weekly']['runs'] == 4
        assert actual['triage_weekly']['coverage']['unresolved_identity_groups'] == 0
        masked = receipt(START, 'missing', 'nonce2', {'input_side': 0, 'total': 0, 'source': 'sessions', 'calls': 1})
        first = receipt(START, 'session1', 'nonce1', {'input_side': 100, 'total': 110})
        changed = receipt(START + timedelta(seconds=1), 'session1', 'nonce1', {'input_side': 200, 'total': 210})
        preflight = receipt(START, None, None, None)
        preflight.update(outcome='failed', error_code='route_unavailable')
        preflight['runs'] = [{'size': 'S', 'route': 'x'}]
        receipt_file.write_text(''.join(json.dumps(r) + '\n' for r in (masked, first, changed, preflight)))
        actual = json.loads(subprocess.run(argv, env=env, text=True, capture_output=True, check=True).stdout)
        weekly = actual['triage_weekly']
        assert weekly['runs'] == 3 and weekly['unknown_runs'] == 2 and weekly['input_tokens'] == 50
        assert weekly['coverage']['conflicting_usage_versions'] == 1
        assert weekly['coverage']['receipts']['preflight_records'] == 1
        for field in ('tokens', 'size'):
            for value in (None, False, 17, 'text', [], [1], {}, {'bad': 'shape'}):
                shaped = receipt(START, 'session1', 'nonce1', {'input_side': 100})
                shaped['runs'][0][field] = value
                receipt_file.write_text(json.dumps(shaped) + '\n')
                checked = json.loads(subprocess.run(argv, env=env, text=True, capture_output=True, check=True).stdout)
                assert 'totals' in checked and 'triage_weekly' in checked
                valid = value is None or isinstance(value, dict if field == 'tokens' else str)
                if not valid:
                    assert checked['triage_weekly']['coverage']['receipts']['invalid_shape_records'] == 1
                    assert not checked['sized_triage']['available']
        from copy import deepcopy
        original = receipt(START, 'session1', 'nonce1', {'input_side': 100, 'total': 110})
        alternate = deepcopy(original)
        alternate['runs'][0]['tokens'] = [1]
        receipt_file.write_text(''.join(json.dumps(r) + '\n' for r in (original, alternate)))
        grouped = json.loads(subprocess.run(argv, env=env, text=True, capture_output=True, check=True).stdout)
        assert grouped['triage_weekly']['coverage']['receipts']['invalid_shape_fields']['run.tokens'] == 1
        assert grouped['triage_weekly']['runs'] == 3
        malformed = receipt(START, 'broken', 'broken', {'input_side': 'nonsense', 'total': float('nan')})
        receipt_file.write_text(json.dumps(malformed) + '\n')
        bad = json.loads(subprocess.run(argv, env=env, text=True, capture_output=True, check=True).stdout)
        assert bad['sized_triage']['available'] is False
        assert bad['triage_weekly']['coverage']['receipts']['invalid_usage_records'] == 1
        db = tmp_path / 'profiles' / 'pm' / 'state.db'
        db.write_bytes(b'not a sqlite database')
        markdown = subprocess.run(argv[:-1], env=env, text=True, capture_output=True, check=True).stdout
        assert 'Session databases unavailable:' in markdown and 'DatabaseError' in markdown
        assert 'invalid usage records 1' in markdown
    finally:
        server.shutdown()
        thread.join()
        server.server_close()
