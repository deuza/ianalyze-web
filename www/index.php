<?php

/**
 * index.php - the page: the form, the wait, the result.
 *
 * The page takes no parameter and holds no data of its own: the bounds
 * it shows come from lib/exchange.php, and everything else happens in
 * app.js, which talks to submit.php, status.php, download.php and
 * release.php.
 *
 * No inline script and no inline style: the content security policy of
 * the server forbids them. The values coming from PHP travel in the
 * data-* attributes of the form.
 */

declare(strict_types=1);

define('IAW_ENTRY', true);

require_once __DIR__ . '/lib/exchange.php';

iaw_expect('GET');

header('Cache-Control: no-store');
header('X-Content-Type-Options: nosniff');
?>
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>IAnalyze</title>
<link rel="icon" href="favicon.svg" type="image/svg+xml">
<link rel="stylesheet" href="style.css">
</head>
<body>

<header class="page-header">
    <h1>IAnalyze <span aria-hidden="true">&#x1F575;&#xFE0F;</span></h1>
    <p>Gather what an AI needs to analyze your chess game: opening statistics and Stockfish evaluations.</p>
</header>

<!-- Without scripts, nothing here works: the form is sent by app.js. -->
<noscript>
    <div class="alert" role="alert">
        <p>This page needs JavaScript: please enable it for this site.</p>
    </div>
</noscript>

<!-- A message for the player: a refusal, a busy server, an expired result. -->
<div class="alert" id="alert" role="alert" hidden>
    <span id="alert-text"></span>
    <button type="button" id="alert-close" class="btn btn-neutral">Close</button>
</div>

