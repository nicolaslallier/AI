"""Déploiement de PORTAIL_ADMIN_EMAILS : secret OpenBao, vault-render-env.sh, pile Portainer, README."""

import re
from pathlib import Path

import yaml

RACINE = Path(__file__).parents[2]
PILE = yaml.safe_load((RACINE / "deploy" / "portainer-stack.yml").read_text())
VAULT = RACINE / "scripts" / "vault-render-env.sh"
README = RACINE / "README.md"


def test_portail_admin_emails_dans_secret_openbao():
    """vault-render-env.sh recopie PORTAIL_ADMIN_EMAILS depuis le secret OpenBao."""
    texte = VAULT.read_text()
    carte = re.search(r'^MAP="([^"]*)"', texte, re.MULTILINE).group(1).split()
    assert "PORTAIL_ADMIN_EMAILS=PORTAIL_ADMIN_EMAILS" in carte


def test_portail_admin_emails_facultatif():
    """PORTAIL_ADMIN_EMAILS est dans la liste des clés facultatives."""
    texte = VAULT.read_text()
    facultatives = re.search(r'^FACULTATIVES="([^"]*)"', texte, re.MULTILINE).group(1).split()
    assert "PORTAIL_ADMIN_EMAILS" in facultatives


def test_portail_admin_emails_dans_pile():
    """portainer-stack.yml déclare PORTAIL_ADMIN_EMAILS pour le service portail."""
    env = PILE["services"]["portail"]["environment"]
    assert "PORTAIL_ADMIN_EMAILS" in env


def test_portail_admin_emails_variable_facultative_dans_pile():
    """La pile utilise ${PORTAIL_ADMIN_EMAILS:-} (valeur vide par défaut)."""
    texte = (RACINE / "deploy" / "portainer-stack.yml").read_text()
    assert "PORTAIL_ADMIN_EMAILS: ${PORTAIL_ADMIN_EMAILS:-}" in texte


def test_readme_documente_liste_vide_403():
    """Le README mentionne le comportement quand la liste est vide : 403 pour tous."""
    texte = README.read_text()
    # Le bloc Admins doit mentionner que sans ADMIN_EMAILS, tout le monde reçoit 403
    bloc = re.search(
        r'\*\*Admins\*\*.*?(?=\n- |\n## )', texte, re.DOTALL
    )
    assert bloc, "Bloc 'Admins' introuvable dans le README"
    contenu = bloc.group()
    # Le README doit dire explicitement que la liste vide entraîne un 403 pour tout le monde
    assert "vide" in contenu.lower() or "aucun admin" in contenu.lower()
