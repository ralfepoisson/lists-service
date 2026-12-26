#!/usr/bin/env python3
"""Protected same-schema admission and activation for Lists sections and Todoist lifecycle.

The current database and relationship writes remain in place. The controller
replays migrations only against a disposable backup restore.
"""

import argparse
import fcntl
import hashlib
import json
import os
import pathlib
import re
import socket
from datetime import datetime, timezone
from urllib.parse import quote, urlsplit

import backup_restore
import host_candidate as host
from candidate_smoke import _expect, _request, browser_acceptance, load_token
from relationship_cutover import SITE, apply_ingress, passive_version, verify_container, wait_for
from release_contract import ACCOUNT, load_protected_env, parse_manifest, validate_manifest

BASE = 'https://lists.life-sqrd.com'
PROFILE = 'project-sections-read-only/v1'
TODOIST_PROFILE = 'todoist-lifecycle-passive/v1'
SAME_SCHEMA_RELEASES = (4, 5)
TABLES = 10


def require_schema(state, migrations):
    if state.get('ledger') != migrations or state.get('guards') is not True:
        raise ValueError('section successor requires the exact protected nine-migration schema')


def verify_predecessor(manifest, predecessor, served):
    validate_manifest(manifest)
    validate_manifest(predecessor)
    if (manifest['schemaVersion'] not in SAME_SCHEMA_RELEASES
        or predecessor['schemaVersion'] != manifest['schemaVersion'] - 1
        or manifest['predecessor'] != {key: predecessor[key] for key in ('version', 'revision', 'image')}
        or manifest['migrations'] != predecessor['migrations']
        or any(served.get(key) != predecessor[key] for key in ('version', 'revision'))):
        raise ValueError('section successor differs from the exact retained live predecessor')


def validate_sections(sections, list_id):
    if not isinstance(sections, list):
        raise ValueError('provider sections are unavailable')
    seen = set()
    for section in sections:
        if (not isinstance(section, dict) or section.get('listId') != list_id
            or not isinstance(section.get('id'), str) or not section['id']
            or not isinstance(section.get('name'), str) or section['id'] in seen):
            raise ValueError('provider section membership or identity differs')
        seen.add(section['id'])
    return sections


def read_only_acceptance(base, token, manifest):
    served = _expect(*_request(base, '/version'), 200)
    if any(served.get(key) != manifest[key] for key in ('version', 'revision')):
        raise ValueError('section candidate served identity differs')
    heartbeat = _expect(*_request(base, '/health/heartbeat'), 200)
    if heartbeat != {'status': 'healthy', 'component': 'lists-service'}:
        raise ValueError('Lists candidate heartbeat is unavailable')
    if manifest.get('schemaVersion') == 5:
        return {'acceptanceProfile': TODOIST_PROFILE, 'versionVerified': True,
                'heartbeatVerified': True, 'providerWrites': False, 'fixturesCreated': 0}
    _expect(*_request(base, '/health/ready', token=token), 200)
    _expect(*_request(base, '/v1/task-lists', token='invalid'), 401)
    lists = _expect(*_request(base, '/v1/task-lists', token=token), 200).get('data')
    if not isinstance(lists, list) or not lists:
        raise ValueError('real projects are required for section acceptance')
    ids = [item.get('id') for item in lists]
    if any(not isinstance(value, str) or not value for value in ids) or len(set(ids)) != len(ids):
        raise ValueError('real project identities are invalid')
    selected = None
    sections = []
    for list_id in ids:
        sections = validate_sections(_expect(*_request(base,
            '/v1/task-lists/' + quote(list_id, safe='') + '/sections', token=token), 200).get('data'), list_id)
        if sections:
            selected = list_id
            break
    if selected is None or len(ids) < 2:
        raise ValueError('actual sections and another accessible project are required for cross-project proof')
    section_id = sections[0]['id']
    tasks_path = '/v1/task-lists/' + quote(selected, safe='') + '/tasks?status=active'
    tasks = _expect(*_request(base, tasks_path, token=token), 200).get('data')
    filtered = _expect(*_request(base, tasks_path + '&sectionId=' + quote(section_id, safe=''), token=token), 200).get('data')
    if not isinstance(tasks, list) or not isinstance(filtered, list):
        raise ValueError('real task results are unavailable')
    expected = [task for task in tasks if task.get('sectionId') == section_id]
    if any(task.get('listId') != selected for task in tasks + filtered):
        raise ValueError('task results cross the selected project')
    if sorted(expected, key=lambda task: task['id']) != sorted(filtered, key=lambda task: task['id']):
        raise ValueError('section task intersection differs from the actual project results')
    other = next(value for value in ids if value != selected)
    _expect(*_request(base, '/v1/task-lists/' + quote(other, safe='') + '/tasks?status=active&sectionId=' + quote(section_id, safe=''), token=token), 404)
    absent = 'life2-section-release-absent'
    if absent in {section['id'] for section in sections}:
        raise ValueError('negative section identity is unexpectedly present')
    _expect(*_request(base, tasks_path + '&sectionId=' + absent, token=token), 404)
    browser_acceptance(base, token)
    return {'acceptanceProfile': PROFILE, 'projectCount': len(ids), 'sectionCount': len(sections),
            'filteredTaskCount': len(filtered), 'exactSectionTaskIntersection': True,
            'crossProjectRejected': True, 'staleSectionRejected': True,
            'providerWrites': False, 'fixturesCreated': 0}


