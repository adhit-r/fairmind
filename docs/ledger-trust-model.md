# Ledger trust model

Each organisation's governance ledger (`ledger_entries`) is a SHA-256 hash chain: every entry's hash covers its own fields and the previous entry's hash (`ledger_service.check`). The chain alone shows that an entry was changed or removed in the middle. It cannot show that the end was cut off, or that someone changed an entry and then recomputed every hash after it, because both leave a chain that is valid from start to end. Anyone who can write the database can do either.

Signed checkpoints close that gap. A checkpoint is the chain head (`org_id`, `seq`, `head` hash, `at` time) signed with Ed25519 by a key the database does not hold. The auditor keeps the checkpoints outside the platform and checks the chain against them later.

## How it works

- The operator sets `FAIRMIND_LEDGER_CHECKPOINT_KEY` on the server: the base64url form of a 32-byte Ed25519 seed. Any 32 random bytes will do, for example `python -c "import base64,os;print(base64.urlsafe_b64encode(os.urandom(32)).rstrip(b'=').decode())"`. The key lives in the server environment or a secret store, never in the database.
- A manager calls `POST /api/v1/packs/ledger/checkpoint`. It returns the signed checkpoint and the public key as a JWK. The platform stores nothing; the auditor saves the JSON. A broken chain is never signed.
- The auditor pins the public key once, when first given it, and keeps every checkpoint received.
- To check, the auditor sends the checkpoints and the pinned key to `POST /api/v1/packs/ledger/verify`, or checks an inspection pack offline without the platform:

  ```bash
  pip install 'fairmind-cli[checkpoints]'
  fairmind verify pack.json --checkpoints checkpoints.json --key pinned.jwk
  ```

  `checkpoints.json` is a JSON list of checkpoints, or of the saved `/ledger/checkpoint` answers. `pinned.jwk` is the public key as first received; never take it from the pack. The CLI carries its own copy of the check, with the same verdicts as `ledger_service.check(chain, checkpoints, jwk)`; `apps/backend/tests/test_offline_verifier_cross_check.py` runs both on the same packs and requires the same answer. Signatures are checked as `Ed25519EvidenceVerifier` checks them for trusted-issuer evidence: exact JWK shape, canonical unpadded base64url.

## Workflow runs

Each workflow run has its own hash chain of events (`workflow_run_events`): who submitted each step (`submittedBy`, a user id or `agent`), how the agent drafted it (`mode`: `llm` or `rules`, with the provider, model and prompt hash for `llm`), whether rules chose the branch because the model named none (`routeBy: rules`), and who decided each gate (`decidedBy`). From pack version 4, every done run in the pack carries its events with the fields their hashes cover, and the verifier recomputes each chain.

A run chain alone has the same gap as the ledger: rewrite an event and recompute the rest, and it checks out. So when a run finishes, its final head (`events`, `head`) is appended to the organisation ledger as a `workflow_run.completed` entry. The verifier compares each run's recomputed head with that entry (`onLedger`), and the checkpoints bind the entry. Changing who submitted a step or how it was drafted then needs a matching ledger rewrite, which a checkpoint at or after that entry catches.

## Assumed protected

1. **The signing key.** Whoever holds it can sign any head. It must not be readable through database access or database backups.
2. **The exported checkpoints and the pinned public key.** The auditor keeps them where the platform operator cannot change them. A checkpoint the auditor no longer has protects nothing.
3. **The verifier.** The offline check (`fairmind verify`), or the platform code that runs `/ledger/verify`, is not altered. An auditor who doubts the platform runs the check offline.

## Detected

Tested in `apps/backend/tests/test_ledger_checkpoints.py` (platform), `apps/cli/tests/test_cli.py` (offline CLI) and `apps/backend/tests/test_offline_verifier_cross_check.py` (both agree).

| Tampering | Reported as |
|---|---|
| Entries removed from the end, down to below a checkpoint's `seq` | `truncated`: the checkpoint seqs past the new end |
| An entry changed and every later hash recomputed, at or before a checkpoint | `rewritten`: the checkpoint seqs whose hash no longer matches |
| An entry changed or removed without recomputing | `brokenAt`: the first seq that no longer links (as before) |
| A checkpoint edited, signed by another key, or for another organisation | `untrusted`: those checkpoint seqs |
| A run event changed without recomputing | the run's `brokenAt`: the first event seq that no longer links |
| A run event changed and the run's later hashes recomputed | the run's `onLedger` is false |
| The same, with the ledger entry for the run recomputed too | `rewritten` on a checkpoint at or after that entry |

Any of these makes the result invalid (`valid` false on the platform, `intact` false and exit code 1 in the CLI).

## Not detected

- **Changes after the last checkpoint.** Entries newer than the newest checkpoint can be removed or rewritten unseen. How often to take checkpoints sets how much of the log is exposed.
- **An attacker who holds the signing key.** They can rewrite the chain and sign fresh checkpoints for it; these verify. The auditor still detects it if they kept the earlier checkpoints, since those no longer match. The test `test_out_of_scope_whoever_holds_the_key_can_rewrite_chain_and_checkpoints` records this limit.
- **Runs finished before anchoring.** Runs that finished before `workflow_run.completed` entries existed have no head on the ledger (`onLedger` is null; the CLI lists them). Their chains are checked, but a recomputed chain is not caught.
- **A run left out of the pack.** The verifier checks the runs the pack holds. A done run removed from the database still has its `workflow_run.completed` entry, but nothing reports the missing run. Rejected runs are left out of packs by design.
- **Entries never written.** The ledger records what the platform appended. An action that bypassed `ledger_service.append` leaves no entry to check.
- **Timing.** The `at` time is the server's clock at signing. It shows when the server says it signed, not a trusted timestamp.
- **Key rotation.** There is no rotation or revocation for checkpoint keys yet. If the key leaks, checkpoints the auditor received after the leak are suspect; those received before it still bind the chain up to their seq. Start a new key and have the auditor pin it.
