#!/usr/bin/env python3
"""Protected migration 010 and blue/green release of Packing Lists."""

import argparse
import json
import pathlib
import re
import socket
from datetime import datetime, timezone
from urllib.parse import quote

import backup_restore
import host_candidate as host
import section_release as shared_release
from candidate_smoke import _expect, _request, load_token
from relationship_cutover import SITE, apply_ingress, passive_version, wait_for
from release_contract import PACKING_VERSION, parse_manifest, validate_manifest

PORT = host.PACKING_PORT
BASE = shared_release.BASE
PACKING_MIGRATION = '010_packing_lists.sql'
PREVIOUS_COMPOSE = 'compose.generated.json'
PG_BIN = pathlib.Path('/usr/bin')
RECEIPT = 'packing-rehearsal.json'
INTENT = 'packing-migration-intent.json'


def verify_predecessor(manifest, previous, served):
    validate_manifest(manifest)
    validate_manifest(previous)
    if (manifest['schemaVersion'] != 5 or previous['schemaVersion'] != 4
        or manifest['predecessor'] != {key: previous[key] for key in ('version', 'revision', 'image')}
        or {key: value for key, value in manifest['migrations'].items() if key != PACKING_MIGRATION} != previous['migrations']
        or any(served.get(key) != previous[key] for key in ('version', 'revision'))):
        raise ValueError('Packing requires the exact retained Sections release and checksums')


def migration_pending(manifest, previous, state, table_count):
    if state.get('guards') is True:
        if state.get('ledger') == previous['migrations'] and table_count == 10:
            return True
        if state.get('ledger') == manifest['migrations'] and table_count == 12:
            return False
    raise ValueError('Unexpected Lists schema, migration checksums or lifecycle guards')


def render_ingress(original, retained_port):
    if retained_port not in host.PORTS or original.count(b'ServerName lists.life-sqrd.com') != 1:
        raise ValueError('Unexpected Lists hostname or Sections listener')
    targets = re.findall(rb'http://127\.0\.0\.1:(\d+)/', original)
    old = str(retained_port).encode()
    if targets != [old, old]:
        raise ValueError('Both Lists routes must target the verified Sections listener')
    return original.replace(b'http://127.0.0.1:' + old + b'/', f'http://127.0.0.1:{PORT}/'.encode())


def render_successor_ingress(original):
    """Plan a route change from the incumbent only after a separate staging step."""
    port = str(PORT).encode()
    host_pattern = rb'(?m)^[ \t]*ServerName[ \t]+lists\.life-sqrd\.com[ \t]*$'
    proxy_pattern = rb'(?m)^[ \t]*(ProxyPass(?:Reverse)?)[ \t]+/[ \t]+http://127\.0\.0\.1:' + port + rb'/[^\S\n]*'
    targets = re.findall(rb'http://127\.0\.0\.1:\d+/', original)
    expected = b'http://127.0.0.1:' + port + b'/'
    if (len(re.findall(host_pattern, original)) != 1
        or original.count(b'<VirtualHost ') != 1 or original.count(b'</VirtualHost>') != 1
        or re.findall(proxy_pattern, original) != [b'ProxyPass', b'ProxyPassReverse']
        or targets != [expected, expected]):
        raise ValueError('Lists route must exactly match the retained Packing listener')
    return original.replace(expected, f'http://127.0.0.1:{host.PACKING_SUCCESSOR_PORT}/'.encode())


def read_private_json(path):
    host._trusted_file(path, 0o600)
    return json.loads(path.read_bytes())


def release_directory(revision):
    if not re.fullmatch(r'[0-9a-f]{40}', revision):
        raise ValueError('Exact Packing revision required')
    return host.APP_ROOT / 'releases' / revision


def inspect_sections(manifest, *, canonical):
    previous_path = release_directory(manifest['predecessor']['revision'])
    host._protected_directory(previous_path, 0o700)
    path = previous_path / 'release.json'
    host._trusted_file(path, 0o600)
    previous = parse_manifest(path.read_bytes())
    served = _expect(*_request(BASE, '/version'), 200) if canonical else previous
    verify_predecessor(manifest, previous, served)
    compose = read_private_json(previous_path / PREVIOUS_COMPOSE)
    api = compose['services']['api']
    port = next((p for p in host.PORTS if api.get('ports') == [f'127.0.0.1:{p}:3000']), None)
    if (port is None or api.get('image') != previous['image']
        or api.get('environment') != {'LISTS_RELATIONSHIP_ARCHIVE_WRITES': 'true'}):
        raise ValueError('Retained Sections Compose identity differs')
    shared_release.verify_running(previous, port)
    passive_version(f'http://127.0.0.1:{port}', previous['version'], previous['revision'])
    if canonical:
        passive_version(BASE, previous['version'], previous['revision'])
    return previous, port, shared_release.verify_ingress_network(compose, previous)


