"""Protected Lists relationship cutover. Production verification is passive."""

import argparse
import fcntl
import hashlib
import json
import os
import pathlib
import re
import tempfile
import time
from datetime import datetime, timezone

import host_candidate as host
from backup_restore import _relationship_state, relationship_rollback_mode
from candidate_smoke import _expect, _request
from release_contract import load_protected_env, parse_manifest

BASE = "https://lists.life-sqrd.com"
SITE = pathlib.Path("/etc/apache2/sites-available/life2-lists.conf")
HOLD_RULE = b"    RewriteEngine On\n    RewriteRule ^ - [R=503,L]\n"


def held_apache_configuration(original, port):
    if port not in host.PORTS or HOLD_RULE in original:
        raise ValueError("unexpected Lists ingress generation")
    host_name = b"ServerName lists.life-sqrd.com"
    if original.count(host_name) != 1 or original.count(b"</VirtualHost>") != 1:
        raise ValueError("expected one Lists VirtualHost")
    targets = re.findall(rb"http://127\.0\.0\.1:(4324[01])/", original)
    if targets != [str(port).encode()] * 2:
        raise ValueError("Lists ingress does not match the retained application")
    return re.sub(rb"(?m)^(\s*ServerName lists\.life-sqrd\.com[^\S\n]*\n)", rb"\1" + HOLD_RULE, original)


def apply_ingress(contents):
    with tempfile.NamedTemporaryFile(dir=SITE.parent, prefix=".life2-lists.", delete=False) as file:
        path = pathlib.Path(file.name)
        try:
            os.fchmod(file.fileno(), 0o644)
            file.write(contents)
            file.flush()
            os.fsync(file.fileno())
            os.replace(path, SITE)
        finally:
            path.unlink(missing_ok=True)
    host._run(["/usr/sbin/apache2ctl", "configtest"])
    host._run(["/usr/bin/systemctl", "reload", "apache2"])


def passive_version(base, version, revision):
    served = _expect(*_request(base, "/version"), 200)
    if served.get("version") != version or served.get("revision") != revision:
        raise ValueError("Lists identity differs from the selected generation")
    ready = _expect(*_request(base, "/health/heartbeat"), 200)
    if ready.get("status") != "healthy" or ready.get("component") != "lists-service":
        raise ValueError("Lists heartbeat is unavailable")


def wait_for(check, attempts=15):
    for attempt in range(attempts):
        try:
            check()
            return
        except (ValueError, OSError):
            if attempt + 1 == attempts:
                raise
            time.sleep(2)


def session_count(database, *, active_only=False):
    if not re.fullmatch(r"[a-z][a-z0-9_]{0,62}", database):
        raise ValueError("unexpected Lists PostgreSQL database identity")
    predicate = " AND backend_type='client backend' AND state IS DISTINCT FROM 'idle'" if active_only else ""
    sql = "SELECT count(*) FROM pg_stat_activity WHERE datname='" + database + "'" + predicate
    return int(host._run([host.DOCKER, "exec", "postgres", "psql", "-XAt",
                          "-U", "postgres", "-d", "postgres", "-c", sql]))


def verify_container(revision, port):
    name = "life2-lists-" + revision[:12] + "-api-1"
    form = ('{{.State.Running}} {{index .Config.Labels "com.docker.compose.project"}} '
            '{{index .Config.Labels "com.docker.compose.service"}} {{json .HostConfig.PortBindings}}')
    result = host._run([host.DOCKER, "inspect", "--format", form, name]).decode().split(maxsplit=3)
    if result[:3] != ["true", "life2-lists-" + revision[:12], "api"] or len(result) != 4:
        raise ValueError("Lists predecessor container identity differs")
    if json.loads(result[3]) != {"3000/tcp": [{"HostIp": "127.0.0.1", "HostPort": str(port)}]}:
        raise ValueError("Lists predecessor container exposes an unexpected listener")
    return name


def verified_receipt(root, manifest):
    path = root / "relationship-rehearsal.json"
    host._trusted_file(path, 0o600)
    receipt = json.loads(path.read_text())
    if receipt.get("status") != "relationship-rehearsed" or any(
        receipt.get(key) != manifest[key] for key in ("image", "revision", "predecessor", "migrations")
    ) or not receipt.get("relationshipFactsPreserved") or not receipt.get("migrationReplayVerified"):
        raise ValueError("Lists relationship receipt identity is incomplete")
    if receipt.get("postMigrationRollback") != "successor-paused":
        raise ValueError("Lists receipt lacks the safe rollback mode")
    backup = receipt.get("backupFile", "")
    if not re.fullmatch(manifest["revision"] + r"-relationship-[0-9]{8}T[0-9]{12}Z\.dump", backup):
        raise ValueError("Lists receipt has an unknown backup name")
    backup_path = host.APP_ROOT / "backups" / backup
    host._trusted_file(backup_path, 0o600)
    with backup_path.open("rb") as file:
        if hashlib.file_digest(file, "sha256").hexdigest() != receipt.get("backupSha256"):
            raise ValueError("Lists rehearsal backup checksum changed")
    return receipt


