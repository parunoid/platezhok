import sqlalchemy as sa

revision = "20261205_0007"
down_revision = "20261205_0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    from alembic import op

    op.add_column(
        "tool_invocations",
        sa.Column("position", sa.Integer(), nullable=False, server_default="0"),
    )


def downgrade() -> None:
    from alembic import op

    op.drop_column("tool_invocations", "position")
