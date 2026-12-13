"""Client Python de l'API gratuite de Jour Tempo (https://jourtempo.fr/api/).

Couleur Tempo d'aujourd'hui et de demain (données RTE), jours EJP (calendrier EDF) et jours de pointe PP (RTE),
sans clé ni compte. Les réponses sont gardées en mémoire 15 minutes : inutile d'interroger plus souvent.

« Aujourd'hui » et « demain » suivent le jour de la facture, à l'heure de Paris : Tempo va de 6 h à 6 h, la pointe d'un
jour EJP de 7 h à 1 h. À 3 h du matin, ``couleur_aujourdhui()`` donne donc encore la couleur de la veille.

Exemple ::

    import jourtempo
    jourtempo.couleur_demain()        # 'bleu', 'blanc', 'rouge' ou 'inconnu' avant l'annonce de RTE
    jourtempo.jours_restants("rouge")  # jours rouges restants dans la saison
    jourtempo.ejp_demain()            # True, False ou None (pas encore publié)

Condition d'utilisation des données : citer la source (champ ``attribution`` de chaque réponse).
"""
from __future__ import annotations

import datetime as _dt
import json as _json
import threading as _threading
import urllib.request as _urlreq

__version__ = "0.2.0"
__all__ = ["tempo", "ejp", "pp", "couleur_aujourdhui", "couleur_demain", "jours_restants", "ejp_aujourdhui",
           "ejp_demain", "pp_demain", "attribution", "BASE_URL"]

BASE_URL = "https://jourtempo.fr/api/v1/"
_UA = f"jourtempo-python/{__version__} (+https://jourtempo.fr/api/)"
_cache: dict[str, tuple[dict, _dt.datetime | None]] = {}
_verrou = _threading.Lock()
_MEMOIRE = _dt.timedelta(minutes=15)  # la couleur de demain tombe en cours de matinée, un jour EJP peut changer le soir


def _maintenant() -> _dt.datetime:
    return _dt.datetime.now(_dt.timezone.utc)


def _dernier_dimanche(annee: int, mois: int) -> _dt.datetime:
    """Changement d'heure européen : dernier dimanche du mois (de 31 jours), 1 h UTC."""
    d = _dt.datetime(annee, mois, 31, 1, tzinfo=_dt.timezone.utc)
    return d - _dt.timedelta(days=(d.weekday() + 1) % 7)


def _jour_facture(debut: int) -> _dt.date:
    """Jour en cours sur la facture quand il commence à ``debut`` heures, à l'heure de Paris (sans base de fuseaux)."""
    t = _maintenant()
    ete = _dernier_dimanche(t.year, 3) <= t < _dernier_dimanche(t.year, 10)
    horloge = t + _dt.timedelta(hours=2 if ete else 1)
    return (horloge - _dt.timedelta(hours=debut)).date()


def _bloc(donnees: dict, jour: _dt.date) -> dict:
    """Bloc ``aujourdhui`` ou ``demain`` de l'API qui porte cette date, sinon {}."""
    for nom in ("aujourdhui", "demain"):
        bloc = donnees.get(nom) or {}
        if bloc.get("date") == jour.isoformat():
            return bloc
    return {}


def _lire(fichier: str, rafraichir: bool = False, delai: float = 15.0) -> dict:
    """Lit ``fichier`` (tempo.json, ejp.json, pp.json), en mémoire 15 minutes, jamais au-delà de ``perime_apres``."""
    with _verrou:
        if not rafraichir and fichier in _cache:
            donnees, perime = _cache[fichier]
            if perime is None or _maintenant() < perime:
                return donnees
    req = _urlreq.Request(BASE_URL + fichier, headers={"User-Agent": _UA, "Accept": "application/json"})
    with _urlreq.urlopen(req, timeout=delai) as reponse:
        donnees = _json.loads(reponse.read().decode("utf-8"))
    perime = _maintenant() + _MEMOIRE
    limite = _limite(donnees)
    if limite is not None:
        perime = min(perime, limite)
    with _verrou:
        _cache[fichier] = (donnees, perime)
    return donnees


def _limite(donnees: dict) -> _dt.datetime | None:
    """Heure ``perime_apres`` : au-delà, la donnée n'est plus vraie."""
    try:
        return _dt.datetime.fromisoformat(donnees["perime_apres"])
    except (KeyError, TypeError, ValueError):
        return None


def _valable(donnees: dict) -> bool:
    limite = _limite(donnees)
    return limite is None or _maintenant() < limite


def tempo(rafraichir: bool = False) -> dict:
    """Réponse complète de ``tempo.json`` (aujourd'hui, demain, saison, calendrier)."""
    return _lire("tempo.json", rafraichir)


def ejp(rafraichir: bool = False) -> dict:
    """Réponse complète de ``ejp.json`` (aujourd'hui, demain, saison, jours EJP)."""
    return _lire("ejp.json", rafraichir)


def pp(rafraichir: bool = False) -> dict:
    """Réponse complète de ``pp.json`` (jours de pointe PP du mécanisme de capacité, RTE)."""
    return _lire("pp.json", rafraichir)


def _couleur(decalage: int) -> str:
    donnees = tempo()
    if not _valable(donnees):
        return "inconnu"
    jour = _jour_facture(6) + _dt.timedelta(days=decalage)
    code = _bloc(donnees, jour).get("code") or (donnees.get("calendrier") or {}).get(jour.isoformat())
    return code if code in ("bleu", "blanc", "rouge") else "inconnu"


def couleur_aujourdhui() -> str:
    """Couleur Tempo facturée en ce moment (de 6 h à 6 h) : 'bleu', 'blanc', 'rouge', ou 'inconnu' si la source est en panne."""
    return _couleur(0)


def couleur_demain() -> str:
    """Couleur du jour Tempo suivant : 'bleu', 'blanc', 'rouge', ou 'inconnu' avant l'annonce de RTE."""
    return _couleur(1)


def jours_restants(couleur: str = "rouge") -> int:
    """Jours restants de ``couleur`` ('bleu', 'blanc' ou 'rouge') dans la saison Tempo en cours."""
    return int(tempo()["saison"]["compteurs"][couleur]["restants"])


def _ejp_jour(decalage: int) -> bool | None:
    donnees = ejp()
    if not _valable(donnees):
        return None
    jour = _jour_facture(1) + _dt.timedelta(days=decalage)
    code = _bloc(donnees, jour).get("code")
    if code is not None:
        return {"ejp": True, "normal": False}.get(code)
    etat = ((donnees.get("jours") or {}).get(jour.isoformat()) or {}).get("ejp")
    return etat if isinstance(etat, bool) else None


def ejp_aujourdhui() -> bool | None:
    """True si aujourd'hui (jusqu'à 1 h du matin) est un jour EJP, False sinon, None hors saison ou si non publié."""
    return _ejp_jour(0)


def ejp_demain() -> bool | None:
    """True si demain est un jour EJP, False sinon, None hors saison ou pas encore publié par EDF."""
    return _ejp_jour(1)


def pp_demain() -> bool | None:
    """True si demain est un jour de pointe PP, False sinon, None si pas encore publié ou hors période."""
    code = pp()["demain"].get("code")
    return {"pp": True, "non-pp": False, "non-eligible": False}.get(code)


def attribution(fichier: str = "tempo.json") -> str:
    """Mention de source à afficher avec les données (condition de réutilisation)."""
    return _lire(fichier)["attribution"]
