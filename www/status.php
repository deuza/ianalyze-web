<?php

/**
 * status.php - state of an analysis, and heartbeat of the page.
 *
 * Expected parameter, by GET: id, the identifier given by submit.php.
 * Optional: back=1, from a page that takes its analysis back after a
 * reload, which cancels the departure that the reload announced.
 *
 * Each call tells the worker that the page is still there: without news
 * for a while, the worker stops the analysis and erases it.
 *
 * Answers, in JSON:
 *
 *   {"status": "queued"}    dropped, not taken by the worker yet
 *   {"status": "running", "phase", "done", "total", "message"}
 *   {"status": "done", "prompt": "...", "archive": true or false}
 *   {"status": "refused", "message": "..."}   the request of the player
 *   {"status": "failed"}                       the server
 *   404 {"status": "unknown"}   no such analysis: wrong identifier,
 *                               analysis abandoned, result expired
 */

declare(strict_types=1);

define('IAW_ENTRY', true);

require_once __DIR__ . '/lib/exchange.php';

iaw_expect('GET');
$id = iaw_id($_GET);

$state = iaw_state($id);
if ($state === null) {
    if (iaw_in_slot($id)) {
        iaw_json(200, ['status' => 'queued']);
    }
    iaw_json(404, ['status' => 'unknown']);
}

// Only for an analysis that exists: a made-up identifier leaves nothing
// in the exchange directory.
iaw_mark('beat', $id);

// A reloaded page says so with its first question: the worker then
// knows that the departure it was told of a moment ago is cancelled.
if (iaw_param($_GET, 'back') === '1') {
    iaw_mark('back', $id);
}

switch ($state['status']) {
    case 'running':
        $phase = $state['phase'] ?? '';
        iaw_json(200, [
            'status'  => 'running',
            'phase'   => in_array($phase, IAW_PHASES, true) ? $phase : 'starting',
            'done'    => is_int($state['done'] ?? null) ? $state['done'] : 0,
            'total'   => is_int($state['total'] ?? null) ? $state['total'] : 0,
            'message' => is_string($state['message'] ?? null) ? $state['message'] : '',
        ]);
        // iaw_json() never returns.

    case 'done':
        $name   = iaw_result_name($state['prompt'] ?? null, 'prompt.txt');
        $prompt = $name === null ? null : iaw_read(iaw_job_dir($id) . '/' . $name);
        if ($prompt === null) {
            // Erased between the two readings: the result has expired.
            iaw_json(404, ['status' => 'unknown']);
        }
        iaw_json(200, [
            'status'  => 'done',
            'prompt'  => $prompt,
            'archive' => iaw_result_name($state['archive'] ?? null, 'zip') !== null,
        ]);
        // iaw_json() never returns.

    case 'refused':
        iaw_json(200, [
            'status'  => 'refused',
            'message' => is_string($state['message'] ?? null) ? $state['message'] : '',
        ]);
        // iaw_json() never returns.

    default:
        iaw_json(200, ['status' => 'failed']);
}
