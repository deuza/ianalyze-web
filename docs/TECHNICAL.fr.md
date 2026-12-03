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
- [12. Ce que garantit une version](#12-ce-que-garantit-une-version)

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
| la collecte | `ianalyze_web/collect.py` et les modules qu'il appelle | `ianalyze-web` | tout ce qui se fait pour une partie |

Le front web ne lance jamais le moteur et ne lit jamais le jeton Lichess. Le worker n'écoute jamais le réseau. Les deux ne se rencontrent que dans le dossier d'échange.

## 2. Une analyse, pas à pas

1. La page envoie le formulaire à `submit.php`, qui en contrôle la forme, tire un identifiant et dépose la demande dans l'emplacement unique du dossier d'échange. Un emplacement déjà pris répond "busy".
2. Le worker prend la demande à sa ronde suivante, un quart de seconde plus tard au plus, et lance la collecte dans un processus à elle.
3. La page demande l'état à `status.php` toutes les trois secondes. Chaque question est aussi un battement : le worker arrête et efface une analyse qui n'en donne plus pendant `heartbeat_timeout` secondes. Une page que l'on ferme le dit en partant (`release.php` avec `leaving=1`, envoyé par `navigator.sendBeacon`) : son analyse est arrêtée, ou son résultat effacé, `leave_grace` secondes plus tard, sans attendre un délai plus long.
4. La collecte écrit sa progression, puis son issue. Le worker libère l'emplacement.
5. La page lit le prompt dans la réponse de `status.php`, prend l'archive par `download.php` et la garde en mémoire, puis appelle `release.php` : le worker efface tout à sa ronde suivante.
6. Le navigateur enregistre l'archive. Le résultat n'existe plus que dans la page.

Une demande refusée par la collecte, une partie qui n'en est pas une par exemple, suit le même chemin : son message revient par l'état, la page l'affiche et le fait oublier au serveur.

## 3. Le dossier d'échange

`/run/ianalyze-web` par défaut, le réglage `exchange_dir`. Il vit en mémoire, est créé au démarrage du service et supprimé à son arrêt. Le déplacer demande trois changements qui s'accordent : `exchange_dir` pour le worker, la variable d'environnement `IANALYZE_WEB_EXCHANGE` pour le front, à poser dans le pool de php-fpm, et l'unité, dont le `RuntimeDirectory` est le seul endroit où le worker peut écrire. Cela n'a pas été essayé ailleurs qu'à sa valeur par défaut.

| Chemin | Écrit par | Rôle |
|---|---|---|
| `worker.lock` | worker | verrou tenu toute la vie du worker |
| `incoming/request.json` | front | l'emplacement unique : la demande servie |
| `incoming/beat.<id>` | front | battement, touché à chaque question de la page sur l'état |
| `incoming/done.<id>` | front | la page tient le résultat |
| `incoming/gone.<id>` | front | la page s'en va, quel que soit l'état de son analyse |
| `incoming/back.<id>` | front | la page est revenue, après un rechargement |
| `jobs/<id>/state.json` | worker, collecte | progression, puis issue |
| `jobs/<id>/*.zip`, `*.prompt.txt` | collecte | le résultat |
| `work/<id>/` | worker, collecte | entrée et issue de la collecte, pour le worker seul |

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

Quatre points d'entrée dans `www/`, sans session, sans cookie et sans base de données. Tout répond en JSON, sans cache, sauf l'archive et la réponse vide de `release.php`.

| Fichier | Méthode | Réponses |
|---|---|---|
| `submit.php` | POST | 202 `{"status": "queued", "id"}` ; 503 `busy` avec `Retry-After` ; 503 `unavailable` quand le worker ne tourne pas ; 400 avec un message ; 413 pour un corps plus gros que ce que PHP accepte |
| `status.php` | GET `id`, et `back=1` d'une page rechargée | l'état, `queued` tant que la demande attend encore le worker ; à `done`, le texte du prompt et `archive`, vrai ou faux, jamais un nom de fichier ; 404 `unknown` |
| `download.php` | GET `id` | l'archive ; il n'efface rien ; 404 `unknown` |
| `release.php` | POST `id`, et `leaving=1` d'une page qui s'en va | 204 : sans `leaving`, la page tient le résultat, qui peut être effacé ; avec, la page s'en va. 409 pour un résultat réclamé tant que l'analyse tourne ; 404 `unknown` |

`index.php` est la page. Les points d'entrée lus par GET répondent aussi à HEAD. Tout refus est `{"status": "error", "message"}` : 400 pour un champ ou un identifiant mal formé, 403 pour un dépôt envoyé d'un autre site, 405 pour une autre méthode, 404 pour quoi que ce soit après le nom d'un script.

**Ce que `submit.php` contrôle**, c'est la forme, pas le fond :

- une liste blanche de champs : `pgn` ou `source`, `route` (`zip` ou `prompt`), et les treize réponses d'`ANSWER_FIELDS` dans `ianalyze_web/answers.py`. Un champ inconnu refuse la demande
- des chaînes seulement : `pgn[]=x` fait construire un tableau à PHP, qui est lu comme un champ absent pour la partie, et refusé pour une réponse
- 255 caractères par réponse, en UTF-8 valide, et un PGN de 200 000 octets au plus. Cette dernière borne est une garde large : la vraie, `max_pgn_bytes`, est un réglage que seul le worker lit

La partie et les réponses elles-mêmes sont jugées par la collecte.

**Les dépôts venus d'un autre site** sont refusés, sur leurs en-têtes `Origin` et `Sec-Fetch-Site` : un formulaire ailleurs ne doit pas lancer une analyse ici au nom d'un visiteur. Un client qui n'envoie ni l'un ni l'autre, curl par exemple, est servi. Les trois autres points d'entrée demandent l'identifiant, qui est la clé : qui le connaît peut lire l'analyse, la garder et la lâcher, d'où que vienne la requête.

**Fichiers.** Un chemin n'est jamais construit que depuis un identifiant contrôlé, et les deux noms de fichiers que donne l'état sont comparés à la forme qu'écrit une collecte avant toute lecture. Les fichiers de `lib/` s'arrêtent aussitôt si un point d'entrée n'a pas défini `IAW_ENTRY` : ce verrou ne dépend pas du serveur web.

Le front n'a besoin de rien hors du coeur de PHP : ni mbstring, ni aucune autre extension.

## 5. La page

Trois vues, le formulaire, l'attente et le résultat, une seule visible à la fois. Ni cadriciel ni dépendance, sauf chess.js.

**Ni script ni style en ligne.** Une vue se montre ou se cache par l'attribut `hidden`, et les valeurs venues de PHP voyagent dans des attributs `data-*`. La page tient donc sous une politique de sécurité du contenu sans `unsafe-inline` (section 9).

**chess.js** lit la partie collée, en donne un résumé, et dit quelles questions elle laisse ouvertes : le camp, les noms et la cadence ne sont demandés que si la partie ne les donne pas, et un nom seulement une fois le camp connu, lu dans les balises ou choisi : il va dans la balise de ce camp. C'est un confort et rien de plus. Il refuse des parties que la collecte lit, une partie commentée par un autre site par exemple, et en accepte que la collecte refuse, une partie qui part d'une position : la page laisse envoyer une partie qu'elle n'a pas su lire, et la collecte décide. Un cas est aplani : un résultat écrit deux fois à la fin de la partie, comme le fait chess-mail.com, que les programmes d'échecs usuels lisent, et la collecte aussi. chess.js en lit une copie sans le second ; ce qui est envoyé reste le texte donné.

**Ce que le navigateur garde.** `localStorage` tient les cinq réponses qui ne dépendent pas d'une partie, sous `ianalyze-web.settings`. `sessionStorage` tient l'identifiant de l'analyse en cours, sous `ianalyze-web.job` : un rechargement de la page la reprend. Aucun des deux n'est indispensable.

**Onglets en arrière-plan.** Les navigateurs ralentissent les minuteries d'un onglet caché, jusqu'à un réveil par minute dans Chrome au bout de cinq minutes. Le `heartbeat_timeout` par défaut, 180 secondes, laisse de la marge pour cela : un onglet laissé en arrière-plan garde son analyse, et la page le dit. Seul un onglet fermé, ou que le navigateur endort tout à fait, la perd.

**Ouvrir un fichier.** Le bouton de fichier n'est pas un envoi : il n'a pas d'attribut `name`, et c'est le navigateur qui lit le fichier (UTF-8 quand ses octets le permettent, Windows-1252 sinon, UTF-16 quand une marque d'ordre des octets l'annonce, la marque retirée) et place son texte dans la zone de la partie. Le serveur reçoit le même champ `pgn` que pour une partie collée, sous les mêmes bornes et les mêmes contrôles : rien de nouveau ne lui parvient. Un fichier plus gros que la borne du front est refusé dans la page.

**Onglets fermés.** Sur `pagehide`, une page dont l'analyse est encore sur le serveur, en cours ou finie, envoie son identifiant à `release.php` avec `leaving=1`, qui laisse la marque `gone.<id>`. "Je m'en vais" n'est jamais "je tiens le résultat" : c'est le même point d'entrée sans `leaving`, appelé une fois que la page tient vraiment son résultat, et il laisse `done.<id>`. Un rechargement passe par le même événement : la page revient et le dit avec sa première demande de nouvelles (`back=1`), qui laisse la marque `back.<id>` ; un retour qui n'est pas plus ancien que le départ l'annule. Un simple battement l'annule aussi, pour le cas où le retour serait perdu ou doublé par le départ, mais seulement si le worker le voit plus d'une seconde après la marque : une demande de nouvelles déjà partie quand la page s'est fermée peut être servie après la pose de la marque, et n'est pas une page revenue. Sans l'un ni l'autre après `leave_grace` secondes, l'analyse est arrêtée et effacée, ou son résultat l'est, si elle avait fini entre-temps. Une page qui a son résultat ne demande plus de nouvelles : pour un résultat en attente, seule la marque de retour annule un départ, et un rechargement dont le départ atteint le serveur après son retour perd l'archive si la page ne l'a pas prise dans les `leave_grace` secondes. Les battements restent le filet pour ce qui n'envoie aucun signal : un navigateur qui plante, un réseau qui tombe, une machine qui s'endort.

**Horloges.** Pour le battement et les deux marques, le worker ne lit jamais la date d'un fichier comme une heure. D'une ronde à la suivante, il note que la date du battement ou de la marque a changé, et compte à partir de cette ronde sur sa propre horloge monotone : un saut de l'horloge du système n'arrête pas une analyse, et n'en garde pas une que personne n'attend. Seul le nettoyage des fichiers égarés compare une date à l'heure, et aucune analyse n'en dépend.

**L'icône** est `favicon.svg`, un émoji dessiné par la police du visiteur : la seule image de la page, et la raison du `img-src 'self'` de la politique.

**L'archive** est chargée dans la mémoire de la page, puis remise au navigateur par un clic que fait le script. Le lien reste, pour l'enregistrer de nouveau. Que le navigateur demande où enregistrer le fichier dépend de ses réglages.

**Aucune requête n'attend sans fin.** Le dépôt renonce au bout de 60 secondes, une demande de nouvelles au bout de 30, la prise de l'archive au bout de 120 : la page dit alors que le serveur n'a pas pu être joint, redemande des nouvelles, ou laisse le lien retomber sur `download.php`, le résultat restant sur le serveur pendant `result_ttl`.

**La progression** se dit en coups, comme un joueur les compte ; le serveur compte des demi-coups, et la barre suit les demi-coups.

## 6. Le worker

`python3 -m ianalyze_web worker` sert le dossier d'échange jusqu'à SIGTERM. Une ronde, tous les quarts de seconde :

1. surveiller la collecte en cours : a-t-elle fini, la page est-elle toujours là, a-t-elle duré trop longtemps
2. si aucune n'est en cours, prendre la demande de l'emplacement
3. effacer les résultats que leur page tient, ceux dont la page est partie, et ceux que personne n'est venu chercher

| Délai | Réglage | Défaut | Quand il est écoulé |
|---|---|---|---|
| sans nouvelles de la page | `heartbeat_timeout` | 180 s | la collecte est arrêtée, tout est effacé |
| la page est partie sans revenir | `leave_grace` | 15 s | la collecte est arrêtée, ou son résultat effacé |
| plus longue analyse | `job_timeout` | 4 h | de même : une garde contre un moteur bloqué |
| résultat que sa page ne prend ni ne quitte | `result_ttl` | 900 s | le résultat est effacé |
| Lichess au repos | `explorer_rest` | 900 s | l'explorateur est de nouveau interrogé, et les parties de nouveau téléchargées |

**La collecte tourne dans une session à elle.** Pour l'arrêter, le worker envoie SIGTERM, que la collecte traite en arrêtant son moteur et en retirant ses fichiers partiels. Après `stop_grace` secondes, tout le groupe de processus est tué. Le groupe est tué après chaque collecte de toute façon, contre un moteur qui lui aurait survécu.

**L'issue** revient par un code de retour et un objet JSON sur la sortie standard, que le worker envoie dans un fichier de `work/<id>/` (un tube bloquerait une collecte qui écrit plus qu'il ne contient) : 0 fait, 3 demande refusée, 4 panne du serveur, 143 interrompu.

