# Installing ianalyze-web

Version française : [INSTALL.fr.md](INSTALL.fr.md)

For a Debian 13 (Trixie) server that already runs Apache, or nginx, with
php-fpm.
Everything is done as root. This is the installation only: how it works
is in [docs/TECHNICAL.md](../docs/TECHNICAL.md).

Where things live:

| What | Where |
|---|---|
| the repository | `/opt/ianalyze-web/app` |
| the Python virtual environment | `/opt/ianalyze-web/venv` |
| the settings and the Lichess token | `/etc/ianalyze-web/` |
| the catalog of openings | `/var/lib/ianalyze-web/` |
| the exchange directory | `/run/ianalyze-web/`, made by systemd |

The web server only serves `/opt/ianalyze-web/app/www`, under
`/ianalyze`.

## 1. Packages

```bash
apt install git python3-venv stockfish
```

python-chess is not packaged by Debian: it goes into a virtual
environment of its own, in step 3.

## 2. The user of the worker

A system user without a home and without a shell. It alone runs
Stockfish and reads the token.

```bash
adduser --system --group --no-create-home ianalyze-web
```

## 3. The repository and its virtual environment

```bash
git clone https://github.com/deuza/ianalyze-web /opt/ianalyze-web/app
```

```bash
python3 -m venv /opt/ianalyze-web/venv
```

```bash
/opt/ianalyze-web/venv/bin/pip install chess
```

## 4. Settings and token

```bash
install -d -o root -g ianalyze-web -m 750 /etc/ianalyze-web
```

```bash
install -o root -g ianalyze-web -m 640 /opt/ianalyze-web/app/deploy/ianalyze-web.ini /etc/ianalyze-web/
```

Every setting of that file is commented out, at its default: edit what
the machine calls for, the depth and the threads first.

The opening statistics come from the explorer of Lichess, which only
answers with a token. Take one: it is free, as is the account on Lichess
that it needs, and it is created without ticking any permission. Create
it for this application only, on
<https://lichess.org/account/oauth/token>, once logged in to Lichess.
Only the server holds it: the players need no account.

The token file belongs to the worker, and holds the token alone, without
`LICHESS_TOKEN=` and without quotes.

If you really want none, leave the file empty and set `enabled = no`
under `[explorer]` in the settings: the analysis is done on the engine
alone, without the opening statistics, and the catalog of step 5 is not
needed, only its check. With
`enabled = yes` and an empty file, every analysis fails.

```bash
install -o ianalyze-web -g ianalyze-web -m 600 /dev/null /etc/ianalyze-web/lichess_token
```

```bash
vi /etc/ianalyze-web/lichess_token
```

## 5. The catalog of openings

The command downloads five files from the repository of Lichess on
GitHub and writes `/var/lib/ianalyze-web/catalog.tsv`. Run it again to
update the catalog.

```bash
cd /opt/ianalyze-web/app && ../venv/bin/python -m ianalyze_web install-catalog
```

Then check the whole: the settings, the engine, the token and the catalog.

```bash
cd /opt/ianalyze-web/app && ../venv/bin/python -m ianalyze_web check-config
```

```text
Configuration read: /etc/ianalyze-web/ianalyze-web.ini
Stockfish: ready.
Lichess token: ready.
Catalog of openings: ready.
```

A line that does not end with "ready." says what is missing and how to get it. Without a token, the last two lines give way to one that says the explorer is disabled.

## 6. The web server joins the group of the worker

This is its only gain: it lets PHP enter the exchange directory, where
it writes in `incoming/` and reads `jobs/`.

```bash
usermod -aG ianalyze-web www-data
```

```bash
systemctl restart php8.4-fpm
```

## 7. The worker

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

The journal says "Worker started on /run/ianalyze-web." It never names a
move, a player, an identifier or an address.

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

### With nginx instead

[nginx/ianalyze-web.conf](nginx/ianalyze-web.conf) is a whole server
block, to be adapted: on a server that already has its own, move the
`map` blocks into the `http` block, and the `add_header` lines and the three
locations into the existing `server` block. The user that joins the
group in step 6 is the one of the php-fpm pool, `www-data` on Debian,
not the one of nginx if they differ: only PHP enters the exchange
directory. This configuration was tried on nginx 1.24.0 with php-fpm
8.3, not on the nginx of Debian 13.

```bash
cp /opt/ianalyze-web/app/deploy/nginx/ianalyze-web.conf /etc/nginx/sites-available/
```