def perform_same_schema_rehearsal(*, migrations, apply_migrations, **backup):
    def inspect(database, user, password):
        return backup_restore._relationship_state(backup['bin_dir'], host=backup['host'], port=backup['port'],
            database=database, user=user, password=password)
    before = inspect(backup['database'], backup['backup_user'], backup['backup_password'])
    require_schema(before, migrations)
    scratch_name = None
    def rehearse(scratch):
        nonlocal scratch_name
        scratch_name = scratch
        restored = inspect(scratch, backup['restore_user'], backup['restore_password'])
        if restored != before:
            raise ValueError('restored relationship facts or migration identities differ')
        for _ in range(2):
            apply_migrations(scratch)
            if inspect(scratch, backup['restore_user'], backup['restore_password']) != before:
                raise ValueError('same-schema migration replay changed retained facts')
    try:
        evidence = backup_restore.perform_backup_restore(rehearsal=rehearse, **backup)
    finally:
        if scratch_name is not None:
            if not re.fullmatch(r'lists_restore_[0-9a-f]{16}', scratch_name):
                raise ValueError('unexpected restore cleanup identity')
            absent = backup_restore._run(pathlib.Path(backup['bin_dir']) / 'psql',
                ['-XqAt', '-v', 'ON_ERROR_STOP=1', '-d', 'postgres', '-c',
                 "SELECT count(*) FROM pg_database WHERE datname='" + scratch_name + "'"],
                user=backup['restore_user'], password=backup['restore_password'], host=backup['host'], port=backup['port']).stdout.strip()
            if absent != b'0':
                raise ValueError('scratch restore cleanup absence is not proven')
    if evidence['schema_table_count'] != TABLES or inspect(backup['database'], backup['backup_user'], backup['backup_password']) != before:
        raise ValueError('live schema or protected facts changed during restore rehearsal')
    return {**evidence, 'migrationReplayVerified': True, 'relationshipFactsPreserved': True, 'scratchCleanupReadback': True}


def protected_context():
    host._require_installed_tools()
    host._trusted_file(host.INSTALLED_ROOT / 'section_release.py', 0o755)
    host._trusted_file(host.INSTALLED_ROOT / 'relationship_cutover.py', 0o755)
    for directory, mode in ((host.APP_ROOT, 0o750), (host.APP_ROOT / 'shared', 0o700),
                            (host.APP_ROOT / 'releases', 0o700), (host.APP_ROOT / 'backups', 0o750)):
        host._protected_directory(directory, mode)
    if host._run([host.AWS, 'sts', 'get-caller-identity', '--query', 'Account', '--output', 'text']).decode().strip() != ACCOUNT:
        raise ValueError('AWS account identity mismatch')
    shared = host.APP_ROOT / 'shared'
    runtime = load_protected_env(shared / 'runtime.env', 'runtime')
    migration = load_protected_env(shared / 'migration.env', 'migration')
    backup = load_protected_env(shared / 'backup.env', 'backup')
    users = [urlsplit(runtime['DATABASE_URL']).username, urlsplit(migration['DATABASE_URL']).username,
             backup['PGUSER_BACKUP'], backup['PGUSER_RESTORE']]
    if len(set(users)) != 4 or not runtime.get('TODOIST_CONNECTION_KEY_SECRET_ARN'):
        raise ValueError('existing separate runtime, migrator, backup and restore roles are required')
    host._verify_secret_access(runtime)
    return shared, runtime, migration, backup



