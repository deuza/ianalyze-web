# Installer ianalyze-web

English version: [INSTALL.md](INSTALL.md)

Pour un serveur Debian 13 (Trixie) qui fait déjà tourner Apache, ou
nginx, avec php-fpm. Tout se fait en root. Ce document ne couvre que
l'installation : le fonctionnement est dans
[docs/TECHNICAL.fr.md](../docs/TECHNICAL.fr.md).

Où vivent les choses :

| Quoi | Où |
|---|---|
| le dépôt | `/opt/ianalyze-web/app` |
| l'environnement virtuel Python | `/opt/ianalyze-web/venv` |
| les réglages et le jeton Lichess | `/etc/ianalyze-web/` |
| le catalogue d'ouvertures | `/var/lib/ianalyze-web/` |
| le dossier d'échange | `/run/ianalyze-web/`, créé par systemd |

Le serveur web ne sert que `/opt/ianalyze-web/app/www`, sous
`/ianalyze`.

## 1. Paquets

```bash
apt install git python3-venv stockfish
```

python-chess n'est pas empaqueté par Debian : il va dans un
environnement virtuel dédié, à l'étape 3.

## 2. L'utilisateur du worker

Un utilisateur système sans dossier personnel et sans shell. Lui seul
lance Stockfish et lit le jeton.

```bash
adduser --system --group --no-create-home ianalyze-web
```

## 3. Le dépôt et son environnement virtuel

```bash
git clone https://github.com/deuza/ianalyze-web /opt/ianalyze-web/app
```

```bash
python3 -m venv /opt/ianalyze-web/venv
```

```bash
/opt/ianalyze-web/venv/bin/pip install chess
```

## 4. Réglages et jeton

```bash
install -d -o root -g ianalyze-web -m 750 /etc/ianalyze-web
```

```bash
install -o root -g ianalyze-web -m 640 /opt/ianalyze-web/app/deploy/ianalyze-web.ini /etc/ianalyze-web/
```

Tous les réglages de ce fichier sont en commentaire, à leur valeur par
défaut : modifiez ce que la machine réclame, la profondeur et les fils
d'abord.

Les statistiques d'ouverture viennent de l'explorateur de Lichess, qui
ne répond qu'avec un jeton. Prenez-en un : il est gratuit, comme le
compte Lichess qu'il demande, et se crée sans cocher aucune permission.
Créez-le pour cette application seule, sur
<https://lichess.org/account/oauth/token>, une fois connecté à Lichess.
Seul le serveur le détient : les joueurs n'ont besoin d'aucun compte.

Le fichier du jeton appartient au worker, et ne contient que le jeton,
sans `LICHESS_TOKEN=` et sans guillemets.

Si vous n'en voulez vraiment pas, laissez le fichier vide et mettez
`enabled = no` sous `[explorer]` dans les réglages : l'analyse se fait
sur le moteur seul, sans les statistiques d'ouverture, et le catalogue
de l'étape 5 est inutile, seul son contrôle sert. Avec `enabled = yes` et un fichier vide, chaque analyse échoue.

```bash
install -o ianalyze-web -g ianalyze-web -m 600 /dev/null /etc/ianalyze-web/lichess_token
```

```bash
vi /etc/ianalyze-web/lichess_token
```

## 5. Le catalogue d'ouvertures

La commande télécharge cinq fichiers du dépôt de Lichess sur GitHub et
écrit `/var/lib/ianalyze-web/catalog.tsv`. Relancez-la pour mettre le
catalogue à jour.

```bash
cd /opt/ianalyze-web/app && ../venv/bin/python -m ianalyze_web install-catalog
```

Contrôlez ensuite l'ensemble : les réglages, le moteur, le jeton et le catalogue.

```bash
cd /opt/ianalyze-web/app && ../venv/bin/python -m ianalyze_web check-config
```

