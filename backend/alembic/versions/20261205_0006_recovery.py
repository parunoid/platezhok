import sqlalchemy as sa

revision = "20261205_0006"
down_revision = "20261205_0005"
branch_labels = None
depends_on = None

_ORDER = "order_id IS NOT NULL AND state IN ('reserved', 'executing', 'unknown')"


def upgrade() -> None:
    from alembic import op

    op.add_column("proposals", sa.Column("kind", sa.String(16), nullable=True))
    op.add_column("operations", sa.Column("kind", sa.String(16), nullable=True))
    op.add_column("operations", sa.Column("confirmation_url", sa.String(2000), nullable=True))
    op.create_index(
        "uq_operations_active_shop_order",
        "operations",
        ["shop_id", "order_id"],
        unique=True,
        postgresql_where=sa.text(_ORDER),
    )


def downgrade() -> None:
    from alembic import op

    op.drop_index("uq_operations_active_shop_order", table_name="operations")
    op.drop_column("operations", "confirmation_url")
    op.drop_column("operations", "kind")
    op.drop_column("proposals", "kind")
