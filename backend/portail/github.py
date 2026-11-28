"""Client GitHub App : jeton d'installation, branches, pull requests."""

import base64
import binascii
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal
from urllib.parse import quote

import httpx
import jwt
from cryptography.hazmat.primitives import serialization

API = "https://api.github.com"
_DEPOT = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_URL = re.compile(r"^https://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?/?$")
_MARGE_S = 300


class ErreurGitHub(Exception):
    """`statut` : code HTTP de GitHub ; None si GitHub est injoignable ; 0 sinon (donnée
    ou réponse invalide)."""

    def __init__(self, message: str, statut: int | None = 0):
        super().__init__(message)
        self.statut = statut

    @property
    def transitoire(self) -> bool:
        """Injoignable, 5xx ou 429 : à retenter plus tard."""
        return self.statut is None or self.statut == 429 or self.statut >= 500


@dataclass(frozen=True)
class CommentaireGitHub:
    id: int
    type: Literal["revue", "ligne", "conversation"]
    auteur: str
    auteur_type: str  # User, Bot…
    texte: str
    cree_le: datetime
    url: str
    etat_revue: str | None = None  # revue : APPROVED, CHANGES_REQUESTED, COMMENTED, DISMISSED
    revue_id: int | None = None  # ligne : pull_request_review_id
    chemin: str | None = None
    ligne: int | None = None


_PAGE = 100
_PAGES_MAX = 10


def _raison(r: httpx.Response) -> str:
    """Le seul champ `message` de GitHub, sur une ligne et court : jamais le corps brut."""
    try:
        message = r.json().get("message")
    except (ValueError, AttributeError):
        message = None
    if not isinstance(message, str):
        return ""
    return " : " + " ".join("".join(c if c.isprintable() else " " for c in message).split())[:100]


def depot_depuis_url(url: str) -> str:
    m = _URL.match(url.strip())
    if not m:
        raise ErreurGitHub("URL de dépôt GitHub invalide")
    return f"{m[1]}/{m[2]}"


def _valider_depot(depot: str) -> None:
    if not _DEPOT.match(depot) or ".." in depot:
        raise ErreurGitHub(f"dépôt invalide : {depot!r}")