**Lichess** reçoit deux demandes de ce serveur : les statistiques d'ouverture de son explorateur, et la partie elle-même quand le joueur donne une adresse. Au premier HTTP 429 de l'explorateur, une collecte cesse de l'interroger, sans nouvel essai, et continue sans lui ; à celui de l'export, la partie ne peut pas être obtenue, et la collecte est refusée. Dans les deux cas elle le dit dans son issue, qu'elle aille ensuite au bout, soit refusée, échoue ou soit arrêtée parce que la page est partie. Pendant `explorer_rest` secondes, le worker lance alors les collectes suivantes avec `--no-explorer`, leur résumé disant pourquoi, et refuse aussitôt une partie donnée par son adresse, en demandant son PGN à la place. Deux parties ne sont jamais non plus téléchargées à moins de `pause` secondes d'écart, la même pause qu'entre deux requêtes à l'explorateur : un formulaire ouvert à tous ne doit pas faire marteler Lichess par ce serveur. Un HTTP 401, un jeton refusé, arrête la collecte : la page dit que le serveur n'a pas pu finir l'analyse, et le journal dit pourquoi.

**Le verrou** est tenu par le processus, pas par un fichier : un second worker sur le même dossier refuse de démarrer, et aucun verrou périmé n'est jamais à retirer à la main.

