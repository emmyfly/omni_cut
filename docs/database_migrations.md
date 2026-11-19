# Database migrations

The schema is defined by the models in `apps/api/src/db/models/` and recorded, step by step, in
`migrations/versions/` (Alembic). Current head: `e5f6a1b2c3d4` (003).

## Why this matters

On startup the API runs `create_all`. That creates **missing tables only**; it never adds a column to a table
that already exists. So when a model gains a column, a live database that was created earlier silently lacks it,
and queries fail at runtime. Two safeguards exist:

- **CI** (`apps/api/tests/test_schema_drift.py`) fails when a model changes without a migration, and prints the
  command to run.
- **The running app** compares the live database with the models (read-only) at startup and in
  `GET /health/ready` (`"schema"`: `ok`, `drift` with the list of problems, or `unknown` if the check could not
  run). It reports missing tables, missing columns, and columns that are NOT NULL in the database although the
  code writes NULLs to them. It never changes the database.

## Everyday workflow

1. Change the model.
2. Generate the migration against a scratch database that is already at the previous head, so it only contains
   your change:
   ```bash
   export DATABASE_URL="sqlite+aiosqlite:///./scratch.db"
   alembic upgrade head
   alembic revision --autogenerate -m "describe the change"
   ```
3. **Read the generated file.** Autogenerate misses some things (renames look like drop + add, some defaults and
   constraints). Fix it by hand if needed.
4. Run the tests. `test_schema_drift.py` must pass.
5. Commit the model and the migration together.
6. Apply it to the live database (see below) **before or with** the deploy that needs it.

## Applying migrations to the live database

Use the Supabase **session pooler** or the direct connection (not the transaction pooler on port 6543: it is not
suitable for DDL). Keep the URL in an environment variable; do not paste it into commands you share.

```bash
export DATABASE_URL="postgresql+asyncpg://..."   # session pooler or direct
alembic current          # what the database thinks it is at
alembic upgrade head
```

Take a backup first (Supabase dashboard, Database, Backups, or `pg_dump`).

## One-time adoption of the live database

The live database was created by `create_all`, so it has no `alembic_version` table. Running `alembic upgrade`
on it would try to create tables that already exist. Tell Alembic "this database is already at head" instead:

1. Back up the database.
2. Open `https://<your-api>/health/ready` and look at `"schema"`.
   - `ok`: the schema matches the models. Continue.
   - `drift`: fix what it lists first, then re-check. A missing column needs an `ALTER TABLE ... ADD COLUMN`;
     for a NOT NULL mismatch such as `jobs.project_id`:
     `ALTER TABLE jobs ALTER COLUMN project_id DROP NOT NULL;`
   - `unknown`: the check could not run; look at the API log for the reason.
3. Record the starting point **without running any DDL**:
   ```bash
   alembic stamp head
   alembic current      # should print e5f6a1b2c3d4 (head)
   ```
4. From now on, change the schema only through migrations.

A later step (not done yet) is to apply migrations automatically at startup. That should only be switched on once
the live database has been stamped.