def verify_running(manifest, port):
    container = verify_container(manifest['revision'], port)
    image = host._run([host.DOCKER, 'inspect', '--format', '{{.Config.Image}}', container]).decode().strip()
    mode = host._run([host.DOCKER, 'inspect', '--format', '{{range .Config.Env}}{{if eq . "LISTS_RELATIONSHIP_ARCHIVE_WRITES=true"}}true{{end}}{{end}}', container]).decode().strip()
    if image != manifest['image'] or mode != 'true':
        raise ValueError('running immutable image or relationship write mode differs')
    return container


def require_fresh_receipt(receipt):
    when = datetime.fromisoformat(receipt.get('validatedAt', ''))
    if when.tzinfo is None:
        raise ValueError('section rehearsal receipt timestamp must be timezone aware')
    age = (datetime.now(timezone.utc) - when).total_seconds()
    if not -60 <= age <= 1800:
        raise ValueError('section backup and acceptance rehearsal is older than thirty minutes')


def predecessor_compose(manifest):
    if manifest['schemaVersion'] == 5:
        return 'compose.generated.json'
    return 'compose.relationship-cutover-enabled.json'


def acceptance_profile(manifest):
    return TODOIST_PROFILE if manifest.get('schemaVersion') == 5 else PROFILE


def acceptance_token(release, manifest):
    if manifest['schemaVersion'] == 5:
        return None
    return load_token(release / 'acceptance.jwt')


def successor_port(manifest, retained_port):
    if retained_port not in host.PORTS:
        raise ValueError('retained Lists listener is outside the original release pair')
    if manifest['schemaVersion'] == 5:
        return host.TODOIST_LIFECYCLE_PORT
    other, = set(host.PORTS) - {retained_port}
    return other


def render_route(original, manifest, retained_port, port):
    if port != successor_port(manifest, retained_port):
        raise ValueError('Lists successor listener differs from the release profile')
    if manifest['schemaVersion'] != 5:
        return host.render_ingress_upgrade(original, port)
    if original.count(b'ServerName lists.life-sqrd.com') != 1:
        raise ValueError('expected the exact Lists VirtualHost')
    current_target = f'http://127.0.0.1:{retained_port}/'.encode()
    rules = re.findall(rb'(?m)^[ \t]*(ProxyPass(?:Reverse)?)[ \t]+/[ \t]+([^ \t\r\n]+)', original)
    if sorted(rules) != [(b'ProxyPass', current_target), (b'ProxyPassReverse', current_target)]:
        raise ValueError('root proxy and reverse rules do not match the retained Lists listener')
    if original.count(current_target) != 2:
        raise ValueError('unexpected duplicate Lists route target')
    return original.replace(current_target, f'http://127.0.0.1:{port}/'.encode())


def require_listener_available(manifest, port):
    if manifest['schemaVersion'] == 5:
        if port != host.TODOIST_LIFECYCLE_PORT:
            raise ValueError('unexpected Todoist lifecycle listener')
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
                listener.bind(('127.0.0.1', port))
        except OSError as error:
            raise ValueError(f'The Todoist lifecycle loopback port {port} is not available') from error
    elif host._available_port() != port:
        raise ValueError('the alternate Lists listener is not free')


