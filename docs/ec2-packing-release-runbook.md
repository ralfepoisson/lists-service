# Packing Lists production release

Packing Lists 0.16.0 requires the exact published Sections 0.14.0 release and
unchanged migrations 001–009. Schema manifest 5 adds only migration 010. The
protected Packing runner shares the existing Lists release lock. The Sections
runner remains restricted to its own same-schema operation. Keep both retained
generations on their existing listeners. Packing uses loopback port 43242.

Run the normal candidate CI and immutable ARM64 publisher from clean released
main with `LISTS_PACKING_PREDECESSOR_MANIFEST` set to the protected Sections
manifest. Use the existing approved publishing profile, provenance, SBOM, and
image scan checks. Install the exact reviewed host tools using the root-controlled
installer after preserving the installed tool hashes and rollback copies.

Stage the digest-pinned manifest using the existing candidate staging script.
Preparation verifies the running Sections predecessor, immutable image labels
and migration hashes, List-specific route and datastore identities, and retained
write mode. It creates a fresh custom-format backup and restores it into an
exactly tracked disposable database. Apply migration 010 twice there and run the
retained Sections migration runner to prove compatibility with the upgraded
copy. Check the original relationship data, full migration ledger and table
counts, then independently verify scratch database absence. The protected
receipt binds the archive, restore cleanup ledger, revisions, alias and route.
Only proceed with that exact receipt within its 30-minute admission window.

Install a fresh normal-member acceptance JWT root-owned mode 0600 at
`/srv/apps/life2-lists/releases/<revision>/acceptance.jwt`. Keep it on the host
and remove the exact file in the release operator's finally step. Read back
its absence. Run the preflight before authorizing the exact activation command.

```sh
sudo /usr/local/libexec/life2-lists/packing_release.py --activate <revision> --preflight
sudo /usr/local/libexec/life2-lists/packing_release.py --activate <revision>
sudo /usr/local/libexec/life2-lists/packing_release.py --rollback <revision> --preflight
```

Activation binds migration intent to the release, backup and 010 checksum,
applies the single pending transaction with bounded locks and reads back the
exact 12-table ledger. It starts the immutable candidate and requires exact
identity, readiness, invalid-token rejection and genuine authenticated Packing
collection reads before switching the two Lists Apache targets. After reload it
repeats these checks through canonical HTTPS. If activation fails, reconcile
the intent, observed ledger, candidate, and both routes before resuming.
Failure before ingress leaves Sections serving. Failure after ingress restores
the saved Sections route and verifies its served revision.

On rollback, restore only the original Lists ingress after verifying both
running images and the upgraded schema. The old service can continue using its
first nine migrations. Keep migration 010 and all packing records in place.
Once Lists passes, activate the qualified Webapp using its own protected
publisher and activator. Roll Webapp back before Lists if both need recovery.

The permanent Standard template import is a separate approved business write.
Use the exact private capture digest and independently verified owner account.
Replay the importer and check that it returns the same template ID, then read
the exact ordered source content independently through the owner's Lists API.
Leave the capture, tokens and contents out of release logs and source control.
