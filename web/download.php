<?php
/**
 * Send one file from a run's outputs/ folder.
 *
 * GET download.php?id=<run name>&file=<file name>
 *
 * Only a plain file name directly in outputs/ with an allowed extension is accepted
 * (see downloadable() in lib.php): no paths, no hidden files.
 *
 * @package AlmaTools
 */
require __DIR__ . '/lib.php';
$user = start();
$name = (string)($_GET['id'] ?? '');
$file = (string)($_GET['file'] ?? '');
$dir = run_dir_for($name, $user);
$path = "$dir/outputs/$file";
if (!downloadable($file) || !is_file($path)) {
    not_found('File not found.');
}
header('Content-Type: ' . DOWNLOAD_TYPES[strtolower(pathinfo($file, PATHINFO_EXTENSION))]);
header("Content-Disposition: attachment; filename*=UTF-8''" . rawurlencode($file));
header('Content-Length: ' . filesize($path));
readfile($path);
