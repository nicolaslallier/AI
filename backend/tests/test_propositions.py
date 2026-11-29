import json

import pytest
from sqlalchemy import select
from test_etapes_depot import _attendre, _planifier, _projet

from portail.db import Etape, Message, Pipeline, Proposition, Tache, TacheEvenement
from portail.propositions import (
    Modification,
    enregistrer_propositions,
    lire_propositions,
    schema_propositions,
)
from portail.schemas import DonneesTache
from portail.taches import creer_tache


def _n(cle, titre=None, depend_de=()):
    return {"sorte": "nouvelle", "cle": cle, "titre": titre or cle, "description": "",
            "criteres": [], "fichiers": [], "depend_de": list(depend_de)}  # fmt: skip


def _m(tache_id, titre):
    return {"sorte": "modification", "tache_id": tache_id, "titre": titre, "description": "",
            "criteres": [], "fichiers": [], "depend_de": []}  # fmt: skip


def _json(*props) -> str:
    return json.dumps({"propositions": list(props)})


@pytest.mark.parametrize(
    "texte, attendu",
    [
        ("{pas du json", "JSON"),
        (_json(_n("n1"), _n("n1")), "clé en double"),
        (_json(_n("n1", depend_de=["n1"])), "elle-même"),
        (_json(_n("n1", depend_de=["n9"])), "inconnue"),
        (_json(_n("n1", depend_de=["T999"])), "T999"),
        (_json({**_m(1, "x"), "depend_de": ["T1"]}), "elle-même"),
    ],
)
def test_lire_propositions(texte, attendu):
    with pytest.raises(ValueError, match=attendu):
        lire_propositions(texte, {1: None, 2: None})


@pytest.mark.parametrize(
    "prop, attendu",
    [(_m(2, "x"), "T2 : tâche protégée ; propose une tâche nouvelle"),
     (_m(9, "x"), "T9 : tâche absente du projet"),
     ({"sorte": "retrait", "tache_id": 2, "raison": "r"}, "T2 : tâche protégée")],
)  # fmt: skip
def test_lire_propositions_cible_non_modifiable(prop, attendu):
    with pytest.raises(ValueError, match=attendu):
        lire_propositions(_json(prop), {1: None, 2: "tâche protégée"})


def test_lire_propositions_toutes_les_cibles_non_modifiables():
    with pytest.raises(ValueError) as e:
        lire_propositions(_json(_m(2, "x"), _m(9, "y"), _m(2, "z")), {1: None, 2: "tâche protégée"})
    assert (
        str(e.value)
        == "T2 : tâche protégée; T9 : tâche absente du projet ; propose une tâche nouvelle"
    )


def test_lire_propositions_ecarter_garde_le_reste():
    texte = _json(_m(2, "x"), _n("n1"))
    assert [p.sorte for p in lire_propositions(texte, {2: "tâche protégée"}, ecarter=True)] == [
        "modification", "nouvelle"]  # fmt: skip
    with pytest.raises(ValueError, match="T2 : tâche protégée"):  # rien d'autre : échec
        lire_propositions(_json(_m(2, "x")), {2: "tâche protégée"}, ecarter=True)


def test_schema_propositions_limite_les_cibles():
    defs = schema_propositions([4, 7])["$defs"]
    assert defs["Modification"]["properties"]["tache_id"]["enum"] == [4, 7]
    assert defs["Retrait"]["properties"]["tache_id"]["enum"] == [4, 7]
    vide = schema_propositions([])  # aucune tâche modifiable : seulement des nouvelles
    assert vide["properties"]["propositions"]["items"] == {"$ref": "#/$defs/Nouvelle"}
    assert set(vide["$defs"]) == {"Nouvelle"}


def test_lire_propositions_depend_d_une_protegee():
    (n,) = lire_propositions(_json(_n("n1", depend_de=["T2"])), {2: "tâche protégée"})
    assert n.depend_de == ["T2"]


