import sqlalchemy as sa

revision = "20261205_0003"
down_revision = "20261205_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    from alembic import op

    op.alter_column("evidence", "case_id", existing_type=sa.Uuid(as_uuid=True), nullable=True)
    op.add_column("evidence", sa.Column("order_id", sa.Uuid(as_uuid=True), nullable=True))
    op.create_foreign_key(
        "fk_evidence_order_id",
        "evidence",
        "orders",
        ["order_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.add_column("evidence", sa.Column("tool_name", sa.String(64), nullable=True))
    op.add_column("evidence", sa.Column("latency_ms", sa.Integer, nullable=True))
    op.add_column("evidence", sa.Column("snapshot", sa.JSON, nullable=True))
    op.create_check_constraint(
        "ck_evidence_subject",
        "evidence",
        "case_id IS NOT NULL OR order_id IS NOT NULL",
    )
    op.create_check_constraint(
        "ck_evidence_latency",
        "evidence",
        "latency_ms IS NULL OR latency_ms >= 0",
    )
    op.create_index("ix_evidence_order_id", "evidence", ["order_id"])


def downgrade() -> None:
    from alembic import op

    op.drop_index("ix_evidence_order_id", table_name="evidence")
    op.drop_constraint("ck_evidence_latency", "evidence", type_="check")
    op.drop_constraint("ck_evidence_subject", "evidence", type_="check")
    op.drop_column("evidence", "snapshot")
    op.drop_column("evidence", "latency_ms")
    op.drop_column("evidence", "tool_name")
    op.drop_constraint("fk_evidence_order_id", "evidence", type_="foreignkey")
    op.drop_column("evidence", "order_id")
    op.alter_column("evidence", "case_id", existing_type=sa.Uuid(as_uuid=True), nullable=False)
