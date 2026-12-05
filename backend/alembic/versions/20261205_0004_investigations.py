import sqlalchemy as sa

revision = "20261205_0004"
down_revision = "20261205_0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    from alembic import op

    op.add_column("cases", sa.Column("message", sa.String(2000), nullable=False, server_default=""))
    op.add_column("cases", sa.Column("outcome", sa.String(32), nullable=True))
    op.add_column("cases", sa.Column("public_answer", sa.String(500), nullable=True))
    op.add_column("cases", sa.Column("reason", sa.String(64), nullable=True))
    op.alter_column("cases", "message", server_default=None)
    op.create_check_constraint(
        "ck_cases_outcome",
        "cases",
        "outcome IS NULL OR outcome IN "
        "('status_answer', 'refund_proposal', 'recover_payment', 'ask', 'escalate')",
    )
    op.add_column("proposals", sa.Column("fingerprint", sa.String(64), nullable=True))
    op.create_table(
        "investigation_runs",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
        sa.Column("case_id", sa.Uuid(as_uuid=True), sa.ForeignKey("cases.id", ondelete="CASCADE")),
        sa.Column("shop_id", sa.Uuid(as_uuid=True), sa.ForeignKey("shops.id", ondelete="CASCADE")),
        sa.Column("state", sa.String(32), nullable=False),
        sa.Column("steps", sa.Integer, nullable=False),
        sa.Column("tool_calls", sa.Integer, nullable=False),
        sa.Column("llm_latency_ms", sa.Integer, nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "state IN ('investigating', 'waiting', 'resolved', 'escalated')",
            name="ck_investigation_runs_state",
        ),
    )
    op.create_table(
        "tool_invocations",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
        sa.Column(
            "run_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("investigation_runs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("call_id", sa.String(128), nullable=False),
        sa.Column("tool_name", sa.String(64), nullable=False),
        sa.Column("latency_ms", sa.Integer, nullable=False),
        sa.Column("ok", sa.Boolean, nullable=False),
        sa.Column(
            "evidence_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("evidence.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.CheckConstraint("latency_ms >= 0", name="ck_tool_invocations_latency"),
    )


def downgrade() -> None:
    from alembic import op

    op.drop_table("tool_invocations")
    op.drop_table("investigation_runs")
    op.drop_column("proposals", "fingerprint")
    op.drop_constraint("ck_cases_outcome", "cases", type_="check")
    op.drop_column("cases", "reason")
    op.drop_column("cases", "public_answer")
    op.drop_column("cases", "outcome")
    op.drop_column("cases", "message")