**Au démarrage et à l'arrêt**, le worker vide le dossier d'échange.

**Le journal.** Le worker et ses collectes n'écrivent jamais un coup, un nom, un identifiant ni une adresse sur la sortie d'erreur, que systemd envoie au journal. Le journal d'une collecte nomme les coups et les joueurs : il va dans le fichier d'état, pour la page de ce joueur seul.

## 7. La collecte

`ianalyze_web/` lit une partie, interroge l'explorateur, fait tourner le moteur, puis écrit le résumé, l'archive et le prompt. Il n'analyse rien lui-même : il rassemble.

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

Deux pannes sont distinguées : `Refusal`, dont le message est destiné au joueur et affiché dans la page, et `ServiceError`, destiné à l'administrateur et écrit au journal. Un prompt qui ne peut pas être écrit fait échouer toute la collecte.

### La partie et ses contrôles

**Les réponses** viennent du formulaire, toutes à la fois. Un champ vide est une valeur par défaut. Les réglages viennent du serveur, jamais du joueur.

**Une partie Lichess** est donnée par son adresse ou par son identifiant, exactement 8 ou 12 caractères alphanumériques. Une adresse doit viser lichess.org et porter l'identifiant en tête de son chemin, ou après `/game/`, `/embed/game/`, `/embed/` ou `/game/export/` ; `https://lichess.org/game/<identifiant>` est la forme que Lichess écrit dans la balise Site de ses parties. Une adresse qui finit par `/white` ou `/black` donne le camp du joueur quand ni les balises ni les réponses ne le donnent. Un autre hôte, ou une autre page du site (étude, analyse, problèmes), est refusé sans que rien soit envoyé à Lichess. La partie est téléchargée depuis `https://lichess.org/game/export/<identifiant>`, qui ne demande aucun jeton.

