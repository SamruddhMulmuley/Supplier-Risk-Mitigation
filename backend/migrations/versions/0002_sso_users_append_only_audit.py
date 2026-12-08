"""SSO user columns; hash-chained, append-only audit log

- users: auth_source, external_subject (unique), email, last_login_at
- audit_log: prev_hash, hash; existing rows are back-filled into a chain
- triggers reject UPDATE / DELETE (and TRUNCATE on PostgreSQL) on audit_log

Revision ID: 0002
Revises: 0001
"""
import hashlib
import json

from alembic import op
import sqlalchemy as sa

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

PG_FUNC = """
CREATE OR REPLACE FUNCTION audit_log_append_only() RETURNS trigger AS $$
BEGIN
  RAISE EXCEPTION 'audit_log is append-only: % is not allowed', TG_OP
    USING ERRCODE = 'insufficient_privilege';
END $$ LANGUAGE plpgsql;
"""


def _hash(prev, at, username, action, entity, entity_id, details):
    # Frozen copy of app.services.audit_hash at the time of this migration.
    payload = json.dumps({"prev": prev or "", "at": at.isoformat(timespec="microseconds"),
                          "username": username, "action": action, "entity": entity,
                          "entity_id": entity_id, "details": details},
                         sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(payload.encode()).hexdigest()


def upgrade() -> None:
    with op.batch_alter_table("users") as b:
        b.add_column(sa.Column("auth_source", sa.String(16), nullable=False, server_default="demo"))
        b.add_column(sa.Column("external_subject", sa.String(255), nullable=True))
        b.add_column(sa.Column("email", sa.String(255), nullable=True))
        b.add_column(sa.Column("last_login_at", sa.DateTime(), nullable=True))
        b.create_unique_constraint("uq_users_external_subject", ["external_subject"])
    with op.batch_alter_table("audit_log") as b:
        b.add_column(sa.Column("prev_hash", sa.String(64), nullable=True))
        b.add_column(sa.Column("hash", sa.String(64), nullable=True))

    # Back-fill the chain over rows written before this migration.
    conn = op.get_bind()
    t = sa.table("audit_log", sa.column("id"), sa.column("at", sa.DateTime), sa.column("username"),
                 sa.column("action"), sa.column("entity"), sa.column("entity_id"),
                 sa.column("details", sa.JSON), sa.column("prev_hash"), sa.column("hash"))
    prev = None
    for r in conn.execute(sa.select(t).order_by(t.c.id)).mappings().all():
        h = _hash(prev, r["at"], r["username"], r["action"], r["entity"], r["entity_id"], r["details"])
        conn.execute(t.update().where(t.c.id == r["id"]).values(prev_hash=prev, hash=h))
        prev = h

    if conn.dialect.name == "postgresql":
        op.execute(PG_FUNC)
        op.execute("CREATE TRIGGER audit_log_no_change BEFORE UPDATE OR DELETE ON audit_log "
                   "FOR EACH ROW EXECUTE FUNCTION audit_log_append_only()")
        op.execute("CREATE TRIGGER audit_log_no_truncate BEFORE TRUNCATE ON audit_log "
                   "FOR EACH STATEMENT EXECUTE FUNCTION audit_log_append_only()")
    elif conn.dialect.name == "sqlite":
        op.execute("CREATE TRIGGER audit_log_no_update BEFORE UPDATE ON audit_log "
                   "BEGIN SELECT RAISE(ABORT, 'audit_log is append-only: UPDATE is not allowed'); END")
        op.execute("CREATE TRIGGER audit_log_no_delete BEFORE DELETE ON audit_log "
                   "BEGIN SELECT RAISE(ABORT, 'audit_log is append-only: DELETE is not allowed'); END")


def downgrade() -> None:
    conn = op.get_bind()
    if conn.dialect.name == "postgresql":
        op.execute("DROP TRIGGER IF EXISTS audit_log_no_change ON audit_log")
        op.execute("DROP TRIGGER IF EXISTS audit_log_no_truncate ON audit_log")
        op.execute("DROP FUNCTION IF EXISTS audit_log_append_only()")
    elif conn.dialect.name == "sqlite":
        op.execute("DROP TRIGGER IF EXISTS audit_log_no_update")
        op.execute("DROP TRIGGER IF EXISTS audit_log_no_delete")
    with op.batch_alter_table("audit_log") as b:
        b.drop_column("hash")
        b.drop_column("prev_hash")
    with op.batch_alter_table("users") as b:
        b.drop_constraint("uq_users_external_subject", type_="unique")
        b.drop_column("last_login_at")
        b.drop_column("email")
        b.drop_column("external_subject")
        b.drop_column("auth_source")
