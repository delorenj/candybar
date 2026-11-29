"""Wave 8 committed contract and retained read-only receipt regressions.

These tests certify the receipt joins, not today's live state or external
notification delivery. Live owner changes must never be undone to make them pass.
"""
from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import re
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
BILLING = 'james-brennan-billing-ledger'
ARCHIVED = {'ipm-metrics', 'sync-jim-dropbox'}
OPERATING = set(WAVE) - ARCHIVED - {BILLING}
LATEST_IDS = dict(zip(WAVE, (
    '204a5ac7-638c-5c08-9443-4a9144498c4c', '74c5e62d-7b81-5a8a-9d94-1bb14c47ea4e',
    'ce263a9d-614e-5fb8-b33d-7895dc72f9dc', '79904557-c0a8-587b-9bce-46ff7110baea',
    'c09b67dd-3d6e-5602-ab20-fcebc220ae7c', 'ae9f8272-23dc-50d2-808c-6c21b7081f0b',
    '1006935f-4f2d-5662-b419-3266ffc9f794', '83388c5f-dc5d-5d4d-8bdf-2399ee198dce',
)))
CUTOVER_IDS = dict(zip(WAVE, (
    ('55436073-59e5-4b88-a9ab-35693fc0981d', '858b7d6b-7dbf-49f5-b19a-df7d2c63175f'),
    ('8669fb30-a7f6-4be2-b1bb-a5a4ea0f5620', 'a20752cd-f9c1-4245-bfc8-200e3f400d4e'),
    ('d5630f90-b6ce-4aa7-8ec3-169b38565505', '62976238-4134-4956-87d4-eb7583ed49f4'),
    ('de4057c7-472f-42bd-96f1-52bab70ed683', '332f565e-774d-48e5-bd8b-3af5b7b8eedf'),
    ('940422a9-bf82-432b-8ccb-fdd3d5cfee24', 'eb2256bf-3c01-4ee3-b03f-ce99ee0dd072'),
    ('4e410f87-1b85-4380-8cd1-911392bb843c', '9127f02f-7b6d-45ba-8292-d81cbf9ea137'),
    ('b80d1b6f-0a42-4ebe-9b3f-53394bfe1472', '5cef0b19-a886-4edc-8d10-c776492fa189'),
    ('8f40de0d-1335-475b-90ca-b292e235233f', 'a79caa91-a4ea-4de9-835e-6cd6fe473853'),
)))
JAMES_REV = '8406417f2626afbb334a254798ca31ab9bd680b4'
DOCKER_REV = '51de44dc32f17c7ede9e0ef8b5f09f2af2ef1013'
ZSH_REV = '5b14f145211601984e0d64278c5083d9d6bf40d4'
SKILLS_REV = '0dcddda88004f4aa20964688442612ea22614797'
BILLING_REV = 'e4bfb2d21ace40506cd65188e798cea93a5c84c2'
SYSTEMD_HOME = '/home/delorenj/.config/systemd/user/'
DROPINS = {
    'schedule': ('activity-report@james-brennan.timer.d/schedule.conf',
                 '[Timer]\nOnCalendar=\nOnCalendar=*-*-* 03:30:00 America/New_York\n'),
    'dry': ('activity-report@james-brennan.service.d/dry.conf', '[Service]\nEnvironment=ACTIVITY_REPORT_DRY=1\n'),
}
# Independently captured installed/source identities, not equality of two mutable fields.
SOURCES = {
    'ipm-metrics': ('systemd/user/ipm-metrics.service', DOCKER_REV, 'ipm-metrics.service',
                    '4fb0e955c7116ee5ea65b827b7b086cc37e2a77582c43c3f10b7021ff06e7e08'),
    'ipm-internal-dashboard': ('devops/internal-dashboard/systemd/ipm-internal-dashboard.service', JAMES_REV,
                               'ipm-internal-dashboard.service', '4d5e1a3e70dd67fb4d973ed0a62e6802498e7159aa0572b1c1c12cd9f7579c72'),
    'sync-jim-dropbox': ('systemd/sync-jim-dropbox.service', ZSH_REV, 'sync-jim-dropbox.service',
                         '9fd6bd0a307e6a1e4021cb041dfa2781f58d737d4605b86eb6a86b6f496caaf1'),
    'activity-report': ('activity-report/assets/systemd/activity-report@.service', SKILLS_REV, 'activity-report@.service',
                        '4a3bf1a3db94f6deb51248e64c738dc5e5a4288581727b6ebccbfa17f5096c8c'),
    'james-brennan-daily-update': ('systemd/james-brennan-daily-update.service', JAMES_REV,
                                  'james-brennan-daily-update.service', '23cee571348420f2fc55fdd37c3befff408117a43628fdee2d3c13439dfb5e53'),
    'james-brennan-nightly-suite': ('systemd/james-brennan-nightly-suite.service', JAMES_REV,
                                   'james-brennan-nightly-suite.service', 'e3c7322ca8e1cb47c761e940358d8629e402cb84a4b41232d5776eed3b1f6145'),
    'james-brennan-nightly-fix': ('systemd/james-brennan-nightly-fix.service', JAMES_REV,
                                 'james-brennan-nightly-fix.service', '10b1c12d8f6016ef2880305dc6e8e6c699f47dc18260b2a71072ce261e56e62b'),
}
INSTALLERS = {
    'scripts/install-daily-update-timer.sh': (JAMES_REV, ['james-brennan-daily-update']),
    'scripts/install-nightly-fix-timer.sh': (JAMES_REV, ['james-brennan-nightly-suite', 'james-brennan-nightly-fix']),
    'devops/internal-dashboard/install.sh': (JAMES_REV, ['ipm-internal-dashboard']),
    'scripts/install-billing-ledger-timer.sh': (BILLING_REV, [BILLING]),
    'scripts/install-ipm-metrics.sh': (DOCKER_REV, ['ipm-metrics']),
    'systemd/install-sync-jim-dropbox.sh': (ZSH_REV, ['sync-jim-dropbox']),
    'activity-report install-timer': (SKILLS_REV, ['activity-report@']),
}
PROBE_SPEC = importlib.util.spec_from_file_location('wave8_installers', ROOT / 'scripts/probes/wave8_installers.py')
assert PROBE_SPEC is not None and PROBE_SPEC.loader is not None
PROBE = importlib.util.module_from_spec(PROBE_SPEC)
PROBE_SPEC.loader.exec_module(PROBE)


