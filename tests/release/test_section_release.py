"""Unit gates for the additive, same-schema project-section release."""
import copy
import json
import pathlib
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'deploy' / 'ec2'))
import host_candidate
import release_contract


class SectionReleaseContractTest(unittest.TestCase):
    def setUp(self):
        image = release_contract.IMAGE_PREFIX
        old = release_contract.build_upgrade_manifest(
            revision='a' * 40, image=image + 'b' * 64, migrations_dir=ROOT / 'migrations')
        self.previous = release_contract.build_relationship_manifest(
            revision='c' * 40, image=image + 'd' * 64, migrations_dir=ROOT / 'migrations', predecessor=old)

    def candidate(self):
        return release_contract.build_section_manifest(
            revision='e' * 40, image=release_contract.IMAGE_PREFIX + 'f' * 64,
            migrations_dir=ROOT / 'migrations', predecessor=self.previous)

    def test_exact_same_schema_successor_binds_all_nine_migrations(self):
        candidate = self.candidate()
        self.assertEqual(candidate['schemaVersion'], 4)
        self.assertEqual(candidate['version'], '0.14.0')
        self.assertEqual(candidate['migrations'], self.previous['migrations'])
        self.assertEqual(candidate['predecessor'], {key: self.previous[key] for key in ('version', 'revision', 'image')})
        self.assertEqual(release_contract.parse_manifest(json.dumps(candidate)), candidate)

    def test_rejects_downgrade_and_changed_migration_or_predecessor_identity(self):
        for change in ({'version': '0.12.2'}, {'schemaVersion': 2}, {'revision': 'g' * 40},
                       {'image': release_contract.IMAGE_PREFIX + 'f' * 64}):
            previous = {**self.previous, **change}
            with self.subTest(change=change), self.assertRaises(ValueError):
                release_contract.build_section_manifest(revision='e' * 40,
                    image=release_contract.IMAGE_PREFIX + 'f' * 64,
                    migrations_dir=ROOT / 'migrations', predecessor=previous)
        previous = copy.deepcopy(self.previous)
        previous['migrations']['009_tag_assignment_retention.sql'] = '0' * 64
        with self.assertRaisesRegex(ValueError, 'migration'):
            release_contract.verify_section_migrations(previous, ROOT / 'migrations')
        candidate = self.candidate()
        candidate['predecessor']['version'] = '0.12.2'
        with self.assertRaises(ValueError):
            release_contract.validate_manifest(candidate)

    def test_generic_stage_rejects_new_release_before_any_host_operation(self):
        candidate = self.candidate()
        with patch.object(host_candidate, '_require_installed_tools'), patch.object(host_candidate, '_snapshot_manifest', return_value=(candidate, b'')), patch.object(host_candidate, '_run') as command:
            with self.assertRaises(host_candidate.CandidateFailure):
                host_candidate.stage_candidate(pathlib.Path('/unused'))
            command.assert_not_called()


    def test_exact_todoist_lifecycle_successor_keeps_sections_and_schema(self):
        import section_release
        previous = self.candidate()
        candidate = release_contract.build_todoist_lifecycle_manifest(
            revision='1' * 40, image=release_contract.IMAGE_PREFIX + '2' * 64,
            migrations_dir=ROOT / 'migrations', predecessor=previous)
        self.assertEqual(candidate['schemaVersion'], 5)
        self.assertEqual(candidate['version'], '0.15.0')
        self.assertEqual(candidate['migrations'], previous['migrations'])
        self.assertEqual(section_release.predecessor_compose(candidate), 'compose.generated.json')
        self.assertEqual(section_release.predecessor_compose(previous), 'compose.relationship-cutover-enabled.json')
        section_release.verify_predecessor(candidate, previous, previous)
        changed = copy.deepcopy(previous)
        changed['migrations']['009_tag_assignment_retention.sql'] = '0' * 64
        with self.assertRaisesRegex(ValueError, 'migration'):
            release_contract.verify_todoist_lifecycle_migrations(changed, ROOT / 'migrations')
        with self.assertRaises(ValueError):
            section_release.verify_predecessor(candidate, previous, self.previous)
        with patch.object(host_candidate, '_require_installed_tools'), patch.object(
            host_candidate, '_snapshot_manifest', return_value=(candidate, b'')), patch.object(
            host_candidate, '_run') as command:
            with self.assertRaises(host_candidate.CandidateFailure):
                host_candidate.stage_candidate(pathlib.Path('/unused'))
            command.assert_not_called()


    def test_schema_five_routes_only_lists_to_its_dedicated_loopback_port(self):
        import section_release
        candidate = release_contract.build_todoist_lifecycle_manifest(
            revision='1' * 40, image=release_contract.IMAGE_PREFIX + '2' * 64,
            migrations_dir=ROOT / 'migrations', predecessor=self.candidate())
        retained_port = 43240
        original = (b'ServerName lists.life-sqrd.com\nProxyPass / http://127.0.0.1:43240/ retry=0\n'
                    b'ProxyPassReverse / http://127.0.0.1:43240/\n')
        selected = section_release.successor_port(candidate, retained_port)
        self.assertEqual(selected, 43242)
        self.assertEqual(section_release.successor_port(self.candidate(), retained_port), 43241)
        updated = section_release.render_route(original, candidate, retained_port, selected)
        self.assertEqual(updated, original.replace(b':43240/', b':43242/'))
        wrong = original.replace(b'ProxyPassReverse / http://127.0.0.1:43240/',
                                 b'ProxyPassReverse / http://127.0.0.1:43241/')
        for invalid in (wrong, original + b'ProxyPass / http://127.0.0.1:8888/\n',
                        original.replace(b'lists.life-sqrd.com', b'other.life-sqrd.com')):
            with self.assertRaises(ValueError):
                section_release.render_route(invalid, candidate, retained_port, selected)
        with self.assertRaises(ValueError):
            section_release.render_route(original, candidate, retained_port, 43241)

        options = {
            'image': candidate['image'], 'runtime_env': '/srv/apps/life2-lists/shared/runtime.env',
            'migration_env': '/srv/apps/life2-lists/shared/migration.env',
            'port': selected, 'relationship_writes': True,
        }
        compose = host_candidate.render_compose(**options, todoist_lifecycle=True)
        self.assertEqual(compose['services']['api']['ports'], ['127.0.0.1:43242:3000'])
        with self.assertRaises(ValueError):
            host_candidate.render_compose(**options)
        with self.assertRaises(ValueError):
            host_candidate.render_compose(**{**options, 'port': 43241}, todoist_lifecycle=True)
        with self.assertRaises(ValueError):
            host_candidate.render_compose(**{**options, 'relationship_writes': False},
                                          todoist_lifecycle=True)

    def test_schema_five_listener_reservation_checks_only_the_dedicated_port(self):
        import section_release
        candidate = {'schemaVersion': 5}
        with patch.object(host_candidate, '_available_port') as legacy, patch.object(
            section_release.socket, 'socket') as listener:
            binder = listener.return_value.__enter__.return_value
            section_release.require_listener_available(candidate, 43242)
            binder.bind.assert_called_once_with(('127.0.0.1', 43242))
            legacy.assert_not_called()
            binder.bind.side_effect = OSError('in use')
            with self.assertRaisesRegex(ValueError, '43242'):
                section_release.require_listener_available(candidate, 43242)