def db_backup_args(backup):
    return dict(host=backup['PGHOST_HELPER'], port=5432, database=backup['PGDATABASE'],
                backup_user=backup['PGUSER_BACKUP'], backup_password=backup['PGPASSWORD_BACKUP'],
                restore_user=backup['PGUSER_RESTORE'], restore_password=backup['PGPASSWORD_RESTORE'])


def pending_on_live(manifest, previous, backup):
    connection = dict(host=backup['PGHOST_HELPER'], port=5432, database=backup['PGDATABASE'],
                      user=backup['PGUSER_BACKUP'], password=backup['PGPASSWORD_BACKUP'])
    state = backup_restore._relationship_state(PG_BIN, **connection)
    tables = backup_restore._public_table_count(PG_BIN, **connection)
    return migration_pending(manifest, previous, state, tables)


def scratch_rehearsal(release, manifest, previous, backup, dump):
    def migrate_scratch(scratch):
        if not re.fullmatch(r'lists_restore_[0-9a-f]{16}', scratch):
            raise ValueError('Unexpected scratch database identity')
        environment = release / 'restore-rehearsal.env'
        user = quote(backup['PGUSER_RESTORE'], safe='')
        password = quote(backup['PGPASSWORD_RESTORE'], safe='')
        if environment.exists() or environment.is_symlink():
            raise ValueError('Reconcile the previous scratch environment before rehearsal')
        try:
            host._write_or_verify_bytes(environment, f'DATABASE_URL=postgresql://{user}:{password}@postgres:5432/{scratch}\n'.encode())
            for image in (manifest['image'], previous['image']):
                host._run([host.DOCKER, 'run', '--rm', '--network', 'personal-projects-postgresql',
                           '--env-file', str(environment), image, 'node', 'migrate.cjs'], timeout=180)
        finally:
            environment.unlink(missing_ok=True)

    host._verify_image(previous)
    return backup_restore.perform_packing_rehearsal(
        predecessor=previous['migrations'], successor=manifest['migrations'],
        apply_migrations=migrate_scratch, backup_path=dump, bin_dir=PG_BIN, **db_backup_args(backup))


def render_candidate(shared, manifest, network):
    return host.render_compose(image=manifest['image'], runtime_env=str(shared / 'runtime.env'),
        migration_env=str(shared / 'migration.env'), port=PORT, ingress_network=network,
        relationship_writes=True, packing=True)


def require_available_listener():
    with socket.socket() as probe:
        if probe.connect_ex(('127.0.0.1', PORT)) == 0:
            raise ValueError('Dedicated Packing port is occupied; reconcile its owner')


def prepare(staged):
    shared, _, _, backup = shared_release.protected_context()
    manifest, data = host._snapshot_manifest(staged)
    if manifest['schemaVersion'] != 5:
        raise ValueError('Packing admission accepts only schema 5')
    previous, port, network = inspect_sections(manifest, canonical=True)
    require_available_listener()
    if not pending_on_live(manifest, previous, backup):
        raise ValueError('Packing schema already applied; reconcile prior intent')
    release = release_directory(manifest['revision'])
    release.mkdir(mode=0o700, exist_ok=True)
    host._protected_directory(release, 0o700)
    if (release / RECEIPT).exists() or (release / INTENT).exists():
        raise ValueError('Reconcile existing Packing release receipts')
    host._write_or_verify_bytes(release / 'release.json', data)
    host._trusted_file(SITE, 0o644)
    original = SITE.read_bytes()
    render_ingress(original, port)
    alias = host._alias_version()
    host._verify_image(manifest)
    host._write_or_verify_bytes(release / 'apache-before.conf', original)
    compose_path = release / 'compose.generated.json'
    candidate = render_candidate(shared, manifest, network)
    host._write_or_verify_bytes(compose_path, json.dumps(candidate).encode())
    host._compose('life2-lists-' + manifest['revision'][:12], compose_path, 'config', '--quiet')
    timestamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    dump = host.APP_ROOT / 'backups' / (manifest['revision'] + '-packing-' + timestamp + '.dump')
    evidence = scratch_rehearsal(release, manifest, previous, backup, dump)
    if SITE.read_bytes() != original or host._alias_version() != alias:
        raise ValueError('Lists route or alias changed during backup and restore')
    inspect_sections(manifest, canonical=True)
    shared_release.write_json(release / RECEIPT, {
        **manifest, 'status': 'packing-restore-validated', 'previousPort': port,
        'port': PORT, 'network': network, 'aliasVersion': alias,
        'backupFile': dump.name, 'backupSha256': evidence['sha256'],
        'restoreLedgerFile': evidence['restore_ledger_file'],
        'restoreLedgerSha256': evidence['restore_ledger_sha256'],
        'schemaTableCount': evidence['schema_table_count'],
        'restoredPackingSchemaTableCount': evidence['restoredPackingSchemaTableCount'],
        'migrationReplayVerified': evidence['migrationReplayVerified'],
        'relationshipFactsPreserved': evidence['relationshipFactsPreserved'],
        'scratchCleanupReadback': evidence['scratch_cleanup_verified'],
        'validatedAt': datetime.now(timezone.utc).isoformat(),
    })
    print('lists_packing=restore-verified revision=' + manifest['revision'])


