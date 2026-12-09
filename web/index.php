<?php
/**
 * The menu: every tool, grouped by category. Recent runs (runs.php) and the API keys
 * (keys.php) have their own pages, in the header.
 *
 * @package AlmaTools
 */
require __DIR__ . '/lib.php';
$user = start();
$m = manifest($user);

// Only a short warning here when a key is missing or failed its check; the details are on keys.php.
$keyProblem = !array_filter($m['keys_configured']);
foreach ($m['environments'] as $e) {
    $c = $m['key_checks'][$e] ?? null;
    $keyProblem = $keyProblem || ($m['keys_configured'][$e] && $c && !$c['ok']);
}

page_start('Tools', $user);
?>
<h1>Alma Tools</h1>
<p class="muted">Choose a tool. Tools that can change records in Alma always show you the changes and ask before saving.</p>
<?php if ($keyProblem): ?>
<div class="box bad"><span class="bad-text">There is a problem with an Alma API key.</span> <a href="keys.php">See the API keys page</a>.</div>
<?php endif; ?>
<?php
$byCategory = [];
foreach ($m['tools'] as $t) {
    $byCategory[$t['category']][] = $t;
}
foreach ($byCategory as $cat => $tools): ?>
<h2><?= h($cat) ?></h2>
<div class="cards">
<?php foreach ($tools as $t): ?>
  <a class="card" href="tool.php?t=<?= h(rawurlencode($t['slug'])) ?>">
    <strong><?= h($t['name']) ?></strong><?php if ($t['writes_to_alma']): ?><span class="tag">can change Alma</span><?php endif; ?><br>
    <span class="muted"><?= h($t['summary']) ?></span>
  </a>
<?php endforeach; ?>
</div>
<?php endforeach;
page_end();