class SectionReadOnlyAcceptanceTest(unittest.TestCase):
    def test_section_smoke_uses_real_project_membership_and_tasks_without_mutations(self):
        import section_release
        candidate = {'version': '0.14.0', 'revision': 'e' * 40}
        requests = []
        def request(base, path, *, token=None):
            requests.append(path)
            if path == '/version': return 200, candidate
            if path == '/health/heartbeat': return 200, {'status': 'healthy', 'component': 'lists-service'}
            if path == '/health/ready': return 200, {}
            if token == 'invalid': return 401, None
            if path == '/v1/task-lists': return 200, {'data': [{'id': 'list-a'}, {'id': 'list-b'}]}
            if path == '/v1/task-lists/list-a/sections': return 200, {'data': [{'id': 'section-a', 'listId': 'list-a', 'name': 'Waiting'}]}
            if path == '/v1/task-lists/list-b/sections': return 200, {'data': []}
            if path == '/v1/task-lists/list-a/tasks?status=active': return 200, {'data': [
                {'id': 'task-a', 'listId': 'list-a', 'sectionId': 'section-a', 'priority': 2},
                {'id': 'task-b', 'listId': 'list-a', 'priority': 4}]}
            if path == '/v1/task-lists/list-a/tasks?status=active&sectionId=section-a': return 200, {'data': [
                {'id': 'task-a', 'listId': 'list-a', 'sectionId': 'section-a', 'priority': 2}]}
            if 'sectionId=section-a' in path: return 404, None
            if 'sectionId=life2-section-release-absent' in path: return 404, None
            raise AssertionError(path)
        with patch.object(section_release, '_request', side_effect=request), patch.object(section_release, 'browser_acceptance'):
            evidence = section_release.read_only_acceptance('http://127.0.0.1:43240', 'fresh-token', candidate)
        self.assertEqual(evidence['acceptanceProfile'], 'project-sections-read-only/v1')
        self.assertTrue(evidence['crossProjectRejected'])
        self.assertTrue(evidence['staleSectionRejected'])
        self.assertTrue(evidence['exactSectionTaskIntersection'])
        self.assertEqual(evidence['sectionCount'], 1)

    def test_todoist_lifecycle_production_checks_only_passive_operational_routes(self):
        import section_release
        candidate = {'schemaVersion': 5, 'version': '0.15.0', 'revision': '1' * 40}
        with patch.object(section_release, '_request', side_effect=[
            (200, {'version': candidate['version'], 'revision': candidate['revision']}),
            (200, {'status': 'healthy', 'component': 'lists-service'}),
        ]) as request, patch.object(section_release, 'browser_acceptance') as browser:
            evidence = section_release.read_only_acceptance('http://127.0.0.1:43240', None, candidate)
        self.assertEqual(evidence['acceptanceProfile'], 'todoist-lifecycle-passive/v1')
        self.assertEqual([call.args[1] for call in request.call_args_list], ['/version', '/health/heartbeat'])
        self.assertFalse(any(call.kwargs for call in request.call_args_list))
        browser.assert_not_called()

    def test_membership_and_task_mismatch_fail_honestly(self):
        import section_release
        with self.assertRaises(ValueError):
            section_release.validate_sections([{'id': 's', 'listId': 'other', 'name': 'Name'}], 'list')
        with self.assertRaises(ValueError):
            section_release.validate_sections([{'id': 's', 'listId': 'list', 'name': 'N'}, {'id': 's', 'listId': 'list', 'name': 'N'}], 'list')

    def test_schema_or_guard_drift_blocks_release_and_no_live_migration_path_exists(self):
        import section_release
        expected = {name: 'a' * 64 for name in release_contract.RELATIONSHIP_MIGRATIONS}
        section_release.require_schema({'ledger': expected, 'guards': True}, expected)
        for state in ({'ledger': expected, 'guards': False}, {'ledger': {}, 'guards': True}):
            with self.assertRaises(ValueError): section_release.require_schema(state, expected)
        source = (ROOT / 'deploy/ec2/section_release.py').read_text()
        self.assertNotIn('"--profile", "migration"', source)
        self.assertNotIn('method="POST"', source)
        self.assertNotIn('method="PATCH"', source)
        self.assertIn('perform_same_schema_rehearsal', source)


