"""Étape de tâches découpée : un appel au modèle par morceau d'étapes du plan."""

import pytest
from test_etapes_depot import _projet
from test_propositions import _deps, _json, _lancer, _m, _n, _propositions, _tache_agent

from portail.db import Etape
from portail.propositions import (
    DEJA_CIBLEE,
    ETAPES_PAR_APPEL,
    extraire_etapes,
    grouper_etapes,
    lire_propositions,
)

# --- parseur d'étapes ----------------------------------------------------------------

PLAN_NUMEROTE = """# Plan

## SHA lu

abc123

## Résumé

1. Ceci n'est pas une étape.

## Étapes (dans l'ordre)

Introduction ignorée.

1. Ajouter le modèle `Theme`.
   - détail du modèle
   - autre détail
2) Écrire la migration.

   Suite du texte de l'étape 2.
3. Brancher l'API :
   1. sous-étape imbriquée
   2. autre sous-étape

## Risques

1. Pas une étape non plus.
"""


def test_extraire_etapes_liste_numerotee():
    assert extraire_etapes(PLAN_NUMEROTE) == [
        "1. Ajouter le modèle `Theme`.\n   - détail du modèle\n   - autre détail",
        "2) Écrire la migration.\n\n   Suite du texte de l'étape 2.",
        "3. Brancher l'API :\n   1. sous-étape imbriquée\n   2. autre sous-étape",
    ]


def test_extraire_etapes_sous_titres():
    plan = """# Plan
## 4. Etapes
### Étape 1 : modèle
1. créer la table
2. l'indexer
### Étape 2 : API
Texte.
## 5. Risques
- aucun
"""
    assert extraire_etapes(plan) == [
        "### Étape 1 : modèle\n1. créer la table\n2. l'indexer",
        "### Étape 2 : API\nTexte.",
    ]


def test_extraire_etapes_ignore_les_blocs_de_code():
    plan = """## Étapes
1. Lancer :
   ```bash
   # pas un titre
   2. pas une étape
   ```
```
# pas un titre non plus
```
2. Vérifier.
## Risques
"""
    etapes = extraire_etapes(plan)
    assert len(etapes) == 2
    assert etapes[0].startswith("1. Lancer :") and "# pas un titre non plus" in etapes[0]
    assert etapes[1] == "2. Vérifier."


def test_extraire_etapes_puces_si_pas_de_numeros():
    assert extraire_etapes("## Étapes\n- un\n  suite\n- deux\n") == ["- un\n  suite", "- deux"]


@pytest.mark.parametrize(
    "plan",
    ["# Plan", "", "## Résumé\n1. a\n2. b", "## Étapes\nTout en prose, sans liste.", "## Étapes"],
)
def test_extraire_etapes_rien_d_exploitable(plan):
    assert extraire_etapes(plan) == []


def test_grouper_etapes():
    assert grouper_etapes(list("abcdefg"), 3) == [["a", "b", "c"], ["d", "e", "f"], ["g"]]
    assert grouper_etapes([], 3) == []


# --- validation inter-morceaux --------------------------------------------------------


def test_lire_propositions_dependance_vers_un_morceau_precedent():
    (n,) = lire_propositions(_json(_n("n3", depend_de=["n1"])), {}, precedentes={"n1"})
    assert n.depend_de == ["n1"]
    with pytest.raises(ValueError, match="inconnue"):
        lire_propositions(_json(_n("n3", depend_de=["n1"])), {})


def test_lire_propositions_cle_deja_prise_par_un_morceau_precedent():
    with pytest.raises(ValueError, match="clé déjà utilisée par un morceau précédent : n1"):
        lire_propositions(_json(_n("n1")), {}, precedentes={"n1"})


# --- étape de tâches découpée ---------------------------------------------------------


def _plan(n: int) -> str:
    return "# Plan\n\n## Étapes\n\n" + "\n".join(f"{i}. Étape E{i}." for i in range(1, n + 1))


def _appels_taches(faux_llm) -> list[dict]:
    return [a for a in faux_llm.appels if a.get("response_format")]


def _dernier_user(appel) -> str:
    return appel["messages"][-1]["content"]


async def test_plan_decoupe_en_plusieurs_appels(client, sessions, faux_llm):
    n = 2 * ETAPES_PAR_APPEL + 1  # trois morceaux, le dernier d'une seule étape
    pid, _, eid = await _lancer(
        client,
        sessions,
        faux_llm,
        _json(_n("n1")),
        _json(_n("n2", depend_de=["n1"])),
        _json(_n("n3", depend_de=["n1", "n2"])),
        plan=_plan(n),
    )
    appels = _appels_taches(faux_llm)
    assert len(appels) == 3
    for i, appel in enumerate(appels):
        systemes = [m["content"] for m in appel["messages"] if m["role"] == "system"]
        assert any(s.startswith("Plan validé :") and "E1." in s for s in systemes)  # plan entier
        consigne = _dernier_user(appel)
        assert f"morceau {i + 1}/3" in consigne
        dans = {k for k in range(1, n + 1) if f"E{k}." in consigne}
        assert dans == set(range(i * ETAPES_PAR_APPEL + 1, min(n, (i + 1) * ETAPES_PAR_APPEL) + 1))
    assert "n1" not in _dernier_user(appels[0])
    assert "n1" in _dernier_user(appels[1]) and "n2" in _dernier_user(appels[2])
    props = await _propositions(sessions, eid)
    assert [(p.cle, p.donnees["depend_de"]) for p in props] == [
        ("n1", []),
        ("n2", ["n1"]),
        ("n3", ["n1", "n2"]),
    ]
    r = await client.post(f"/api/etapes/{eid}/propositions/tout-accepter")
    assert r.status_code == 200, r.text
    deps, ids = await _deps(client, pid)
    assert deps["n3"] == sorted([ids["n1"], ids["n2"]])