def test_lire_propositions_valide():
    lues = lire_propositions(
        _json(_n("n1", depend_de=["T1"]), _n("n2", depend_de=["n1"])), {1: None}
    )
    assert [p.cle for p in lues] == ["n1", "n2"]


async def _tache_agent(sessions, pid, titre="Existante") -> int:
    async with sessions() as s:
        t = await creer_tache(
            s, pid, DonneesTache(titre=titre), "agent:taches", origine="agent", protegee=False
        )
        await s.commit()
        return t.id


async def _lancer(client, sessions, faux_llm, *reponses, pid=None, plan="# Plan"):
    """Plan streamé puis validé : l'étape de tâches démarre seule avec `reponses`."""
    pid = pid or await _projet(sessions)
    faux_llm.morceaux = [plan]
    faux_llm.reponses = [{"content": r} for r in reponses]
    pipeline_id, eid = await _planifier(client, pid)
    r = await client.post(f"/api/etapes/{eid}/valider")
    assert r.status_code == 200, r.text
    etape_taches = r.json()["etapes"][1]["id"]
    await _attendre(client, etape_taches)
    return pid, pipeline_id, etape_taches


async def _etat(sessions, modele, id_):
    async with sessions() as s:
        return (await s.get(modele, id_)).etat


async def _propositions(sessions, eid) -> list[Proposition]:
    async with sessions() as s:
        q = select(Proposition).where(Proposition.etape_id == eid).order_by(Proposition.id)
        return list((await s.scalars(q)).all())


async def _deps(client, pid):
    """(dépendances par titre, id par titre)"""
    taches = (await client.get(f"/api/projets/{pid}/kanban")).json()["taches"]
    return {t["titre"]: t["depend_de"] for t in taches}, {t["titre"]: t["id"] for t in taches}


async def test_etape_taches_cree_des_propositions(client, sessions, faux_llm):
    pid, _, eid = await _lancer(client, sessions, faux_llm, _json(_n("n1"), _n("n2")))
    appel = faux_llm.appels[-1]
    assert appel["response_format"]["json_schema"]["name"] == "propositions"
    systemes = [m["content"] for m in appel["messages"] if m["role"] == "system"]
    assert "Plan validé :\n\n# Plan" in systemes
    assert any(t.startswith("Tâches existantes (JSON) :\n\n") for t in systemes)
    assert appel["messages"][-1] == {"role": "user", "content": "Propose les tâches."}

    assert await _etat(sessions, Etape, eid) == "en_attente"
    props = await _propositions(sessions, eid)
    assert [(p.sorte, p.cle, p.etat) for p in props] == [
        ("nouvelle", "n1", "ouverte"),
        ("nouvelle", "n2", "ouverte"),
    ]
    kanban = (await client.get(f"/api/projets/{pid}/kanban")).json()
    assert len(kanban["propositions"]) == 2


async def test_reponse_invalide_relance_une_fois(client, sessions, faux_llm):
    _, _, eid = await _lancer(
        client, sessions, faux_llm, _json(_n("n1", depend_de=["n1"])), _json(_n("n1"))
    )
    assert await _etat(sessions, Etape, eid) == "en_attente"
    assert len(await _propositions(sessions, eid)) == 1
    dernier = faux_llm.appels[-1]["messages"][-1]
    assert dernier["role"] == "user" and dernier["content"].startswith("Réponse invalide : ")
    assert dernier["content"].endswith("Renvoie uniquement le JSON corrigé.")


async def test_reponse_invalide_deux_fois_echoue(client, sessions, faux_llm):
    _, _, eid = await _lancer(client, sessions, faux_llm, "{oups", _json(_n("n1", depend_de=["x"])))
    async with sessions() as s:
        etape = await s.get(Etape, eid)
    assert etape.etat == "echouee"
    assert etape.erreur.startswith("propositions invalides : ")
    assert "inconnue" in etape.erreur
    assert await _propositions(sessions, eid) == []


