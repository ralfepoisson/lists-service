#!/usr/bin/env python3
"""Create and restore-test a Lists PostgreSQL archive before a migration."""

import argparse
import hashlib
import json
import os
import pathlib
import secrets
import stat
import subprocess

from release_contract import PACKING_MIGRATIONS, RELATIONSHIP_MIGRATIONS, load_protected_env


class BackupRestoreError(Exception):
    pass


def _run(binary, arguments, *, user, password, host, port, stdout=subprocess.PIPE):
    environment = {
        **os.environ,
        "PGPASSWORD": password,
        "PGCONNECT_TIMEOUT": "10",
    }
    command = [str(binary), "-h", host, "-p", str(port), "-U", user, *arguments]
    try:
        return subprocess.run(
            command, env=environment, stdout=stdout, stderr=subprocess.PIPE,
            check=True, timeout=120,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise BackupRestoreError("PostgreSQL backup or restore gate failed") from exc


def _counts(bin_dir, *, host, port, database, user, password):
    table_presence = _run(
        bin_dir / "psql", [
            "-X", "-A", "-t", "-d", database, "-c",
            "SELECT (to_regclass('public.loops') IS NOT NULL)::int || ',' || "
            "(to_regclass('public.loop_related_records') IS NOT NULL)::int",
        ],
        user=user, password=password, host=host, port=port,
    ).stdout.decode("ascii").strip()
    if table_presence == "0,0":
        return (None, None)
    if table_presence != "1,1":
        raise BackupRestoreError("Lists schema is partially present")
    query = (
        "SELECT (SELECT count(*) FROM loops)::text || ',' || "
        "(SELECT count(*) FROM loop_related_records)::text"
    )
    result = _run(
        bin_dir / "psql", ["-X", "-A", "-t", "-d", database, "-c", query],
        user=user, password=password, host=host, port=port,
    )
    try:
        values = tuple(int(value) for value in result.stdout.decode("ascii").strip().split(","))
    except (UnicodeDecodeError, ValueError) as exc:
        raise BackupRestoreError("PostgreSQL row-count verification failed") from exc
    if len(values) != 2 or any(value < 0 for value in values):
        raise BackupRestoreError("PostgreSQL row-count verification failed")
    return values


def _public_table_count(bin_dir, *, host, port, database, user, password):
    result = _run(
        bin_dir / "psql", [
            "-X", "-A", "-t", "-d", database, "-c",
            "SELECT count(*) FROM pg_catalog.pg_tables WHERE schemaname = 'public'",
        ],
        user=user, password=password, host=host, port=port,
    )
    try:
        return int(result.stdout.decode("ascii").strip())
    except (UnicodeDecodeError, ValueError) as exc:
        raise BackupRestoreError("PostgreSQL schema count verification failed") from exc



def _restore_ledger_event(path, scratch, status, *, create=False):
    flags = os.O_WRONLY | os.O_NOFOLLOW | (os.O_CREAT | os.O_EXCL if create else os.O_APPEND)
    fd = os.open(path, flags, 0o600)
    try:
        metadata = os.fstat(fd)
        if (not stat.S_ISREG(metadata.st_mode) or metadata.st_uid != os.geteuid()
            or metadata.st_nlink != 1 or stat.S_IMODE(metadata.st_mode) != 0o600):
            raise BackupRestoreError("scratch restore ledger metadata is unsafe")
        event = {"schemaVersion": 1, "scratchDatabase": scratch, "status": status}
        remaining = memoryview((json.dumps(event, separators=(",", ":")) + "\n").encode())
        while remaining:
            written = os.write(fd, remaining)
            if written <= 0:
                raise BackupRestoreError("scratch restore ledger write made no progress")
            remaining = remaining[written:]
        os.fsync(fd)
    finally:
        os.close(fd)


def perform_backup_restore(
    *, host, port, database, backup_user, backup_password, restore_user,
    restore_password, backup_path, bin_dir, rehearsal=None,
):
    """Run a real dump, archive check, restore to a unique database, and row comparison."""
    if host != "127.0.0.1" or not 1 <= int(port) <= 65535:
        raise BackupRestoreError("backup must use PostgreSQL loopback")
    if not database or not backup_user or not restore_user:
        raise BackupRestoreError("backup identities are incomplete")
    backup_path = pathlib.Path(backup_path)
    bin_dir = pathlib.Path(bin_dir)
    for name in ("pg_dump", "pg_restore", "createdb", "dropdb", "psql"):
        if not (bin_dir / name).is_file() or not os.access(bin_dir / name, os.X_OK):
            raise BackupRestoreError("required PostgreSQL client is unavailable")
    directory = backup_path.parent.lstat()
    if not stat.S_ISDIR(directory.st_mode) or stat.S_IMODE(directory.st_mode) & 0o007:
        raise BackupRestoreError("backup directory is not private")
    fd = os.open(backup_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        _run(
            bin_dir / "pg_dump", ["-Fc", "-d", database], user=backup_user,
            password=backup_password, host=host, port=port, stdout=fd,
        )
        os.fsync(fd)
    finally:
        os.close(fd)
    with backup_path.open("rb") as archive:
        if archive.read(5) != b"PGDMP":
            raise BackupRestoreError("PostgreSQL archive header is invalid")
    _run(
        bin_dir / "pg_restore", ["--list", str(backup_path)], user=backup_user,
        password=backup_password, host=host, port=port,
    )
    scratch = "lists_restore_" + secrets.token_hex(8)
    ledger_path = pathlib.Path(str(backup_path) + ".restore.jsonl")
    _restore_ledger_event(ledger_path, scratch, "planned", create=True)
    created = False
    try:
        _run(
            bin_dir / "createdb", [scratch], user=restore_user,
            password=restore_password, host=host, port=port,
        )
        created = True
        _restore_ledger_event(ledger_path, scratch, "created")
        _run(
            bin_dir / "pg_restore",
            ["--exit-on-error", "--no-owner", "--no-acl", "-d", scratch, str(backup_path)],
            user=restore_user, password=restore_password, host=host, port=port,
        )
        source_counts = _counts(
            bin_dir, host=host, port=port, database=database,
            user=backup_user, password=backup_password,
        )
        restored_counts = _counts(
            bin_dir, host=host, port=port, database=scratch,
            user=restore_user, password=restore_password,
        )
        if source_counts != restored_counts:
            raise BackupRestoreError("restored Lists row counts differ from the source")
        source_tables = _public_table_count(
            bin_dir, host=host, port=port, database=database,
            user=backup_user, password=backup_password,
        )
        restored_tables = _public_table_count(
            bin_dir, host=host, port=port, database=scratch,
            user=restore_user, password=restore_password,
        )
        if source_tables != restored_tables:
            raise BackupRestoreError("restored Lists schema differs from the source")
        if rehearsal is not None:
            rehearsal(scratch)
    finally:
        if created:
            try:
                _run(
                    bin_dir / "dropdb", ["--if-exists", scratch], user=restore_user,
                    password=restore_password, host=host, port=port,
                )
                absent = _run(
                    bin_dir / "psql", ["-XqAt", "-v", "ON_ERROR_STOP=1", "-d", "postgres", "-c",
                        "SELECT count(*) FROM pg_database WHERE datname='" + scratch + "'"],
                    user=restore_user, password=restore_password, host=host, port=port,
                ).stdout.strip()
                if absent != b"0":
                    raise BackupRestoreError("scratch restore database cleanup is not proven")
            except BaseException:
                _restore_ledger_event(ledger_path, scratch, "cleanup-blocked")
                raise
            else:
                _restore_ledger_event(ledger_path, scratch, "absence-verified")
    checksum = hashlib.sha256(backup_path.read_bytes()).hexdigest()
    return {
        "source_counts": source_counts,
        "restored_counts": restored_counts,
        "schema_table_count": source_tables,
        "sha256": checksum,
        "scratch_cleanup_verified": True,
        "restore_ledger_file": ledger_path.name,
        "restore_ledger_sha256": hashlib.sha256(ledger_path.read_bytes()).hexdigest(),
    }


def relationship_rollback_mode(ledger, guards, predecessor, successor):
    if ledger == predecessor and guards is False:
        return "predecessor"
    if ledger == successor and guards is True:
        return "successor-paused"
    raise BackupRestoreError("ambiguous Lists relationship schema; keep ingress on hold")


def _relationship_state(bin_dir, *, host, port, database, user, password):
    # Compare original facts in PostgreSQL. No relationship identifiers or row content
    # leave the database connection, including in protected release receipts.
    query = """
      SET TIME ZONE 'UTC';
      SELECT json_build_object(
        'ledger', (SELECT jsonb_object_agg(name,sha256) FROM public.lists_schema_migrations),
        'guards', ARRAY[
          to_regclass('public.loop_reference_lifecycle_events') IS NOT NULL,
          to_regclass('public.lists_tag_assignment_events') IS NOT NULL,
          EXISTS (SELECT 1 FROM pg_catalog.pg_trigger
                  WHERE tgrelid='public.loop_related_records'::regclass
                    AND tgname='loop_reference_delete_guard' AND tgenabled IN ('O','A')),
          EXISTS (SELECT 1 FROM pg_catalog.pg_trigger
                  WHERE tgrelid='public.lists_tag_assignments'::regclass
                    AND tgname='tag_assignment_delete_guard' AND tgenabled IN ('O','A'))
        ],
        'references', (SELECT encode(sha256(convert_to(COALESCE(string_agg(
          row_to_json(r)::text, chr(10) ORDER BY loop_id,record_kind,record_id),''),'UTF8')),'hex')
          FROM (SELECT loop_id,record_kind,record_id,label,ordinal FROM public.loop_related_records) r),
        'assignments', (SELECT encode(sha256(convert_to(COALESCE(string_agg(
          row_to_json(a)::text, chr(10) ORDER BY account_id,tag_id,entity_kind,list_id,entity_id),''),'UTF8')),'hex')
          FROM (SELECT account_id,tag_id,entity_kind,provider,list_id,entity_id,created_at FROM public.lists_tag_assignments) a)
      )
    """
    result = _run(
        pathlib.Path(bin_dir) / "psql", ["-XqAt", "-v", "ON_ERROR_STOP=1", "-d", database, "-c", query],
        user=user, password=password, host=host, port=port,
    )
    try:
        state = json.loads(result.stdout)
    except (UnicodeDecodeError, ValueError) as exc:
        raise BackupRestoreError("invalid Lists relationship verification readback") from exc
    parts = state["guards"]
    if parts == [True] * 4:
        state["guards"] = True
    elif parts == [False] * 4:
        state["guards"] = False
    else:
        raise BackupRestoreError("incomplete Lists relationship protections")
    return state


def perform_relationship_rehearsal(*, predecessor, successor, apply_migrations, **backup):
    """Qualify forward migration and safe rollback choices on a disposable restore."""
    if backup["host"] != "127.0.0.1" or not 1 <= int(backup["port"]) <= 65535:
        raise BackupRestoreError("relationship rehearsal must use PostgreSQL loopback")

    def inspect(database, user, password):
        return _relationship_state(backup["bin_dir"], host=backup["host"], port=backup["port"],
                                   database=database, user=user, password=password)

    def baseline():
        state = inspect(backup["database"], backup["backup_user"], backup["backup_password"])
        if relationship_rollback_mode(state["ledger"], state["guards"], predecessor, successor) != "predecessor":
            raise BackupRestoreError("relationship admission requires the exact source baseline")
        return state

    before = baseline()

    def rehearse(scratch):
        restored = inspect(scratch, backup["restore_user"], backup["restore_password"])
        if restored != before:
            raise BackupRestoreError("restored Lists relationship facts or migration history differ")
        for _ in range(2):
            apply_migrations(scratch)
            upgraded = inspect(scratch, backup["restore_user"], backup["restore_password"])
            if relationship_rollback_mode(upgraded["ledger"], upgraded["guards"], predecessor, successor) != "successor-paused":
                raise BackupRestoreError("relationship rehearsal failed to reach the exact target schema")
            if any(upgraded[key] != before[key] for key in ("references", "assignments")):
                raise BackupRestoreError("relationship migration changed original reference or assignment facts")

    result = perform_backup_restore(**backup, rehearsal=rehearse)
    if result["schema_table_count"] != 8 or baseline() != before:
        raise BackupRestoreError("source Lists relationships or predecessor schema changed during rehearsal")
    return {
        **result,
        "preMigrationRollback": "predecessor",
        "postMigrationRollback": "successor-paused",
        "relationshipFactsPreserved": True,
        "migrationReplayVerified": True,
    }



def perform_packing_rehearsal(*, predecessor, successor, apply_migrations, **backup):
    """Prove migration 010 and its replay on a disposable restore of Sections."""
    if (set(predecessor) != set(RELATIONSHIP_MIGRATIONS)
        or set(successor) != set(PACKING_MIGRATIONS)
        or any(successor[name] != checksum for name, checksum in predecessor.items())):
        raise BackupRestoreError("packing rehearsal requires the unchanged Sections ledger")
    if backup["host"] != "127.0.0.1" or not 1 <= int(backup["port"]) <= 65535:
        raise BackupRestoreError("packing rehearsal must use PostgreSQL loopback")

    def connection(database, user, password):
        return dict(host=backup["host"], port=backup["port"], database=database,
                    user=user, password=password)

    def inspect(target):
        return _relationship_state(backup["bin_dir"], **target)

    source = connection(backup["database"], backup["backup_user"], backup["backup_password"])
    before = inspect(source)
    if before["ledger"] != predecessor or before["guards"] is not True:
        raise BackupRestoreError("packing rehearsal requires the exact running Sections schema")
    expected = {**before, "ledger": successor}

    def rehearse(scratch):
        target = connection(scratch, backup["restore_user"], backup["restore_password"])
        if inspect(target) != before:
            raise BackupRestoreError("restored Sections schema or relationship facts differ")
        for _ in range(2):
            apply_migrations(scratch)
            if inspect(target) != expected:
                raise BackupRestoreError("packing migration changed retained facts or ledger")
            if _public_table_count(pathlib.Path(backup["bin_dir"]), **target) != 12:
                raise BackupRestoreError("packing schema must contain exactly twelve tables")

    evidence = perform_backup_restore(rehearsal=rehearse, **backup)
    if (evidence["schema_table_count"] != 10 or not evidence["scratch_cleanup_verified"]
        or inspect(source) != before):
        raise BackupRestoreError("packing rehearsal did not preserve the source or verify exact cleanup")
    return {**evidence, "migrationReplayVerified": True, "relationshipFactsPreserved": True,
            "restoredPackingSchemaTableCount": 12}


def perform_packing_successor_rehearsal(*, migrations, apply_migrations, **backup):
    """Prove both release generations preserve an already upgraded Packing database."""
    if set(migrations) != set(PACKING_MIGRATIONS):
        raise BackupRestoreError("same-schema rehearsal requires migrations 001 through 010")

    def inspect(database, user, password):
        connection = dict(host=backup["host"], port=backup["port"], database=database,
                          user=user, password=password)
        bin_dir = pathlib.Path(backup["bin_dir"])
        state = _relationship_state(bin_dir, **connection)
        if (state["ledger"] != migrations or state["guards"] is not True
                or _public_table_count(bin_dir, **connection) != 12):
            raise BackupRestoreError("same-schema rehearsal requires the exact Packing baseline")
        query = """
          SET TIME ZONE 'UTC';
          SELECT json_build_array(
            (SELECT encode(sha256(convert_to(COALESCE(string_agg(
                row_to_json(t)::text, chr(10) ORDER BY account_id, id),''),'UTF8')),'hex')
             FROM public.packing_templates t),
            (SELECT encode(sha256(convert_to(COALESCE(string_agg(
                row_to_json(t)::text, chr(10) ORDER BY account_id, id),''),'UTF8')),'hex')
             FROM public.packing_trips t))
        """
        state["packing"] = _run(bin_dir / "psql",
            ["-XqAt", "-v", "ON_ERROR_STOP=1", "-d", database, "-c", query],
            **{key: connection[key] for key in ("host", "port", "user", "password")}).stdout.strip()
        return state

    source = (backup["database"], backup["backup_user"], backup["backup_password"])
    before = inspect(*source)

    def verify_scratch(scratch):
        target = (scratch, backup["restore_user"], backup["restore_password"])
        if inspect(*target) != before:
            raise BackupRestoreError("restored Lists data differs from the accepted Packing baseline")
        for apply in apply_migrations:
            apply(scratch)
            if inspect(*target) != before:
                raise BackupRestoreError("a release changed existing Lists data or migration state")

    result = perform_backup_restore(rehearsal=verify_scratch, **backup)
    if result["schema_table_count"] != 12 or not result["scratch_cleanup_verified"] or inspect(*source) != before:
        raise BackupRestoreError("Packing rehearsal did not preserve the source or verify cleanup")
    return {**result, "packingFactsPreserved": True, "sameSchemaRollbackVerified": True}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("environment", type=pathlib.Path)
    parser.add_argument("backup", type=pathlib.Path)
    args = parser.parse_args()
    if os.geteuid() != 0:
        parser.exit(1, "backup_restore=requires_root\n")
    try:
        values = load_protected_env(args.environment, "backup")
        result = perform_backup_restore(
            host=values["PGHOST_HELPER"], port=5432, database=values["PGDATABASE"],
            backup_user=values["PGUSER_BACKUP"],
            backup_password=values["PGPASSWORD_BACKUP"],
            restore_user=values["PGUSER_RESTORE"],
            restore_password=values["PGPASSWORD_RESTORE"],
            backup_path=args.backup, bin_dir=pathlib.Path("/usr/bin"),
        )
        print("backup_restore=verified sha256=" + result["sha256"])
    except (OSError, ValueError, BackupRestoreError):
        parser.exit(1, "backup_restore=failed\n")


if __name__ == "__main__":
    main()
