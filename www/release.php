<?php

/**
 * release.php - the page lets go of an analysis.
 *
 * Expected field, by POST: id, the identifier given by submit.php.
 *
 * Two moments, one call:
 *
 * - the analysis is done, and the page holds its result: the server can
 *   erase it;
 * - the analysis is still running, and the page is being closed or
 *   reloaded: the server stops it a few seconds later, unless the page
 *   comes back and asks for news again, as a reloaded page does.
 *
 * Nothing is deleted here: a mark is left for the worker, which acts at
 * its next round. Without any call, the worker erases all the same,
 * after a delay.
 *
 * Answers: 204 once the mark is left, 404 {"status": "unknown"} when
 * there is no such analysis.
 */

declare(strict_types=1);

define('IAW_ENTRY', true);

require_once __DIR__ . '/lib/exchange.php';

iaw_expect('POST');
iaw_same_site_only();
$id = iaw_id($_POST);

$state = iaw_state($id);
if ($state === null) {
    iaw_json(404, ['status' => 'unknown']);
}
// Two marks, so that a page that leaves during the analysis never
// erases, by the same mark, a result written a moment later.
iaw_mark($state['status'] === 'running' ? 'gone' : 'done', $id);
http_response_code(204);
header('Cache-Control: no-store');
