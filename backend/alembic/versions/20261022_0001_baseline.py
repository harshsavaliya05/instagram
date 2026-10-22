"""Adoption baseline (no schema changes).

Revision ID: 20261022_0001
Revises:
Create Date: 2026-10-22

Alembic was introduced after the schema already existed. The baseline is
deliberately empty: `python -m app.migrate` creates the schema with
`ensure_schema()` (the same idempotent create/backfill used by development)
and then stamps this revision, so existing and fresh databases converge on
the same history without replaying CREATE TABLE statements.

Every future schema change must be its own revision, generated with:

    alembic revision --autogenerate -m "add ..."

Never edit this file.
"""

revision = "20261022_0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
