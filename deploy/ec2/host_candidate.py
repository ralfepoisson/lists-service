#!/usr/bin/env python3
"""Trusted, candidate-only Lists release on the existing EC2 PostgreSQL network.

This file must be installed separately as root-owned host tooling. Uploaded
release data is never executed. An accepted 0.10 upgrade may change only the
two existing Lists Apache loopback targets; ALB, DNS and Lambda are preserved.
"""

import argparse
import fcntl
import hashlib
import json
import os
import pathlib
import re
import socket
import stat
import subprocess
import sys
import time
from contextlib import contextmanager, nullcontext
from datetime import datetime, timezone
from urllib.parse import quote, unquote, urlsplit

from backup_restore import perform_backup_restore, perform_relationship_rehearsal
from release_contract import ACCOUNT, IMAGE_PREFIX, REGION, migrations_for_version, LEGACY_UPGRADE_MIGRATIONS, LEGACY_UPGRADE_VERSIONS, UPGRADE_MIGRATIONS, UPGRADE_VERSION, PREVIOUS_CALENDAR_VERSIONS, load_protected_env, parse_manifest, validate_manifest


APP_ROOT = pathlib.Path("/srv/apps/life2-lists")
INSTALLED_ROOT = pathlib.Path("/usr/local/libexec/life2-lists")
DOCKER = "/usr/bin/docker"
AWS = "/usr/bin/aws"
PORTS = (43240, 43241)
TODOIST_LIFECYCLE_PORT = 43242


class CandidateFailure(Exception):
    pass


def render_compose(*, image, runtime_env, migration_env, port, ingress_network=None,
                   relationship_writes=None, todoist_lifecycle=False):
    if todoist_lifecycle:
        valid_port = port == TODOIST_LIFECYCLE_PORT and relationship_writes is True
    else:
        valid_port = port in PORTS or (port is None and relationship_writes is False)
    if not isinstance(image, str) or not re.fullmatch(
        re.escape(IMAGE_PREFIX) + r"[0-9a-f]{64}", image
    ) or not valid_port:
        raise ValueError("candidate image or port is invalid")
    if ingress_network is not None and not re.fullmatch(r"life2-lists-[0-9a-f]{12}_ingress", ingress_network):
        raise ValueError("upgrade ingress network is not component-owned")
    for candidate in (runtime_env, migration_env):
        if not isinstance(candidate, str) or not candidate.startswith(
            str(APP_ROOT / "shared") + "/"
        ) or ".." in pathlib.PurePath(candidate).parts:
            raise ValueError("candidate environment path is invalid")
    if relationship_writes is not None and type(relationship_writes) is not bool:
        raise ValueError("Lists relationship write mode must be explicit")
    common = {
        "image": image,
        "read_only": True,
        "security_opt": ["no-new-privileges:true"],
        "cap_drop": ["ALL"],
        "tmpfs": ["/tmp:rw,noexec,nosuid,size=16m"],
    }
    return {
        "services": {
            "migrate": {
                **common,
                "profiles": ["migration"],
                "command": ["node", "migrate.cjs"],
                "env_file": [migration_env],
                "networks": ["postgresql"],
            },
            "api": {
                **common,
                "command": ["node", "local-rest.cjs"],
                "restart": "unless-stopped",
                "env_file": [runtime_env],
                **({"environment": {"LISTS_RELATIONSHIP_ARCHIVE_WRITES": str(relationship_writes).lower()}}
                   if relationship_writes is not None else {}),
                **({"ports": [f"127.0.0.1:{port}:3000"]} if port is not None else {}),
                "networks": ["postgresql", "ingress"],
                "healthcheck": {
                    "test": [
                        "CMD", "node", "-e",
                        "fetch('http://127.0.0.1:3000/health').then(r=>process.exit(r.ok?0:1)).catch(()=>process.exit(1))",
                    ],
                    "interval": "10s", "timeout": "5s", "retries": 12,
                },
            },
        },
        "networks": {
            "postgresql": {"external": True, "name": "personal-projects-postgresql"},
            "ingress": {"driver": "bridge"} if ingress_network is None else {"external": True, "name": ingress_network},
        },
    }


def render_ingress_upgrade(previous, port):
    if not isinstance(previous, bytes) or port not in PORTS or previous.count(b"ServerName lists.life-sqrd.com") != 1:
        raise ValueError("Lists ingress identity is invalid")
    targets = re.findall(rb"http://127\.0\.0\.1:(4324[01])/", previous)
    if len(targets) != 2 or targets[0] != targets[1] or int(targets[0]) == port:
        raise ValueError("Lists ingress targets are not the accepted old route")
    return previous.replace(b"http://127.0.0.1:" + targets[0] + b"/", ("http://127.0.0.1:" + str(port) + "/").encode())


def _trusted_file(path, mode):
    metadata = path.lstat()
    if (
        not stat.S_ISREG(metadata.st_mode) or metadata.st_uid != 0
        or metadata.st_gid != 0 or metadata.st_nlink != 1
        or stat.S_IMODE(metadata.st_mode) != mode
    ):
        raise CandidateFailure("trusted host file metadata is invalid")