**Un PGN** doit contenir une seule partie d'échecs standard, depuis la position initiale : plusieurs parties, ou une balise FEN, sont refusées. Il doit aussi être terminé : son résultat, lu par python-chess dans la balise Result ou après les coups, est `1-0`, `0-1` ou `1/2-1/2`, ou sa dernière position est un mat ou un pat. Une partie dont le résultat est `*` est refusée, collée ou prise chez Lichess : l'analyse sert à apprendre d'une partie complète. Dès que chess.js lit une telle partie, la page le dit sous la zone et ne l'envoie pas : aucune analyse n'est lancée. Ni la page ni le serveur ne disent ce qui ferait passer la partie. Le serveur décide toujours pour une demande qui ne vient pas de la page. Un résultat répété à la fin du texte n'est pas une seconde partie. Une partie collée s'appelle `game` dans le nom de l'archive, et sa source se lit `pasted PGN`.

La notation est contrôlée avant que python-chess lise la partie, parce que python-chess ne refuse rien : il saute sans rien dire ce qu'il ne connaît pas. Les coups doivent être écrits en notation anglaise, K, Q, R, B, N : dans une autre langue, "Cf3" serait lu "f3", et l'analyse porterait sur une autre partie. Admis hors des commentaires : les balises, seules sur leur ligne et avant les coups, les numéros de coups, les coups, des points seuls entre eux (`1.e4 . c6`), le coup nul `--`, les NAG, les signes d'annotation, les parenthèses des variantes et le résultat. Refusés, avec le premier mot qui n'a pas été compris : un commentaire ou une variante jamais refermés, du texte libre hors des accolades, une ligne de balise mal formée, un coup nul joué en échec. Un coup illégal est refusé aussi, et nommé : python-chess cesserait de lire à cet endroit, et la partie serait analysée tronquée.