async def test_tout_accepter_resout_les_dependances(client, sessions, faux_llm):
    _pid, pipeline_id, eid = await _lancer(
        client, sessions, faux_llm, _json(_n("n1"), _n("n2", depend_de=["n1"]))
    )
    r = await client.post(f"/api/etapes/{eid}/propositions/tout-accepter")
    assert r.status_code == 200, r.text
    assert r.json()["perimees"] == 0
    assert r.json()["propositions"] == []
    taches = {t["titre"]: t for t in r.json()["taches"]}
    assert [t["colonne"] for t in taches.values()] == ["a_faire", "a_faire"]
    assert taches["n2"]["depend_de"] == [taches["n1"]["id"]]
    assert taches["n1"]["origine"] == "agent" and not taches["n1"]["protegee"]
    assert taches["n1"]["document_id"] is not None  # le plan validé du pipeline
    assert await _etat(sessions, Etape, eid) == "terminee"
    assert await _etat(sessions, Pipeline, pipeline_id) == "terminee"


async def test_accepter_dans_le_desordre_relie_quand_meme(client, sessions, faux_llm):
    pid, _, eid = await _lancer(
        client, sessions, faux_llm, _json(_n("n1"), _n("n2", depend_de=["n1"]))
    )
    p1, p2 = await _propositions(sessions, eid)
    assert (await client.post(f"/api/propositions/{p2.id}/accepter")).status_code == 200
    assert await _etat(sessions, Etape, eid) == "en_attente"
    r = await client.post(f"/api/propositions/{p1.id}/accepter")
    assert r.status_code == 200, r.text
    deps, ids = await _deps(client, pid)
    assert deps["n2"] == [ids["n1"]]
    assert await _etat(sessions, Etape, eid) == "terminee"
    # déjà acceptée : 409
    assert (await client.post(f"/api/propositions/{p1.id}/accepter")).status_code == 409
    assert (await client.post(f"/api/propositions/{p1.id}/rejeter")).status_code == 409


async def test_rejeter_puis_terminer(client, sessions, faux_llm):
    _pid, _, eid = await _lancer(
        client, sessions, faux_llm, _json(_n("n1"), _n("n2", depend_de=["n1"]))
    )
    p1, p2 = await _propositions(sessions, eid)
    assert (await client.post(f"/api/propositions/{p1.id}/rejeter")).status_code == 200
    r = await client.post(f"/api/propositions/{p2.id}/accepter")
    assert r.status_code == 200, r.text
    assert r.json()["taches"][0]["depend_de"] == []  # n1 rejetée : dépendance ignorée
    assert await _etat(sessions, Etape, eid) == "terminee"


async def test_modifier_puis_accepter_protege(client, sessions, faux_llm):
    _pid, _, eid = await _lancer(client, sessions, faux_llm, _json(_n("n1"), _n("n2")))
    p1, _ = await _propositions(sessions, eid)
    corps = {"donnees": {"titre": "Titre de Nicolas", "criteres": ["ok"]}}
    r = await client.post(f"/api/propositions/{p1.id}/accepter", json=corps)
    assert r.status_code == 200, r.text
    (t,) = r.json()["taches"]
    assert (t["titre"], t["criteres"], t["protegee"]) == ("Titre de Nicolas", ["ok"], True)
    async with sessions() as s:
        ev = await s.scalar(select(TacheEvenement).where(TacheEvenement.tache_id == t["id"]))
    assert (ev.type, ev.auteur) == ("creation", "nicolas")


async def test_proposition_sur_tache_protegee_relance(client, sessions, faux_llm):
    pid = await _projet(sessions)
    tid = (await client.post(f"/api/projets/{pid}/taches", json={"titre": "Manuelle"})).json()["id"]
    _, _, eid = await _lancer(
        client, sessions, faux_llm, _json(_m(tid, "Réécrite"), _n("n1")), _json(_n("n1")), pid=pid
    )
    assert [p.sorte for p in await _propositions(sessions, eid)] == ["nouvelle"]
    dernier = faux_llm.appels[-1]["messages"][-1]["content"]
    assert f"T{tid} : tâche protégée ; propose une tâche nouvelle" in dernier