def exact_rows(rows, expected, key='name'):
    assert isinstance(rows, list) and len(rows) == len(expected), (key, expected)
    indexed = {r[key]: r for r in rows}
    assert indexed.keys() == set(expected), (key, indexed.keys(), expected)
    return indexed


def instant(value):
    result = datetime.fromisoformat(value)
    assert result.tzinfo is not None
    return result


def scheduled(row, name, ledger, observed):
    assert row['candybarId'] == ledger['candybar_id']
    assert row['trigger'] == 'scheduled'
    assert re.fullmatch(r'tick:[0-9]+', row['tickId'])
    tick = datetime.fromtimestamp(int(row['tickId'].split(':')[1]) * 60, UTC)
    cron, zone, _ = WAVE[name]
    assert list(fire_times(cron, ZoneInfo(zone), tick, tick + timedelta(minutes=1))) == [tick]
    assert row['idempotencyKey'] == f"candybar:{ledger['candybar_id']}:tick:{row['tickId']}"
    assert instant(ledger['cutover_at']) <= tick <= instant(row['startedAt']) < tick + timedelta(minutes=1)
    assert instant(row['startedAt']) <= instant(row['finishedAt']) <= observed
    assert row['result'] in ('success', 'fail')
    assert row['exitCode'] == (2 if name == 'sync-jim-dropbox' else 1 if name == 'ipm-metrics' and row['result'] == 'fail' else 0)
    assert (row['result'] == 'success') == (row['exitCode'] == 0)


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
    rows = exact_rows(receipt['jobs'], WAVE)
    observed = instant(receipt['observed_at'])
    for name, row in rows.items():
        ledger = jobs[name]
        first = row['first']
        scheduled(first, name, ledger, observed)
        assert first['id'] == ledger['verification']['invocation_id']
        assert first['result'] == ledger['verification']['result']
        assert first['finishedAt'].replace('+00:00', 'Z') == ledger['verification']['at']
        cron, zone, _ = WAVE[name]
        definition = row['definition']
        assert definition == {'id': ledger['candybar_id'], 'name': name, 'schedule': cron,
                              'timezone': zone, 'enabled': name in OPERATING, 'archived': name in ARCHIVED}
        assert row['runner'] == {'runner': ledger['candybar']['runner'], 'entrypoint': None}
        latest = row['latest_scheduled']
        scheduled(latest, name, ledger, observed)
        assert latest['id'] == LATEST_IDS[name]
        assert instant(latest['startedAt']) >= instant(first['finishedAt'])
        assert latest['result'] == ('fail' if name in ARCHIVED else 'success')
        assert row.get('effect_window') == {'from': latest['startedAt'], 'to': latest['finishedAt']}
        assert row['effect_journal_exit'] == 0
        if name in OPERATING:
            assert row['effect_excerpt'].strip()
            start = observed.replace(second=0, microsecond=0) + timedelta(minutes=1)
            expected = next(fire_times(cron, ZoneInfo(zone), start, start + timedelta(days=2)))
            assert instant(row['next_fire']) == expected
            boundary = observed.replace(second=0, microsecond=0)
            latest_tick = list(fire_times(cron, ZoneInfo(zone), boundary - timedelta(days=2), boundary))[-1]
            assert latest['tickId'] == f'tick:{int(latest_tick.timestamp()) // 60}'
        else:
            assert row['next_fire'] is None
        native = row['native']
        assert row['native_command_exit'] == 0
        assert native['ActiveState'] == 'inactive' and native['SubState'] == 'dead'
        assert not native['NextElapseUSecRealtime']
        if name == BILLING:
            assert native['LoadState'] == 'not-found'
        else:
            assert native['LoadState'] == 'loaded' and native['UnitFileState'] == 'disabled'
            fragment = 'activity-report@.timer' if name == 'activity-report-james-brennan' else ledger['native']['unit']
            assert native['FragmentPath'] == SYSTEMD_HOME + fragment