**Le camp du joueur** vient des pseudos comparés aux balises White et Black, sinon de la réponse, sinon de l'adresse. Un nom donné pour le joueur ou pour l'adversaire remplit une balise vide, jamais une balise qui porte déjà un nom ; la partie est alors réécrite avec ses nouvelles balises.

### L'explorateur

Une requête par demi-coup, vers `https://explorer.lichess.org/lichess` ou `https://explorer.lichess.org/masters` selon `database`. La position est donnée par les coups joués depuis le début (`play`, en notation UCI), avec `moves=256` et `topGames=0` ; la base `lichess` reçoit aussi `variant=standard`, `speeds`, `ratings`, `since=2017-01` et `recentGames=0`. Chaque requête porte l'en-tête d'agent `ianalyze-web/<version> (+https://github.com/deuza/ianalyze-web)` et le jeton, dans l'en-tête Authorization. Chaque réponse est gardée telle quelle dans `explorer/NNN-<uci>.json` : c'est la réponse sur la position d'avant ce coup.

La collecte attend `pause` secondes entre deux requêtes. Elle interroge la position d'avant chaque coup, ce qui donne le rang et la fréquence du coup réellement joué, et s'arrête, dans cet ordre de test :

1. sur une erreur HTTP, une réponse inutilisable ou une position absente de la base
2. sur un échantillon plus petit que `min_games`
3. sur une sortie de théorie, hors des `min_moves` premiers coups
4. au plafond de `max_plies`, ou à la fin de la partie

Avec `exhaustive`, seuls le premier et le dernier s'appliquent.

Un coup nul arrête aussi l'interrogation. Quoi qui l'arrête, la collecte continue : le tableau de l'explorateur s'arrête là, et le moteur évalue toute la partie. Seul un HTTP 401, un jeton refusé, arrête tout.

**Sortie de théorie.** Un coup est rare quand il est joué dans moins de `min_frequency` pour cent des parties de la position. Un coup rare est une sortie de théorie s'il mène à une position absente du catalogue d'ouvertures ; s'il reste dans une ligne que le catalogue connaît, ce n'en est pas une. La première sortie est toujours notée.