def inspect_predecessor(manifest):
    previous = host.APP_ROOT / 'releases' / manifest['predecessor']['revision']
    host._protected_directory(previous, 0o700)
    path = previous / 'release.json'
    host._trusted_file(path, 0o600)
    retained = parse_manifest(path.read_bytes())
    verify_predecessor(manifest, retained, _expect(*_request(BASE, '/version'), 200))
    passive_version(BASE, retained['version'], retained['revision'])
    compose_path = previous / predecessor_compose(manifest)
    host._trusted_file(compose_path, 0o600)
    compose = json.loads(compose_path.read_text())
    api = compose['services']['api']
    ports = api.get('ports')
    port = next((p for p in host.PORTS if ports == [f'127.0.0.1:{p}:3000']), None)
    if (port is None or api.get('image') != retained['image']
        or api.get('environment') != {'LISTS_RELATIONSHIP_ARCHIVE_WRITES': 'true'}):
        raise ValueError('retained API image, listener or relationship write mode differs')
    verify_running(retained, port)
    ingress = compose['networks']['ingress']
    name = ingress.get('name') if ingress.get('external') is True else 'life2-lists-' + retained['revision'][:12] + '_ingress'
    if not isinstance(name, str) or not re.fullmatch(r'life2-lists-[0-9a-f]{12}_ingress', name):
        raise ValueError('retained ingress is not component-owned')
    network = json.loads(host._run([host.DOCKER, 'network', 'inspect', name]))[0]
    labels = network.get('Labels', {})
    if (network.get('Name') != name or network.get('Driver') != 'bridge' or network.get('Internal') is not False
        or labels.get('com.docker.compose.project') != name[:-len('_ingress')]
        or labels.get('com.docker.compose.network') != 'ingress'):
        raise ValueError('retained ingress ownership differs')
    host._trusted_file(SITE, 0o644)
    original = SITE.read_bytes()
    other = successor_port(manifest, port)
    changed = render_route(original, manifest, port, other)
    return retained, name, port, other, original, changed


def write_json(path, value):
    data = (json.dumps(value, separators=(',', ':')) + '\n').encode()
    with open(path, 'xb', opener=host._private_file_opener) as output:
        output.write(data)
        output.flush()
        os.fsync(output.fileno())


def prepare(staged):
    shared, runtime, migration, backup = protected_context()
    manifest, data = host._snapshot_manifest(staged)
    if manifest['schemaVersion'] not in SAME_SCHEMA_RELEASES:
        raise ValueError('section admission requires its dedicated same-schema release')
    previous, ingress, old_port, port, original, _ = inspect_predecessor(manifest)
    require_listener_available(manifest, port)
    release = host.APP_ROOT / 'releases' / manifest['revision']
    release.mkdir(mode=0o700, exist_ok=True)
    host._protected_directory(release, 0o700)
    host._write_or_verify_bytes(release / 'release.json', data)
    token = acceptance_token(release, manifest)
    alias = host._alias_version()
    host._verify_image(manifest)
    host._write_or_verify_bytes(release / 'apache-before.conf', original)
    compose_path = release / 'compose.generated.json'
    compose = host.render_compose(image=manifest['image'], runtime_env=str(shared / 'runtime.env'),
        migration_env=str(shared / 'migration.env'), port=port, ingress_network=ingress, relationship_writes=True,
        todoist_lifecycle=manifest['schemaVersion'] == 5)
    write_json(compose_path, compose)
    project = 'life2-lists-' + manifest['revision'][:12]
    host._compose(project, compose_path, 'config', '--quiet')
    timestamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    backup_path = host.APP_ROOT / 'backups' / (manifest['revision'] + '-sections-' + timestamp + '.dump')
    def migrate_scratch(scratch):
        environment = release / 'restore-rehearsal.env'
        password = quote(backup['PGPASSWORD_RESTORE'], safe='')
        try:
            host._write_or_verify_bytes(environment, ('DATABASE_URL=postgresql://' + backup['PGUSER_RESTORE'] + ':' + password + '@postgres:5432/' + scratch + '\n').encode())
            host._run([host.DOCKER, 'run', '--rm', '--network', 'personal-projects-postgresql', '--env-file', str(environment),
                       manifest['image'], 'node', 'migrate.cjs'], timeout=180)
        finally:
            environment.unlink(missing_ok=True)
    evidence = perform_same_schema_rehearsal(migrations=manifest['migrations'], apply_migrations=migrate_scratch,
        host=backup['PGHOST_HELPER'], port=5432, database=backup['PGDATABASE'],
        backup_user=backup['PGUSER_BACKUP'], backup_password=backup['PGPASSWORD_BACKUP'],
        restore_user=backup['PGUSER_RESTORE'], restore_password=backup['PGPASSWORD_RESTORE'],
        backup_path=backup_path, bin_dir=pathlib.Path('/usr/bin'))
    started = False
    try:
        started = True
        host._compose(project, compose_path, 'up', '--detach', '--wait', '--wait-timeout', '120', 'api', timeout=180)
        verify_running(manifest, port)
        smoke = read_only_acceptance(f'http://127.0.0.1:{port}', token, manifest)
        inspect_predecessor(manifest)
        if host._alias_version() != alias:
            raise ValueError('Lambda alias changed during section admission')
        receipt = {'schemaVersion': 1, 'status': 'sections-candidate-validated',
            **{key: manifest[key] for key in ('revision', 'image', 'predecessor', 'migrations')},
            'port': port, 'previousPort': old_port, 'retainedIngress': ingress, 'relationshipWrites': True,
            'backupFile': backup_path.name, 'backupSha256': evidence['sha256'],
            'restoreLedgerFile': evidence['restore_ledger_file'], 'restoreLedgerSha256': evidence['restore_ledger_sha256'],
            'restoreRehearsed': True, 'migrationReplayVerified': evidence['migrationReplayVerified'],
            'relationshipFactsPreserved': evidence['relationshipFactsPreserved'],
            'scratchCleanupReadback': evidence['scratchCleanupReadback'],
            'schemaTableCount': evidence['schema_table_count'], 'aliasVersion': alias,
            'smoke': smoke, 'validatedAt': datetime.now(timezone.utc).isoformat()}
        write_json(release / 'sections-rehearsal.json', receipt)
        print('lists_sections_candidate=validated revision=' + manifest['revision'])
    except Exception:
        if started:
            host._compose(project, compose_path, 'stop', 'api', timeout=180)
        raise


