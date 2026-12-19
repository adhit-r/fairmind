# Ledger trust model

Each organisation's governance ledger (`ledger_entries`) is a SHA-256 hash chain: every entry's hash covers its own fields and the previous entry's hash (`ledger_service.check`). The chain alone shows that an entry was changed or removed in the middle. It cannot show that the end was cut off, or that someone changed an entry and then recomputed every hash after it, because both leave a chain that is valid from start to end. Anyone who can write the database can do either.

Signed checkpoints close that gap. A checkpoint is the chain head (`org_id`, `seq`, `head` hash, `at` time) signed with Ed25519 by a key the database does not hold. The auditor keeps the checkpoints outside the platform and checks the chain against them later.

## How it works

- The operator sets `FAIRMIND_LEDGER_CHECKPOINT_KEY` on the server: the base64url form of a 32-byte Ed25519 seed. Any 32 random bytes will do, for example `python -c "import base64,os;print(base64.urlsafe_b64encode(os.urandom(32)).rstrip(b'=').decode())"`. The key lives in the server environment or a secret store, never in the database.
- A manager calls `POST /api/v1/packs/ledger/checkpoint`. It returns the signed checkpoint and the public key as a JWK. The platform stores nothing; the auditor saves the JSON. A broken chain is never signed.
- The auditor pins the public key once, when first given it, and keeps every checkpoint received.
- To check, the auditor sends the checkpoints and the pinned key to `POST /api/v1/packs/ledger/verify`, or runs `ledger_service.check(chain, checkpoints, jwk)` offline on the ledger exported in an inspection pack. Signatures are checked with the same `Ed25519EvidenceVerifier` used for trusted-issuer evidence.

## Assumed protected

1. **The signing key.** Whoever holds it can sign any head. It must not be readable through database access or database backups.
2. **The exported checkpoints and the pinned public key.** The auditor keeps them where the platform operator cannot change them. A checkpoint the auditor no longer has protects nothing.
3. **The verifier.** The offline check, or the platform code that runs `/ledger/verify`, is not altered. An auditor who doubts the platform runs the check offline.

## Detected

Tested in `apps/backend/tests/test_ledger_checkpoints.py`.

| Tampering | Reported as |
|---|---|
| Entries removed from the end, down to below a checkpoint's `seq` | `truncated`: the checkpoint seqs past the new end |
| An entry changed and every later hash recomputed, at or before a checkpoint | `rewritten`: the checkpoint seqs whose hash no longer matches |
| An entry changed or removed without recomputing | `brokenAt`: the first seq that no longer links (as before) |
| A checkpoint edited, signed by another key, or for another organisation | `untrusted`: those checkpoint seqs |

Any of these makes `valid` false.

## Not detected

- **Changes after the last checkpoint.** Entries newer than the newest checkpoint can be removed or rewritten unseen. How often to take checkpoints sets how much of the log is exposed.
- **An attacker who holds the signing key.** They can rewrite the chain and sign fresh checkpoints for it; these verify. The auditor still detects it if they kept the earlier checkpoints, since those no longer match. The test `test_out_of_scope_whoever_holds_the_key_can_rewrite_chain_and_checkpoints` records this limit.
- **Entries never written.** The ledger records what the platform appended. An action that bypassed `ledger_service.append` leaves no entry to check.
- **Timing.** The `at` time is the server's clock at signing. It shows when the server says it signed, not a trusted timestamp.
- **Key rotation.** There is no rotation or revocation for checkpoint keys yet. If the key leaks, checkpoints the auditor received after the leak are suspect; those received before it still bind the chain up to their seq. Start a new key and have the auditor pin it.
