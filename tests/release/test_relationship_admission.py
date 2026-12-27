"""Unit gates for the separately admitted Lists relationship release."""
import json
import pathlib
import sys
import unittest
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'deploy' / 'ec2'))
import backup_restore
import host_candidate
import release_contract


class RelationshipAdmissionTest(unittest.TestCase):
    def setUp(self):
        image = release_contract.IMAGE_PREFIX
        self.old = release_contract.build_upgrade_manifest(
            revision='a' * 40, image=image + 'b' * 64, migrations_dir=ROOT / 'migrations')
        self.new = release_contract.build_relationship_manifest(
            revision='c' * 40, image=image + 'd' * 64, migrations_dir=ROOT / 'migrations',
            predecessor=self.old)

    def test_exact_predecessor_and_successor_bind_revision_images_and_all_migrations(self):
        self.assertEqual(self.new['version'], '0.13.0')
        self.assertEqual(self.new['schemaVersion'], 3)
        self.assertEqual(set(self.new['migrations']), {p.name for p in (ROOT / 'migrations').glob('00[1-9]_*.sql')})
        self.assertNotIn('010_packing_lists.sql', self.new['migrations'])
        self.assertEqual(self.new, release_contract.parse_manifest(json.dumps(self.new)))
        self.assertEqual(host_candidate.verify_relationship_predecessor(
            self.new, self.old, {'version': self.old['version'], 'revision': self.old['revision']}), 8)
        for altered in ({'image': self.new['image']}, {'revision': 'e' * 40},
                        {'version': '0.12.1'}, {'migrations': {**self.old['migrations'], '007_loop_mutation_versions.sql': 'f' * 64}}):
            with self.subTest(altered=altered), self.assertRaises((ValueError, host_candidate.CandidateFailure)):
                host_candidate.verify_relationship_predecessor(
                    self.new, {**self.old, **altered}, {'version': self.old['version'], 'revision': self.old['revision']})

    def test_partial_or_ambiguous_migration_cannot_authorize_predecessor_reselection(self):
        prior, target = self.old['migrations'], self.new['migrations']
        self.assertEqual(backup_restore.relationship_rollback_mode(prior, False, prior, target), 'predecessor')
        self.assertEqual(backup_restore.relationship_rollback_mode(target, True, prior, target), 'successor-paused')
        partial = {**prior, '008_loop_reference_retention.sql': target['008_loop_reference_retention.sql']}
        for invalid, guards in ((partial, True), (prior, True), (target, False), ({}, False)):
            with self.subTest(guards=guards, migrations=invalid.keys()), self.assertRaises(backup_restore.BackupRestoreError):
                backup_restore.relationship_rollback_mode(invalid, guards, prior, target)

    def test_paused_candidate_uses_the_same_immutable_image_for_migration_and_reads(self):
        compose = host_candidate.render_compose(
            image=self.new['image'], runtime_env='/srv/apps/life2-lists/shared/runtime.env',
            migration_env='/srv/apps/life2-lists/shared/migration.env', port=43241,
            ingress_network='life2-lists-aaaaaaaaaaaa_ingress', relationship_writes=False,
        )
        self.assertEqual(compose['services']['api']['image'], self.new['image'])
        self.assertEqual(compose['services']['migrate']['image'], self.new['image'])
        self.assertEqual(compose['services']['api']['environment'], {'LISTS_RELATIONSHIP_ARCHIVE_WRITES': 'false'})
        self.assertEqual(compose['services']['migrate']['networks'], ['postgresql'])
        self.assertEqual(compose['services']['api']['ports'], ['127.0.0.1:43241:3000'])
        self.assertEqual(compose['networks']['ingress']['name'], 'life2-lists-aaaaaaaaaaaa_ingress')

    def test_scratch_only_compose_reserves_no_runtime_port(self):
        compose = host_candidate.render_compose(
            image=self.new['image'], runtime_env='/srv/apps/life2-lists/shared/runtime.env',
            migration_env='/srv/apps/life2-lists/shared/migration.env', port=None,
            ingress_network='life2-lists-aaaaaaaaaaaa_ingress', relationship_writes=False,
        )
        self.assertNotIn('ports', compose['services']['api'])
        self.assertEqual(compose['services']['api']['environment'], {'LISTS_RELATIONSHIP_ARCHIVE_WRITES': 'false'})

    def test_generic_stage_rejects_relationship_release_before_any_host_operation(self):
        with patch.object(host_candidate, '_require_installed_tools'), patch.object(host_candidate, '_snapshot_manifest', return_value=(self.new, b'')), patch.object(host_candidate, '_run') as command:
            with self.assertRaises(host_candidate.CandidateFailure):
                host_candidate.stage_candidate(pathlib.Path('/unused'))
            command.assert_not_called()
