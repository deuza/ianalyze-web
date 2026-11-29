[![License: CC0](https://img.shields.io/badge/license-CC0_1.0-lightgrey.svg?style=plastic)](https://creativecommons.org/publicdomain/zero/1.0/)
![Hack The Planet](https://img.shields.io/badge/hack-the--planet-black?style=plastic&logo=Debian&logoColor=white)
![Built With Love](https://img.shields.io/badge/built%20with-%E2%9D%A4%20by%20DeuZa-red?style=plastic)

![GitHub release](https://img.shields.io/github/v/release/deuza/ianalyze-web?label=release&style=plastic)
[![GitHub last commit](https://img.shields.io/github/last-commit/deuza/ianalyze-web?style=plastic)](https://github.com/deuza/ianalyze-web/commits/main)
![GitHub commit activity](https://img.shields.io/github/commit-activity/t/deuza/ianalyze-web?style=plastic)
![GitHub code size in bytes](https://img.shields.io/github/languages/code-size/deuza/ianalyze-web?style=plastic)

# IAnalyze-web

English version: [README.md](README.md)

IAnalyze-web est une page web qui prépare l'analyse d'une de vos parties d'échecs par un LLM *(appelé l'analyste dans la suite de ce document)*, Claude avant tout.

Vous collez une partie, ou donnez l'adresse d'une partie Lichess, et vous répondez à quelques questions. Le serveur rassemble les chiffres : l'évaluation Stockfish de chaque coup, avec le meilleur coup et sa suite derrière chaque coup faible, les statistiques de l'explorateur Lichess et les noms des ouvertures.\
Vous les recevez dans une archive zip, avec le prompt qui l'accompagne, ou dans un prompt court seul.

![Le formulaire : la partie, les questions, le choix de ce que vous recevez](docs/images/form.png)

Vous collez le prompt dans une nouvelle conversation avec Claude, vous joignez le fichier zip, et vous récupérez votre partie, annotée coup par coup, et un bilan de vos erreurs.\
Le LLM explique, il ne calcule pas : les évaluations viennent de Stockfish, la théorie vient de l'explorateur et du catalogue.

*La page ne produit aucune analyse : elle donne à l'analyste des chiffres fiables, et le prompt l'oblige à s'y tenir.*

Ce que le serveur contrôle, interroge et écrit est décrit fichier par fichier dans [docs/TECHNICAL.fr.md](docs/TECHNICAL.fr.md).

La page, ses messages, l'archive et le prompt sont en anglais, et l'analyse est demandée en anglais.

## Sommaire

- [1. Utiliser la page](#1-utiliser-la-page)
  - [La partie](#la-partie)
  - [Les questions](#les-questions)
  - [L'attente](#lattente)
  - [Ce que vous recevez](#ce-que-vous-recevez)
- [2. Choisir un LLM](#2-choisir-un-llm)
- [3. Ce qui reste sur le serveur](#3-ce-qui-reste-sur-le-serveur)
- [4. Installation](#4-installation)
- [5. Réglages](#5-réglages)
- [6. Pour aller plus loin](#6-pour-aller-plus-loin)
- [Licences](#licences)

---

## 1. Utiliser la page

La page est faite pour un navigateur de bureau, avec JavaScript. Rien n'est à installer de votre côté, et aucun compte n'est demandé.

### La partie

Deux façons de la donner :

- **Paste a PGN** : une seule partie, terminée, aux échecs classiques, depuis la position initiale, en notation anglaise (K, Q, R, B, N). La page la lit aussitôt et la résume en une ligne : `MyUsername - Opponent, 1/2-1/2, 5 moves`. Au lieu de coller, vous pouvez ouvrir un fichier `.pgn` par le bouton placé sous la zone : votre navigateur le lit et y place son texte, comme si vous l'aviez collé.
- **Lichess game** : son adresse, `https://lichess.org/AbCdEfGh` ou `https://lichess.org/game/AbCdEfGh`, ou son identifiant de 8 ou 12 caractères. Une adresse qui finit par `/white` ou `/black` dit aussi quel camp vous aviez.

**Seule une partie terminée est analysée** : la page sert à apprendre d'une partie complète, pas à aider dans une partie encore en cours. Une partie est terminée quand elle le dit, par son résultat, `1-0`, `0-1` ou `1/2-1/2`, dans sa balise Result ou après son dernier coup, ou quand elle finit par un mat ou un pat. Si votre partie est finie et que son texte ne le dit pas, écrivez le résultat à la fin des coups.

Le résumé sous le PGN est un confort, pas un verdict : le serveur relit la partie, avec ses propres règles, et a le dernier mot dans les deux sens. Une partie que la page n'arrive pas à lire peut quand même être envoyée.

### Les questions

Toutes sont facultatives : un champ vide garde sa valeur par défaut, affichée en gris.

| About you | |
|---|---|
| Your usernames | vos noms de joueur, séparés par des virgules : ils disent quel camp vous aviez |
| Your rating | points Elo approximatifs, de 100 à 3500 |
| Your usual time control | `15+10`, `14 days`, `10 moves in 50 days`, `5 days + 36 hours` |
| Annotator of the final PGN | laissé vide, l'analyste se nomme lui-même |

Ces quatre réponses ne dépendent pas d'une partie : elles sont gardées dans votre navigateur pour la suivante, jamais sur le serveur. Un lien les fait oublier et vide le formulaire.

| About this game | |
|---|---|
| Scope | les N premiers coups, ou toute la partie |
| What you want to understand | avec vos mots ; laissé ouvert par défaut |
| Particular context | zeitnot, fatigue, ouverture inconnue, adversaire particulier |
| Other comments to include in the final PGN | avec vos mots ; aucun par défaut |

Le camp que vous aviez, votre nom, celui de votre adversaire et la cadence de la partie ne sont demandés que si la partie ne les donne pas. Un nom est demandé une fois le camp connu : il va dans la balise de ce camp.

### L'attente

![L'attente : la barre de progression et la dernière ligne du journal](docs/images/wait.png)

Une analyse prend de quelques secondes à quelques minutes, davantage sur une machine lente : cela dépend de la longueur de la partie et du serveur. La page montre le coup que Stockfish évalue et une estimation du temps restant.

**Gardez l'onglet ouvert.** Vous pouvez passer à un autre onglet ou à une autre fenêtre pendant ce temps : l'analyse continue. Le serveur ne travaille que pour une page qui continue à demander des nouvelles : si vous fermez l'onglet, l'analyse est arrêtée et effacée en quelques secondes ; si le navigateur l'endort, au bout de trois minutes.

Le serveur fait une analyse à la fois. Si une autre est en cours, la page vous dit de réessayer dans quelques minutes : il n'y a pas de file d'attente.

### Ce que vous recevez

![Le résultat : le prompt, à copier, et l'archive](docs/images/result.png)

Deux routes, choisies dans le formulaire :

- **An archive and its prompt**, pour Claude : le fichier zip est remis à votre navigateur comme un téléchargement, et le prompt s'affiche avec un bouton pour le copier. Vous collez le prompt dans une conversation et joignez l'archive.
- **A short prompt alone**, pour tout autre LLM : il porte la partie et les évaluations, et se colle tel quel, sans pièce jointe.

Dans les deux cas, l'analyste rend votre partie annotée coup par coup, en PGN : une partie faite pour apprendre, à ouvrir dans [Scid vs. PC](https://scidvspc.sourceforge.net/) ou dans tout autre programme d'échecs.

À partir de ce moment le résultat n'existe plus que dans la page : copiez le prompt, et vérifiez que l'archive est enregistrée, avant de la fermer ou de la recharger.

Ce que contient l'archive est décrit dans [docs/TECHNICAL.fr.md](docs/TECHNICAL.fr.md), section 7.

## 2. Choisir un LLM

**Prenez Claude** : ce conseil vient des essais de l'auteur, sur de vraies parties. Les autres LLM n'ont été essayés que sur leurs offres gratuites.

| Route | Ce qu'il faut au LLM | Dans les essais |
|---|---|---|
| An archive and its prompt | ouvrir un fichier zip, exécuter du code, rendre un fichier | seul Claude a tiré plein parti de l'archive : à chaque fois, il a rendu une partie annotée qui passait tous les contrôles |
| A short prompt alone | une simple conversation | la solution de repli pour les autres LLM, qui s'en sortent plutôt bien |

**Fiez-vous aux chiffres, vérifiez les récits.** Quel que soit le LLM, les chiffres qu'il cite viennent de Stockfish et de l'explorateur, pas de lui. Ses récits, c'est autre chose : un LLM peut poser une pièce sur la mauvaise case dans une phrase. Posez l'échiquier et rejouez ce qu'il vous raconte.

## 3. Ce qui reste sur le serveur

Rien.

- La partie, les réponses et le résultat vivent en mémoire (`/run`), jamais sur un disque, et seulement le temps nécessaire.
- La page prend le résultat dès que l'analyse est finie, et le fait effacer aussitôt par le serveur.
- Une analyse dont la page est fermée est arrêtée et effacée en quelques secondes, et son résultat aussi si elle venait de finir ; une analyse dont la page ne demande plus de nouvelles sans un mot, un navigateur planté ou endormi, au bout de trois minutes.
- Un résultat que sa page ne prend ni ne quitte est effacé au bout de 15 minutes (`result_ttl`).
- Le journal du service ne nomme ni un coup, ni un joueur, ni une adresse.
- Ni compte, ni cookie, ni session, ni base de données.

Ce que le serveur web écrit lui-même dans son journal d'accès, une adresse et une heure pour chaque requête, le regarde : la partie n'en fait jamais partie.

## 4. Installation

Pour un serveur Debian 13 (Trixie) qui fait déjà tourner Apache, ou nginx, avec php-fpm. Elle a aussi été essayée sur Ubuntu 24.04, avec Python 3.13, où toute sa suite de tests passe ; rien d'autre n'est visé. Les étapes, une commande à la fois, sont dans [deploy/INSTALL.fr.md](deploy/INSTALL.fr.md) ; la page est ensuite servie sous `/ianalyze/`. [deploy/uninstall.sh](deploy/uninstall.sh) les défait.

Ce qu'il faut :

- Python 3.13, celui de Trixie, et [python-chess](https://python-chess.readthedocs.io/en/latest/) dans un environnement virtuel dédié : Debian ne l'empaquette pas
- **Stockfish**, sans lequel rien n'est analysé : chaque chiffre d'une analyse est une de ses évaluations. `apt install stockfish`
- PHP 8 par php-fpm, sans aucune extension
- **Un jeton Lichess**, vivement conseillé : les statistiques d'ouverture, donc le coup où la partie quitte la théorie, viennent de l'explorateur de [Lichess](https://lichess.org/), qui ne répond qu'avec un jeton. Il est gratuit : un compte sur Lichess, lui-même gratuit, puis un jeton créé sans cocher aucune permission. Seul le serveur le détient ; les joueurs n'ont besoin d'aucun compte. Sans jeton, mettez `enabled = no` dans les réglages : l'analyse se fait sur le moteur seul

Ce que l'installation met en place :

| Quoi | Où |
|---|---|
| le dépôt, dont le serveur web ne sert que `www/` | `/opt/ianalyze-web/app` |
| l'environnement virtuel | `/opt/ianalyze-web/venv` |
| les réglages et le jeton | `/etc/ianalyze-web/` |
| le catalogue d'ouvertures | `/var/lib/ianalyze-web/` |
| le worker, un service systemd sous un utilisateur à lui | `ianalyze-web.service` |

Le serveur web ne lance jamais le moteur et ne lit jamais le jeton : il dépose une demande, et le worker fait le reste.

## 5. Réglages

Ils vivent dans `/etc/ianalyze-web/ianalyze-web.ini`, et aucun ne vient jamais du joueur. [deploy/ianalyze-web.ini](deploy/ianalyze-web.ini) les liste tous, à leur valeur par défaut. Ceux qu'une machine réclame en premier :

| Réglage | Défaut | |
|---|---|---|
| `depth` | 18 | profondeur de recherche de Stockfish : la durée d'une analyse croît très vite avec elle |
| `threads` | le nombre de processeurs | fils du moteur |
| `max_game_plies` | 300 | plus longue partie acceptée, en demi-coups |
| `heartbeat_timeout` | 180 | secondes sans nouvelles de la page avant l'arrêt d'une analyse |
| `enabled` | yes | `no` saute les statistiques d'ouverture, et dispense du jeton |

Après un changement :

```bash
systemctl restart ianalyze-web
```

## 6. Pour aller plus loin

- [deploy/INSTALL.fr.md](deploy/INSTALL.fr.md) : l'installation, pas à pas, pour Apache et pour nginx
- [docs/TECHNICAL.fr.md](docs/TECHNICAL.fr.md) : le fonctionnement, l'échange entre le front web et le worker, le durcissement, les tests, et la reprise du code
- [CHANGELOG.md](CHANGELOG.md) : l'historique des versions, en anglais
- Pour les curieux : [IAnalyze](https://github.com/deuza/IAnalyze), l'outil en ligne de commande qui a servi de preuve de concept. C'est un outil à part entière ; son vérificateur, `verify-analysis.py`, lit telle quelle une archive faite ici

## Licences

- Catalogue des ouvertures de Lichess (chess-openings) : CC0. Il est téléchargé à l'installation, pas distribué avec ce dépôt.
- python-chess, installé dans l'environnement virtuel : GPL-3.0-or-later.
- Stockfish, installé par votre système : GPL-3.0.
- chess.js 1.4.0, de Jeff Hlywa, distribué dans `www/assets/` : BSD-2-Clause. Sa licence est dans son code.
- Tout le reste de ce dépôt est sous licence [CC0](LICENSE) : faites-en ce que vous voulez :)

[![CC0](https://mirrors.creativecommons.org/presskit/buttons/88x31/svg/cc-zero.svg)](https://creativecommons.org/publicdomain/zero/1.0/)

<p align="center">With ❤️ by <a href="https://github.com/deuza">DeuZa</a></p>