class SectionRestoreAndPredecessorTest(unittest.TestCase):
    def test_exact_predecessor_and_running_version_are_required(self):
        import section_release
        fixture = SectionReleaseContractTest()
        fixture.setUp()
        candidate = fixture.candidate()
        served = {'version': fixture.previous['version'], 'revision': fixture.previous['revision']}
        section_release.verify_predecessor(candidate, fixture.previous, served)
        for changed in ({'version': '0.12.2'}, {'revision': '0' * 40}):
            with self.assertRaises(ValueError):
                section_release.verify_predecessor(candidate, fixture.previous, {**served, **changed})
        previous = copy.deepcopy(fixture.previous)
        previous['migrations']['009_tag_assignment_retention.sql'] = '0' * 64
        with self.assertRaises(ValueError):
            section_release.verify_predecessor(candidate, previous, served)

    def test_scratch_replay_runs_twice_and_cleanup_readback_is_required(self):
        import section_release
        from types import SimpleNamespace
        migrations = {name: 'a' * 64 for name in release_contract.RELATIONSHIP_MIGRATIONS}
        state = {'ledger': migrations, 'guards': True, 'references': 'b', 'assignments': 'c'}
        applied = []
        def restore(*, rehearsal, **kwargs):
            rehearsal('lists_restore_' + 'a' * 16)
            return {'schema_table_count': 10, 'sha256': 'd' * 64}
        options = dict(migrations=migrations, apply_migrations=applied.append, bin_dir=pathlib.Path('/unit'),
            host='127.0.0.1', port=5432, database='lists_service', backup_user='backup', backup_password='unit',
            restore_user='restore', restore_password='unit', backup_path=pathlib.Path('/unit/backup.dump'))
        with patch.object(section_release.backup_restore, '_relationship_state', return_value=state), patch.object(
            section_release.backup_restore, 'perform_backup_restore', side_effect=restore), patch.object(
            section_release.backup_restore, '_run', return_value=SimpleNamespace(stdout=b'0\n')):
            evidence = section_release.perform_same_schema_rehearsal(**options)
        self.assertEqual(applied, ['lists_restore_' + 'a' * 16] * 2)
        self.assertTrue(evidence['scratchCleanupReadback'])
        with patch.object(section_release.backup_restore, '_relationship_state', return_value=state), patch.object(
            section_release.backup_restore, 'perform_backup_restore', side_effect=restore), patch.object(
            section_release.backup_restore, '_run', return_value=SimpleNamespace(stdout=b'1\n')):
            with self.assertRaisesRegex(ValueError, 'cleanup'):
                section_release.perform_same_schema_rehearsal(**options)

    def test_failed_scratch_replay_still_checks_exact_absence_and_preserves_failure(self):
        import section_release
        from types import SimpleNamespace
        migrations = {name: 'a' * 64 for name in release_contract.RELATIONSHIP_MIGRATIONS}
        state = {'ledger': migrations, 'guards': True, 'references': 'b', 'assignments': 'c'}
        def restore(*, rehearsal, **kwargs):
            rehearsal('lists_restore_' + 'a' * 16)
        def failed_replay(scratch):
            raise RuntimeError('scratch replay failed')
        with patch.object(section_release.backup_restore, '_relationship_state', return_value=state), patch.object(
            section_release.backup_restore, 'perform_backup_restore', side_effect=restore), patch.object(
            section_release.backup_restore, '_run', return_value=SimpleNamespace(stdout=b'0\n')) as readback:
            with self.assertRaisesRegex(RuntimeError, 'scratch replay failed'):
                section_release.perform_same_schema_rehearsal(migrations=migrations, apply_migrations=failed_replay,
                    bin_dir=pathlib.Path('/unit'), host='127.0.0.1', port=5432, database='lists_service',
                    backup_user='backup', backup_password='unit', restore_user='restore', restore_password='unit',
                    backup_path=pathlib.Path('/unit/backup.dump'))
        self.assertIn('lists_restore_' + 'a' * 16, readback.call_args.args[1][-1])


