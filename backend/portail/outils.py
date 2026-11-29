"""Outils confinés à l'arbre d'une étape ou à l'espace d'une tâche, et aperçu du dépôt."""

import asyncio
import contextlib
import fnmatch
import hashlib
import inspect
import json
import os
import stat
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Literal

from portail.contexte import CARACTERES_PAR_JETON, estimer_jetons
from portail.depots import ErreurDepot, git
from portail.execution import ConfigExecution, correspond

_SECRETS = [".env", ".env.*", "*.pem", "*.key", "*.p12", "*.pfx", "id_rsa*", "id_ed25519*"]
_MAX_ENTREES = 300
_MAX_LIGNES = 2000
_MAX_OCTETS = 100_000
_MAX_RESULTATS = 100
_MAX_LIGNE_RESULTAT = 500
_DELAI_GREP = 30
_MAX_SORTIE_GREP = 1_000_000
_MARGE_COMPTE = 900  # lignes lues au-delà de 100 pour estimer le total
_LECTURE_MAX = 2_000_000  # ponytail: au-delà, lire/apercu ne voient que ce début de fichier
_ECRITURE_MAX = 200_000
# dossiers d'artefacts, ignorés par l'empreinte (et par l'espace, tâche 4)
EXCLUSIONS = [
    ".venv/",
    "node_modules/",
    "__pycache__/",
    ".pytest_cache/",
    "target/",
    "dist/",
    ".ruff_cache/",
]


def _secret(nom: str) -> bool:
    nom = nom.casefold()
    return any(fnmatch.fnmatchcase(nom, p) for p in _SECRETS)


def _secret_chemin(parties: tuple[str, ...]) -> bool:
    return any(_secret(p) for p in parties)


def _est_git(parties: tuple[str, ...]) -> bool:
    return any(p.casefold() == ".git" for p in parties)


class _Interdit(Exception):
    pass


def _debut_fichier(fichier: Path, n: int) -> tuple[bytes, bool]:
    """Au plus n premiers octets, et True si le fichier est plus long."""
    with fichier.open("rb") as f:
        octets = f.read(n + 1)
    return octets[:n], len(octets) > n


def _fonction(nom: str, description: str, proprietes: dict, requis: list[str]) -> dict:
    return {
        "type": "function",
        "function": {
            "name": nom,
            "description": description,
            "parameters": {"type": "object", "properties": proprietes, "required": requis},
        },
    }


SCHEMAS_OUTILS: dict[str, dict] = {
    "lister": _fonction(
        "lister",
        "Liste les fichiers et dossiers du dépôt sur deux niveaux (300 entrées au plus).",
        {
            "chemin": {
                "type": "string",
                "description": "Dossier relatif à la racine, « . » par défaut.",
            }
        },
        [],
    ),
    "lire": _fonction(
        "lire",
        "Lit un fichier texte du dépôt (2000 lignes au plus). Utiliser debut et fin (numéros de "
        "ligne, à partir de 1) pour lire une plage.",
        {
            "chemin": {"type": "string", "description": "Fichier relatif à la racine."},
            "debut": {"type": "integer", "description": "Première ligne à lire."},
            "fin": {"type": "integer", "description": "Dernière ligne à lire."},
        },
        ["chemin"],
    ),
    "chercher": _fonction(
        "chercher",
        "Cherche une expression régulière étendue dans les fichiers texte du dépôt "
        "(100 résultats au plus, au format fichier:ligne:texte).",
        {
            "motif": {"type": "string", "description": "Expression régulière (POSIX étendue)."},
            "chemin": {"type": "string", "description": "Dossier ou fichier où chercher."},
        },
        ["motif"],
    ),
}


