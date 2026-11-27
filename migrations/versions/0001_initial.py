"""Local drafts, published snapshots and demo tracker."""
import sqlalchemy as sa
from alembic import op

revision = "0001"
down_revision = None
branch_labels = depends_on = None


def upgrade():
    op.create_table("flows",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("campaign_id", sa.Integer, nullable=False),
        sa.Column("position", sa.Integer, nullable=False),
        sa.Column("name", sa.String, nullable=False),
        sa.Column("schema", sa.String, nullable=False),
        sa.Column("revision", sa.Integer, nullable=False),
        *(sa.Column(name, sa.JSON, nullable=False) for name in
          ("published", "working", "names", "archive", "pins", "saved_pins")))
    op.create_index("ix_flows_campaign_id", "flows", ["campaign_id"])
    op.create_table("demo_campaigns", sa.Column("id", sa.Integer, primary_key=True),
                    sa.Column("payload", sa.JSON, nullable=False))
    op.create_table("demo_streams", sa.Column("id", sa.Integer, primary_key=True),
                    sa.Column("campaign_id", sa.Integer, nullable=False),
                    sa.Column("payload", sa.JSON, nullable=False))
    op.create_index("ix_demo_streams_campaign_id", "demo_streams", ["campaign_id"])


def downgrade():
    for table in ("demo_streams", "demo_campaigns", "flows"):
        op.drop_table(table)
