<?php

/**
 * release.php - the page lets go of an analysis.
 *
 * Expected field, by POST: id, the identifier given by submit.php.
 * Optional: leaving=1, from a page that is being closed or reloaded.
 *
 * Two things a page can say, and they are not the same:
 *
 * - "I hold the result" (no leaving): the server can erase it. Refused
 *   while the analysis runs: there is no result to hold yet.
 * - "I am leaving" (leaving=1), sent by navigator.sendBeacon when the
 *   page goes away, whatever the state of the analysis: the server stops
 *   it, or erases its result, a few seconds later, unless the page comes
 *   back and says so, as a reloaded page does.
 *
 * The two were once one call, told apart by the state of the analysis:
 * a page reloaded just as its analysis ended then said "I hold the
 * result" without having it, and the result was erased.
 *
 * Nothing is deleted here: a mark is left for the worker, which acts at
 * its next round. Without any call, the worker erases all the same,
 * after a delay.
 *
 * The identifier is the key: whoever knows it can already read and keep
 * the analysis, so the origin of the request is not looked at here. A
 * departure sent by sendBeacon from a page served over plain HTTP may
 * carry no usable origin at all.
 *
 * Answers: 204 once the mark is left, 409 for a result claimed while the
 * analysis runs, 404 {"status": "unknown"} when there is no such
 * analysis.
 */

declare(strict_types=1);

define('IAW_ENTRY', true);

require_once __DIR__ . '/lib/exchange.php';

iaw_expect('POST');
$id = iaw_id($_POST);

$state = iaw_state($id);
if ($state === null) {
    iaw_json(404, ['status' => 'unknown']);
}
if (iaw_param($_POST, 'leaving') === '1') {
    iaw_mark('gone', $id);
} elseif ($state['status'] === 'running') {
    iaw_json(409, ['status' => 'error', 'message' => 'The analysis is still running.']);
} else {
    iaw_mark('done', $id);
}
http_response_code(204);
header('Cache-Control: no-store');