def cutover(revision, standby_revision, port, *, preflight=False):
    host._require_installed_tools()
    host._trusted_file(host.INSTALLED_ROOT / "relationship_cutover.py", 0o755)
    if not all(re.fullmatch(r"[0-9a-f]{40}", value) for value in (revision, standby_revision)):
        raise ValueError("expected exact Lists release and standby revisions")
    if port not in host.PORTS:
        raise ValueError("expected the current Lists ingress port")
    app = host.APP_ROOT
    root = app / "releases" / revision
    manifest_file = root / "release.json"
    host._trusted_file(manifest_file, 0o600)
    manifest = parse_manifest(manifest_file.read_bytes())
    if manifest["revision"] != revision or manifest["schemaVersion"] != 3:
        raise ValueError("this command accepts only the prepared relationship successor")
    receipt = verified_receipt(root, manifest)
    if host._alias_version() != receipt["aliasVersion"]:
        raise ValueError("Lists Lambda alias changed since the rehearsal")

    prior = manifest["predecessor"]
    prior_manifest = app / "releases" / prior["revision"] / "release.json"
    host._trusted_file(prior_manifest, 0o600)
    retained = parse_manifest(prior_manifest.read_bytes())
    host.verify_relationship_predecessor(manifest, retained, _expect(*_request(BASE, "/version"), 200))
    passive_version(BASE, prior["version"], prior["revision"])
    ingress, tables = host._retained_ingress_network(manifest)
    if ingress != receipt["retainedIngress"] or tables != 8:
        raise ValueError("Lists ingress or predecessor schema plan changed")
    previous = verify_container(prior["revision"], port)
    other_port, = set(host.PORTS) - {port}
    standby = verify_container(standby_revision, other_port)
    live = host._run([host.DOCKER, "ps", "--filter", "label=com.docker.compose.service=api",
                      "--format", "{{.Names}}"]).decode().splitlines()
    if {name for name in live if name.startswith("life2-lists-")} != {previous, standby}:
        raise ValueError("unexpected active Lists generations")
    standby_version = _expect(*_request(f"http://127.0.0.1:{other_port}", "/version"), 200)
    if standby_version.get("revision") != standby_revision or standby == previous:
        raise ValueError("Lists standby identity differs")
    host._trusted_file(SITE, 0o644)
    original = SITE.read_bytes()
    held = held_apache_configuration(original, port)

    shared = app / "shared"
    values = load_protected_env(shared / "backup.env", "backup")
    database = values["PGDATABASE"]

    def state():
        return _relationship_state(
            pathlib.Path("/usr/bin"), host=values["PGHOST_HELPER"], port=5432, database=database,
            user=values["PGUSER_BACKUP"], password=values["PGPASSWORD_BACKUP"],
        )

    def mode(current):
        return relationship_rollback_mode(
            current["ledger"], current["guards"], retained["migrations"], manifest["migrations"],
        )

    def preserved(current, before):
        if any(current[key] != before[key] for key in ("references", "assignments")):
            raise ValueError("Lists original relationship facts changed during migration")

    project = "life2-lists-" + revision[:12]
    loopback = f"http://127.0.0.1:{port}"
    compose_paths = {}
    for label, writes in (("paused", False), ("enabled", True)):
        compose = host.render_compose(
            image=manifest["image"], runtime_env=str(shared / "runtime.env"),
            migration_env=str(shared / "migration.env"), port=port,
            ingress_network=receipt["retainedIngress"], relationship_writes=writes,
        )
        file = root / f"compose.relationship-cutover-{label}.json"
        host._write_or_verify_bytes(file, (json.dumps(compose) + "\n").encode())
        host._compose(project, file, "config", "--quiet")
        compose_paths[label] = file

    def start_successor(label):
        host._compose(project, compose_paths[label], "up", "--detach", "--wait",
                      "--wait-timeout", "90", "api", timeout=120)
        passive_version(loopback, manifest["version"], revision)
        mode_var = 'LISTS_RELATIONSHIP_ARCHIVE_WRITES'
        form = ('{{range .Config.Env}}{{if eq (index (split . "=") 0) "' + mode_var +
                '"}}{{println .}}{{end}}{{end}}')
        effective = host._run([host.DOCKER, "inspect", "--format", form, project + "-api-1"]).decode().strip()
        if effective != mode_var + "=" + str(label == "enabled").lower():
            raise ValueError("Lists archive mode differs from the intended selection")

    outcome = root / "relationship-cutover.json"
    if outcome.exists():
        raise ValueError("an existing Lists activation receipt needs reconciliation")
    if mode(state()) != "predecessor":
        raise ValueError("Lists live schema was changed before this cutover")

    if preflight:
        print("lists_relationship_cutover=preflight-passed; current schema and ingress retained")
        return
    host._write_or_verify_bytes(root / "relationship-apache-before.conf", original)
    print("lists_relationship_cutover=verified-intent", flush=True)
    stopped = []
    before = None
    try:
        apply_ingress(held)
        wait_for(lambda: _expect(*_request(BASE, "/health/heartbeat"), 503))
        for _ in range(15):
            if session_count(database, active_only=True) == 0:
                time.sleep(1)
                if session_count(database, active_only=True) == 0:
                    break
            time.sleep(1)
        else:
            raise ValueError("Lists active database work did not drain")
        print("lists_relationship_cutover=ingress-held", flush=True)
        for name in (previous, standby):
            stopped.append(name)
            host._run([host.DOCKER, "stop", "--time", "30", name], timeout=40)
        if session_count(database) != 0:
            raise ValueError("unaccounted Lists database sessions remain")
        print("lists_relationship_cutover=writers-stopped", flush=True)
        before = state()
        if mode(before) != "predecessor":
            raise ValueError("Lists live migration ledger changed before selection")
        host._compose(project, compose_paths["paused"], "--profile", "migration",
                      "run", "--rm", "migrate", timeout=180)
        migrated = state()
        if mode(migrated) != "successor-paused":
            raise ValueError("Lists successor ledger is incomplete")
        preserved(migrated, before)
        print("lists_relationship_cutover=successor-ledger-verified", flush=True)
        start_successor("paused")
        start_successor("enabled")
        if host._alias_version() != receipt["aliasVersion"]:
            raise ValueError("Lists Lambda alias changed during activation")
        apply_ingress(original)
        wait_for(lambda: passive_version(BASE, manifest["version"], revision))
        evidence = {
            "status": "active", "revision": revision, "image": manifest["image"], "port": port,
            "previousRevision": prior["revision"], "standbyRevision": standby_revision,
            "migrationNames": sorted(migrated["ledger"]), "relationshipWrites": True,
            "heldPredecessors": stopped, "backupSha256": receipt["backupSha256"],
            "verifiedAt": datetime.now(timezone.utc).isoformat(),
        }
        host._write_or_verify_bytes(outcome, (json.dumps(evidence) + "\n").encode())
    except Exception:
        apply_ingress(held)
        try:
            current = state()
            selected = mode(current)
            if selected == "predecessor":
                if stopped:
                    host._run([host.DOCKER, "start", *stopped])
                wait_for(lambda: passive_version(loopback, prior["version"], prior["revision"]))
            else:
                if before is None:
                    raise ValueError("Lists migration effect is ambiguous")
                preserved(current, before)
                start_successor("paused")
            apply_ingress(original)
            if selected == "predecessor":
                wait_for(lambda: passive_version(BASE, prior["version"], prior["revision"]))
            else:
                wait_for(lambda: passive_version(BASE, manifest["version"], revision))
        except Exception:
            apply_ingress(held)
            print("lists_relationship_cutover=held; verify exact ledger before selecting a runtime")
            raise
        print("lists_relationship_cutover=rolled-back mode=" + selected)
        raise
    print("lists_relationship_cutover=enabled revision=" + revision)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("revision")
    parser.add_argument("--standby-revision", required=True)
    parser.add_argument("--active-port", required=True, type=int)
    parser.add_argument("--preflight", action="store_true")
    args = parser.parse_args()
    lock = host.APP_ROOT / "shared" / "relationship-rehearsal.lock"
    with open(lock, "a+b", opener=host._private_file_opener) as handle:
        host._trusted_file(lock, 0o600)
        actual = os.fstat(handle.fileno())
        expected = lock.stat()
        if (actual.st_dev, actual.st_ino) != (expected.st_dev, expected.st_ino):
            parser.exit(1, "Lists lock identity changed\n")
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            cutover(args.revision, args.standby_revision, args.active_port, preflight=args.preflight)
        except Exception:
            parser.exit(1, "Lists cutover did not complete; independently reconcile its protected receipts\n")


if __name__ == "__main__":
    main()
