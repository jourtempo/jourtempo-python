# jourtempo

Couleur Tempo EDF d'aujourd'hui et de demain, jours EJP et jours de pointe PP, en Python, **sans clé ni compte**.
Les données viennent de l'API gratuite de [Jour Tempo](https://jourtempo.fr/api/) (couleurs RTE, calendrier EJP d'EDF,
signaux PP de RTE).

```bash
pip install jourtempo
```

```python
import jourtempo

jourtempo.couleur_aujourdhui()     # 'bleu', 'blanc', 'rouge', ou 'inconnu' (panne, donnée périmée)
jourtempo.couleur_demain()         # idem, ou 'inconnu' avant l'annonce de RTE (vers 10 h 30)
jourtempo.jours_restants("rouge")  # jours rouges restants dans la saison (None si inconnu)
jourtempo.ejp_demain()             # True, False, ou None si pas encore publié / hors saison
jourtempo.pp_demain()              # jour de pointe PP demain ?
jourtempo.tempo()                  # réponse complète (calendrier de la saison, compteurs…)
print(jourtempo.attribution())     # mention de source à afficher
```

- Aucune dépendance (bibliothèque standard seulement), Python 3.9 et plus.
- Les réponses restent en mémoire 15 minutes : appelez les fonctions aussi souvent que vous voulez. En panne, au plus
  une nouvelle tentative par minute (`rafraichir=True` force une lecture, même pendant cette minute).
- Source en panne, réponse illisible ou donnée périmée (`perime_apres` passé) : les fonctions rendent `'inconnu'` ou
  `None`, sans lever d'exception. Seules `tempo()`, `ejp()`, `pp()` et `attribution()` lèvent `JourTempoErreur` quand
  aucune réponse n'a encore pu être lue. Pour piloter un appareil, décidez ce qu'il fait quand la valeur est inconnue.
- `ejp_aujourdhui()` dit si le jour est un jour EJP ; la pointe, elle, va de 7 h à 1 h le lendemain.
- « Aujourd'hui » et « demain » suivent la facture, à l'heure de Paris : Tempo va de 6 h à 6 h, la pointe d'un jour EJP
  de 7 h à 1 h. À 3 h du matin, « aujourd'hui » reste donc la couleur de la veille.

**Version 0.3.0** : une panne ou une réponse illisible rend `'inconnu'` ou `None` au lieu d'une exception ; les compteurs
et le jour PP ne sont plus lus dans une réponse périmée ; `pp_demain()` vise bien le lendemain juste après minuit ;
`jours_restants()` rend `None` si le compteur est inconnu.

**Version 0.2.0** : deux corrections. La bascule se fait à 6 h (vers minuit auparavant), et un programme lancé la nuit voit
bien la couleur annoncée le matin (la réponse restait en mémoire jusqu'au lendemain midi).

**Réutilisation des données** : gratuite, à condition de citer la source (champ `attribution` de chaque réponse).
Tous les champs sont décrits sur [jourtempo.fr/api](https://jourtempo.fr/api/).

## English

Python client for the free, keyless [Jour Tempo API](https://jourtempo.fr/api/#english): French EDF Tempo tariff colour
for today and tomorrow (RTE open data), EJP and PP peak days. `pip install jourtempo`, then
`jourtempo.couleur_demain()`. No dependencies. Credit the source when you reuse the data.

Licence du code : MIT.
