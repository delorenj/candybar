"""Wave 8 committed contract and retained read-only receipt regressions.

These tests certify the receipt joins, not today's live state or external
notification delivery. Live owner changes must never be undone to make them pass.
"""
from __future__ import annotations

import copy
import json
import tomllib
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
import yaml

from candybar.dispatcher.firetimes import fire_times

ROOT = Path(__file__).resolve().parents[1]
NY = 'America/New_York'
WAVE = {
    'ipm-metrics': ('*/5 * * * *', NY, 'ipm-metrics.service'),
    'ipm-internal-dashboard': ('1-59/5 * * * *', NY, 'ipm-internal-dashboard.service'),
    'james-brennan-billing-ledger': ('17 6 * * *', NY, 'james-brennan-billing-ledger.service'),
    'sync-jim-dropbox': ('*/10 * * * *', 'UTC', 'sync-jim-dropbox.service'),
    'activity-report-james-brennan': ('30 3 * * *', NY, 'activity-report@james-brennan.service'),
    'james-brennan-nightly-suite': ('11 3 * * *', NY, 'james-brennan-nightly-suite.service'),
    'james-brennan-daily-update': ('0 3 * * *', NY, 'james-brennan-daily-update.service'),
    'james-brennan-nightly-fix': ('23 4 * * *', NY, 'james-brennan-nightly-fix.service'),
}
RECEIPT = ROOT / 'deploy/migration/evidence/wave-8-2026-11-29.json'


def entries():
    jobs = yaml.safe_load((ROOT / 'deploy/migration/ledger.yaml').read_text())['jobs']
    return {j['candybar']['name']: j for j in jobs if j['wave'] == '7.14'}


def test_exact_membership_manifests_and_history():
    jobs = entries()
    assert jobs.keys() == WAVE.keys()
    for name, (cron, tz, unit) in WAVE.items():
        job = jobs[name]
        manifest = tomllib.loads((ROOT / f'deploy/migration/manifests/{name}/candybar.toml').read_text())['candybar']
        assert manifest == job['candybar']
        assert (manifest['schedule'], manifest['timezone'], manifest['runner']) == (cron, tz, {'kind': 'systemd', 'unit': unit})
        assert job['disable_pending'] is False
        verify = [h for h in job['history'] if h['action'] == 'verify' and h['outcome'] == 'ok']
        assert any(job['verification']['invocation_id'] in h['detail'] and '(scheduled)' in h['detail'] for h in verify)
        assert any(h['action'] == 'cutover' and h['outcome'] == 'ok' for h in job['history'])
        assert any('Persistent=true' in d for d in job['deviations'])
    billing = jobs['james-brennan-billing-ledger']
    assert billing['status'] == 'decommissioned'
    assert any(h['action'] == 'decommission' and 'Milkshake Story 10.4' in h['detail'] for h in billing['history'])
    dashboard = jobs['ipm-internal-dashboard']
    assert any(h['action'] == 'disable' and 'both schedulers' in h['detail'] for h in dashboard['history'])
    assert jobs['activity-report-james-brennan']['rollback'] == ['systemctl --user enable --now activity-report@james-brennan.timer']


@pytest.mark.parametrize('day', ['2026-10-31', '2026-11-01', '2027-03-14'])
def test_ordering_and_dst_use_shared_scheduler(day):
    start = datetime.fromisoformat(day).replace(tzinfo=UTC)
    end = start + timedelta(days=1)
    times = {name: list(fire_times(cron, ZoneInfo(tz), start, end)) for name, (cron, tz, _) in WAVE.items()}
    assert len(times['ipm-metrics']) == len(times['ipm-internal-dashboard']) == 288
    assert all(b - a == timedelta(minutes=1) for a, b in zip(times['ipm-metrics'], times['ipm-internal-dashboard']))
    suite, fix = times['james-brennan-nightly-suite'], times['james-brennan-nightly-fix']
    assert len(suite) == len(fix) == 1
    assert fix[0] - suite[0] == timedelta(minutes=72)
    assert (suite[0].astimezone(ZoneInfo(NY)).hour, suite[0].astimezone(ZoneInfo(NY)).minute) == (3, 11)
    assert (fix[0].astimezone(ZoneInfo(NY)).hour, fix[0].astimezone(ZoneInfo(NY)).minute) == (4, 23)


def validate_firsts(receipt):
    jobs = entries()
    assert {j['name'] for j in receipt['jobs']} == set(jobs)
    for row in receipt['jobs']:
        ledger = jobs[row['name']]
        first = row['first']
        assert first['id'] == ledger['verification']['invocation_id']
        assert first['candybarId'] == ledger['candybar_id']
        assert first['result'] == ledger['verification']['result']
        assert first['finishedAt'].replace('+00:00', 'Z') == ledger['verification']['at']
        assert first['trigger'] == 'scheduled'
        tick = datetime.fromtimestamp(int(first['tickId'].split(':')[1]) * 60, UTC)
        cron, zone, _ = WAVE[row['name']]
        assert list(fire_times(cron, ZoneInfo(zone), tick, tick + timedelta(minutes=1))) == [tick]
        assert datetime.fromisoformat(first['startedAt']) >= datetime.fromisoformat(ledger['cutover_at'])
        assert row['definition']['schedule'] == cron and row['definition']['timezone'] == zone
        assert row['runner']['runner'] == ledger['candybar']['runner']
        native = row['native']
        assert row['native_command_exit'] == 0
        assert native['ActiveState'] == 'inactive' and not native['NextElapseUSecRealtime']
        assert native['UnitFileState'] == 'disabled' or native['LoadState'] == 'not-found'