async def test_peu_d_etapes_un_seul_appel(client, sessions, faux_llm):
    _, _, eid = await _lancer(
        client, sessions, faux_llm, _json(_n("n1")), plan=_plan(ETAPES_PAR_APPEL)
    )
    (appel,) = _appels_taches(faux_llm)
    assert appel["messages"][-1] == {"role": "user", "content": "Propose les tâches."}
    assert len(await _propositions(sessions, eid)) == 1


async def test_relance_par_morceau(client, sessions, faux_llm):
    """Le 2e morceau reprend une clé du 1er : seul ce morceau est relancé."""
    _, _, eid = await _lancer(
        client,
        sessions,
        faux_llm,
        _json(_n("n1")),
        _json(_n("n1")),
        _json(_n("n2")),
        plan=_plan(ETAPES_PAR_APPEL + 1),
    )
    appels = _appels_taches(faux_llm)
    assert len(appels) == 3
    relance = appels[2]["messages"]
    assert relance[-1]["content"].startswith("Réponse invalide : clé déjà utilisée")
    assert "morceau 2/2" in relance[-3]["content"]  # la relance garde la consigne du morceau
    assert "morceau 1/2" not in relance[-3]["content"]
    assert [p.cle for p in await _propositions(sessions, eid)] == ["n1", "n2"]


async def test_morceau_invalide_deux_fois_echoue_sans_rien_enregistrer(client, sessions, faux_llm):
    _, _, eid = await _lancer(
        client,
        sessions,
        faux_llm,
        _json(_n("n1")),
        "{oups",
        "{encore",
        plan=_plan(ETAPES_PAR_APPEL + 1),
    )
    async with sessions() as s:
        etape = await s.get(Etape, eid)
    assert etape.etat == "echouee"
    assert etape.erreur.startswith("propositions invalides : ")
    assert "morceau 2/2" in etape.erreur
    assert await _propositions(sessions, eid) == []  # atomique : n1 non plus


async def test_pas_de_modification_en_double(client, sessions, faux_llm):
    pid = await _projet(sessions)
    tid = await _tache_agent(sessions, pid)
    _, _, eid = await _lancer(
        client,
        sessions,
        faux_llm,
        _json(_m(tid, "Par le morceau 1")),
        _json(_m(tid, "Par le morceau 2"), _n("n2", depend_de=[f"T{tid}"])),
        _json(_n("n2", depend_de=[f"T{tid}"])),
        pid=pid,
        plan=_plan(ETAPES_PAR_APPEL + 1),
    )
    appels = _appels_taches(faux_llm)
    schema = appels[1]["response_format"]["json_schema"]["schema"]
    assert set(schema["$defs"]) == {"Nouvelle"}  # plus aucune cible modifiable
    assert f"T{tid}" in _dernier_user(appels[1])  # le modèle sait qu'elle est déjà traitée
    assert DEJA_CIBLEE in _dernier_user(appels[2])  # relance du morceau 2
    props = await _propositions(sessions, eid)
    assert [(p.sorte, p.tache_id, p.cle) for p in props] == [
        ("modification", tid, None),
        ("nouvelle", None, "n2"),
    ]
    assert props[0].donnees["titre"] == "Par le morceau 1"


async def test_doublon_ecarte_a_la_relance(client, sessions, faux_llm):
    """Relance : la cible déjà traitée est écartée, le reste du morceau est gardé."""
    pid = await _projet(sessions)
    tid = await _tache_agent(sessions, pid)
    deuxieme = _json(_m(tid, "Par le morceau 2"), _n("n2"))
    _, _, eid = await _lancer(
        client,
        sessions,
        faux_llm,
        _json({"sorte": "retrait", "tache_id": tid, "raison": "inutile"}),
        deuxieme,
        deuxieme,
        pid=pid,
        plan=_plan(ETAPES_PAR_APPEL + 1),
    )
    props = await _propositions(sessions, eid)
    assert [(p.sorte, p.tache_id) for p in props] == [("retrait", tid), ("nouvelle", None)]


async def test_progression_publiee_par_morceau(client, sessions, faux_llm, monkeypatch):
    from portail.chat import Diffuseur

    publies = []
    originale = Diffuseur.publier

    def publier(self, etape_id, evenement):
        publies.append(evenement)
        originale(self, etape_id, evenement)

    monkeypatch.setattr(Diffuseur, "publier", publier)
    await _lancer(
        client,
        sessions,
        faux_llm,
        _json(_n("n1")),
        _json(_n("n2")),
        plan=_plan(ETAPES_PAR_APPEL + 1),
    )
    libelles = [e["libelle"] for e in publies if e["type"] == "outil"]
    assert libelles == ["propositions : morceau 1/2", "propositions : morceau 2/2"]
