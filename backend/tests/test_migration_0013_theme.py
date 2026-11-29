"""Tests pour la migration 0013_theme.

La migration doit :
- créer la table theme avec une ligne par défaut (id=1, nom='clair')
- avoir down_revision='0012'
- être idempotente (rejouer upgrade ne plante pas)
"""

import re
import subprocess
import sys
from pathlib import Path

RACINE = Path(__file__).parents[2]


class TestMigration0013Theme:
    """Tests sur la migration 0013_theme.py."""

    def test_migration_existe(self):
        """Le fichier de migration 0013_theme.py doit exister."""
        chemin = RACINE / "migrations" / "versions" / "0013_theme.py"
        assert chemin.exists(), "Le fichier 0013_theme.py n'existe pas"

    def test_down_revision_pointe_0012(self):
        """down_revision doit pointer vers '0012'."""
        chemin = RACINE / "migrations" / "versions" / "0013_theme.py"
        contenu = chemin.read_text()
        assert "down_revision = '0012'" in contenu, (
            "down_revision doit pointer vers '0012'"
        )

    def test_upgrade_cree_table_theme(self):
        """Le fichier upgrade contient la création de la table theme."""
        chemin = RACINE / "migrations" / "versions" / "0013_theme.py"
        contenu = chemin.read_text()
        assert 'create_table' in contenu, "upgrade ne crée pas de table"
        assert '"theme"' in contenu or "'theme'" in contenu, (
            "La table 'theme' n'est pas créée"
        )

    def test_upgrade_insere_ligne_clair(self):
        """Le fichier upgrade contient l'insertion de la ligne (id=1, nom='clair')."""
        chemin = RACINE / "migrations" / "versions" / "0013_theme.py"
        contenu = chemin.read_text()
        assert 'INSERT INTO theme' in contenu or 'insert into theme' in contenu.lower(), (
            "L'insertion dans la table theme est absente"
        )
        assert "'clair'" in contenu, "La valeur 'clair' n'est pas insérée"

    def test_downgrade_supprime_table(self):
        """Le fichier downgrade contient la suppression de la table theme."""
        chemin = RACINE / "migrations" / "versions" / "0013_theme.py"
        contenu = chemin.read_text()
        # Vérifier que drop_table est présent dans la fonction downgrade
        assert 'drop_table' in contenu, (
            "Le downgrade ne supprime pas la table theme"
        )

    def test_upgrade_idempotent(self):
        """La migration utilise IF NOT EXISTS pour être idempotente."""
        chemin = RACINE / "migrations" / "versions" / "0013_theme.py"
        contenu = chemin.read_text()
        # Pour être idempotente, la création de table doit utiliser IF NOT EXISTS
        assert 'IF NOT EXISTS' in contenu or 'if_not_exists=True' in contenu, (
            "La migration n'est pas idempotente : manque IF NOT EXISTS"
        )