```bash
ln -s /etc/nginx/sites-available/ianalyze-web.conf /etc/nginx/sites-enabled/
```

```bash
nginx -t && systemctl reload nginx
```

### Behind a reverse proxy or a CDN

The web server must then take the address of the visitor from the
header that the proxy sets, with `mod_remoteip` under Apache or
`real_ip_header` under nginx: see "The address of the visitor" in
[docs/TECHNICAL.md](../docs/TECHNICAL.md), section 9.

## 9. Checks

The page answers 200 with its content security policy, the PHP includes
answer 403, and a deposit without a game is refused with a reason.
Replace `example.org` with the name of your server; under each
command, what it must print:

```bash
curl -sI https://example.org/ianalyze/ | grep -i -E '^HTTP|content-security'
```

```text
HTTP/1.1 200 OK
Content-Security-Policy: default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'
```

On a server that speaks HTTP/2, the first line reads `HTTP/2 200` and
the name of the header comes in lowercase, `content-security-policy:`.
A server that sets a content security policy of its own elsewhere shows
a second such line: ours is the one above.

The PHP includes are refused:

```bash
curl -s -o /dev/null -w '%{http_code}\n' https://example.org/ianalyze/lib/exchange.php
```

```text
403
```

A deposit without a game is refused, with its reason:

```bash
curl -s -X POST https://example.org/ianalyze/submit.php
```

```text
{"status":"error","message":"Give either a game (PGN) or a Lichess address, not both."}
```

Then open the page in a browser and send a short game.

## Updating

```bash
cd /opt/ianalyze-web/app && git pull && systemctl restart ianalyze-web
```

Restarting the worker stops the analysis under way and erases
everything it holds. `git pull` does not touch what the installation
copied out of the repository: after a change of
`deploy/apache2/ianalyze-web.conf`, copy it again and reload Apache, as
in step 8; under nginx, carry the change over to your own file and
reload nginx; after a change of `deploy/systemd/ianalyze-web.service`,
copy it again and run `systemctl daemon-reload` before the restart, as
in step 7. The CHANGELOG says when a version asks for it.

## Uninstalling

[uninstall.sh](uninstall.sh) undoes the steps above, the worker first
and its user last: the service and its unit, the configuration of the
web server, the membership of `www-data` in the group of the worker,
`/opt/ianalyze-web`,
`/var/lib/ianalyze-web`, `/run/ianalyze-web`, then the user of the
worker. It shows what it is about to do and asks before doing it.
First, to see without touching anything:

```bash
sh /opt/ianalyze-web/app/deploy/uninstall.sh --dry-run
```

Then for good. The script removes the repository it is run from, which
does not trouble it:

```bash
sh /opt/ianalyze-web/app/deploy/uninstall.sh
```

What it leaves, on purpose:

- `/etc/ianalyze-web`, the settings and the Lichess token, handed over
  to root alone. `--purge` removes it too, but not the token, which is
  moved to `/root/ianalyze-web.lichess_token`, for root alone, or to
  that name followed by the date when a token is already there. Kept,
  the directory is not kept for a new installation: its step 4 writes
  the settings again and empties the token file;
- under nginx, the file in `sites-available`, which you adapted or
  merged into a server block of yours: only its link in `sites-enabled`
  is removed;
- the packages of step 1 and the Apache module `headers`, which may
  serve something else;
- the token itself, which is revoked on lichess.org.

`--yes` skips the question. If the worker runs under anything other
than systemd, stop it first: the script stops before it removes the
application while a worker still runs.

A new installation takes back the token that `--purge` put aside, at
step 4, in place of the editor: the file keeps the owner and the mode
that the step just gave it.

```bash
cat /root/ianalyze-web.lichess_token > /etc/ianalyze-web/lichess_token
```

## Optional: the test suite on the server

With `php` on the command line, the suite also runs the web front in
front of a real worker, with a fake engine:

```bash
apt install php8.4-cli
```

```bash
cd /opt/ianalyze-web/app && ../venv/bin/python -m unittest
```

It takes about two minutes and prints a line of dots, then its count.
The last line must read `OK`:

```text
----------------------------------------------------------------------
Ran 223 tests in 113.085s

OK (skipped=15)
```

The number of tests grows with the versions. The tests skipped are
those of the page in a browser, which need Node.js and Playwright:
[docs/TECHNICAL.md](../docs/TECHNICAL.md), section 10. Anything else
than dots and the letter `s` before the count, a line of text or an
`F`, is worth reporting.
