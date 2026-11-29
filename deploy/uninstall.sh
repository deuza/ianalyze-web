#!/bin/sh
#
# uninstall.sh - removes what deploy/INSTALL.md installs.
#
#     sh uninstall.sh [--dry-run] [--purge] [--yes]
#
#     --dry-run   shows what would be done, and does nothing
#     --purge     also removes /etc/ianalyze-web, the settings; the
#                 Lichess token is moved to /root first
#     --yes       does not ask for a confirmation
#
# To be run as root. The worker goes first, its user last: the service
# and its unit, the configuration of the web server, the membership of
# www-data in the group of the worker, the files, then the user.
#
# Without --purge, /etc/ianalyze-web is kept, handed over to root alone:
# the token it holds is not lost by mistake, and is not left readable by
# a group that no longer exists. With --purge the directory goes, but
# not the token: it is moved to /root/ianalyze-web.lichess_token, for
# root alone, to be put back by a new installation or removed by hand.
#
# What is not undone, on purpose:
#
#   - no package is removed: git, python3-venv, stockfish and php-cli
#     may serve something else on the machine;
#   - the Apache module "headers" stays enabled, for the same reason;
#   - under nginx, the file in sites-available stays: the installation
#     has it adapted, or merged into the server block of a site, and
#     only its link in sites-enabled is known to be ours;
#   - the Lichess token is not revoked: that is done on lichess.org.
#
# Only the paths of INSTALL.md are known: an exchange directory, a
# catalog or a token moved elsewhere by the settings file stay where
# they are.
#
# Every path is written out in full, on purpose: nothing here is built
# from a variable that could be empty. Each step is skipped when what it
# removes is not there, so the script can be run again.

set -eu

DRY_RUN=0
PURGE=0
ASSUME_YES=0

usage() {
    sed -n '3,10p' "$0" | sed 's/^# \{0,1\}//'
}

for option in "$@"; do
    case "$option" in
        --dry-run) DRY_RUN=1 ;;
        --purge) PURGE=1 ;;
        --yes) ASSUME_YES=1 ;;
        -h | --help)
            usage
            exit 0
            ;;
        *)
            echo "uninstall.sh: unknown option: $option" >&2
            usage >&2
            exit 2
            ;;
    esac
done

if [ "$(id -u)" -ne 0 ]; then
    echo "uninstall.sh: must be run as root." >&2
    exit 1
fi

# The script may live in the repository it removes: it does not stay in
# a directory that is about to go. The shell that started it does, and
# no script can move it: it is told at the end.
STARTED_IN=$(pwd 2>/dev/null || true)
cd /

# Where the token goes with --purge. A token saved earlier is not
# overwritten: the new one then takes the time in its name, read once so
# that the plan and the real pass name the same file.
if [ -e /root/ianalyze-web.lichess_token ] ||
    [ -L /root/ianalyze-web.lichess_token ]; then
    SAVED_TOKEN=/root/ianalyze-web.lichess_token.$(date +%Y%m%d-%H%M%S)
else
    SAVED_TOKEN=/root/ianalyze-web.lichess_token
fi
TOKEN_SAVED=0

# A link there is not what INSTALL.md makes: changing the owner of a
# link, or removing it, would leave the token where it really is.
if [ -L /etc/ianalyze-web ]; then
    echo "uninstall.sh: /etc/ianalyze-web is a symbolic link: this is" >&2
    echo "not handled here. Nothing was done." >&2
    exit 1
fi

# Set to 1 for the pass that only tells what the real one would do.
TELL_ONLY=0

# Runs a command, or only shows it.
run() {
    if [ "$TELL_ONLY" -eq 1 ]; then
        echo "    $*"
    else
        echo "+ $*"
        "$@"
    fi
}

# Says something during the real pass only.
note() {
    if [ "$TELL_ONLY" -eq 0 ]; then
        echo "$*"
    fi
}

# True when systemd runs the machine: its commands answer.
has_systemd() {
    command -v systemctl >/dev/null 2>&1 && [ -d /run/systemd/system ]
}

# Step 7 of INSTALL.md: the worker.
remove_worker() {
    unit_changed=0
    if has_systemd; then
        if [ -e /etc/systemd/system/ianalyze-web.service ]; then
            run systemctl disable --now ianalyze-web.service
            unit_changed=1
        elif systemctl is-active --quiet ianalyze-web.service; then
            # Still running from a unit whose file is already gone.
            run systemctl stop ianalyze-web.service
            unit_changed=1
        fi
    fi
    if [ -e /etc/systemd/system/ianalyze-web.service ]; then
        run rm -f /etc/systemd/system/ianalyze-web.service
        unit_changed=1
    fi
    # What "enable" left, when systemd was not there to take it away.
    if [ -L /etc/systemd/system/multi-user.target.wants/ianalyze-web.service ]; then
        run rm -f /etc/systemd/system/multi-user.target.wants/ianalyze-web.service
        unit_changed=1
    fi
    if has_systemd && [ "$unit_changed" -eq 1 ]; then
        run systemctl daemon-reload
        if [ "$TELL_ONLY" -eq 0 ]; then
            # A unit that failed stays listed after its file is gone.
            systemctl reset-failed ianalyze-web.service 2>/dev/null || true
        fi
    fi
}

