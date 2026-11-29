"""Tests pour les migrations de la table theme.

Les migrations doivent :
- créer la table theme (0015) avec une ligne par défaut (id=1, nom='clair') (0016)
- garder une seule tête Alembic (une 0013_theme partant de 0012 en créait une seconde)
- être idempotentes (rejouer l'insertion ne plante pas)
"""

from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory

BACKEND = Path(__file__).parents[1]
VERSIONS = BACKEND / "migrations" / "versions"


def _scripts() -> ScriptDirectory:
    return ScriptDirectory.from_config(Config(str(BACKEND / "alembic.ini")))


class TestMigrationTheme:
    """Tests sur 0015_theme.py et 0016_theme_defaut.py."""

    def test_une_seule_tete(self):
        """Une seule tête Alembic, sinon `alembic upgrade head` échoue."""
        assert _scripts().get_heads() == ["0016"]

    def test_table_theme_creee_une_seule_fois(self):
        """Une seule migration crée la table theme."""
        createurs = [
            f.name
            for f in VERSIONS.glob("*.py")
            if 'create_table(\n        "theme"' in f.read_text()
        ]
        assert createurs == ["0015_theme.py"]

    def test_defaut_suit_0015(self):
        """La ligne par défaut s'insère après la création de la table."""
        assert _scripts().get_revision("0016").down_revision == "0015"

    def test_upgrade_insere_ligne_clair(self):
        """upgrade insère la ligne (id=1, nom='clair')."""
        contenu = (VERSIONS / "0016_theme_defaut.py").read_text()
        assert "INSERT INTO theme (id, nom) VALUES (1, 'clair')" in contenu

    def test_upgrade_idempotent(self):
        """L'insertion ne plante pas si la ligne existe déjà."""
        contenu = (VERSIONS / "0016_theme_defaut.py").read_text()
        assert "ON CONFLICT (id) DO NOTHING" in contenu

    def test_downgrade_supprime_table(self):
        """Le downgrade de 0015 supprime la table theme."""
        contenu = (VERSIONS / "0015_theme.py").read_text()
        assert 'op.drop_table("theme")' in contenu