def release_evidence(release, *, fresh):
    path = release / 'release.json'
    host._trusted_file(path, 0o600)
    manifest = parse_manifest(path.read_bytes())
    if manifest['schemaVersion'] != 5 or manifest['revision'] != release.name:
        raise ValueError('Packing release manifest identity differs')
    receipt = read_private_json(release / RECEIPT)
    if (receipt.get('status') != 'packing-restore-validated'
        or any(receipt.get(key) != value for key, value in manifest.items())
        or receipt.get('schemaTableCount') != 10 or receipt.get('restoredPackingSchemaTableCount') != 12
        or any(receipt.get(key) is not True for key in ('migrationReplayVerified', 'relationshipFactsPreserved', 'scratchCleanupReadback'))
        or receipt.get('port') != PORT or receipt.get('aliasVersion') != host._alias_version()):
        raise ValueError('Packing rehearsal identity, schema or alias differs')
    if fresh:
        shared_release.require_fresh_receipt(receipt)
    dump = receipt.get('backupFile', '')
    if not re.fullmatch(release.name + r'-packing-[0-9]{8}T[0-9]{12}Z\.dump', dump):
        raise ValueError('Unexpected Packing backup identity')
    shared_release.verify_backup_receipt(receipt, dump)
    return manifest, receipt


def read_route(release, port, *, active):
    path = release / 'apache-before.conf'
    host._trusted_file(path, 0o600)
    original = path.read_bytes()
    changed = render_ingress(original, port)
    host._trusted_file(SITE, 0o644)
    if SITE.read_bytes() != (changed if active else original):
        raise ValueError('Lists Apache route changed; preserve current configuration')
    return original, changed


def read_only_acceptance(base, manifest, token):
    passive_version(base, PACKING_VERSION, manifest['revision'])
    _expect(*_request(base, '/health/ready', token=token), 200)
    _expect(*_request(base, '/v1/packing/templates', token='invalid'), 401)
    for path in ('/v1/packing/templates', '/v1/packing/trips'):
        if not isinstance(_expect(*_request(base, path, token=token), 200).get('data'), list):
            raise ValueError('Authenticated Packing collection is unavailable')


