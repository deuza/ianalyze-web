<?php

/**
 * release.php - the page has fetched the result: it can be erased.
 *
 * Expected field, by POST: id, the identifier given by submit.php.
 *
 * Nothing is deleted here: a mark is left for the worker, which erases
 * the analysis at its next round. A result that nobody releases is
 * erased all the same, after a delay.
 *
 * Answers: 204 once the mark is left, 404 {"status": "unknown"} when
 * there is no such analysis, 409 while it is still running.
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
if ($state['status'] === 'running') {
    // A mark left now would erase the result the moment it is written.
    iaw_json(409, ['status' => 'error', 'message' => 'The analysis is still running.']);
}

iaw_mark('done', $id);
http_response_code(204);
header('Cache-Control: no-store');
