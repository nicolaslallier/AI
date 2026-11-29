"""table theme (thèmes de l'application)

Revision ID: 0013_theme
Revises: 0012
"""

import sqlalchemy as sa
from alembic import op

revision = "0013_theme"
down_revision = '0012'


def upgrade() -> None:
    # IF NOT EXISTS : cette requête est idempotente (ne plante pas si la table existe déjà)
    op.create_table(
        "theme",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("nom", sa.String(50), nullable=False),
        if_not_exists=True,
    )
    # IF NOT EXISTS : insertion idempotente (ne plante pas si la ligne existe déjà)
    op.execute(
        "INSERT INTO theme (id, nom) SELECT 1, 'clair' "
        "WHERE NOT EXISTS (SELECT 1 FROM theme WHERE id = 1)"
    )


def downgrade() -> None:
    op.drop_table("theme")
