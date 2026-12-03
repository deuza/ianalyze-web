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
(les deux modèles de prompt), `www/` (le front PHP, seul dossier servi),
`deploy/` (conf Apache et nginx, unité systemd, conf d'exemple,
INSTALL.md, uninstall.sh), `docs/` (TECHNICAL.md, images/), README.md,
`tests/` (la suite, unittest), CHANGELOG.md,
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
| `worker.py` | le worker : emplacement unique, enfant, surveillance, purge |
| `__main__.py` | `worker`, `collect`, `install-catalog`, `check-config` |

## Plan des lots

1. Squelette et coeur extrait, réponses en données, SIGTERM : fait.
2. Worker, dossier d'échange dans /run/ianalyze-web/, verrou flock,
   purge : fait. L'unité systemd et l'utilisateur dédié sont au lot 5.
3. Points d'entrée PHP (dépôt, état, téléchargement, accusé) et
   limites : fait.
4. Interface façon Staunton (<https://github.com/deuza/staunton>),
   chess.js, progression : fait.
5. Conf Apache dérivée de staunton.conf, unité systemd, durcissement :
   fait, en service sur chess.deuza.net depuis le 28 novembre 2026.
6. Essais sur chess.deuza.net, puis la documentation : faits. Abandon
   réel validé sous systemd le 29 novembre 2026 par l'utilisateur :
   onglet fermé, "Collection stopped: the page was closed." au journal,
   dossier d'échange vide, plus de Stockfish. Avertissement du
   navigateur à la fermeture vu aussi.
7. Publication de la 0.1.0 (lot 7) : CHANGELOG daté, INSTALL clone
   `main`. CLAUDE.md reste sur dev et n'est pas publié sur main, comme
   pour IAnalyze (décision de l'utilisateur).

## Front PHP (`www/`)

Apache ne sert que `www/` (alias au lot 5) : ni `.git`, ni le paquet
Python, ni les tests ne sont sous la racine web. Ni session, ni cookie.
Tout répond en JSON sans cache, sauf le zip.

| Fichier | Méthode | Rôle |
|---|---|---|
| `submit.php` | POST | dépôt : 202 `queued` + `id`, 503 `busy` ou `unavailable`, 400 |
| `status.php` | GET `id`, `back=1` | état, battement, texte du prompt à `done` ; 404 `unknown` |
| `download.php` | GET `id` | le zip ; n'efface rien |
| `release.php` | POST `id`, `leaving=1` | sans `leaving` : la page tient le résultat (409 si l'analyse tourne) ; avec : la page s'en va |
| `lib/exchange.php` | - | fonctions `iaw_*`, verrouillées par `IAW_ENTRY` |
| `index.php` | GET | la page : formulaire, attente, résultat |
| `app.js`, `style.css` | - | comportement et style, sans cadriciel ni jQuery |
| `chess-module.js` | - | expose chess.js à `app.js` |
| `assets/chess-1.4.0.js` | - | chess.js 1.4.0, BSD-2-Clause, le fichier de Staunton |

- Champs de `submit.php` : `pgn` ou `source`, `route` (`zip` ou
  `prompt`), et les seize champs d'`ANSWER_FIELDS` (`answers.py`). Liste
  blanche, chaînes seulement, 255 caractères, PGN borné à 200 000 octets
  (garde large : `max_pgn_bytes` est tenu par le worker). Le fond est
  jugé par le coeur, dont le refus revient par l'état `refused`.
- Quatre points d'entrée et non trois : l'accusé est séparé du
  téléchargement, pour qu'un téléchargement coupé n'efface pas le zip,
  et parce que la route "prompt seul" n'a rien à télécharger.
- La page : trois vues, une seule visible (attribut `hidden`). Aucun
  script ni style en ligne, aucun attribut `style` ou `on...` : la CSP
  est `default-src 'none'; script-src 'self'; style-src
  'self'; img-src 'self'; connect-src 'self'; form-action 'self';
  base-uri 'none'; frame-ancestors 'none'`
  (`img-src` pour la seule icône), sans `style-src-attr`, que Staunton
  n'ouvre que pour chessboard.js. Un
  test navigateur joue la page sous cette politique.
- Rien n'attend sur le serveur une fois l'analyse finie (demande de
  l'utilisateur, pas de bouton d'effacement) : à `done`, la page prend
  le prompt, télécharge le zip en mémoire (lien `blob:`), puis appelle
  `release.php` d'elle-même et oublie l'identifiant. Le résultat
  n'existe plus que dans la page, qui le dit et demande confirmation
  avant d'être fermée ou rechargée. Si le zip ne peut pas être pris, le
  lien retombe sur `download.php` et `result_ttl` efface.
- Le zip est remis d'office au navigateur dès qu'il est pris (clic
  programmé sur le lien) : le joueur l'a demandé, il n'a pas à le
  réclamer. Le lien reste, "Save the archive again", pour un navigateur
  qui aurait retenu le téléchargement. Que le navigateur demande où
  enregistrer ou range le fichier dans les téléchargements dépend de
  ses réglages, pas de la page.
- Sous le choix de la route, un mot pour Claude, voulu par
  l'utilisateur et tenu à ce que docs/TRIALS.md d'IAnalyze établit :
  avec l'archive, seul Claude a rendu à chaque essai un PGN sans échec
  au vérificateur (20, 26 et 27 novembre 2026) ; ses récits ne sont pas
  sans erreur pour autant, et les autres LLM n'ont été essayés que sur
  leurs offres gratuites. Ne pas écrire "sans erreur". Les chiffres
  cités viennent de Stockfish. Pas de lien vers TRIALS.md tant qu'il
  n'est pas vérifiable depuis le bac à sable (github.com y répond 403
  pour ce dépôt).
- Qui fait foi sur le PGN : le serveur, jamais chess.js, qu'un curl
  contourne. python-chess laisse passer un coup illégal sans rien dire,
  mais le coeur ne s'y fie pas : `check_lexicon` passe avant lui, et
  `load_game` refuse la partie dès que `game.errors` n'est pas vide.
  chess.js, lui, refuse des parties valides que le coeur lit (essai du
  28 novembre 2026 sur les parties d'IAnalyze : commented-game,
  game-chess-mail, game-lucas-chess et test.pgn refusées, et
  position.pgn acceptée alors que le coeur la refuse) : il reste un
  confort, son refus n'empêche pas l'envoi.
- Le coeur en émoji du pied de page est la marque de l'auteur : il
  reste.
- Icône de la page : `www/favicon.svg`, l'émoji détective voulu par
  l'utilisateur, écrit en références numériques (`&#x1F575;&#xFE0F;`)
  pour que le fichier reste en ASCII, et dessiné par la police du
  visiteur. D'où `img-src 'self'` dans la CSP des deux confs. Rendu
  vérifié dans Chromium avec la police d'émojis du bac à sable ; pas
  essayé dans Safari, qui gère mal les icônes SVG.
- Pas d'échiquier (choix de l'utilisateur) : chess.js résume le PGN
  collé ("Blancs - Noirs, résultat, N coups") et dit quelles questions
  restent ouvertes. Camp, noms et cadence de la partie ne s'affichent
  que si le PGN ne les donne pas ; sans PGN lisible, ou avec une adresse
  Lichess, tout est demandé. Un PGN que chess.js refuse peut quand même
  être envoyé : python-chess fait foi.
- Bouton "Or open a PGN file" (lot 6e, demande de l'utilisateur) : pas
  un envoi de fichier. Le champ n'a pas d'attribut `name`, le navigateur
  lit le fichier (UTF-8 strict, sinon Windows-1252, UTF-16 sur BOM) et
  remplit la zone ; le serveur reçoit le même champ `pgn` qu'avant, donc
  aucune surface nouvelle : ni `$_FILES`, ni multipart. Ce n'est pas
  chess.js qui protège, c'est le serveur.
- Fermeture accidentelle : la confirmation existe depuis le lot 4
  (`beforeunload`, pendant l'attente et tant qu'un résultat n'existe que
  dans la page). Le navigateur ne dit pas à la page si c'est l'onglet ou
  tout le navigateur qui se ferme : pas de distinction possible.
- localStorage (`ianalyze-web.settings`) garde pseudos, niveau, cadence
  habituelle, annotateur, langue, forme d'adresse, quantité et ton, avec un lien pour les oublier.
  sessionStorage (`ianalyze-web.job`) garde l'identifiant de l'analyse
  en cours : un rechargement de la page la reprend.
- Interrogation toutes les 3 secondes. Chrome ralentit les minuteries
  d'un onglet caché, jusqu'à un réveil par minute au bout de cinq
  minutes (blog de Chrome sur la version 88, relu le 28 novembre 2026) :
  `heartbeat_timeout` à 180 s le supporte, avec de la marge.
- La somme SHA-256 de chess.js est épinglée dans `tests/test_front.py` ;
  c'est celle du `fetch-assets.sh` de Staunton. Changer de version :
  le fichier, l'import de `chess-module.js`, la somme.
- `status.php` ne rend jamais un nom de fichier : le texte du prompt, et
  `archive` vrai ou faux.
- Dossier d'échange : `/run/ianalyze-web`, ou la variable
  d'environnement `IANALYZE_WEB_EXCHANGE` (tests, conf du pool).
- Aucune dépendance hors du coeur de PHP : pas de mbstring (paquet à
  part chez Debian), la longueur et l'UTF-8 se contrôlent par PCRE.
- chess.deuza.net : Apache mpm_event + proxy_fcgi, PHP par php8.4-fpm
  (relevé le 28 novembre 2026). C'est le pool php-fpm, utilisateur
  www-data, qui doit voir le dossier d'échange.

## Mise en service (`deploy/`)

| Quoi | Où sur le serveur |
|---|---|
| le clone | `/opt/ianalyze-web/app` (Apache sert `www/` par l'alias `/ianalyze`, lot 13) |
| le venv | `/opt/ianalyze-web/venv` |
| conf et jeton | `/etc/ianalyze-web/` (root:ianalyze-web 0750) ; conf root:ianalyze-web 0640, jeton ianalyze-web 0600 |
| catalogue | `/var/lib/ianalyze-web/` |
| dossier d'échange | `/run/ianalyze-web/`, `RuntimeDirectory` de l'unité |

- `deploy/INSTALL.md` donne les étapes une par une ; c'est le mode
  d'emploi de l'installation, pas la documentation du lot 6.
- Conf Apache : installée comme celle de Staunton (`conf-available`,
  `a2enconf ianalyze-web`). Elle ne règle pas PHP, que
  `conf-enabled/php8.4-fpm.conf` passe déjà à php-fpm. Sa CSP est la
  source unique : `tests/test_browser.py` la lit dans le fichier et joue
  la page dessous. Pas de `LimitRequestBody` : essayé, Apache 2.4.58 ne
  l'applique pas devant php-fpm ; la taille est bornée par
  `post_max_size` puis par `submit.php`.
- Unité : `Nice=-5`, choix de l'utilisateur (il envisageait -20, écarté :
  au repos la priorité ne change rien, et à -20 Apache, php-fpm et SSH
  n'auraient eu qu'environ 1 % du temps pendant une analyse).
  `KillMode=control-group`. Pas de `RestrictSUIDSGID` : le worker pose le
  bit setgid sur `incoming/`.
- Le jeton appartient au worker en 0600 : lisible par le groupe,
  `read_token` écrirait un avertissement avec son chemin, qui finirait
  dans la ligne de progression montrée au joueur.
- chess.deuza.net (relevés du 28 novembre 2026) : un vhost en 80 et 443,
  DocumentRoot /var/www/html, 2 processeurs, 8 Go de mémoire, Stockfish
  dans /usr/games.
- Répétition du 28 novembre 2026 dans le bac à sable (Ubuntu 24.04,
  Apache 2.4.58, php-fpm 8.3, sans systemd) : utilisateur dédié,
  www-data dans le groupe, worker lancé par runuser, vrai Stockfish,
  cinq scénarios navigateur à travers Apache : tout passe. Non vérifié
  là : l'unité sous un vrai systemd (`systemd-analyze verify` ne
  signale que le binaire absent), Apache 2.4.71 et PHP 8.4 de Trixie.
- Un refus ou une panne est oublié par le serveur dès que la page l'a
  lu (`release.php`), comme un résultat.
- Validé sur chess.deuza.net le 28 novembre 2026, par l'utilisateur :
  l'unité tourne sous son systemd (257), durcissement compris ; droits
  conformes (www-data écrit dans `incoming/`, lit `jobs/`, n'entre pas
  dans `work/`) ; Staunton toujours servi. Première analyse par le
  navigateur, route zip, réglages par défaut (profondeur 18, 2 fils) :
  9 demi-coups en 31 secondes, explorateur compris ; zip relu ici
  (9 réponses de l'explorateur, 9 évaluations à profondeur 18, aucun
  jeton dedans) ; journal sans coup ni nom ; dossier d'échange vide
  après coup. La VM est donc bien plus rapide que le Pi 4 : la mesure
  sur une longue partie reste à faire au lot 6.
- Le serveur pose ailleurs un second en-tête CSP, `frame-ancestors
  'self'`, hors de notre conf : sans effet, le nôtre est plus strict.
- Suite lancée par l'utilisateur sur chess.deuza.net le 28 novembre
  2026, avec `php8.4-cli` : 144 tests, 8 sautés (navigateur), tout
  passe. PHP 8.4 est donc validé pour le front.
- Un changement de `deploy/apache2/ianalyze-web.conf` ne prend effet
  sur le serveur qu'une fois la conf recopiée dans `conf-available` et
  Apache rechargé : le dire à chaque lot qui la touche.
- Les points d'entrée en GET acceptent aussi HEAD : `curl -I` et les
  sondes de supervision l'envoient. Défaut vu à l'installation, où la
  page répondait 405 au contrôle par `curl -sI`.

## Documentation

- README.md : le strict nécessaire pour utiliser et installer, sur le
  plan de celui d'IAnalyze, avec la signature de l'auteur (badges en
  tête, licences et coeur en pied) et les trois captures de
  `docs/images/` (form, wait, result). Le reste va dans des fichiers à
  part : `docs/TECHNICAL.md` (fonctionnement, échange, durcissement,
  tests, reprise du code) et `deploy/INSTALL.md` (installation).
- Documentation bilingue, comme IAnalyze (demande de l'utilisateur) :
  README, docs/TECHNICAL et deploy/INSTALL ont chacun leur version
  française, `<nom>.fr.md`, au vouvoiement, sur le même plan, tenue à
  jour avec la version anglaise dans le même lot. Commandes, sorties et
  libellés de la page y restent en anglais. Le CHANGELOG reste en
  anglais seul. Traduction faite directement, sans DeepL.
  `tests/test_deploy.py` vérifie que les deux versions ont les mêmes
  niveaux de titres et les mêmes blocs de commandes.
- Les captures viennent de `IANALYZE_WEB_SCREENSHOTS`, allégées par
  `pngquant --quality=70-95 --strip`. À refaire dès que la page change.
- `tests/test_deploy.py` tient la doc honnête : liens relatifs et
  ancres existants, trois captures citées, les deux serveurs web dans
  INSTALL.md.
- Conf nginx : écrite à la demande de l'utilisateur, qui ne connaît pas
  assez nginx pour la rédiger. Essayée le 28 novembre 2026 dans le bac à
  sable (nginx 1.24.0, php-fpm 8.3) : en-têtes, refus, puis cinq
  scénarios navigateur de bout en bout. Pas essayée sur nginx 1.26 de
  Trixie. Sa CSP doit rester celle de la conf Apache, un test le
  vérifie.
- Vérifié le 28 novembre 2026 : `verify-analysis.py` d'IAnalyze 5.0.1
  lit telle quelle une archive produite par chess.deuza.net. Le README
  le dit.
- chess.js porte sa licence BSD-2-Clause dans son code (ligne 1236) :
  le dépôt n'est donc pas "tout en CC0", le README le dit.
- mdl n'est pas installé dans le bac à sable : les documents ne sont pas
  passés dedans.

## Essais du 29 novembre 2026 sur chess.deuza.net (par l'utilisateur)

- Partie de 53 demi-coups, route zip, réglages par défaut : 2 min 02 s,
  dont 15 requêtes à l'explorateur. Zip relu ici : sain, sans jeton.
  L'utilisateur juge la durée "vraiment correcte" : les défauts restent.
- Route "prompt seul" : prompt conforme, alerte "Result and final
  evaluation contradict each other" bien présente (partie perdue au
  temps dans une position gagnante).
- Deux analyses concurrentes : la seconde reçoit "Another analysis is
  under way". Un rechargement reprend l'analyse.
- Partie Lichess par son identifiant : marche. Par l'adresse
  `https://lichess.org/game/<id>` : refusée, défaut corrigé au lot 6c.
  C'est la forme que Lichess écrit aujourd'hui dans la balise Site ; la
  5.0.1 d'IAnalyze ne la connaît pas non plus.
- PGN à points isolés (`1.e4 . c6`) : refusé par le contrôle lexical,
  alors que python-chess le lit. Accepté au lot 6c, écart voulu avec
  IAnalyze 5.0.1, à reporter là-bas si l'utilisateur le souhaite.
- Dans le zip de l'essai 1, le PGN soumis n'avait ni Site, ni Date, ni
  White, ni Black : le camp est donc resté "unknown" alors que le pseudo
  était donné. Comportement correct pour cette entrée ; la cause de
  l'absence des balises n'est pas établie.
- Partie d'essai de 290 demi-coups (fabriquée ici, deux Stockfish
  affaiblis) : 4 min 09 s sur la VM, zip sain, 290 évaluations.
  `max_game_plies = 300` tient donc, avec de la marge.
