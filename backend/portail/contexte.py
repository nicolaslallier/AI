from typing import Literal

from pydantic import BaseModel

from portail.agents import Agent
from portail.db import Document, Message


def construire(
    agent: Agent,
    messages: list[Message],
    document: Document | None,
    consigne: str | None = None,
    annexes: list[str] | None = None,
) -> list[dict]:
    sortie = [{"role": "system", "content": agent.prompt_systeme}]
    sortie += [{"role": "system", "content": a} for a in annexes or []]
    gardes = [m for m in messages if m.role in ("user", "assistant")]
    if document:
        sortie.append(
            {
                "role": "system",
                "content": "Brouillon courant :\n\n" + document.contenu,
            }
        )
        if document.dernier_message_id is not None:
            gardes = [m for m in gardes if m.id > document.dernier_message_id]
    sortie += [{"role": m.role, "content": m.contenu} for m in gardes]
    if consigne:
        sortie.append({"role": "user", "content": consigne})
    return sortie


# Prudent : du français et du code font ~3 caractères par jeton, pas 4. À // 4, l'élagage
# (seuil 0,90) laissait passer des requêtes au-delà de la fenêtre du modèle (tâche 12,
# pipeline 72 : ~29 k estimés pour ~36 k réels, fenêtre 32 768). Même ratio dans
# `missions._jetons` et `agents/agent/src/boucle.rs::estimer`.
CARACTERES_PAR_JETON = 3


def estimer_jetons(messages: list[dict]) -> int:
    # content peut être None (message assistant qui n'a fait qu'appeler des outils)
    return sum(len(m.get("content") or "") // CARACTERES_PAR_JETON + 4 for m in messages)


RESULTAT_RETIRE = (
    "[résultat retiré faute de place : ne relis pas le fichier entier, seulement la plage utile]"
)


def elaguer_resultats_outils(messages: list[dict], contexte_max: int) -> int:
    """Remplace les résultats d'outils, du plus ancien au plus récent, de 0,90 à 0,75."""
    if estimer_jetons(messages) < 0.90 * contexte_max:
        return 0
    n = 0
    for m in messages:
        if estimer_jetons(messages) < 0.75 * contexte_max:
            break
        if m["role"] == "tool" and m["content"] != RESULTAT_RETIRE:
            m["content"] = RESULTAT_RETIRE
            n += 1
    return n


class Jauge(BaseModel):
    utilises: int
    max: int
    ratio: float
    niveau: Literal["ok", "alerte", "plein"]


def _niveau(ratio: float) -> Literal["ok", "alerte", "plein"]:
    return "plein" if ratio >= 0.90 else "alerte" if ratio >= 0.75 else "ok"


def jauge_jetons(utilises: int, maximum: int) -> Jauge:
    ratio = utilises / maximum
    return Jauge(utilises=utilises, max=maximum, ratio=ratio, niveau=_niveau(ratio))


def jauge(agent: Agent, messages_llm: list[dict]) -> Jauge:
    return jauge_jetons(estimer_jetons(messages_llm), agent.contexte_max)