**Le catalogue** vient des cinq fichiers `a.tsv` à `e.tsv` du dépôt [lichess-org/chess-openings](https://github.com/lichess-org/chess-openings), récupérés sans jeton. `install-catalog` rejoue chaque ligne avec python-chess et écrit l'index `catalog.tsv` sous un nom temporaire, puis le renomme : une collecte lancée pendant une mise à jour lit l'ancien index ou le nouveau, jamais un mélange. Une position est identifiée par son EPD. Le catalogue compte aussi les positions intermédiaires des lignes nommées. Il dit "connu", jamais "bon". Un index absent, abîmé ou tronqué arrête la collecte.

### Le moteur

Stockfish est piloté par le protocole UCI, à travers python-chess. Il est lancé deux fois : avant la collecte, pour lire les bornes qu'il annonce pour `Threads`, `Hash` et `MultiPV`, afin qu'une valeur hors bornes soit refusée tout de suite ; puis pour l'analyse, chaque position jusqu'à `depth`. Si le coup joué n'est pas parmi les meilleurs coups, une seconde recherche, restreinte à ce coup, lui donne une évaluation.

- **L'évaluation** est donnée du point de vue des Blancs, en pions : `+0.35`. Un mat se lit `#+2`, les Blancs matent en deux coups, ou `#-1`. Il est compté après le coup joué.
- **La perte** est ce que le coup joué perd par rapport au premier choix du moteur, en centipions, du point de vue du camp au trait. **La catégorie** la suit : imprécision à partir de 50, erreur à partir de 100, gaffe à partir de 300.
- **Une perte négative** n'est pas une faute : le coup joué, évalué à part, ressort légèrement au-dessus du premier, et les deux se valent.
- **Les mats** ne sont pas comptés en centipions : un coup qui manque un mat ou en concède un porte la perte "mate" et la catégorie "blunder".
- **W/D/L** donne les chances de gain, de nulle et de perte des Blancs selon le modèle de Stockfish, en pourcentages entiers dont la somme fait 100 : une tendance, pas une probabilité entre joueurs humains.
- **Un coup nul** n'est pas évalué : sa ligne garde les meilleurs coups de la position.

Avec plusieurs fils, deux analyses de la même position ne donnent pas exactement les mêmes chiffres : deux collectes de la même partie peuvent différer de quelques centipions.

### L'archive

`analysis-<label>-<YYYYMMDD-HHMMSS>.zip`, le label étant `game` pour une partie collée ou l'identifiant Lichess. Elle est écrite sous un nom temporaire, vérifiée, puis renommée : une archive présente sous son nom final est complète. Le prompt, `analysis-<label>-<YYYYMMDD-HHMMSS>.prompt.txt`, est écrit à côté, pas dedans.

| Fichier | Contenu |
|---|---|
| `summary.md` | le résumé, que l'analyste lit en premier |
| `game.pgn` | la partie, en UTF-8, ses balises complétées au besoin |
| `game-original.pgn` | le texte donné, quand des balises ont été complétées |
| `context.md` | les réponses du joueur |
| `explorer/NNN-<uci>.json` | une réponse brute par demi-coup interrogé ; absent quand l'explorateur n'a pas été interrogé |
| `stockfish/evaluations.json` | les évaluations complètes du moteur, variantes entières |
| `collection.json` | les paramètres exacts de la collecte, sans le jeton |

**`summary.md`**, section par section :

| Section | Contenu |
|---|---|
| Analysis instructions | `context.md`, les réponses du joueur |
| 1. Headers and moves of the game | en-têtes, ligne principale, repères de phase (roques, dames, entrée en finale) |
| 2. Explorer of the ... database, exit from theory | filtres, seuils, tableau, première sortie ; ou la raison pour laquelle l'explorateur n'a pas été interrogé, "disabled in the configuration of the server" ou "left alone after an HTTP 429 of Lichess" |
| 3. Stockfish evaluations | une ligne par demi-coup : coup joué, évaluation, W/D/L, perte, catégorie, les trois meilleurs coups |
| 3a. Principal variations of the engine | les variantes, coupées à `pv_length` demi-coups |
| 3b. Mistakes and blunders by side | avec le FEN de chaque position |
| 4. Positions with an unusable sample | là où la base ne dit plus rien, ou le demi-coup d'un coup nul |
| 5. Raw data of the archive | le contenu du zip, et l'encodage du PGN s'il a été converti |

Sous le tableau de la section 3, une ligne "Result and final evaluation contradict each other" apparaît quand le camp déclaré vainqueur est nettement moins bien après le dernier coup, d'au moins 300 centipions : la partie ne s'est pas décidée sur l'échiquier, et l'analyste doit le dire.

`summary.md` et le prompt nomment certains réglages sous la forme d'options de ligne de commande, `--min-moves` ou `--stockfish-moves` par exemple : chacun est le réglage du même nom, avec des tirets bas, dans le fichier de réglages. Le prompt décrit ce fichier mot pour mot, et les deux ne doivent pas diverger.

**`collection.json`** porte les réglages de la collecte sous leurs noms, plus ces clés :

| Clé | Contenu |
|---|---|
| `source` | `pasted PGN`, ou l'adresse ou l'identifiant Lichess donné |
| `usernames` | les pseudos donnés par le joueur |
| `prompt_only` | vrai pour la voie du prompt court |
| `no_explorer` | vrai quand l'explorateur est désactivé dans les réglages |
| `token_present` | vrai si un jeton a été lu. Le jeton lui-même n'apparaît jamais |
| `catalog_used` | la description du catalogue : date, nombre de lignes et de positions |
| `side` | le camp du joueur, d'où il vient, et les balises complétées |
| `context_collected` | toujours vrai ici : les réponses viennent avec la demande |
| `pgn_encoding`, `pgn_remarks` | comment le PGN a été décodé |
| `prompt_written` | le nom du prompt |

De chaque chemin du serveur, le fichier du jeton, le catalogue et le moteur, il ne porte que le dernier composant, et `summary.md` nomme le moteur de la même façon : le joueur apprend quel moteur a tourné, pas où le serveur le range.

**`stockfish/evaluations.json`** est une liste, un objet par demi-coup : `ply`, `move_number`, `side_to_move`, `fen` (la position d'avant le coup), `played`, `best` (les meilleurs coups, dans l'ordre), `cp_loss` et `category`. `played` et chaque élément de `best` portent `san`, `uci`, `score`, `value_for_side` (centipions du point de vue du camp au trait, un mat en n coups valant 100000 - n), `depth`, `pv_san`, `pv_uci` et `wdl` (pour mille). Pour un coup nul, `played` porte `not_evaluated`.

### Les modèles de prompt

`ianalyze_web/templates/prompt-template.txt` donne le prompt qui accompagne l'archive, `prompt-only-template.txt` le prompt court qui porte lui-même la partie et le tableau du moteur. Une ligne qui commence par `#!` est une directive, jamais copiée : `#! note` pour une remarque, `#! if NOM`, `#! else` et `#! end` pour une partie gardée ou écartée, qui peuvent s'imbriquer. Une valeur s'écrit entre doubles accolades, `{{DEPTH}}`. Les modèles ne connaissent que les douze conditions qu'ils testent et les valeurs listées à côté, `PROMPT_CONDITIONS` et `PROMPT_VALUES` dans `ianalyze_web/template.py` : un nom inconnu arrête la collecte avant qu'elle commence, et un test vérifie qu'aucune condition n'est connue sans être employée.

**La langue de l'analyse** est la seule réponse du joueur que le prompt remet à l'IA comme une consigne : les autres réponses voyagent comme des données, auxquelles le prompt dit à l'IA de ne pas obéir. Ce n'est donc pas un texte libre. La page envoie un code de deux lettres, `parse_answers` le cherche dans `LANGUAGES` (`ianalyze_web/answers.py`), et le prompt reçoit le nom anglais écrit dans ce fichier, jamais ce que la demande portait : un code hors de la liste refuse la demande. La même liste est dans `www/lib/exchange.php` pour la page, et un test compare les deux. Pour ajouter une langue, ajoutez sa ligne dans les deux. Le prompt lui-même reste en anglais ; pour une autre langue il gagne quelques lignes (`OTHER_LANGUAGE`) : la forme d'adresse, les lettres des pièces, qui restent K Q R B N, les balises, qui ne sont pas traduites. En anglais le prompt est, à l'octet près, ce qu'il était avant que le choix existe. La langue n'est écrite que dans le prompt : l'archive d'une partie est la même dans toutes les langues.

## 8. Réglages

`/etc/ianalyze-web/ianalyze-web.ini`, au format INI, lu par le worker et par chaque collecte. Un fichier, une section ou une clef absents gardent la valeur par défaut. Une section ou une clef inconnue, ou une valeur hors bornes, arrêtent le worker : une faute de frappe dans le nom d'un réglage ne doit pas laisser son défaut en vigueur sans un mot. Le worker lit le fichier à son démarrage, chaque collecte au sien : redémarrez le worker après un changement, pour que les deux lisent la même chose. Un fichier rendu faux entre-temps fait échouer chaque analyse, son motif au journal.

```bash
cd /opt/ianalyze-web/app && ../venv/bin/python -m ianalyze_web check-config
```

La commande lit le fichier, puis dit si le moteur est là et répond dans ses bornes et, quand l'explorateur est activé, si le jeton et le catalogue sont lisibles : une ligne chacun, et un code de retour 1 s'il manque quelque chose. Une collecte fait les mêmes contrôles avant de commencer, mais la page dit seulement au joueur que le serveur n'a pas pu finir l'analyse.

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

**En-têtes**, posés par la configuration du serveur sur tout ce qui est sous `/ianalyze/` : `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, et la politique de sécurité du contenu :

```text
default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self';
connect-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'
```

La page charge ses propres scripts, sa propre feuille de style et sa propre icône, parle à ses propres points d'entrée, et rien d'autre : ni script en ligne, ni style en ligne, ni cadre. Avec nginx, une page d'erreur que le bloc `server` renvoie ailleurs par `error_page` part sans ces en-têtes.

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
- ne redémarre pas sans fin sur un fichier de réglages faux : cinq essais en une minute, `StartLimitBurst` et `StartLimitIntervalSec`, puis l'unité reste en échec. Une fois les réglages corrigés, `systemctl reset-failed ianalyze-web` oublie le compte et `systemctl start ianalyze-web` la relance

`RestrictSUIDSGID` est laissé de côté exprès : le worker pose le bit setgid sur `incoming/`.

**Ce que peut faire un abuseur.** Le formulaire est public, et une analyse coûte du temps de processeur et des requêtes à Lichess sous le jeton du serveur. Un visiteur peut tenir l'emplacement unique occupé en envoyant des parties l'une après l'autre. Les bornes sont `max_game_plies`, `job_timeout`, l'emplacement unique, la pause entre deux parties téléchargées chez Lichess, et l'arrêt au premier HTTP 429. Rien n'est gardé sur les visiteurs qui permettrait davantage : l'adresse d'une requête reste dans la demande tant qu'elle est servie, en mémoire (`/run`), puis dans la mémoire du worker tant que son résultat attend, pour effacer le résultat précédent de la même adresse.

**L'adresse du visiteur** est celle que PHP voit. Elle n'entre pas dans l'identifiant, qui est aléatoire : elle sert seulement à ne garder qu'un résultat en attente par visiteur, un nouveau dépôt effaçant le résultat que la même adresse n'avait pas encore pris. Derrière un proxy inverse ou un CDN, chaque visiteur a l'adresse du proxy, et le dépôt de l'un efface le résultat en attente d'un autre. La page prend son résultat en une seconde, la gêne est donc faible, mais le remède coûte deux lignes : le serveur web prend l'adresse dans l'en-tête que pose le proxy, avec `mod_remoteip` sous Apache (`RemoteIPHeader X-Forwarded-For` et `RemoteIPInternalProxy` suivi de l'adresse du proxy) ou avec `set_real_ip_from` et `real_ip_header` sous nginx. Essayé avec nginx 1.24.0 en proxy, devant Apache 2.4.58 puis devant nginx : sans ces lignes le résultat du premier visiteur est effacé par le dépôt du second, avec elles il est gardé. N'y nommez qu'un proxy que vous tenez ou auquel vous vous fiez : un en-tête accepté de n'importe qui laisse un visiteur choisir l'adresse sous laquelle il est compté. Un identifiant apparaît dans le journal d'accès du serveur web, dans l'adresse de `status.php` et de `download.php`, tant que le serveur garde un tel journal : il ne nomme aucune partie, et n'ouvre plus rien une fois l'analyse effacée.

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
| `test_browser.py` | la page pilotée dans Chromium, aussi sous la politique de sécurité du contenu | `php`, node et Playwright |
| `test_deploy.py` | les fichiers de `deploy/` et les documents face au code | |

Les tests qui demandent un outil sont sautés sans lui. Toute la suite passe sur Ubuntu 24.04 avec Python 3.13, PHP 8.3 et Chromium, et sur Debian 13 avec Python 3.13 et PHP 8.4, où les tests du navigateur sont sautés. La politique de sécurité du contenu a une seule source : les tests du navigateur la lisent dans la configuration Apache, et un autre test vérifie que celle de nginx porte la même.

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
Sur `www/app.js` : `node --check`, et eslint avec les règles `no-undef`, `no-unused-vars` et `eqeqeq`, ses globales étant celles d'un navigateur ; aucun fichier de configuration n'est gardé dans le dépôt.\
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

## 12. Ce que garantit une version

À partir de la 1.0.0, les numéros veulent dire ce que dit le [versionnage sémantique](https://semver.org/) : un changement qui casse ce qui est listé ici prend une nouvelle version majeure, un ajout qui ne casse rien une mineure, un correctif un patch.

Ce sur quoi une installation et ses utilisateurs peuvent compter :

| Quoi | Où c'est décrit |
|---|---|
| l'adresse de la page, `/ianalyze/`, sous les deux configurations de serveur | [deploy/INSTALL.fr.md](../deploy/INSTALL.fr.md) |
| la disposition d'une installation : les dossiers, le nom du service, de son utilisateur et de son groupe | [deploy/INSTALL.fr.md](../deploy/INSTALL.fr.md) |
| le fichier de réglages : ses sections, les noms de ses réglages et ce que chacun veut dire | section 8, [deploy/ianalyze-web.ini](../deploy/ianalyze-web.ini) |
| les commandes `worker`, `check-config` et `install-catalog`, et les options de `deploy/uninstall.sh` | sections 6 et 8, [deploy/INSTALL.fr.md](../deploy/INSTALL.fr.md) |
| l'archive : les noms de ses fichiers, les clés de `collection.json` et de `stockfish/evaluations.json`, les sections de `summary.md` | section 7 |
| les deux voies, une archive avec son prompt ou un prompt court seul, et les questions du formulaire | le README |

Une version mineure peut ajouter un réglage dont la valeur par défaut ne change rien, un fichier ou une clé à l'archive, une question au formulaire. Elle peut aussi changer la valeur par défaut d'un réglage, et le dit dans le CHANGELOG.

Ce qui est interne, et peut changer à n'importe quelle version : le dossier d'échange et ses marques, les points d'entrée du front web et ce qu'ils répondent, auxquels seule la page de la même version parle, la commande `collect`, les modules Python, la formulation des prompts, de la page et des messages, et les tests.

Une mise à jour qui demande plus que `git pull` et un redémarrage, une configuration ou une unité à recopier, est dite dans le CHANGELOG sous la version qui la demande.