async def test_projet_sans_tache_schema_sans_modification(client, sessions, faux_llm):
    await _lancer(client, sessions, faux_llm, _json(_n("n1")))
    schema = faux_llm.appels[-1]["response_format"]["json_schema"]["schema"]
    assert set(schema["$defs"]) == {"Nouvelle"}


async def test_proposition_sur_tache_protegee_deux_fois_echoue(client, sessions, faux_llm):
    pid = await _projet(sessions)
    tid = (await client.post(f"/api/projets/{pid}/taches", json={"titre": "Manuelle"})).json()["id"]
    m = _json(_m(tid, "Réécrite"))
    _, _, eid = await _lancer(client, sessions, faux_llm, m, m, pid=pid)
    async with sessions() as s:
        etape = await s.get(Etape, eid)
    assert etape.etat == "echouee"
    assert "tâche protégée" in etape.erreur


async def test_proposition_sur_tache_protegee_deux_fois_ecartee(client, sessions, faux_llm):
    pid = await _projet(sessions)
    tid = (await client.post(f"/api/projets/{pid}/taches", json={"titre": "Manuelle"})).json()["id"]
    m = _json(_m(tid, "Réécrite"), _n("n1"))
    _, _, eid = await _lancer(client, sessions, faux_llm, m, m, pid=pid)
    assert [p.sorte for p in await _propositions(sessions, eid)] == ["nouvelle"]
    async with sessions() as s:
        assert (await s.get(Etape, eid)).etat != "echouee"
        contenus = (await s.scalars(select(Message.contenu).where(Message.etape_id == eid))).all()
    assert f"propositions écartées : T{tid} : tâche protégée" in contenus


async def test_proposition_perimee(client, sessions, faux_llm):
    pid = await _projet(sessions)
    tid = await _tache_agent(sessions, pid)
    _, _, eid = await _lancer(client, sessions, faux_llm, _json(_m(tid, "Par l'agent")), pid=pid)
    (p,) = await _propositions(sessions, eid)
    assert p.version_tache == 1
    r = await client.patch(f"/api/taches/{tid}", json={"titre": "Par Nicolas"})
    assert r.status_code == 200
    r = await client.post(f"/api/propositions/{p.id}/accepter")
    assert r.status_code == 409
    assert "périmée" in r.json()["detail"]
    assert await _etat(sessions, Proposition, p.id) == "perimee"
    async with sessions() as s:
        assert (await s.get(Tache, tid)).titre == "Par Nicolas"
    assert await _etat(sessions, Etape, eid) == "terminee"  # plus rien d'ouvert


async def test_modification_acceptee(client, sessions, faux_llm):
    pid = await _projet(sessions)
    tid = await _tache_agent(sessions, pid)
    _, _, eid = await _lancer(client, sessions, faux_llm, _json(_m(tid, "Par l'agent")), pid=pid)
    r = await client.post(f"/api/etapes/{eid}/propositions/tout-accepter")
    assert r.status_code == 200, r.text
    (t,) = r.json()["taches"]
    assert (t["titre"], t["version"], t["protegee"]) == ("Par l'agent", 2, False)


async def test_tout_accepter_saute_les_perimees(client, sessions, faux_llm):
    pid = await _projet(sessions)
    tid = await _tache_agent(sessions, pid)
    _, _, eid = await _lancer(
        client, sessions, faux_llm, _json(_m(tid, "Par l'agent"), _n("n1")), pid=pid
    )
    await client.patch(f"/api/taches/{tid}", json={"titre": "Par Nicolas"})
    r = await client.post(f"/api/etapes/{eid}/propositions/tout-accepter")
    assert r.status_code == 200, r.text
    assert r.json()["perimees"] == 1
    assert sorted(t["titre"] for t in r.json()["taches"]) == ["Par Nicolas", "n1"]
    assert await _etat(sessions, Etape, eid) == "terminee"