SCHEMAS_ECRITURE: dict[str, dict] = {
    "ecrire": _fonction(
        "ecrire",
        "Écrit un fichier texte de l'espace (le crée ou le remplace entièrement, "
        f"{_ECRITURE_MAX} caractères au plus). Les dossiers parents sont créés.",
        {
            "chemin": {"type": "string", "description": "Fichier relatif à la racine."},
            "contenu": {"type": "string", "description": "Contenu complet du fichier."},
        },
        ["chemin", "contenu"],
    ),
    "supprimer": _fonction(
        "supprimer",
        "Supprime un fichier de l'espace (pas un dossier).",
        {"chemin": {"type": "string", "description": "Fichier relatif à la racine."}},
        ["chemin"],
    ),
}


class OutilsDepot:
    def __init__(self, racine: Path, max_octets: int | None = None):
        self.racine = Path(racine).resolve()
        # max_octets explicite = agent en lecture seule au contexte compté : plafond et anti-relecture
        self.max_octets = max_octets or _MAX_OCTETS
        self._demandes: dict[tuple[str, str], int] | None = {} if max_octets else None

    def schemas(self) -> list[dict]:
        return list(SCHEMAS_OUTILS.values())

    def _resoudre(self, chemin: str) -> Path:
        if not isinstance(chemin, str):
            raise _Interdit
        brut = Path(chemin)
        if brut.is_absolute() or _est_git(brut.parts):
            raise _Interdit
        try:
            resolu = (self.racine / brut).resolve()
        except (ValueError, OSError, RuntimeError):  # 3.12 : RuntimeError sur une boucle de liens
            raise _Interdit from None
        try:
            rel = resolu.relative_to(self.racine)
        except ValueError:
            raise _Interdit from None
        if _est_git(rel.parts):
            raise _Interdit
        return resolu

    def lister(self, chemin: str = ".") -> str:
        try:
            base = self._resoudre(chemin)
        except _Interdit:
            return "erreur : chemin interdit"
        if _secret_chemin(base.relative_to(self.racine).parts):
            return "erreur : fichier secret refusé"
        if not base.is_dir():
            return "erreur : dossier introuvable"
        entrees: list[str] = []

        def parcourir(dossier: Path, profondeur: int) -> bool:
            for e in sorted(os.scandir(dossier), key=lambda e: e.name):
                if e.name.casefold() == ".git" or _secret(e.name):
                    continue
                if len(entrees) >= _MAX_ENTREES:
                    return False
                est_dossier = e.is_dir(follow_symlinks=False)
                rel = Path(e.path).relative_to(self.racine).as_posix()
                entrees.append(rel + "/" if est_dossier else rel)
                if est_dossier and profondeur < 2 and not parcourir(Path(e.path), profondeur + 1):
                    return False
            return True

        complet = parcourir(base, 1)
        texte = "\n".join(entrees) or "(vide)"
        if not complet:
            texte += f"\n[… liste tronquée à {_MAX_ENTREES} entrées]"
        return texte

    def lire(self, chemin: str, debut: int | None = None, fin: int | None = None) -> str:
        try:
            fichier = self._resoudre(chemin)
        except _Interdit:
            return "erreur : chemin interdit"
        if _secret_chemin(fichier.relative_to(self.racine).parts):
            return "erreur : fichier secret refusé"
        if not fichier.is_file():
            return "erreur : fichier introuvable"
        for v in (debut, fin):
            if v is not None and (isinstance(v, bool) or not isinstance(v, int)):
                return "erreur : debut et fin doivent être des entiers"
        octets, partiel = _debut_fichier(fichier, _LECTURE_MAX)
        if b"\0" in octets[:8192]:
            return "erreur : fichier binaire"
        lignes = octets.decode(errors="replace").split("\n")
        if lignes[-1] == "" and not partiel:
            lignes.pop()
        total = len(lignes)
        a = max(debut or 1, 1) - 1
        b = fin if fin is not None else total
        choisies = lignes[a:b]
        tronque = len(choisies) > _MAX_LIGNES or partiel
        corps = "\n".join(choisies[:_MAX_LIGNES])
        pire = f"[… tronqué : lignes {total}–{total} sur au moins {total} ; suite : lire({chemin!r}, debut={total + 1})]"
        reserve = len(pire.encode()) + 1
        if len(corps.encode()) + (reserve if tronque else 0) > self.max_octets:
            tronque = True
            corps = corps.encode()[: max(self.max_octets - reserve, 0)].decode(errors="ignore")
            if "\n" in corps:  # pas de ligne coupée : la suite reprend sans trou
                corps = corps[: corps.rfind("\n")]
        if not tronque:
            return corps
        der = a + corps.count("\n") + 1
        au_moins = "au moins " if partiel else ""
        return (
            f"{corps}\n[… tronqué : lignes {a + 1}–{der} sur {au_moins}{total} ;"
            f" suite : lire({chemin!r}, debut={der + 1})]"
        )

    async def chercher(self, motif: str, chemin: str | None = None) -> str:
        if not isinstance(motif, str):
            return "erreur : motif invalide : du texte est attendu"
        try:
            cible = self._resoudre(chemin or ".")
        except _Interdit:
            return "erreur : chemin interdit"
        rel = cible.relative_to(self.racine).as_posix()
        spec = "." if rel == "." else f":(literal){rel}"
        exclusions = [
            f":(exclude,glob,icase)**/{p}{suffixe}" for p in _SECRETS for suffixe in ("", "/**")
        ]
        env = {
            **os.environ,
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": "/dev/null",
        }
        proc = await asyncio.create_subprocess_exec(
            "git", "grep", "-n", "-I", "-E", "--no-color", "-e", motif, "--", spec, *exclusions,
            cwd=self.racine,
            env=env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            limit=_MAX_SORTIE_GREP,
        )  # fmt: skip

        tache_err = asyncio.ensure_future(proc.stderr.read())

        async def lire_sortie() -> tuple[list[bytes], bool, bytes]:
            lignes: list[bytes] = []
            octets = 0
            while True:
                try:
                    ligne = await proc.stdout.readline()
                except ValueError:  # ligne de plus de 1 Mo
                    return lignes, True, b""
                if not ligne:
                    break
                lignes.append(ligne)
                octets += len(ligne)
                if len(lignes) > _MAX_RESULTATS + _MARGE_COMPTE or octets > _MAX_SORTIE_GREP:
                    return lignes, True, b""
            await proc.wait()
            return lignes, False, await tache_err

        try:
            brutes, coupe, err = await asyncio.wait_for(lire_sortie(), _DELAI_GREP)
        except TimeoutError:
            return f"erreur : recherche trop longue (délai de {_DELAI_GREP} s dépassé)"
        finally:
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
            await proc.wait()
            tache_err.cancel()
        if not coupe and proc.returncode == 1:
            return "aucun résultat"
        if not coupe and proc.returncode != 0:
            msg = err.decode(errors="replace").strip()[:300]
            if proc.returncode == 128 and ("command line" in msg or "-e option" in msg):
                return "erreur : motif invalide : " + msg
            return "erreur : git grep : " + msg
        lignes = [b.decode(errors="replace").rstrip("\n") for b in brutes]
        gardees = [ligne[:_MAX_LIGNE_RESULTAT] for ligne in lignes[:_MAX_RESULTATS]]
        if coupe:
            gardees.append(
                f"[… plus de {len(lignes)} résultats]" if lignes else "[… résultats tronqués]"
            )
        elif len(lignes) > _MAX_RESULTATS:
            gardees.append(f"[… {len(lignes)} résultats au total]")
        return "\n".join(gardees)

    async def executer(self, nom: str, arguments: str) -> tuple[str, bool]:
        try:
            args = json.loads(arguments or "{}")
        except (ValueError, RecursionError):
            return "erreur : arguments JSON invalides", True
        noms = {s["function"]["name"] for s in self.schemas()}
        if nom not in noms or not isinstance(args, dict):
            return f"erreur : outil inconnu ou arguments invalides : {nom}", True
        fn = getattr(self, nom)
        try:
            inspect.signature(fn).bind(**args)
        except TypeError:
            return f"erreur : arguments manquants ou inattendus pour {nom}", True
        if self._demandes is not None:
            cle = (nom, json.dumps(args, sort_keys=True))
            self._demandes[cle] = self._demandes.get(cle, 0) + 1
            if self._demandes[cle] > 2:
                return (
                    "déjà lu deux fois dans cette mission : ne relis pas ;"
                    " lis une autre plage ou rédige maintenant"
                ), False
        try:
            resultat = fn(**args)
            if inspect.isawaitable(resultat):
                resultat = await resultat
            if self._demandes is not None and nom in ("chercher", "lister"):
                marque = "\n[… tronqué : précise le motif ou le chemin]"
                if len(resultat.encode()) > self.max_octets:
                    garde = self.max_octets - len(marque.encode())
                    resultat = resultat.encode()[: max(garde, 0)].decode(errors="ignore") + marque
            return resultat, False
        except OSError as e:  # sans le message complet : il contient des chemins de l'hôte
            return f"erreur : {e.strerror or type(e).__name__}", False
        except ValueError as e:
            return f"erreur : {e}", False


