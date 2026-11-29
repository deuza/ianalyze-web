# IAnalyze-web : documentation technique

English version: [TECHNICAL.md](TECHNICAL.md)

Le [README](../README.fr.md) suffit pour utiliser la page et savoir ce que demande une installation. [deploy/INSTALL.fr.md](../deploy/INSTALL.fr.md) donne l'installation, une commande à la fois.

Ce document va plus loin. Il s'adresse à qui veut comprendre comment la page, le front web et le worker s'articulent, durcir ou déplacer une installation, ou reprendre le code.

## Sommaire

- [1. Les parties](#1-les-parties)
- [2. Une analyse, pas à pas](#2-une-analyse-pas-à-pas)
- [3. Le dossier d'échange](#3-le-dossier-déchange)
- [4. Le front web](#4-le-front-web)
- [5. La page](#5-la-page)
- [6. Le worker](#6-le-worker)
- [7. La collecte](#7-la-collecte)
- [8. Réglages](#8-réglages)
- [9. Durcissement](#9-durcissement)
- [10. Tests](#10-tests)
- [11. Reprendre le projet](#11-reprendre-le-projet)

## 1. Les parties

```text
navigateur              serveur web + php-fpm          worker (systemd)
----------              ---------------------          ----------------
index.php, app.js  -->  submit.php   --écrit--->  /run/ianalyze-web/incoming/
                        status.php   <--lit-----  /run/ianalyze-web/jobs/<id>/
                        download.php                     |
                        release.php                      v
                                                  python3 -m ianalyze_web collect
                                                  (un processus par partie : Stockfish,
                                                   explorateur Lichess, archive, prompt)
```

| Partie | Où | Tourne sous | Rôle |
|---|---|---|---|
| la page | `www/index.php`, `app.js`, `style.css` | le navigateur | le formulaire, l'attente, le résultat |
| le front web | `www/*.php`, `www/lib/` | l'utilisateur de php-fpm | dépose la demande, lit l'état et le résultat |
| le worker | `ianalyze_web/worker.py` | `ianalyze-web` | prend la demande, lance la collecte, la surveille, efface |
| la collecte | `ianalyze_web/collect.py` et les modules qu'il appelle | `ianalyze-web` | ce que fait IAnalyze pour une partie |

Le front web ne lance jamais le moteur et ne lit jamais le jeton Lichess. Le worker n'écoute jamais le réseau. Les deux ne se rencontrent que dans le dossier d'échange.

## 2. Une analyse, pas à pas

1. La page envoie le formulaire à `submit.php`, qui en contrôle la forme, tire un identifiant et dépose la demande dans l'emplacement unique du dossier d'échange. Un emplacement déjà pris répond "busy".
2. Le worker prend la demande à sa ronde suivante, un quart de seconde plus tard au plus, et lance la collecte dans un processus à elle.
3. La page demande l'état à `status.php` toutes les trois secondes. Chaque question est aussi un battement : le worker arrête et efface une analyse qui n'en donne plus pendant `heartbeat_timeout` secondes. Une page que l'on ferme le dit en partant (`release.php`, envoyé par `navigator.sendBeacon`) : son analyse est arrêtée `leave_grace` secondes plus tard, sans attendre que les battements s'épuisent.
4. La collecte écrit sa progression, puis son issue. Le worker libère l'emplacement.
5. La page lit le prompt dans la réponse de `status.php`, prend l'archive par `download.php` et la garde en mémoire, puis appelle `release.php` : le worker efface tout à sa ronde suivante.
6. Le navigateur enregistre l'archive. Le résultat n'existe plus que dans la page.

Une demande refusée par la collecte, une partie qui n'en est pas une par exemple, suit le même chemin : son message revient par l'état, la page l'affiche et le fait oublier au serveur.

## 3. Le dossier d'échange

`/run/ianalyze-web` par défaut, le réglage `exchange_dir`. Il vit en mémoire, est créé au démarrage du service et supprimé à son arrêt.

| Chemin | Écrit par | Rôle |
|---|---|---|
| `worker.lock` | worker | verrou tenu toute la vie du worker |
| `incoming/request.json` | front | l'emplacement unique : la demande servie |
| `incoming/beat.<id>` | front | battement, touché à chaque question de la page sur l'état |
| `incoming/done.<id>` | front | la page a récupéré le résultat |
| `incoming/gone.<id>` | front | la page s'en va pendant l'analyse |
| `incoming/back.<id>` | front | la page est revenue, après un rechargement |
| `jobs/<id>/state.json` | worker, collecte | progression, puis issue |
| `jobs/<id>/*.zip`, `*.prompt.txt` | collecte | le résultat |
| `work/<id>/` | worker | entrée de la collecte, pour le worker seul |

**L'emplacement.** Le front écrit la demande entière sous un nom temporaire, puis la lie à `request.json` : le lien échoue si l'emplacement est pris. Le worker ne lit donc jamais une demande à moitié écrite, et deux dépôts au même instant ne peuvent pas gagner tous les deux. Le worker laisse `request.json` en place jusqu'à la fin de la collecte : c'est ce qui fait que la machine sert une partie à la fois, sans file d'attente.

**La demande** est un objet JSON : `id`, `ip`, `pgn_base64` ou `source`, `prompt_only`, `answers`. L'identifiant fait 32 chiffres hexadécimaux, tirés par le front avec `random_bytes(16)` : c'est la seule clef de l'état et du résultat. Le PGN voyage en base64, parce qu'il peut ne pas être de l'UTF-8, que JSON ne sait pas porter. Le worker recontrôle tout : liste blanche des clefs, forme de l'identifiant, taille, et fichier régulier ouvert sans suivre un lien symbolique.

**L'état** est un objet JSON, dont le `status` est l'un de :

| `status` | Autres clefs | |
|---|---|---|
| `running` | `phase`, `done`, `total`, `message` | `phase` vaut `starting`, `explorer` ou `stockfish` |
| `done` | `archive`, `prompt` | noms de fichiers ; `archive` est nul sur la route du prompt seul |
| `refused` | `message` | la demande du joueur ; le message lui est destiné |
| `failed` | | le serveur ; la raison est dans le journal du service |

Pas de dossier `jobs/<id>` veut dire pas d'analyse : mauvais identifiant, analyse abandonnée, résultat expiré ou récupéré.

**Droits.** Le dossier appartient à l'utilisateur et au groupe `ianalyze-web`. L'utilisateur de php-fpm rejoint ce groupe : c'est son seul gain.

| Chemin | Mode | Le front peut |
|---|---|---|
| `/run/ianalyze-web/` | 0750 | entrer |
| `incoming/` | 2770 | écrire : le seul endroit |
| `jobs/`, `jobs/<id>/` | 0750 | lire |
| `work/` | 0700 | rien |
| `worker.lock` | 0600 | rien |

Le bit setgid de `incoming/` donne le groupe `ianalyze-web` aux fichiers que le front y crée, en mode 0640 : le worker les lit par son groupe.

## 4. Le front web

Quatre points d'entrée dans `www/`, sans session, sans cookie et sans base de données. Tout répond en JSON, sans cache, sauf l'archive.

| Fichier | Méthode | Réponses |
|---|---|---|
| `submit.php` | POST | 202 `{"status": "queued", "id"}` ; 503 `busy` avec `Retry-After` ; 503 `unavailable` quand le worker ne tourne pas ; 400 avec un message |
| `status.php` | GET `id`, et `back=1` d'une page rechargée | l'état, `queued` tant que la demande attend encore le worker ; à `done`, le texte du prompt et `archive`, vrai ou faux, jamais un nom de fichier ; 404 `unknown` |
| `download.php` | GET `id` | l'archive ; il n'efface rien |
| `release.php` | POST `id` | 204 : le résultat peut être effacé ou, tant que l'analyse tourne, la page s'en va ; 404 `unknown` |

`index.php` est la page. Les points d'entrée lus par GET répondent aussi à HEAD.

**Ce que `submit.php` contrôle**, c'est la forme, pas le fond :

- une liste blanche de champs : `pgn` ou `source`, `route` (`zip` ou `prompt`), et les douze réponses d'`ANSWER_FIELDS` dans `ianalyze_web/answers.py`. Un champ inconnu refuse la demande
- des chaînes seulement : `pgn[]=x` fait construire un tableau à PHP, qui est lu comme un champ absent pour la partie, et refusé pour une réponse
- 255 caractères par réponse, en UTF-8 valide, et un PGN de 200 000 octets au plus. Cette dernière borne est une garde large : la vraie, `max_pgn_bytes`, est un réglage que seul le worker lit

La partie et les réponses elles-mêmes sont jugées par la collecte.

**Les requêtes venues d'un autre site** sont refusées, sur leurs en-têtes `Origin` et `Sec-Fetch-Site` : un formulaire ailleurs ne doit pas lancer une analyse ici au nom d'un visiteur. Un client qui n'envoie ni l'un ni l'autre, curl par exemple, est servi.

**Fichiers.** Un chemin n'est jamais construit que depuis un identifiant contrôlé, et les deux noms de fichiers que donne l'état sont comparés à la forme qu'écrit une collecte avant toute lecture. Les fichiers de `lib/` s'arrêtent aussitôt si un point d'entrée n'a pas défini `IAW_ENTRY` : ce verrou ne dépend pas du serveur web.

Le front n'a besoin de rien hors du coeur de PHP : ni mbstring, ni aucune autre extension.

## 5. La page

Trois vues, le formulaire, l'attente et le résultat, une seule visible à la fois. Ni cadriciel ni dépendance, sauf chess.js.

**Ni script ni style en ligne.** Une vue se montre ou se cache par l'attribut `hidden`, et les valeurs venues de PHP voyagent dans des attributs `data-*`. La page tient donc sous une politique de sécurité du contenu sans `unsafe-inline` (section 9).

**chess.js** lit la partie collée, en donne un résumé, et dit quelles questions elle laisse ouvertes : le camp, les noms et la cadence ne sont demandés que si la partie ne les donne pas. C'est un confort et rien de plus. Il refuse des parties que la collecte lit, une partie commentée par un autre site par exemple, et en accepte que la collecte refuse, une partie qui part d'une position : la page laisse envoyer une partie qu'elle n'a pas su lire, et la collecte décide.

**Ce que le navigateur garde.** `localStorage` tient les quatre réponses qui ne dépendent pas d'une partie, sous `ianalyze-web.settings`. `sessionStorage` tient l'identifiant de l'analyse en cours, sous `ianalyze-web.job` : un rechargement de la page la reprend. Aucun des deux n'est indispensable.

**Onglets en arrière-plan.** Les navigateurs ralentissent les minuteries d'un onglet caché, jusqu'à un réveil par minute dans Chrome au bout de cinq minutes. Le `heartbeat_timeout` par défaut, 180 secondes, laisse de la marge pour cela : un onglet laissé en arrière-plan garde son analyse, et la page le dit. Seul un onglet fermé, ou que le navigateur endort tout à fait, la perd.

**Ouvrir un fichier.** Le bouton de fichier n'est pas un envoi : il n'a pas d'attribut `name`, et c'est le navigateur qui lit le fichier (UTF-8 quand ses octets le permettent, Windows-1252 sinon, marque d'ordre des octets retirée) et place son texte dans la zone de la partie. Le serveur reçoit le même champ `pgn` que pour une partie collée, sous les mêmes bornes et les mêmes contrôles : rien de nouveau ne lui parvient. Un fichier plus gros que la borne du front est refusé dans la page.

**Onglets fermés.** Sur `pagehide`, une page qui attend une analyse envoie son identifiant à `release.php`, qui laisse la marque `gone.<id>`. Un rechargement passe par le même événement : la page revient et le dit avec sa première demande de nouvelles (`back=1`), qui laisse la marque `back.<id>` ; un retour qui n'est pas plus ancien que le départ l'annule. Un simple battement l'annule aussi, pour le cas où le retour serait perdu ou doublé par le départ, mais seulement si le worker le voit plus d'une seconde après la marque : une demande de nouvelles déjà partie quand la page s'est fermée peut être servie après la pose de la marque, et n'est pas une page revenue. Sans l'un ni l'autre après `leave_grace` secondes, l'analyse est arrêtée et effacée. Les battements restent le filet pour ce qui n'envoie aucun signal : un navigateur qui plante, un réseau qui tombe, une machine qui s'endort.

**Horloges.** Pour le battement et les deux marques, le worker ne lit jamais la date d'un fichier comme une heure. D'une ronde à la suivante, il note que la date du battement ou de la marque a changé, et compte à partir de cette ronde sur sa propre horloge monotone : un saut de l'horloge du système n'arrête pas une analyse, et n'en garde pas une que personne n'attend. Seul le nettoyage des fichiers égarés compare une date à l'heure, et aucune analyse n'en dépend.

**L'icône** est `favicon.svg`, un émoji dessiné par la police du visiteur : la seule image de la page, et la raison du `img-src 'self'` de la politique.

**L'archive** est chargée dans la mémoire de la page, puis remise au navigateur par un clic que fait le script. Le lien reste, pour l'enregistrer de nouveau. Que le navigateur demande où enregistrer le fichier dépend de ses réglages.

## 6. Le worker

`python3 -m ianalyze_web worker` sert le dossier d'échange jusqu'à SIGTERM. Une ronde, tous les quarts de seconde :

1. surveiller la collecte en cours : a-t-elle fini, la page est-elle toujours là, a-t-elle duré trop longtemps
2. si aucune n'est en cours, prendre la demande de l'emplacement
3. effacer les résultats récupérés, et ceux que personne n'est venu chercher

| Délai | Réglage | Défaut | Quand il est écoulé |
|---|---|---|---|
| sans nouvelles de la page | `heartbeat_timeout` | 180 s | la collecte est arrêtée, tout est effacé |
| la page est partie sans revenir | `leave_grace` | 15 s | la collecte est arrêtée, tout est effacé |
| plus longue analyse | `job_timeout` | 4 h | de même : une garde contre un moteur bloqué |
| résultat non récupéré | `result_ttl` | 900 s | le résultat est effacé |
| explorateur au repos | `explorer_rest` | 900 s | les collectes suivantes interrogent de nouveau l'explorateur |

**La collecte tourne dans une session à elle.** Pour l'arrêter, le worker envoie SIGTERM, que la collecte traite en arrêtant son moteur et en retirant ses fichiers partiels. Après `stop_grace` secondes, tout le groupe de processus est tué. Le groupe est tué après chaque collecte de toute façon, contre un moteur qui lui aurait survécu.

**L'issue** revient par un code de retour et un objet JSON sur la sortie standard, que le worker envoie dans un fichier de `work/<id>/` (un tube bloquerait une collecte qui écrit plus qu'il ne contient) : 0 fait, 3 demande refusée, 4 panne du serveur, 143 interrompu.

**L'explorateur.** Une collecte cesse de l'interroger au premier HTTP 429, sans nouvel essai, et le dit dans son issue, qu'elle aille ensuite au bout, échoue ou soit arrêtée parce que la page est partie. Le worker lance alors les collectes suivantes avec `--no-explorer` pendant `explorer_rest` secondes. Un HTTP 401, un jeton refusé, arrête la collecte : la page dit que le serveur n'a pas pu finir l'analyse, et le journal dit pourquoi.

**Le verrou** est tenu par le processus, pas par un fichier : un second worker sur le même dossier refuse de démarrer, et aucun verrou périmé n'est jamais à retirer à la main.

**Au démarrage et à l'arrêt**, le worker vide le dossier d'échange.

**Le journal.** Le worker et ses collectes n'écrivent jamais un coup, un nom, un identifiant ni une adresse sur la sortie d'erreur, que systemd envoie au journal. Le journal d'une collecte nomme les coups et les joueurs : il va dans le fichier d'état, pour la page de ce joueur seul.

## 7. La collecte

`ianalyze_web/`, c'est `ianalyze.py`, version 5.0.1 d'IAnalyze, découpé en modules une fois pour toutes. Les deux dépôts ne se suivent pas.

| Module | Contenu |
|---|---|
| `text.py` | décodage des octets, nettoyage, écriture atomique, expurgation du jeton |
| `source.py` | adresse ou identifiant Lichess, téléchargement du PGN |
| `pgn.py` | contrôle lexical et lecture de la partie |
| `timecontrol.py` | cadences |
| `answers.py` | réponses du joueur en données, camp, en-têtes, `context.md` |
| `config.py` | réglages du serveur et leurs bornes |
| `template.py` | modèles de prompt, dans `templates/` |
| `catalog.py` | catalogue d'ouvertures |
| `explorer.py` | jeton, client et collecte de l'explorateur |
| `engine.py` | Stockfish |
| `summary.py` | `summary.md`, tableau du prompt court |
| `archive.py` | zip vérifié |
| `collect.py` | `collect()`, toute la collecte en une fonction |
| `progress.py` | lignes de journal et étapes, envoyées à un puits choisi par l'appelant |
| `worker.py`, `__main__.py` | le worker, la ligne de commande |

Ce que contiennent les fichiers de l'archive, comment la partie est contrôlée, comment l'explorateur est interrogé et comment s'écrit un modèle de prompt est décrit dans la documentation technique d'[IAnalyze](https://github.com/deuza/IAnalyze) : rien de cela n'a changé.

**Ce qui diffère d'IAnalyze :**

- Les réponses viennent d'un formulaire, toutes à la fois : il n'y a ni terminal, ni fichier de réglages du joueur, ni question reposée. Un champ vide est une valeur par défaut, comme l'était la touche Entrée.
- Les réglages viennent du serveur, jamais du joueur.
- Une partie collée s'appelle `game` dans le nom de l'archive, et sa source se lit `pasted PGN`.
- L'explorateur n'est pas interrogé une seconde fois après un HTTP 429.
- L'adresse `https://lichess.org/game/<identifiant>`, celle que Lichess écrit dans la balise Site de ses parties, est acceptée. Une adresse qui finit par `/white` ou `/black` donne le camp du joueur quand ni les balises ni les réponses ne le font.
- Des points seuls entre les coups, `1.e4 . c6`, sont acceptés, comme python-chess les lit.
- Un prompt qui ne peut pas être écrit fait échouer toute la collecte.
- Le prompt dit "Prompt produced by ianalyze-web". `summary.md` garde les noms d'options d'IAnalyze, `--min-moves` par exemple : le prompt décrit ce fichier, et les deux ne doivent pas diverger.
- Deux pannes sont distinguées : `Refusal`, dont le message est destiné au joueur, et `ServiceError`, destiné à l'administrateur.

`verify-analysis.py`, le vérificateur d'IAnalyze, ne fait pas partie de ce dépôt.

## 8. Réglages

`/etc/ianalyze-web/ianalyze-web.ini`, au format INI, lu par le worker et par chaque collecte. Un fichier, une section ou une clef absents gardent la valeur par défaut. Une section ou une clef inconnue, ou une valeur hors bornes, arrêtent le worker : une faute de frappe dans le nom d'un réglage ne doit pas laisser son défaut en vigueur sans un mot.

```bash
cd /opt/ianalyze-web/app && ../venv/bin/python -m ianalyze_web check-config
```

[deploy/ianalyze-web.ini](../deploy/ianalyze-web.ini) liste chaque réglage, avec son défaut et son rôle. Les sections :

| Section | Réglages |
|---|---|
| `[engine]` | `stockfish`, `depth` (1 à 60), `multipv`, `threads`, `hash`, `pv_length`, `stockfish_moves` |
| `[explorer]` | `enabled`, `database`, `speeds`, `ratings`, `token_file`, `catalog`, `min_games`, `min_frequency`, `exhaustive`, `min_moves`, `max_plies`, `pause` (2 au moins), `timeout` |
| `[limits]` | `max_pgn_bytes`, `max_game_plies` |
| `[worker]` | `exchange_dir`, `heartbeat_timeout`, `job_timeout`, `result_ttl`, `explorer_rest`, `stop_grace`, `leave_grace` |

Les valeurs de `threads`, `hash` et `multipv` sont aussi contrôlées auprès du moteur, qui annonce ses bornes, avant chaque collecte.

**Le jeton** vit dans un fichier qui ne contient rien d'autre, propriété d'`ianalyze-web`, en mode 600. Il n'est envoyé qu'à l'explorateur, dans l'en-tête Authorization, et n'apparaît ni dans le journal ni dans une archive.

**Le catalogue** d'ouvertures s'installe, et se met à jour, par :

```bash
cd /opt/ianalyze-web/app && ../venv/bin/python -m ianalyze_web install-catalog
```

## 9. Durcissement

**Ce que sert le serveur web.** Seulement `www/`, par un alias : ni le dossier `.git`, ni le paquet Python, ni les tests, ni les réglages ne sont dessous. `www/lib/` est refusé par le serveur, et verrouillé par le code.

**En-têtes**, posés par la configuration du serveur sur tout ce qui est sous `/ianalyze-web/` : `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, et la politique de sécurité du contenu. Avec nginx, une page d'erreur que le bloc `server` renvoie ailleurs par `error_page` part sans eux :

```text
default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self';
connect-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'
```

La page charge ses propres scripts, sa propre feuille de style et sa propre icône, parle à ses propres points d'entrée, et rien d'autre : ni script en ligne, ni style en ligne, ni cadre.

**Deux configurations** sont fournies dans `deploy/`, avec la même politique :

| Fichier | Essayée sur |
|---|---|
| `apache2/ianalyze-web.conf` | Apache 2.4.58 avec php-fpm 8.3, puis en service sur l'Apache 2.4 de Debian 13 avec php-fpm 8.4 |
| `nginx/ianalyze-web.conf` | nginx 1.24.0 avec php-fpm 8.3 |

Les deux ont été essayées de la même façon : ce qui est servi et ce qui est refusé, en-tête par en-tête, puis la page pilotée dans un navigateur du dépôt au résultat, à travers le serveur, php-fpm et un worker sous son propre utilisateur.

La taille d'une requête est bornée par PHP, `post_max_size` d'abord, puis `submit.php`. `LimitRequestBody` a été essayé dans la configuration Apache et laissé de côté : devant php-fpm, Apache 2.4.58 ne l'appliquait pas.

**Le worker** tourne sous un utilisateur système sans dossier personnel et sans shell. Son unité, `deploy/systemd/ianalyze-web.service` :

- n'écrit que dans son dossier d'exécution : `ProtectSystem=strict`, `ProtectHome`, `PrivateTmp`, `PrivateDevices`
- ne gagne rien : `NoNewPrivileges`, un `CapabilityBoundingSet` vide, `SystemCallFilter=@system-service`
- n'atteint que le réseau : `RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX`
- emporte son moteur à l'arrêt : `KillMode=control-group`

`RestrictSUIDSGID` est laissé de côté exprès : le worker pose le bit setgid sur `incoming/`.

**Ce que peut faire un abuseur.** Le formulaire est public, et une analyse coûte du temps de processeur et des requêtes à Lichess sous le jeton du serveur. Un visiteur peut tenir l'emplacement unique occupé en envoyant des parties l'une après l'autre. Les bornes sont `max_game_plies`, `job_timeout`, l'emplacement unique, et l'arrêt au premier HTTP 429. Rien n'est gardé sur les visiteurs qui permettrait davantage : l'adresse d'une requête ne reste que dans la mémoire du worker, pour effacer le résultat précédent de la même adresse.

## 10. Tests

```bash
cd /opt/ianalyze-web/app && ../venv/bin/python -m unittest
```

La suite a besoin de python-chess, d'où l'environnement virtuel. Elle n'emploie ni le réseau, ni un jeton, ni Stockfish : un faux moteur UCI et un faux explorateur les remplacent.

| Fichier | Ce qu'il couvre | Demande |
|---|---|---|
| `test_pgn.py`, `test_answers.py`, `test_config.py`, `test_template.py` | la partie, les réponses, les réglages, les modèles | |
| `test_collect.py` | une collecte entière, ses refus et ses pannes | |
| `test_sigterm.py` | l'arrêt sur SIGTERM, pendant le moteur et pendant une pause | |
| `test_worker.py` | l'emplacement, les délais, l'effacement, le verrou | |
| `test_front.py` | les points d'entrée et la page, devant un vrai worker | `php` en ligne de commande |
| `test_browser.py` | la page pilotée dans Chromium, aussi sous la politique de sécurité du contenu | node et Playwright |
| `test_deploy.py` | les fichiers de `deploy/` et les documents face au code | |

Les tests qui demandent un outil sont sautés sans lui. Toute la suite passe sur Ubuntu 24.04 avec PHP 8.3 et Chromium, et sur Debian 13 avec Python 3.13 et PHP 8.4, où les tests du navigateur sont sautés. La politique de sécurité du contenu a une seule source : les tests du navigateur la lisent dans la configuration Apache, et un autre test vérifie que celle de nginx porte la même.

**Les tests navigateur** sont ceux de `test_browser.py` : ils pilotent la page dans Chromium, par [Playwright](https://playwright.dev/docs/intro), devant `php -S` et un vrai worker muni du faux moteur. Leur place est sur une machine de développement, pas sur le serveur. Node.js vient de Debian :

```bash
apt install nodejs npm
```

Playwright va dans le dossier qui contient le clone, pas dans le clone : node cherche ses modules dans les dossiers parents, et rien ne s'ajoute au dépôt. Depuis ce dossier, en root, puisque la seconde commande fait installer par apt les bibliothèques dont Chromium a besoin :

```bash
npm install playwright@1.63.0
```

```bash
npx playwright install --with-deps chromium
```

Puis les tests, depuis le clone, dont l'environnement virtuel est supposé dans `venv/` :

```bash
cd ianalyze-web && venv/bin/python -m unittest tests.test_browser
```

Avec `IANALYZE_WEB_SCREENSHOTS`, ils laissent une capture de chaque vue dans le dossier nommé : celles de `docs/images/` en viennent.

```bash
IANALYZE_WEB_SCREENSHOTS=/tmp/shots venv/bin/python -m unittest tests.test_browser
```

Playwright compte Debian 13 sur x86-64 et arm64 parmi ses systèmes, et son site demande Node.js 22 ou plus récent, là où Debian 13 livre le 20.19 ; le paquet de la version 1.63.0 déclare encore Node.js 20 ou plus récent. Avec ce Node.js 20.19.2 et Playwright 1.63.0, ils passent sur Ubuntu 24.04, x86-64 ; un Playwright plus récent peut le refuser, d'où la version dans la commande. Ces étapes n'ont pas été jouées sur Debian 13 même.

## 11. Reprendre le projet

**Conventions**

- Tout est en anglais : identifiants, commentaires, messages, messages de commit.
- Pas de tiret cadratin, pas de guillemets chevrons, pas d'émoji dans les scripts. Le coeur du pied de page est la marque de l'auteur, et le détective de son icône s'écrit en références numériques.
- Le README, ce document et `deploy/INSTALL.md` ont une version française, `.fr.md`, sur le même plan, tenue à jour dans le même changement. Le CHANGELOG est en anglais seul.
- Python est mis en forme par `ruff format`, 79 colonnes. `pyproject.toml` ne porte que les réglages de cet outil (longueur de ligne, Python 3.13 pour cible, une règle ignorée) : il ne construit rien, le paquet s'utilise depuis le dépôt, et le serveur n'en a pas besoin.
- Tout changement de comportement vient avec un test.
- Aucun code n'est retiré pour "optimiser" : un retrait nécessaire se dit dans le commit.

**Contrôles avant un commit**

Sur le Python : `python3 -m compileall`, `ruff format --check`, `ruff check`, `flake8 --extend-ignore=E203,W503`, `mypy`, `bandit`, `codespell`, `vulture`. `mypy` doit voir python-chess : `mypy --python-executable <venv>/bin/python ianalyze_web tests`.\
Sur le PHP : `php -l` et `phpcs --standard=PSR12`.\
Sur `www/app.js` : `node --check` et eslint.\
Puis la suite.

Quelques remarques sont connues et acceptées :

- `bandit` : B310 deux fois, les téléchargements du catalogue et d'une partie Lichess, depuis des adresses https fixes ; B110 une fois, l'arrêt du moteur en dernier recours ; B404 et B603, le worker lance la collecte par `subprocess`, avec une commande fixe et sans shell
- `vulture` : `redirect_request`, une méthode d'urllib redéfinie, et trois champs d'`Answers` lus par `getattr`
- `phpcs` : PSR1.Files.SideEffects sur les points d'entrée, qui définissent `IAW_ENTRY` puis agissent
- `codespell` : "inexistant", un nom de fichier cité en exemple, et "nd", le suffixe de "2nd"

**Changer chess.js** : le fichier de `www/assets/`, l'import de `www/chess-module.js`, et la somme de contrôle épinglée dans `tests/test_front.py`.

**Branches et versions**

- Le travail se fait sur la branche `dev` ; `main` ne reçoit que les versions publiées.
- Les versions suivent le [versionnage sémantique](https://semver.org/), le CHANGELOG suit [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) : entre deux fusions, tout va sous Unreleased.
- La version vit dans `ianalyze_web/__init__.py`, d'où dérive le User-Agent envoyé à Lichess.
