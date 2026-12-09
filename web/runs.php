<?php
/**
 * Recent runs, newest first. Production runs are listed only for people allowed to use Production.
 *
 * GET runs.php
 *
 * @package AlmaTools
 */
require __DIR__ . '/lib.php';
$user = start();

page_start('Recent runs', $user);
?>
<h1>Recent runs</h1>
<p class="muted">The last 50 runs by everyone. Open one to see its result, downloads and any action it offers.</p>
<?php $runs = recent_runs($user, 50); if (!$runs): ?>
<p class="muted">None yet.</p>
<?php else: ?>
<table>
  <tr><th>When</th><th>Alma</th><th>Tool</th><th>Who</th><th>Result</th></tr>
<?php foreach ($runs as $r):
    $state = $r['state']; ?>
  <tr>
    <td><a href="run.php?id=<?= h(rawurlencode($r['name'])) ?>"><?= h(when((int)($r['info']['created'] ?? 0))) ?></a></td>
    <td><?= env_tag((string)($r['info']['environment'] ?? '')) ?: '<span class="muted">-</span>' ?></td>
    <td><?= h(tool_name($user, $r['info'])) ?></td>
    <td><?= h($r['info']['user'] ?? '') ?></td>
    <td><?php if (in_progress($state)): ?><span class="warn-text">Running…</span>
        <?php elseif ($state === 'done'): ?><?= h($r['summary']) ?>
        <?php else: ?><span class="bad-text"><?= h($r['summary'] ?: 'Stopped') ?></span><?php endif; ?></td>
  </tr>
<?php endforeach; ?>
</table>
<?php endif;
page_end();
