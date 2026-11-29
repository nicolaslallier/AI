"""Propositions de l'agent de tâches : lecture de sa réponse, enregistrement, acceptation."""

import copy
import re
import unicodedata
from collections.abc import Collection, Mapping
from itertools import pairwise
from typing import Annotated, Literal

from pydantic import BaseModel, Field, ValidationError, field_validator
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from portail.agents import Catalogue
from portail.db import Document, Etape, Pipeline, Projet, Proposition, Tache
from portail.etats import Etat
from portail.moteur import Refus, terminer_etape
from portail.schemas import DonneesTache, DonneesTachePartielles, _titre_valide
from portail.taches import (
    CHAMPS,
    _dependances,
    creer_tache,
    definir_dependances,
    modifier_tache,
    supprimer_tache,
)

MODIFIABLES = ("a_faire", "prete")
PERIMEE = "proposition périmée : la tâche a changé depuis"


class _Contenu(BaseModel):
    titre: str
    description: str = ""
    criteres: list[str] = []
    fichiers: list[str] = []
    depend_de: list[str] = []

    _titre = field_validator("titre")(_titre_valide)


class Nouvelle(_Contenu):
    sorte: Literal["nouvelle"]
    cle: str


class Modification(_Contenu):
    """Partielle : seuls les champs donnés par l'agent sont stockés et appliqués."""

    sorte: Literal["modification"]
    tache_id: int
    titre: str = ""
    raison: str = ""


class Retrait(BaseModel):
    sorte: Literal["retrait"]
    tache_id: int
    raison: str


PropositionLue = Annotated[Nouvelle | Modification | Retrait, Field(discriminator="sorte")]


class _Reponse(BaseModel):
    propositions: list[PropositionLue]


SCHEMA_PROPOSITIONS = _Reponse.model_json_schema()
_REF = re.compile(r"T(\d+)")


def schema_propositions(modifiables: list[int]) -> dict:
    """Schéma imposé au modèle : `tache_id` limité aux tâches modifiables ;
    sans aucune, des tâches nouvelles seulement (le modèle n'invente plus de cible)."""
    s = copy.deepcopy(SCHEMA_PROPOSITIONS)
    if not modifiables:
        s["$defs"] = {"Nouvelle": s["$defs"]["Nouvelle"]}
        s["properties"]["propositions"]["items"] = {"$ref": "#/$defs/Nouvelle"}
        return s
    for sorte in ("Modification", "Retrait"):
        s["$defs"][sorte]["properties"]["tache_id"]["enum"] = modifiables
    return s


def lire_propositions(
    texte: str,
    taches: dict[int, str | None],
    ecarter: bool = False,
    precedentes: Collection[str] = (),
) -> list[PropositionLue]:
    """`taches` : chaque tâche du projet → raison de non-modification, ou None.
    `ecarter` : une cible non modifiable ne bloque que si rien d'autre ne reste ;
    `enregistrer_propositions` l'écarte ensuite.
    `precedentes` : clés des morceaux précédents, citables dans `depend_de`, pas réutilisables."""
    try:
        lues = _Reponse.model_validate_json(texte).propositions
    except ValidationError as e:
        details = "; ".join(f"{'.'.join(map(str, x['loc']))} : {x['msg']}" for x in e.errors())
        raise ValueError(f"JSON invalide ou mal formé ({details})") from None
    cles = [p.cle for p in lues if isinstance(p, Nouvelle)]
    if doubles := sorted({c for c in cles if cles.count(c) > 1}):
        raise ValueError(f"clé en double : {', '.join(doubles)}")
    if reprises := sorted({c for c in cles if c in precedentes}):
        raise ValueError(f"clé déjà utilisée par un morceau précédent : {', '.join(reprises)}")
    refus = {}
    for p in lues:
        if not isinstance(p, Nouvelle):
            if p.tache_id not in taches:
                refus.setdefault(p.tache_id, "tâche absente du projet")
            elif raison := taches[p.tache_id]:
                refus.setdefault(p.tache_id, raison)
    reste = [p for p in lues if isinstance(p, Nouvelle) or p.tache_id not in refus]
    if refus and not (ecarter and reste):
        liste = "; ".join(f"T{i} : {r}" for i, r in refus.items())
        raise ValueError(f"{liste} ; propose une tâche nouvelle")
    for p in lues:
        nom = p.cle if isinstance(p, Nouvelle) else f"T{getattr(p, 'tache_id', '')}"
        for d in getattr(p, "depend_de", []):
            if d == nom:
                raise ValueError(f"{nom} dépend d'elle-même")
            if d in cles or d in precedentes:
                continue
            if (m := _REF.fullmatch(d)) and int(m[1]) in taches:
                continue
            if m:
                raise ValueError(f"{nom} : la tâche {d} n'existe pas dans le projet")
            raise ValueError(f"{nom} : dépendance inconnue « {d} »")
    return lues


