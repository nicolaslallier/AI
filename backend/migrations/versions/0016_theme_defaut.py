"""ligne par défaut de la table theme (id=1, nom='clair')

Revision ID: 0016
Revises: 0015
"""

from alembic import op

revision = "0016"
down_revision = "0015"


def upgrade() -> None:
    # ON CONFLICT DO NOTHING : rejouer l'insertion ne plante pas si la ligne existe déjà
    op.execute("INSERT INTO theme (id, nom) VALUES (1, 'clair') ON CONFLICT (id) DO NOTHING")


def downgrade() -> None:
    op.execute("DELETE FROM theme WHERE id = 1")
