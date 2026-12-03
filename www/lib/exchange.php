<?php

/**
 * exchange.php - what the entry points share: the exchange directory.
 *
 * The web front never runs the engine and never reads the token. It
 * drops a request in the exchange directory, where the worker takes it,
 * and reads there the state and the result that the worker writes (see
 * ianalyze_web/worker.py):
 *
 *     incoming/request.json   the single slot: the request being served
 *     incoming/beat.<id>      heartbeat of the page
 *     incoming/done.<id>      the page holds the result
 *     incoming/gone.<id>      the page is leaving, whatever the state
 *     incoming/back.<id>      the page is back, after a reload
 *     jobs/<id>/state.json    progress, then outcome
 *     jobs/<id>/*.zip, *.prompt.txt
 *
 * incoming/ is the only place written here. Nothing is ever deleted
 * here, except the temporary file of a request: erasing is the business
 * of the worker.
 *
 * No session, no cookie, no database: an analysis is known by its
 * identifier alone, 32 hexadecimal digits drawn at the deposit.
 */

declare(strict_types=1);

// This file is an include, never an entry point: without the constant
// set by an entry point, it stops at once. The lock therefore does not
// depend on any web server configuration.
if (!defined('IAW_ENTRY')) {
    http_response_code(403);
    exit(1);
}

// A warning sent before the headers would break a JSON answer or a zip:
// nothing is ever displayed, whatever php.ini says.
ini_set('display_errors', '0');

/** Default exchange directory, that of the worker. */
const IAW_EXCHANGE_DIR = '/run/ianalyze-web';

/** Environment variable that names another exchange directory. */
const IAW_EXCHANGE_ENV = 'IANALYZE_WEB_EXCHANGE';

/**
 * Largest PGN accepted here, in bytes. A wide guard: the real bound,
 * max_pgn_bytes, is a setting of the server that only the worker reads,
 * and its refusal comes back through the state.
 */
const IAW_PGN_BYTES_MAX = 200000;

/** Longest answer, in characters: MAX_ANSWER of answers.py. */
const IAW_ANSWER_MAX = 255;

/**
 * Fields of the answers, those of ANSWER_FIELDS in answers.py. Anything
 * else in a request is refused: an allow list, not a filter.
 */
const IAW_ANSWER_FIELDS = [
    'usernames',
    'rating',
    'usual_time_control',
    'annotator',
    'side',
    'player_name',
    'opponent_name',
    'game_time_control',
    'scope',
    'goal',
    'context',
    'comments',
    'language',
    'formality',
    'commentary',
    'tone',
];

/**
 * Languages offered for the analysis: the code sent, the name shown.
 * The list of LANGUAGES in answers.py, which alone decides: the page
 * only offers it. The first one is the default.
 */
const IAW_LANGUAGES = [
    'en' => 'English',
    'ar' => 'Arabic',
    'zh' => 'Chinese',
    'nl' => 'Dutch',
    'fr' => 'French',
    'de' => 'German',
    'it' => 'Italian',
    'pt' => 'Portuguese',
    'ru' => 'Russian',
    'es' => 'Spanish',
];

/** Phases that a running analysis reports. */
const IAW_PHASES = ['starting', 'explorer', 'stockfish'];

/**
 * Sends a JSON answer and stops.
 *
 * @param  int                  $status  HTTP status code.
 * @param  array<string, mixed> $body    Object sent.
 * @param  array<string, string> $headers Extra headers.
 * @return never
 */
function iaw_json(int $status, array $body, array $headers = [])
{
    http_response_code($status);
    header('Content-Type: application/json; charset=utf-8');
    header('Cache-Control: no-store');
    header('X-Content-Type-Options: nosniff');
    foreach ($headers as $name => $value) {
        header($name . ': ' . $value);
    }
    echo json_encode(
        $body,
        JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES | JSON_INVALID_UTF8_SUBSTITUTE
    ), "\n";
    exit;
}

/**
 * Refuses a request with a reason meant for the player.
 *
 * @param  string $message Explanation.
 * @param  int    $status  HTTP status code, 400 by default.
 * @return never
 */
function iaw_refuse(string $message, int $status = 400)
{
    iaw_json($status, ['status' => 'error', 'message' => $message]);
}

/**
 * Checks the shape of the request: the method, and nothing after the
 * name of the script.
 *
 * @param string $method The only method accepted, GET or POST.
 */
function iaw_expect(string $method): void
{
    $pathInfo = $_SERVER['PATH_INFO'] ?? '';
    if ($pathInfo !== '') {
        iaw_refuse('Not found.', 404);
    }
    $received = $_SERVER['REQUEST_METHOD'] ?? '';
    // HEAD is GET without the body: probes and "curl -I" send it, and the
    // web server drops the body by itself.
    if ($received === 'HEAD' && $method === 'GET') {
        return;
    }
    if ($received !== $method) {
        iaw_json(
            405,
            ['status' => 'error', 'message' => 'Method not allowed.'],
            ['Allow' => $method === 'GET' ? 'GET, HEAD' : $method]
        );
    }
}

/**
 * Refuses a request sent by the page of another site: a form elsewhere
 * must not start an analysis here in the name of a visitor.
 *
 * Browsers send Origin with a POST made by a page, and Sec-Fetch-Site
 * with every request over HTTPS. A client that sends neither, curl for
 * example, is not a browser acting behind the back of its user.
 *
 * Only the deposit is guarded this way: the other entry points ask for
 * the identifier of an analysis, which is the key.
 */