def validate_effects(receipt):
    validate_firsts(receipt)
    rows = exact_rows(receipt['jobs'], WAVE)
    activity = rows['activity-report-james-brennan']['effect_excerpt']
    window = rows['activity-report-james-brennan']['effect_window']
    stamped = re.findall(r'(?m)^([0-9T:Z-]{20})  ', activity)
    assert stamped
    assert all(instant(window['from']) <= instant(t) <= instant(window['to']) for t in stamped)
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


def validate_cutovers(receipt):
    jobs = entries()
    cutovers = exact_rows(receipt['cutover_events'], WAVE)
    for name, cutover in cutovers.items():
        created_id, enabled_id = CUTOVER_IDS[name]
        events = exact_rows(cutover['events'], (created_id, enabled_id), key='id')
        created, enabled = events[created_id], events[enabled_id]
        for event in events.values():
            assert event['data']['name'] == name
            assert event['data']['candybar_id'] == jobs[name]['candybar_id']
        assert created['type'] == 'bloodbank.cron.candybar.created'
        assert enabled['type'] == 'bloodbank.cron.candybar.updated'
        assert created['data']['enabled'] is False
        assert (created['data']['schedule'], created['data']['timezone']) == WAVE[name][:2]
        assert enabled['data']['changes'] == {'enabled': True}
        assert instant(created['time']) < instant(enabled['time']) <= instant(jobs[name]['cutover_at'])


def validate_sources(receipt):
    sources = exact_rows(receipt['installed_source'], set(SOURCES) | set(DROPINS))
    for name, (path, revision, installed, digest) in SOURCES.items():
        source = sources[name]
        assert source['source'] == path and source['revision'] == revision
        assert source['installed'] == SYSTEMD_HOME + installed
        assert source['identical'] is True
        assert source['source_sha256'] == source['installed_sha256'] == digest
    for name, (path, text) in DROPINS.items():
        assert sources[name]['path'] == SYSTEMD_HOME + path
        assert sources[name]['text'] == text
        assert sources[name]['sha256'] == hashlib.sha256(text.encode()).hexdigest()