def verified_receipt(release, manifest, *, require_current=True):
    path = release / 'sections-rehearsal.json'
    host._trusted_file(path, 0o600)
    receipt = json.loads(path.read_text())
    if (receipt.get('status') != 'sections-candidate-validated'
        or any(receipt.get(key) != manifest[key] for key in ('revision', 'image', 'predecessor', 'migrations'))
        or receipt.get('schemaTableCount') != TABLES or receipt.get('relationshipWrites') is not True
        or any(receipt.get(key) is not True for key in ('restoreRehearsed', 'migrationReplayVerified', 'relationshipFactsPreserved', 'scratchCleanupReadback'))
        or receipt.get('smoke', {}).get('acceptanceProfile') != acceptance_profile(manifest)):
        raise ValueError('section candidate has no matching protected restore/read-only acceptance')
    if require_current:
        require_fresh_receipt(receipt)
    backup = receipt.get('backupFile', '')
    if not re.fullmatch(manifest['revision'] + r'-sections-[0-9]{8}T[0-9]{12}Z\.dump', backup):
        raise ValueError('section backup identity differs')
    path = host.APP_ROOT / 'backups' / backup
    host._trusted_file(path, 0o600)
    with path.open('rb') as file:
        if hashlib.file_digest(file, 'sha256').hexdigest() != receipt.get('backupSha256'):
            raise ValueError('section backup checksum differs')
    ledger_name = receipt.get('restoreLedgerFile')
    if ledger_name != backup + '.restore.jsonl':
        raise ValueError('section scratch cleanup ledger identity differs')
    ledger_path = host.APP_ROOT / 'backups' / ledger_name
    host._trusted_file(ledger_path, 0o600)
    ledger_data = ledger_path.read_bytes()
    if hashlib.sha256(ledger_data).hexdigest() != receipt.get('restoreLedgerSha256'):
        raise ValueError('section scratch cleanup ledger checksum differs')
    events = [json.loads(line) for line in ledger_data.splitlines()]
    if (len(events) != 3 or [event.get('status') for event in events] != ['planned', 'created', 'absence-verified']
        or any(set(event) != {'schemaVersion', 'scratchDatabase', 'status'} or event['schemaVersion'] != 1 for event in events)
        or len({event['scratchDatabase'] for event in events}) != 1
        or not re.fullmatch(r'lists_restore_[0-9a-f]{16}', events[0]['scratchDatabase'])):
        raise ValueError('section scratch cleanup ledger does not prove exact-ID absence')
    return receipt


