import hashlib
import importlib.util
import os
import pathlib
import secrets
import subprocess
import sys
import tempfile
import unittest
from urllib.parse import urlsplit


ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "deploy" / "ec2"))
SPEC = importlib.util.spec_from_file_location(
    "backup_restore", ROOT / "deploy" / "ec2" / "backup_restore.py"
)
backup_restore = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(backup_restore)
import release_contract


@unittest.skipUnless(os.environ.get("LISTS_TEST_DATABASE_URL"), "disposable PostgreSQL required")
class RealPostgresBackupRestoreTest(unittest.TestCase):
    def test_dump_restores_in_an_isolated_database_and_compares_loop_counts(self):
        parsed = urlsplit(os.environ["LISTS_TEST_DATABASE_URL"])
        with tempfile.TemporaryDirectory() as directory:
            backup = pathlib.Path(directory) / "lists.dump"
            result = backup_restore.perform_backup_restore(
                host="127.0.0.1",
                port=parsed.port,
                database=parsed.path.lstrip("/"),
                backup_user=parsed.username,
                backup_password="",
                restore_user=parsed.username,
                restore_password="",
                backup_path=backup,
                bin_dir=pathlib.Path(os.environ["POSTGRES_BIN_DIR"]),
            )
            self.assertEqual(result["source_counts"], result["restored_counts"])
            self.assertEqual(len(result["source_counts"]), 2)
            # Ten existing Lists tables plus two account-scoped packing tables.
            self.assertEqual(result["schema_table_count"], 12)
            self.assertTrue(backup.read_bytes().startswith(b"PGDMP"))
            self.assertEqual(backup.stat().st_mode & 0o777, 0o600)

    def test_packing_successor_restore_preserves_templates_and_trips(self):
        parsed = urlsplit(os.environ["LISTS_TEST_DATABASE_URL"])
        self.assertEqual((parsed.scheme, parsed.hostname, parsed.username, parsed.path),
                         ("postgresql", "127.0.0.1", "lists_test", "/postgres"))
        self.assertIsNotNone(parsed.port)
        self.assertNotEqual(parsed.port, 5432)
        bin_dir = pathlib.Path(os.environ["POSTGRES_BIN_DIR"])
        migrations = {name: hashlib.sha256((ROOT / "migrations" / name).read_bytes()).hexdigest()
                      for name in release_contract.PACKING_MIGRATIONS}
        template_id = "00000000-0000-4000-8000-000000000017"

        def query(database, sql):
            return backup_restore._run(
                bin_dir / "psql", ["-XqAt", "-v", "ON_ERROR_STOP=1", "-d", database, "-c", sql],
                user=parsed.username, password="", host=parsed.hostname, port=parsed.port,
            ).stdout.strip()

        def apply_candidate(scratch):
            subprocess.run(
                ["node", str(ROOT / "dist" / "migrate.cjs")],
                cwd=ROOT, check=True, stdout=subprocess.DEVNULL,
                env={**os.environ, "DATABASE_URL": f"postgresql://{parsed.username}@127.0.0.1:{parsed.port}/{scratch}"},
            )

        try:
            query("postgres", f"""
                INSERT INTO packing_templates(account_id,id,name,categories)
                VALUES ('successor-fixture','{template_id}','Retained template','[]');
                INSERT INTO packing_trips(account_id,id,name,template_id,template_revision,template_name,categories,
                                          creation_key,creation_request_sha256)
                VALUES ('successor-fixture','{template_id}','Retained trip','{template_id}',1,'Retained template','[]',
                        '{template_id}',repeat('0',64));
            """)
            with tempfile.TemporaryDirectory() as directory:
                inputs = dict(host=parsed.hostname, port=parsed.port, database="postgres",
                              backup_user=parsed.username, backup_password="",
                              restore_user=parsed.username, restore_password="", bin_dir=bin_dir)
                evidence = backup_restore.perform_packing_successor_rehearsal(
                    migrations=migrations, apply_migrations=[apply_candidate, apply_candidate],
                    backup_path=pathlib.Path(directory) / "same-schema.dump", **inputs,
                )
                self.assertTrue(evidence["packingFactsPreserved"])
                self.assertTrue(evidence["scratch_cleanup_verified"])

                def change_trip(scratch):
                    query(scratch, f"UPDATE packing_trips SET name='Corrupted' WHERE id='{template_id}'")

                with self.assertRaisesRegex(backup_restore.BackupRestoreError, "changed existing Lists data"):
                    backup_restore.perform_packing_successor_rehearsal(
                        migrations=migrations, apply_migrations=[change_trip],
                        backup_path=pathlib.Path(directory) / "corruption-control.dump", **inputs,
                    )
                self.assertEqual(query("postgres", f"SELECT name FROM packing_trips WHERE id='{template_id}'"),
                                 b"Retained trip")
                self.assertEqual(query("postgres", "SELECT count(*) FROM pg_database WHERE datname LIKE 'lists_restore_%'"),
                                 b"0")
        finally:
            query("postgres", f"DELETE FROM packing_trips WHERE account_id='successor-fixture' AND id='{template_id}'; "
                  f"DELETE FROM packing_templates WHERE account_id='successor-fixture' AND id='{template_id}';")
            self.assertEqual(query("postgres", f"SELECT count(*) FROM packing_templates WHERE id='{template_id}'"), b"0")

    def test_empty_pre_migration_database_can_be_backed_up_and_restored(self):
        parsed = urlsplit(os.environ["LISTS_TEST_DATABASE_URL"])
        bin_dir = pathlib.Path(os.environ["POSTGRES_BIN_DIR"])
        common = ["-h", "127.0.0.1", "-p", str(parsed.port), "-U", parsed.username]
        subprocess.run([str(bin_dir / "createdb"), *common, "lists_empty_test"], check=True)
        try:
            with tempfile.TemporaryDirectory() as directory:
                result = backup_restore.perform_backup_restore(
                    host="127.0.0.1", port=parsed.port, database="lists_empty_test",
                    backup_user=parsed.username, backup_password="",
                    restore_user=parsed.username, restore_password="",
                    backup_path=pathlib.Path(directory) / "empty.dump", bin_dir=bin_dir,
                )
                self.assertEqual(result["source_counts"], (None, None))
                self.assertEqual(result["source_counts"], result["restored_counts"])
                self.assertEqual(result["schema_table_count"], 0)
        finally:
            subprocess.run([str(bin_dir / "dropdb"), *common, "lists_empty_test"], check=True)


    def test_exact_predecessor_dump_migrates_twice_only_in_the_disposable_restore(self):
        parsed = urlsplit(os.environ["LISTS_TEST_DATABASE_URL"])
        self.assertEqual((parsed.scheme, parsed.hostname, parsed.username, parsed.path),
                         ("postgresql", "127.0.0.1", "lists_test", "/postgres"))
        self.assertIsNotNone(parsed.port)
        self.assertNotEqual(parsed.port, 5432)
        bin_dir = pathlib.Path(os.environ["POSTGRES_BIN_DIR"])
        base = ["-h", parsed.hostname, "-p", str(parsed.port), "-U", parsed.username]
        key = secrets.token_hex(6)
        database, reader, restorer = (f"lists_{purpose}_{key}" for purpose in ("baseline", "backup", "restore_role"))
        scratch_databases = set()

        def query(db, sql):
            return subprocess.check_output(
                [str(bin_dir / "psql"), *base, "-XqAt", "-v", "ON_ERROR_STOP=1", "-d", db, "-c", sql],
                text=True).strip()

        query("postgres", f"CREATE ROLE {reader} LOGIN; CREATE ROLE {restorer} LOGIN CREATEDB;")
        try:
            subprocess.run([str(bin_dir / "createdb"), *base, database], check=True)
            pred_names = release_contract.UPGRADE_MIGRATIONS
            migrations = {name: hashlib.sha256((ROOT / "migrations" / name).read_bytes()).hexdigest()
                          for name in release_contract.RELATIONSHIP_MIGRATIONS}
            predecessor = {name: migrations[name] for name in pred_names}
            query(database, "CREATE TABLE lists_schema_migrations (name text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now(), sha256 char(64))")
            for name in pred_names:
                subprocess.run([str(bin_dir / "psql"), *base, "-Xq", "-v", "ON_ERROR_STOP=1",
                                "-d", database, "-f", str(ROOT / "migrations" / name)], check=True)
                query(database, f"INSERT INTO lists_schema_migrations(name,sha256) VALUES ('{name}','{migrations[name]}')")
            query(database, """
                INSERT INTO loops(id,account_id,title,outcome,status,created_by_sub,updated_by_sub,created_at,updated_at)
                VALUES ('00000000-0000-4000-8000-000000000001','fixture','Original Loop','Retain facts','open','fixture','fixture',now(),now());
                INSERT INTO loop_related_records(loop_id,record_kind,record_id,label,ordinal)
                VALUES ('00000000-0000-4000-8000-000000000001','task','id-1','Original label',2);
                INSERT INTO lists_tags(id,account_id,name,normalized_name)
                VALUES ('00000000-0000-4000-8000-000000000002','fixture','Original tag','original tag');
                INSERT INTO lists_tag_assignments(account_id,tag_id,entity_kind,provider,entity_id)
                VALUES ('fixture','00000000-0000-4000-8000-000000000002','loop','lists','00000000-0000-4000-8000-000000000001');
            """)
            query(database, f"GRANT SELECT ON ALL TABLES IN SCHEMA public TO {reader}; GRANT USAGE,SELECT ON ALL SEQUENCES IN SCHEMA public TO {reader};")

            def migrate(scratch):
                self.assertRegex(scratch, r"^lists_restore_[a-f0-9]{16}$")
                scratch_databases.add(scratch)
                # Exercise the historical relationship admission with its exact migration set.
                # The candidate CLI now also applies Packing Lists, so it is exercised
                # independently by the bundled-CLI migration integration test.
                for name in release_contract.RELATIONSHIP_MIGRATIONS[len(pred_names):]:
                    if query(scratch, f"SELECT sha256 FROM lists_schema_migrations WHERE name='{name}'"):
                        continue
                    migration_sql = (ROOT / "migrations" / name).read_text()
                    subprocess.run(
                        [str(bin_dir / "psql"), "-h", parsed.hostname, "-p", str(parsed.port),
                         "-U", restorer, "-d", scratch, "-Xq", "-v", "ON_ERROR_STOP=1",
                         "--single-transaction", "-f", "-"], check=True, text=True,
                        input=migration_sql + f"\nINSERT INTO lists_schema_migrations(name,sha256) VALUES ('{name}','{migrations[name]}');\n",
                    )

            with tempfile.TemporaryDirectory() as path:
                evidence = backup_restore.perform_relationship_rehearsal(
                    predecessor=predecessor, successor=migrations, apply_migrations=migrate,
                    host=parsed.hostname, port=parsed.port, database=database,
                    backup_user=reader, backup_password="", restore_user=restorer, restore_password="",
                    backup_path=pathlib.Path(path) / "predecessor.dump", bin_dir=bin_dir,
                )
                self.assertEqual(evidence["preMigrationRollback"], "predecessor")
                self.assertEqual(evidence["postMigrationRollback"], "successor-paused")
                self.assertTrue(evidence["relationshipFactsPreserved"])
                self.assertTrue(evidence["migrationReplayVerified"])
                self.assertRegex(evidence["sha256"], r"^[a-f0-9]{64}$")
            self.assertEqual(len(scratch_databases), 1)
            for scratch in scratch_databases:
                self.assertEqual(query("postgres", f"SELECT count(*) FROM pg_database WHERE datname='{scratch}'"), "0")
            self.assertEqual(query(database, "SELECT count(*) FROM lists_schema_migrations"), "7")
            self.assertEqual(query(database, "SELECT label FROM loop_related_records"), "Original label")
            self.assertEqual(query(database, "SELECT count(*) FROM lists_tag_assignments"), "1")
        finally:
            subprocess.run([str(bin_dir / "dropdb"), *base, "--if-exists", database], check=True)
            self.assertEqual(query("postgres", f"SELECT count(*) FROM pg_database WHERE datname='{database}'"), "0")
            query("postgres", f"DROP ROLE {reader}; DROP ROLE {restorer};")


if __name__ == "__main__":
    unittest.main()
