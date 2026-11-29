"""Tests pour le modèle Theme dans db.py."""

from datetime import datetime
from sqlalchemy import inspect, text
from sqlalchemy.orm import Session

from portail.db import Base, Theme


def test_modele_theme_importable():
    """Le modèle Theme doit être importable depuis portail.db."""
    assert Theme is not None


def test_modele_theme_table_existe():
    """La table 'theme' doit exister dans les métadonnées."""
    assert "theme" in Base.metadata.tables


def test_modele_theme_colonne_id():
    """La colonne id doit exister et être la clé primaire."""
    columns = {c.name for c in Theme.__table__.columns}
    assert "id" in columns
    pk_columns = [c.name for c in Theme.__table__.primary_key.columns]
    assert "id" in pk_columns


def test_modele_theme_colonne_nom_server_default_clair():
    """La colonne nom doit avoir server_default='clair'."""
    col = Theme.__table__.columns["nom"]
    assert col.server_default is not None
    # Vérifier que la valeur par défaut est 'clair'
    from sqlalchemy import literal

    val = col.server_default.arg
    assert str(val) == "clair"


def test_modele_theme_colonne_nom_type():
    """La colonne nom doit être de type String(50)."""
    col = Theme.__table__.columns["nom"]
    assert col.type.length == 50


def test_modele_theme_colonne_maj_le_server_default_now():
    """La colonne maj_le doit avoir server_default=func.now()."""
    col = Theme.__table__.columns["maj_le"]
    assert col.server_default is not None
    # Vérifier que c'est bien func.now() en vérifiant l'expression
    expr_str = str(col.server_default.arg)
    assert "now" in expr_str.lower()


def test_modele_theme_colonne_maj_le_type():
    """La colonne maj_le doit être de type DateTime."""
    col = Theme.__table__.columns["maj_le"]
    assert col.type.python_type == datetime


def test_import_db_sans_erreur():
    """L'import de db.py ne doit pas lever d'exception."""
    try:
        from portail import db  # noqa: F401

        assert True
    except Exception as e:
        raise AssertionError(f"L'import de db.py a levé une exception : {e}")