def activate(revision, *, preflight=False):
    shared, _, _, backup = shared_release.protected_context()
    release = release_directory(revision)
    host._protected_directory(release, 0o700)
    manifest, receipt = release_evidence(release, fresh=True)
    previous, old_port, network = inspect_sections(manifest, canonical=True)
    if receipt.get('previousPort') != old_port or receipt.get('network') != network:
        raise ValueError('Retained Lists network or listener drifted')
    original, changed = read_route(release, old_port, active=False)
    compose = release / 'compose.generated.json'
    if read_private_json(compose) != render_candidate(shared, manifest, network):
        raise ValueError('Packing Compose does not match the reviewed manifest')
    if (release / 'activation.json').exists() or (release / 'rollback.json').exists():
        raise ValueError('Reconcile final Packing receipts before further effects')
    token = load_token(release / 'acceptance.jwt')
    intent = release / INTENT
    identity = {'revision': revision, 'image': manifest['image'], 'backupSha256': receipt['backupSha256'],
                'migration': PACKING_MIGRATION, 'sha256': manifest['migrations'][PACKING_MIGRATION]}
    needs_migration = pending_on_live(manifest, previous, backup)
    if intent.exists():
        if read_private_json(intent) != identity:
            raise ValueError('Prior migration intent differs')
    elif not needs_migration:
        raise ValueError('Packing schema exists without a matching migration intent')
    project = 'life2-lists-' + revision[:12]
    if needs_migration:
        require_available_listener()
    if preflight:
        print('lists_packing=activation-preflight-passed revision=' + revision)
        return
    if needs_migration:
        if not intent.exists():
            shared_release.write_json(intent, identity)
        host._compose(project, compose, '--profile', 'migration', 'run', '--rm',
                      '-e', 'PGOPTIONS=-c lock_timeout=5s -c statement_timeout=60s', 'migrate', timeout=100)
    if pending_on_live(manifest, previous, backup):
        raise ValueError('Packing migration effects were not verified')
    host._compose(project, compose, 'up', '--detach', '--wait', '--wait-timeout', '120', 'api', timeout=150)
    shared_release.verify_running(manifest, PORT)
    read_only_acceptance(f'http://127.0.0.1:{PORT}', manifest, token)
    inspect_sections(manifest, canonical=True)
    read_route(release, old_port, active=False)
    if host._alias_version() != receipt['aliasVersion']:
        raise ValueError('Lists Lambda alias changed before activation')
    try:
        apply_ingress(changed)
        wait_for(lambda: read_only_acceptance(BASE, manifest, token))
        if host._alias_version() != receipt['aliasVersion']:
            raise ValueError('Lists Lambda alias changed during activation')
        shared_release.write_json(release / 'activation.json', {
            **identity, 'status': 'activated', 'version': PACKING_VERSION, 'port': PORT,
            'previousRevision': previous['revision'], 'previousPort': old_port,
            'liveMigrationsApplied': [PACKING_MIGRATION], 'businessAcceptance': 'authenticated collections',
            'activatedAt': datetime.now(timezone.utc).isoformat(),
        })
        print('lists_packing=activated revision=' + revision)
    except Exception:
        apply_ingress(original)
        wait_for(lambda: passive_version(BASE, previous['version'], previous['revision']))
        raise


def rollback(revision, *, preflight=False):
    _, _, _, backup = shared_release.protected_context()
    release = release_directory(revision)
    host._protected_directory(release, 0o700)
    manifest, receipt = release_evidence(release, fresh=False)
    previous, port, network = inspect_sections(manifest, canonical=False)
    active = read_private_json(release / 'activation.json')
    if (active.get('status') != 'activated' or active.get('revision') != revision
        or active.get('image') != manifest['image'] or active.get('previousRevision') != previous['revision']
        or port != receipt.get('previousPort') or network != receipt.get('network')
        or pending_on_live(manifest, previous, backup) or (release / 'rollback.json').exists()):
        raise ValueError('Packing rollback release or schema identity differs')
    shared_release.verify_running(manifest, PORT)
    passive_version(BASE, PACKING_VERSION, revision)
    original, changed = read_route(release, port, active=True)
    if preflight:
        print('lists_packing=rollback-preflight-passed revision=' + revision)
        return
    try:
        apply_ingress(original)
        wait_for(lambda: passive_version(BASE, previous['version'], previous['revision']))
        shared_release.write_json(release / 'rollback.json', {
            'status': 'sections-restored', 'revision': previous['revision'],
            'databaseRestored': False, 'packingSchemaRetained': True,
            'restoredAt': datetime.now(timezone.utc).isoformat(),
        })
    except Exception:
        apply_ingress(changed)
        wait_for(lambda: passive_version(BASE, PACKING_VERSION, revision))
        raise


def main():
    parser = argparse.ArgumentParser()
    operation = parser.add_mutually_exclusive_group(required=True)
    operation.add_argument('--prepare', type=pathlib.Path)
    operation.add_argument('--activate')
    operation.add_argument('--rollback')
    parser.add_argument('--preflight', action='store_true')
    args = parser.parse_args()
    if args.prepare and args.preflight:
        parser.error('Preflight applies to activation or rollback')
    try:
        if pathlib.Path(__file__).resolve() != host.INSTALLED_ROOT / 'packing_release.py':
            raise ValueError('Protected installed Packing runner required')
        host._trusted_file(host.INSTALLED_ROOT / 'packing_release.py', 0o755)
        with shared_release.release_lock():
            if args.prepare:
                prepare(args.prepare)
            elif args.activate:
                activate(args.activate, preflight=args.preflight)
            else:
                rollback(args.rollback, preflight=args.preflight)
    except Exception as error:
        parser.exit(1, 'lists_packing=failed stage=' + type(error).__name__ + '; reconcile protected receipts\n')


if __name__ == '__main__':
    main()