- Pendant cet essai l'utilisateur a changé de fenêtre : l'analyse est
  allée au bout, comme il se doit. L'abandon réel, par fermeture de
  l'onglet, reste à essayer sous systemd ; il est couvert par les tests
  (`test_worker.py`, `test_front.py`).
- "Analyze another game" revenait au formulaire de la partie
  précédente : il le vide maintenant, sauf les quatre réponses gardées
  par le navigateur. Après un refus, en revanche, le formulaire reste
  rempli, pour corriger sans tout ressaisir.
- Demandes de l'utilisateur, faites au lot 6c : libellés des routes
  plus clairs ("for Claude (see below)", "for any other AI"), mention de
  Scid vs. PC avec son lien, "Forget" qui vide tout le formulaire.
- `scidvspc.sourceforge.net` et `claude.ai` répondent 403 aux outils du
  bac à sable : liens donnés par l'utilisateur, non relus ici.

## Audits d'avant la 0.1.0 (29 novembre 2026, lot 8)

Deux relectures indépendantes, constats rejoués avant correction.

Corrigé au lot 8 :

- Sortie de la collecte dans `work/<id>/outcome.json` et non dans un
  tube : un refus plus gros que le tampon (un PGN de 24 Ko, 2000
  variantes illégales) bloquait l'enfant et tenait l'emplacement
  jusqu'à `job_timeout`. Le message est aussi borné à la source
  (`ERRORS_SHOWN`, `OUTCOME_MESSAGE_MAX`).
