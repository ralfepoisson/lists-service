#!/usr/bin/env python3
"""Fail-closed, non-executing contract for a Lists EC2 candidate release."""

import argparse
import hashlib
import json
import os
import pathlib
import re
import stat
from urllib.parse import urlsplit


ACCOUNT = "154596858576"
REGION = "eu-west-1"
VERSION = "0.9.0"
MIGRATION = "001_loops.sql"
UPGRADE_VERSION = "0.12.2"
RELATIONSHIP_VERSION = "0.13.0"
SECTION_VERSION = "0.14.0"
PACKING_VERSION = "0.16.0"
PACKING_SUCCESSOR_VERSION = "0.17.1"
INITIAL_PACKING_SUCCESSOR_VERSION = "0.17.0"
PREVIOUS_CALENDAR_VERSIONS = ("0.12.0", "0.12.1")
LEGACY_UPGRADE_VERSIONS = ("0.10.1", "0.10.3", "0.10.4", "0.10.5", "0.10.6")
LEGACY_UPGRADE_MIGRATIONS = ("001_loops.sql", "002_lists_tags.sql", "003_loop_seed_identity.sql", "004_loop_comments.sql", "005_loop_asset_references.sql")
TODOIST_UPGRADE_MIGRATIONS = LEGACY_UPGRADE_MIGRATIONS + ("006_todoist_connections.sql",)
UPGRADE_MIGRATIONS = TODOIST_UPGRADE_MIGRATIONS + ("007_loop_mutation_versions.sql",)
RELATIONSHIP_MIGRATIONS = UPGRADE_MIGRATIONS + ("008_loop_reference_retention.sql", "009_tag_assignment_retention.sql")

PACKING_MIGRATIONS = RELATIONSHIP_MIGRATIONS + ("010_packing_lists.sql",)


def migrations_for_version(version):
    if version in (PACKING_VERSION, INITIAL_PACKING_SUCCESSOR_VERSION, PACKING_SUCCESSOR_VERSION):
        return PACKING_MIGRATIONS
    if version in (RELATIONSHIP_VERSION, SECTION_VERSION):
        return RELATIONSHIP_MIGRATIONS
    if version in (*PREVIOUS_CALENDAR_VERSIONS, UPGRADE_VERSION):
        return UPGRADE_MIGRATIONS
    if version == "0.11.0":
        return TODOIST_UPGRADE_MIGRATIONS
    if version in LEGACY_UPGRADE_VERSIONS:
        return LEGACY_UPGRADE_MIGRATIONS
    raise ValueError("unsupported release version")

UPGRADE_MANIFEST_KEYS = {"schemaVersion", "component", "version", "revision", "image", "migrations"}
RELATIONSHIP_MANIFEST_KEYS = UPGRADE_MANIFEST_KEYS | {"predecessor"}
IMAGE_PREFIX = f"{ACCOUNT}.dkr.ecr.{REGION}.amazonaws.com/life2-lists@sha256:"
MANIFEST_KEYS = {
    "schemaVersion", "component", "version", "revision", "image",
    "migration", "migrationSha256",
}
RUNTIME_ENV = {
    "SECRET_PROVIDER", "AWS_REGION", "HOST", "PORT", "DATABASE_URL",
    "REST_API_TOKEN_SECRET_ARN", "LIFE2_JWT_SIGNING_KEY_SECRET_ARN",
    "TODOIST_TENANT_CATALOG_SECRET_ARN", "LIFE2_ALLOWED_ACCOUNT_ID",
}
MIGRATION_ENV = {"DATABASE_URL"}
BACKUP_ENV = {
    "PGHOST_HELPER", "PGDATABASE", "PGUSER_BACKUP", "PGPASSWORD_BACKUP",
    "PGUSER_RESTORE", "PGPASSWORD_RESTORE",
}
OPTIONAL_RUNTIME_ENV = {"LOG_LEVEL", "COMPLETED_LOOKBACK_DAYS", "TODOIST_API_BASE_URL", "TODOIST_CONNECTION_KEY_SECRET_ARN"}


