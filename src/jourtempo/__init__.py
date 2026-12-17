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
import http.client as _http
import json as _json
import re as _re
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
_ATTRIBUTION = "Données : RTE et EDF, via Jour Tempo (https://jourtempo.fr/api/)"
# Date complète avec fuseau, comme l'écrit l'API : 2026-12-18T12:00:00+01:00
# (heures 00 à 23, minutes et secondes 00 à 59, au plus trois décimales : même règle que le paquet JavaScript)
_DATE_HEURE = _re.compile(r"\d{4}-\d{2}-\d{2}T(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d(?:\.\d{1,3})?(?:Z|[+-](\d{2}):(\d{2}))")


class JourTempoErreur(OSError):
    """Source injoignable ou réponse illisible, sans réponse précédente en mémoire."""


def _maintenant() -> _dt.datetime:
    return _dt.datetime.now(_dt.timezone.utc)


def _dernier_dimanche(annee: int, mois: int) -> _dt.datetime:
    """Changement d'heure européen : dernier dimanche du mois (de 31 jours), 1 h UTC."""
    d = _dt.datetime(annee, mois, 31, 1, tzinfo=_dt.timezone.utc)
    return d - _dt.timedelta(days=(d.weekday() + 1) % 7)


def _jour_facture(debut: int, t: _dt.datetime | None = None) -> _dt.date:
    """Jour en cours sur la facture quand il commence à ``debut`` heures, à l'heure de Paris (sans base de fuseaux)."""
    t = (t or _maintenant()).astimezone(_dt.timezone.utc)
    ete = _dernier_dimanche(t.year, 3) <= t < _dernier_dimanche(t.year, 10)
    horloge = t + _dt.timedelta(hours=2 if ete else 1)
    return (horloge - _dt.timedelta(hours=debut)).date()


def _dict(valeur) -> dict:
    """La valeur si c'est un dictionnaire, sinon {} (une réponse mal formée ne doit rien faire planter)."""
    return valeur if isinstance(valeur, dict) else {}


def _bloc(donnees: dict, jour: _dt.date) -> dict:
    """Bloc ``aujourdhui`` ou ``demain`` de l'API qui porte cette date, sinon {}."""
    for nom in ("aujourdhui", "demain"):
        bloc = _dict(donnees.get(nom))
        if bloc.get("date") == jour.isoformat():
            return bloc
    return {}