class SectionRuntimeAndRollbackTest(unittest.TestCase):
    def test_running_container_must_keep_exact_image_and_existing_write_mode(self):
        import section_release
        candidate = {'revision': 'e' * 40, 'image': release_contract.IMAGE_PREFIX + 'f' * 64}
        with patch.object(section_release, 'verify_container', return_value='exact-container'), patch.object(
            section_release.host, '_run', side_effect=[candidate['image'].encode(), b'true']):
            section_release.verify_running(candidate, 43240)
        for output in ([b'wrong-image', b'true'], [candidate['image'].encode(), b'false']):
            with patch.object(section_release, 'verify_container', return_value='exact-container'), patch.object(
                section_release.host, '_run', side_effect=output), self.assertRaises(ValueError):
                section_release.verify_running(candidate, 43240)

    def test_old_future_or_naive_rehearsal_receipt_is_not_current_authority(self):
        import section_release
        from datetime import datetime, timedelta, timezone
        now = datetime.now(timezone.utc)
        section_release.require_fresh_receipt({'validatedAt': now.isoformat()})
        for when in (now - timedelta(hours=2), now + timedelta(hours=1), now.replace(tzinfo=None)):
            with self.assertRaises(ValueError):
                section_release.require_fresh_receipt({'validatedAt': when.isoformat()})

    def test_rollback_requires_exact_active_successor_and_never_restores_data(self):
        import section_release
        source = (ROOT / 'deploy/ec2/section_release.py').read_text()
        rollback = source[source.index('def rollback('):source.index('def main(')]
        self.assertIn('passive_version(BASE, manifest[', rollback)
        self.assertIn('require_schema(', rollback)
        self.assertIn('verify_running(previous', rollback)
        self.assertIn('apply_ingress(original)', rollback)
        self.assertNotIn('pg_restore', rollback)
        self.assertNotIn('stop', rollback)