def validate_manifest(manifest):
    schema = manifest.get("schemaVersion") if isinstance(manifest, dict) else None
    if type(schema) is not int or schema not in (1, 2, 3, 4, 5, 6):
        raise ValueError("unsupported release manifest schema")
    keys = {1: MANIFEST_KEYS, 2: UPGRADE_MANIFEST_KEYS, 3: RELATIONSHIP_MANIFEST_KEYS, 4: RELATIONSHIP_MANIFEST_KEYS, 5: RELATIONSHIP_MANIFEST_KEYS, 6: RELATIONSHIP_MANIFEST_KEYS}[schema]
    if set(manifest) != keys:
        raise ValueError("release manifest has unexpected fields")
    versions = {
        1: (VERSION,),
        2: (*LEGACY_UPGRADE_VERSIONS, "0.11.0", *PREVIOUS_CALENDAR_VERSIONS, UPGRADE_VERSION),
        3: (RELATIONSHIP_VERSION,),
        4: (SECTION_VERSION,),
        5: (PACKING_VERSION,),
        6: (INITIAL_PACKING_SUCCESSOR_VERSION, PACKING_SUCCESSOR_VERSION),
    }[schema]
    if manifest["component"] != "lists-service" or manifest["version"] not in versions:
        raise ValueError("release component or version mismatch")
    if not isinstance(manifest["revision"], str) or not re.fullmatch(
        r"[0-9a-f]{40}", manifest["revision"]
    ):
        raise ValueError("release revision is invalid")
    if not isinstance(manifest["image"], str) or not re.fullmatch(
        re.escape(IMAGE_PREFIX) + r"[0-9a-f]{64}", manifest["image"]
    ):
        raise ValueError("release image must be the exact ECR digest")
    if schema in (2, 3, 4, 5, 6):
        migrations = manifest["migrations"]
        if not isinstance(migrations, dict) or set(migrations) != set(migrations_for_version(manifest["version"])) or any(
            not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value)
            for value in migrations.values()
        ):
            raise ValueError("upgrade migration identities are incomplete")
        if schema in (3, 4, 5, 6):
            expected_predecessor = {3: UPGRADE_VERSION, 4: RELATIONSHIP_VERSION, 5: SECTION_VERSION, 6: PACKING_VERSION}[schema]
            predecessor = manifest["predecessor"]
            if (
                not isinstance(predecessor, dict)
                or set(predecessor) != {"version", "revision", "image"}
                or predecessor["version"] != expected_predecessor
                or not isinstance(predecessor["revision"], str)
                or not re.fullmatch(r"[0-9a-f]{40}", predecessor["revision"])
                or predecessor["revision"] == manifest["revision"]
                or not isinstance(predecessor["image"], str)
                or not re.fullmatch(re.escape(IMAGE_PREFIX) + r"[0-9a-f]{64}", predecessor["image"])
                or predecessor["image"] == manifest["image"]
            ):
                raise ValueError("release requires an exact distinct " + expected_predecessor + " predecessor")
        return
    if manifest["migration"] != MIGRATION or not isinstance(
        manifest["migrationSha256"], str
    ) or not re.fullmatch(r"[0-9a-f]{64}", manifest["migrationSha256"]):
        raise ValueError("release migration identity is invalid")


def parse_manifest(data):
    def reject_duplicates(pairs):
        values = {}
        for key, value in pairs:
            if key in values:
                raise ValueError("release manifest has duplicate fields")
            values[key] = value
        return values

    manifest = json.loads(data, object_pairs_hook=reject_duplicates)
    validate_manifest(manifest)
    return manifest


def build_manifest(*, revision, image, migration_file):
    migration_file = pathlib.Path(migration_file)
    if migration_file.name != MIGRATION or not migration_file.is_file():
        raise ValueError("release migration source is invalid")
    manifest = {
        "schemaVersion": 1,
        "component": "lists-service",
        "version": VERSION,
        "revision": revision,
        "image": image,
        "migration": MIGRATION,
        "migrationSha256": hashlib.sha256(migration_file.read_bytes()).hexdigest(),
    }
    validate_manifest(manifest)
    return manifest


def build_upgrade_manifest(*, revision, image, migrations_dir):
    root = pathlib.Path(migrations_dir)
    manifest = {
        "schemaVersion": 2, "component": "lists-service", "version": UPGRADE_VERSION,
        "revision": revision, "image": image,
        "migrations": {name: hashlib.sha256((root / name).read_bytes()).hexdigest() for name in UPGRADE_MIGRATIONS},
    }
    validate_manifest(manifest)
    return manifest


def verify_relationship_migrations(predecessor, migrations_dir):
    validate_manifest(predecessor)
    if predecessor["schemaVersion"] != 2 or predecessor["version"] != UPGRADE_VERSION:
        raise ValueError("relationship release requires the accepted 0.12.2 manifest")
    root = pathlib.Path(migrations_dir)
    migrations = {name: hashlib.sha256((root / name).read_bytes()).hexdigest() for name in RELATIONSHIP_MIGRATIONS}
    if predecessor["migrations"] != {name: migrations[name] for name in UPGRADE_MIGRATIONS}:
        raise ValueError("relationship release changes baseline migration contents")
    return migrations


