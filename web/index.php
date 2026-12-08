<?php
/**
 * The menu: every tool, grouped by category, and the most recent runs.
 *
 * @package AlmaTools
 */
require __DIR__ . '/lib.php';
$user = start();
if ($_SERVER['REQUEST_METHOD'] === 'POST') {
    check_post();
    py(['check-keys', '--json']);   // saves each result for the box below
    header('Location: index.php');
    exit;
}
$m = manifest($user);

page_start('Tools', $user);
?>
<h1>Alma Tools</h1>
<p class="muted">Choose a tool. Tools that can change records in Alma always show you the changes and ask before saving.</p>
<?php if (!array_filter($m['keys_configured'])): ?>
<div class="box warn"><span class="warn-text">No Alma API key is set up yet.</span>
  Tools that talk to Alma will stop with a message until the administrator adds one to the project's <code>.env</code> file.</div>
<?php else:
    $bad = false;
    foreach ($m['environments'] as $e) {
        $c = $m['key_checks'][$e] ?? null;
        $bad = $bad || ($m['keys_configured'][$e] && $c && !$c['ok']);
    } ?>
<div class="box <?= $bad ? 'bad' : '' ?>">
  <strong>API keys.</strong> Alma is asked which environment each key belongs to, and runs stop if it doesn't match.
  A successful check is reused for a while; a changed key is checked again straight away.
  <table>
<?php foreach ($m['environments'] as $e): ?>
    <tr><th style="width:18%"><?= h(ucfirst($e)) ?></th><td><?= $m['keys_configured'][$e] ? key_check_line($m['key_checks'][$e] ?? null) : '<span class="muted">No key configured.</span>' ?></td></tr>
<?php endforeach; ?>
  </table>
  <form method="post" action="index.php" style="margin-top:8px"><?= csrf_field() ?><button type="submit">Check the keys now</button></form>
</div>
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
<?php endforeach; ?>

<h2>Recent runs</h2>
<?php $runs = recent_runs(); if (!$runs): ?>
<p class="muted">None yet.</p>
<?php else: ?>
<table>
  <tr><th>When</th><th>Tool</th><th>Who</th><th>Environment</th><th>Result</th></tr>
<?php foreach ($runs as $r):
    $tool = find_tool($user, (string)($r['info']['tool'] ?? ''));
    $state = $r['state']; ?>
  <tr>
    <td><a href="run.php?id=<?= h(rawurlencode($r['name'])) ?>"><?= h(when((int)($r['info']['created'] ?? 0))) ?></a></td>
    <td><?= h($tool['name'] ?? $r['info']['tool'] ?? '') ?></td>
    <td><?= h($r['info']['user'] ?? '') ?></td>
    <td><?= h(ucfirst((string)($r['info']['environment'] ?? '-'))) ?></td>
    <td><?php if (in_progress($state)): ?><span class="warn-text">Running…</span>
        <?php elseif ($state === 'done'): ?><?= h($r['summary']) ?>
        <?php else: ?><span class="bad-text"><?= h($r['summary'] ?: 'Stopped') ?></span><?php endif; ?></td>
  </tr>
<?php endforeach; ?>
</table>
<?php endif;
page_end();