# Nothing is removed under a worker that still runs: it would go on
# without its files, and its user could not be removed at the end. This
# is the case of a worker started by anything other than systemd.
check_worker_stopped() {
    if [ "$TELL_ONLY" -eq 1 ]; then
        return 0
    fi
    if getent passwd ianalyze-web >/dev/null 2>&1 &&
        [ -n "$(ps -u ianalyze-web -o pid= 2>/dev/null)" ]; then
        echo "uninstall.sh: processes of the user ianalyze-web still run:" >&2
        ps -u ianalyze-web -o pid= -o args= >&2 || true
        echo "Stop them, then run this script again. Nothing else was" >&2
        echo "removed." >&2
        exit 1
    fi
}

# Tests the configuration of a web server, then reloads it. A test that
# fails does not stop the script: the rest is removed all the same, and
# the server is left to the administrator.
#
#     reload_web apache2 apache2ctl configtest
reload_web() {
    service=$1
    shift
    if ! has_systemd || ! systemctl is-active --quiet "$service"; then
        note "$service is not running under systemd: reload it yourself."
        return 0
    fi
    if [ "$TELL_ONLY" -eq 1 ]; then
        echo "    $* && systemctl reload $service"
        return 0
    fi
    echo "+ $*"
    if "$@"; then
        echo "+ systemctl reload $service"
        if ! systemctl reload "$service"; then
            echo "$service could not be reloaded: see to it yourself."
        fi
    else
        echo "$service: its configuration does not pass its own test."
        echo "It was not reloaded: see to it yourself."
    fi
}

# Step 8 of INSTALL.md: Apache.
remove_apache() {
    changed=0
    if [ -L /etc/apache2/conf-enabled/ianalyze-web.conf ] &&
        [ -e /etc/apache2/conf-available/ianalyze-web.conf ] &&
        command -v a2disconf >/dev/null 2>&1; then
        # -p: no trace is kept of a configuration disabled by hand.
        run a2disconf -q -p ianalyze-web
        changed=1
    elif [ -e /etc/apache2/conf-enabled/ianalyze-web.conf ] ||
        [ -L /etc/apache2/conf-enabled/ianalyze-web.conf ]; then
        # A plain file, or a link to nothing: a2disconf would refuse it.
        run rm -f /etc/apache2/conf-enabled/ianalyze-web.conf
        changed=1
    fi
    if [ -e /etc/apache2/conf-available/ianalyze-web.conf ]; then
        run rm -f /etc/apache2/conf-available/ianalyze-web.conf
        changed=1
    fi
    if [ "$changed" -eq 1 ]; then
        reload_web apache2 apache2ctl configtest
    fi
}

# Step 8 of INSTALL.md: nginx. Only the link is removed: see the header.
remove_nginx() {
    if [ -e /etc/nginx/sites-enabled/ianalyze-web.conf ] ||
        [ -L /etc/nginx/sites-enabled/ianalyze-web.conf ]; then
        run rm -f /etc/nginx/sites-enabled/ianalyze-web.conf
        reload_web nginx nginx -t
    fi
}

# Step 6 of INSTALL.md: the user of php-fpm leaves the group of the
# worker. php-fpm only forgets the group when it is restarted.
leave_group() {
    if getent group ianalyze-web >/dev/null 2>&1 &&
        id -nG www-data 2>/dev/null | tr ' ' '\n' | grep -qx ianalyze-web; then
        run gpasswd -d www-data ianalyze-web
        if has_systemd; then
            # Whatever the version of PHP: every php-fpm that runs.
            for unit in $(systemctl list-units --type=service --state=active \
                --no-legend --plain 'php*-fpm.service' | awk '{print $1}'); do
                run systemctl restart "$unit"
            done
        else
            note "php-fpm is not running under systemd: restart it yourself."
        fi
    fi
}

# Steps 3 and 5 of INSTALL.md, and what the worker leaves when it runs.
remove_files() {
    if [ -e /opt/ianalyze-web ] || [ -L /opt/ianalyze-web ]; then
        run rm -rf /opt/ianalyze-web
    fi
    if [ -e /var/lib/ianalyze-web ] || [ -L /var/lib/ianalyze-web ]; then
        run rm -rf /var/lib/ianalyze-web
    fi
    if [ -e /run/ianalyze-web ] || [ -L /run/ianalyze-web ]; then
        run rm -rf /run/ianalyze-web
    fi
}

