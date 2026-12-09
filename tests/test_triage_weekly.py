"""Weekly triage reconciles actual source shapes, identities and window boundaries."""
import json
import os
import sqlite3
import subprocess
import sys
import threading
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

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
    assert first['input_tokens'] == 150
    assert first['measured_runs'] == 2 and first['unknown_runs'] == 2
    assert first['mean_input_tokens'] == 75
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
        assert json.loads(one.stdout)['triage_weekly']['input_tokens'] == 150
    finally:
        server.shutdown()
        thread.join()
        server.server_close()