async def test_retrait_accepte_supprime_et_journalise(client, sessions, faux_llm):
    pid = await _projet(sessions)
    tid = await _tache_agent(sessions, pid)
    retrait = {"sorte": "retrait", "tache_id": tid, "raison": "inutile"}
    _, _, eid = await _lancer(client, sessions, faux_llm, _json(retrait), pid=pid)
    (p,) = await _propositions(sessions, eid)
    r = await client.post(f"/api/propositions/{p.id}/accepter")
    assert r.status_code == 200, r.text
    assert r.json()["taches"] == []
    async with sessions() as s:
        ev = (
            await s.scalars(
                select(TacheEvenement)
                .where(TacheEvenement.tache_id == tid)
                .order_by(TacheEvenement.id)
            )
        ).all()
    assert [(e.type, e.auteur) for e in ev] == [
        ("creation", "agent:taches"),
        ("suppression", "agent:taches"),
    ]


async def test_aucune_proposition_termine_l_etape(client, sessions, faux_llm):
    _, pipeline_id, eid = await _lancer(client, sessions, faux_llm, _json())
    assert await _etat(sessions, Etape, eid) == "terminee"
    assert await _etat(sessions, Pipeline, pipeline_id) == "terminee"


async def test_proposition_inconnue_404(client):
    assert (await client.post("/api/propositions/999/accepter")).status_code == 404


async def test_annexe_montre_ce_qu_une_modification_reecrit(client, sessions, faux_llm):
    pid = await _projet(sessions)
    t1 = await _tache_agent(sessions, pid, "Base")
    async with sessions() as s:
        donnees = DonneesTache(titre="Suite", description="Détail précis", depend_de=[t1])
        t2 = (await creer_tache(s, pid, donnees, "nicolas")).id
        await s.commit()
    await _lancer(client, sessions, faux_llm, _json(), pid=pid)
    annexe = next(
        m["content"]
        for m in faux_llm.appels[-1]["messages"]
        if m["content"].startswith("Tâches existantes (JSON) :")
    )
    taches = {t["id"]: t for t in json.loads(annexe.split("\n\n", 1)[1])}
    assert taches[t2]["description"] == "Détail précis"
    assert taches[t2]["depend_de"] == [f"T{t1}"]
    assert {"criteres", "fichiers", "verrou"} <= taches[t2].keys()


async def test_dependance_inverse_ignore_les_cibles_de_modification(client, sessions, faux_llm):
    pid = await _projet(sessions)
    tid = await _tache_agent(sessions, pid)
    modif = {**_m(tid, "Par l'agent"), "depend_de": ["n1"]}
    _, _, eid = await _lancer(client, sessions, faux_llm, _json(modif, _n("n1")), pid=pid)
    pm, pn = await _propositions(sessions, eid)
    assert (await client.post(f"/api/propositions/{pm.id}/accepter")).status_code == 200
    assert (await client.post(f"/api/propositions/{pn.id}/accepter")).status_code == 200
    deps, _ = await _deps(client, pid)
    assert deps["Par l'agent"] == []


async def test_etape_de_propositions_refuse_le_chat(client, sessions, faux_llm):
    _, _, eid = await _lancer(client, sessions, faux_llm, _json(_n("n1")))
    for r in (
        await client.post(f"/api/etapes/{eid}/messages", json={"contenu": "Salut"}),
        await client.post(f"/api/etapes/{eid}/rediger"),
    ):
        assert r.status_code == 409
        assert r.json()["detail"] == "étape de propositions : utiliser le kanban"


