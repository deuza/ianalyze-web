# CLAUDE.md

## Projet

ianalyze-web est la version web d'IAnalyze
(<https://github.com/deuza/IAnalyze>) : le joueur répond dans une page aux
questions d'IAnalyze, colle son PGN ou donne une adresse Lichess, choisit
zip + prompt ou prompt seul, attend, télécharge. Même résultat que la
ligne de commande, mais le code des deux dépôts ne se suit pas : le coeur
vient de `ianalyze.py` 5.0.1, découpé en modules une fois pour toutes.

Une seule analyse à la fois sur la machine. Aucune trace après le
téléchargement, ni si le joueur est parti sans attendre.

Fichiers : `ianalyze_web/` (le paquet Python), `ianalyze_web/templates/`
(les deux modèles de prompt), `tests/` (la suite, unittest), CHANGELOG.md,
pyproject.toml (réglages des outils, pas de construction), LICENSE (CC0).

## Modules du paquet

| Module | Contenu |
|---|---|
| `__init__.py` | VERSION, REPOSITORY, USER_AGENT |
| `progress.py` | journal et étapes, envoyés à un puits choisi par l'appelant |
| `text.py` | décodage, nettoyage, écriture atomique, expurgation du jeton |
| `source.py` | adresse ou identifiant Lichess, téléchargement du PGN |
| `pgn.py` | contrôle lexical et lecture de la partie |
| `timecontrol.py` | cadences |
| `answers.py` | réponses du joueur en données, camp, en-têtes, context.md |
| `config.py` | conf serveur (INI) et ses bornes |
| `template.py` | modèles de prompt |
| `catalog.py` | catalogue d'ouvertures |
| `explorer.py` | jeton, client et collecte de l'explorateur |
| `engine.py` | Stockfish |
| `summary.py` | summary.md, tableau du prompt court |
| `archive.py` | zip vérifié |
| `collect.py` | `collect()`, Refusal, ServiceError, SIGTERM |
| `__main__.py` | `collect`, `install-catalog`, `check-config` |

## Plan des lots

1. Squelette et coeur extrait, réponses en données, SIGTERM : fait.
2. Worker (service systemd, utilisateur dédié), dossier d'échange dans
   /run/ianalyze-web/, verrou flock, purge.
3. Points d'entrée PHP (dépôt, état, téléchargement) et limites.
4. Interface façon Staunton (<https://github.com/deuza/staunton>),
   chess.js, progression.
5. Conf Apache dérivée de staunton.conf, unité systemd, durcissement.
6. Essais sur chess.deuza.net, puis la documentation.

## Décisions arrêtées

- Tout en anglais dans le dépôt : identifiants, commentaires, messages,
  documentation. Nos échanges, ce fichier et les messages de commit
  restent en français.
- Source : PGN collé ou adresse/identifiant Lichess.
- verify-analysis.py : hors périmètre de la 0.1.0.
- Accès à une analyse : identifiant aléatoire rendu au dépôt. L'IP ne
  sert qu'à limiter à une analyse par adresse. Les deux sont purgés avec
  l'analyse.
- Admission atomique côté PHP (création exclusive d'un emplacement
  unique) ; l'effacement est fait par le worker, jamais par PHP.
- Le worker lance chaque analyse dans un enfant, en session propre
  (`python3 -m ianalyze_web collect`), l'arrête par SIGTERM, puis tue le
  groupe en secours. Codes de retour : 0 fait, 3 refus (message pour le
  joueur, dans le JSON de la sortie standard), 4 panne du serveur
  (message pour l'admin, sur la sortie d'erreur), 143 interrompu.
- Navigateur fermé : sans interrogation de l'état pendant N secondes
  (N large), le worker arrête l'analyse et efface tout.
- Machine occupée : "analyse en cours, réessayez", pas de file d'attente.
- Durée : le multipv ne bouge pas ; refus au dépôt au-delà de
  `max_game_plies` ; délai de garde large contre un moteur bloqué.
- Explorateur : arrêt au premier 429, sans nouvel essai (écart voulu
  avec IAnalyze) ; `Result.rate_limited` le dit au worker, qui laisse
  l'explorateur au repos pour les analyses suivantes pendant un délai de
  conf. Un 401 arrête la collecte : "service indisponible" pour le
  joueur, le message pour l'admin.
- Rien de la partie dans journald : le journal du coeur nomme les coups
  et les joueurs, il part dans le fichier d'état, jamais sur la sortie
  d'erreur du service (`--verbose` est réservé aux essais à la main).
- Profondeur, fils, hash, taille du PGN : conf du serveur, jamais le
  formulaire.
- PGN validé deux fois : chess.js dans le navigateur pour le confort,
  python-chess côté serveur, qui fait foi.
- Le jeton Lichess est créé pour cette application seule.
- À confirmer sur la machine au lot 2 : l'unité apache2 de Debian porte
  PrivateTmp=true et KillMode=mixed (`systemctl cat apache2`) ; PHP en
  mod_php ou php-fpm.

## Plateformes

- Serveur : Debian Trixie, en root, pas de sudo, Apache. Stockfish dans
  /usr/games/stockfish. Validation réelle sur chess.deuza.net, qui
  héberge déjà Staunton : l'utilisateur tire et teste à chaque lot.
- python-chess n'est pas dans Debian (vérifié le 28 novembre 2026 sur
  qa.debian.org/madison.php) : venv dédié, hors de l'arborescence servie.
  Signale tout nouveau module requis.
- Le conteneur de Claude est une Ubuntu 24.04 avec Stockfish 16 : un
  résultat qui en dépend se dit tel quel.

## Git, versions, changelog

- On travaille sur la branche dev. Ne commite ni ne pousse rien. Chaque
  lot est livré en patch (appliqué par `git apply --index`), avec un
  brouillon du message de commit : en français, sans ligne
  Co-Authored-By. L'utilisateur dépose les deux dans /root/dev/, le
  dossier parent de son dépôt /root/dev/ianalyze-web : les commandes
  livrées se lancent dans le dépôt, sur `../<lot>.patch` et
  `../<lot>.msg`. Il applique, commite à son nom et pousse.
- Avant le lot suivant, vérifie qu'origin/dev contient exactement le
  patch, puis recale-toi dessus.
- CLAUDE.md est le fichier de Claude : il le tient à jour lui-même, à
  chaque lot qui change ce qu'il décrit.
- CHANGELOG.md : <https://keepachangelog.com/en/1.1.0/>, en anglais.
- Versions : <https://semver.org/>. Le code porte 0.1.0 et n'en bouge pas
  pendant le travail sur dev : tout s'accumule sous Unreleased. Un seul
  bump, à la fusion dans main, annoncé avec sa raison avant d'être
  appliqué. Tant qu'on est en 0.y.z, une rupture ne fait pas monter le
  majeur. La version figure dans `__init__.py`, d'où dérive le
  User-Agent.

## Règles de modification

- Aucun correctif à l'aveugle : reproduis ou démontre le défaut, ou
  demande les logs, la conf et la version.
- Ne supprime aucun code pour "optimiser". Toute suppression nécessaire
  est listée à la fin de la livraison.
- Modification d'un fichier existant : changement ciblé, pas de
  réécriture complète non demandée.
- Chaque ajout de comportement s'accompagne d'un test dans `tests/`.
- La documentation (README, docs/) est le dernier lot, une fois tout
  fonctionnel. Le CHANGELOG et CLAUDE.md suivent chaque lot.
- Les modèles de prompt sont ceux d'IAnalyze 5.0.1, à une ligne près :
  "Prompt produced by ianalyze-web v{{VERSION}}". summary.md garde les
  noms d'options d'IAnalyze (`--min-moves`, `--exhaustive`) : le prompt
  décrit ce fichier, les deux ne doivent pas diverger.

## Vérifications avant livraison

Dans un venv qui porte python-chess : `python3 -m compileall`, `ruff
format --check`, `ruff check`, `flake8 --extend-ignore=E203,W503`,
`mypy --python-executable <venv>/bin/python ianalyze_web tests`, bandit,
codespell, vulture, puis `python3 -m unittest`. Dis lesquels manquent et
ne prétends jamais avoir vérifié ce que tu n'as pas lancé.

Le code est mis en forme par `ruff format`, 79 colonnes.

Remarques connues et acceptées :

- bandit : B310 deux fois (urlopen du catalogue et de l'export Lichess,
  adresses fixes en https), B110 une fois (arrêt du moteur en dernier
  recours).
- vulture : `redirect_request`, méthode d'urllib redéfinie ; les champs
  `scope`, `goal` et `comments` d'Answers, lus par getattr.
- codespell : "inexistant" (nom de fichier cité en exemple) et "nd"
  (suffixe de "2nd").

Tant que le dépôt IAnalyze est sous la main, l'équivalence se contrôle :
même partie, mêmes réponses, threads 1, par `ianalyze.py` 5.0.1 et par
`collect()`, puis comparaison de tous les fichiers. Au lot 1 : quatre
parties, quatre routes chacune (zip ou prompt seul, avec ou sans
explorateur), identiques hors horodatage, source, ligne de version du
prompt, collection.json et la phrase "Explorer collection not done".

## Sécurité

Le jeton Lichess ne va dans aucun fichier du dépôt, aucun test, aucun
patch. Ne le lis pas pour l'afficher, ne le journalise pas. Les tests
emploient un faux jeton et un faux explorateur. Pour un essai réseau,
l'utilisateur donne un jeton de session : il passe par une variable
d'environnement du bac à sable, jamais par un fichier.

## Style

- Commentaires et docstrings abondants, en anglais.
- Pas de tiret cadratin, pas de guillemets chevrons, pas d'émoji dans
  les scripts.
- Documents en anglais. Nos échanges restent en français, au tutoiement.

## Façon de travailler

- Réponses courtes, une étape à la fois.
- Je distingue fait vérifié, probable, hypothèse. Pas de lien non
  vérifié.
- Si l'utilisateur écrit DEBUG ON, on discute du problème sans rien
  modifier jusqu'à DEBUG OFF.