# Step 4 of INSTALL.md: the settings and the token.
remove_settings() {
    if [ -e /etc/ianalyze-web ]; then
        if [ "$PURGE" -eq 1 ]; then
            # The token is the one thing here that cannot be made again
            # from the repository: it is moved aside, not destroyed. An
            # empty file, that of an installation without the explorer,
            # holds nothing to save.
            if [ -f /etc/ianalyze-web/lichess_token ] &&
                [ ! -L /etc/ianalyze-web/lichess_token ] &&
                [ -s /etc/ianalyze-web/lichess_token ]; then
                run mv /etc/ianalyze-web/lichess_token "$SAVED_TOKEN"
                run chown root:root "$SAVED_TOKEN"
                run chmod 600 "$SAVED_TOKEN"
                TOKEN_SAVED=1
            fi
            run rm -rf /etc/ianalyze-web
        else
            # Kept, but for root alone: the user and the group that
            # could read it are about to go. Nothing to do when it is
            # already so, after a first run.
            if [ -n "$(find /etc/ianalyze-web ! -type l \( ! -user root -o ! -group root \
                -o -perm -g+r -o -perm -g+w -o -perm -g+x \
                -o -perm -o+r -o -perm -o+w -o -perm -o+x \) -print)" ]; then
                run chown -R root:root /etc/ianalyze-web
                run chmod -R go-rwx /etc/ianalyze-web
            fi
        fi
    fi
}

# Members of the group of the worker, www-data aside: it leaves above.
other_members() {
    getent group ianalyze-web | cut -d: -f4 | tr ',' '\n' |
        grep -v -x -e www-data -e '' || true
}

# Step 2 of INSTALL.md: the user of the worker, and its group.
remove_user() {
    had_user=0
    if getent passwd ianalyze-web >/dev/null 2>&1; then
        had_user=1
        run userdel ianalyze-web
    fi
    if ! getent group ianalyze-web >/dev/null 2>&1; then
        return 0
    fi
    # userdel removes the group of the same name when nobody else is in
    # it, on a system set up the usual way; the group is removed here
    # when userdel left it, or had nothing to remove. The plan can only
    # tell for sure in two cases, and says "if" in the third.
    if [ "$TELL_ONLY" -eq 1 ]; then
        if [ "$had_user" -eq 0 ] || [ -n "$(other_members)" ]; then
            echo "    groupdel ianalyze-web"
        else
            echo "    groupdel ianalyze-web (if the group is left behind)"
        fi
        return 0
    fi
    echo "+ groupdel ianalyze-web"
    if ! groupdel ianalyze-web; then
        echo "The group ianalyze-web could not be removed: see to it"
        echo "yourself."
    fi
}

all_steps() {
    remove_worker
    check_worker_stopped
    remove_apache
    remove_nginx
    leave_group
    remove_files
    remove_settings
    remove_user
}

# What stays on purpose, said before and after.
tell_what_stays() {
    if [ "$PURGE" -eq 0 ] && [ -e /etc/ianalyze-web ]; then
        echo "Kept: /etc/ianalyze-web, the settings and the Lichess token"
        echo "(--purge removes it)."
    fi
    if [ -e /etc/nginx/sites-available/ianalyze-web.conf ]; then
        echo "Kept: /etc/nginx/sites-available/ianalyze-web.conf, which may"
        echo "hold a server block of yours."
    fi
}

# Said at the very end: what the administrator still has to do.
tell_what_is_left_to_do() {
    if [ "$TOKEN_SAVED" -eq 1 ]; then
        echo "The Lichess token is now in $SAVED_TOKEN,"
        echo "readable by root alone. Put it back at step 4 of INSTALL.md,"
        echo "or remove it, and revoke it on lichess.org, if it is no"
        echo "longer needed."
    fi
    case "$STARTED_IN" in
        /opt/ianalyze-web | /opt/ianalyze-web/*)
            echo "Your shell is still in $STARTED_IN,"
            echo "which no longer exists. Leave it:"
            echo "    cd /root"
            ;;
    esac
}

echo "What will be done:"
TELL_ONLY=1
plan=$(all_steps)
if [ -z "$plan" ]; then
    echo "    nothing: ianalyze-web is not installed here."
    tell_what_stays
    exit 0
fi
echo "$plan"
tell_what_stays

if [ "$DRY_RUN" -eq 1 ]; then
    echo "Dry run: nothing was done."
    exit 0
fi

if [ "$ASSUME_YES" -eq 0 ]; then
    if [ ! -t 0 ]; then
        echo "uninstall.sh: no terminal to confirm on; use --yes." >&2
        exit 1
    fi
    printf 'Proceed? [y/N] '
    read -r answer || answer=
    case "$answer" in
        [Yy] | [Yy][Ee][Ss]) ;;
        *)
            echo "Nothing was done."
            exit 0
            ;;
    esac
fi

TELL_ONLY=0
all_steps

echo "Done."
tell_what_stays
if [ "$PURGE" -eq 0 ] && [ -e /etc/ianalyze-web ]; then
    echo "/etc/ianalyze-web is now readable by root alone. A new"
    echo "installation writes its own settings there, and empties the"
    echo "token file: copy the token elsewhere first if you mean to use"
    echo "it again."
fi
tell_what_is_left_to_do