- La demande est lue jusqu'à la borne du front (`FRONT_PGN_MAX`,
  200 000) : un PGN entre `max_pgn_bytes` et cette borne est refusé à
  voix haute par la collecte, plus jeté sans état.
- `hide_paths` (`__main__.py`) : la ligne de progression ne montre plus
  de chemin du serveur, et le journal ne reçoit plus l'identifiant.
- Stockage interdit par le navigateur : `store`/`recall` reçoivent le
  nom du stockage et lisent `window[nom]` dans le `try`.
- `iaw_same_site_only` : `Sec-Fetch-Site: same-origin` suffit, sans
  regarder `Origin` (un `sendBeacon` peut porter `Origin: null` sous
  `no-referrer` ; non vérifié dans Firefox, absent du bac à sable).
- Fichier PGN en UTF-16 (BOM), `status.php` en erreur (400 : retour au
  formulaire ; autre : message et nouvel essai), confirmation de
  fermeture dès la première seconde, HEAD sur le zip sans lecture,
  `exchange_dir` absolu exigé.
- Liens du pied de page dans un nouvel onglet ; note "Which one?"
  repliée par défaut (`<details>`, sans script), demandes de
  l'utilisateur. Le titre et le `<h1>` restent "IAnalyze", le pied de
  page reste tel quel (décisions de l'utilisateur).
- CHANGELOG réécrit pour la 0.1.0 : une seule section Added, groupée
  par lecteur, comportement final seulement.

Connu, non corrigé à la 0.1.0, corrigé au lot 12 (voir plus bas) :

- Un `status.php` déjà parti au moment de la fermeture peut annuler la
  marque `gone` (fenêtre d'un sondage sur trois secondes) : retour au
  filet des 180 s.
- Battement et départ comparent `time.time()` aux dates des fichiers :
  un saut d'horloge de plus de 180 s abandonne une analyse.
- Un 429 n'est rapporté au worker que si la collecte va au bout.
- nginx pose trois en-têtes sur tout le bloc `server` (dit dans
  TECHNICAL).
- "Analyze another game" pendant la prise du zip ; formulaire sans
  script refusé (champ `origin`) ; dossier nommé `request.json`.
- Code mort retiré avec l'accord de l'utilisateur : `.btn-danger`, le
  paramètre `keep` d'`archive_folder`, quatre imports inutilisés
  (`pgn.py`, `catalog.py`), `MODE_BASE`. Laissé en place, parce qu'il
  tient à la parenté avec IAnalyze : `data-answer-max`, les branches et
  défauts jamais pris de `summary.py` et d'`explorer.py`, le chemin
  Homebrew de macOS, les conditions de modèle sans usage.

## Après la 0.1.0

- 0.1.0 publiée le 29 novembre 2026 par l'utilisateur : `main` à
  `4c38afe` (fusion de `dev` à `772231b`, sans CLAUDE.md), tag signé
  `v0.1.0`, release GitHub. Lot 8 validé par lui sur chess.deuza.net,
  de bout en bout avec le zip, et sous Firefox.
- Lot 9 : sur la VM, `test_release_during_the_analysis_says_the_page_
  is_leaving` a échoué une fois sur deux lancements. Cause reproduite
  ici : `_page_left` comparait la marque `gone` à `started_wall`
  (`time.time()`), alors que la date d'un fichier vient de l'horloge
  grossière du noyau, en retard de quelques millisecondes. Écart mesuré
  dans le bac à sable entre lancement et marque : 0,2 ms. La marque
  n'est plus comparée qu'au fichier de battement. Ne pas comparer une
  date de fichier à `time.time()` quand quelques millisecondes comptent.
- 0.1.1 publiée le 29 novembre 2026 : `main` à `94a68a9`, tag signé
  `v0.1.1`, release GitHub. Conflit attendu sur CLAUDE.md à chaque
  fusion (supprimé sur main, modifié sur dev) : `git rm -f CLAUDE.md`.
- Lot 11 : tests navigateur documentés dans TECHNICAL, section 10.
  Relevés du 29 novembre 2026 : playwright.dev demande Node 22+ et
  liste Debian 13 x86-64 et arm64 ; Trixie livre nodejs 20.19.2 et npm
  9.2.0 (packages.debian.org). Essayé ici : Node 20.19.2 (paquet npm
  `node`), Playwright 1.63.0, module dans le dossier parent du clone,
  sans NODE_PATH : 10 tests OK, sur l'Ubuntu 24.04 du bac à sable.
  Documenté pour Debian 13 (demande de l'utilisateur, qui ne compte pas
  les jouer) ; étapes non jouées sur Debian 13 même.
- Lot 10 : version 0.1.1, un correctif (lot 9) donc un patch au sens
  de semver. Lot 9 confirmé par l'utilisateur sur la VM : trois
  lancements de la suite, 167 tests OK à chaque fois, 10 sautés.
- Lot 9b : `pyproject.toml` expliqué dans TECHNICAL (réglages de ruff
  seulement), cible passée de py311 à py313, la seule version essayée
  (bac à sable et VM). ruff ne signale rien de plus sous cette cible.

## Lot 12 (29 novembre 2026) : les défauts connus des audits

Fait en autonomie pendant la nuit de l'utilisateur, à sa demande ("tu
prends les meilleures décisions"), relu par un relecteur indépendant.

- Horloges : le worker ne compare plus une date de fichier à une heure.
  `_observe` note à chaque ronde si la date de `beat`, `gone` a changé,
  et compte sur `time.monotonic()` (`news_at`, `gone_at`). Plus de
  `started_wall`, `_last_news`, `_last_beat` (retirés).
- Départ et retour : `gone.<id>` est annulée par `back.<id>` si celle-ci
  n'est pas plus ancienne (deux dates de fichiers, même horloge), ou par
  un battement vu plus de `min(1 s, leave_grace/2)` après la marque. La
  page rechargée envoie `status.php?id=...&back=1` jusqu'à la première
  réponse. Première version sans `back` : écartée, un rechargement était
  pris pour un départ dès que `leave_grace` passait sous 4 s environ
  (simulation du relecteur).
- 429 : `explorer.RATE_LIMIT_SEEN`, rapporté dans les issues `failed` et
  `interrupted` ; le worker lit l'issue aussi après un arrêt
  (`_abandon`).
- nginx : les trois en-têtes viennent de `map`, comme la CSP. Essayé par
  le relecteur sur nginx 1.24.0 : une variable vide n'envoie pas
  d'en-tête. Limite dite dans la conf : avec un `error_page` qui renvoie
  hors de `/ianalyze-web/`, la page d'erreur part sans eux.
- Page : "Analyze another game" désactivé pendant la prise du zip, prise
  bornée à 120 s (`AbortController`), avis `<noscript>`.
- Emplacement tenu par un dossier : déplacé de côté puis effacé.
- Seconde relecture, sur la marque de retour : rien de bloquant. Une
  `back` sans `gone` est effacée à la ronde (`_observe`). Test de la
  limite des 120 s par l'horloge pilotée de Playwright (`page.clock`),
  vérifié en le faisant échouer sans la limite.
- Fenêtres résiduelles, acceptées, toutes retombent sur les 180 s :
  page rechargée puis fermée pendant son tout premier sondage
  (`back=1` en vol) ; sondage en vol retardé de plus d'une seconde ;
  départ d'un rechargement arrivé après le retour avec `leave_grace`
  sous 5 (dit dans la conf d'exemple). Cache avant/arrière du
  navigateur : la page restaurée ne dit pas `back=1`, seul le battement
  la sauve ; `no-store` et `beforeunload` l'en tiennent en principe à
  l'écart, pas essayé.
- Restent, connus : `_cleanup` compare encore `time.time()` aux dates
  (fichiers égarés de plus de 60 s, sans effet sur une analyse) ; le
  rechargement d'un onglet caché et bridé n'est pas essayé dans un vrai
  navigateur ; nginx 1.26 et l'emplacement PHP sous nginx non rejoués
  pour ce lot.

## Lot 13 (29 novembre 2026) : adresse /ianalyze/ et uninstall.sh

- Adresse publique : `/ianalyze/` (demande de l'utilisateur, plus court
  à retenir). Pas de redirection de l'ancienne : il est le seul
  utilisateur. Le back-end garde le nom du dépôt partout (paquet,
  service, utilisateur, dossiers, noms des fichiers de conf). Le code de
  `www/` et du paquet ne connaît pas son adresse (chemins relatifs) :
  seules les deux confs, la doc et les tests ont bougé.
- `deploy/uninstall.sh` (demande de l'utilisateur, qui veut refaire une
  installation complète) : sh POSIX, inverse d'INSTALL. Garde-fous :
  root exigé, `--dry-run`, confirmation sauf `--yes`, chemins en dur,
  `/etc/ianalyze-web` gardé pour root seul sauf `--purge`, aucun paquet
  retiré, php-fpm trouvé parmi les unités actives. Il supprime le dépôt
  d'où il est lancé sans en souffrir (`cd /` d'abord).
- Relecture indépendante du lot avant livraison (demande de
  l'utilisateur), sans jamais lancer le vrai script : renommage propre,
  rien de grave. Corrigé d'après elle dans `uninstall.sh` : refus tant
  qu'un processus de l'utilisateur du worker tourne (worker hors
  systemd : tout était supprimé sous lui, puis `userdel` échouait) ;
  `configtest` en échec n'arrête plus le script ; `a2disconf -p`, et
  `rm` si l'entrée de `conf-enabled` n'est pas un lien ; refus si
  `/etc/ianalyze-web` est un lien ; `groupdel` annoncé dans le plan ;
  lien `multi-user.target.wants` retiré ; sous nginx seul le lien de
  `sites-enabled` part, le fichier adapté par l'admin reste.
- Répétition dans le bac à sable (sans systemd) : désinstallation à
  blanc, réelle (aussi depuis le clone, worker en marche puis arrêté,
  autre membre dans le groupe, fichier simple dans `conf-enabled`,
  `/etc/ianalyze-web` en lien), rejouée, `--purge` ; réinstallation en
  suivant INSTALL ;
  sous Apache 2.4.58 et nginx 1.24.0 avec php-fpm 8.3 : `/ianalyze/`
  200 avec les quatre en-têtes, `lib/` 403, ancienne adresse 404,
  `/ianalyzer/` 404, scénarios navigateur de bout en bout avec le vrai
  Stockfish. Sous nginx, aucun des quatre en-têtes hors de
  l'application : les `map` du lot 12 sont donc aussi rejouées avec PHP.
  Non joué ici : les lignes `systemctl` du script, faute de systemd.
- Vérifications du script : `sh -n`, `dash -n`, `bash -n`, shellcheck.
  Absents du bac à sable : checkbashisms, shfmt, posh.
- Lot 12 validé par l'utilisateur sous Safari (macOS) et Firefox, route
  zip. La VM est à la fois sa prod et son banc d'essai.
- Code mort laissé en place : à rediscuter avec lui avant la 0.1.2.

## Lot 13b (29 novembre 2026) : uninstall.sh après l'essai sur la VM

- `uninstall.sh --purge` validé par l'utilisateur sur chess.deuza.net,
  sous systemd 257 : service arrêté et désactivé, conf Apache retirée
  (`configtest` puis `reload`), `php8.4-fpm` trouvé et redémarré,
  dossiers et utilisateur partis. Comme prévu, le lien
  `multi-user.target.wants` et `/run/ianalyze-web` étaient déjà partis
  avec le service : étapes sautées sans erreur.
- Deux demandes de l'utilisateur après cet essai. Avec `--purge`, le
  jeton n'est plus détruit : déplacé dans
  `/root/ianalyze-web.lichess_token` (0600 root), ou sous un nom daté
  si ce fichier existe déjà ; un fichier de jeton vide n'est pas sauvé.
  Et le script dit à la fin si le shell qui l'a lancé est resté dans le
  dossier supprimé : un script ne peut pas déplacer son shell parent.
- Malentendu à noter : après la désinstallation, l'utilisateur a cru le
  dossier `/opt/ianalyze-web/app` "toujours là". C'était son nouveau
  clone (fichiers datés de l'instant, CLAUDE.md présent donc `dev`),
  le second `git clone` ayant refusé un dossier non vide.
- Répété ici avec de faux jetons : `--purge` depuis le clone, jeton déjà
  sauvé, jeton vide, sans `--purge`.

## Lot 14 (29 novembre 2026) : version 0.1.2

- Numéro choisi par l'utilisateur. Signalé avant livraison : au sens de
  semver, des fonctions ajoutées (uninstall.sh, marque de retour) et
  une adresse qui change appelleraient plutôt 0.2.0 ; en 0.y.z rien
  n'y oblige, et la décision est la sienne.
- Contenu : lots 11 à 13b. À la fusion, conflit attendu sur CLAUDE.md
  (`git rm -f CLAUDE.md`).
- Après la publication, l'utilisateur compte refaire une installation
  complète en suivant INSTALL à la lettre depuis `main`. Le code mort
  sera rediscuté ensuite.

## Après la 0.1.2

- 0.1.2 publiée le 29 novembre 2026 : `main` à `b603d26`, tag signé
  `v0.1.2`, release GitHub.
- Réinstallation complète par l'utilisateur sur chess.deuza.net, en
  suivant INSTALL à la lettre depuis `main` : aucun souci. Contrôles de
  l'étape 9 conformes (200 et CSP, 403, refus motivé).
- Lot 15 (sa seule remarque) : INSTALL montre sous chaque contrôle la
  sortie attendue, en blocs `text` pour ne pas compter comme commandes
  dans le test d'alignement des deux langues. Un test compare ces
  sorties à la CSP de la conf Apache et au message de `submit.php`.
- Ne plus rappeler à l'utilisateur que je ne commite ni ne pousse : il
  le sait, c'est sa consigne (demande du 29 novembre 2026).
- Reste à rediscuter : le code mort laissé en place.

## Lot 16 (29 novembre 2026) : retrait du code mort

Décision de l'utilisateur, après discussion en DEBUG ON : tout retirer,
familles A à F. Les coutures de test du worker (`command=`,
`child_stderr`, `run(tick=)`, `read_config(None)`) ne sont pas du code
mort et restent.

- A : `data-answer-max` (index.php) et son assertion.
- B : `UnicodeDecodeError` du `except` de `read_token`.
- C : macOS (`IS_MACOS`, brew, chemin Homebrew, `import sys` de
  engine.py). L'application ne vise que Debian ; essayée aussi sur
  l'Ubuntu 24.04 du bac à sable, le README le dit.
- D : conditions `STOCKFISH`, `MASTERS_DATABASE`, `RATING_DECLARED`,
  `ANSWERS`. Pour `ANSWERS`, le retrait a emporté plus que les deux
  lignes annoncées à l'utilisateur : la branche `#! else` du modèle
  complet (25 lignes, les questions posées quand le script n'a pas les
  réponses), jamais rendue ici. Signalé à la livraison.
- E : `None` et défauts jamais pris de `summary.py` et `explorer.py`.
  `collect()` teste `token is not None and catalog is not None`, les
  deux étant lus ensemble.
- F : `read_text_file` fondue dans `read_text`.
- Règle des modèles reformulée : `prompt-template.txt` n'est plus celui
  d'IAnalyze 5.0.1 "à une ligne près". Ce qui doit rester identique,
  c'est le prompt rendu.
- Garde-fou : 18 collectes (réponses pleines, vides, avec niveau ; avec
  ou sans explorateur ; zip ou prompt seul ; lichess ou masters),
  159 fichiers comparés octet par octet avant et après, horodatages
  neutralisés : identiques. Outil : `lot16/snap.py` du scratchpad.
- Un test fige les conditions connues sur celles que les modèles
  emploient : une condition inutile ne reviendra pas sans bruit.
- Pas de relecture intermédiaire : un audit final, code et doc, à
  l'effort "Extra" (xhigh) demandé par l'utilisateur, passera avant la
  release.
- Version visée ensuite : 1.0.0, choix délégué par l'utilisateur
  (production, code mûr, note de release qui présente l'ensemble ;
  semver.org relu le 29 novembre 2026 : "If your software is being used
  in production, it should probably already be 1.0.0"). TECHNICAL dira
  ce que la version garantit. En fin de conversation : un prompt pour
  reporter dans IAnalyze ce qui a été trouvé ici.

## Audit final avant la 1.0.0 (29 novembre 2026, lot 17)

Trois relecteurs indépendants à l'effort "Extra" (xhigh), demandé par
l'utilisateur : Python et déploiement, front web, documentation. Aucun
constat grave, aucun bloquant ; deux moyens. Constats rejoués avant
correction. Le lot 16 n'a rien retiré d'atteignable (8192 rendus des
modèles comparés par le relecteur).

Corrigé au lot 17 :

- **Départ et résultat tenu, deux intentions.** `release.php` avec
  `leaving=1` (le `sendBeacon` de `pagehide`) pose `gone` quel que soit
  l'état ; sans, il pose `done`, et répond 409 si l'analyse tourne. Avant,
  un seul appel départagé par l'état : une page rechargée juste après la
  fin, sans le savoir, posait `done` et perdait son résultat (reproduit
  par le relecteur, 5 fois sur 5 avec 150 ms de latence). Le worker
  traite `gone` aussi pour un résultat en attente (`_collect_results`) :
  un onglet fermé juste avant ou juste après la fin n'attend plus
  `result_ttl`. Plus de contrôle "même site" sur `release.php` :
  l'identifiant est la clé.
- **Lichess martelé.** Le téléchargement d'une partie par son adresse
  n'avait ni pause ni mémoire du 429. `source.RATE_LIMIT_SEEN` (déplacé
  d'explorer.py) est levé aussi par l'export ; l'issue `refused` porte
  `rate_limited` ; pendant le repos le worker refuse aussitôt une source
  (`REFUSAL_RESTING`) et espace deux téléchargements de `pause` secondes
  (`REFUSAL_TOO_SOON`, `next_download`).
- Archive sans chemin du serveur : `text.file_name` remplace
  `mask_home` (retirée) dans `collection.json` et `summary.md`. Le
  vérificateur d'IAnalyze ne lit pas ces clés (vérifié par grep).
- `summary.md` dit "left alone after an HTTP 429 of Lichess" pendant le
  repos (`collect(resting=...)`).
- Journal : notes du worker avec `err.strerror`, sans chemin ; un état
  impossible à écrire purge l'analyse ; le journal `chess.engine` de
  python-chess est coupé (`CRITICAL`).
- Nom de l'adversaire écrit aussi quand le camp vient des balises ; la
  page ne demande les noms qu'une fois le camp connu.
- Page : délais sur le dépôt (60 s) et le sondage (30 s) par `limited()`,
  progression en coups, textes exacts quand l'archive n'a pas pu être
  prise, espion dans le `<h1>` (demande de l'utilisateur ; le `<title>`
  reste "IAnalyze").
- Unité : `StartLimitIntervalSec=60`, `StartLimitBurst=5`. Non essayé
  sous systemd ici : à valider par l'utilisateur.
- Conf Apache : `Header unset X-Content-Type-Options` retirée, sans
  effet (relecteur, Apache 2.4.58 + php-fpm : `Header always set`
  remplace l'en-tête de PHP).
- Restes de code mort retirés : fermetures du tube dans le worker,
  défauts restants de `summary.py`, textes des questions du terminal
  (`CONTEXT_QUESTIONS`), codes de retour en double (un seul endroit :
  worker.py), `RUNNER` en double dans les tests.
- Tests : constantes partagées PHP/Python (`TwoSides`), faux export
  Lichess (`FakeExport`), scénarios navigateur `ended` et `silent`,
  tests fragiles sur machine lente corrigés.
- Doc : une vingtaine de corrections, dont "rien ne reste" (le cas des
  15 minutes), l'installation sans jeton, HTTP/2 à l'étape 9, la mise à
  jour sous nginx et de l'unité, `exchange_dir` qui ne se change pas
  seul, le proxy qui cache l'adresse.

Connu, laissé tel quel :

- Garde-fous sur des données venues de l'extérieur (moteur, HTTP,
  fichiers) que le relecteur dit inatteignables : gardés exprès.
- `www/lib/.htaccess` : sans effet sous nos confs, gardé comme filet
  pour qui servirait `www/` autrement ; `is_string()` sur `$_SERVER`.
- Tests absents, joués à la main par le relecteur sans défaut trouvé :
  coup nul, scores de mat, seuils de l'explorateur, base masters,
  `install-catalog`, encodages rares.
- Dossiers d'échange retirés sous un worker en marche : il ne les
  recrée pas et ne sert plus rien jusqu'au redémarrage.
- Firefox et Safari non rejoués par moi pour ce lot ; nginx 1.26 et
  Apache de Trixie non plus.
- Relecture indépendante du lot (effort Extra) : aucun défaut de code,
  22 mutations tuées par les nouveaux tests, 30 000 entrelacements
  tirés au hasard sans violation, 1 479 dépôts d'une adresse en 25 s :
  13 requêtes au faux export. Corrigé d'après elle : le scénario
  `ended` passait 5 fois sur 8 avec le défaut remis (retour plus rapide
  qu'une ronde du worker sur une seule machine), d'où 500 ms de retard
  sur `status.php` ; scénario `leaving` ajouté (onglet fermé pendant la
  prise de l'archive) ; quatre formulations.
- Accepté, dit dans TECHNICAL : pour un résultat en attente, la page ne
  sonde plus, seule `back` annule un départ ; un rechargement dont le
  départ arrive après le retour perd l'archive si la page ne l'a pas
  prise en `leave_grace` secondes (lien de repli, archive lente).
- Accepté aussi : dépôt pris par le serveur dont la réponse se perd
  (emplacement tenu 180 s) ; page muette dès le départ dont l'analyse
  finit (résultat gardé `result_ttl`) ; `pause` n'espace que les
  téléchargements, pas les requêtes à l'explorateur de parties
  successives (2,4 s par collecte d'un coup avec le vrai Stockfish).
- Scénario `closing` contre une installation aux délais par défaut : il
  échoue, il est réglé pour `leave_grace = 2`.
- Reportés au lot de version 1.0.0 : la section "ce que la version
  garantit" et la description de l'archive dans TECHNICAL.

## Lot 18 (29 novembre 2026) : une doc qui se suffit

Demandes de l'utilisateur après le lot 17 (poussé : `a2c4d2d`).

- **Plus de renvoi vers IAnalyze dans la doc.** C'est le POC, un outil
  CLI à part : une seule mention, "pour les curieux", dans "Going
  further" du README. Un test (`OwnDocumentation`) le fige. TECHNICAL
  section 7 décrit elle-même le contrôle de la partie, l'explorateur,
  le moteur, l'archive (fichiers, `summary.md`, `collection.json`,
  `evaluations.json`) et les modèles. "Go for Claude" : "the trials of
  the author", dans le README et dans la page. Inchangés : la phrase
  "IAnalyze, called the script" du prompt rendu, les commentaires du
  code, le titre "IAnalyze-web".
- **Proxy ou CDN.** L'identifiant est tout aléatoire ; l'IP ne sert
  qu'à garder un seul résultat en attente par adresse. Essayé ici
  (nginx 1.24.0 en frontal, devant Apache 2.4.58 puis nginx) : sans
  réglage le dépôt d'un visiteur efface le résultat en attente d'un
  autre ; avec `mod_remoteip` (`RemoteIPHeader`, `RemoteIPInternalProxy`)
  ou `set_real_ip_from` + `real_ip_header`, non. Pas de code changé.
- **Stockfish et jeton.** Stockfish dit indispensable ; jeton "strongly
  recommended", gratuit, sans permission (souhait de l'utilisateur :
  inciter à s'inscrire sur Lichess). Le jeton est celui du serveur, pas
  du joueur. Relevé du jour, une requête chacune sans jeton : base
  `lichess` 401 ; `masters` a répondu 200 une fois, non confirmé, on ne
  s'appuie pas dessus.
- `check-config` contrôle aussi moteur, jeton (lu, jamais affiché) et
  catalogue (`check_installation`), code de retour 1 s'il manque
  quelque chose. Dans INSTALL il passe après le catalogue (étape 5),
  avec sa sortie attendue, qu'un test compare à ce que le code écrit.
- Captures non refaites : le seul changement de la page est dans la
  note repliée "Which one?".

## Lot 19 (29 novembre 2026) : le résultat doublé de chess-mail.com

- Signalé par l'utilisateur avec un fichier (non versé au dépôt) :
  chess-mail.com écrit le résultat deux fois en fin de partie. Le
  serveur le lisait déjà (`pgn.orphan_result`) ; c'est chess.js qui le
  refusait, d'où un message rouge "This does not read as a game" et
  toutes les questions reposées. Son fichier s'ouvre sous Nibbler et
  Scid vs PC (son vécu).
- `describeGame()` donne à chess.js une copie sans le second résultat
  (`REPEATED_RESULT`) ; le champ, donc l'envoi et l'archive, garde le
  texte donné. Scénario navigateur `doubled`, test `test_pgn`.
- La VM était sur `main` (0.1.2) lors de sa réinstallation : 188 tests
  et un `check-config` d'une ligne y étaient normaux.

## Lot 20 (29 novembre 2026) : version 1.0.0

- Lots 18 et 19 validés par l'utilisateur sur la VM passée sur `dev` :
  `check-config` à quatre lignes, fichiers de chess-mail.com lus.
- Numéro délégué par l'utilisateur, 1.0.0 : en production, code audité,
  et TECHNICAL section 12 dit ce qu'une version garantit (adresse,
  disposition de l'installation, fichier de réglages, commandes,
  format de l'archive, les deux voies) et ce qui reste interne
  (dossier d'échange, points d'entrée PHP, `collect`, modules,
  formulations).
- Contenu : lots 15 à 20. Captures refaites (le prompt montre la
  version). À la fusion : `git rm -f CLAUDE.md`, comme toujours.
- L'unité a changé depuis la 0.1.2 (lot 17) : dit dans le CHANGELOG.

## Après la 1.0.0

- 1.0.0 publiée le 29 novembre 2026 : `main` à `97f8ee9`, tag signé
  `v1.0.0` (clé `A91AD62A5CB89279`, identifiant constaté, clé publique
  absente du bac à sable), release GitHub. Suite sur la VM réinstallée :
  223 tests OK, 15 sautés (navigateur).
- Jeton Lichess de session : révoqué par l'utilisateur, vérifié à sa
  demande (401 sur `/api/account`). Prompt pour IAnalyze remis.
- Lot 21 : le test `test_result_written_twice` de `test_pgn.py`
  laissait le journal du coeur s'écrire au milieu des points de la
  suite (remarque de l'utilisateur). Il branche maintenant un puits et
  vérifie la ligne. Tests seulement, pas de version.
- Lot 22, décision de l'utilisateur : ces deux lots vont sur `main`
  sans tag ni changement de version, sous `[Unreleased]`, parce que la
  ligne parasite pouvait tromper qui lance la suite. `main` n'est donc
  plus exactement le commit de `v1.0.0`. INSTALL montre désormais ce
  que la suite affiche quand tout va bien (sa remarque : la doc ne le
  disait pas).
- Lot 23, décision de l'utilisateur : une partie non terminée est
  refusée ("le but est d'avoir une analyse pédagogique d'une partie
  complète" ; ce n'est pas un antitriche, un tricheur passe par
  Nibbler). `pgn.load_game` : résultat `1-0`, `0-1`, `1/2-1/2` (balise
  ou après les coups, python-chess les rend dans le même en-tête), ou
  mat ou pat sur l'échiquier ; sinon `UNFINISHED`. La page prévient
  sous la zone (`FINISHED`, `RESULT_TAG` : chess.js rend `*` quand la
  balise dit `1-0` et les coups `*`, d'où la lecture de la balise dans
  le texte). Les parties d'essai portent désormais `1/2-1/2`. Non
  essayé : une vraie partie Lichess en cours. Appelle une 1.1.0 au
  prochain tag.
- Lot 24, correction demandée par l'utilisateur sur le lot 23 : le
  message ne doit pas dire quoi ajouter pour passer ("incitation à la
  triche"), et la page bloque à cet instant, sans lancer d'analyse.
  `UNFINISHED` : "This game is not finished: only a complete game is
  analyzed here." côté serveur comme côté page ; `submit()` relit la
  zone et s'arrête si la partie lue n'est pas finie. Un test interdit
  au message de citer un résultat. Ne plus écrire de consigne de
  contournement dans un refus.
- Trace retrouvée pour lui : le PGN à points isolés (`1.e4 . c6`) vient
  de son message du 29 novembre 2026, 02 h 38 UTC ; origine du texte
  non établie.
- Idées données pour la suite, non décidées : vérificateur dans la
  page (mon conseil), autres sources que Lichess, file d'attente,
  compteur anonyme, sonde de santé, interface en français.

## Lot 25 (3 décembre 2026) : la langue de l'analyse

- Demande de l'utilisateur : il remplaçait "English" par "French" à la
  main dans le prompt. Un champ libre de consignes a été envisagé puis
  écarté par lui, pour l'injection : liste fermée d'une dizaine de
  langues. Ne pas proposer de champ libre qui devienne une consigne.
- `answers.LANGUAGES` : code de deux lettres vers nom anglais, l'anglais
  en tête (défaut), puis Arabic, Chinese, Dutch, French, German,
  Italian, Portuguese, Russian, Spanish (mon choix, à ajuster : une
  ligne ici et une dans `IAW_LANGUAGES` d'`exchange.php`, un test
  compare). La page envoie le code, le prompt reçoit le nom écrit dans
  le code ; un code hors liste est refusé par le coeur.
- Modèles : valeur `{{LANGUAGE}}`, condition `OTHER_LANGUAGE` qui ajoute
  quelques lignes (forme d'adresse, lettres des pièces K Q R B N,
  balises non traduites, "percent"). En anglais le prompt rendu est
  identique à l'octet : 4096 rendus comparés à ceux de HEAD.
- La langue n'est que dans le prompt : ni `context.md`, ni
  `collection.json`. L'archive ne change pas.
- Gardée dans localStorage avec les quatre autres ; une valeur gardée
  que la liste n'offre plus retombe sur le premier choix.
- Non essayé : la réponse d'un vrai LLM dans chaque langue. L'arabe
  (droite à gauche) et le chinois (lignes de 80 caractères sans
  espaces) sont les moins sûrs. À l'utilisateur d'essayer le français.
- Sa seconde phrase ("interagir avec le LLM pour finaliser le PGN")
  n'a pas été précisée : rien de fait là-dessus.
- Captures refaites (form, result ; wait identique).

## Lot 26 (3 décembre 2026) : trois autres choix fermés

- Sa "seconde phrase" du lot 25 voulait dire : les réglages qu'on
  trouve partout et qu'on avait oubliés, la langue n'étant que le
  premier. Pas un dialogue avec un LLM. Retenus par lui sur six
  proposés : forme d'adresse, quantité de commentaires, ton. Écartés :
  camps commentés, longueur des variantes, bilan final (`FINAL
  SUMMARY`, à ne pas confondre avec le PGN annoté : il a cru que je
  proposais de retirer le PGN).
- `answers.CHOICES` : `formality` ("", informal, formal), `commentary`
  (standard, light, detailed), `tone` (friendly, direct) ; le premier
  code est le défaut. Phrases et chiffres dans `FORMALITY_WORDS` et
  `COMMENTED_MOVES`. Seize champs dans `ANSWER_FIELDS`.
- Modèles : conditions `FORMALITY_CHOSEN`, `LIGHT_COMMENTARY`,
  `DETAILED_COMMENTARY`, `DIRECT_TONE` ; valeurs `FORMALITY`,
  `COMMENTED_MOVES`, `OPENING_COMMENTED_MOVES`, `TONE`. La forme
  d'adresse n'existe que sous `OTHER_LANGUAGE` : en anglais elle est
  ignorée, et la page ne la demande pas (`askFormality`).
- Défauts : 8192 rendus comparés à ceux du lot 25, identiques, sauf le
  prompt court hors anglais, dont j'ai reformulé la phrase du lot 25
  sur la forme d'adresse.
- Page : bloc "About the analysis" (langue et les trois listes), les
  huit réponses gardées par le navigateur. Les listes de la page sont
  écrites dans `index.php` ; `TwoSides.test_choices` les compare à
  `CHOICES` et aux chiffres de `COMMENTED_MOVES`.
- Doc : à sa demande, seul le CHANGELOG suit ce lot. README, TECHNICAL
  (qui disent encore treize réponses, cinq gardées, douze conditions)
  et les captures de `docs/images/` sont à reprendre dans un lot de
  doc.
- Non essayé : un vrai LLM avec ces choix.

## Lot 27 (3 décembre 2026) : Lichess, moins de questions

- Remarque de l'utilisateur : avec une adresse Lichess la page posait
  toutes les questions, alors que la partie les renseigne. La page n'a
  jamais lu une partie Lichess (CSP `connect-src 'self'`, le serveur
  télécharge à l'analyse) et ne le fait toujours pas.
- Relevé du jour sur sa partie `Pn6sS0lU`, export public sans jeton :
  Event, Site, Date, Round, White, Black, Result, GameId, UTCDate,
  UTCTime, WhiteElo, BlackElo, WhiteRatingDiff, BlackRatingDiff,
  Variant, TimeControl, ECO, Opening, Termination.
- Règle donnée par l'utilisateur : "tout ce qui est connu dans les
  sources de Lichess n'est pas à demander". Avec l'origine Lichess,
  `askWhatIsMissing` cache noms, cadence de la partie et niveau
  (`#field-rating` : l'Elo de la balise sert, la valeur gardée par le
  navigateur n'est pas envoyée). Le camp est caché si un pseudo est
  donné ou si l'adresse finit par `/white` ou `/black`
  (`SIDE_IN_ADDRESS`, la règle de `side_in_address`). Une question
  cachée n'est pas envoyée.
- Limite acceptée : la page ne lit pas la partie, un pseudo absent de
  la partie laisse le camp inconnu sans qu'elle le voie.
- Relevés du jour sur l'export public (compte `thibault`) :
  correspondance `Zc4deC1n`, `TimeControl "14 days per move"`, cité tel
  quel par le coeur (`time_control_from_tag` ne le lit pas) ; anonyme
  `lNYjP0NR`, `White "Anonymous"`, `WhiteElo "?"`, d'où un niveau
  "unspecified". Un joueur anonyme ne donne son camp que par l'adresse
  ou la question.
- Écarté par lui : écrire les pièces en lettres françaises dans la
  prose des commentaires. Le PGN reste en SAN anglais partout ; c'est
  le lecteur (Scid vs PC) qui traduit la liste des coups.
- Le coder avant son feu vert était une erreur : une phrase qui décrit
  une idée n'est pas une demande.
- Patch livré par-dessus le lot 26, pas encore poussé à ce moment.

## Lot 28 (3 décembre 2026) : commandes [%eval] dans les deux prompts

- Demande de l'utilisateur, pour son fork de Nibbler : les PGN annotés
  s'y ouvraient sans barre d'évaluation, faute de `[%eval]` (les deux
  prompts faisaient retirer ces commandes, rien ne les réécrivait). Le
  patch et sa note de passation viennent d'une autre discussion, sur la
  base du lot 25 : recalés ici sur le lot 27 (fusion à trois voies, un
  conflit dans le prompt court, sur la phrase de `OTHER_LANGUAGE`
  reformulée au lot 26).
- Règle : chaque coup de la ligne principale porte en tête de son
  commentaire `[%eval x]`, la colonne Eval de la section 3 sans le signe
  plus (`#+3` donne `#3`). Aucune pour un coup nul, le coup qui mate
  (`#+0`, `#-0`), une variante, le commentaire d'avant le coup 1, ni
  au-delà des plies évalués (`PARTIAL_COVERAGE`). La portée du joueur
  limite les commentaires, pas les commandes. Les `[%clk]` et `[%eval]`
  d'un site restent retirés des notes gardées.
- Contrainte 4 : le seul `%` permis est celui d'une commande, jamais en
  première colonne. Cas A : chiffres lus par le code dans
  `evaluations.json` (`played.score`), commande écrite avant
  `textwrap.fill(75)`, pas de `set_eval` (il ajoute en fin de
  commentaire, 80 colonnes mesurées dans l'autre discussion), relecture
  par `node.eval()`.
- Modèles et tests seulement : ni Python du paquet, ni PHP, ni archive.
  Deux tests (`test_eval_commands`, `..._stop_with_the_engine`).
  65 536 rendus de chaque modèle : aucune ligne en `%`, tout en ASCII,
  ligne la plus longue 72 et 71 (valeurs réduites à "x").
- Non essayé : un vrai LLM sur aucune des trois routes ; l'affichage
  dans Nibbler et dans Scid vs PC (on ne sait pas si ce dernier montre
  la commande dans le texte du commentaire). La copie à la main
  d'environ 125 nombres (cas B, prompt court) n'a aucun contrôle
  déterministe : un vérificateur manque.
- À décider par lui : le même changement dans IAnalyze ; une case du
  formulaire pour ces commandes ; la doc (TECHNICAL ne parle pas de
  `%eval`).

## Dossier d'échange

`/run/ianalyze-web/` par défaut (`exchange_dir`), décrit en tête de
`worker.py`. Le front PHP du lot 3 doit s'y tenir :

| Chemin | Écrit par | Rôle |
|---|---|---|
| `worker.lock` | worker | flock tenu toute la vie du worker |
| `incoming/request.json` | PHP | l'emplacement unique : la demande |
| `incoming/beat.<id>` | PHP | battement, touché à chaque lecture d'état |
| `incoming/done.<id>` | PHP | accusé : le résultat est récupéré |
| `incoming/gone.<id>` | PHP | départ : la page se ferme pendant l'analyse |
| `incoming/back.<id>` | PHP | retour : la page rechargée le dit (`status.php?back=1`) |
| `jobs/<id>/state.json` | worker, enfant | état lu par PHP |
| `jobs/<id>/*.zip`, `*.prompt.txt` | enfant | résultat lu par PHP |
| `work/<id>/` | worker | entrée de l'enfant, privée |

- Dépôt : PHP écrit la demande complète sous un nom temporaire dans
  `incoming/`, puis `link()` vers `request.json`, puis supprime le
  temporaire. Le lien échoue si l'emplacement est pris : "analyse en
  cours, réessayez". Le worker garde `request.json` jusqu'à la fin de la
  collecte.
- Demande : `{"id", "ip", "pgn_base64" ou "source", "prompt_only",
  "answers"}`. `id` : 32 chiffres hexadécimaux en minuscules, tirés par
  PHP (`random_bytes(16)`). Le PGN part en base64 : il peut ne pas être
  de l'UTF-8, que `json_encode` refuserait. Le worker revalide tout.
- État : `{"status": "running", "phase", "done", "total", "message"}`
  pendant la collecte, puis `{"status": "done", "archive", "prompt"}`
  (`archive` nul en prompt seul), `{"status": "refused", "message"}` ou
  `{"status": "failed"}`. Pas de dossier `jobs/<id>` : identifiant
  inconnu, abandonné ou expiré.
- Entre le dépôt et la première ronde du worker (0,25 s), `jobs/<id>`
  n'existe pas encore : PHP répond "en attente" si `request.json` porte
  cet identifiant.
- L'IP est dans la demande tant qu'elle est servie (en mémoire, /run),
  puis en mémoire du worker tant que le résultat attend. Une nouvelle
  demande de la même IP efface son résultat encore en attente : le front
  doit donc voir la vraie adresse (pas de proxy qui la cache).
- Droits, posés par l'unité du lot 5 : utilisateur système
  `ianalyze-web` (sans home, nologin) et groupe du même nom, que
  `www-data` rejoint. Base 0750, `incoming/` 2770 (seul endroit où PHP
  écrit, fichiers en 0640), `jobs/` 0750, `work/` 0700. Le worker crée
  ces dossiers avec ces modes, et ses fichiers en 0640.
- Le journal du service ne porte ni coup, ni nom, ni identifiant, ni IP.

## Décisions arrêtées

- Tout en anglais dans le dépôt : identifiants, commentaires, messages,
  et les messages de commit (demande de l'utilisateur du 28 novembre
  2026). L'historique d'avant le lot 6b, écrit en français, a été
  réécrit en anglais le 29 novembre 2026 par l'utilisateur, avec un
  script fourni (`git commit-tree` commit par commit, mêmes arbres,
  auteurs, dates et signatures refaites), puis poussé de force : les
  identifiants des commits ont tous changé, le dernier est `ea0a1a5`.
  Nos échanges et ce fichier restent en français.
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
- Navigateur endormi ou planté : sans battement pendant `heartbeat_timeout`
  (180 s), le worker arrête l'analyse et efface tout. Résultat gardé
  `result_ttl` (900 s), délai de garde `job_timeout` (4 h), repos de
  l'explorateur `explorer_rest` (900 s).
- Cible : navigateur de bureau, à la maison. Le mobile est hors
  périmètre.
- La page prévient que l'analyse prend quelques minutes, affiche une
  barre de progression, et dit vrai sur l'onglet (lot 6d) : on peut
  changer d'onglet ou de fenêtre, l'analyse continue ; elle n'est
  arrêtée et effacée que si l'onglet est fermé ou si le navigateur
  l'endort. Ne plus écrire "gardez l'onglet visible" : l'utilisateur a
  attendu un arrêt qui, à raison, n'est pas venu.
- Signal de départ (lot 6d, demande de l'utilisateur : ne pas attendre
  trois minutes après une fermeture). Sur `pagehide`, la page en attente
  envoie son identifiant à `release.php` par `sendBeacon` ; pendant
  l'analyse, `release.php` laisse `gone.<id>` et répond 204 (plus de
  409). Le worker arrête après `leave_grace` (15 s) si aucun battement
  plus récent que la marque n'est venu : un rechargement, qui passe par
  le même événement, revient et annule. Les 180 s restent le filet
  (plantage, réseau, veille). Un ping plus fréquent n'aurait rien
  apporté : il y en a déjà un toutes les 3 s, et c'est le ralentissement
  des onglets cachés qui impose les 180 s. Dans un test, ne jamais
  observer l'arrêt en interrogeant `status.php` : c'est un battement.
  Vérifié dans Chromium du bac à sable seulement ; Firefox et Safari
  pas essayés.
- Le prompt est affiché dans la page, avec un bouton pour le copier, et
  non proposé en fichier. Seul le zip se télécharge.
- Mesure du 28 novembre 2026 sur le Raspberry Pi 4 de développement,
  réglages par défaut : 36 demi-coups en 17 min 13 s, soit environ 29 s
  par demi-coup. chess.deuza.net est une VM louée peu puissante : les
  défauts (profondeur 18, `max_game_plies` 300) se régleront au lot 6
  sur une collecte chronométrée.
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
- Confirmé sur chess.deuza.net le 28 novembre 2026 : l'unité apache2
  porte PrivateTmp=true et KillMode=mixed. L'unité php8.4-fpm n'a aucun
  cloisonnement (ni PrivateTmp ni ProtectSystem) ; le pool `www` tourne
  en www-data:www-data, sur /run/php/php8.4-fpm.sock ; ni `open_basedir`
  ni `disable_functions`. Au lot 5 : www-data rejoint le groupe
  ianalyze-web, puis redémarrage de php8.4-fpm.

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
  brouillon du message de commit : en anglais, sans ligne
  Co-Authored-By. L'utilisateur dépose les deux dans /root/dev/, le
  dossier parent de son dépôt /root/dev/ianalyze-web : les commandes
  livrées se lancent dans le dépôt, sur `../<lot>.patch` et
  `../<lot>.msg`. Il applique, commite à son nom et pousse.
- Avant le lot suivant, vérifie qu'origin/dev contient exactement le
  patch, puis recale-toi dessus.
- CLAUDE.md est le fichier de Claude : il le tient à jour lui-même, à
  chaque lot qui change ce qu'il décrit.
- CHANGELOG.md : <https://keepachangelog.com/en/1.1.0/>, en anglais.
- Versions : <https://semver.org/>. Le code porte la version publiée et
  n'en bouge pas pendant le travail sur dev : tout s'accumule sous Unreleased. Un seul
  bump, à la fusion dans main, annoncé avec sa raison avant d'être
  appliqué. Tant qu'on est en 0.y.z, une rupture ne fait pas monter le
  majeur. La version figure dans `__init__.py`, d'où dérive le
  User-Agent.

## Règles de modification

- Partage des essais : Claude lance tout ce qui tourne dans son bac à
  sable, vrai Stockfish et jeton de session compris. L'utilisateur ne
  valide que ce qui dépend de sa machine : Apache, systemd, les droits,
  un essai final dans le navigateur. Ne lui demande jamais de refaire un
  essai déjà fait, et préviens de la durée de ceux qui lui reviennent.
- Aucun correctif à l'aveugle : reproduis ou démontre le défaut, ou
  demande les logs, la conf et la version.
- Ne supprime aucun code pour "optimiser". Toute suppression nécessaire
  est listée à la fin de la livraison.
- Modification d'un fichier existant : changement ciblé, pas de
  réécriture complète non demandée.
- Chaque ajout de comportement s'accompagne d'un test dans `tests/`.
- La documentation (README, docs/) est le dernier lot, une fois tout
  fonctionnel. Le CHANGELOG et CLAUDE.md suivent chaque lot.
- Les modèles de prompt viennent d'IAnalyze 5.0.1. Depuis le lot 16 le
  fichier complet a perdu sa branche morte (collecte sans réponses) :
  c'est le prompt rendu qui doit rester celui d'IAnalyze, à la ligne
  "Prompt produced by ianalyze-web v{{VERSION}}" près. summary.md garde les
  noms d'options d'IAnalyze (`--min-moves`, `--exhaustive`) : le prompt
  décrit ce fichier, les deux ne doivent pas diverger.

## Vérifications avant livraison

Dans un venv qui porte python-chess : `python3 -m compileall`, `ruff
format --check`, `ruff check`, `flake8 --extend-ignore=E203,W503`,
`mypy --python-executable <venv>/bin/python ianalyze_web tests`, bandit,
codespell, vulture, puis `python3 -m unittest`. Sur `www/` : `php -l` et
`phpcs --standard=PSR12`. Dis lesquels manquent et ne prétends jamais
avoir vérifié ce que tu n'as pas lancé.

Les tests du front (`tests/test_front.py`) lancent `php -S` : ils sont
sautés sans `php` en ligne de commande. Le bac à sable a PHP 8.3, le
serveur PHP 8.4.

Les tests du navigateur (`tests/test_browser.py`, scénarios dans
`tests/browser.cjs`) pilotent Chromium par Playwright devant `php -S`
et un vrai worker : sautés sans node ou sans Playwright, ils tournent
dans le bac à sable, pas sur le serveur. Avec la variable
`IANALYZE_WEB_SCREENSHOTS=<dossier>`, ils y laissent une capture de
chaque vue : à envoyer à l'utilisateur dès que la page change. Sur
`www/app.js` : `node --check` et eslint (`no-undef`, `no-unused-vars`,
`eqeqeq`).

Le code est mis en forme par `ruff format`, 79 colonnes.

Remarques connues et acceptées :

- bandit, cinq remarques : B310 deux fois (urlopen du catalogue et de l'export Lichess,
  adresses fixes en https), B110 une fois (arrêt du moteur en dernier
  recours), B404 et B603 (le worker lance la collecte par subprocess,
  commande fixe, sans shell).
- vulture : `redirect_request`, méthode d'urllib redéfinie ; les champs
  `scope`, `goal` et `comments` d'Answers, lus par getattr.
- phpcs : PSR1.Files.SideEffects sur les six fichiers PHP (les cinq
  scripts d'entrée, qui définissent `IAW_ENTRY` puis agissent, comme
  Staunton, et `lib/exchange.php`, qui se verrouille avant de définir
  ses fonctions) ; une ligne de 128 caractères dans le pied de page
  d'`index.php` (un lien et ses attributs).
- phpstan : pas lancé au lot 3, l'installation par composer a échoué
  dans le bac à sable.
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