def _require_installed_tools():
    if os.geteuid() != 0 or pathlib.Path(__file__).resolve() != INSTALLED_ROOT / "host_candidate.py":
        raise CandidateFailure("candidate helper is not installed as root")
    for name in (
        "host_candidate.py", "release_contract.py", "backup_restore.py", "candidate_smoke.py", "calendar_owner_acceptance.py"
    ):
        _trusted_file(INSTALLED_ROOT / name, 0o755)
    _trusted_file(pathlib.Path("/usr/local/sbin/life2-lists-candidate"), 0o755)
    for name in (DOCKER, AWS, "/usr/bin/pg_dump", "/usr/bin/pg_restore", "/usr/bin/createdb", "/usr/bin/dropdb", "/usr/bin/psql"):
        if not pathlib.Path(name).is_file():
            raise CandidateFailure("required fixed host tool is absent")


def _run(arguments, *, stdin=None, timeout=180):
    try:
        return subprocess.run(
            arguments, input=stdin, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            check=True, timeout=timeout,
        ).stdout
    except (OSError, subprocess.SubprocessError) as exc:
        raise CandidateFailure("candidate command failed") from exc


def _snapshot_manifest(staged):
    if not re.fullmatch(r"/tmp/life2-lists-release-[0-9a-f]{40}/release\.json", str(staged)):
        raise CandidateFailure("untrusted release staging path")
    parent = staged.parent.lstat()
    metadata = staged.lstat()
    if (
        not stat.S_ISDIR(parent.st_mode) or stat.S_IMODE(parent.st_mode) != 0o700
        or not stat.S_ISREG(metadata.st_mode) or metadata.st_uid != parent.st_uid
        or metadata.st_nlink != 1 or stat.S_IMODE(metadata.st_mode) != 0o600
    ):
        raise CandidateFailure("release staging metadata is invalid")
    fd = os.open(staged, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        opened = os.fstat(fd)
        if opened.st_ino != metadata.st_ino or opened.st_dev != metadata.st_dev:
            raise CandidateFailure("release staging file changed")
        data = os.read(fd, 16385)
    finally:
        os.close(fd)
    if not 1 <= len(data) <= 16384:
        raise CandidateFailure("release manifest size is invalid")
    try:
        manifest = parse_manifest(data)
    except (UnicodeDecodeError, ValueError, json.JSONDecodeError) as exc:
        raise CandidateFailure("release manifest is invalid") from exc
    if staged.parent.name != "life2-lists-release-" + manifest["revision"]:
        raise CandidateFailure("release staging identity mismatch")
    return manifest, data


def _alias_version():
    output = _run([
        AWS, "lambda", "get-alias", "--region", REGION,
        "--function-name", "life2-lists-service-prod-rest", "--name", "active",
        "--query", "FunctionVersion", "--output", "text",
    ])
    version = output.decode("ascii").strip()
    if not re.fullmatch(r"[1-9][0-9]*", version):
        raise CandidateFailure("active Lambda alias is unavailable")
    return version


def _verify_secret_access(runtime_values):
    for key in (
        "REST_API_TOKEN_SECRET_ARN", "LIFE2_JWT_SIGNING_KEY_SECRET_ARN",
        "TODOIST_TENANT_CATALOG_SECRET_ARN",
        *(("TODOIST_CONNECTION_KEY_SECRET_ARN",) if "TODOIST_CONNECTION_KEY_SECRET_ARN" in runtime_values else ()),
    ):
        arn = runtime_values[key]
        output = _run([
            AWS, "secretsmanager", "get-secret-value", "--region", REGION,
            "--secret-id", arn, "--query", "ARN", "--output", "text",
        ])
        if output.decode("ascii").strip() != arn:
            raise CandidateFailure("Lists protected secret access is unavailable")


def _available_port():
    for port in PORTS:
        with socket.socket() as probe:
            if probe.connect_ex(("127.0.0.1", port)) != 0:
                return port
    raise CandidateFailure("both Lists candidate ports are occupied")


def _compose(project, file, *arguments, timeout=180):
    return _run([
        DOCKER, "compose", "--project-name", project, "--file", str(file), *arguments,
    ], timeout=timeout)


def _verify_image(manifest):
    image = manifest["image"]
    registry = f"{ACCOUNT}.dkr.ecr.{REGION}.amazonaws.com"
    password = _run([AWS, "ecr", "get-login-password", "--region", REGION])
    _run([DOCKER, "login", "--username", "AWS", "--password-stdin", registry], stdin=password)
    _run([DOCKER, "pull", image], timeout=900)
    inspection = json.loads(_run([DOCKER, "image", "inspect", image, "--format", "{{json .}}"] ))
    labels = inspection.get("Config", {}).get("Labels", {})
    if (
        inspection.get("Os") != "linux" or inspection.get("Architecture") != "arm64"
        or image not in inspection.get("RepoDigests", [])
        or labels.get("org.opencontainers.image.revision") != manifest["revision"]
        or labels.get("org.opencontainers.image.version") != manifest["version"]
    ):
        raise CandidateFailure("candidate image identity does not match its manifest")
    migrations = manifest.get("migrations", {manifest.get("migration"): manifest.get("migrationSha256")})
    for name, checksum in migrations.items():
        output = _run([DOCKER, "run", "--rm", "--network", "none", "--entrypoint", "sha256sum", image, "/app/migrations/" + name])
        if output.decode("ascii").split()[0] != checksum:
            raise CandidateFailure("candidate migration content differs from manifest")



def expected_baseline_tables(baseline, migrations):
    if baseline.get("schemaVersion") == 1 and baseline.get("version") == "0.9.0" and baseline.get("migrationSha256") == migrations.get("001_loops.sql"):
        return 3
    if baseline.get("schemaVersion") == 2 and baseline.get("version") in (*LEGACY_UPGRADE_VERSIONS, "0.11.0", *PREVIOUS_CALENDAR_VERSIONS, UPGRADE_VERSION):
        names = migrations_for_version(baseline["version"])
        if all(name in migrations for name in names) and baseline.get("migrations") == {name: migrations[name] for name in names}:
            return {5: 6, 6: 7, 7: 8}[len(names)]
    raise CandidateFailure("retained Lists schema or checksums are not an accepted upgrade baseline")


def _retained_ingress_network(manifest):
    from candidate_smoke import _request, _expect
    identity = _expect(*_request("https://lists.life-sqrd.com", "/version"), 200)
    sha = identity.get("revision")
    if identity.get("version") not in ("0.9.0", *LEGACY_UPGRADE_VERSIONS, "0.11.0", *PREVIOUS_CALENDAR_VERSIONS, UPGRADE_VERSION) or not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise CandidateFailure("upgrade requires retained public provenance")
    previous = APP_ROOT / "releases" / sha
    _trusted_file(previous / "release.json", 0o600)
    _trusted_file(previous / "compose.generated.json", 0o600)
    baseline = parse_manifest((previous / "release.json").read_bytes())
    if baseline["revision"] != sha or baseline["version"] != identity["version"]:
        raise CandidateFailure("retained release provenance differs")
    tables = expected_baseline_tables(baseline, manifest["migrations"])
    compose = json.loads((previous / "compose.generated.json").read_text())
    ingress = compose["networks"]["ingress"]
    name = ingress.get("name") if ingress.get("external") is True else "life2-lists-" + sha[:12] + "_ingress"
    if not isinstance(name, str) or not re.fullmatch(r"life2-lists-[0-9a-f]{12}_ingress", name):
        raise CandidateFailure("retained Lists ingress identity differs")
    project = name[:-len("_ingress")]
    network = json.loads(_run([DOCKER, "network", "inspect", name]))[0]
    labels = network.get("Labels", {})
    if network.get("Name") != name or network.get("Driver") != "bridge" or network.get("Internal") is not False or labels.get("com.docker.compose.project") != project or labels.get("com.docker.compose.network") != "ingress":
        raise CandidateFailure("retained Lists ingress ownership differs")
    return name, tables


def stage_candidate(staged, *, calendar_owner_sentinel=False):
    _require_installed_tools()
    manifest, data = _snapshot_manifest(staged)
    if manifest["schemaVersion"] in (3, 4, 5):
        raise CandidateFailure("successor requires separate protected admission")
    if manifest["schemaVersion"] == 2 and manifest["version"] != UPGRADE_VERSION:
        raise CandidateFailure("candidate must match the reviewed target patch version")
    if _run([AWS, "sts", "get-caller-identity", "--query", "Account", "--output", "text"]).decode().strip() != ACCOUNT:
        raise CandidateFailure("AWS account identity mismatch")
    shared = APP_ROOT / "shared"
    for directory, mode in (
        (APP_ROOT, 0o750), (shared, 0o700),
        (APP_ROOT / "releases", 0o700), (APP_ROOT / "backups", 0o750),
    ):
        _protected_directory(directory, mode)
    runtime = shared / "runtime.env"
    migration = shared / "migration.env"
    backup_env = shared / "backup.env"
    runtime_values = load_protected_env(runtime, "runtime")
    migration_values = load_protected_env(migration, "migration")
    backup_values = load_protected_env(backup_env, "backup")
    if urlsplit(runtime_values["DATABASE_URL"]).username == urlsplit(
        migration_values["DATABASE_URL"]
    ).username:
        raise CandidateFailure("runtime and migration database roles must differ")
    if backup_values["PGUSER_BACKUP"] == backup_values["PGUSER_RESTORE"]:
        raise CandidateFailure("backup and restore database roles must differ")
    if manifest["version"] == UPGRADE_VERSION and not runtime_values.get("TODOIST_CONNECTION_KEY_SECRET_ARN"):
        raise CandidateFailure("Todoist management requires its dedicated encryption key secret")
    _verify_secret_access(runtime_values)
    initial_alias = _alias_version()
    port = _available_port()
    sha = manifest["revision"]
    release = APP_ROOT / "releases" / sha
    release.mkdir(mode=0o700)
    manifest_copy = release / "release.json"
    with manifest_copy.open("xb") as target:
        target.write(data)
    manifest_copy.chmod(0o600)
    ingress_network, baseline_tables = _retained_ingress_network(manifest) if manifest["schemaVersion"] == 2 else (None, 0)
    compose_file = release / "compose.generated.json"
    compose_file.write_text(json.dumps(render_compose(
        image=manifest["image"], runtime_env=str(runtime),
        migration_env=str(migration), port=port, ingress_network=ingress_network,
    ), separators=(",", ":")), encoding="utf-8")
    compose_file.chmod(0o600)
    project = "life2-lists-" + sha[:12]
    started = False
    try:
        _verify_image(manifest)
        _compose(project, compose_file, "config", "--quiet")
        backups = APP_ROOT / "backups"
        if not backups.is_dir():
            raise CandidateFailure("protected Lists backup directory is absent")
        backup = backups / (sha + "-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + ".dump")
        def rehearse(scratch):
            environment = release / "restore-rehearsal.env"
            password = quote(backup_values["PGPASSWORD_RESTORE"], safe="")
            environment.write_text("DATABASE_URL=postgresql://" + backup_values["PGUSER_RESTORE"] + ":" + password + "@postgres:5432/" + scratch + "\n")
            environment.chmod(0o600)
            try:
                _run([DOCKER, "run", "--rm", "--network", "personal-projects-postgresql", "--env-file", str(environment), manifest["image"], "node", "migrate.cjs"], timeout=180)
                _run([DOCKER, "run", "--rm", "--network", "personal-projects-postgresql", "--env-file", str(environment), manifest["image"], "node", "migrate.cjs"], timeout=180)
            finally:
                environment.unlink(missing_ok=True)
        backup_result = perform_backup_restore(
            host=backup_values["PGHOST_HELPER"], port=5432,
            database=backup_values["PGDATABASE"],
            backup_user=backup_values["PGUSER_BACKUP"],
            backup_password=backup_values["PGPASSWORD_BACKUP"],
            restore_user=backup_values["PGUSER_RESTORE"],
            restore_password=backup_values["PGPASSWORD_RESTORE"],
            backup_path=backup, bin_dir=pathlib.Path("/usr/bin"),
            rehearsal=rehearse if manifest["schemaVersion"] == 2 else None,
        )
        if manifest["schemaVersion"] == 1:
            if backup_result["schema_table_count"] != 0 or backup_result["source_counts"] != (None, None):
                raise CandidateFailure("initial Lists database must be empty before migration")
        elif backup_result["schema_table_count"] != baseline_tables or backup_result["source_counts"] == (None, None):
            raise CandidateFailure("upgrade requires the exact retained accepted schema")
        _compose(project, compose_file, "--profile", "migration", "run", "--rm", "migrate", timeout=180)
        started = True
        _compose(project, compose_file, "up", "--detach", "--wait", "--wait-timeout", "120", "api", timeout=180)
        from candidate_smoke import run_smoke
        from calendar_owner_acceptance import acceptance_context
        with acceptance_context(shared, release, migration_values, f"http://127.0.0.1:{port}", enabled=calendar_owner_sentinel, expected_revision=sha, expected_version=manifest["version"]) as sentinel:
            smoke = run_smoke(
                f"http://127.0.0.1:{port}", shared / "smoke-primary.jwt",
                shared / "smoke-foreign.jwt", expected_revision=sha, expected_uid=0, expected_version=manifest["version"], calendar_sentinel=sentinel,
            )
        if _alias_version() != initial_alias:
            raise CandidateFailure("active Lambda alias changed during candidate validation")
        result = {
            "schemaVersion": 1, "status": "candidate-validated", "revision": sha,
            "image": manifest["image"], "migrations": manifest.get("migrations", {manifest.get("migration"): manifest.get("migrationSha256")}),
            "restoreRehearsed": manifest["schemaVersion"] == 2,
            "backupSha256": backup_result["sha256"], "aliasVersion": initial_alias,
            "port": port, "composeProject": project, "smoke": smoke,
            "validatedAt": datetime.now(timezone.utc).isoformat(),
        }
        with (release / "candidate-result.json").open("x", encoding="utf-8") as target:
            json.dump(result, target, separators=(",", ":"))
        (release / "candidate-result.json").chmod(0o600)
        print("lists_candidate=validated revision=" + sha)
    except Exception:
        if started:
            try:
                _compose(project, compose_file, "down", timeout=120)
            except CandidateFailure:
                pass
        raise


def verify_relationship_predecessor(manifest, retained, public_version):
    validate_manifest(manifest)
    validate_manifest(retained)
    if manifest["schemaVersion"] != 3 or retained["schemaVersion"] != 2:
        raise CandidateFailure("Lists relationship predecessor or successor manifest differs")
    predecessor = manifest["predecessor"]
    if predecessor != {key: retained[key] for key in ("version", "revision", "image")} or any(
        public_version.get(key) != predecessor[key] for key in ("version", "revision")
    ):
        raise CandidateFailure("protected and served Lists predecessor provenance differs")
    return expected_baseline_tables(retained, manifest["migrations"])


def _protected_relationship_stage(shared, manifest, data):
    from candidate_smoke import _request, _expect

    base = "https://lists.life-sqrd.com"
    previous_path = APP_ROOT / "releases" / manifest["predecessor"]["revision"] / "release.json"
    _trusted_file(previous_path, 0o600)
    retained = parse_manifest(previous_path.read_bytes())
    before = _expect(*_request(base, "/version"), 200)
    verify_relationship_predecessor(manifest, retained, before)
    _expect(*_request(base, "/health"), 200)
    alias = _alias_version()
    runtime = shared / "runtime.env"
    migration = shared / "migration.env"
    runtime_values = load_protected_env(runtime, "runtime")
    migration_values = load_protected_env(migration, "migration")
    backup_values = load_protected_env(shared / "backup.env", "backup")
    if urlsplit(runtime_values["DATABASE_URL"]).username == urlsplit(migration_values["DATABASE_URL"]).username:
        raise CandidateFailure("runtime and migration database roles must differ")
    if backup_values["PGUSER_BACKUP"] == backup_values["PGUSER_RESTORE"]:
        raise CandidateFailure("backup and restore database roles must differ")
    if not runtime_values.get("TODOIST_CONNECTION_KEY_SECRET_ARN"):
        raise CandidateFailure("existing Lists encryption key configuration is incomplete")
    release = APP_ROOT / "releases" / manifest["revision"]
    release.mkdir(mode=0o700, exist_ok=True)
    _protected_directory(release, 0o700)
    _write_or_verify_bytes(release / "release.json", data)
    receipt_path = release / "relationship-rehearsal.json"
    if receipt_path.exists():
        _trusted_file(receipt_path, 0o600)
        receipt = json.loads(receipt_path.read_text())
        if receipt.get("status") != "relationship-rehearsed" or any(
            receipt.get(key) != manifest[key] for key in ("revision", "image", "predecessor", "migrations")
        ) or receipt.get("aliasVersion") != alias or (
            receipt.get("preMigrationRollback"), receipt.get("postMigrationRollback"),
            receipt.get("relationshipFactsPreserved"), receipt.get("migrationReplayVerified"),
        ) != ("predecessor", "successor-paused", True, True):
            raise CandidateFailure("existing Lists relationship receipt differs")
        backup_name = receipt.get("backupFile", "")
        if not re.fullmatch(manifest["revision"] + r"-relationship-[0-9]{20}Z\.dump", backup_name):
            raise CandidateFailure("existing Lists relationship backup identity differs")
        backup = APP_ROOT / "backups" / backup_name
        _trusted_file(backup, 0o600)
        with backup.open("rb") as source:
            if hashlib.file_digest(source, "sha256").hexdigest() != receipt.get("backupSha256"):
                raise CandidateFailure("existing Lists relationship backup checksum differs")
        print("lists_relationship_rehearsal=reused revision=" + manifest["revision"])
        return
    _verify_image(manifest)
    ingress, tables = _retained_ingress_network(manifest)
    if tables != 8:
        raise CandidateFailure("Lists relationship release requires the accepted 0.12.2 schema")
    paused = render_compose(image=manifest["image"], runtime_env=str(runtime), migration_env=str(migration),
                            port=None, ingress_network=ingress, relationship_writes=False)
    del paused["services"]["migrate"]
    paused_path = release / "compose.relationship-paused.json"
    _write_or_verify_bytes(paused_path, (json.dumps(paused, separators=(",", ":")) + "\n").encode())
    _compose("life2-lists-" + manifest["revision"][:12], paused_path, "config", "--quiet")

    def apply_migrations(scratch):
        if not re.fullmatch(r"lists_restore_[0-9a-f]{16}", scratch):
            raise CandidateFailure("Lists relationship migration rehearsal requires a disposable restore")
        environment = release / "relationship-restore.env"
        username = quote(backup_values["PGUSER_RESTORE"], safe="")
        password = quote(backup_values["PGPASSWORD_RESTORE"], safe="")
        with open(environment, "x", encoding="utf-8", opener=_private_file_opener) as output:
            output.write(f"DATABASE_URL=postgresql://{username}:{password}@postgres:5432/{scratch}\n")
        try:
            _run([DOCKER, "run", "--rm", "--read-only", "--cap-drop=ALL",
                  "--security-opt", "no-new-privileges:true", "--network", "personal-projects-postgresql",
                  "--env-file", str(environment), manifest["image"], "node", "migrate.cjs"], timeout=180)
        finally:
            environment.unlink()

    backup_path = APP_ROOT / "backups" / (manifest["revision"] + "-relationship-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ") + ".dump")
    evidence = perform_relationship_rehearsal(
        predecessor=retained["migrations"], successor=manifest["migrations"], apply_migrations=apply_migrations,
        host=backup_values["PGHOST_HELPER"], port=5432, database=backup_values["PGDATABASE"],
        backup_user=backup_values["PGUSER_BACKUP"], backup_password=backup_values["PGPASSWORD_BACKUP"],
        restore_user=backup_values["PGUSER_RESTORE"], restore_password=backup_values["PGPASSWORD_RESTORE"],
        backup_path=backup_path, bin_dir=pathlib.Path("/usr/bin"),
    )
    verify_relationship_predecessor(manifest, retained, _expect(*_request(base, "/version"), 200))
    _expect(*_request(base, "/health"), 200)
    if _alias_version() != alias:
        raise CandidateFailure("active Lambda alias changed during Lists relationship rehearsal")
    receipt = {
        "schemaVersion": 1, "status": "relationship-rehearsed", "revision": manifest["revision"],
        "image": manifest["image"], "predecessor": manifest["predecessor"], "migrations": manifest["migrations"],
        "preMigrationRollback": evidence["preMigrationRollback"], "postMigrationRollback": evidence["postMigrationRollback"],
        "backupFile": backup_path.name, "backupSha256": evidence["sha256"], "relationshipFactsPreserved": True,
        "migrationReplayVerified": True, "aliasVersion": alias, "retainedIngress": ingress,
        "runtimePortReserved": False, "validatedAt": datetime.now(timezone.utc).isoformat(),
    }
    with open(receipt_path, "x", encoding="utf-8", opener=_private_file_opener) as output:
        json.dump(receipt, output, separators=(",", ":"))
        output.write("\n")
        output.flush()
        os.fsync(output.fileno())
    print("lists_relationship_rehearsal=verified revision=" + manifest["revision"])


def _private_file_opener(path, flags):
    return os.open(path, flags | os.O_NOFOLLOW, 0o600)


def _protected_directory(directory, mode):
    metadata = directory.lstat()
    if not stat.S_ISDIR(metadata.st_mode) or metadata.st_uid != 0 or metadata.st_gid != 0 or stat.S_IMODE(metadata.st_mode) != mode:
        raise CandidateFailure("protected Lists directory metadata is invalid")


def _write_or_verify_bytes(path, data):
    try:
        with open(path, "xb", opener=_private_file_opener) as output:
            output.write(data)
            output.flush()
            os.fsync(output.fileno())
    except FileExistsError:
        _trusted_file(path, 0o600)
        if path.read_bytes() != data:
            raise CandidateFailure("existing Lists relationship stage differs")


def prepare_relationship_retention(staged):
    _require_installed_tools()
    manifest, data = _snapshot_manifest(staged)
    if manifest["schemaVersion"] != 3:
        raise CandidateFailure("relationship admission requires its dedicated release manifest")
    shared = APP_ROOT / "shared"
    for directory, mode in ((APP_ROOT, 0o750), (shared, 0o700), (APP_ROOT / "releases", 0o700), (APP_ROOT / "backups", 0o750)):
        _protected_directory(directory, mode)
    lock = shared / "relationship-rehearsal.lock"
    with open(lock, "a+b", opener=_private_file_opener) as handle:
        _trusted_file(lock, 0o600)
        locked = os.fstat(handle.fileno())
        if (locked.st_dev, locked.st_ino) != (lock.stat().st_dev, lock.stat().st_ino):
            raise CandidateFailure("Lists relationship admission lock changed")
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        if _run([AWS, "sts", "get-caller-identity", "--query", "Account", "--output", "text"]).decode().strip() != ACCOUNT:
            raise CandidateFailure("AWS account identity mismatch")
        _protected_relationship_stage(shared, manifest, data)


def wait_for_public_acceptance(accept, attempts=10):
    # Apache graceful reload can briefly serve the retained generation. Every
    # attempt must still pass the complete exact-identity/authenticated gate.
    for attempt in range(attempts):
        try:
            accept()
            return
        except (CandidateFailure, ValueError, OSError):
            if attempt + 1 == attempts:
                raise
            time.sleep(1)


@contextmanager
def fence_legacy_credential_writes(migration_values, *, psql=pathlib.Path("/usr/bin/psql")):
    """Fence only new override writes while selecting a predecessor that ignores them."""
    parsed = urlsplit(migration_values["DATABASE_URL"])
    environment = dict(os.environ, PGPASSWORD=unquote(parsed.password or ""), PGCONNECT_TIMEOUT="5")
    process = subprocess.Popen(
        [str(psql), "-X", "-q", "-A", "-t", "-v", "ON_ERROR_STOP=1",
         "-h", "127.0.0.1", "-p", str(parsed.port or 5432),
         "-U", unquote(parsed.username or ""), "-d", parsed.path.lstrip("/")],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        text=True, env=environment,
    )
    def exchange(sql, expected):
        if process.poll() is not None:
            raise CandidateFailure("credential cutover fence was lost")
        try:
            process.stdin.write(sql + "\n"); process.stdin.flush()
            if process.stdout.readline().strip() != expected:
                raise CandidateFailure("credential cutover fence is unavailable or occupied")
        except (BrokenPipeError, OSError) as error:
            raise CandidateFailure("credential cutover fence was lost") from error
    def ensure_owned():
        # A read resets the bounded idle lease before any rollback actions.
        exchange("SELECT 'lists_override_fenced';", "lists_override_fenced")
    try:
        exchange(
            "BEGIN; SET LOCAL lock_timeout='5s'; SET LOCAL statement_timeout='10s'; "
            "SET LOCAL idle_in_transaction_session_timeout='15min'; "
            "LOCK TABLE lists_todoist_connections IN SHARE MODE; "
            "SELECT CASE WHEN EXISTS (SELECT 1 FROM lists_todoist_connections) "
            "THEN 'occupied' ELSE 'lists_override_fenced' END;",
            "lists_override_fenced",
        )
        yield ensure_owned
    finally:
        if process.poll() is None:
            try:
                process.stdin.write("ROLLBACK;\n\\q\n"); process.stdin.flush()
            except (BrokenPipeError, OSError):
                pass
            process.stdin.close()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.terminate(); process.wait(timeout=5)
        process.stdout.close()


def restore_ingress_after_failure(site, previous, *, legacy, project, compose_file):
    if legacy:
        # Abort blocked in-flight writes before releasing the fence or routing to old code.
        _compose(project, compose_file, "stop", "api", timeout=180)
    site.write_bytes(previous)
    _run(["/usr/sbin/apache2ctl", "configtest"])
    _run(["/usr/bin/systemctl", "reload", "apache2"])


def activate_upgrade(sha, *, calendar_owner_sentinel=False):
    _require_installed_tools()
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise CandidateFailure("upgrade revision is invalid")
    release = APP_ROOT / "releases" / sha
    manifest_file, result_file = release / "release.json", release / "candidate-result.json"
    _trusted_file(manifest_file, 0o600)
    _trusted_file(result_file, 0o600)
    manifest = parse_manifest(manifest_file.read_bytes())
    result = json.loads(result_file.read_text())
    if manifest["schemaVersion"] != 2 or manifest["version"] != UPGRADE_VERSION or result.get("status") != "candidate-validated" or result.get("revision") != sha or result.get("image") != manifest["image"] or result.get("restoreRehearsed") is not True:
        raise CandidateFailure("upgrade lacks matching restored candidate acceptance")
    port = result.get("port")
    if port not in PORTS:
        raise CandidateFailure("upgrade candidate port is invalid")
    from candidate_smoke import _request, _expect, load_token
    shared = APP_ROOT / "shared"
    primary = load_token(shared / "smoke-primary.jwt")
    from calendar_owner_acceptance import PROFILE, acceptance_context
    expected_profile = PROFILE if calendar_owner_sentinel else "two-genuine-tenant-jwts/v1"
    if result.get("smoke", {}).get("acceptanceProfile", "two-genuine-tenant-jwts/v1") != expected_profile:
        raise CandidateFailure("explicit activation profile must match candidate acceptance")
    foreign = None if calendar_owner_sentinel else load_token(shared / "smoke-foreign.jwt")
    migration_values = load_protected_env(shared / "migration.env", "migration")
    def accept(base):
        with acceptance_context(shared, release, migration_values, base, enabled=calendar_owner_sentinel, expected_revision=sha, expected_version=manifest["version"]) as sentinel:
            version = _expect(*_request(base, "/version"), 200)
            if version.get("version") != manifest["version"] or version.get("revision") != sha:
                raise CandidateFailure("upgrade served identity differs")
            _expect(*_request(base, "/health/heartbeat"), 200)
            _expect(*_request(base, "/v1/loops?status=all", token=primary), 200)
            _expect(*_request(base, "/v1/tags", token=primary), 200)
            _expect(*_request(base, "/v1/task-lists", token=primary), 200)
            connection = _expect(*_request(base, "/v1/todoist/connection", token=primary), 200)
            if connection.get("data", {}).get("canManageConnection") is not True:
                raise CandidateFailure("Todoist management configuration is unavailable")
            _expect(*_request(base, "/v1/loops", token="invalid"), 401)
            if sentinel is None:
                _expect(*_request(base, "/v1/loops", token=foreign), 200)
            loop_id = result.get("smoke", {}).get("loopId")
            if not isinstance(loop_id, str) or not re.fullmatch(r"[0-9a-f-]{36}", loop_id):
                raise CandidateFailure("upgrade lacks persisted Loop evidence")
            _expect(*_request(base, "/v1/loops/" + loop_id, token=primary), 200)
            if sentinel is None:
                _expect(*_request(base, "/v1/loops/" + loop_id, token=foreign), 404)
            else:
                from calendar_owner_acceptance import negative_http
                negative_http(base, primary, sentinel['id'])
    accept("http://127.0.0.1:" + str(port))
    site = pathlib.Path("/etc/apache2/sites-available/life2-lists.conf")
    _trusted_file(site, 0o644)
    previous = site.read_bytes()
    before = _expect(*_request("https://lists.life-sqrd.com", "/version"), 200)
    if before.get("version") not in ("0.9.0", *LEGACY_UPGRADE_VERSIONS, "0.11.0", *PREVIOUS_CALENDAR_VERSIONS, UPGRADE_VERSION) or not isinstance(before.get("revision"), str) or not re.fullmatch(r"[0-9a-f]{40}", before["revision"]):
        raise CandidateFailure("upgrade requires the retained accepted public baseline")
    previous_manifest = APP_ROOT / "releases" / before.get("revision", "invalid") / "release.json"
    _trusted_file(previous_manifest, 0o600)
    previous_identity = parse_manifest(previous_manifest.read_bytes())
    if previous_identity["revision"] != before["revision"] or previous_identity["version"] != before["version"]:
        raise CandidateFailure("retained rollback provenance differs")
    expected_baseline_tables(previous_identity, manifest["migrations"])
    changed = render_ingress_upgrade(previous, port)
    backup = release / "apache-before.conf"
    with backup.open("xb") as out:
        out.write(previous)
    backup.chmod(0o600)
    legacy = before["version"] != UPGRADE_VERSION
    migration_values = load_protected_env(shared / "migration.env", "migration")
    fence = fence_legacy_credential_writes(migration_values) if legacy else nullcontext(None)
    with fence as ensure_fenced:
        try:
            site.write_bytes(changed)
            _run(["/usr/sbin/apache2ctl", "configtest"])
            _run(["/usr/bin/systemctl", "reload", "apache2"])
            wait_for_public_acceptance(lambda: accept("https://lists.life-sqrd.com"))
            if ensure_fenced is not None:
                ensure_fenced()
            receipt = {"status": "activated", "revision": sha, "image": manifest["image"], "port": port, "previousRevision": before["revision"], "activatedAt": datetime.now(timezone.utc).isoformat(), "acceptanceProfile": expected_profile, "secondPrincipalPositiveProven": not calendar_owner_sentinel}
            with (release / "activation.json").open("x") as out:
                json.dump(receipt, out)
            (release / "activation.json").chmod(0o600)
            print("lists_upgrade=activated revision=" + sha)
        except Exception:
            if ensure_fenced is not None:
                ensure_fenced()
            restore_ingress_after_failure(
                site, previous, legacy=legacy,
                project="life2-lists-" + sha[:12], compose_file=release / "compose.generated.json",
            )
            raise


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("staged_manifest", type=pathlib.Path, nargs="?")
    parser.add_argument("--activate")
    parser.add_argument("--prepare-section-release", action="store_true")
    parser.add_argument("--activate-section-release")
    parser.add_argument("--rollback-section-release")
    parser.add_argument("--section-preflight", action="store_true")
    parser.add_argument("--prepare-relationship-retention", action="store_true", help="Rehearse release migration in a scratch restore without activating it")
    parser.add_argument("--calendar-owner-sentinel", action="store_true", help="Explicit limited Calendar profile; never equivalent to two-principal proof")
    args = parser.parse_args()
    try:
        if args.prepare_section_release or args.activate_section_release is not None or args.rollback_section_release is not None or args.section_preflight:
            if args.activate is not None or args.prepare_relationship_retention or args.calendar_owner_sentinel:
                raise CandidateFailure("select the dedicated section operation only")
            import section_release
            arguments = []
            if args.prepare_section_release:
                if args.staged_manifest is None or args.activate_section_release is not None or args.rollback_section_release is not None or args.section_preflight:
                    raise CandidateFailure("select section preparation only")
                arguments = ["--prepare", str(args.staged_manifest)]
            elif args.staged_manifest is None and (args.activate_section_release is not None) != (args.rollback_section_release is not None):
                arguments = ["--activate", args.activate_section_release] if args.activate_section_release is not None else ["--rollback", args.rollback_section_release]
                if args.section_preflight:
                    arguments.append("--preflight")
            else:
                raise CandidateFailure("select one section release operation")
            section_release.main(arguments)
        elif args.prepare_relationship_retention:
            if args.staged_manifest is None or args.activate is not None or args.calendar_owner_sentinel:
                raise CandidateFailure("select the dedicated relationship rehearsal only")
            prepare_relationship_retention(args.staged_manifest)
        elif args.activate is not None and args.staged_manifest is None:
            activate_upgrade(args.activate, calendar_owner_sentinel=args.calendar_owner_sentinel)
        elif args.staged_manifest is not None and args.activate is None:
            stage_candidate(args.staged_manifest, calendar_owner_sentinel=args.calendar_owner_sentinel)
        else:
            raise CandidateFailure("select one release operation")
    except Exception:
        parser.exit(1, "lists_candidate=failed; active Lambda alias unchanged by this tool\n")


if __name__ == "__main__":
    main()
