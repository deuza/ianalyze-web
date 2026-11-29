<?php

/**
 * download.php - the archive of a finished analysis.
 *
 * Expected parameter, by GET: id, the identifier given by submit.php.
 *
 * The archive stays available after a download: it is the page that
 * tells, through release.php, that the result is fetched. A download
 * cut short therefore loses nothing.
 */

declare(strict_types=1);

define('IAW_ENTRY', true);

require_once __DIR__ . '/lib/exchange.php';

iaw_expect('GET');
$id = iaw_id($_GET);

$state = iaw_state($id);
$name  = ($state !== null && $state['status'] === 'done')
    ? iaw_result_name($state['archive'] ?? null, 'zip')
    : null;
$path  = $name === null ? null : iaw_job_dir($id) . '/' . $name;
if ($path === null || is_link($path) || !is_file($path)) {
    iaw_json(404, ['status' => 'unknown']);
}

// The worker may erase the analysis between the two calls: no warning,
// which would write the path, hence the identifier, in the log of PHP.
$size = @filesize($path);
$file = @fopen($path, 'rb');
if ($size === false || $file === false) {
    iaw_json(404, ['status' => 'unknown']);
}

// The name was checked against the form that a collection writes:
// letters, digits, hyphens and dots only, safe in a header.
header('Content-Type: application/zip');
header('Content-Disposition: attachment; filename="' . $name . '"');
header('Content-Length: ' . $size);
header('Cache-Control: no-store');
header('X-Content-Type-Options: nosniff');
if (($_SERVER['REQUEST_METHOD'] ?? '') === 'HEAD') {
    // The headers are the whole answer: the archive is not read.
    fclose($file);
    exit;
}
fpassthru($file);
fclose($file);