def activate(revision, *, preflight=False):
    shared, _, _, backup = protected_context()
    if not re.fullmatch(r'[0-9a-f]{40}', revision):
        raise ValueError('exact section release revision required')
    release = host.APP_ROOT / 'releases' / revision
    host._protected_directory(release, 0o700)
    path = release / 'release.json'
    host._trusted_file(path, 0o600)
    manifest = parse_manifest(path.read_bytes())
    if manifest['schemaVersion'] not in SAME_SCHEMA_RELEASES or manifest['revision'] != revision:
        raise ValueError('section activation requires its exact prepared release')
    receipt = verified_receipt(release, manifest)
    previous, ingress, old_port, port, original, changed = inspect_predecessor(manifest)
    if any(receipt.get(key) != value for key, value in (('port', port), ('previousPort', old_port), ('retainedIngress', ingress))):
        raise ValueError('section route plan changed since admission')
    if host._alias_version() != receipt['aliasVersion']:
        raise ValueError('Lambda alias changed since section admission')
    host._trusted_file(release / 'apache-before.conf', 0o600)
    if (release / 'apache-before.conf').read_bytes() != original:
        raise ValueError('Lists Apache configuration changed since admission')
    host._trusted_file(release / 'compose.generated.json', 0o600)
    expected_compose = host.render_compose(image=manifest['image'], runtime_env=str(shared / 'runtime.env'),
        migration_env=str(shared / 'migration.env'), port=port, ingress_network=ingress, relationship_writes=True,
        todoist_lifecycle=manifest['schemaVersion'] == 5)
    if json.loads((release / 'compose.generated.json').read_text()) != expected_compose:
        raise ValueError('section candidate compose identity differs')
    verify_running(manifest, port)
    token = acceptance_token(release, manifest)
    smoke = read_only_acceptance(f'http://127.0.0.1:{port}', token, manifest)
    state = backup_restore._relationship_state(pathlib.Path('/usr/bin'), host=backup['PGHOST_HELPER'], port=5432,
        database=backup['PGDATABASE'], user=backup['PGUSER_BACKUP'], password=backup['PGPASSWORD_BACKUP'])
    require_schema(state, manifest['migrations'])
    if (release / 'activation.json').exists():
        raise ValueError('section release already has an activation receipt; inspect rather than retry')
    if preflight:
        print('lists_sections_activation=preflight-passed revision=' + revision)
        return
    try:
        apply_ingress(changed)
        wait_for(lambda: read_only_acceptance(BASE, token, manifest))
        if host._alias_version() != receipt['aliasVersion']:
            raise ValueError('Lambda alias changed during section activation')
        write_json(release / 'activation.json', {'status': 'activated', 'version': manifest['version'],
            'revision': revision, 'image': manifest['image'], 'port': port, 'previousPort': old_port,
            'previousRevision': previous['revision'], 'previousImage': previous['image'],
            'previousCompose': predecessor_compose(manifest),
            'backupFile': receipt['backupFile'], 'backupSha256': receipt['backupSha256'],
            'liveMigrationsApplied': False, 'relationshipWrites': True,
            'smoke': smoke, 'activatedAt': datetime.now(timezone.utc).isoformat()})
        print('lists_sections_release=activated revision=' + revision)
    except Exception:
        apply_ingress(original)
        wait_for(lambda: passive_version(BASE, previous['version'], previous['revision']))
        write_json(release / 'rollback.json', {'status': 'predecessor-restored',
            'revision': previous['revision'], 'image': previous['image'], 'port': old_port,
            'liveMigrationsApplied': False, 'restoredAt': datetime.now(timezone.utc).isoformat()})
        raise



