import sqlalchemy as sa

revision = "20261205_0002"
down_revision = "20261205_0001"
branch_labels = None
depends_on = None


def ref(
    name: str,
    table: str,
    ondelete: str = "CASCADE",
    nullable: bool = False,
) -> sa.Column:
    return sa.Column(
        name,
        sa.Uuid(as_uuid=True),
        sa.ForeignKey(f"{table}.id", ondelete=ondelete),
        nullable=nullable,
    )


def upgrade() -> None:
    from alembic import op

    op.create_table(
        "shops",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("slug", sa.String(64), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("refund_max_minor", sa.BigInteger, nullable=True),
        sa.Column("refund_requires_current_snapshot", sa.Boolean, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("slug", name="uq_shops_slug"),
        sa.CheckConstraint("currency = 'RUB'", name="ck_shops_currency"),
    )
    op.create_table(
        "users",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
        ref("shop_id", "shops"),
        sa.Column("username", sa.String(32), nullable=False),
        sa.Column("password_hash", sa.String(256), nullable=False),
        sa.Column("role", sa.String(16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("shop_id", name="uq_users_shop"),
        sa.UniqueConstraint("username", name="uq_users_username"),
        sa.CheckConstraint("role = 'owner'", name="ck_users_role"),
    )
    op.create_table(
        "profiles",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
        ref("shop_id", "shops"),
        sa.Column("code", sa.String(32), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("integration_key_hash", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("shop_id", "code", name="uq_profiles_shop_code"),
        sa.UniqueConstraint("integration_key_hash", name="uq_profiles_key"),
    )
    op.create_table(
        "operator_sessions",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
        ref("user_id", "users"),
        sa.Column("token_hash", sa.String(64), nullable=False),
        sa.Column("csrf_hash", sa.String(64), nullable=False),
        sa.Column(
            "active_profile_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("profiles.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("token_hash", name="uq_operator_sessions_token"),
    )
    op.create_table(
        "import_batches",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
        ref("shop_id", "shops"),
        sa.Column(
            "profile_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("profiles.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("row_count", sa.Integer, nullable=False),
        ref("created_by", "users", ondelete="SET NULL", nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("state IN ('current', 'stale')", name="ck_import_batches_state"),
    )
    op.create_table(
        "orders",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
        ref("shop_id", "shops"),
        sa.Column(
            "profile_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("profiles.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("external_id", sa.String(64), nullable=False),
        sa.Column("customer_ref", sa.String(64), nullable=False),
        sa.Column("amount_minor", sa.BigInteger, nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("fulfillment_status", sa.String(16), nullable=False),
        sa.Column("revision", sa.Integer, nullable=False),
        sa.Column("source", sa.String(16), nullable=False),
        sa.Column("snapshot_state", sa.String(16), nullable=False),
        sa.Column(
            "import_batch_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("import_batches.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("shop_id", "external_id", name="uq_orders_shop_external"),
        sa.CheckConstraint("amount_minor > 0", name="ck_orders_amount_positive"),
        sa.CheckConstraint("revision >= 1", name="ck_orders_revision_positive"),
        sa.CheckConstraint("currency = 'RUB'", name="ck_orders_currency"),
        sa.CheckConstraint("status IN ('unpaid', 'paid', 'canceled')", name="ck_orders_status"),
        sa.CheckConstraint(
            "fulfillment_status IN ('pending', 'fulfilled', 'canceled')",
            name="ck_orders_fulfillment",
        ),
        sa.CheckConstraint("source IN ('manual', 'csv', 'api')", name="ck_orders_source"),
        sa.CheckConstraint("snapshot_state IN ('current', 'stale')", name="ck_orders_snapshot"),
    )
    op.create_index("ix_orders_profile", "orders", ["profile_id"])
    op.create_table(
        "order_payments",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
        ref("shop_id", "shops"),
        ref("order_id", "orders"),
        sa.Column("payment_id", sa.String(64), nullable=False),
        sa.Column("position", sa.Integer, nullable=False),
        sa.UniqueConstraint("shop_id", "payment_id", name="uq_order_payments_shop_payment"),
        sa.UniqueConstraint("order_id", "position", name="uq_order_payments_position"),
    )
    op.create_table(
        "cases",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
        ref("shop_id", "shops"),
        sa.Column(
            "profile_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("profiles.id", ondelete="CASCADE"),
            nullable=False,
        ),
        ref("order_id", "orders", ondelete="SET NULL", nullable=True),
        sa.Column("state", sa.String(32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "state IN ('open', 'investigating', 'waiting', 'resolved', 'escalated')",
            name="ck_cases_state",
        ),
    )
    op.create_table(
        "evidence",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
        ref("case_id", "cases"),
        ref("shop_id", "shops"),
        sa.Column("source", sa.String(32), nullable=False),
        sa.Column("safe_ref", sa.String(128), nullable=False),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "proposals",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
        ref("case_id", "cases"),
        ref("shop_id", "shops"),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("amount_minor", sa.BigInteger, nullable=True),
        sa.Column("currency", sa.String(3), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "state IN ('pending', 'approved', 'rejected', 'expired', 'stale')",
            name="ck_proposals_state",
        ),
        sa.CheckConstraint("version >= 1", name="ck_proposals_version"),
    )
    op.create_table(
        "operations",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
        sa.Column(
            "proposal_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("proposals.id", ondelete="CASCADE"),
            nullable=False,
        ),
        ref("shop_id", "shops"),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("proposal_id", name="uq_operations_proposal"),
        sa.CheckConstraint(
            "state IN ('reserved', 'executing', 'succeeded', 'failed', 'unknown')",
            name="ck_operations_state",
        ),
    )
    op.create_table(
        "audit_events",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
        ref("shop_id", "shops"),
        sa.Column("actor", sa.String(64), nullable=False),
        sa.Column("action", sa.String(64), nullable=False),
        sa.Column(
            "profile_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("profiles.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("subject", sa.String(64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_audit_events_created", "audit_events", ["created_at"])


def downgrade() -> None:
    from alembic import op

    op.drop_index("ix_audit_events_created", table_name="audit_events")
    op.drop_table("audit_events")
    op.drop_table("operations")
    op.drop_table("proposals")
    op.drop_table("evidence")
    op.drop_table("cases")
    op.drop_table("order_payments")
    op.drop_index("ix_orders_profile", table_name="orders")
    op.drop_table("orders")
    op.drop_table("import_batches")
    op.drop_table("operator_sessions")
    op.drop_table("profiles")
    op.drop_table("users")
    op.drop_table("shops")
