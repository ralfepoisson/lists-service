#!/usr/bin/env python3
"""Stage and select the protected Lists release on the existing Packing schema."""

import argparse
import hashlib
import json
import os
import pathlib
import re
import socket

import backup_restore
import host_candidate as host
import packing_release as packing
import section_release as shared
from candidate_smoke import _expect, _request
from relationship_cutover import SITE, apply_ingress, wait_for
from release_contract import PACKING_SUCCESSOR_VERSION, parse_manifest

PORT = host.PACKING_SUCCESSOR_PORT


def release_dir(revision):
    if not re.fullmatch(r"[a-f0-9]{40}", revision):
        raise ValueError("exact Lists revision required")
    return host.APP_ROOT / "releases" / revision


def inspect_predecessor(manifest, backup):
    path = release_dir(manifest["predecessor"]["revision"])
    host._protected_directory(path, 0o700)
    manifest_path = path / "release.json"
    host._trusted_file(manifest_path, 0o600)
    previous = parse_manifest(manifest_path.read_bytes())
    if (previous["schemaVersion"] != 5
            or manifest["predecessor"] != {key: previous[key] for key in ("version", "revision", "image")}
            or previous["migrations"] != manifest["migrations"]):
        raise ValueError("protected Packing predecessor or migration identities differ")
    compose = packing.read_private_json(path / packing.PREVIOUS_COMPOSE)
    network = shared.verify_ingress_network(compose, previous)
    verify_service(previous, packing.PORT)
    connection = dict(host=backup["PGHOST_HELPER"], port=5432, database=backup["PGDATABASE"],
                      user=backup["PGUSER_BACKUP"], password=backup["PGPASSWORD_BACKUP"])
    state = backup_restore._relationship_state(packing.PG_BIN, **connection)
    if (state["ledger"] != previous["migrations"] or state["guards"] is not True
            or backup_restore._public_table_count(packing.PG_BIN, **connection) != 12):
        raise ValueError("live Lists must retain the exact approved Packing schema")
    return previous, network


def check_development_admission(manifest_sha, revision):
    directory = host.APP_ROOT / "development-release-evidence"
    host._protected_directory(directory, 0o700)
    approval = packing.read_private_json(directory / f"{revision}.json")
    hashes = ("functionalDevelopmentReceiptSha256", "rollbackDevelopmentReceiptSha256")
    if (set(approval) != {"schemaVersion", "environment", "revision", "manifestSha256", *hashes}
            or approval["schemaVersion"] != 1 or approval["environment"] != "isolated-development"
            or approval["revision"] != revision or approval["manifestSha256"] != manifest_sha
            or any(not re.fullmatch(r"[a-f0-9]{64}", str(approval[key])) for key in hashes)):
        raise ValueError("missing exact Lists development admission")


def api_compose(directory, manifest, network):
    # This release has no schema changes. The generated Compose has no migrator.
    config = host.render_compose(
        image=manifest["image"], runtime_env=str(directory / "runtime.env"),
        migration_env=str(directory / "migration.env"), port=PORT,
        ingress_network=network, relationship_writes=True, packing=True)
    del config["services"]["migrate"]
    return config


def verify_service(manifest, port):
    container = shared.verify_running(manifest, port)
    health = host._run([host.DOCKER, "inspect", "--format", "{{.State.Health.Status}}", container])
    if health.decode().strip() != "healthy":
        raise ValueError("Lists container health check is unavailable")
    verify_version(f"http://127.0.0.1:{port}", manifest)


def verify_version(base, manifest):
    served = _expect(*_request(base, "/version"), 200)
    if (served.get("component") != "lists-service"
            or any(served.get(key) != manifest[key] for key in ("version", "revision"))):
        raise ValueError("Lists version does not match the protected release")


def select_route(current, target, old_route, new_route, *, rollback):
    try:
        apply_ingress(new_route)
        wait_for(lambda: verify_version(packing.BASE, target))
    except Exception:
        if not rollback and SITE.read_bytes() == new_route:
            apply_ingress(old_route)
            wait_for(lambda: verify_version(packing.BASE, current))
        raise


def stage(staged_path):
    directory, _, _, backup = shared.protected_context()
    manifest, data = host._snapshot_manifest(staged_path)
    if manifest["schemaVersion"] != 6 or manifest["version"] != PACKING_SUCCESSOR_VERSION:
        raise ValueError("expected the same-schema successor manifest")
    revision = manifest["revision"]
    identity = hashlib.sha256(data).hexdigest()
    check_development_admission(identity, revision)
    previous, network = inspect_predecessor(manifest, backup)
    verify_version(packing.BASE, previous)
    host._trusted_file(SITE, 0o644)
    original = SITE.read_bytes()
    packing.render_successor_ingress(original)
    alias = host._alias_version()
    with socket.socket() as probe:
        # Docker still enforces the binding atomically when it starts.
        probe.bind(("127.0.0.1", PORT))

    host._verify_image(manifest)
    release = release_dir(revision)
    release.mkdir(mode=0o700)
    host._protected_directory(release, 0o700)
    host._write_or_verify_bytes(release / "release.json", data)
    host._write_or_verify_bytes(release / "apache-before.conf", original)
    compose = release / "compose.generated.json"
    shared.write_json(compose, api_compose(directory, manifest, network))
    project = "life2-lists-" + revision[:12]
    host._compose(project, compose, "config", "--quiet")
    shared.write_json(release / "stage-intent.json",
                      {"manifestSha256": identity, "port": PORT, "aliasVersion": alias})
    # Any uncertain start stays tied to this exact intent for inspection before retry.
    host._compose(project, compose, "up", "--detach", "--wait", "--wait-timeout", "120", "api", timeout=150)
    verify_service(manifest, PORT)
    if SITE.read_bytes() != original or host._alias_version() != alias:
        raise ValueError("Lists ingress or alias changed during staging")
    inspect_predecessor(manifest, backup)
    verify_version(packing.BASE, previous)
    shared.write_json(release / "staged.json", {"manifestSha256": identity, "port": PORT,
                                               "aliasVersion": alias})
    print("lists_successor=staged revision=" + revision)


