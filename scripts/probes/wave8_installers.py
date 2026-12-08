"""Run copied Wave 8 installers in a networkless, private filesystem namespace.

Owner blobs come from git, never the shared working tree. Only installer flow
and local unit installation are real; cloud, manager, secret and payload calls
are recording fakes. This is NOT a live re-install or external-effect proof.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import shutil
import subprocess
import tarfile
from pathlib import Path

CONTROL = r'''#!/usr/bin/python3
import json
import os
import sys
from pathlib import Path
name = Path(sys.argv[0]).name
args = sys.argv[1:]
with open('/probe/calls.jsonl', 'a') as f:
    f.write(json.dumps([name, *args]) + '\n')
if name == 'systemctl':
    if args and args[0] == '--user':
        args = args[1:]
    if args and args[0] == 'is-enabled':
        sys.exit(1)
    if args and args[0] in ('daemon-reload', 'list-timers'):
        sys.exit(0)
    sys.exit(97)
if name == 'loginctl':
    print('Linger=yes')
elif name == 'op':
    if args[:1] != ['read']:
        sys.exit(97)
elif name == 'curl':
    print('302 https://private.cloudflareaccess.com/login')
elif name == 'docker':
    if args[:1] == ['inspect']:
        print('healthy')
    elif args[:1] == ['run']:
        print('200')
    elif args[:1] != ['compose']:
        sys.exit(97)
elif name == 'python3':
    if args and args[0].endswith('/access.py'):
        sys.exit(0)
    os.execv('/usr/bin/python3', ['/usr/bin/python3', *args])
elif name == 'payload':
    pass
else:
    sys.exit(97)
'''

MUTATIONS = ('enable', 'start', 'restart', 'try-restart', 'reload-or-restart',
             'preset', 'add-wants', 'add-requires', 'link', 'reload-or-try-restart',
             'reenable', 'preset-all', 'isolate')
MANAGERS = ('systemctl', 'loginctl', 'systemd-run', 'busctl')
CONTROL_STYLES = (('systemctl', False), ('systemctl', True),
                  ('/usr/bin/systemctl', True), ('/bin/systemctl', True))


def assert_manager_calls(recorded: list[list[str]], units: list[str]) -> None:
    """Fail closed on manager argv, including a denied command swallowed by shell."""
    assert recorded and all(c and all(isinstance(a, str) for a in c) for c in recorded)
    timers = {u for u in units if u.endswith('.timer')}
    if 'activity-report@.timer' in timers:
        timers = {'activity-report@james-brennan.timer'}
    manager = []
    for call in recorded:
        name, *args = call
        if Path(name).name == 'loginctl':
            assert args == ['show-user', 'private', '--property=Linger'], call
        elif Path(name).name in MANAGERS:
            assert Path(name).name == 'systemctl', call
            assert args[:1] == ['--user'], call
            args = args[1:]
            allowed = args == ['daemon-reload']
            allowed |= any(args == ['is-enabled', '--quiet', t] for t in timers)
            allowed |= any(args == ['list-timers', t, '--no-pager', *extra]
                           for t in timers for extra in ([], ['--all']))
            assert allowed, call
            manager.append(args)
        else:
            assert name in ('op', 'curl', 'docker', 'python3', 'payload'), call
    assert manager and manager[0] == ['daemon-reload'], recorded


def blob(repo: Path, revision: str, path: str) -> bytes:
    return subprocess.run(['git', '-C', str(repo), 'show', f'{revision}:{path}'],
                          capture_output=True, check=True, timeout=30).stdout


def copy_blob(repo: Path, revision: str, path: str, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(blob(repo, revision, path))


def sandbox(root: Path, argv: list[str], *, cwd: str = '/probe') -> subprocess.CompletedProcess:
    # Mount recorders over installed manager binaries too: a PATH-only fake
    # misses absolute calls whose failure the copied installer can swallow.
    # /bin aliases /usr/bin here; resolve host aliases only to mount targets.
    overlays = []
    for name in MANAGERS:
        targets = {Path('/usr/bin') / name}
        targets.update(p.resolve() for base in ('/usr/bin', '/usr/sbin', '/bin', '/sbin')
                       if (p := Path(base) / name).exists())
        for target in sorted(targets):
            overlays += ['--ro-bind', str(root / 'bin' / name), str(target)]
    command = ['bwrap', '--unshare-all', '--die-with-parent', '--new-session',
               '--ro-bind', '/usr', '/usr', '--symlink', 'usr/bin', '/bin',
               '--symlink', 'usr/sbin', '/sbin',
               '--symlink', 'usr/lib', '/lib', '--symlink', 'usr/lib64', '/lib64',
               *overlays,
               '--proc', '/proc', '--dev', '/dev', '--tmpfs', '/run',
               '--bind', str(root), '/probe', '--chdir', cwd, '--clearenv',
               '--setenv', 'HOME', '/probe/home', '--setenv', 'USER', 'private',
               '--setenv', 'XDG_CONFIG_HOME', '/probe/home/.config',
               '--setenv', 'PYTHONDONTWRITEBYTECODE', '1',
               '--setenv', 'PATH', '/probe/bin:/usr/bin:/bin', '--', *argv]
    return subprocess.run(command, capture_output=True, text=True, check=False, timeout=45)


def prepare(root: Path) -> None:
    (root / 'bin').mkdir(parents=True)
    (root / 'home/.local/bin').mkdir(parents=True)
    for name in (*MANAGERS, 'op', 'curl', 'docker', 'python3', 'payload'):
        path = root / 'bin' / name
        path.write_text(CONTROL)
        path.chmod(0o755)


def calls(root: Path) -> list[list[str]]:
    path = root / 'calls.jsonl'
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def assert_safe(root: Path, result: subprocess.CompletedProcess, units: list[str]) -> None:
    recorded = calls(root)
    assert result.returncode == 0, (result.returncode, result.stdout, result.stderr, recorded)
    assert_manager_calls(recorded, units)
    for unit in units:
        assert (root / 'home/.config/systemd/user' / unit).is_file(), unit


def installer(root: Path, repo: Path, revision: str, script: str,
              files: list[str], units: list[str], *, dashboard: bool = False,
              mutation: str | None = None, manager: str = 'systemctl', swallowed: bool = False) -> dict:
    prepare(root)
    dest = root / 'home/code/james-brennan' if 'james-brennan' in str(repo) else root / 'repo'
    for file in [script, *files]:
        copy_blob(repo, revision, file, dest / file)
    if dashboard:
        payload = dest / 'scripts/internal-dashboard-run.sh'
        payload.parent.mkdir(exist_ok=True)
        payload.write_text('#!/bin/sh\nexec /probe/bin/payload "$@"\n')
        payload.chmod(0o755)
    if mutation:
        with (dest / script).open('a') as handle:
            handle.write(f'\n{manager} --user {mutation} --now {units[-1]}'
                         + (' || true' if swallowed else '') + '\n')
    argv = ['/bin/bash', '/probe/' + str((dest / script).relative_to(root))]
    result = sandbox(root, argv)
    if mutation:
        # A denied mutation can be swallowed by an installer: both command
        # status and the complete recorder must be accepted by the same gate.
        assert any(c[0] == 'systemctl' and mutation in c for c in calls(root)), calls(root)
        try:
            assert_safe(root, result, units)
        except AssertionError:
            return {'mutation': mutation, 'manager': manager, 'swallowed': swallowed,
                    'rejected': True, 'exit': result.returncode,
                    'calls': [c for c in calls(root) if c[0] in MANAGERS], 'units': units}
        raise AssertionError(f'anti-resurrection gate accepted {mutation}')
    assert_safe(root, result, units)
    return {'script': script, 'revision': revision, 'exit': result.returncode,
            'units': units, 'calls': calls(root), 'stdout': result.stdout}


def activity(root: Path, skills: Path, revision: str, james: Path, james_revision: str) -> dict:
    prepare(root)
    # Archive only the versioned skill into scratch. Execute its real CLI and
    # configuration loader, with the real James schedule block but no live paths.
    archive = subprocess.run(['git', '-C', str(skills), 'archive', revision, 'activity-report'],
                             capture_output=True, check=True, timeout=30).stdout
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        tar.extractall(root / 'skill', filter='data')
    project = root / 'project'
    project.mkdir()
    config = json.loads(blob(james, james_revision, '.project.json'))['activity_report']
    assert config['schedule'] == {'at': '03:30', 'scheduler': 'candybar'}
    (project / '.project.json').write_text(json.dumps({'project_id': 'james-brennan', 'activity_report': config}))
    (root / 'home/.local/bin/activity-report').write_text('#!/bin/sh\nexit 97\n')
    dry = root / 'home/.config/systemd/user/activity-report@james-brennan.service.d/dry.conf'
    dry.parent.mkdir(parents=True)
    dry.write_text('[Service]\nEnvironment=ACTIVITY_REPORT_DRY=1\n')
    cli = '/probe/skill/activity-report/scripts/activity-report'
    result = sandbox(root, ['/usr/bin/python3', cli, 'install-timer', '--project', 'james-brennan', '--json'], cwd='/probe/project')
    assert_safe(root, result, ['activity-report@.service', 'activity-report@.timer'])
    assert dry.read_text() == '[Service]\nEnvironment=ACTIVITY_REPORT_DRY=1\n'
    dropin = root / 'home/.config/systemd/user/activity-report@james-brennan.timer.d/schedule.conf'
    assert dropin.read_text() == '[Timer]\nOnCalendar=\nOnCalendar=*-*-* 03:30:00 America/New_York\n'
    return {'script': 'activity-report install-timer', 'revision': revision, 'exit': result.returncode,
            'units': ['activity-report@.service', 'activity-report@.timer'],
            'calls': calls(root), 'stdout': result.stdout, 'dry_preserved': True,
            'schedule_conf': dropin.read_text(), 'dry_conf': dry.read_text()}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ('james', 'docker', 'zsh', 'skills', 'out'):
        parser.add_argument('--' + flag, type=Path, required=True)
    for owner in ('james', 'docker', 'zsh', 'skills'):
        parser.add_argument('--' + owner + '-revision', default='HEAD')
    args = parser.parse_args()
    if not shutil.which('bwrap'):
        raise SystemExit('bwrap required; do not fall back to live execution')
    scratch = Path(os.environ['TMPDIR']).resolve()
    if not args.out.resolve().is_relative_to(scratch):
        raise SystemExit('output must stay under profile TMPDIR')
    if args.out.exists():
        raise SystemExit('refusing an existing output tree')
    args.out.mkdir(parents=True, exist_ok=False)
    revisions = {name: subprocess.run(['git', '-C', str(getattr(args, name)), 'rev-parse',
                                     getattr(args, name + '_revision') + '^{commit}'],
                                    capture_output=True, text=True, check=True, timeout=20).stdout.strip()
                 for name in ('james', 'docker', 'zsh', 'skills')}
    cases = [
        ('daily', args.james, revisions['james'], 'scripts/install-daily-update-timer.sh',
         ['systemd/james-brennan-daily-update.' + suffix for suffix in ('service', 'timer')],
         ['james-brennan-daily-update.service', 'james-brennan-daily-update.timer'], False),
        ('nightly', args.james, revisions['james'], 'scripts/install-nightly-fix-timer.sh',
         ['scripts/nightly-launch.sh', *['systemd/james-brennan-nightly-' + job + '.' + suffix
                                        for job in ('suite', 'fix') for suffix in ('service', 'timer')]],
         ['james-brennan-nightly-' + job + '.' + suffix for job in ('suite', 'fix') for suffix in ('service', 'timer')], False),
        ('dashboard', args.james, revisions['james'], 'devops/internal-dashboard/install.sh',
         ['devops/internal-dashboard/systemd/ipm-internal-dashboard.' + suffix for suffix in ('service', 'timer')],
         ['ipm-internal-dashboard.service', 'ipm-internal-dashboard.timer'], True),
        ('billing-historical', args.james, 'e4bfb2d21ace40506cd65188e798cea93a5c84c2', 'scripts/install-billing-ledger-timer.sh',
         ['scripts/billing-ledger-refresh.sh', *['systemd/james-brennan-billing-ledger.' + suffix for suffix in ('service', 'timer')]],
         ['james-brennan-billing-ledger.service', 'james-brennan-billing-ledger.timer'], False),
        ('ipm', args.docker, revisions['docker'], 'scripts/install-ipm-metrics.sh',
         ['ipm-observability/' + file for file in ('ipm_metrics.py', 'ipm-observability-requirements.txt', 'ipm-observability.env.op')]
         + ['systemd/user/ipm-metrics.' + suffix for suffix in ('service', 'timer')],
         ['ipm-metrics.service', 'ipm-metrics.timer'], False),
        ('dropbox', args.zsh, revisions['zsh'], 'systemd/install-sync-jim-dropbox.sh',
         ['systemd/sync-jim-dropbox.' + suffix for suffix in ('service', 'timer')],
         ['sync-jim-dropbox.service', 'sync-jim-dropbox.timer'], False),
    ]
    results = []
    for name, repo, revision, script, files, units, dashboard in cases:
        results.append(installer(args.out / name, repo, revision, script, files, units, dashboard=dashboard))
    results.append(activity(args.out / 'activity', args.skills, revisions['skills'], args.james, revisions['james']))
    # No current billing installer remains: deliberate deletion is stronger than
    # reinstall testing a source which must never be restored on this host.
    deleted = subprocess.run(['git', '-C', str(args.james), 'cat-file', '-e',
                             revisions['james'] + ':scripts/install-billing-ledger-timer.sh'],
                            capture_output=True, check=False, timeout=20)
    assert deleted.returncode != 0
    controls = []
    for mutation in MUTATIONS:
        for index, (manager, swallowed) in enumerate(CONTROL_STYLES):
            name, repo, revision, script, files, units, dashboard = cases[2]
            controls.append(installer(args.out / f'control-{mutation}-{index}', repo, revision, script, files, units,
                                      dashboard=dashboard, mutation=mutation, manager=manager, swallowed=swallowed))
    receipt = {'kind': 'isolated-installer-flow-not-live-effects', 'revisions': revisions,
               'billing_current_installer_absent': True, 'results': results, 'negative_controls': controls}
    (args.out / 'receipt.json').write_text(json.dumps(receipt, indent=2))
    print(json.dumps(receipt, indent=2))


if __name__ == '__main__':
    main()
