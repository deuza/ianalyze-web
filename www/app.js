/*
 * app.js - behaviour of the page.
 *
 * Three views, one visible at a time: the form, the wait, the result.
 * The page talks to four entry points: submit.php drops the request,
 * status.php gives the state of the analysis, download.php serves the
 * archive, release.php tells the server that the page holds the result
 * or, with leaving=1, that the page is going away.
 *
 * Nothing waits on the server once an analysis is done: the page takes
 * the prompt and the archive at once, then has the server erase them.
 * From then on the result only exists in this page.
 *
 * Asking for the state is also what keeps the analysis alive: the
 * server stops and erases an analysis whose page gives no news.
 *
 * No framework and no dependency, except chess.js, which only reads the
 * pasted game for the comfort of the player: the server judges it.
 */

(function () {
    'use strict';

    /** Seconds between two questions to status.php. */
    var POLL_SECONDS = 3;
    // Longest wait for the archive, before the link falls back on the
    // server; for the answer to a deposit; for the answer to a request
    // for news. A request that never ends would freeze the page without
    // a word.
    var ARCHIVE_SECONDS = 120;
    var SUBMIT_SECONDS = 60;
    var POLL_SECONDS_MAX = 30;
    // Texts of the warning of the result view.
    /* A result written twice at the end of a game, with only white
       space between the two and after them. */
    var REPEATED_RESULT = /(1-0|0-1|1\/2-1\/2|\*)\s+\1\s*$/;

    /* A game that is over says so: the three results that end one, as a
       header gives them, and the tag that carries one in the text. */
    var FINISHED = /^(1-0|0-1|1\/2-1\/2)$/;
    var RESULT_TAG = /\[\s*Result\s+"(1-0|0-1|1\/2-1\/2)"\s*\]/;
    var UNFINISHED = 'This game is not finished: only a complete game is '
        + 'analyzed here.';
    /* True while the game in the area was read and is not over: it is
       not sent. */
    var unfinished = false;

    var RESULT_HELD = 'Your result is no longer on the server: it only exists in '
        + 'this page. Copy the prompt, and check that the archive is saved, '
        + 'before you close or reload it.';
    var RESULT_ON_SERVER = 'The archive could not be taken into this page: for a '
        + 'few minutes it may still be on the server. Try the link above, and '
        + 'copy the prompt, before you close or reload this page.';

    /** Where the browser keeps the answers that do not depend on a game. */
    var SETTINGS_KEY = 'ianalyze-web.settings';

    /** Where it keeps the analysis under way, to survive a reload. */
    var JOB_KEY = 'ianalyze-web.job';

    /** Fields kept from one game to the next. */
    var SETTINGS_FIELDS = [
        'usernames', 'rating', 'usual_time_control', 'annotator',
        'language', 'formality', 'commentary', 'tone'
    ];

    /** Fields sent as they are when they are not empty. */
    var TEXT_FIELDS = SETTINGS_FIELDS.concat([
        'player_name', 'opponent_name', 'game_time_control',
        'scope', 'goal', 'context', 'comments'
    ]);

    var form = document.getElementById('form');
    var views = {
        form: form,
        wait: document.getElementById('wait'),
        result: document.getElementById('result')
    };

    /** Identifier of the analysis under way, null when there is none. */
    var job = null;
    // True from a reload that takes an analysis back until the server
    // has answered once.
    var comeback = false;
    // Tags of the game the questions were last sorted for, null without
    // a game that could be read.
    var shownHeaders = null;
    var pollTimer = null;
    var pgnTimer = null;

    /** The archive held by the page, as an object URL; null without one. */
    var archiveUrl = null;

    /** True while the page holds a result that the player has not taken. */
    var resultPending = false;

    function byId(id) {
        return document.getElementById(id);
    }

    // -----------------------------------------------------------------
    // Views and messages
    // -----------------------------------------------------------------

    function show(name) {
        Object.keys(views).forEach(function (key) {
            views[key].hidden = key !== name;
        });
        window.scrollTo(0, 0);
    }

    function alertPlayer(text) {
        byId('alert-text').textContent = text;
        byId('alert').hidden = false;
    }

    function closeAlert() {
        byId('alert').hidden = true;
    }

    function setMessage(id, text, kind) {
        var node = byId(id);
        node.textContent = text;
        node.className = 'message' + (kind ? ' ' + kind : '');
    }

    // -----------------------------------------------------------------
    // Storage: nothing here is required, a browser that refuses it
    // simply remembers nothing.
    // -----------------------------------------------------------------

    /*
     * The storage is named, not passed: a browser that forbids it throws
     * as soon as window.localStorage is read, and that must happen
     * inside the try.
     */
    /**
     * Runs a request that gives up after a delay: past it, the request
     * fails like a lost connection, and the caller says so.
     *
     * @param {number}   seconds Longest wait, body of the answer included.
     * @param {Function} start   Receives the signal, returns the promise.
     * @returns {Promise} That of start, the timer cleared.
     */
    function limited(seconds, start) {
        var limit = new window.AbortController();
        var timer = window.setTimeout(function () {
            limit.abort();
        }, seconds * 1000);

        return start(limit.signal).finally(function () {
            window.clearTimeout(timer);
        });
    }

    function store(area, key, value) {
        try {
            if (value === null) {
                window[area].removeItem(key);
            } else {
                window[area].setItem(key, value);
            }
        } catch {
            // Storage disabled or full: the page works without it.
        }
    }

    function recall(area, key) {
        try {
            return window[area].getItem(key);
        } catch {
            return null;
        }
    }

    function saveSettings() {
        var settings = {};
        SETTINGS_FIELDS.forEach(function (name) {
            settings[name] = byId(name).value.trim();
        });
        store('localStorage', SETTINGS_KEY, JSON.stringify(settings));
    }

    function loadSettings() {
        var settings;
        try {
            settings = JSON.parse(recall('localStorage', SETTINGS_KEY) || '{}');
        } catch {
            return;
        }
        if (!settings || typeof settings !== 'object') {
            return;
        }
        SETTINGS_FIELDS.forEach(function (name) {
            var node = byId(name);
            if (typeof settings[name] === 'string') {
                node.value = settings[name];
                // A list keeps nothing selected when it is given a value
                // it does not offer, a language since removed: back to
                // its first choice.
                if (node.tagName === 'SELECT' && node.selectedIndex < 0) {
                    node.selectedIndex = 0;
                }
            }
        });
    }

    /**
     * The form of address is only asked for a language other than
     * English, which has a single one: a question that is not shown is
     * not sent.
     */
    function askFormality() {
        byId('field-formality').hidden = byId('language').value === 'en';
    }

    /** Forgets the answers kept in the browser, and empties the form. */
    function forgetSettings() {
        store('localStorage', SETTINGS_KEY, null);
        // Every field goes back to what the page showed at first: the
        // game, the answers, the origin and the route.
        form.reset();
        closeAlert();
        switchOrigin();
        askFormality();
    }

    // -----------------------------------------------------------------
    // The pasted game: a summary, and the questions it leaves open
    // -----------------------------------------------------------------

    function origin() {
        return form.elements.origin.value;
    }

    /** Words of a name, ignoring case: the rule of the server. */
    function nameWords(name) {
        return name.normalize('NFC').toLowerCase().split(/[\s,]+/).filter(Boolean);
    }

    /** True if the tag carries one of the usernames, as a run of words. */
    function isUsername(tag, usernames) {
        var words = nameWords(tag);
        return usernames.some(function (username) {
            var wanted = nameWords(username);
            var i;
            if (!wanted.length) {
                return false;
            }
            for (i = 0; i + wanted.length <= words.length; i += 1) {
                if (words.slice(i, i + wanted.length).join(' ') === wanted.join(' ')) {
                    return true;
                }
            }
            return false;
        });
    }

    function isEmptyTag(value) {
        return value === undefined || value.trim() === '' || value.trim() === '?';
    }

    /**
     * End of a Lichess address seen from one side, /white or /black
     * before any query or fragment: the server reads the side there.
     */
    var SIDE_IN_ADDRESS = /^https?:\/\/[^?#]*\/(white|black)\/?(?:[?#].*)?$/i;

    /**
     * Shows the questions that the game leaves open. Without a game that
     * could be read, all of them are asked: the server will sort it out.
     *
     * @param {Object|null} headers Tags of the game, null when unknown.
     */
    function askWhatIsMissing(headers) {
        var usernames = byId('usernames').value.split(',').map(function (name) {
            return name.trim();
        }).filter(Boolean);
        var white = headers ? (headers.White || '') : '';
        var black = headers ? (headers.Black || '') : '';
        var control = headers ? (headers.TimeControl || '').trim() : '';
        var sideKnown = headers !== null
            && isUsername(white, usernames) !== isUsername(black, usernames);
        var bothNamed = headers !== null
            && !isEmptyTag(headers.White) && !isEmptyTag(headers.Black);
        // A name goes into the tag of a side: without a side, read in the
        // tags or chosen here, the server has nowhere to put it. The
        // name fields come once "White" or "Black" is chosen.
        var noSide = headers !== null && !sideKnown
            && form.elements.side.value === '';

        shownHeaders = headers;
        if (origin() === 'lichess') {
            // A game of Lichess comes with the names of both players,
            // their ratings and its time control: nothing to ask. The
            // side is read by the server in the tags when a username
            // is given, or in the address when it ends with /white or
            // /black; otherwise it is asked. The page never reads the
            // game: a username that is not in it leaves the side
            // unknown, and so does an anonymous player.
            byId('field-side').hidden = usernames.length > 0
                || SIDE_IN_ADDRESS.test(byId('source').value.trim());
            byId('field-player-name').hidden = true;
            byId('field-opponent-name').hidden = true;
            byId('field-game-time-control').hidden = true;
            byId('field-rating').hidden = true;
            return;
        }
        byId('field-rating').hidden = false;
        byId('field-side').hidden = sideKnown;
        byId('field-player-name').hidden = headers !== null
            && (sideKnown || usernames.length > 0 || bothNamed || noSide);
        byId('field-opponent-name').hidden = bothNamed || noSide;
        byId('field-game-time-control').hidden = headers !== null
            && control !== '' && control !== '?' && control !== '-';
    }

    /** Reads the pasted game with chess.js and says what it found. */
    function describeGame() {
        var text = byId('pgn').value;
        var game;
        var headers;
        var moves;
        var summary;
        var over;

        unfinished = false;
        if (origin() !== 'pgn') {
            askWhatIsMissing(null);
            return;
        }
        if (text.trim() === '') {
            setMessage('pgn-message', '', '');
            askWhatIsMissing(null);
            return;
        }
        if (typeof window.Chess !== 'function') {
            // chess.js did not load: the server will judge the game.
            setMessage('pgn-message', '', '');
            askWhatIsMissing(null);
            return;
        }
        try {
            game = new window.Chess();
            // Some sites write the result twice at the end of their
            // games, chess-mail.com for one. The usual readers take such
            // a file, the server too, which ignores the second result;
            // chess.js does not. It reads a copy without it: the area,
            // hence what is sent, keeps the text as it was given.
            game.loadPgn(text.replace(REPEATED_RESULT, '$1\n'));
            headers = game.getHeaders();
            moves = game.history().length;
            // Over when the game says so, in its tag or after its moves,
            // or when its last position is a mate or a stalemate: what
            // the server will ask for.
            over = FINISHED.test(headers.Result || '') || RESULT_TAG.test(text)
                || game.isCheckmate() || game.isStalemate();
        } catch (error) {
            setMessage(
                'pgn-message',
                'This does not read as a game: ' + error.message
                    + '. You can still send it, the server will have the last word.',
                'error'
            );
            askWhatIsMissing(null);
            return;
        }
        if (moves === 0) {
            setMessage('pgn-message', 'No move found in this text.', 'error');
            askWhatIsMissing(null);
            return;
        }
        summary = (headers.White || '?') + ' - ' + (headers.Black || '?')
            + ', ' + (headers.Result || '*')
            + ', ' + Math.ceil(moves / 2) + (moves > 2 ? ' moves' : ' move');
        if (over) {
            setMessage('pgn-message', summary, 'success');
        } else {
            // The server refuses a game that is still being played: it
            // is stopped here, and nothing is sent.
            unfinished = true;
            setMessage('pgn-message', summary + '. ' + UNFINISHED, 'error');
        }
        askWhatIsMissing(headers);
    }

    function describeGameSoon() {
        window.clearTimeout(pgnTimer);
        pgnTimer = window.setTimeout(describeGame, 300);
    }

    function switchOrigin() {
        var pasted = origin() === 'pgn';
        byId('origin-pgn').hidden = !pasted;
        byId('origin-lichess').hidden = pasted;
        describeGame();
    }

    // -----------------------------------------------------------------
    // Deposit
    // -----------------------------------------------------------------

    function buildRequest() {
        var fields = new URLSearchParams();
        var side = form.elements.side.value;

        if (origin() === 'pgn') {
            fields.set('pgn', byId('pgn').value);
        } else {
            fields.set('source', byId('source').value.trim());
        }
        fields.set('route', form.elements.route.value);
        TEXT_FIELDS.forEach(function (name) {
            var node = byId(name);
            var value = node.value.trim();
            // A question that is not shown was answered by the game.
            if (value !== '' && !(node.closest('.field') || {}).hidden) {
                fields.set(name, value);
            }
        });
        if (side !== '' && !byId('field-side').hidden) {
            fields.set('side', side);
        }
        return fields;
    }

    /**
     * Decodes the bytes of a PGN file. UTF-8 when the bytes allow it;
     * otherwise Windows-1252, the encoding of many older chess programs,
     * which reads any byte. UTF-16 when a byte order mark announces it. The server decodes what it receives again.
     */
    function decodeGame(bytes) {
        var head = new window.Uint8Array(bytes.slice(0, 2));

        // UTF-16 says so in its first two bytes, the byte order mark.
        if (head.length === 2 && head[0] === 0xFF && head[1] === 0xFE) {
            return new window.TextDecoder('utf-16le').decode(bytes);
        }
        if (head.length === 2 && head[0] === 0xFE && head[1] === 0xFF) {
            return new window.TextDecoder('utf-16be').decode(bytes);
        }
        try {
            return new window.TextDecoder('utf-8', { fatal: true }).decode(bytes);
        } catch {
            return new window.TextDecoder('windows-1252').decode(bytes);
        }
    }

    /**
     * Puts a PGN file chosen by the player in the area of the game, as
     * if it had been pasted. Nothing is sent here: the file stays in the
     * browser until the form is submitted, as text.
     */
    function openGameFile() {
        var input = byId('pgn-file');
        var file = input.files.length > 0 ? input.files[0] : null;

        if (file === null) {
            return;
        }
        // The same file can be chosen again after a correction.
        input.value = '';
        closeAlert();
        if (file.size > Number(form.dataset.pgnMax)) {
            byId('pgn').value = '';
            describeGame();
            setMessage('pgn-message', 'This file is too large to be analyzed here.', 'error');
            return;
        }
        file.arrayBuffer().then(function (bytes) {
            // A leading byte order mark is not part of the game.
            byId('pgn').value = decodeGame(bytes).replace(/^\uFEFF/, '');
            describeGame();
        }).catch(function () {
            setMessage('pgn-message', 'This file could not be read.', 'error');
        });
    }

    function submit(event) {
        var button = byId('submit');

        event.preventDefault();
        closeAlert();
        if (origin() === 'pgn' && byId('pgn').value.trim() === '') {
            alertPlayer('Paste a game first.');
            return;
        }
        if (origin() === 'lichess' && byId('source').value.trim() === '') {
            alertPlayer('Give the address of a Lichess game first.');
            return;
        }
        // A game that the page read and found unfinished stays here: no
        // analysis is started for it. The area is read again, in case
        // it changed since the last look.
        describeGame();
        if (unfinished) {
            alertPlayer(UNFINISHED);
            return;
        }
        // The bound of the front, known before the journey: the server
        // would refuse the game all the same.
        if (origin() === 'pgn'
                && new window.TextEncoder().encode(byId('pgn').value).length
                    > Number(form.dataset.pgnMax)) {
            alertPlayer('This game is too large to be analyzed here.');
            return;
        }
        saveSettings();
        button.disabled = true;
        limited(SUBMIT_SECONDS, function (signal) {
            return window.fetch('submit.php', {
                method: 'POST',
                body: buildRequest(),
                credentials: 'same-origin',
                cache: 'no-store',
                signal: signal
            }).then(function (response) {
                return response.json().then(function (answer) {
                    return { code: response.status, answer: answer };
                });
            });
        }).then(function (got) {
            button.disabled = false;
            if (got.code === 202 && typeof got.answer.id === 'string') {
                startWaiting(got.answer.id);
            } else if (got.answer.status === 'busy') {
                alertPlayer('Another analysis is under way on the server, '
                    + 'and it only runs one at a time. Try again in a few minutes.');
            } else if (got.answer.status === 'unavailable') {
                alertPlayer('The analysis service is not available right now. '
                    + 'Try again later.');
            } else {
                alertPlayer(got.answer.message || 'The request was refused.');
            }
        }).catch(function () {
            button.disabled = false;
            alertPlayer('The server could not be reached. Check your connection, then try again.');
        });
    }

    // -----------------------------------------------------------------
    // Wait
    // -----------------------------------------------------------------

    function startWaiting(id) {
        job = id;
        store('sessionStorage', JOB_KEY, id);
        byId('wait-phase').textContent = 'Waiting for the server.';
        byId('wait-bar').max = 1;
        byId('wait-bar').value = 0;
        setMessage('wait-message', '', '');
        show('wait');
        poll();
    }

    function stopWaiting() {
        window.clearTimeout(pollTimer);
        pollTimer = null;
    }

    function forgetJob() {
        stopWaiting();
        job = null;
        store('sessionStorage', JOB_KEY, null);
    }

    function backToForm(text) {
        forgetJob();
        show('form');
        if (text) {
            alertPlayer(text);
        }
    }

    function showProgress(state) {
        var bar = byId('wait-bar');

        // The server counts plies, half-moves; a player counts moves.
        // The bar keeps the finer count.
        if (state.phase === 'stockfish' && state.total > 0) {
            byId('wait-phase').textContent = 'Stockfish evaluates the game: move '
                + Math.ceil(state.done / 2) + ' of ' + Math.ceil(state.total / 2)
                + '. This is the longest part.';
            bar.max = state.total;
            // The ply under way is not finished yet.
            bar.value = Math.max(0, state.done - 1);
        } else if (state.phase === 'explorer') {
            byId('wait-phase').textContent = 'Opening statistics: move '
                + Math.ceil(state.done / 2) + ' of ' + Math.ceil(state.total / 2)
                + ' at most.';
            bar.max = 1;
            bar.value = 0;
        } else {
            byId('wait-phase').textContent = 'The analysis is starting.';
        }
        setMessage('wait-message', state.message || '', '');
    }

    /** Tells the server that the result is fetched: it erases it. */
    function release(id) {
        var fields = new URLSearchParams();

        fields.set('id', id);
        // Without an answer, the server erases the result by itself
        // after a while: nothing to do, and nothing to tell.
        window.fetch('release.php', {
            method: 'POST',
            body: fields,
            credentials: 'same-origin',
            cache: 'no-store'
        }).catch(function () {});
    }

    /**
     * Takes the archive from the server and keeps it in the page.
     *
     * @param {string} id Identifier of the analysis.
     * @returns {Promise} Resolved once the archive is held.
     */
    function fetchArchive(id) {
        var link = byId('download');

        // An answer that never ends must not hold the result for ever:
        // past the delay the fetch fails, and the link falls back on the
        // server.
        return limited(ARCHIVE_SECONDS, function (signal) {
            return window.fetch('download.php?id=' + encodeURIComponent(id), {
                credentials: 'same-origin',
                cache: 'no-store',
                signal: signal
            }).then(function (response) {
                var named = /filename="([A-Za-z0-9.-]+)"/.exec(
                    response.headers.get('Content-Disposition') || ''
                );
                if (!response.ok) {
                    throw new Error('archive not served');
                }
                link.download = named ? named[1] : 'analysis.zip';
                return response.blob();
            });
        }).then(function (blob) {
            archiveUrl = window.URL.createObjectURL(blob);
            link.href = archiveUrl;
            link.textContent = 'Save the archive again';
            link.classList.remove('btn-waiting');
            // The player asked for the archive: it is handed over at
            // once, as a download, without waiting for a click. The link
            // stays, for a browser that held the download back or a
            // player who lost the file.
            link.click();
        });
    }

    function showResult(state) {
        var withArchive = state.archive === true;
        var id = job;
        var link = byId('download');

        stopWaiting();
        byId('prompt').value = state.prompt;
        link.hidden = !withArchive;
        link.removeAttribute('href');
        link.textContent = 'Fetching the archive...';
        link.classList.add('btn-waiting');
        byId('result-how').textContent = withArchive
            ? 'Your browser saves the archive. Paste this prompt into a '
                + 'conversation with an AI, with the archive as an attachment.'
            : 'Paste this prompt into a conversation with an AI: it carries '
                + 'the game and the evaluations, no attachment is needed.';
        setMessage('result-message', '', '');
        byId('result-warning').textContent = RESULT_HELD;
        resultPending = true;
        // Not before the archive is in the page: leaving the result
        // while it is fetched would hand over a download on the form.
        byId('another').disabled = withArchive;
        show('result');

        // The page now holds the prompt. Once it holds the archive too,
        // the server erases both, and the analysis is forgotten here: a
        // reload must not ask for a result that is gone.
        (withArchive ? fetchArchive(id) : Promise.resolve()).then(function () {
            byId('another').disabled = false;
            release(id);
            if (job === id) {
                job = null;
                store('sessionStorage', JOB_KEY, null);
            }
        }).catch(function () {
            // The archive stays on the server for a while: the link
            // falls back on it, and the server will erase it by itself.
            byId('another').disabled = false;
            link.href = 'download.php?id=' + encodeURIComponent(id);
            link.textContent = 'Download the archive';
            link.classList.remove('btn-waiting');
            // Nothing was saved, and the result is still on the server:
            // the page says what is true.
            byId('result-how').textContent = 'Download the archive with the link '
                + 'below, then paste this prompt into a conversation with an AI, '
                + 'with the archive as an attachment.';
            byId('result-warning').textContent = RESULT_ON_SERVER;
        });
    }

    /** Leaves the result: the page forgets it. */
    function another() {
        resultPending = false;
        byId('prompt').value = '';
        if (archiveUrl !== null) {
            window.URL.revokeObjectURL(archiveUrl);
            archiveUrl = null;
        }
        // Another game starts from an empty form: the game and what was
        // said about it go away, the answers kept in the browser come
        // back.
        form.reset();
        loadSettings();
        switchOrigin();
        askFormality();
        backToForm('');
    }

    function handleState(code, state) {
        if (code === 404 || state.status === 'unknown') {
            backToForm('This analysis is no longer on the server: it was interrupted '
                + 'because the page stopped asking for news, or its result has expired.');
        } else if (state.status === 'done') {
            showResult(state);
        } else if (state.status === 'refused') {
            // The page has the answer: the server can forget the request.
            release(job);
            backToForm(state.message || 'The request was refused.');
        } else if (state.status === 'failed') {
            release(job);
            backToForm('The server could not complete the analysis. Try again later.');
        } else if (code === 400) {
            // The identifier itself is refused: asking again changes
            // nothing.
            backToForm('This analysis cannot be followed any more. Start it again.');
        } else {
            if (state.status === 'running') {
                showProgress(state);
            } else if (code !== 200) {
                // An error of the server: the analysis may well go on.
                setMessage('wait-message', 'The server answered with an error, trying again...', 'error');
            }
            pollTimer = window.setTimeout(poll, POLL_SECONDS * 1000);
        }
    }

    function poll() {
        var asked = job;

        if (asked === null) {
            return;
        }
        // A page that takes an analysis back after a reload says so
        // until the server has heard it: the departure that the reload
        // announced is cancelled.
        limited(POLL_SECONDS_MAX, function (signal) {
            return window.fetch('status.php?id=' + encodeURIComponent(asked) + (comeback ? '&back=1' : ''), {
                credentials: 'same-origin',
                cache: 'no-store',
                signal: signal
            }).then(function (response) {
                return response.json().then(function (state) {
                    return { code: response.status, state: state };
                });
            });
        }).then(function (got) {
            comeback = false;
            if (job === asked) {
                handleState(got.code, got.state);
            }
        }).catch(function () {
            // The network, or an answer that is not JSON: the analysis
            // goes on, the page simply asks again.
            if (job === asked) {
                setMessage('wait-message', 'Connection lost, trying again...', 'error');
                pollTimer = window.setTimeout(poll, POLL_SECONDS * 1000);
            }
        });
    }

    // -----------------------------------------------------------------
    // Result
    // -----------------------------------------------------------------

    function copyPrompt() {
        var area = byId('prompt');

        function copied() {
            setMessage('result-message', 'Prompt copied.', 'success');
        }

        function copyBySelection() {
            area.focus();
            area.select();
            if (document.execCommand('copy')) {
                copied();
            } else {
                setMessage('result-message',
                    'The prompt is selected: copy it with Ctrl+C.', '');
            }
        }

        if (window.navigator.clipboard && window.navigator.clipboard.writeText) {
            window.navigator.clipboard.writeText(area.value).then(copied, copyBySelection);
        } else {
            copyBySelection();
        }
    }


    // -----------------------------------------------------------------
    // Start
    // -----------------------------------------------------------------

    form.addEventListener('submit', submit);
    byId('pgn').addEventListener('input', describeGameSoon);
    byId('pgn-file').addEventListener('change', openGameFile);
    byId('usernames').addEventListener('input', describeGameSoon);
    byId('source').addEventListener('input', describeGameSoon);
    // Choosing a side brings the name fields, which need one.
    Array.prototype.forEach.call(form.elements.side, function (radio) {
        radio.addEventListener('change', function () {
            askWhatIsMissing(shownHeaders);
        });
    });
    byId('language').addEventListener('change', askFormality);
    byId('forget').addEventListener('click', forgetSettings);
    byId('alert-close').addEventListener('click', closeAlert);
    byId('copy').addEventListener('click', copyPrompt);
    byId('another').addEventListener('click', another);
    Array.prototype.forEach.call(form.elements.origin, function (radio) {
        radio.addEventListener('change', switchOrigin);
    });

    // Leaving the page during the wait loses the analysis, and leaving
    // it with a result loses the result, which is no longer on the
    // server: the browser asks for a confirmation.
    window.addEventListener('beforeunload', function (event) {
        if (job !== null || resultPending) {
            event.preventDefault();
            event.returnValue = '';
        }
    });

    // A page that goes away while the server still holds its analysis,
    // running or done, says that it is leaving: the server stops the
    // analysis, or erases its result, a few seconds later, instead of
    // waiting for a much longer delay. A reload goes through here too:
    // the page comes back, says so with its first request for news, and
    // the server carries on. "Leaving" is never "I hold the result":
    // only release() says that, once the page really holds it.
    window.addEventListener('pagehide', function () {
        var fields;

        if (job === null || !window.navigator.sendBeacon) {
            return;
        }
        fields = new URLSearchParams();
        fields.set('id', job);
        fields.set('leaving', '1');
        window.navigator.sendBeacon('release.php', fields);
    });

    loadSettings();
    switchOrigin();
    askFormality();
    // chess.js arrives as a module, after this script: the game that the
    // browser kept in the form is read once everything is loaded.
    window.addEventListener('load', describeGame);

    // An analysis left under way by a reload of the page is taken back.
    (function () {
        var kept = recall('sessionStorage', JOB_KEY);
        if (kept && /^[0-9a-f]{32}$/.test(kept)) {
            comeback = true;
            startWaiting(kept);
        }
    }());
}());