def validate_installers(receipt):
    proof = receipt['installer_proof']
    assert proof['kind'] == 'isolated-installer-flow-not-live-effects'
    assert proof['revisions'] == {'james': JAMES_REV, 'docker': DOCKER_REV, 'zsh': ZSH_REV, 'skills': SKILLS_REV}
    results = exact_rows(proof['results'], INSTALLERS, key='script')
    for script, (revision, names) in INSTALLERS.items():
        result = results[script]
        assert result['revision'] == revision and result['exit'] == 0
        units = [n + suffix for n in names for suffix in ('.service', '.timer')]
        assert result['units'] == units
        PROBE.assert_manager_calls(result['calls'], units)
    activity = results['activity-report install-timer']
    assert activity['dry_preserved'] is True
    assert activity['schedule_conf'] == DROPINS['schedule'][1]
    assert activity['dry_conf'] == DROPINS['dry'][1]
    assert proof['billing_current_installer_absent'] is True
    # This set is independent of the probe's enumeration: removing a control
    # from the producer must not redefine acceptance.
    verbs = {'enable', 'start', 'restart', 'try-restart', 'reload-or-restart', 'preset',
             'add-wants', 'add-requires', 'link', 'reload-or-try-restart', 'reenable', 'preset-all', 'isolate'}
    styles = {('systemctl', False), ('systemctl', True), ('/usr/bin/systemctl', True), ('/bin/systemctl', True)}
    expected = {(verb, manager, swallowed) for verb in verbs for manager, swallowed in styles}
    controls = proof['negative_controls']
    assert len(controls) == len(expected)
    assert {(c['mutation'], c['manager'], c['swallowed']) for c in controls} == expected
    for control in controls:
        assert control['rejected'] is True
        assert control['exit'] == (0 if control['swallowed'] else 97)
        assert control['units'] == ['ipm-internal-dashboard.service', 'ipm-internal-dashboard.timer']
        assert ['systemctl', '--user', control['mutation'], '--now', control['units'][-1]] in control['calls']
        # Re-run the same positive gate; flags or wrapper exit aren't proof.
        with pytest.raises(AssertionError):
            PROBE.assert_manager_calls(control['calls'], control['units'])


def validate_receipt(receipt):
    try:
        _validate_receipt(receipt)
    except (KeyError, TypeError, ValueError, IndexError) as exc:
        raise AssertionError(f'malformed receipt: {exc}') from exc


def _validate_receipt(receipt):
    validate_effects(receipt)  # Includes first/latest identity and window validation.
    validate_cutovers(receipt)
    validate_sources(receipt)
    validate_installers(receipt)
    jobs = entries()
    # Use a composite key without silently deduplicating missing/repeated rows.
    historical = exact_rows([{**r, '_key': r['name'] + '@' + r['fireTime']} for r in receipt['historical_order']], {
        f'{name}@2026-10-26T17:{minute}:00+00:00'
        for name, minutes in [('ipm-metrics', ('45', '50', '55')), ('ipm-internal-dashboard', ('46', '51', '56'))]
        for minute in minutes
    }, key='_key')
    for row in historical.values():
        assert row['candybarId'] == jobs[row['name']]['candybar_id']
        assert row['schedule'] == WAVE[row['name']][0]
    for name, minute in [('ipm-metrics', '50'), ('ipm-internal-dashboard', '51')]:
        assert historical[f'{name}@2026-10-26T17:{minute}:00+00:00']['lastResult'] == 'success'
    archives = exact_rows([{**e, 'name': e['data']['name']} for e in receipt['archive_events']], ARCHIVED)
    for name, event in archives.items():
        assert event['data']['candybar_id'] == jobs[name]['candybar_id']
        assert event['data']['changes'] == {'enabled': False, 'archived': True}
        assert event['type'] == 'bloodbank.cron.candybar.updated'
    assert len(receipt['activity_manual']) == 1
    manual = receipt['activity_manual'][0]
    assert manual['id'] == '448be33a-f525-4d3c-8690-4d51c1ca6676'
    assert manual['candybarId'] == jobs['activity-report-james-brennan']['candybar_id']
    assert manual['exitCode'] == 2 and manual['trigger'] == 'manual'
    assert 'dry run: skipping verify, portal, retain and the durable copy' in manual['stderrTail']


