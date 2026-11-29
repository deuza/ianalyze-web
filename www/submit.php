<?php

/**
 * submit.php - deposit of a request.
 *
 * Expected fields, by POST:
 *
 *   pgn     the game, pasted; or
 *   source  the address or the identifier of a Lichess game
 *   route   zip (archive and prompt) or prompt (short prompt alone)
 *   ...     the answers of the player: see IAW_ANSWER_FIELDS
 *
 * Only the shape is checked here: the fields, their type, their size.
 * The game and the answers themselves are judged by the collection,
 * whose refusal comes back through status.php.
 *
 * Answers, in JSON:
 *
 *   202  {"status": "queued", "id": "..."}   the request is dropped
 *   503  {"status": "busy"}                  an analysis is under way
 *   503  {"status": "unavailable"}           the worker is not running
 *   400  {"status": "error", "message"}      the request is refused
 */

declare(strict_types=1);

define('IAW_ENTRY', true);

require_once __DIR__ . '/lib/exchange.php';

iaw_expect('POST');
iaw_same_site_only();

// Allow list of the fields: an unknown one refuses the request, rather
// than being dropped without a word.
$known = array_merge(['pgn', 'source', 'route'], IAW_ANSWER_FIELDS);
foreach (array_keys($_POST) as $name) {
    if (!in_array($name, $known, true)) {
        iaw_refuse('Unknown field in the request.');
    }
}

$pgn    = iaw_param($_POST, 'pgn');
$source = iaw_param($_POST, 'source');
// An empty field is a field left empty: the form sends both.
$pgn    = ($pgn !== null && trim($pgn) !== '') ? $pgn : null;
$source = ($source !== null && trim($source) !== '') ? trim($source) : null;

if ($pgn === null && $source === null && $_POST === [] && (int) ($_SERVER['CONTENT_LENGTH'] ?? 0) > 0) {
    // A body was sent and PHP kept nothing of it: larger than its
    // post_max_size. The page checks the size before sending.
    iaw_refuse('This request is too large.', 413);
}
if (($pgn === null) === ($source === null)) {
    iaw_refuse('Give either a game (PGN) or a Lichess address, not both.');
}
if ($pgn !== null && strlen($pgn) > IAW_PGN_BYTES_MAX) {
    iaw_refuse('PGN too large.');
}
if ($source !== null && !iaw_is_text($source, IAW_ANSWER_MAX)) {
    iaw_refuse('Lichess address too long, or not valid UTF-8.');
}

$route = iaw_param($_POST, 'route') ?? 'zip';
if (!in_array($route, ['zip', 'prompt'], true)) {
    iaw_refuse('Unknown route.');
}

$answers = [];
foreach (IAW_ANSWER_FIELDS as $name) {
    if (!array_key_exists($name, $_POST)) {
        continue;
    }
    $value = iaw_param($_POST, $name);
    if ($value === null || !iaw_is_text($value, IAW_ANSWER_MAX)) {
        iaw_refuse('Answer too long, or not valid UTF-8: ' . $name . '.');
    }
    $answers[$name] = $value;
}

$id      = bin2hex(random_bytes(16));
$address = $_SERVER['REMOTE_ADDR'] ?? '';
$request = [
    'id'          => $id,
    'ip'          => is_string($address) ? substr($address, 0, 64) : '',
    'prompt_only' => $route === 'prompt',
    // An object even when empty: an empty PHP array encodes as a list.
    'answers'     => (object) $answers,
];
if ($pgn !== null) {
    // In base64: a PGN may not be UTF-8, which JSON cannot carry.
    $request['pgn_base64'] = base64_encode($pgn);
} else {
    $request['source'] = $source;
}

$incoming = iaw_exchange() . '/incoming';
if (!is_dir($incoming)) {
    // The exchange directory goes away with the worker.
    iaw_json(503, ['status' => 'unavailable']);
}

// The request is written whole under a temporary name, then linked to
// the slot: the link fails if the slot is taken, and the worker never
// sees a request half written. The temporary name carries the
// identifier, which nobody else can draw.
$temporary = $incoming . '/request.' . $id . '.tmp';
$previous  = umask(0027);
$file      = @fopen($temporary, 'x');
umask($previous);
if ($file === false) {
    iaw_json(503, ['status' => 'unavailable']);
}
$encoded = json_encode($request, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES);
$written = is_string($encoded) && fwrite($file, $encoded) === strlen($encoded);
fclose($file);
if (!$written) {
    @unlink($temporary);
    iaw_json(503, ['status' => 'unavailable']);
}

$slot   = $incoming . '/request.json';
$linked = @link($temporary, $slot);
@unlink($temporary);
if (!$linked) {
    if (file_exists($slot) || is_link($slot)) {
        iaw_json(503, ['status' => 'busy'], ['Retry-After' => '60']);
    }
    iaw_json(503, ['status' => 'unavailable']);
}

iaw_json(202, ['status' => 'queued', 'id' => $id]);