```text
Configuration read: /etc/ianalyze-web/ianalyze-web.ini
Stockfish: ready.
Lichess token: ready.
Catalog of openings: ready.
```

Une ligne qui ne finit pas par "ready." dit ce qui manque et comment l'obtenir. Sans jeton, les deux dernières lignes laissent la place à une seule, qui dit que l'explorateur est désactivé.

## 6. Le serveur web rejoint le groupe du worker

C'est son seul gain : il permet à PHP d'entrer dans le dossier
d'échange, où il écrit dans `incoming/` et lit `jobs/`.

```bash
usermod -aG ianalyze-web www-data
```

```bash
systemctl restart php8.4-fpm
```

## 7. Le worker

```bash
cp /opt/ianalyze-web/app/deploy/systemd/ianalyze-web.service /etc/systemd/system/
```

```bash
systemctl daemon-reload
```

```bash
systemctl enable --now ianalyze-web
```

```bash
systemctl status ianalyze-web
```

Le journal dit "Worker started on /run/ianalyze-web." Il ne nomme
jamais un coup, un joueur, un identifiant ni une adresse.

## 8. Apache

```bash
cp /opt/ianalyze-web/app/deploy/apache2/ianalyze-web.conf /etc/apache2/conf-available/
```

```bash
a2enmod headers
```

```bash
a2enconf ianalyze-web
```

```bash
apache2ctl configtest && systemctl reload apache2
```

### Avec nginx à la place

[nginx/ianalyze-web.conf](nginx/ianalyze-web.conf) est un bloc `server`
entier, à adapter : sur un serveur qui a déjà le sien, déplacez les `map`
dans le bloc `http`, et les lignes `add_header` et les trois `location`
dans le bloc `server` existant. L'utilisateur qui rejoint le groupe à l'étape 6
est celui du pool php-fpm, `www-data` chez Debian, et non celui de nginx
s'ils diffèrent : seul PHP entre dans le dossier d'échange. Cette
configuration a été essayée sur nginx 1.24.0 avec php-fpm 8.3, pas sur
le nginx de Debian 13.

```bash
cp /opt/ianalyze-web/app/deploy/nginx/ianalyze-web.conf /etc/nginx/sites-available/
```

```bash
ln -s /etc/nginx/sites-available/ianalyze-web.conf /etc/nginx/sites-enabled/
```

```bash
nginx -t && systemctl reload nginx
```

### Derrière un proxy inverse ou un CDN

Le serveur web doit alors prendre l'adresse du visiteur dans l'en-tête
que pose le proxy, avec `mod_remoteip` sous Apache ou `real_ip_header`
sous nginx : voir "L'adresse du visiteur" dans
[docs/TECHNICAL.fr.md](../docs/TECHNICAL.fr.md), section 9.

## 9. Contrôles

La page répond 200 avec sa politique de sécurité du contenu, les
fichiers PHP inclus répondent 403, et un dépôt sans partie est refusé
avec son motif. Remplacez `example.org` par le nom de votre serveur ;
sous chaque commande, ce qu'elle doit afficher :

```bash
curl -sI https://example.org/ianalyze/ | grep -i -E '^HTTP|content-security'
```

```text
HTTP/1.1 200 OK
Content-Security-Policy: default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'
```

Sur un serveur qui parle HTTP/2, la première ligne dit `HTTP/2 200` et
le nom de l'en-tête arrive en minuscules, `content-security-policy:`.
Un serveur qui pose ailleurs sa propre politique de sécurité du contenu
montre une seconde ligne de ce genre : la nôtre est celle ci-dessus.

Les fichiers PHP inclus sont refusés :

```bash
curl -s -o /dev/null -w '%{http_code}\n' https://example.org/ianalyze/lib/exchange.php
```

```text
403
```

Un dépôt sans partie est refusé, avec son motif :

```bash
curl -s -X POST https://example.org/ianalyze/submit.php
```

```text
{"status":"error","message":"Give either a game (PGN) or a Lichess address, not both."}
```