import os
import secrets
import subprocess
from urllib.parse import urlsplit


@unittest.skipUnless(os.environ.get('LISTS_TEST_DATABASE_URL'), 'disposable PostgreSQL required')
class RealSameSchemaSectionReleaseTest(unittest.TestCase):
    def test_backup_restore_replay_retains_current_relationship_schema_and_all_facts(self):
        import section_release
        parsed = urlsplit(os.environ['LISTS_TEST_DATABASE_URL'])
        self.assertEqual((parsed.scheme, parsed.hostname, parsed.username, parsed.path),
                         ('postgresql', '127.0.0.1', 'lists_test', '/postgres'))
        self.assertIsNotNone(parsed.port)
        self.assertNotEqual(parsed.port, 5432)
        bin_dir = pathlib.Path(os.environ['POSTGRES_BIN_DIR'])
        common = ['-h', parsed.hostname, '-p', str(parsed.port), '-U', parsed.username]
        key = secrets.token_hex(6)
        database, reader, restorer = (f'lists_section_{purpose}_{key}' for purpose in ('source', 'backup', 'restore'))
        scratch_ids = set()
        def query(db, sql):
            return subprocess.check_output([str(bin_dir / 'psql'), *common, '-XqAt', '-v', 'ON_ERROR_STOP=1',
                '-d', db, '-c', sql], text=True).strip()
        query('postgres', f'CREATE ROLE {reader} LOGIN; CREATE ROLE {restorer} LOGIN CREATEDB;')
        try:
            subprocess.run([str(bin_dir / 'createdb'), *common, database], check=True)
            subprocess.run(['node', str(ROOT / 'dist/migrate.cjs')], check=True,
                env={**os.environ, 'DATABASE_URL': f'postgresql://{parsed.username}@127.0.0.1:{parsed.port}/{database}'})
            query(database, """
                INSERT INTO loops(id,account_id,title,outcome,status,created_by_sub,updated_by_sub,created_at,updated_at)
                VALUES ('00000000-0000-4000-8000-000000000001','fixture','Original Loop','Preserve','open','fixture','fixture',now(),now());
                INSERT INTO loop_related_records(loop_id,record_kind,record_id,label,ordinal)
                VALUES ('00000000-0000-4000-8000-000000000001','task','fixture-task','Original label',2);
                INSERT INTO lists_tags(id,account_id,name,normalized_name)
                VALUES ('00000000-0000-4000-8000-000000000002','fixture','Original tag','original tag');
                INSERT INTO lists_tag_assignments(account_id,tag_id,entity_kind,provider,entity_id)
                VALUES ('fixture','00000000-0000-4000-8000-000000000002','loop','lists','00000000-0000-4000-8000-000000000001');
            """)
            query(database, f'GRANT SELECT ON ALL TABLES IN SCHEMA public TO {reader}; GRANT USAGE,SELECT ON ALL SEQUENCES IN SCHEMA public TO {reader};')
            migrations = {name: __import__('hashlib').sha256((ROOT / 'migrations' / name).read_bytes()).hexdigest()
                          for name in release_contract.RELATIONSHIP_MIGRATIONS}
            replay_calls = []
            def replay(scratch):
                self.assertRegex(scratch, r'^lists_restore_[a-f0-9]{16}$')
                scratch_ids.add(scratch)
                replay_calls.append(scratch)
                subprocess.run(['node', str(ROOT / 'dist/migrate.cjs')], check=True,
                    env={**os.environ, 'DATABASE_URL': f'postgresql://{restorer}@127.0.0.1:{parsed.port}/{scratch}'})
            with tempfile.TemporaryDirectory() as path:
                evidence = section_release.perform_same_schema_rehearsal(migrations=migrations, apply_migrations=replay,
                    host=parsed.hostname, port=parsed.port, database=database,
                    backup_user=reader, backup_password='', restore_user=restorer, restore_password='',
                    backup_path=pathlib.Path(path) / 'same-schema.dump', bin_dir=bin_dir)
                self.assertEqual(evidence['schema_table_count'], 10)
                self.assertTrue(evidence['relationshipFactsPreserved'])
                self.assertTrue(evidence['migrationReplayVerified'])
                self.assertTrue(evidence['scratchCleanupReadback'])
                self.assertTrue(evidence['scratch_cleanup_verified'])
                ledger = pathlib.Path(path) / evidence['restore_ledger_file']
                events = [json.loads(line) for line in ledger.read_text().splitlines()]
                self.assertEqual([event['status'] for event in events], ['planned', 'created', 'absence-verified'])
                self.assertEqual({event['scratchDatabase'] for event in events}, scratch_ids)
            self.assertEqual(len(replay_calls), 2)
            self.assertEqual(len(scratch_ids), 1)
            for scratch in scratch_ids:
                self.assertEqual(query('postgres', f"SELECT count(*) FROM pg_database WHERE datname='{scratch}'"), '0')
            self.assertEqual(query(database, 'SELECT count(*) FROM lists_schema_migrations'), '9')
            self.assertEqual(query(database, 'SELECT label FROM loop_related_records'), 'Original label')
            self.assertEqual(query(database, 'SELECT count(*) FROM lists_tag_assignments'), '1')
        finally:
            subprocess.run([str(bin_dir / 'dropdb'), *common, '--if-exists', database], check=True)
            self.assertEqual(query('postgres', f"SELECT count(*) FROM pg_database WHERE datname='{database}'"), '0')
            query('postgres', f'DROP ROLE {reader}; DROP ROLE {restorer};')


