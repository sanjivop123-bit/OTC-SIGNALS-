"""create pa_candles and pa_analysis_snapshots"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    price = lambda n: sa.Column(n, sa.Float(), nullable=False)
    op.create_table(
        "pa_candles",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("asset", sa.String(64), nullable=False),
        sa.Column("timeframe_sec", sa.Integer(), nullable=False),
        sa.Column("ts", sa.BigInteger(), nullable=False),
        price("open"), price("high"), price("low"), price("close"),
        sa.Column("volume", sa.Float(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("asset", "timeframe_sec", "ts", name="uq_pa_candles_asset_tf_ts"),
    )
    op.create_index("ix_pa_candles_asset_tf_ts", "pa_candles", ["asset", "timeframe_sec", "ts"])
    op.create_table(
        "pa_analysis_snapshots",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("asset", sa.String(64), nullable=False),
        sa.Column("timeframe_sec", sa.Integer(), nullable=False),
        sa.Column("candle_ts", sa.BigInteger(), nullable=False),
        sa.Column("structure_state", sa.String(32), nullable=False),
        sa.Column("trend", sa.String(16), nullable=False),
        sa.Column("payload", sa.JSON().with_variant(postgresql.JSONB(), "postgresql"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_pa_snapshots_asset_tf_candle_ts", "pa_analysis_snapshots",
                    ["asset", "timeframe_sec", "candle_ts"])


def downgrade() -> None:
    op.drop_table("pa_analysis_snapshots")
    op.drop_table("pa_candles")
