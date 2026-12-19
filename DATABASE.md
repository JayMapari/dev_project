# Database connectivity and migration

## Current storage

The API remains configured to use the existing `sqlite_data` volume. ChromaDB
continues to use `chroma_data`; this module does not move or rewrite either store.
PostgreSQL uses the existing `postgres_data` volume and is reachable only through
the internal `postgres_internal` Docker network. The API joins that network in
addition to its existing default network, so dashboard and outbound connections
keep working.

The database layer uses SQLAlchemy Core for the existing CRUD operations. Its
default `DATABASE_BACKEND` is `sqlite`. It can select PostgreSQL with
`DATABASE_BACKEND=postgresql` after migration, using `POSTGRES_DATABASE_URL`.
Compose deliberately pins the API to SQLite until migration is planned and
validated. PostgreSQL connectivity is checked independently.

## Credentials and restricted application role

Keep the PostgreSQL bootstrap account in `POSTGRES_USER` and
`POSTGRES_PASSWORD`. Do not use it in the API connection URL. Configure a
separate, non-superuser `POSTGRES_APP_USER` and `POSTGRES_APP_PASSWORD`, and
point `POSTGRES_DATABASE_URL` at that role and the `postgres` service hostname.
URL encode reserved characters in the URL password. Keep actual values only in
the root `.env`; `.env.example` contains placeholders.

The provisioning script creates or resets the application role with no
superuser, database creation, role creation, replication, or bypass-RLS rights.
It grants database connection, schema creation (needed for the existing
idempotent table initialization), and ordinary CRUD access. The pgvector
extension is created separately with the bootstrap account. No credentials are
returned by readiness endpoints or the connection-check command.

For an empty PostgreSQL volume, the init scripts run automatically. For the
already initialized volume, preserve it and provision the role explicitly:

```powershell
docker compose up -d postgres
docker compose exec postgres bash /docker-entrypoint-initdb.d/20-provision-app-role.sh
docker compose up -d --build api
docker compose exec api python -m database.postgres_check
docker compose exec -e RUN_POSTGRES_INTEGRATION=1 api python -m pytest -q tests/test_database_backends.py::test_live_postgres_authentication_pgvector_and_session_crud_from_api_container
```

The last command runs inside the FastAPI container and checks authentication,
the `vector` extension, and that the connected account is not a superuser. It
prints only sanitized readiness states. `GET /health/postgres` performs the
same check; `/health` checks the currently active application database.

## Future migration procedure

1. Back up the SQLite database and verify the backup before any write.
2. Create the PostgreSQL schema and copy users, auth sessions, research sessions,
   JSON payload text, and event rows with a reviewed migration tool.
3. Compare row counts, ownership, timestamps, session payloads, and event order
   between SQLite and PostgreSQL. Keep the original SQLite and ChromaDB volumes.
4. Run the full regression suite and application-level checks against the copied
   PostgreSQL database, including auth, research history, retry, and ownership.
5. Only after those checks pass, set `DATABASE_BACKEND=postgresql` in the API
   Compose environment and deploy the API. Retain the SQLite volume until the
   new backend has been observed and accepted.

No data-copy command, automatic migration, or backend switch is included here.

## Existing SQLite-specific implementation

The previous persistence module used `sqlite3`, positional `?` placeholders,
`PRAGMA table_info`, and SQLite-specific `INTEGER PRIMARY KEY AUTOINCREMENT` DDL.
CRUD now uses shared SQLAlchemy Core metadata and named parameters for both
engines. SQLite-only `PRAGMA busy_timeout` and foreign-key setup remain in its
connection hook, and the legacy `user_id` column addition remains guarded by a
SQLite dialect check. Existing SQLite records are not altered beyond the same
idempotent schema initialization the application already performed. A future
data migration still needs to validate SQLite type/constraint behavior and
preserve the text-encoded JSON payloads and timestamp strings.
