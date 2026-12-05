import sqlalchemy as sa

revision = "20261205_0005"
down_revision = "20261205_0004"
branch_labels = None
depends_on = None

_ACTIVE = "payment_id IS NOT NULL AND state IN ('reserved', 'executing', 'unknown')"


def upgrade() -> None:
    from alembic import op

    op.add_column("proposals", sa.Column("order_id", sa.Uuid(as_uuid=True), nullable=True))
    op.create_foreign_key(
        "fk_proposals_order_id",
        "proposals",
        "orders",
        ["order_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.add_column("proposals", sa.Column("payment_id", sa.String(64), nullable=True))
    op.add_column("proposals", sa.Column("order_revision", sa.Integer, nullable=True))
    op.add_column("proposals", sa.Column("order_amount_minor", sa.BigInteger, nullable=True))
    op.add_column("proposals", sa.Column("order_source", sa.String(16), nullable=True))
    op.add_column("proposals", sa.Column("snapshot_state", sa.String(16), nullable=True))
    op.add_column("proposals", sa.Column("decided_by", sa.String(64), nullable=True))
    op.add_column("operations", sa.Column("order_id", sa.Uuid(as_uuid=True), nullable=True))
    op.create_foreign_key(
        "fk_operations_order_id",
        "operations",
        "orders",
        ["order_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.add_column("operations", sa.Column("payment_id", sa.String(36), nullable=True))
    op.add_column("operations", sa.Column("refund_id", sa.String(64), nullable=True))
    op.add_column("operations", sa.Column("remote_status", sa.String(32), nullable=True))
    op.add_column("operations", sa.Column("amount_minor", sa.BigInteger, nullable=True))
    op.add_column("operations", sa.Column("marker", sa.String(250), nullable=True))
    op.add_column("operations", sa.Column("latency_ms", sa.Integer, nullable=True))
    op.add_column("operations", sa.Column("reason", sa.String(64), nullable=True))
    op.create_index(
        "uq_operations_active_shop_payment",
        "operations",
        ["shop_id", "payment_id"],
        unique=True,
        postgresql_where=sa.text(_ACTIVE),
    )


def downgrade() -> None:
    from alembic import op

    op.drop_index("uq_operations_active_shop_payment", table_name="operations")
    op.drop_column("operations", "reason")
    op.drop_column("operations", "latency_ms")
    op.drop_column("operations", "marker")
    op.drop_column("operations", "amount_minor")
    op.drop_column("operations", "remote_status")
    op.drop_column("operations", "refund_id")
    op.drop_column("operations", "payment_id")
    op.drop_constraint("fk_operations_order_id", "operations", type_="foreignkey")
    op.drop_column("operations", "order_id")
    op.drop_column("proposals", "decided_by")
    op.drop_column("proposals", "snapshot_state")
    op.drop_column("proposals", "order_source")
    op.drop_column("proposals", "order_amount_minor")
    op.drop_column("proposals", "order_revision")
    op.drop_column("proposals", "payment_id")
    op.drop_constraint("fk_proposals_order_id", "proposals", type_="foreignkey")
    op.drop_column("proposals", "order_id")