<!-- ------------------------------------------------------------------ -->
<!-- First view: the form                                                -->
<!-- ------------------------------------------------------------------ -->
<form id="form" class="container" action="submit.php" method="post" novalidate
      data-pgn-max="<?= IAW_PGN_BYTES_MAX ?>">

    <div class="card panel panel-wide">

        <section class="block">
            <h2>Your game</h2>
            <div class="choice">
                <label><input type="radio" name="origin" value="pgn" checked> Paste a PGN</label>
                <label><input type="radio" name="origin" value="lichess"> Lichess game</label>
            </div>
            <!--
                A multiline area rather than a text field: a text field
                replaces line breaks with spaces on paste, which would
                mangle a PGN.
            -->
            <div id="origin-pgn">
                <textarea name="pgn" id="pgn" rows="9" autocomplete="off" spellcheck="false"
                          placeholder="Paste your game here, in PGN: a finished game"></textarea>
                <!--
                    A file is read by the browser and put in the area
                    above: it has no name attribute, and is never sent.
                    The server receives the same field as a pasted game.
                -->
                <p class="hint">
                    <label for="pgn-file">Or open a PGN file:</label>
                    <input type="file" id="pgn-file" accept=".pgn,.txt,text/plain">
                </p>
                <p class="message" id="pgn-message" role="status"></p>
            </div>
            <div id="origin-lichess" hidden>
                <input type="text" name="source" id="source" autocomplete="off" spellcheck="false"
                       maxlength="<?= IAW_ANSWER_MAX ?>"
                       placeholder="https://lichess.org/AbCdEfGh">
                <p class="hint">
                    The address of the game, or its identifier of 8 or 12 characters.
                    Lichess gives the names, the ratings and the time control: they are not asked.
                </p>
            </div>
        </section>

        <section class="block">
            <h2>About this game</h2>
            <div class="field" id="field-side" hidden>
                <span class="label">Which side did you play?</span>
                <div class="choice">
                    <label><input type="radio" name="side" value="white"> White</label>
                    <label><input type="radio" name="side" value="black"> Black</label>
                    <label><input type="radio" name="side" value="" checked> Not saying</label>
                </div>
            </div>
            <div class="field" id="field-player-name" hidden>
                <label for="player_name">Your player name</label>
                <input type="text" name="player_name" id="player_name" maxlength="<?= IAW_ANSWER_MAX ?>">
            </div>
            <div class="field" id="field-opponent-name" hidden>
                <label for="opponent_name">Opponent's name</label>
                <input type="text" name="opponent_name" id="opponent_name" maxlength="<?= IAW_ANSWER_MAX ?>">
            </div>
            <div class="field" id="field-game-time-control" hidden>
                <label for="game_time_control">Time control of this game</label>
                <input type="text" name="game_time_control" id="game_time_control"
                       maxlength="<?= IAW_ANSWER_MAX ?>" placeholder="your usual time control">
                <p class="hint">15+10, 14 days, 10 moves in 50 days, 5 days + 36 hours</p>
            </div>
            <div class="field">
                <label for="scope">Scope: the first N moves, or the whole game?</label>
                <input type="text" name="scope" id="scope" maxlength="<?= IAW_ANSWER_MAX ?>"
                       placeholder="the whole game">
            </div>
            <div class="field">
                <label for="goal">What do you want to understand in this game?</label>
                <input type="text" name="goal" id="goal" maxlength="<?= IAW_ANSWER_MAX ?>"
                       placeholder="left open">
            </div>
            <div class="field">
                <label for="context">
                    Particular context: time trouble, fatigue, unknown opening, particular opponent?
                </label>
                <input type="text" name="context" id="context" maxlength="<?= IAW_ANSWER_MAX ?>"
                       placeholder="nothing">
            </div>
            <div class="field">
                <label for="comments">Other comments to include in the final PGN?</label>
                <input type="text" name="comments" id="comments" maxlength="<?= IAW_ANSWER_MAX ?>"
                       placeholder="nothing">
            </div>
        </section>

    </div>

    <div class="card panel">

        <section class="block">
            <h2>About you</h2>
            <div class="field">
                <label for="usernames">Your usernames</label>
                <input type="text" name="usernames" id="usernames" maxlength="<?= IAW_ANSWER_MAX ?>"
                       autocomplete="off" placeholder="MyUsername, OtherUsername">
                <p class="hint">Separated by commas. They tell which side you played.</p>
            </div>
            <div class="field" id="field-rating">
                <label for="rating">Your rating, in approximate Elo points</label>
                <input type="text" name="rating" id="rating" maxlength="4" inputmode="numeric"
                       autocomplete="off" placeholder="unknown">
            </div>
            <div class="field">
                <label for="usual_time_control">Your usual time control</label>
                <input type="text" name="usual_time_control" id="usual_time_control"
                       maxlength="<?= IAW_ANSWER_MAX ?>" autocomplete="off" placeholder="unknown">
                <p class="hint">15+10, 14 days, 10 moves in 50 days, 5 days + 36 hours</p>
            </div>
            <div class="field">
                <label for="annotator">Annotator of the final PGN</label>
                <input type="text" name="annotator" id="annotator" maxlength="<?= IAW_ANSWER_MAX ?>"
                       autocomplete="off" placeholder="the AI names itself">
            </div>
        </section>

        <section class="block">
            <h2>About the analysis</h2>
            <!--
                Closed lists, not texts: these answers are the ones that
                the prompt gives to the AI as instructions. Their codes
                are those of LANGUAGES and CHOICES in answers.py.
            -->
            <div class="field">
                <label for="language">Language of the analysis</label>
                <select name="language" id="language">
<?php foreach (IAW_LANGUAGES as $code => $name) : ?>
                    <option value="<?= $code ?>"><?= $name ?></option>
