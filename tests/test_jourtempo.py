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

    # --- Audit du 17/12/2026 : pannes, données périmées, PP de demain, priorité au calendrier ---

    def test_panne_sans_memoire_rend_inconnu_sans_exception(self):
        import urllib.error
        pannes = (urllib.error.URLError("réseau coupé"),
                  urllib.error.HTTPError(jourtempo.BASE_URL + "tempo.json", 500, "Erreur", {}, None), ValueError("JSON"))
        for panne in pannes:
            jourtempo._cache.clear()
            with mock.patch("urllib.request.urlopen", side_effect=panne), a("2026-12-07T08:00:00+01:00"):
                self.assertEqual(jourtempo.couleur_aujourdhui(), "inconnu", panne)
                self.assertEqual(jourtempo.couleur_demain(), "inconnu", panne)
                self.assertIsNone(jourtempo.ejp_aujourdhui(), panne)
                self.assertIsNone(jourtempo.pp_demain(), panne)
                self.assertIsNone(jourtempo.jours_restants("rouge"), panne)

    def test_json_illisible_rend_inconnu(self):
        class Illisible(FausseReponse):
            def read(self):
                return b"<html>maintenance</html>"
        with mock.patch("urllib.request.urlopen", side_effect=lambda r, timeout=0: Illisible({})), \
                a("2026-12-07T08:00:00+01:00"):
            self.assertEqual(jourtempo.couleur_aujourdhui(), "inconnu")

    def test_panne_apres_une_bonne_lecture_garde_la_reponse_valable(self):
        with mock.patch("urllib.request.urlopen", side_effect=faux_urlopen), a("2026-12-07T08:00:00+01:00"):
            self.assertEqual(jourtempo.couleur_aujourdhui(), "rouge")
        import urllib.error
        with mock.patch("urllib.request.urlopen", side_effect=urllib.error.URLError("coupé")), \
                a("2026-12-07T09:00:00+01:00"):
            self.assertEqual(jourtempo.couleur_aujourdhui(), "rouge")  # valable jusqu'au 8 à midi
        with mock.patch("urllib.request.urlopen", side_effect=urllib.error.URLError("coupé")), \
                a("2026-12-08T12:01:00+01:00"):
            self.assertEqual(jourtempo.couleur_aujourdhui(), "inconnu")

    def test_panne_pas_plus_d_une_lecture_par_minute(self):
        import urllib.error
        with mock.patch("urllib.request.urlopen", side_effect=urllib.error.URLError("coupé")) as appel:
            for seconde in ("00", "10", "20", "50"):
                with a(f"2026-12-07T08:00:{seconde}+01:00"):
                    jourtempo.couleur_aujourdhui()
            self.assertEqual(appel.call_count, 1)
            with a("2026-12-07T08:01:05+01:00"):
                jourtempo.couleur_aujourdhui()
            self.assertEqual(appel.call_count, 2)

    def test_compteur_et_pp_perimes_rendent_none(self):
        # Le 8 à 11 h, demain = le 9 : signal PP positif tant que la réponse est valable (jusqu'au 8 à midi).
        pp_rouge = {**PP, "calendrier": {"2026-12-09": "pp"}}
        reponses = {"tempo.json": TEMPO, "pp.json": pp_rouge}
        lire = lambda r, timeout=0: FausseReponse(reponses[r.full_url.split("/")[-1]])  # noqa: E731
        with mock.patch("urllib.request.urlopen", side_effect=lire):
            with a("2026-12-08T11:00:00+01:00"):
                self.assertIs(jourtempo.pp_demain(), True)
                self.assertEqual(jourtempo.jours_restants("rouge"), 19)
            with a("2026-12-08T12:30:00+01:00"):
                self.assertIsNone(jourtempo.pp_demain())
                self.assertIsNone(jourtempo.jours_restants("rouge"))

    def test_reponse_tronquee_rend_inconnu(self):
        import http.client
        with mock.patch("urllib.request.urlopen", side_effect=http.client.IncompleteRead(b"{\"api", 19)), \
                a("2026-12-07T08:00:00+01:00"):
            self.assertEqual(jourtempo.couleur_aujourdhui(), "inconnu")
            self.assertIsNone(jourtempo.ejp_demain())

    def test_releve_des_l_echeance_sans_minute_d_attente(self):
        """Lu à 11 h 59 min 50 s, le fichier expire à midi : à midi pile, une nouvelle réponse valable doit servir."""
        vieux = {**TEMPO, "perime_apres": "2026-12-07T12:00:00+01:00"}
        neuf = {**TEMPO, "perime_apres": "2026-12-08T12:00:00+01:00"}
        with mock.patch("urllib.request.urlopen", side_effect=lambda r, timeout=0: FausseReponse(vieux)), \
                a("2026-12-07T11:59:50+01:00"):
            self.assertEqual(jourtempo.couleur_aujourdhui(), "rouge")
        with mock.patch("urllib.request.urlopen", side_effect=lambda r, timeout=0: FausseReponse(neuf)), \
                a("2026-12-07T12:00:01+01:00"):
            self.assertEqual(jourtempo.couleur_aujourdhui(), "rouge")

    def test_reponse_sans_echeance_retentee_apres_une_minute(self):
        sans = {k: v for k, v in TEMPO.items() if k != "perime_apres"}
        with mock.patch("urllib.request.urlopen", side_effect=lambda r, timeout=0: FausseReponse(sans)), \
                a("2026-12-07T06:01:00+01:00"):
            self.assertEqual(jourtempo.couleur_aujourdhui(), "inconnu")
        with mock.patch("urllib.request.urlopen", side_effect=faux_urlopen), a("2026-12-07T06:02:00+01:00"):
            self.assertEqual(jourtempo.couleur_aujourdhui(), "rouge")

    def test_echeances_impossibles_refusees(self):
        for faux in ("2027-02-30T12:00:00+01:00", "2026-12-08T12:00:00+01:60", "2026-12-08T12:00:00+0100", "demain"):
            jourtempo._cache.clear()
            donnees = {**TEMPO, "perime_apres": faux}
            with mock.patch("urllib.request.urlopen", side_effect=lambda r, timeout=0: FausseReponse(donnees)), \
                    a("2026-12-07T08:00:00+01:00"):
                self.assertEqual(jourtempo.couleur_aujourdhui(), "inconnu", faux)

    def test_structures_mal_formees_sans_exception(self):
        cas = [({**TEMPO, "calendrier": [1]}, lambda: jourtempo.couleur_aujourdhui(), "rouge"),
               ({**EJP, "jours": {"2026-12-07": True}}, lambda: jourtempo.ejp_aujourdhui(), False),
               ({**PP, "calendrier": [1], "demain": {"date": "2026-12-08", "code": "pp"}}, lambda: jourtempo.pp_demain(), True),
               ({**PP, "calendrier": {"2026-12-08": {"x": 1}}}, lambda: jourtempo.pp_demain(), None),
               ({**PP, "calendrier": {"2026-12-08": ""}, "demain": {"date": "2026-12-08", "code": "pp"}},
                lambda: jourtempo.pp_demain(), True)]
        for donnees, appel, attendu in cas:
            jourtempo._cache.clear()
            with mock.patch("urllib.request.urlopen", side_effect=lambda r, timeout=0: FausseReponse(donnees)), \
                    a("2026-12-07T08:00:00+01:00"):
                self.assertEqual(appel(), attendu, donnees)

    def test_compteur_entier_ecrit_en_decimal_et_attribution_absente(self):
        donnees = {k: v for k, v in TEMPO.items() if k != "attribution"}
        donnees["saison"] = {"compteurs": {"rouge": {"restants": 18.0}}}
        with mock.patch("urllib.request.urlopen", side_effect=lambda r, timeout=0: FausseReponse(donnees)), \
                a("2026-12-07T08:00:00+01:00"):
            self.assertEqual(jourtempo.jours_restants("rouge"), 18)
            self.assertIn("Jour Tempo", jourtempo.attribution())

    def test_pp_demain_juste_apres_minuit(self):
        """Le 8 à 0 h 05, le fichier montre encore le 7 : demain = le 9, pas le 8."""
        nuit = {**PP, "aujourdhui": {"date": "2026-12-07", "code": "pp"}, "demain": {"date": "2026-12-08", "code": "pp"},
                "calendrier": {"2026-12-07": "pp", "2026-12-08": "pp", "2026-12-09": "non-pp"}}
        with mock.patch("urllib.request.urlopen", side_effect=lambda r, timeout=0: FausseReponse(nuit)), \
                a("2026-12-08T00:05:00+01:00"):
            self.assertIs(jourtempo.pp_demain(), False)

    def test_sans_date_de_validite_rien_n_est_garanti(self):
        sans = {k: v for k, v in TEMPO.items() if k != "perime_apres"}
        with mock.patch("urllib.request.urlopen", side_effect=lambda r, timeout=0: FausseReponse(sans)), \
                a("2026-12-07T08:00:00+01:00"):
            self.assertEqual(jourtempo.couleur_aujourdhui(), "inconnu")

    def test_le_calendrier_passe_avant_un_bloc_contradictoire(self):
        faux = {**TEMPO, "aujourdhui": {"date": "2026-12-07", "code": "bleu"}}
        with mock.patch("urllib.request.urlopen", side_effect=lambda r, timeout=0: FausseReponse(faux)), \
                a("2026-12-07T08:00:00+01:00"):
            self.assertEqual(jourtempo.couleur_aujourdhui(), "rouge")


    def test_echeances_hors_regle_commune(self):
        """Même règle qu'en JavaScript : heure 00-23, au plus trois décimales (Python 3.14 acceptait 24:00)."""
        for faux in ("2026-12-08T24:00:00Z", "2026-12-08T12:00:00.1234+01:00"):
            jourtempo._cache.clear()
            donnees = {**TEMPO, "perime_apres": faux}
            with mock.patch("urllib.request.urlopen", side_effect=lambda r, timeout=0: FausseReponse(donnees)), \
                    a("2026-12-07T08:00:00+01:00"):
                self.assertEqual(jourtempo.couleur_aujourdhui(), "inconnu", faux)
        jourtempo._cache.clear()
        donnees = {**TEMPO, "perime_apres": "2026-12-08T12:00:00.250+01:00"}
        with mock.patch("urllib.request.urlopen", side_effect=lambda r, timeout=0: FausseReponse(donnees)), \
                a("2026-12-07T08:00:00+01:00"):
            self.assertEqual(jourtempo.couleur_aujourdhui(), "rouge")

    def test_json_avec_bom_ou_nan(self):
        class Brut(FausseReponse):
            def __init__(self, octets):
                self._d = octets
        bom = b"\xef\xbb\xbf" + json.dumps(TEMPO).encode()
        nan = json.dumps({**TEMPO, "extra": 1}).replace("1}", "NaN}").encode()
        for corps, attendu in ((bom, "rouge"), (nan, "inconnu")):
            jourtempo._cache.clear()
            with mock.patch("urllib.request.urlopen", side_effect=lambda r, timeout=0: Brut(corps)), \
                    a("2026-12-07T08:00:00+01:00"):
                self.assertEqual(jourtempo.couleur_aujourdhui(), attendu)

    def test_compteur_borne_par_le_quota_et_couleur_inconnue(self):
        donnees = {**TEMPO, "saison": {"compteurs": {"rouge": {"quota": 22, "restants": 999}}}}
        with mock.patch("urllib.request.urlopen", side_effect=lambda r, timeout=0: FausseReponse(donnees)), \
                a("2026-12-07T08:00:00+01:00"):
            self.assertIsNone(jourtempo.jours_restants("rouge"))
            self.assertIsNone(jourtempo.jours_restants([]))
            self.assertIsNone(jourtempo.jours_restants("violet"))


if __name__ == "__main__":
    unittest.main()