def build_relationship_manifest(*, revision, image, migrations_dir, predecessor):
    migrations = verify_relationship_migrations(predecessor, migrations_dir)
    manifest = {
        "schemaVersion": 3,
        "component": "lists-service",
        "version": RELATIONSHIP_VERSION,
        "revision": revision,
        "image": image,
        "migrations": migrations,
        "predecessor": {name: predecessor[name] for name in ("version", "revision", "image")},
    }
    validate_manifest(manifest)
    return manifest



def verify_section_migrations(predecessor, migrations_dir):
    """The sections release adds no storage responsibilities or live migrations."""
    validate_manifest(predecessor)
    if predecessor["schemaVersion"] != 3 or predecessor["version"] != RELATIONSHIP_VERSION:
        raise ValueError("section release requires the accepted 0.13.0 manifest")
    root = pathlib.Path(migrations_dir)
    migrations = {name: hashlib.sha256((root / name).read_bytes()).hexdigest() for name in RELATIONSHIP_MIGRATIONS}
    if predecessor["migrations"] != migrations:
        raise ValueError("section release changes retained migration contents")
    return migrations


def build_section_manifest(*, revision, image, migrations_dir, predecessor):
    migrations = verify_section_migrations(predecessor, migrations_dir)
    manifest = {
        "schemaVersion": 4, "component": "lists-service", "version": SECTION_VERSION,
        "revision": revision, "image": image, "migrations": migrations,
        "predecessor": {name: predecessor[name] for name in ("version", "revision", "image")},
    }
    validate_manifest(manifest)
    return manifest


def verify_packing_migrations(predecessor, migrations_dir):
    """Verify all candidate migration bytes against the exact Sections baseline."""
    validate_manifest(predecessor)
    if predecessor["schemaVersion"] != 4 or predecessor["version"] != SECTION_VERSION:
        raise ValueError("packing release requires the accepted 0.14.0 manifest")
    root = pathlib.Path(migrations_dir)
    migrations = {name: hashlib.sha256((root / name).read_bytes()).hexdigest() for name in PACKING_MIGRATIONS}
    if predecessor["migrations"] != {name: migrations[name] for name in RELATIONSHIP_MIGRATIONS}:
        raise ValueError("packing release changes retained migration contents")
    return migrations


def build_packing_manifest(*, revision, image, migrations_dir, predecessor):
    migrations = verify_packing_migrations(predecessor, migrations_dir)
    manifest = {
        "schemaVersion": 5, "component": "lists-service", "version": PACKING_VERSION,
        "revision": revision, "image": image, "migrations": migrations,
        "predecessor": {name: predecessor[name] for name in ("version", "revision", "image")},
    }
    validate_manifest(manifest)
    return manifest


def verify_packing_successor_migrations(predecessor, migrations_dir):
    validate_manifest(predecessor)
    if predecessor["schemaVersion"] != 5:
        raise ValueError("same-schema successor requires the accepted 0.16.0 manifest")
    root = pathlib.Path(migrations_dir)
    migrations = {
        name: hashlib.sha256((root / name).read_bytes()).hexdigest()
        for name in PACKING_MIGRATIONS
    }
    if predecessor["migrations"] != migrations:
        raise ValueError("same-schema successor changes retained Packing migrations")
    return migrations


def build_packing_successor_manifest(*, revision, image, migrations_dir, predecessor):
    manifest = {
        "schemaVersion": 6,
        "component": "lists-service",
        "version": PACKING_SUCCESSOR_VERSION,
        "revision": revision,
        "image": image,
        "migrations": verify_packing_successor_migrations(predecessor, migrations_dir),
        "predecessor": {name: predecessor[name] for name in ("version", "revision", "image")},
    }
    validate_manifest(manifest)
    return manifest