def _lire(fichier: str, rafraichir: bool = False, delai: float = 15.0) -> dict:
    """Lit ``fichier`` (tempo.json, ejp.json, pp.json) : en mémoire 15 minutes, jamais au-delà de ``perime_apres``.

    En panne, rend la dernière réponse reçue (les fonctions de ce module vérifient sa validité), et ne retente pas
    avant une minute (sauf ``rafraichir``). Sans réponse précédente : ``JourTempoErreur``.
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
            donnees = _json.loads(reponse.read().decode("utf-8-sig"), parse_constant=_refuser)
        if not isinstance(donnees, dict):
            raise ValueError("réponse inattendue")
    except (OSError, ValueError, RecursionError, _http.HTTPException) as erreur:  # réseau, HTTP, délai, tronqué, JSON
        with _verrou:
            entree = _cache.setdefault(fichier, {"donnees": None, "relire": maintenant, "echec": None})
            entree["echec"] = _maintenant()
            if entree["donnees"] is not None:
                return entree["donnees"]
        raise JourTempoErreur(f"Jour Tempo : {fichier} illisible ({erreur})") from erreur
    recu = _maintenant()
    limite = _limite(donnees)
    with _verrou:
        ancienne = (_cache.get(fichier) or {}).get("donnees")
        if limite is not None and recu < limite:
            # Réponse valable : relue au bout de 15 minutes, ou dès son échéance si elle tombe avant.
            _cache[fichier] = {"donnees": donnees, "relire": min(recu + _MEMOIRE, limite), "echec": None}
            return donnees
        # Réponse déjà périmée ou sans date de validité : nouvel essai dans une minute, et l'ancienne réponse
        # reste en mémoire si elle est encore valable.
        if ancienne is not None and _limite(ancienne) is not None and recu < _limite(ancienne):
            _cache[fichier]["relire"] = recu + _PAUSE
            return ancienne
        _cache[fichier] = {"donnees": donnees, "relire": recu + _PAUSE, "echec": None}
        return donnees


def _refuser(constante: str):
    """NaN et Infinity ne sont pas du JSON standard : réponse illisible, comme en JavaScript."""
    raise ValueError(f"constante JSON non standard : {constante}")


def _limite(donnees: dict) -> _dt.datetime | None:
    """Heure ``perime_apres`` (date complète avec fuseau) : au-delà, la donnée n'est plus vraie. None si absente,
    incomplète ou impossible (30 février, décalage de 60 minutes…)."""
    texte = _dict(donnees).get("perime_apres")
    trouve = _DATE_HEURE.fullmatch(texte) if isinstance(texte, str) else None
    if trouve is None or (trouve.group(1) is not None and (int(trouve.group(1)) > 14 or int(trouve.group(2)) > 59)):
        return None
    try:
        return _dt.datetime.fromisoformat(texte.replace("Z", "+00:00"))
    except ValueError:
        return None


def _valide(fichier: str) -> tuple[dict | None, _dt.datetime]:
    """(réponse encore valable ou None, heure de la décision). L'heure est lue une seule fois, après la réponse du
    réseau : la validité et le jour facturé se calculent sur le même instant."""
    try:
        donnees = _lire(fichier)
    except JourTempoErreur:
        return None, _maintenant()
    t = _maintenant()
    limite = _limite(donnees)
    return (donnees if limite is not None and t < limite else None), t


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
    donnees, t = _valide("tempo.json")
    if donnees is None:
        return "inconnu"
    jour = _jour_facture(6, t) + _dt.timedelta(days=decalage)
    code = _dict(donnees.get("calendrier")).get(jour.isoformat())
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
    if couleur not in _COULEURS:
        return None
    donnees, _ = _valide("tempo.json")
    compteur = _dict(_dict(_dict(_dict(donnees).get("saison")).get("compteurs")).get(couleur))
    restants, quota = compteur.get("restants"), compteur.get("quota")
    if isinstance(restants, float) and restants.is_integer():
        restants = int(restants)
    if not isinstance(restants, int) or isinstance(restants, bool) or restants < 0:
        return None
    if isinstance(quota, (int, float)) and not isinstance(quota, bool) and restants > quota:
        return None  # plus de jours restants que le quota de la saison : compteur faux
    return restants


def _ejp_jour(decalage: int) -> bool | None:
    donnees, t = _valide("ejp.json")
    if donnees is None:
        return None
    jour = _jour_facture(1, t) + _dt.timedelta(days=decalage)
    etat = _dict(_dict(donnees.get("jours")).get(jour.isoformat())).get("ejp")
    if isinstance(etat, bool):
        return etat
    code = _bloc(donnees, jour).get("code")
    return True if code == "ejp" else False if code == "normal" else None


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
    donnees, t = _valide("pp.json")
    if donnees is None:
        return None
    jour = _jour_facture(0, t) + _dt.timedelta(days=1)
    code = _dict(donnees.get("calendrier")).get(jour.isoformat())
    if not isinstance(code, str) or not code:
        code = _bloc(donnees, jour).get("code")
    return True if code == "pp" else False if code in ("non-pp", "non-eligible") else None


def attribution(fichier: str = "tempo.json") -> str:
    """Mention de source à afficher avec les données (condition de réutilisation)."""
    texte = _lire(fichier).get("attribution")
    return texte if isinstance(texte, str) and texte else _ATTRIBUTION
