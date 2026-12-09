# Move FairMind PostgreSQL from Neon to a DigitalOcean Droplet

## Destination

The smallest Basic Droplet has 512 MiB RAM, one shared vCPU and 10 GiB disk at $4/month before add-ons and taxes. Use it for PostgreSQL alone. On November 25, 2026, DigitalOcean’s size and region APIs confirmed `s-1vcpu-512mb-10gb` in SFO2, the region in the creation link. FairMind’s app server runs in AWS `us-east-1`, so measure API latency across regions in the rehearsal. Recheck availability before provisioning. [Droplet pricing](https://www.digitalocean.com/pricing/droplets) · [DigitalOcean Sizes API](https://docs.digitalocean.com/reference/api/reference/sizes/)

Use Debian 13 (`debian-13-x64`) with SSH key authentication and PostgreSQL 18 at the current 18.x patch level. DigitalOcean listed the image in SFO2 with a 7 GiB minimum disk at the November 25 check. Restrict database access to the app and migration operator over a private tunnel or an allowlisted TLS connection. For a remote TLS connection, configure a hostname covered by the server certificate. Set `PGSSLMODE=verify-full` and `PGSSLROOTCERT` in both the backend and migration containers and supply the trusted CA there. Measure memory, disk headroom and API latency with representative concurrent jobs before choosing this size for production. [DigitalOcean Linux images](https://docs.digitalocean.com/products/droplets/details/images/) · [PostgreSQL packages for Debian](https://www.postgresql.org/download/linux/debian/) · [DigitalOcean firewall rules](https://docs.digitalocean.com/products/networking/firewalls/how-to/configure-rules/)

## Source and scope

The November 24, 2026 read-only check reached the FairMind endpoint configured for the production branch. PostgreSQL reported 18.7, about 28 MiB, 143 tables in `public`, 9 in `neon_auth`, and zero large objects. Neon Auth user, session and organization counts were all zero. The installed extensions were `plpgsql` and `pg_session_jwt`. Recheck before cutover.

Confirm the running app’s revision, `ASSURANCE_V2_ENABLED`, trusted schema, auth settings and every writer using the source. A previous inventory also records a separate Neon demo branch. Keep its connection and database separate when moving production. Confirm any consumer of Neon Auth, Data API or Realtime before omitting its provider-managed objects. [Branch and integration inventory](aws-account-and-database-study.md#3-what-production-uses-on-neon-today) · [Backend database initialization](../../apps/backend/config/database.py)

**Assurance V2.** When enabled, backend startup compares the live PostgreSQL 18 schema and roles against a fingerprint measured on Neon. A stock installation needs its own reviewed fingerprint derived from two clean installations with the intended role layout. Preserve the existing integrity checks. The read-only setup verifier covers the migration ledger, ORM columns and seeded controls. Starting the deployed build with its real settings tests the additional fingerprint check. [Catalog definition](../../apps/backend/config/migration_integrity.py) · [Role assumptions](../../apps/backend/migrations/upgrade_paths/README.md)

## Rehearse on an isolated target

Use matching PostgreSQL 18.7 or newer 18.x client tools and target server. The workstation’s default `pg_dump` was 14. An 18.6 dump client with an 18.6 target failed on the 18.7 source’s internal `pg_attver` attribute option. [PostgreSQL attribute catalog](https://www.postgresql.org/docs/18/catalog-pg-attribute.html)

The schema-only restore passed with stock PostgreSQL 18.7 in a local container limited to one CPU and 512 MiB. The source and restored catalogs matched on all 143 table names, 500 index names, 3 sequence names, 90 routine signatures, 91 trigger names and enable states, and 1,716 constraint names, types and validation states. The archive contained zero table-data entries. Production data, access privileges, application startup and capacity under load still need a target rehearsal.

Configure libpq services named `fairmind_neon_direct` and `fairmind_do_rehearsal`, with credentials in the operator’s protected password file. The source service must use the unpooled Neon hostname with `sslmode=verify-full` and a readable trusted CA bundle. Minimal client images may need the CA bundle supplied explicitly. Set the target service to a fresh, empty rehearsal database owned by the intended non-superuser owner. Keep the app disconnected. [Neon dump guidance](https://neon.com/docs/import/migrate-from-neon) · [PostgreSQL restore options](https://www.postgresql.org/docs/18/app-pgrestore.html)

From a private working directory, run this **schema-only** test. The dump includes an explicit `CREATE SCHEMA public`. A fresh PostgreSQL database already has that schema. Assign the empty destination schema to its intended owner first and omit just that declaration from the restore list.

```sh
set -eu
umask 077
pg_dump --version
pg_restore --version
PGSERVICE=fairmind_neon_direct pg_dump --no-password --format=custom \
  --schema=public --schema-only --lock-wait-timeout=4s --file=public.schema.dump
pg_restore --list public.schema.dump > public.toc
awk '$4 == "SCHEMA" && $5 == "-" && $6 == "public" {print ";" $0; next} {print}' \
  public.toc > public.restore.list

PGSERVICE=fairmind_do_rehearsal psql -X -w -v ON_ERROR_STOP=1 \
  -c 'ALTER SCHEMA public OWNER TO CURRENT_USER' \
  -c 'REVOKE ALL ON SCHEMA public FROM PUBLIC'
pg_restore --dbname='service=fairmind_do_rehearsal' --no-password \
  --single-transaction --exit-on-error --no-owner --no-privileges \
  --use-list=public.restore.list public.schema.dump
```

This test omits source ownership and privileges to check which object definitions will load. The source archive contains 70 ACL entries. The source catalog references `neondb_owner`, `authenticated`, `neon_superuser` and `cloud_admin`. Review the grants, revokes, default privileges and role memberships for the actual deployment. Apply the mapped privileges on the target, including restrictions on `PUBLIC`, before giving the app access. Preserve any required extension or cross-schema dependencies identified in the full rehearsal.

## Copy data and switch traffic

1. Rehearse with data in a **second empty database**. Keep a full recoverable source backup in protected storage. Make the application archive from the direct source with `pg_dump --format=custom --schema=public` after confirming the scope above. Generate a fresh restore list from **this** archive so table data and sequence state are included. Restore atomically under the target owner and apply the reviewed privileges. Restore the backup separately to verify recoverability.
2. Compare exact row counts for every application table and sequence values including `is_called`. Compare constraints, trigger enablement, grants, and FairMind’s audit or evidence chain using the app role. From `apps/backend`, set `DATABASE_URL` explicitly to the target and run `uv run python scripts/setup_db.py verify`. Rehearse the production revision’s normal startup, sign-in, an organization-scoped evidence read and a test write. Verify `/health/ready`. The Compose `migrate` service runs setup and can write reference data. [Verifier](../../apps/backend/scripts/setup_db.py) · [Production services](../../deploy/lightsail/docker-compose.yml)
3. Schedule the write pause using the measured dump, restore and verification time. Pause automatic deployment and incoming writes, drain evaluations, and stop backend schedulers, workers and other writers targeting the source. Keep them stopped through the final dump, restore into a fresh database and parity checks. [Deployment and job-drain logic](../../deploy/lightsail/auto-deploy.sh)
4. Point the production backend and migration service at the target using a fresh `postgresql://` URL. Update any active frontend or worker database consumer. Start the production services after validation and recheck readiness, sign-in, evidence access and a write. Establish and test recurring encrypted off-host backups before accepting production traffic.
5. Keep Neon available during the rollback window. Before the first target write, rollback can use the frozen source. From the first target write onward, including background or startup writes, stop target writers and reconcile those changes before switching back.