class GitHubApp:
    def __init__(
        self,
        app_id: str,
        cle_b64: str,
        transport: httpx.AsyncBaseTransport | None = None,
        horloge: Callable[[], float] = time.time,
    ):
        try:
            pem = base64.b64decode(cle_b64, validate=True)
            serialization.load_pem_private_key(pem, password=None)
        except (binascii.Error, ValueError, TypeError):
            # jamais la valeur de la clé dans le message
            raise ErreurGitHub("clé de l'App GitHub invalide (PEM en base64 attendu)") from None
        self._app_id = app_id
        self._pem = pem
        self._transport = transport
        self._horloge = horloge
        self._cache: dict[int, tuple[str, float]] = {}  # installation -> (jeton, expiration)

    def _jwt(self) -> str:
        t = int(self._horloge())
        return jwt.encode(
            {"iat": t - 60, "exp": t + 540, "iss": self._app_id}, self._pem, algorithm="RS256"
        )

    async def _appel(self, methode: str, chemin: str, jeton: str, corps: dict | None = None) -> Any:
        entetes = {
            "Authorization": f"Bearer {jeton}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        try:
            async with httpx.AsyncClient(transport=self._transport, timeout=30) as c:
                r = await c.request(methode, API + chemin, json=corps, headers=entetes)
        except httpx.HTTPError as e:
            raise ErreurGitHub(f"GitHub injoignable : {type(e).__name__}", None) from None
        if r.status_code >= 400:
            raise ErreurGitHub(
                f"GitHub {r.status_code} sur {methode} {chemin}{_raison(r)}", r.status_code
            )
        if r.status_code == 204:  # No Content (DELETE)
            return None
        try:
            return r.json()
        except ValueError:
            raise ErreurGitHub(f"réponse non JSON sur {methode} {chemin}") from None

    @staticmethod
    def _champ(donnees: Any, cle: str, type_: type) -> Any:
        v = donnees.get(cle) if isinstance(donnees, dict) else None
        if not isinstance(v, type_) or (type_ is int and isinstance(v, bool)):
            raise ErreurGitHub(f"réponse GitHub inattendue : champ {cle!r}")
        return v

    async def jeton(self, depot: str) -> str:
        _valider_depot(depot)
        inst = await self._appel("GET", f"/repos/{depot}/installation", self._jwt())
        iid = self._champ(inst, "id", int)
        en_cache = self._cache.get(iid)
        if en_cache and self._horloge() < en_cache[1]:
            return en_cache[0]
        rep = await self._appel("POST", f"/app/installations/{iid}/access_tokens", self._jwt())
        jeton = self._champ(rep, "token", str)
        try:
            fin = datetime.strptime(
                self._champ(rep, "expires_at", str), "%Y-%m-%dT%H:%M:%SZ"
            ).replace(tzinfo=UTC)
        except ValueError:
            raise ErreurGitHub("réponse GitHub inattendue : expires_at") from None
        self._cache[iid] = (jeton, fin.timestamp() - _MARGE_S)
        return jeton

    async def _depot(self, methode: str, depot: str, chemin: str, corps: dict | None = None):
        jeton = await self.jeton(depot)
        return await self._appel(methode, f"/repos/{depot}{chemin}", jeton, corps)

    async def branche_defaut(self, depot: str) -> str:
        rep = await self._depot("GET", depot, "")
        return self._champ(rep, "default_branch", str)

    async def branche_protegee(self, depot: str, branche: str) -> bool:
        rep = await self._depot("GET", depot, f"/branches/{quote(branche, safe='')}")
        return self._champ(rep, "protected", bool)

    async def creer_pr(
        self, depot: str, branche: str, base: str, titre: str, corps: str
    ) -> tuple[int, str]:
        rep = await self._depot(
            "POST", depot, "/pulls",
            {"title": titre, "body": corps, "head": branche, "base": base, "draft": True},
        )  # fmt: skip
        return self._champ(rep, "number", int), self._champ(rep, "html_url", str)

    async def etat_pr(self, depot: str, numero: int) -> Literal["ouverte", "fusionnee", "fermee"]:
        rep = await self._depot("GET", depot, f"/pulls/{int(numero)}")
        etat = self._champ(rep, "state", str)
        if etat == "open":
            return "ouverte"
        if etat == "closed":
            return "fusionnee" if rep.get("merged") is True else "fermee"
        raise ErreurGitHub(f"état de PR inattendu : {etat!r}")

    async def commenter(self, depot: str, numero: int, texte: str) -> None:
        await self._depot("POST", depot, f"/issues/{int(numero)}/comments", {"body": texte})

    async def fermer_pr(self, depot: str, numero: int) -> None:
        await self._depot("PATCH", depot, f"/pulls/{int(numero)}", {"state": "closed"})

    async def supprimer_branche(self, depot: str, branche: str) -> None:
        """Une branche déjà absente (404, ou 422 « Reference does not exist ») n'est pas une erreur."""
        try:
            await self._depot("DELETE", depot, f"/git/refs/heads/{quote(branche, safe='/')}")
        except ErreurGitHub as e:
            if e.statut not in (404, 422):
                raise

    async def _pages(self, depot: str, chemin: str) -> list[Any]:
        """Toutes les pages d'une liste : 100 par page, 10 pages au plus."""
        tout: list[Any] = []
        for k in range(1, _PAGES_MAX + 1):
            page = await self._depot("GET", depot, f"{chemin}?per_page={_PAGE}&page={k}")
            if not isinstance(page, list):
                raise ErreurGitHub(f"réponse GitHub inattendue : liste attendue sur {chemin}")
            tout += page
            if len(page) < _PAGE:
                return tout
        raise ErreurGitHub(f"plus de {_PAGE * _PAGES_MAX} éléments sur {chemin} : lecture refusée")

    @staticmethod
    def _sans_vide(items) -> list[CommentaireGitHub]:
        return [c for c in items if c is not None]

    def _commentaire(self, d: Any, type_: Literal["revue", "ligne", "conversation"], date: str):
        if isinstance(d, dict) and "user" in d and d["user"] is None:
            return None  # compte supprimé (« ghost ») : jamais Nicolas, ignoré
        user = self._champ(d, "user", dict)
        try:
            cree_le = datetime.fromisoformat(self._champ(d, date, str))
            if cree_le.tzinfo is None:
                cree_le = cree_le.replace(tzinfo=UTC)
        except ValueError:
            raise ErreurGitHub(f"réponse GitHub inattendue : {date}") from None
        corps = d.get("body")
        revue_id = d.get("pull_request_review_id")
        ligne = d.get("line") if d.get("line") is not None else d.get("original_line")
        return CommentaireGitHub(
            id=self._champ(d, "id", int),
            type=type_,
            auteur=self._champ(user, "login", str),
            auteur_type=self._champ(user, "type", str),
            texte=corps if isinstance(corps, str) else "",
            cree_le=cree_le,
            url=self._champ(d, "html_url", str),
            etat_revue=self._champ(d, "state", str) if type_ == "revue" else None,
            revue_id=revue_id if isinstance(revue_id, int) else None,
            chemin=d.get("path") if type_ == "ligne" and isinstance(d.get("path"), str) else None,
            ligne=ligne if isinstance(ligne, int) and not isinstance(ligne, bool) else None,
        )

    async def revues(self, depot: str, numero: int) -> list[CommentaireGitHub]:
        brutes = await self._pages(depot, f"/pulls/{int(numero)}/reviews")
        # une revue PENDING (non soumise) n'a pas de submitted_at : ignorée
        return self._sans_vide(
            self._commentaire(d, "revue", "submitted_at")
            for d in brutes
            if not (isinstance(d, dict) and d.get("submitted_at") is None)
        )

    async def commentaires_ligne(self, depot: str, numero: int) -> list[CommentaireGitHub]:
        brutes = await self._pages(depot, f"/pulls/{int(numero)}/comments")
        return self._sans_vide(self._commentaire(d, "ligne", "created_at") for d in brutes)

    async def commentaires_conversation(self, depot: str, numero: int) -> list[CommentaireGitHub]:
        brutes = await self._pages(depot, f"/issues/{int(numero)}/comments")
        return self._sans_vide(self._commentaire(d, "conversation", "created_at") for d in brutes)

    async def repondre_ligne(
        self, depot: str, numero: int, commentaire_id: int, texte: str
    ) -> None:
        await self._depot(
            "POST", depot, f"/pulls/{int(numero)}/comments/{int(commentaire_id)}/replies",
            {"body": texte},
        )  # fmt: skip
