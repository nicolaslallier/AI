"""table theme (thèmes de l'application)

Revision ID: 0013_theme
Revises: 0012
"""

import sqlalchemy as sa
from alembic import op

revision = "0013_theme"
down_revision = "0012"


def upgrade() -> None:
    op.create_table(
        "theme",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("nom", sa.String(50), nullable=False),
        if_not_exists=True,
    )
    op.execute("INSERT INTO theme (id, nom) VALUES (1, 'clair')")


def downgrade() -> None:
    op.drop_table("theme")