Ouvrez ensuite la page dans un navigateur et envoyez une partie courte.

## Mettre à jour

```bash
cd /opt/ianalyze-web/app && git pull && systemctl restart ianalyze-web
```

Redémarrer le worker arrête l'analyse en cours et efface tout ce qu'il
détient. `git pull` ne touche pas à ce que l'installation a copié hors
du dépôt : après un changement de `deploy/apache2/ianalyze-web.conf`,
recopiez-la et rechargez Apache, comme à l'étape 8 ; sous nginx,
reportez le changement dans votre propre fichier et rechargez nginx ;
après un changement de `deploy/systemd/ianalyze-web.service`,
recopiez-la et lancez `systemctl daemon-reload` avant le redémarrage,
comme à l'étape 7. Le CHANGELOG dit quand une version le demande.

## Désinstaller

[uninstall.sh](uninstall.sh) défait les étapes ci-dessus, le worker
d'abord et son utilisateur en dernier : le service et son unité, la
configuration du serveur web, l'appartenance de `www-data` au groupe du
worker, `/opt/ianalyze-web`, `/var/lib/ianalyze-web`, `/run/ianalyze-web`, puis
l'utilisateur du worker. Il montre ce qu'il s'apprête à faire et demande
avant de le faire. D'abord, pour voir sans rien toucher :

```bash
sh /opt/ianalyze-web/app/deploy/uninstall.sh --dry-run
```

Puis pour de bon. Le script supprime le dépôt d'où il est lancé, ce qui
ne le gêne pas :

```bash
sh /opt/ianalyze-web/app/deploy/uninstall.sh
```

Ce qu'il laisse, à dessein :

- `/etc/ianalyze-web`, les réglages et le jeton Lichess, remis à root
  seul. `--purge` le supprime aussi, mais pas le jeton, qui est déplacé
  dans `/root/ianalyze-web.lichess_token`, pour root seul, ou sous ce
  nom suivi de la date quand un jeton s'y trouve déjà. Gardé, le dossier
  ne l'est pas pour une nouvelle installation : son étape 4 réécrit les
  réglages et vide le fichier du jeton ;
- sous nginx, le fichier de `sites-available`, que vous avez adapté ou
  fondu dans un bloc `server` à vous : seul son lien dans
  `sites-enabled` est retiré ;
- les paquets de l'étape 1 et le module `headers` d'Apache, qui peuvent
  servir à autre chose ;
- le jeton lui-même, qui se révoque sur lichess.org.

`--yes` saute la question. Si le worker tourne sous autre chose que
systemd, arrêtez-le d'abord : le script s'arrête avant de supprimer
l'application tant qu'un worker tourne encore.

Une nouvelle installation reprend le jeton que `--purge` a mis de côté,
à l'étape 4, à la place de l'éditeur : le fichier garde le propriétaire
et les droits que l'étape vient de lui donner.

```bash
cat /root/ianalyze-web.lichess_token > /etc/ianalyze-web/lichess_token
```

## Facultatif : la suite de tests sur le serveur

Avec `php` en ligne de commande, la suite fait aussi tourner le front
web devant un vrai worker, avec un faux moteur :

```bash
apt install php8.4-cli
```

```bash
cd /opt/ianalyze-web/app && ../venv/bin/python -m unittest
```

Elle dure environ deux minutes et affiche une ligne de points, puis son
décompte. La dernière ligne doit dire `OK` :

```text
----------------------------------------------------------------------
Ran 223 tests in 113.085s

OK (skipped=15)
```

Le nombre de tests grandit avec les versions. Les tests sautés sont
ceux de la page dans un navigateur, qui demandent Node.js et
Playwright : [docs/TECHNICAL.fr.md](../docs/TECHNICAL.fr.md),
section 10. Autre chose que des points et la lettre `s` avant le
décompte, une ligne de texte ou un `F`, mérite d'être signalé.