class OutilsEspace(OutilsDepot):
    """Outils d'un agent de dev : lecture, plus écriture et commandes nommées selon le rôle."""

    def __init__(
        self,
        racine: Path,
        role: Literal["tests", "code", "revue", "doc"],
        cfg: ConfigExecution,
        lancer: Callable[[str], Awaitable[str]],
    ):
        super().__init__(racine)
        self.role = role
        self.cfg = cfg
        self._lancer = lancer
        self._commandes = {
            "revue": [n for n in ("securite",) if n in cfg.commandes],
            "doc": [],
        }.get(role, [n for n in cfg.commandes if n != "installer"])

    def schemas(self) -> list[dict]:
        schemas = super().schemas()
        if self.role in ("tests", "code", "doc"):
            schemas += SCHEMAS_ECRITURE.values()
        if self._commandes:
            schemas.append(
                _fonction(
                    "lancer",
                    "Lance une commande nommée de la configuration du projet dans un conteneur "
                    "jetable et rend son code de sortie puis sa sortie.",
                    {
                        "nom": {
                            "type": "string",
                            "enum": self._commandes,
                            "description": "Commande.",
                        }
                    },
                    ["nom"],
                )
            )
        return schemas

    async def _cible(self, chemin: str, lien: bool = False) -> tuple[Path, str] | str:
        """Chemin résolu et relatif, ou le message d'erreur si l'écriture est refusée.

        Avec `lien`, un lien symbolique en dernière composante est gardé tel quel (pas suivi).
        """
        try:
            cible = None
            if lien and isinstance(chemin, str):
                brut = Path(chemin)
                parent = self._resoudre(str(brut.parent))
                if brut.name not in ("", ".", "..") and (parent / brut.name).is_symlink():
                    cible = parent / brut.name
            cible = cible or self._resoudre(chemin)
        except _Interdit:
            return "erreur : chemin interdit"
        rel = cible.relative_to(self.racine)
        if _est_git(rel.parts):
            return "erreur : chemin interdit"
        if _secret_chemin(rel.parts) or _secret_chemin(Path(chemin).parts):
            return "erreur : fichier secret refusé"
        # dossiers d'artefacts : jamais commités ni relus, mais chargés par les commandes
        artefacts = {e.rstrip("/").casefold() for e in EXCLUSIONS}
        for partie in (*rel.parts, *Path(chemin).parts):
            if partie.casefold() in artefacts:
                return f"erreur : écriture interdite dans {partie}"
        # ignoré par git (venv/, build/…) : chargé par les commandes, jamais vu au diff
        try:  # « ./ » devant : aucune magie de pathspec (« :(top)… ») n'est reconnue
            ignore = await git(
                "check-ignore", "--", f"./{rel.as_posix()}",
                cwd=self.racine, codes=(0, 1), litteral=False,
            )  # fmt: skip
        except ErreurDepot:  # échoue fermé ; le message de git contient des chemins de l'hôte
            return "erreur : chemin refusé (vérification git impossible)"
        if ignore:
            return "erreur : écriture interdite dans un chemin ignoré par git"
        # la règle de rôle porte sur le chemin résolu : un lien ne la contourne pas
        protege = correspond(rel.as_posix(), self.cfg.protege)
        if self.role == "doc":
            permis = correspond(rel.as_posix(), self.cfg.chemins_doc) and not protege
        else:
            permis = protege if self.role == "tests" else self.role == "code" and not protege
        if not permis:
            return f"erreur : écriture interdite pour le rôle {self.role}"
        return cible, rel.as_posix()

    async def ecrire(self, chemin: str, contenu: str) -> str:
        if not isinstance(contenu, str):
            return "erreur : contenu invalide : du texte est attendu"
        if len(contenu) > _ECRITURE_MAX:
            return f"erreur : contenu trop long ({_ECRITURE_MAX} caractères au plus)"
        cible = await self._cible(chemin)
        if isinstance(cible, str):
            return cible
        fichier, rel = cible
        if fichier.is_dir():
            return "erreur : c'est un dossier"
        if fichier.exists() and fichier.stat().st_nlink > 1:  # écrire modifierait l'autre nom
            return "erreur : fichier à plusieurs liens physiques refusé"
        fichier.parent.mkdir(parents=True, exist_ok=True)
        fichier.write_text(contenu, encoding="utf-8")
        return f"écrit : {rel}"

    async def supprimer(self, chemin: str) -> str:
        cible = await self._cible(chemin, lien=True)
        if isinstance(cible, str):
            return cible
        fichier, rel = cible
        if not fichier.is_symlink() and not fichier.is_file():
            return "erreur : fichier introuvable"
        fichier.unlink()
        return f"supprimé : {rel}"

    async def lancer(self, nom: str) -> str:
        if nom not in self._commandes:
            return f"erreur : commande inconnue : {nom}"
        return await self._lancer(nom)


