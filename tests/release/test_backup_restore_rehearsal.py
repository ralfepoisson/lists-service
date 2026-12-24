"""Unit isolation for the restored-database rehearsal callback and cleanup."""
import pathlib
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / 'deploy/ec2'))
import backup_restore


class RehearsalTest(unittest.TestCase):
    def test_failed_rehearsal_blocks_completion_and_drops_only_the_scratch_database(self):
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            for name in ('pg_dump', 'pg_restore', 'createdb', 'dropdb', 'psql'):
                path = root / name
                path.touch()
                path.chmod(0o700)
            calls = []
            def run(binary, arguments, **kwargs):
                calls.append((binary.name, arguments))
                if binary.name == 'pg_dump':
                    import os
                    os.write(kwargs['stdout'], b'PGDMPtest')
                return SimpleNamespace(stdout=b'0\n')
            def rehearse(database):
                self.assertTrue(database.startswith('lists_restore_'))
                raise RuntimeError('rehearsal rejected')
            with patch.object(backup_restore, '_run', side_effect=run), patch.object(
                backup_restore, '_counts', return_value=(2, 3)
            ), patch.object(backup_restore, '_public_table_count', return_value=3):
                with self.assertRaisesRegex(RuntimeError, 'rehearsal rejected'):
                    backup_restore.perform_backup_restore(
                        host='127.0.0.1', port=5432, database='lists_service',
                        backup_user='backup', backup_password='unit', restore_user='restore',
                        restore_password='unit', backup_path=root / 'backup.dump', bin_dir=root,
                        rehearsal=rehearse,
                    )
            self.assertEqual(calls[-2][0], 'dropdb')
            self.assertTrue(calls[-2][1][-1].startswith('lists_restore_'))
            self.assertNotEqual(calls[-2][1][-1], 'lists_service')
            self.assertEqual(calls[-1][0], 'psql')
            self.assertIn(calls[-2][1][-1], calls[-1][1][-1])
            self.assertIn('FROM pg_database', calls[-1][1][-1])
            self.assertEqual(calls[-1][1][calls[-1][1].index('-d') + 1], 'postgres')

    def test_failed_drop_preserves_exact_scratch_identity_in_private_recovery_ledger(self):
        import json
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            for name in ('pg_dump', 'pg_restore', 'createdb', 'dropdb', 'psql'):
                path = root / name
                path.touch()
                path.chmod(0o700)
            created = []
            def run(binary, arguments, **kwargs):
                if binary.name == 'pg_dump':
                    import os
                    os.write(kwargs['stdout'], b'PGDMPtest')
                if binary.name == 'createdb':
                    created.append(arguments[0])
                if binary.name == 'dropdb':
                    raise backup_restore.BackupRestoreError('unit drop denied')
                return SimpleNamespace(stdout=b'0\n')
            with patch.object(backup_restore, '_run', side_effect=run), patch.object(
                backup_restore, '_counts', return_value=(2, 3)
            ), patch.object(backup_restore, '_public_table_count', return_value=3):
                with self.assertRaisesRegex(backup_restore.BackupRestoreError, 'unit drop denied'):
                    backup_restore.perform_backup_restore(host='127.0.0.1', port=5432,
                        database='lists_service', backup_user='backup', backup_password='never-log-backup',
                        restore_user='restore', restore_password='never-log-restore',
                        backup_path=root / 'backup.dump', bin_dir=root)
            ledger = root / 'backup.dump.restore.jsonl'
            self.assertEqual(ledger.stat().st_mode & 0o777, 0o600)
            events = [json.loads(line) for line in ledger.read_text().splitlines()]
            self.assertEqual([event['status'] for event in events], ['planned', 'created', 'cleanup-blocked'])
            self.assertEqual({event['scratchDatabase'] for event in events}, set(created))
            self.assertRegex(created[0], r'^lists_restore_[a-f0-9]{16}$')
            self.assertNotIn('never-log-', ledger.read_text())

    def test_partial_ledger_writes_are_completed_before_fsync(self):
        import json
        import os
        original_write = os.write
        writes = []
        def short_write(fd, data):
            part = data[:max(1, len(data) // 2)]
            writes.append(len(part))
            return original_write(fd, part)
        with tempfile.TemporaryDirectory() as directory:
            ledger = pathlib.Path(directory) / 'backup.dump.restore.jsonl'
            with patch.object(backup_restore.os, 'write', side_effect=short_write):
                backup_restore._restore_ledger_event(ledger, 'lists_restore_' + 'a' * 16, 'planned', create=True)
            self.assertGreater(len(writes), 1)
            self.assertEqual(json.loads(ledger.read_text()), {'schemaVersion': 1,
                'scratchDatabase': 'lists_restore_' + 'a' * 16, 'status': 'planned'})

    def test_zero_progress_ledger_write_blocks_database_creation(self):
        import os
        original_write = os.write
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            for name in ('pg_dump', 'pg_restore', 'createdb', 'dropdb', 'psql'):
                path = root / name
                path.touch(); path.chmod(0o700)
            created = []
            def run(binary, arguments, **kwargs):
                if binary.name == 'pg_dump': original_write(kwargs['stdout'], b'PGDMPtest')
                if binary.name == 'createdb': created.append(arguments[0])
                return SimpleNamespace(stdout=b'0\n')
            with patch.object(backup_restore, '_run', side_effect=run), patch.object(backup_restore.os, 'write', return_value=0):
                with self.assertRaisesRegex(backup_restore.BackupRestoreError, 'ledger write'):
                    backup_restore.perform_backup_restore(host='127.0.0.1', port=5432,
                        database='lists_service', backup_user='backup', backup_password='unit',
                        restore_user='restore', restore_password='unit', backup_path=root / 'backup.dump', bin_dir=root)
            self.assertEqual(created, [])