def _validate_database_url(value, name):
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError as exc:
        raise ValueError(f"{name} is invalid") from exc
    if (
        parsed.scheme != "postgresql"
        or parsed.hostname != "postgres"
        or port != 5432
        or parsed.path != "/lists_service"
        or parsed.username is None
        or parsed.password is None
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError(f"{name} must target the private Lists PostgreSQL database")


def load_protected_env(path, kind, expected_uid=0):
    if kind not in ("runtime", "migration", "backup"):
        raise ValueError("unknown protected environment kind")
    required = {
        "runtime": RUNTIME_ENV, "migration": MIGRATION_ENV, "backup": BACKUP_ENV,
    }[kind]
    optional = OPTIONAL_RUNTIME_ENV if kind == "runtime" else set()
    path = pathlib.Path(path)
    metadata = path.lstat()
    if (
        not stat.S_ISREG(metadata.st_mode)
        or metadata.st_uid != expected_uid
        or metadata.st_nlink != 1
        or stat.S_IMODE(metadata.st_mode) != 0o600
        or (expected_uid == 0 and metadata.st_gid != 0)
    ):
        raise ValueError("candidate environment has unsafe metadata")
    parent = path.parent.lstat()
    if (
        not stat.S_ISDIR(parent.st_mode)
        or parent.st_uid != expected_uid
        or stat.S_IMODE(parent.st_mode) & 0o077
    ):
        raise ValueError("candidate environment parent is not private")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        with os.fdopen(fd, "r", encoding="utf-8") as source:
            opened = os.fstat(source.fileno())
            if opened.st_ino != metadata.st_ino or opened.st_dev != metadata.st_dev:
                raise ValueError("candidate environment changed while reading")
            content = source.read(16385)
    except UnicodeDecodeError as exc:
        raise ValueError("candidate environment must be UTF-8") from exc
    if not 1 <= len(content) <= 16384 or "\x00" in content:
        raise ValueError("candidate environment size or content is invalid")
    values = {}
    for line in content.splitlines():
        if not line or "=" not in line:
            raise ValueError("candidate environment contains an invalid line")
        key, value = line.split("=", 1)
        if key not in required | optional or key in values or not value:
            raise ValueError("candidate environment has missing or unexpected values")
        if any(character.isspace() for character in value) or any(
            character in value for character in ("`", "$", "#", "\\", "'", '"')
        ):
            raise ValueError("candidate environment contains executable syntax")
        values[key] = value
    if not required <= values.keys():
        raise ValueError("candidate environment is incomplete")
    if kind == "runtime":
        if values["SECRET_PROVIDER"] != "aws" or values["AWS_REGION"] != REGION:
            raise ValueError("candidate secret provider or region is invalid")
        if values["HOST"] != "0.0.0.0" or values["PORT"] != "3000":
            raise ValueError("candidate listener configuration is invalid")
        arn_pattern = rf"arn:aws:secretsmanager:{REGION}:{ACCOUNT}:secret:[A-Za-z0-9/_+=.@-]+"
        for name in (
            "REST_API_TOKEN_SECRET_ARN", "LIFE2_JWT_SIGNING_KEY_SECRET_ARN",
            "TODOIST_TENANT_CATALOG_SECRET_ARN",
            *(("TODOIST_CONNECTION_KEY_SECRET_ARN",) if "TODOIST_CONNECTION_KEY_SECRET_ARN" in values else ()),
        ):
            if not re.fullmatch(arn_pattern, values[name]):
                raise ValueError(f"{name} must be an in-account Secrets Manager ARN")
    if kind in ("runtime", "migration"):
        _validate_database_url(values["DATABASE_URL"], "DATABASE_URL")
    if kind == "backup" and (
        values["PGHOST_HELPER"] != "127.0.0.1" or values["PGDATABASE"] != "lists_service"
    ):
        raise ValueError("candidate backup database configuration is invalid")
    return values


def main():
    parser = argparse.ArgumentParser()
    subcommands = parser.add_subparsers(dest="command", required=True)
    manifest_command = subcommands.add_parser("validate-manifest")
    manifest_command.add_argument("path", type=pathlib.Path)
    env_command = subcommands.add_parser("validate-env")
    env_command.add_argument("kind", choices=("runtime", "migration", "backup"))
    env_command.add_argument("path", type=pathlib.Path)
    emit_command = subcommands.add_parser("emit-manifest")
    emit_command.add_argument("revision")
    emit_command.add_argument("image")
    emit_command.add_argument("migration_file", type=pathlib.Path)
    emit_command.add_argument("output", type=pathlib.Path)
    upgrade_command = subcommands.add_parser("emit-upgrade-manifest")
    upgrade_command.add_argument("revision")
    upgrade_command.add_argument("image")
    upgrade_command.add_argument("migrations_dir", type=pathlib.Path)
    upgrade_command.add_argument("output", type=pathlib.Path)
    verify_relationship = subcommands.add_parser("verify-relationship-predecessor")
    verify_relationship.add_argument("predecessor", type=pathlib.Path)
    verify_relationship.add_argument("migrations_dir", type=pathlib.Path)
    relationship_command = subcommands.add_parser("emit-relationship-manifest")
    relationship_command.add_argument("revision")
    relationship_command.add_argument("image")
    relationship_command.add_argument("migrations_dir", type=pathlib.Path)
    relationship_command.add_argument("predecessor", type=pathlib.Path)
    relationship_command.add_argument("output", type=pathlib.Path)
    verify_section = subcommands.add_parser("verify-section-predecessor")
    verify_section.add_argument("predecessor", type=pathlib.Path)
    verify_section.add_argument("migrations_dir", type=pathlib.Path)
    section_command = subcommands.add_parser("emit-section-manifest")
    section_command.add_argument("revision")
    section_command.add_argument("image")
    section_command.add_argument("migrations_dir", type=pathlib.Path)
    section_command.add_argument("predecessor", type=pathlib.Path)
    section_command.add_argument("output", type=pathlib.Path)
    verify_packing = subcommands.add_parser("verify-packing-predecessor")
    verify_packing.add_argument("predecessor", type=pathlib.Path)
    verify_packing.add_argument("migrations_dir", type=pathlib.Path)
    packing_command = subcommands.add_parser("emit-packing-manifest")
    packing_command.add_argument("revision")
    packing_command.add_argument("image")
    packing_command.add_argument("migrations_dir", type=pathlib.Path)
    packing_command.add_argument("predecessor", type=pathlib.Path)
    packing_command.add_argument("output", type=pathlib.Path)
    verify_successor = subcommands.add_parser("verify-packing-successor")
    verify_successor.add_argument("predecessor", type=pathlib.Path)
    verify_successor.add_argument("migrations_dir", type=pathlib.Path)
    successor = subcommands.add_parser("emit-packing-successor-manifest")
    successor.add_argument("revision")
    successor.add_argument("image")
    successor.add_argument("migrations_dir", type=pathlib.Path)
    successor.add_argument("predecessor", type=pathlib.Path)
    successor.add_argument("output", type=pathlib.Path)
    args = parser.parse_args()
    try:
        if args.command == "validate-manifest":
            parse_manifest(args.path.read_bytes())
            print("manifest=valid")
        elif args.command == "verify-relationship-predecessor":
            verify_relationship_migrations(parse_manifest(args.predecessor.read_bytes()), args.migrations_dir)
            print("relationship_predecessor=valid")
        elif args.command == "verify-section-predecessor":
            verify_section_migrations(parse_manifest(args.predecessor.read_bytes()), args.migrations_dir)
            print("section_predecessor=valid")
        elif args.command == "verify-packing-predecessor":
            verify_packing_migrations(parse_manifest(args.predecessor.read_bytes()), args.migrations_dir)
            print("packing_predecessor=valid")
        elif args.command == "verify-packing-successor":
            verify_packing_successor_migrations(parse_manifest(args.predecessor.read_bytes()), args.migrations_dir)
            print("packing_successor_predecessor=valid")
        elif args.command == "validate-env":
            load_protected_env(args.path, args.kind)
            print("candidate_env=valid")
        else:
            if args.command == "emit-packing-successor-manifest":
                manifest = build_packing_successor_manifest(
                    revision=args.revision, image=args.image, migrations_dir=args.migrations_dir,
                    predecessor=parse_manifest(args.predecessor.read_bytes()),
                )
            elif args.command == "emit-packing-manifest":
                manifest = build_packing_manifest(
                    revision=args.revision, image=args.image, migrations_dir=args.migrations_dir,
                    predecessor=parse_manifest(args.predecessor.read_bytes()),
                )
            elif args.command == "emit-section-manifest":
                manifest = build_section_manifest(
                    revision=args.revision, image=args.image, migrations_dir=args.migrations_dir,
                    predecessor=parse_manifest(args.predecessor.read_bytes()),
                )
            elif args.command == "emit-relationship-manifest":
                manifest = build_relationship_manifest(
                    revision=args.revision, image=args.image, migrations_dir=args.migrations_dir,
                    predecessor=parse_manifest(args.predecessor.read_bytes()),
                )
            elif args.command == "emit-upgrade-manifest":
                manifest = build_upgrade_manifest(revision=args.revision, image=args.image, migrations_dir=args.migrations_dir)
            else:
                manifest = build_manifest(revision=args.revision, image=args.image, migration_file=args.migration_file)
            fd = os.open(args.output, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as target:
                json.dump(manifest, target, separators=(",", ":"))
                target.write("\n")
                target.flush()
                os.fsync(target.fileno())
            print("manifest=written")
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        parser.exit(1, f"release_contract: {exc}\n")


if __name__ == "__main__":
    main()