def empreinte(racine: Path, motifs: list[str]) -> dict[str, str]:
    """SHA-256 des fichiers réguliers qui correspondent aux motifs, sans suivre aucun lien."""
    racine = Path(racine)
    sortie: dict[str, str] = {}
    for dossier, dossiers, fichiers in os.walk(racine, followlinks=False):
        dossiers[:] = sorted(
            d for d in dossiers if d.casefold() != ".git" and d + "/" not in EXCLUSIONS
        )
        for nom in sorted(fichiers):
            chemin = Path(dossier) / nom
            rel = chemin.relative_to(racine).as_posix()
            if not correspond(rel, motifs) or not stat.S_ISREG(chemin.lstat().st_mode):
                continue
            with chemin.open("rb") as f:
                sortie[rel] = hashlib.file_digest(f, "sha256").hexdigest()
    return sortie


def apercu(racine: Path, budget_jetons: int) -> str:
    racine = Path(racine)
    blocs = [("## Arborescence", OutilsDepot(racine).lister("."))]
    noms = sorted(p.name for p in racine.glob("README*"))
    noms += ["CLAUDE.md", "AGENTS.md", "pyproject.toml", "package.json", "Cargo.toml"]
    for nom in noms:
        f = racine / nom
        if f.is_file() and not f.is_symlink():
            octets, _ = _debut_fichier(f, budget_jetons * CARACTERES_PAR_JETON)
            blocs.append((f"### {nom}", octets.decode(errors="replace")))
    texte = ""
    marqueur = "\n[… tronqué]"
    for titre, contenu in blocs:
        sep = "\n\n" if texte else ""
        bloc = f"{titre}\n{contenu}"
        if estimer_jetons([{"content": texte + sep + bloc}]) <= budget_jetons:
            texte += sep + bloc
            continue
        # len // n + 4 <= budget  <=>  len <= (budget - 4) * n + n - 1
        n = CARACTERES_PAR_JETON
        place = (budget_jetons - 4) * n + n - 1 - len(texte + sep) - len(marqueur)
        if place > len(titre) + 1:
            texte += sep + bloc[:place] + marqueur
        break
    return texte