# --- découpage du plan : un appel au modèle par morceau d'étapes -----------------------

ETAPES_PAR_APPEL = 3  # au-delà, un gros plan dépassait le délai LiteLLM (408) en un seul appel
DEJA_CIBLEE = "tâche déjà modifiée ou retirée par un morceau précédent"
_TITRE = re.compile(r"^ {0,3}(#{1,6})\s+(.*?)\s*#*\s*$")
_CLOTURE = re.compile(r"^\s*(```|~~~)")
_NUMERO = re.compile(r"^( *)\d+[.)]\s+\S")
_PUCE = re.compile(r"^( *)[-*+]\s+\S")


def _sans_accents(texte: str) -> str:
    return unicodedata.normalize("NFKD", texte).encode("ascii", "ignore").decode().lower()


def _titres(lignes: list[str]) -> list[tuple[int, str] | None]:
    """Par ligne : (niveau, texte) si c'est un titre hors bloc de code, sinon None."""
    sortie, dans_code = [], False
    for ligne in lignes:
        if _CLOTURE.match(ligne):
            dans_code = not dans_code
            sortie.append(None)
            continue
        m = None if dans_code else _TITRE.match(ligne)
        sortie.append((len(m[1]), m[2]) if m else None)
    return sortie


def _decouper(lignes: list[str], debuts: list[int]) -> list[str]:
    bornes = debuts + [len(lignes)]
    return [
        "\n".join(lignes[a:b]).rstrip()
        for a, b in pairwise(bornes)
        if "\n".join(lignes[a:b]).strip()
    ]


def extraire_etapes(plan: str) -> list[str]:
    """Les étapes de la section « Étapes » du plan : sous-titres, sinon items numérotés
    de premier niveau, sinon puces de premier niveau. Liste vide si rien d'exploitable."""
    lignes = plan.splitlines()
    titres = _titres(lignes)
    debut = next(
        (
            i
            for i, t in enumerate(titres)
            if t and re.sub(r"^[\W\d_]+", "", _sans_accents(t[1])).startswith("etapes")
        ),
        None,
    )
    if debut is None:
        return []
    niveau = titres[debut][0]
    fin = next(
        (i for i in range(debut + 1, len(lignes)) if titres[i] and titres[i][0] <= niveau),
        len(lignes),
    )
    section, marques = lignes[debut + 1 : fin], titres[debut + 1 : fin]
    if sous := [t[0] for t in marques if t]:
        haut = min(sous)
        return _decouper(section, [i for i, t in enumerate(marques) if t and t[0] == haut])
    dans_code, numeros, puces = False, [], []
    for i, ligne in enumerate(section):
        if _CLOTURE.match(ligne):
            dans_code = not dans_code
            continue
        if dans_code:
            continue
        if m := _NUMERO.match(ligne):
            numeros.append((len(m[1]), i))
        elif m := _PUCE.match(ligne):
            puces.append((len(m[1]), i))
    items = numeros or puces  # premier niveau : l'indentation la plus faible
    marge = min((r for r, _ in items), default=0)
    return _decouper(section, [i for r, i in items if r == marge])


def grouper_etapes(etapes: list[str], taille: int = ETAPES_PAR_APPEL) -> list[list[str]]:
    return [etapes[i : i + taille] for i in range(0, len(etapes), taille)]