def switch(revision, *, rollback):
    directory, _, _, backup = shared.protected_context()
    release = release_dir(revision)
    host._protected_directory(release, 0o700)
    path = release / "release.json"
    host._trusted_file(path, 0o600)
    data = path.read_bytes()
    manifest = parse_manifest(data)
    if manifest["schemaVersion"] != 6 or manifest["version"] != PACKING_SUCCESSOR_VERSION or manifest["revision"] != revision:
        raise ValueError("unexpected Lists release manifest")
    identity = hashlib.sha256(data).hexdigest()
    check_development_admission(identity, revision)
    previous, network = inspect_predecessor(manifest, backup)
    alias = host._alias_version()
    stage_receipt = {"manifestSha256": identity, "port": PORT, "aliasVersion": alias}
    if packing.read_private_json(release / "staged.json") != stage_receipt:
        raise ValueError("Lists stage receipt or alias differs")
    if packing.read_private_json(release / "compose.generated.json") != api_compose(directory, manifest, network):
        raise ValueError("staged Lists Compose differs from the admitted configuration")
    host._trusted_file(release / "apache-before.conf", 0o600)
    original = (release / "apache-before.conf").read_bytes()
    candidate = packing.render_successor_ingress(original)
    current, target = (manifest, previous) if rollback else (previous, manifest)
    old_route, new_route = (candidate, original) if rollback else (original, candidate)
    host._trusted_file(SITE, 0o644)
    allowed_routes = (old_route, new_route) if rollback else (old_route,)
    if SITE.read_bytes() not in allowed_routes:
        raise ValueError("Lists site does not match either recorded route")
    outcome = release / ("rollback.json" if rollback else "activation.json")
    if outcome.exists() or outcome.is_symlink():
        raise ValueError("reconcile the existing Lists route-switch receipt")
    if not rollback:
        receipt = packing.read_private_json(release / "protected-backup.json")
        archive = receipt.get("backupFile", "")
        if (receipt.get("manifestSha256") != identity
                or not re.fullmatch(revision + r"-packing-successor-[0-9]{8}T[0-9]{12}Z\.dump", archive)):
            raise ValueError("protected Lists backup does not match the candidate")
        shared.verify_backup_receipt(receipt, archive)
    intent = release / "activation-intent.json"
    expected_intent = {
        **stage_receipt,
        "previousRouteSha256": hashlib.sha256(original).hexdigest(),
        "candidateRouteSha256": hashlib.sha256(candidate).hexdigest(),
    }
    if rollback:
        # The exact route and intent can establish a switched route after an
        # interruption even when activation never reached its success receipt.
        if packing.read_private_json(intent) != expected_intent:
            raise ValueError("Lists rollback does not match the recorded route-switch intent")
    else:
        verify_service(manifest, PORT)
        verify_version(packing.BASE, current)
        host._write_or_verify_bytes(
            intent, (json.dumps(expected_intent, sort_keys=True) + "\n").encode())
        directory_fd = os.open(release, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    if SITE.read_bytes() not in allowed_routes or host._alias_version() != alias:
        raise ValueError("Lists site or alias changed after recording the route-switch intent")
    select_route(current, target, old_route, new_route, rollback=rollback)
    if SITE.read_bytes() != new_route or host._alias_version() != alias:
        raise ValueError("Lists site or alias changed during selection")
    shared.write_json(outcome, {"manifestSha256": identity, "servedRevision": target["revision"]})
    print("lists_successor=selected revision=" + target["revision"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    operation = parser.add_mutually_exclusive_group(required=True)
    operation.add_argument("--stage", type=pathlib.Path)
    operation.add_argument("--activate")
    operation.add_argument("--rollback")
    args = parser.parse_args()
    try:
        installed = host.INSTALLED_ROOT / "packing_successor.py"
        if pathlib.Path(__file__).resolve() != installed:
            raise ValueError("protected installed Lists successor tool required")
        host._trusted_file(installed, 0o755)
        host._trusted_file(host.INSTALLED_ROOT / "packing_release.py", 0o755)
        with shared.release_lock():
            if args.stage:
                stage(args.stage)
            else:
                switch(args.rollback or args.activate, rollback=args.rollback is not None)
    except Exception as error:
        parser.exit(1, f"lists_successor=failed stage={type(error).__name__}; reconcile exact receipts\n")


if __name__ == "__main__":
    main()
