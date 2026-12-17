"""Client Python de l'API gratuite de Jour Tempo (https://jourtempo.fr/api/).

Couleur Tempo d'aujourd'hui et de demain (données RTE), jours EJP (calendrier EDF) et jours de pointe PP (RTE),
sans clé ni compte. Les réponses sont gardées en mémoire 15 minutes : inutile d'interroger plus souvent. Si la source
est en panne ou la donnée périmée, les fonctions rendent « inconnu » ou None, sans lever d'exception.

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

__version__ = "0.3.0"
__all__ = ["tempo", "ejp", "pp", "couleur_aujourdhui", "couleur_demain", "jours_restants", "ejp_aujourdhui",
           "ejp_demain", "pp_demain", "attribution", "BASE_URL", "JourTempoErreur"]

BASE_URL = "https://jourtempo.fr/api/v1/"
_UA = f"jourtempo-python/{__version__} (+https://jourtempo.fr/api/)"
_cache: dict[str, dict] = {}  # fichier -> {"donnees", "relire", "echec"}
_verrou = _threading.Lock()
_MEMOIRE = _dt.timedelta(minutes=15)  # la couleur de demain tombe en cours de matinée, un jour EJP peut changer le soir
_PAUSE = _dt.timedelta(minutes=1)  # jamais plus d'une lecture par minute et par fichier, même en panne
_COULEURS = ("bleu", "blanc", "rouge")


class JourTempoErreur(OSError):
    """Source injoignable ou réponse illisible, sans réponse précédente en mémoire."""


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
        bloc = donnees.get(nom)
        if isinstance(bloc, dict) and bloc.get("date") == jour.isoformat():
            return bloc
    return {}


def _lire(fichier: str, rafraichir: bool = False, delai: float = 15.0) -> dict:
    """Lit ``fichier`` (tempo.json, ejp.json, pp.json) : en mémoire 15 minutes, jamais au-delà de ``perime_apres``.

    En panne, rend la dernière réponse reçue (les fonctions de ce module vérifient sa validité), et ne retente pas
    avant une minute. Sans réponse précédente : ``JourTempoErreur``.
    """
    maintenant = _maintenant()
    with _verrou:
        entree = _cache.get(fichier)
        if entree and not rafraichir:
            if entree["donnees"] is not None and maintenant < entree["relire"]:
                return entree["donnees"]
            if entree["echec"] is not None and _dt.timedelta(0) <= maintenant - entree["echec"] < _PAUSE:
                if entree["donnees"] is not None:
                    return entree["donnees"]
                raise JourTempoErreur(f"Jour Tempo : {fichier} injoignable, nouvel essai dans une minute")
    req = _urlreq.Request(BASE_URL + fichier, headers={"User-Agent": _UA, "Accept": "application/json"})
    try:
        with _urlreq.urlopen(req, timeout=delai) as reponse:
            donnees = _json.loads(reponse.read().decode("utf-8"))
        if not isinstance(donnees, dict):
            raise ValueError("réponse inattendue")
    except (OSError, ValueError) as erreur:  # réseau, HTTP 403/500, délai dépassé, JSON illisible
        with _verrou:
            entree = _cache.setdefault(fichier, {"donnees": None, "relire": maintenant, "echec": None})
            entree["echec"] = _maintenant()
            if entree["donnees"] is not None:
                return entree["donnees"]
        raise JourTempoErreur(f"Jour Tempo : {fichier} illisible ({erreur})") from erreur
    reste = _maintenant()
    relire = reste + _MEMOIRE
    limite = _limite(donnees)
    if limite is not None:
        relire = min(relire, limite)
    with _verrou:
        _cache[fichier] = {"donnees": donnees, "relire": max(relire, reste + _PAUSE), "echec": None}
    return donnees


def _limite(donnees: dict) -> _dt.datetime | None:
    """Heure ``perime_apres`` (avec son fuseau) : au-delà, la donnée n'est plus vraie. None si absente ou illisible."""
    try:
        limite = _dt.datetime.fromisoformat(donnees["perime_apres"])
    except (KeyError, TypeError, ValueError):
        return None
    return limite if limite.tzinfo is not None else None


def _valable(donnees: dict) -> bool:
    """Vrai seulement si ``perime_apres`` est lisible et pas encore passée."""
    limite = _limite(donnees)
    return limite is not None and _maintenant() < limite


def _valide(fichier: str) -> dict | None:
    """Réponse encore valable de ``fichier``, ou None (source en panne, réponse périmée ou sans date de validité)."""
    try:
        donnees = _lire(fichier)
    except JourTempoErreur:
        return None
    return donnees if _valable(donnees) else None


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
    donnees = _valide("tempo.json")
    if donnees is None:
        return "inconnu"
    jour = _jour_facture(6) + _dt.timedelta(days=decalage)
    code = (donnees.get("calendrier") or {}).get(jour.isoformat())
    if code not in _COULEURS:
        code = _bloc(donnees, jour).get("code")
    return code if code in _COULEURS else "inconnu"


def couleur_aujourdhui() -> str:
    """Couleur Tempo facturée en ce moment (de 6 h à 6 h) : 'bleu', 'blanc', 'rouge', ou 'inconnu' si la source est en
    panne ou la donnée périmée."""
    return _couleur(0)


def couleur_demain() -> str:
    """Couleur du jour Tempo suivant : 'bleu', 'blanc', 'rouge', ou 'inconnu' avant l'annonce de RTE (ou en panne)."""
    return _couleur(1)


def jours_restants(couleur: str = "rouge") -> int | None:
    """Jours restants de ``couleur`` ('bleu', 'blanc' ou 'rouge') dans la saison Tempo en cours, None si inconnu."""
    donnees = _valide("tempo.json")
    try:
        restants = donnees["saison"]["compteurs"][couleur]["restants"]
    except (KeyError, TypeError):
        return None
    return restants if isinstance(restants, int) and not isinstance(restants, bool) and restants >= 0 else None


def _ejp_jour(decalage: int) -> bool | None:
    donnees = _valide("ejp.json")
    if donnees is None:
        return None
    jour = _jour_facture(1) + _dt.timedelta(days=decalage)
    etat = ((donnees.get("jours") or {}).get(jour.isoformat()) or {}).get("ejp")
    if isinstance(etat, bool):
        return etat
    return {"ejp": True, "normal": False}.get(_bloc(donnees, jour).get("code"))


def ejp_aujourdhui() -> bool | None:
    """True si aujourd'hui (jusqu'à 1 h du matin) est un jour EJP, False sinon, None hors saison, non publié ou en panne.

    C'est le jour EJP, pas la pointe : la pointe d'un jour EJP va de 7 h à 1 h le lendemain."""
    return _ejp_jour(0)


def ejp_demain() -> bool | None:
    """True si demain est un jour EJP, False sinon, None hors saison, pas encore publié par EDF ou en panne."""
    return _ejp_jour(1)


def pp_demain() -> bool | None:
    """True si demain (date du calendrier, à Paris) est un jour de pointe PP, False sinon, None si pas encore publié,
    hors période ou en panne."""
    donnees = _valide("pp.json")
    if donnees is None:
        return None
    jour = _jour_facture(0) + _dt.timedelta(days=1)
    code = (donnees.get("calendrier") or {}).get(jour.isoformat()) or _bloc(donnees, jour).get("code")
    return {"pp": True, "non-pp": False, "non-eligible": False}.get(code)


def attribution(fichier: str = "tempo.json") -> str:
    """Mention de source à afficher avec les données (condition de réutilisation)."""
    return _lire(fichier)["attribution"]