def validate_effects(receipt):
    rows = {j['name']: j for j in receipt['jobs']}
    activity = rows['activity-report-james-brennan']['effect_excerpt']
    for audience in ('internal', 'external'):
        assert f'===== {audience} done =====' in activity
        assert f'composing {audience}' in activity
    assert activity.count('dry run: skipping verify, portal, retain and the durable copy') == 2
    assert activity.count('dry_run=true') == 2
    assert 'wrote /home/delorenj/.local/state/ipm-internal-dashboard/site/snapshot.json' in rows['ipm-internal-dashboard']['effect_excerpt']
    suite = rows['james-brennan-nightly-suite']['effect_excerpt']
    fix = rows['james-brennan-nightly-fix']['effect_excerpt']
    assert 'run registered: 46241384114' in suite and 'GREEN (run 46241384114' in fix
    daily = rows['james-brennan-daily-update']['effect_excerpt']
    assert 'verified internal update for 2026-11-28' in daily
    assert 'verified client update for 2026-11-28' in daily
    # Same numeric exit does not establish cause parity.
    dropbox = rows['sync-jim-dropbox']
    assert dropbox['first']['exitCode'] == dropbox['latest_scheduled']['exitCode'] == 2
    assert "invalid choice:" in dropbox['first']['stderrTail']
    assert "can't open file" in dropbox['latest_scheduled']['stderrTail']
    assert dropbox['current_cause_matches_first'] is False


def test_retained_api_ledger_native_and_effect_joins():
    receipt = json.loads(RECEIPT.read_text())
    validate_firsts(receipt)
    validate_effects(receipt)
    rows = {j['name']: j for j in receipt['jobs']}
    observed = datetime.fromisoformat(receipt['observed_at'])
    start = observed.replace(second=0, microsecond=0) + timedelta(minutes=1)
    for name, row in rows.items():
        if row['definition']['enabled']:
            cron, zone, _ = WAVE[name]
            expected = next(fire_times(cron, ZoneInfo(zone), start, start + timedelta(days=2)))
            assert datetime.fromisoformat(row['next_fire']) == expected
            assert row['effect_journal_exit'] == 0
    for name in ('ipm-metrics', 'sync-jim-dropbox'):
        assert rows[name]['definition']['archived'] is True
        assert rows[name]['definition']['enabled'] is False
        assert rows[name]['next_fire'] is None
    assert rows['james-brennan-billing-ledger']['definition']['enabled'] is False
    historical = {r['name'] + '@' + r['fireTime']: r for r in receipt['historical_order']}
    for name, minute in [('ipm-metrics', '50'), ('ipm-internal-dashboard', '51')]:
        assert historical[f'{name}@2026-10-26T17:{minute}:00+00:00']['lastResult'] == 'success'
    archived = {e['data']['name']: e for e in receipt['archive_events']}
    for name in ('ipm-metrics', 'sync-jim-dropbox'):
        assert archived[name]['data']['changes'] == {'enabled': False, 'archived': True}
    manual = receipt['activity_manual'][0]
    assert manual['exitCode'] == 2 and manual['trigger'] == 'manual'
    assert 'dry run: skipping verify, portal, retain and the durable copy' in manual['stderrTail']
    proof = receipt['installer_proof']
    assert len(proof['results']) == 7
    assert all(r['exit'] == 0 for r in proof['results'])
    assert proof['billing_current_installer_absent'] is True
    assert len(proof['negative_controls']) == 9
    assert all(r['rejected'] and r['exit'] == 97 for r in proof['negative_controls'])
    for cutover in receipt['cutover_events']:
        created = [e for e in cutover['events'] if e['type'].endswith('.created')]
        enabled = [e for e in cutover['events'] if e['data'].get('changes', {}).get('enabled') is True]
        assert len(created) == len(enabled) == 1
        assert created[0]['data']['enabled'] is False
        assert created[0]['time'] < enabled[0]['time']
    for unit in receipt['installed_source']:
        if 'identical' in unit:
            assert unit['identical'] is True
            assert unit['source_sha256'] == unit['installed_sha256']


def test_missing_effects_and_wrong_first_identity_cannot_pass():
    receipt = json.loads(RECEIPT.read_text())
    altered = copy.deepcopy(receipt)
    altered['jobs'][0]['first']['id'] = 'wrong'
    with pytest.raises(AssertionError):
        validate_firsts(altered)
    for name in ('activity-report-james-brennan', 'ipm-internal-dashboard', 'james-brennan-nightly-suite',
                 'james-brennan-nightly-fix', 'james-brennan-daily-update'):
        altered = copy.deepcopy(receipt)
        next(j for j in altered['jobs'] if j['name'] == name)['effect_excerpt'] = ''
        with pytest.raises(AssertionError):
            validate_effects(altered)
    altered = copy.deepcopy(receipt)
    next(j for j in altered['jobs'] if j['name'] == 'sync-jim-dropbox')['latest_scheduled']['stderrTail'] = 'unrelated exit 2'
    with pytest.raises(AssertionError):
        validate_effects(altered)