def test_retained_api_ledger_native_and_effect_joins():
    validate_receipt(json.loads(RECEIPT.read_text()))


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


@pytest.mark.parametrize('collection', ['jobs', 'cutover_events', 'installed_source'])
@pytest.mark.parametrize('change', ['empty', 'omit', 'duplicate', 'substitute'])
def test_exact_evidence_membership_is_required(collection, change):
    receipt = json.loads(RECEIPT.read_text())
    altered = copy.deepcopy(receipt)
    rows = altered[collection]
    if change == 'empty':
        rows.clear()
    elif change == 'omit':
        rows.pop()
    elif change == 'duplicate':
        rows.append(copy.deepcopy(rows[0]))
    else:
        rows[-1] = copy.deepcopy(rows[0])
    with pytest.raises(AssertionError):
        validate_receipt(altered)


@pytest.mark.parametrize('name', WAVE)
@pytest.mark.parametrize('field', ['effect_window', 'latest_scheduled', 'definition', 'runner'])
def test_each_job_evidence_omission_is_rejected(name, field):
    receipt = json.loads(RECEIPT.read_text())
    altered = copy.deepcopy(receipt)
    next(r for r in altered['jobs'] if r['name'] == name).pop(field)
    with pytest.raises(AssertionError):
        validate_receipt(altered)


@pytest.mark.parametrize('name', sorted(OPERATING))
@pytest.mark.parametrize('change', ['archived_row', 'id', 'candybarId', 'trigger', 'tickId', 'idempotencyKey',
                                   'result', 'exitCode', 'startedAt', 'finishedAt', 'window', 'definition_id', 'definition_name'])
def test_each_operating_latest_identity_and_window_is_required(name, change):
    receipt = json.loads(RECEIPT.read_text())
    altered = copy.deepcopy(receipt)
    row = next(r for r in altered['jobs'] if r['name'] == name)
    if change == 'archived_row':
        row['latest_scheduled'] = copy.deepcopy(altered['jobs'][0]['latest_scheduled'])
    elif change == 'window':
        row['effect_window'] = copy.deepcopy(altered['jobs'][0]['effect_window'])
    elif change.startswith('definition_'):
        row['definition'][change.removeprefix('definition_')] = 'foreign'
    else:
        row['latest_scheduled'][change] = {'trigger': 'manual', 'tickId': 'tick:1', 'result': 'fail', 'exitCode': 1,
                                         'startedAt': '2026-11-12T20:00:00Z', 'finishedAt': '2026-11-12T20:00:01Z'}.get(change, 'foreign')
    with pytest.raises(AssertionError):
        validate_receipt(altered)


@pytest.mark.parametrize('name', WAVE)
@pytest.mark.parametrize('change', ['omit_created', 'foreign_identity', 'foreign_event', 'wrong_order'])
def test_each_cutover_identity_is_required(name, change):
    receipt = json.loads(RECEIPT.read_text())
    altered = copy.deepcopy(receipt)
    events = next(r for r in altered['cutover_events'] if r['name'] == name)['events']
    if change == 'omit_created':
        events.pop()
    elif change == 'foreign_identity':
        events[0]['data']['candybar_id'] = 'foreign'
    elif change == 'foreign_event':
        events[0]['id'] = 'foreign'
    else:
        events[1]['time'] = '2026-11-29T10:00:00Z'
    with pytest.raises(AssertionError):
        validate_receipt(altered)


@pytest.mark.parametrize('name', sorted(set(SOURCES) | set(DROPINS)))
@pytest.mark.parametrize('change', ['omit', 'substitute', 'equal_fake_hashes'])
def test_each_installed_service_and_dropin_is_required(name, change):
    receipt = json.loads(RECEIPT.read_text())
    altered = copy.deepcopy(receipt)
    rows = altered['installed_source']
    source = next(r for r in rows if r['name'] == name)
    if change == 'omit':
        rows.remove(source)
    elif change == 'substitute':
        source['path' if name in DROPINS else 'installed'] = '/foreign/unit'
    elif name in DROPINS:
        source['text'] = 'wrong'
        source['sha256'] = hashlib.sha256(b'wrong').hexdigest()
    else:
        source['source_sha256'] = source['installed_sha256'] = '0' * 64
    with pytest.raises(AssertionError):
        validate_receipt(altered)