def rollback(revision, *, preflight=False):
    _, _, _, backup = protected_context()
    if not re.fullmatch(r'[0-9a-f]{40}', revision):
        raise ValueError('exact section release revision required')
    release = host.APP_ROOT / 'releases' / revision
    host._protected_directory(release, 0o700)
    path = release / 'release.json'
    host._trusted_file(path, 0o600)
    manifest = parse_manifest(path.read_bytes())
    if manifest['schemaVersion'] not in SAME_SCHEMA_RELEASES or manifest['revision'] != revision:
        raise ValueError('rollback accepts only this exact section release')
    receipt = verified_receipt(release, manifest, require_current=False)
    activation = release / 'activation.json'
    host._trusted_file(activation, 0o600)
    active = json.loads(activation.read_text())
    if any(active.get(key) != manifest[key] for key in ('revision', 'image')) or active.get('status') != 'activated':
        raise ValueError('rollback activation identity differs')
    if host._alias_version() != receipt['aliasVersion']:
        raise ValueError('Lambda alias changed; reconcile rollback ownership')
    passive_version(BASE, manifest['version'], revision)
    previous_path = host.APP_ROOT / 'releases' / manifest['predecessor']['revision'] / 'release.json'
    host._trusted_file(previous_path, 0o600)
    previous = parse_manifest(previous_path.read_bytes())
    verify_predecessor(manifest, previous, previous)
    old_port, port = receipt.get('previousPort'), receipt.get('port')
    if port != successor_port(manifest, old_port):
        raise ValueError('rollback listener identity differs')
    verify_running(previous, old_port)
    verify_running(manifest, port)
    passive_version(f'http://127.0.0.1:{old_port}', previous['version'], previous['revision'])
    state = backup_restore._relationship_state(pathlib.Path('/usr/bin'), host=backup['PGHOST_HELPER'], port=5432,
        database=backup['PGDATABASE'], user=backup['PGUSER_BACKUP'], password=backup['PGPASSWORD_BACKUP'])
    require_schema(state, manifest['migrations'])
    path = release / 'apache-before.conf'
    host._trusted_file(path, 0o600)
    original = path.read_bytes()
    changed = render_route(original, manifest, old_port, port)
    host._trusted_file(SITE, 0o644)
    if SITE.read_bytes() != changed:
        raise ValueError('current Lists ingress differs; do not overwrite a newer route')
    if (release / 'rollback.json').exists():
        raise ValueError('rollback already has a receipt; inspect rather than retry')
    if preflight:
        print('lists_sections_rollback=preflight-passed revision=' + revision)
        return
    try:
        apply_ingress(original)
        wait_for(lambda: passive_version(BASE, previous['version'], previous['revision']))
        write_json(release / 'rollback.json', {'status': 'predecessor-restored',
            'revision': previous['revision'], 'image': previous['image'], 'port': old_port,
            'liveMigrationsApplied': False, 'databaseRestored': False,
            'restoredAt': datetime.now(timezone.utc).isoformat()})
        print('lists_sections_rollback=predecessor-restored revision=' + previous['revision'])
    except Exception:
        apply_ingress(changed)
        wait_for(lambda: passive_version(BASE, manifest['version'], revision))
        raise


def main(arguments=None):
    parser = argparse.ArgumentParser()
    operations = parser.add_mutually_exclusive_group(required=True)
    operations.add_argument('--prepare', type=pathlib.Path)
    operations.add_argument('--activate')
    operations.add_argument('--rollback')
    parser.add_argument('--preflight', action='store_true')
    args = parser.parse_args(arguments)
    try:
        if args.preflight and not (args.activate or args.rollback):
            raise ValueError('preflight is only for prepared activation')
        host._require_installed_tools()
        shared = host.APP_ROOT / 'shared'
        host._protected_directory(shared, 0o700)
        lock = shared / 'relationship-rehearsal.lock'
        with open(lock, 'a+b', opener=host._private_file_opener) as handle:
            host._trusted_file(lock, 0o600)
            if (os.fstat(handle.fileno()).st_dev, os.fstat(handle.fileno()).st_ino) != (lock.stat().st_dev, lock.stat().st_ino):
                raise ValueError('Lists release lock changed')
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            if args.prepare:
                prepare(args.prepare)
            elif args.rollback:
                rollback(args.rollback, preflight=args.preflight)
            else:
                activate(args.activate, preflight=args.preflight)
    except Exception:
        parser.exit(1, 'lists_sections_release=failed; inspect protected evidence, preserve retained production\n')


if __name__ == '__main__':
    main()
