<?php
/**
 * Shows the documentation from docs/ as web pages.
 *
 * GET help.php?doc=<name>   one of the documents in DOCS (lib.php), so "doc" never becomes a path.
 * Links between those documents become help.php links; web addresses stay links; other links are plain text.
 *
 * Adapted from csu-textbook-adoptions/web/help.php.
 *
 * @package AlmaTools
 */
require __DIR__ . '/lib.php';
require __DIR__ . '/markdown.php';
$user = start();

$doc = (string)($_GET['doc'] ?? 'staff-guide');
if (!isset(DOCS[$doc])) {
    not_found('Document not found.');
}
[$title, $file] = DOCS[$doc];
$path = cfg('project_dir') . '/' . $file;
$md = is_file($path) ? (string)file_get_contents($path) : "# $title\n\nThis document is missing on the server ($file).";

$byFile = [];
foreach (DOCS as $n => [, $f]) {
    $byFile[basename($f)] = $n;
}
$link = function (string $target) use ($byFile): ?string {
    if (preg_match('#^(https?:|mailto:|\#)#i', $target)) {
        return $target;
    }
    [$rel, $anchor] = array_pad(explode('#', $target, 2), 2, '');
    $n = $byFile[basename($rel)] ?? null;
    return $n === null ? null : 'help.php?doc=' . rawurlencode($n) . ($anchor !== '' ? '#' . rawurlencode($anchor) : '');
};

page_start($title, $user);
echo '<article class="doc">' . markdown_to_html($md, $link) . '</article>';
page_end();
