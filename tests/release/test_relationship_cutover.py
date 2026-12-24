"""Unit checks for the Lists-only ingress hold and archive rollback choices."""

import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'deploy' / 'ec2'))
from relationship_cutover import held_apache_configuration


class RelationshipCutoverTest(unittest.TestCase):
    def setUp(self):
        self.site = (
            b'<VirtualHost *:80>\n'
            b'    ServerName lists.life-sqrd.com\n'
            b'    ProxyPass / http://127.0.0.1:43241/ connectiontimeout=5 timeout=30 retry=0\n'
            b'    ProxyPassReverse / http://127.0.0.1:43241/\n'
            b'</VirtualHost>\n'
        )

    def test_only_exact_lists_vhost_is_held_without_changing_its_target(self):
        result = held_apache_configuration(self.site, 43241)
        self.assertIn(b'RewriteRule ^ - [R=503,L]', result)
        self.assertEqual(result.count(b'http://127.0.0.1:43241/'), 2)
        self.assertEqual(result.count(b'ServerName lists.life-sqrd.com'), 1)
        for site in (self.site.replace(b'43241', b'43240', 1),
                     self.site.replace(b'lists.life-sqrd.com', b'calendar.life-sqrd.com'),
                     self.site + self.site, result):
            with self.subTest(site=site), self.assertRaises(ValueError):
                held_apache_configuration(site, 43241)