class SectionActivationBehaviorTest(unittest.TestCase):
    def test_public_failure_restores_exact_predecessor_route_and_records_rollback(self):
        import section_release
        from contextlib import ExitStack
        fixture = SectionReleaseContractTest()
        fixture.setUp()
        candidate, previous = fixture.candidate(), fixture.previous
        original = (b'ServerName lists.life-sqrd.com\nProxyPass / http://127.0.0.1:43241/\n'
                    b'ProxyPassReverse / http://127.0.0.1:43241/\n')
        changed = original.replace(b':43241/', b':43240/')
        backup = {'PGHOST_HELPER': '127.0.0.1', 'PGDATABASE': 'lists_service',
                  'PGUSER_BACKUP': 'backup', 'PGPASSWORD_BACKUP': 'unit'}
        receipt = {'port': 43240, 'previousPort': 43241, 'retainedIngress': 'life2-lists-aaaaaaaaaaaa_ingress',
                   'aliasVersion': '7', 'backupFile': 'unit.dump', 'backupSha256': '0' * 64}
        with tempfile.TemporaryDirectory() as directory:
            app = pathlib.Path(directory)
            shared = app / 'shared'
            release = app / 'releases' / candidate['revision']
            release.mkdir(parents=True)
            (release / 'release.json').write_text(json.dumps(candidate))
            (release / 'apache-before.conf').write_bytes(original)
            compose = section_release.host.render_compose(image=candidate['image'],
                runtime_env=str(section_release.host.APP_ROOT / 'shared/runtime.env'),
                migration_env=str(section_release.host.APP_ROOT / 'shared/migration.env'),
                port=43240, ingress_network=receipt['retainedIngress'], relationship_writes=True)
            # Keep the canonical env paths while isolating all receipt writes.
            (release / 'compose.generated.json').write_text(json.dumps(compose))
            with ExitStack() as stack:
                stack.enter_context(patch.object(section_release.host, 'APP_ROOT', app))
                stack.enter_context(patch.object(section_release.host, '_protected_directory'))
                stack.enter_context(patch.object(section_release.host, 'render_compose', return_value=compose))
                stack.enter_context(patch.object(section_release.host, '_trusted_file'))
                stack.enter_context(patch.object(section_release, 'protected_context', return_value=(
                    pathlib.Path('/srv/apps/life2-lists/shared'), {}, {}, backup)))
                stack.enter_context(patch.object(section_release, 'verified_receipt', return_value=receipt))
                stack.enter_context(patch.object(section_release, 'inspect_predecessor', return_value=(
                    previous, receipt['retainedIngress'], 43241, 43240, original, changed)))
                stack.enter_context(patch.object(section_release.host, '_alias_version', return_value='7'))
                stack.enter_context(patch.object(section_release, 'verify_running'))
                stack.enter_context(patch.object(section_release, 'load_token', return_value='fresh-unit-token'))
                stack.enter_context(patch.object(section_release, 'read_only_acceptance', return_value={'acceptanceProfile': section_release.PROFILE}))
                stack.enter_context(patch.object(section_release.backup_restore, '_relationship_state', return_value={
                    'ledger': candidate['migrations'], 'guards': True}))
                ingress = stack.enter_context(patch.object(section_release, 'apply_ingress'))
                wait = stack.enter_context(patch.object(section_release, 'wait_for', side_effect=[ValueError('public gate failed'), None]))
                with self.assertRaisesRegex(ValueError, 'public gate failed'):
                    section_release.activate(candidate['revision'])
                self.assertEqual([call.args[0] for call in ingress.call_args_list], [changed, original])
                self.assertEqual(wait.call_count, 2)
            rollback = json.loads((release / 'rollback.json').read_text())
            self.assertEqual(rollback['status'], 'predecessor-restored')
            self.assertEqual(rollback['revision'], previous['revision'])
            self.assertFalse(rollback['liveMigrationsApplied'])
            self.assertFalse((release / 'activation.json').exists())


