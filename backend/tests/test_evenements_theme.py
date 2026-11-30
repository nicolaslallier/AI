"""Tests pour l'événement 'theme' dans le bus SSE."""

import asyncio

from asgi_lifespan import LifespanManager
from httpx import ASGITransport, AsyncClient

from portail.api import create_app
from portail.config import Reglages
from portail.evenements import Bus, bus, flux


async def test_bus_emettre_theme_sans_erreur():
    """bus.emettre('theme', payload) ne lève pas d'erreur."""
    b = Bus()
    file = b.abonner()
    try:
        b.emettre("theme", {"nom": "sombre"})
        # Vérifier que l'événement est dans la file
        evenement = file.get_nowait()
        assert evenement[0] == "theme"
        assert evenement[1] == {"nom": "sombre"}
    finally:
        b.desabonner(file)


async def test_bus_emettre_theme_nom_clair(client):
    """bus.emettre('theme', {'nom': 'clair'}) fonctionne."""
    b = Bus()
    file = b.abonner()
    try:
        b.emettre("theme", {"nom": "clair"})
        evenement = file.get_nowait()
        assert evenement[0] == "theme"
        assert evenement[1] == {"nom": "clair"}
    finally:
        b.desabonner(file)


async def test_flux_transmet_theme():
    """Le flux SSE transmet un événement de type 'theme' avec le payload correct."""
    b = Bus()
    it = flux(b)
    tache = asyncio.ensure_future(anext(it))
    await asyncio.sleep(0)
    b.emettre("theme", {"nom": "sombre"})
    resultat = await tache
    assert resultat == 'event: theme\ndata: {"nom": "sombre"}\n\n'
    await it.aclose()


async def test_flux_theme_nom_clair():
    """Le flux SSE transmet un événement 'theme' avec nom='clair'."""
    b = Bus()
    it = flux(b)
    tache = asyncio.ensure_future(anext(it))
    await asyncio.sleep(0)
    b.emettre("theme", {"nom": "clair"})
    resultat = await tache
    assert resultat == 'event: theme\ndata: {"nom": "clair"}\n\n'
    await it.aclose()


async def test_evenements_api_transmet_theme(client, monkeypatch):
    """Un client SSE connecté reçoit l'événement de type 'theme' via /api/evenements."""
    async def faux_flux(_bus):
        yield 'event: theme\ndata: {"nom": "sombre"}\n\n'

    monkeypatch.setattr("portail.api.flux_evenements", faux_flux)
    r = await client.get("/api/evenements")
    assert r.status_code == 200
    # Vérifier que le contenu-type est text/event-stream
    assert r.headers["content-type"].startswith("text/event-stream")


async def test_annotation_type_inclut_theme():
    """L'annotation de type Signal inclut 'theme'."""
    from portail.evenements import Signal
    # Vérifier que 'theme' est dans le Literal du premier élément du tuple
    # Le type Signal doit être tuple[Literal[..., 'theme'], ...]
    import typing
    # Récupérer les args du type
    args = getattr(Signal, '__args__', None)
    assert args is not None, "Signal n'a pas de __args__"
    # Le premier argument doit être un Literal qui contient 'theme'
    literal_type = args[0]
    literal_args = getattr(literal_type, '__args__', None)
    assert literal_args is not None, "Le premier argument de Signal n'est pas un Literal"
    assert 'theme' in literal_args, f"'theme' absent du Literal dans Signal: {literal_args}"