def consigne_morceau(
    rang: int,
    total: int,
    etapes: list[str],
    precedentes: Mapping[str, str],
    cibles: Collection[int],
) -> str:
    """Message ajouté après la consigne de l'agent : les étapes de ce morceau seulement."""
    texte = (
        f"Le plan est traité par morceaux : voici le morceau {rang}/{total}. Propose les tâches "
        "pour ces étapes du plan seulement ; les autres étapes sont traitées à part.\n\n"
        + "\n\n".join(etapes)
    )
    if precedentes:
        texte += (
            "\n\nTâches déjà proposées pour les morceaux précédents : ne les propose pas de "
            'nouveau et ne réutilise pas leurs clés ; "depend_de" peut les citer par leur clé.\n'
            + "\n".join(f"- {c} : {t}" for c, t in precedentes.items())
        )
    if cibles:
        texte += (
            "\n\nTâches existantes déjà modifiées ou retirées par un morceau précédent : "
            + ", ".join(f"T{i}" for i in sorted(cibles))
            + ". Ne les propose plus en modification ni en retrait."
        )
    return texte


async def _verrouiller_projet(session: AsyncSession, projet_id: int) -> None:
    await session.scalar(select(Projet.id).where(Projet.id == projet_id).with_for_update())


async def _tache_verrouillee(session: AsyncSession, tache_id: int | None) -> Tache | None:
    if tache_id is None:
        return None
    return await session.scalar(
        select(Tache)
        .where(Tache.id == tache_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )


def _raison(tache: Tache | None, projet_id: int) -> str | None:
    if tache is None or tache.projet_id != projet_id:
        return "tâche absente du projet"
    if tache.colonne not in MODIFIABLES:
        return f"tâche en colonne {tache.colonne}"
    if tache.protegee:
        return "tâche protégée"
    if tache.verrou is not None:
        return "tâche verrouillée"
    return None


async def plan_du_pipeline(session: AsyncSession, pipeline_id: int) -> Document | None:
    return await session.scalar(
        select(Document).where(
            Document.pipeline_id == pipeline_id,
            Document.type == "plan",
            Document.etat == "validee",
        )
    )


async def enregistrer_propositions(
    session: AsyncSession, etape: Etape, lues: list[PropositionLue], auteur: str
) -> list[str]:
    """Enregistre les propositions `ouverte` ; renvoie les refus « T<id> : <raison> ».
    `auteur` n'est pas stocké : l'acceptation le retrouve par l'agent de l'étape."""
    projet_id = (await session.get(Pipeline, etape.pipeline_id)).projet_id
    await _verrouiller_projet(session, projet_id)
    refus = []
    for p in lues:
        version = None
        if not isinstance(p, Nouvelle):
            tache = await _tache_verrouillee(session, p.tache_id)
            if raison := _raison(tache, projet_id):
                refus.append(f"T{p.tache_id} : {raison}")
                continue
            version = tache.version
        session.add(
            Proposition(
                pipeline_id=etape.pipeline_id,
                etape_id=etape.id,
                projet_id=projet_id,
                sorte=p.sorte,
                cle=getattr(p, "cle", None),
                tache_id=getattr(p, "tache_id", None),
                version_tache=version,
                donnees=p.model_dump(
                    exclude={"sorte", "cle", "tache_id"}, exclude_unset=isinstance(p, Modification)
                ),
                etat="ouverte",
            )
        )
    await session.flush()
    return refus


async def _ouvrir(session: AsyncSession, proposition: Proposition) -> None:
    """Projet verrouillé d'abord, puis la proposition relue sous verrou."""
    await _verrouiller_projet(session, proposition.projet_id)
    await session.refresh(proposition, with_for_update=True)
    if proposition.etat != "ouverte":
        raise Refus(409, f"proposition déjà traitée ({proposition.etat})")


async def _resoudre(session: AsyncSession, proposition: Proposition, acceptees) -> list[int]:
    """Clés acceptées → tâches créées ; « T<id> » → tâches encore présentes dans le projet."""
    par_cle = {p.cle: p.tache_creee_id for p in acceptees if p.cle and p.tache_creee_id}
    ids = set()
    for d in proposition.donnees.get("depend_de", []):
        if d in par_cle:
            ids.add(par_cle[d])
        elif m := _REF.fullmatch(d):
            ids.add(int(m[1]))
    presents = await session.scalars(
        select(Tache.id).where(Tache.projet_id == proposition.projet_id, Tache.id.in_(ids))
    )
    return sorted(presents.all())


async def accepter(
    session: AsyncSession, proposition: Proposition, donnees_modifiees: DonneesTache | None
) -> None:
    """Ne commite pas. Une proposition périmée est marquée (flush) avant le Refus 409 :
    l'appelant commite ce marquage."""
    await _ouvrir(session, proposition)
    etape = await session.get(Etape, proposition.etape_id)
    auteur = "nicolas" if donnees_modifiees else f"agent:{etape.agent}"
    acceptees = (
        await session.scalars(
            select(Proposition).where(
                Proposition.pipeline_id == proposition.pipeline_id,
                Proposition.etat == "acceptee",
            )
        )
    ).all()
    d = proposition.donnees
    if proposition.sorte != "nouvelle":
        tache = await _tache_verrouillee(session, proposition.tache_id)
        if _raison(tache, proposition.projet_id) or tache.version != proposition.version_tache:
            proposition.etat = "perimee"
            await session.flush()
            raise Refus(409, PERIMEE)
    if proposition.sorte == "retrait":
        await supprimer_tache(session, tache, auteur)
        proposition.etat = "acceptee"
        await session.flush()
        return
    deps = await _resoudre(session, proposition, acceptees)
    if proposition.sorte == "nouvelle":
        base = donnees_modifiees or DonneesTache(
            titre=d.get("titre", ""),
            description=d.get("description", ""),
            criteres=d.get("criteres", []),
            fichiers=d.get("fichiers", []),
        )
        plan = await plan_du_pipeline(session, proposition.pipeline_id)
        tache = await creer_tache(
            session,
            proposition.projet_id,
            base.model_copy(update={"depend_de": sorted(set(deps) | set(base.depend_de))}),
            auteur,
            origine="agent",
            document_id=plan.id if plan else None,
            protegee=donnees_modifiees is not None,
        )
        proposition.tache_creee_id = tache.id
        # les propositions acceptées plus tôt qui dépendaient de cette clé sont reliées
        # seulement les tâches créées par une `nouvelle` : une cible de modification peut être
        # devenue protégée, verrouillée ou sortie de a_faire/prete
        for p in acceptees:
            if proposition.cle in p.donnees.get("depend_de", []) and p.tache_creee_id:
                cible = await session.get(Tache, p.tache_creee_id)
                if cible is not None:
                    actuelles = await _dependances(session, cible.id)
                    await definir_dependances(session, cible, actuelles + [tache.id])
    else:
        if donnees_modifiees:  # la modale envoie tous les champs
            valeurs = donnees_modifiees.model_dump(include={*CHAMPS})
            valeurs["depend_de"] = sorted(set(deps) | set(donnees_modifiees.depend_de))
        else:  # seulement les champs donnés par l'agent
            valeurs = {c: d[c] for c in CHAMPS if c in d}
            if "depend_de" in d:
                valeurs["depend_de"] = deps
        await modifier_tache(session, tache, DonneesTachePartielles(**valeurs), auteur)
    proposition.etat = "acceptee"
    await session.flush()


async def tout_accepter(session: AsyncSession, etape_id: int) -> int:
    """Accepte les propositions ouvertes de l'étape, dans l'ordre ; renvoie le nombre de périmées."""
    ids = (
        await session.scalars(
            select(Proposition.id)
            .where(Proposition.etape_id == etape_id, Proposition.etat == "ouverte")
            .order_by(Proposition.id)
        )
    ).all()
    perimees = 0
    for i in ids:
        p = await session.get(Proposition, i)
        try:
            await accepter(session, p, None)
        except Refus:
            if p.etat != "perimee":
                raise
            perimees += 1
    return perimees


async def rejeter(session: AsyncSession, proposition: Proposition) -> None:
    await _ouvrir(session, proposition)
    proposition.etat = "rejetee"
    await session.flush()


async def fermer_si_fini(
    session: AsyncSession, catalogue: Catalogue, etape_id: int
) -> Etape | None:
    """Termine l'étape quand plus aucune proposition n'est ouverte ; renvoie la suivante à lancer."""
    ouvertes = await session.scalar(
        select(func.count()).where(Proposition.etape_id == etape_id, Proposition.etat == "ouverte")
    )
    if ouvertes:
        return None
    etape = await session.scalar(select(Etape).where(Etape.id == etape_id).with_for_update())
    if etape.etat != Etat.EN_ATTENTE:
        return None
    return await terminer_etape(session, catalogue, etape)