class SectionCleanupLedgerReceiptTest(unittest.TestCase):
    def test_receipt_requires_hash_bound_exact_scratch_absence_ledger(self):
        import hashlib
        import section_release
        from datetime import datetime, timezone
        fixture = SectionReleaseContractTest()
        fixture.setUp()
        candidate = fixture.candidate()
        with tempfile.TemporaryDirectory() as directory:
            app = pathlib.Path(directory)
            release = app / 'release'
            backups = app / 'backups'
            release.mkdir(); backups.mkdir()
            name = candidate['revision'] + '-sections-20261224T180000000000Z.dump'
            backup = backups / name
            backup.write_bytes(b'PGDMPunit')
            ledger = backups / (name + '.restore.jsonl')
            events = [{'schemaVersion': 1, 'scratchDatabase': 'lists_restore_' + 'a' * 16, 'status': status}
                      for status in ('planned', 'created', 'absence-verified')]
            ledger.write_text(''.join(json.dumps(event) + '\n' for event in events))
            receipt = {'status': 'sections-candidate-validated',
                **{key: candidate[key] for key in ('revision', 'image', 'predecessor', 'migrations')},
                'schemaTableCount': 10, 'relationshipWrites': True, 'restoreRehearsed': True,
                'migrationReplayVerified': True, 'relationshipFactsPreserved': True, 'scratchCleanupReadback': True,
                'smoke': {'acceptanceProfile': section_release.PROFILE},
                'validatedAt': datetime.now(timezone.utc).isoformat(), 'backupFile': name,
                'backupSha256': hashlib.sha256(backup.read_bytes()).hexdigest(),
                'restoreLedgerFile': ledger.name, 'restoreLedgerSha256': hashlib.sha256(ledger.read_bytes()).hexdigest()}
            receipt_path = release / 'sections-rehearsal.json'
            receipt_path.write_text(json.dumps(receipt))
            with patch.object(section_release.host, 'APP_ROOT', app), patch.object(section_release.host, '_trusted_file'):
                self.assertEqual(section_release.verified_receipt(release, candidate), receipt)
                events[-1]['status'] = 'cleanup-blocked'
                ledger.write_text(''.join(json.dumps(event) + '\n' for event in events))
                with self.assertRaisesRegex(ValueError, 'checksum'):
                    section_release.verified_receipt(release, candidate)
                receipt['restoreLedgerSha256'] = hashlib.sha256(ledger.read_bytes()).hexdigest()
                receipt_path.write_text(json.dumps(receipt))
                with self.assertRaisesRegex(ValueError, 'absence'):
                    section_release.verified_receipt(release, candidate)