async def test_modification_partielle_garde_le_reste(client, sessions, faux_llm):
    pid = await _projet(sessions)
    t1 = await _tache_agent(sessions, pid, "Base")
    async with sessions() as s:
        donnees = DonneesTache(titre="Suite", criteres=["c"], depend_de=[t1])
        t2 = (
            await creer_tache(s, pid, donnees, "agent:taches", origine="agent", protegee=False)
        ).id
        await s.commit()
    modif = {"sorte": "modification", "tache_id": t2, "description": "Plus clair", "raison": "r"}
    _, _, eid = await _lancer(client, sessions, faux_llm, _json(modif), pid=pid)
    (p,) = await _propositions(sessions, eid)
    assert p.donnees == {"description": "Plus clair", "raison": "r"}
    assert (await client.post(f"/api/propositions/{p.id}/accepter")).status_code == 200
    kanban = (await client.get(f"/api/projets/{pid}/kanban")).json()
    t = next(x for x in kanban["taches"] if x["id"] == t2)
    assert (t["titre"], t["description"], t["criteres"], t["depend_de"]) == (
        "Suite",
        "Plus clair",
        ["c"],
        [t1],
    )


def test_modification_sans_titre_valide():
    (m,) = lire_propositions(
        _json({"sorte": "modification", "tache_id": 1, "criteres": []}), {1: None}
    )
    assert m.model_dump(exclude_unset=True) == {
        "sorte": "modification",
        "tache_id": 1,
        "criteres": [],
    }


async def test_sans_validation_les_taches_vont_au_kanban(client, sessions, faux_llm, monkeypatch):
    from conftest import CATALOGUE_TEST

    monkeypatch.setattr(CATALOGUE_TEST.agents["taches"], "sans_validation", True)
    pid, pipeline_id, eid = await _lancer(
        client, sessions, faux_llm, _json(_n("n1"), _n("n2", depend_de=["n1"]))
    )
    assert await _etat(sessions, Etape, eid) == "terminee"
    assert await _etat(sessions, Pipeline, pipeline_id) == "terminee"
    assert [p.etat for p in await _propositions(sessions, eid)] == ["acceptee", "acceptee"]
    kanban = (await client.get(f"/api/projets/{pid}/kanban")).json()
    assert kanban["propositions"] == []
    taches = sorted(kanban["taches"], key=lambda t: t["rang"])
    assert [(t["titre"], t["colonne"]) for t in taches] == [("n1", "prete"), ("n2", "prete")]
    async with sessions() as s:
        evs = (
            await s.scalars(
                select(TacheEvenement)
                .where(TacheEvenement.type == "deplacement")
                .order_by(TacheEvenement.id)
            )
        ).all()
    assert [(e.auteur, e.donnees["vers"]) for e in evs] == [("agent:taches", "prete")] * 2
    deps, _ = await _deps(client, pid)
    assert sorted(len(d) for d in deps.values()) == [0, 1]


async def test_sans_validation_modification_reste_en_place(client, sessions, faux_llm, monkeypatch):
    from conftest import CATALOGUE_TEST

    monkeypatch.setattr(CATALOGUE_TEST.agents["taches"], "sans_validation", True)
    pid = await _projet(sessions)
    tid = await _tache_agent(sessions, pid)
    await _lancer(client, sessions, faux_llm, _json(_m(tid, "Par l'agent")), pid=pid)
    async with sessions() as s:
        assert (await s.get(Tache, tid)).colonne == "a_faire"
    async with sessions() as s:
        assert (await s.get(Tache, tid)).titre == "Par l'agent"


async def test_enregistrer_propositions_refuse_une_cible_protegee(client, sessions, faux_llm):
    pid = await _projet(sessions)
    tid = (await client.post(f"/api/projets/{pid}/taches", json={"titre": "Manuelle"})).json()["id"]
    _, _, eid = await _lancer(client, sessions, faux_llm, _json(_n("n1")), pid=pid)
    async with sessions() as s:
        etape = await s.get(Etape, eid)
        refus = await enregistrer_propositions(
            s, etape, [Modification(sorte="modification", tache_id=tid, titre="x")], "agent:taches"
        )
    assert refus == [f"T{tid} : tâche protégée"]