function iaw_same_site_only(): void
{
    $site = $_SERVER['HTTP_SEC_FETCH_SITE'] ?? '';
    if (is_string($site) && $site !== '' && !in_array($site, ['same-origin', 'none'], true)) {
        iaw_refuse('Request from another site refused.', 403);
    }
    // The browser itself says the request comes from this site, in a
    // header that a page cannot set. Origin is then not looked at: under
    // the policy "no-referrer" of the server, a browser may send
    // "Origin: null" with a request made by navigator.sendBeacon.
    if ($site === 'same-origin') {
        return;
    }
    $origin = $_SERVER['HTTP_ORIGIN'] ?? '';
    if (!is_string($origin) || $origin === '') {
        return;
    }
    $host = $_SERVER['HTTP_HOST'] ?? '';
    $authority = preg_replace('#\Ahttps?://#', '', $origin);
    if (!is_string($host) || $host === '' || $authority !== $host) {
        iaw_refuse('Request from another site refused.', 403);
    }
}

/**
 * Reads a request parameter as a string, and as a string only.
 *
 * A request such as pgn[]=x makes PHP build an array: it is read as
 * missing, so that no code ever handles anything but a string.
 *
 * @param  array<mixed> $source $_GET or $_POST.
 * @param  string       $name   Name of the parameter.
 * @return string|null          The value, null when missing or not a string.
 */
function iaw_param(array $source, string $name): ?string
{
    $value = $source[$name] ?? null;

    return is_string($value) ? $value : null;
}

/**
 * True for a text in valid UTF-8 of at most $max characters. A single
 * expression checks both: the u modifier makes it fail on invalid UTF-8.
 */
function iaw_is_text(string $value, int $max): bool
{
    return preg_match('/\A.{0,' . $max . '}\z/us', $value) === 1;
}

/**
 * True for an identifier: 32 hexadecimal digits, lowercase. Anchored
 * with \A and \z, never ^ and $, which tolerate a trailing line feed.
 */
function iaw_is_id(string $id): bool
{
    return preg_match('/\A[0-9a-f]{32}\z/', $id) === 1;
}

/**
 * Reads the identifier of the request, or refuses it.
 *
 * @param  array<mixed> $source $_GET or $_POST.
 * @return string
 */
function iaw_id(array $source): string
{
    $id = iaw_param($source, 'id');
    if ($id === null || !iaw_is_id($id)) {
        iaw_refuse('Identifier missing or badly formed.');
    }

    return $id;
}

/** Path of the exchange directory. */
function iaw_exchange(): string
{
    $named = getenv(IAW_EXCHANGE_ENV);

    return is_string($named) && $named !== '' ? rtrim($named, '/') : IAW_EXCHANGE_DIR;
}

/** Folder of an analysis: only ever built from a checked identifier. */
function iaw_job_dir(string $id): string
{
    return iaw_exchange() . '/jobs/' . $id;
}

/**
 * Reads a small file that the worker wrote, without following a
 * symbolic link.
 *
 * @return string|null Its content, null if it cannot be read.
 */
function iaw_read(string $path): ?string
{
    if (is_link($path) || !is_file($path)) {
        return null;
    }
    $content = @file_get_contents($path);

    return $content === false ? null : $content;
}

/**
 * State of an analysis, as the worker wrote it.
 *
 * @return array<string, mixed>|null Null when there is none: unknown
 *                                   identifier, analysis abandoned or
 *                                   expired.
 */
function iaw_state(string $id): ?array
{
    $raw = iaw_read(iaw_job_dir($id) . '/state.json');
    if ($raw === null) {
        return null;
    }
    $state = json_decode($raw, true);
    if (!is_array($state) || !is_string($state['status'] ?? null)) {
        return null;
    }

    return $state;
}

/**
 * True if the slot holds the request of this identifier: it is dropped,
 * and the worker has not taken it yet.
 */
function iaw_in_slot(string $id): bool
{
    $raw = iaw_read(iaw_exchange() . '/incoming/request.json');
    if ($raw === null) {
        return false;
    }
    $request = json_decode($raw, true);

    return is_array($request) && ($request['id'] ?? null) === $id;
}

/**
 * Name of a file of the result, checked: the worker gives it in the
 * state, and only the two forms that a collection writes are accepted.
 *
 * @param  mixed  $name      Name read in the state.
 * @param  string $extension "zip" or "prompt.txt".
 * @return string|null       The name, null if it is not one.
 */
function iaw_result_name($name, string $extension): ?string
{
    $pattern = '/\Aanalysis-[A-Za-z0-9]+-[0-9]{8}-[0-9]{6}\.' . preg_quote($extension, '/') . '\z/';
    if (!is_string($name) || preg_match($pattern, $name) !== 1) {
        return null;
    }

    return $name;
}

/**
 * Leaves a mark for the worker in incoming/: the heartbeat of the page,
 * the acknowledgement of the result, the departure of the page or its
 * return.
 *
 * @param string $kind "beat", "done", "gone" or "back".
 * @param string $id   Checked identifier.
 */
function iaw_mark(string $kind, string $id): void
{
    // Readable by the group, that of the worker, and by nobody else.
    $previous = umask(0027);
    @touch(iaw_exchange() . '/incoming/' . $kind . '.' . $id);
    umask($previous);
}