@pytest.mark.parametrize('script', INSTALLERS)
@pytest.mark.parametrize('change', ['omit', 'duplicate', 'no_calls', 'restart', 'wrong_unit'])
def test_each_installer_receipt_requires_safe_recorded_calls(script, change):
    receipt = json.loads(RECEIPT.read_text())
    altered = copy.deepcopy(receipt)
    results = altered['installer_proof']['results']
    row = next(r for r in results if r['script'] == script)
    if change == 'omit':
        results.remove(row)
    elif change == 'duplicate':
        results.append(copy.deepcopy(row))
    elif change == 'no_calls':
        row['calls'] = []
    elif change == 'restart':
        row['calls'].append(['systemctl', '--user', 'restart', 'ipm-internal-dashboard.timer'])
    else:
        row['units'] = ['foreign.timer']
    with pytest.raises(AssertionError):
        validate_receipt(altered)


@pytest.mark.parametrize('change', ['omit', 'duplicate', 'foreign_verb', 'no_calls', 'false_rejection'])
def test_each_installer_negative_control_is_required(change):
    receipt = json.loads(RECEIPT.read_text())
    altered = copy.deepcopy(receipt)
    controls = altered['installer_proof']['negative_controls']
    if change == 'omit':
        controls.pop()
    elif change == 'duplicate':
        controls[-1] = copy.deepcopy(controls[0])
    elif change == 'foreign_verb':
        controls[0]['mutation'] = 'foreign'
    elif change == 'no_calls':
        controls[0]['calls'] = []
    else:
        controls[0]['rejected'] = False
    with pytest.raises(AssertionError):
        validate_receipt(altered)


@pytest.mark.parametrize('manager', ['systemctl', '/usr/bin/systemctl', '/bin/systemctl'])
@pytest.mark.parametrize('verb', ['restart', 'reload-or-try-restart', 'preset-all'])
def test_swallowed_manager_calls_are_intercepted_and_rejected(tmp_path, manager, verb):
    PROBE.prepare(tmp_path)
    unit = 'ipm-internal-dashboard.timer'
    target = tmp_path / 'home/.config/systemd/user' / unit
    target.parent.mkdir(parents=True)
    target.write_text('[Timer]\n')
    result = PROBE.sandbox(tmp_path, ['/bin/sh', '-c',
                                     f'systemctl --user daemon-reload; {manager} --user {verb} {unit} || true'])
    assert result.returncode == 0, result.stderr
    assert ['systemctl', '--user', verb, unit] in PROBE.calls(tmp_path)
    with pytest.raises(AssertionError):
        PROBE.assert_safe(tmp_path, result, [unit])


@pytest.mark.parametrize('manager', ['systemctl', 'loginctl', 'systemd-run', 'busctl'])
@pytest.mark.parametrize('base', ['/usr/bin', '/bin'])
def test_all_absolute_manager_aliases_are_recorded(tmp_path, manager, base):
    PROBE.prepare(tmp_path)
    result = PROBE.sandbox(tmp_path, ['/bin/sh', '-c', f'{base}/{manager} --user restart example.timer || true'])
    assert result.returncode == 0, result.stderr
    assert PROBE.calls(tmp_path) == [[manager, '--user', 'restart', 'example.timer']]
    with pytest.raises(AssertionError):
        PROBE.assert_manager_calls(PROBE.calls(tmp_path), ['example.timer'])


def test_combined_reviewer_corruption_cannot_pass():
    receipt = json.loads(RECEIPT.read_text())
    altered = copy.deepcopy(receipt)
    for row in altered['jobs']:
        row.pop('effect_window')
        if row['name'] in OPERATING:
            row['latest_scheduled'] = copy.deepcopy(altered['jobs'][0]['latest_scheduled'])
    altered['cutover_events'] = []
    altered['installed_source'] = []
    for result in altered['installer_proof']['results']:
        result['calls'].append(['systemctl', '--user', 'restart', 'ipm-internal-dashboard.timer'])
    with pytest.raises(AssertionError):
        validate_receipt(altered)