<?php endforeach; ?>
                </select>
            </div>
            <div class="field" id="field-formality" hidden>
                <label for="formality">How the AI addresses you</label>
                <select name="formality" id="formality">
                    <option value="">The AI chooses</option>
                    <option value="informal">Informal: tu, du, t&uacute;</option>
                    <option value="formal">Formal: vous, Sie, usted</option>
                </select>
            </div>
            <div class="field">
                <label for="commentary">How much commentary</label>
                <select name="commentary" id="commentary">
                    <option value="standard">Standard: 15 to 25 moves</option>
                    <option value="light">Light: 8 to 12 moves</option>
                    <option value="detailed">Detailed: 25 to 40 moves</option>
                </select>
            </div>
            <div class="field">
                <label for="tone">Tone</label>
                <select name="tone" id="tone">
                    <option value="friendly">Friendly</option>
                    <option value="direct">Direct: nothing is softened</option>
                </select>
            </div>
            <p class="hint">
                Your answers about you and about the analysis are kept in
                this browser for your next game, never on the server.
                <button type="button" id="forget" class="link">Forget them and clear the form</button>
            </p>
        </section>

        <section class="block">
            <h2>What you get</h2>
            <div class="choice choice-column">
                <label><input type="radio" name="route" value="zip" checked>
                    <span>An archive and its prompt, for Claude<br><em>(see below)</em></span></label>
                <label><input type="radio" name="route" value="prompt">
                    A short prompt alone, for any other AI</label>
            </div>
            <!-- Folded by default, opened by the browser: no script. -->
            <details class="hint">
                <summary>Which one?</summary>
                In the trials of the author, only
                <a href="https://claude.ai/" target="_blank" rel="noopener noreferrer">Claude</a>
                (Anthropic) made
                full use of the archive: each time, it returned an
                annotated game that passed every check. Take the archive
                if you use Claude. The short prompt is the fallback for
                the other AIs, which do rather well with it: it is pasted
                as it is, without an attachment. Their stories are
                sometimes fanciful, but the figures come from Stockfish,
                not from them: trust the figures.
            </details>
            <p class="hint">
                Either way, the AI returns your game annotated move by
                move, in PGN: a game made to teach, to be opened in
                <a href="https://scidvspc.sourceforge.net/" target="_blank" rel="noopener noreferrer">Scid vs. PC</a>
                or in any other chess program.
            </p>
        </section>

        <p class="warning">
            The analysis takes a few minutes, more for a long game. You
            can switch to another tab or window meanwhile: it goes on. It
            is stopped and erased if you close this tab, or if your
            browser puts it to sleep.
        </p>

        <button type="submit" id="submit" class="btn btn-success btn-wide">Analyze this game</button>

    </div>

</form>

<!-- ------------------------------------------------------------------ -->
<!-- Second view: the wait                                               -->
<!-- ------------------------------------------------------------------ -->
<div id="wait" class="container" hidden>
    <div class="card panel panel-wide">
        <section class="block">
            <h2>Analysis under way</h2>
            <p id="wait-phase">Waiting for the server.</p>
            <progress id="wait-bar" max="1" value="0"></progress>
            <p class="message" id="wait-message" role="status"></p>
        </section>
        <p class="warning">
            You can switch to another tab or window: the analysis goes
            on. If you close this tab, or if your browser puts it to
            sleep, the analysis is stopped and erased.
        </p>
    </div>
</div>

<!-- ------------------------------------------------------------------ -->
<!-- Third view: the result                                              -->
<!-- ------------------------------------------------------------------ -->
<div id="result" class="container" hidden>
    <div class="card panel panel-wide">
        <section class="block">
            <h2>Your prompt</h2>
            <p id="result-how"></p>
            <textarea id="prompt" rows="16" readonly spellcheck="false"></textarea>
            <div class="toolbar">
                <button type="button" id="copy" class="btn btn-info">Copy the prompt</button>
                <a id="download" class="btn btn-success" download hidden>Save the archive again</a>
                <button type="button" id="another" class="btn btn-neutral">Analyze another game</button>
            </div>
            <p class="message" id="result-message" role="status"></p>
        </section>
        <p class="warning" id="result-warning">
            Your result is no longer on the server: it only exists in
            this page. Copy the prompt, and check that the archive is
            saved, before you close or reload it.
        </p>
    </div>
</div>

<footer class="page-footer">
    With ❤️ by <a href="https://github.com/deuza" target="_blank" rel="noopener noreferrer">DeuZa</a> -
    Program under licence
    <a href="https://creativecommons.org/publicdomain/zero/1.0/" target="_blank" rel="noopener noreferrer">CC0</a>
    available here :
    <a href="https://github.com/deuza/ianalyze-web" target="_blank" rel="noopener noreferrer">github.com/deuza/ianalyze-web/</a>
</footer>

<!--
    No inline script: the content security policy set by the server
    forbids them. chess-module.js exposes chess.js to app.js.
-->
<script type="module" src="chess-module.js"></script>
<script src="app.js"></script>

</body>
</html>
