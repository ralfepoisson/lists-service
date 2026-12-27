"""Contract coverage for the protected Packing release and retained Sections routes."""

import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'deploy' / 'ec2'))

import host_candidate
import packing_release
import release_contract


class PackingAdmissionTest(unittest.TestCase):
    def setUp(self):
        image = release_contract.IMAGE_PREFIX
        migrations = ROOT / 'migrations'
        baseline = release_contract.build_upgrade_manifest(
            revision='a' * 40, image=image + 'a' * 64, migrations_dir=migrations)
        relationship = release_contract.build_relationship_manifest(
            revision='b' * 40, image=image + 'b' * 64, migrations_dir=migrations,
            predecessor=baseline)
        self.sections = release_contract.build_section_manifest(
            revision='c' * 40, image=image + 'c' * 64, migrations_dir=migrations,
            predecessor=relationship)
        self.packing = release_contract.build_packing_manifest(
            revision='d' * 40, image=image + 'd' * 64, migrations_dir=migrations,
            predecessor=self.sections)

    def test_exact_sections_predecessor_and_retained_checksums(self):
        packing_release.verify_predecessor(self.packing, self.sections, self.sections)
        for previous, running in (
            (self.sections, {**self.sections, 'revision': 'e' * 40}),
            ({**self.sections, 'migrations': {
                **self.sections['migrations'], '001_loops.sql': '0' * 64,
            }}, self.sections),
        ):
            with self.assertRaises(ValueError):
                packing_release.verify_predecessor(self.packing, previous, running)

    def test_migration_state_requires_exact_ledger_guards_and_table_counts(self):
        def state(ledger):
            return {'ledger': ledger, 'guards': True}

        for ledger, count, pending in (
            (self.sections['migrations'], 10, True),
            (self.packing['migrations'], 12, False),
        ):
            self.assertEqual(packing_release.migration_pending(
                self.packing, self.sections, state(ledger), count), pending)
            for unsafe, tables in ((state(ledger), count + 1),
                                   ({**state(ledger), 'guards': False}, count),
                                   (state({**ledger, 'other.sql': '0' * 64}), count)):
                with self.assertRaises(ValueError):
                    packing_release.migration_pending(self.packing, self.sections, unsafe, tables)

    def test_packing_route_requires_the_verified_sections_port_and_two_targets(self):
        route = b'ServerName lists.life-sqrd.com\nProxyPass / http://127.0.0.1:43240/\nProxyPassReverse / http://127.0.0.1:43240/\n'
        self.assertEqual(packing_release.render_ingress(route, 43240),
                         route.replace(b':43240/', b':43242/'))
        for original, port in ((route, 43241), (route, 2222), (route + route, 43240),
                               (route.replace(b'ProxyPassReverse / http', b'ProxyPassReverse / https'), 43240)):
            with self.assertRaises(ValueError):
                packing_release.render_ingress(original, port)
        with self.assertRaises(ValueError):
            host_candidate.render_ingress_upgrade(route, packing_release.PORT)
