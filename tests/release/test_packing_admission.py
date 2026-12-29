"""Contract coverage for the protected Packing release and retained Sections routes."""

import json
import pathlib
import sys
import unittest
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'deploy' / 'ec2'))

import host_candidate
import packing_release
import packing_successor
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

    def test_same_schema_successor_pins_the_running_packing_baseline(self):
        image = release_contract.IMAGE_PREFIX + 'e' * 64
        migrations = ROOT / 'migrations'
        candidate = release_contract.build_packing_successor_manifest(
            revision='e' * 40, image=image, migrations_dir=migrations, predecessor=self.packing)
        self.assertEqual(candidate['version'], '0.17.2')
        self.assertEqual(candidate['migrations'], self.packing['migrations'])
        self.assertEqual(candidate['predecessor'], {
            key: self.packing[key] for key in ('version', 'revision', 'image')
        })
        self.assertEqual(release_contract.parse_manifest(json.dumps(candidate)), candidate)
        with self.assertRaises(ValueError):
            release_contract.build_packing_successor_manifest(
                revision='e' * 40, image=image, migrations_dir=migrations, predecessor=self.sections)
        drifted = {**self.packing, 'migrations': {
            **self.packing['migrations'], '010_packing_lists.sql': '0' * 64,
        }}
        with self.assertRaises(ValueError):
            release_contract.build_packing_successor_manifest(
                revision='e' * 40, image=image, migrations_dir=migrations, predecessor=drifted)

    def test_packing_successor_route_preserves_only_the_retained_lists_vhost(self):
        route = (b'<VirtualHost *:8080>\nServerName lists.life-sqrd.com\n'
                 b'ProxyPass / http://127.0.0.1:43242/\n'
                 b'ProxyPassReverse / http://127.0.0.1:43242/\n</VirtualHost>\n')
        self.assertEqual(packing_release.render_successor_ingress(route),
                         route.replace(b':43242/', b':43243/'))
        for wrong in (
            route + route,
            route.replace(b':43242/', b':43240/'),
            route.replace(b'ProxyPassReverse /', b'ProxyPassReverse /other'),
            route + b'ProxyPass / http://127.0.0.1:43242/\n',
            route.replace(b'lists.life-sqrd.com', b'other.life-sqrd.com'),
        ):
            with self.assertRaises(ValueError):
                packing_release.render_successor_ingress(wrong)


    def test_packing_successor_compose_binds_loopback_and_cannot_run_migrations(self):
        manifest = release_contract.build_packing_successor_manifest(
            revision='e' * 40, image=release_contract.IMAGE_PREFIX + 'e' * 64,
            migrations_dir=ROOT / 'migrations', predecessor=self.packing)
        network = 'life2-lists-' + self.packing['revision'][:12] + '_ingress'
        config = packing_successor.api_compose(host_candidate.APP_ROOT / 'shared', manifest, network)
        self.assertEqual(list(config['services']), ['api'])
        self.assertEqual(config['services']['api']['ports'], ['127.0.0.1:43243:3000'])
        self.assertEqual(config['services']['api']['image'], manifest['image'])
        self.assertEqual(config['networks']['ingress'], {'external': True, 'name': network})


    def test_selecting_rollback_does_not_depend_on_the_failed_candidate(self):
        previous = {"version": "0.16.0", "revision": "a" * 40}
        candidate = {"version": "0.17.2", "revision": "b" * 40}
        with patch.object(packing_successor, "verify_version") as passive:
            passive.side_effect = lambda _, manifest: (
                self.fail("rollback queried the failed candidate") if manifest["version"] == candidate["version"] else None
            )
            with patch.object(packing_successor, "apply_ingress") as apply:
                packing_successor.select_route(candidate, previous, b"candidate", b"original", rollback=True)
                apply.assert_called_once_with(b"original")
                passive.assert_called_once_with(packing_release.BASE, previous)
