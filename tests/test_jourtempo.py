"""Tests hors ligne : on remplace l'appel réseau par des réponses d'exemple."""
import datetime as dt
import json
import unittest
from unittest import mock

import jourtempo

LIMITE = "2026-12-08T12:00:00+01:00"
# Réponse réelle de l'API dans la nuit du 6 au 7 décembre 2026, après son passage de minuit.
TEMPO = {"attribution": "Source : RTE ; via Jour Tempo", "perime_apres": LIMITE,
         "aujourdhui": {"date": "2026-12-07", "code": "rouge"}, "demain": {"date": "2026-12-08", "code": "inconnu"},
         "calendrier": {"2026-12-05": "bleu", "2026-12-06": "bleu", "2026-12-07": "rouge"},
         "saison": {"compteurs": {"rouge": {"quota": 22, "tombes": 3, "restants": 19},
                                  "blanc": {"quota": 43, "tombes": 12, "restants": 31},
                                  "bleu": {"quota": 300, "tombes": 79, "restants": 221}}}}
EJP = {"attribution": "Source : EDF ; via Jour Tempo", "perime_apres": LIMITE,
       "aujourdhui": {"date": "2026-12-07", "code": "normal"}, "demain": {"date": "2026-12-08", "code": "ejp"},
       "jours": {"2026-12-06": {"ejp": True}, "2026-12-07": {"ejp": False}, "2026-12-08": {"ejp": True}}}
PP = {"attribution": "Source : RTE ; via Jour Tempo", "perime_apres": LIMITE,
      "aujourdhui": {"date": "2026-12-07", "code": "pp"}, "demain": {"date": "2026-12-08", "code": "attente"}}


def a(iso):
    """Fixe l'heure du module."""
    return mock.patch.object(jourtempo, "_maintenant", return_value=dt.datetime.fromisoformat(iso).astimezone(dt.timezone.utc))


class FausseReponse:
    def __init__(self, donnees):
        self._d = json.dumps(donnees).encode()

    def read(self):
        return self._d

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def faux_urlopen(req, timeout=0):
    url = req.full_url
    return FausseReponse(TEMPO if url.endswith("tempo.json") else EJP if url.endswith("ejp.json") else PP)


class Tests(unittest.TestCase):
    def setUp(self):
        jourtempo._cache.clear()

    @mock.patch("urllib.request.urlopen", side_effect=faux_urlopen)
    def test_couleurs_et_compteurs(self, appel):
        with a("2026-12-07T08:00:00+01:00"):
            self.assertEqual(jourtempo.couleur_aujourdhui(), "rouge")
            self.assertEqual(jourtempo.couleur_demain(), "inconnu")
            self.assertEqual(jourtempo.jours_restants("rouge"), 19)
        self.assertEqual(appel.call_count, 1)  # gardé en mémoire

    @mock.patch("urllib.request.urlopen", side_effect=faux_urlopen)
    def test_tempo_bascule_a_6_h(self, appel):
        for heure in ("00:08", "03:00", "05:59"):
            with a(f"2026-12-07T{heure}:00+01:00"):
                self.assertEqual(jourtempo.couleur_aujourdhui(), "bleu", heure)
                self.assertEqual(jourtempo.couleur_demain(), "rouge", heure)
        with a("2026-12-07T06:00:00+01:00"):
            self.assertEqual(jourtempo.couleur_aujourdhui(), "rouge")

    @mock.patch("urllib.request.urlopen", side_effect=faux_urlopen)
    def test_ejp_jusqu_a_1_h(self, appel):
        with a("2026-12-07T00:30:00+01:00"):
            self.assertIs(jourtempo.ejp_aujourdhui(), True)
            self.assertIs(jourtempo.ejp_demain(), False)
        with a("2026-12-07T01:00:00+01:00"):
            self.assertIs(jourtempo.ejp_aujourdhui(), False)
            self.assertIs(jourtempo.ejp_demain(), True)
            self.assertIs(jourtempo.pp_demain(), None)
            self.assertIn("Jour Tempo", jourtempo.attribution("pp.json"))

    def test_changement_d_heure(self):
        for instant, jour in (("2027-03-28T05:59:00+02:00", "2027-03-27"), ("2027-03-28T06:00:00+02:00", "2027-03-28"),
                              ("2026-10-25T05:59:00+01:00", "2026-10-24"), ("2026-10-25T06:00:00+01:00", "2026-10-25"),
                              ("2026-07-01T05:59:00+02:00", "2026-06-30"), ("2026-07-01T06:00:00+02:00", "2026-07-01")):
            with a(instant):
                self.assertEqual(jourtempo._jour_facture(6).isoformat(), jour, instant)

    def test_la_couleur_annoncee_le_matin_arrive(self):
        """Programme lancé la nuit : il doit voir l'annonce de 10 h 30, pas attendre le lendemain midi."""
        with mock.patch("urllib.request.urlopen", side_effect=faux_urlopen), a("2026-12-07T08:00:00+01:00"):
            self.assertEqual(jourtempo.couleur_demain(), "inconnu")
        annonce = {**TEMPO, "demain": {"date": "2026-12-08", "code": "rouge"}}
        with mock.patch("urllib.request.urlopen", side_effect=lambda r, timeout=0: FausseReponse(annonce)), \
                a("2026-12-07T10:45:00+01:00"):
            self.assertEqual(jourtempo.couleur_demain(), "rouge")

    @mock.patch("urllib.request.urlopen", side_effect=faux_urlopen)
    def test_donnee_perimee(self, appel):
        """Source en panne : « inconnu », jamais l'ancienne couleur."""
        with a("2026-12-08T12:30:00+01:00"):
            self.assertEqual(jourtempo.couleur_aujourdhui(), "inconnu")
            self.assertEqual(jourtempo.couleur_demain(), "inconnu")
            self.assertIs(jourtempo.ejp_aujourdhui(), None)


if __name__ == "__main__":
    unittest.main()
