import os
from pytest import MonkeyPatch


def test_admin_emails_parse_comma_separated(monkeypatch: MonkeyPatch):
    """PORTAIL_ADMIN_EMAILS='a@x.fr,b@x.fr' produit ['a@x.fr', 'b@x.fr']."""
    monkeypatch.setenv("PORTAIL_ADMIN_EMAILS", "a@x.fr,b@x.fr")
    from portail.config import Reglages

    cfg = Reglages(database_url="postgresql://u:p@localhost/db")
    assert cfg.admin_emails == ["a@x.fr", "b@x.fr"]


def test_admin_emails_vide_produit_liste_vide(monkeypatch: MonkeyPatch):
    """Valeur vide produit une liste vide."""
    monkeypatch.setenv("PORTAIL_ADMIN_EMAILS", "")
    from portail.config import Reglages

    cfg = Reglages(database_url="postgresql://u:p@localhost/db")
    assert cfg.admin_emails == []


def test_admin_emails_absent_produit_liste_vide(monkeypatch: MonkeyPatch):
    """Valeur absente produit une liste vide."""
    monkeypatch.delenv("PORTAIL_ADMIN_EMAILS", raising=False)
    from portail.config import Reglages

    cfg = Reglages(database_url="postgresql://u:p@localhost/db")
    assert cfg.admin_emails == []


def test_admin_emails_blanc_produit_liste_vide(monkeypatch: MonkeyPatch):
    """Valeur ne contenant que des espaces produit une liste vide."""
    monkeypatch.setenv("PORTAIL_ADMIN_EMAILS", "   ")
    from portail.config import Reglages

    cfg = Reglages(database_url="postgresql://u:p@localhost/db")
    assert cfg.admin_emails == []


def test_garde_admin_local_toujours_true(monkeypatch: MonkeyPatch):
    """En mode local (exiger_utilisateur=False), la garde admin renvoie True pour tout utilisateur."""
    monkeypatch.delenv("PORTAIL_ADMIN_EMAILS", raising=False)
    from portail.config import Reglages

    cfg = Reglages(database_url="postgresql://u:p@localhost/db", exiger_utilisateur=False)
    assert cfg.est_admin("nimporte@x.fr") is True


def test_garde_admin_non_local_rend_vrai(monkeypatch: MonkeyPatch):
    """En mode non-local, est_admin renvoie True si l'email est dans admin_emails."""
    monkeypatch.setenv("PORTAIL_ADMIN_EMAILS", "admin@x.fr")
    from portail.config import Reglages

    cfg = Reglages(database_url="postgresql://u:p@localhost/db", exiger_utilisateur=True)
    assert cfg.est_admin("admin@x.fr") is True


def test_garde_admin_non_local_rend_faux(monkeypatch: MonkeyPatch):
    """En mode non-local, est_admin renvoie False si l'email n'est pas dans admin_emails."""
    monkeypatch.setenv("PORTAIL_ADMIN_EMAILS", "admin@x.fr")
    from portail.config import Reglages

    cfg = Reglages(database_url="postgresql://u:p@localhost/db", exiger_utilisateur=True)
    assert cfg.est_admin("user@x.fr") is False


def test_garde_admin_local_ignore_admin_emails(monkeypatch: MonkeyPatch):
    """En mode local, est_admin renvoie True même si l'email n'est pas dans admin_emails."""
    monkeypatch.setenv("PORTAIL_ADMIN_EMAILS", "admin@x.fr")
    from portail.config import Reglages

    cfg = Reglages(database_url="postgresql://u:p@localhost/db", exiger_utilisateur=False)
    assert cfg.est_admin("user@x.fr") is True
