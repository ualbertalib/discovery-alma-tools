<?php
/**
 * One run: what was asked, its progress, its result, downloads, and any action the
 * tool offers afterwards (e.g. "Save these corrections in Alma").
 *
 * GET run.php?id=<run name>
 *
 * While a step is running the page reloads itself every 2 seconds. Quick tools
 * usually finish within a second, so the page first waits briefly for them.
 *
 * @package AlmaTools
 */
require __DIR__ . '/lib.php';
$user = start();
$name = (string)($_GET['id'] ?? '');
$dir = run_dir_for($name, $user);   // 404 for Production runs unless allowed
$info = read_json("$dir/run.json");
$tool = find_tool($user, (string)($info['tool'] ?? ''));

// Steps to show: the run itself, then every action it offered.
$steps = ['run' => step_state($name, 'run')];
for ($i = 0; $i < 12 && in_progress($steps['run']['state']); $i++) {
    usleep(250000);
    $steps['run'] = step_state($name, 'run');
}
$offered = $steps['run']['result']['actions'] ?? [];
foreach ($offered as $a) {
    if (is_string($a['name'] ?? null) && preg_match(STEP_RE, $a['name'])) {
        $steps[$a['name']] = step_state($name, $a['name']);
    }
}
$busy = (bool)array_filter($steps, fn($s) => in_progress($s['state']));
$actionTaken = (bool)array_filter(array_slice($steps, 1), fn($s) => $s['state'] !== 'none');

page_start(($tool['name'] ?? 'Run') . ' run', $user, $busy ? '<meta http-equiv="refresh" content="2">' : '',
    run_env($tool, $info));
$envLabel = ucfirst((string)($info['environment'] ?? ''));
?>
<p><a href="runs.php">← Recent runs</a><?php if ($tool): ?> · <a href="tool.php?t=<?= h(rawurlencode($tool['slug'])) ?>">Run <?= h($tool['name']) ?> again</a><?php endif; ?></p>
<h1><?= h($tool['name'] ?? $info['tool'] ?? 'Run') ?></h1>
<p class="muted">Started <?= h(when((int)($info['created'] ?? 0))) ?> by <?= h($info['user'] ?? '') ?>
<?php if ($envLabel !== ''): ?> · Alma <strong<?= $envLabel === 'Production' ? ' class="bad-text"' : '' ?>><?= h($envLabel) ?></strong><?php endif; ?></p>
<?php
$params = $info['params'] ?? [];
$labels = [];
foreach ($tool['fields'] ?? [] as $f) {
    $labels[$f['name']] = $f['label'];
}
if ($params || !empty($info['files'])): ?>
<details><summary class="muted">What was entered</summary>
<table>
<?php foreach ($params as $k => $v): ?>
  <tr><th style="width:30%"><?= h($labels[$k] ?? $k) ?></th><td><?= h(is_bool($v) ? ($v ? 'Yes' : 'No') : $v) ?></td></tr>
<?php endforeach; ?>
<?php foreach ($info['files'] ?? [] as $k => $f): ?>
  <tr><th><?= h($labels[$k] ?? $k) ?></th><td>(uploaded file)</td></tr>
<?php endforeach; ?>
</table>
</details>
<?php endif; ?>

<?php
foreach ($steps as $step => $s):
    if ($s['state'] === 'none') {
        continue;
    }
    if ($step !== 'run') {
        $label = '';
        foreach ($offered as $a) {
            if ($a['name'] === $step) {
                $label = $a['label'];
            }
        }
        echo '<h2>' . h($label) . '</h2>';
    }
    $stepStatus = read_json("$dir/$step.status.json");
    $checks = $stepStatus['key_checks'] ?? (isset($stepStatus['key_check']) ? [$stepStatus['key_check']] : []);
    foreach ($checks as $kc): ?>
<p><?= key_check_line($kc) ?></p>
<?php endforeach;
    if (in_progress($s['state'])): ?>
<div class="box warn"><span class="warn-text">Running…</span> This page updates by itself. You can leave it and come back later from the menu.</div>
<?php elseif ($s['state'] === 'refused'): ?>
<div class="box bad"><span class="bad-text">This couldn't be started.</span><pre><?= h(trim($s['log'])) ?></pre></div>
<?php elseif ($s['state'] === 'stale'): ?>
<div class="box bad"><span class="bad-text">This stopped without finishing</span> (for example, the server restarted). Start it again from the tool's page.</div>
<?php elseif ($s['result']): render_result($s['result'], $name);
    else: ?>
<div class="box bad"><span class="bad-text">This stopped without a result.</span></div>
<?php endif;
    if (trim($s['log']) !== '' && $s['state'] !== 'refused'): ?>
<details<?= in_progress($s['state']) ? ' open' : '' ?>><summary class="muted">Progress log</summary><pre><?= h($s['log']) ?></pre></details>
<?php endif;
endforeach;

// Actions the tool offered: only for the person who started the run, once, after it finished.
if ($steps['run']['state'] === 'done' && $offered && !$actionTaken):
    foreach ($offered as $a):
        if (($info['user'] ?? '') !== $user): ?>
<div class="box"><span class="muted">Only <?= h($info['user'] ?? '') ?>, who started this run, can use “<?= h($a['label']) ?>”.</span></div>
<?php continue; endif; ?>
<form method="post" action="action.php" class="box <?= $a['danger'] ? 'warn' : '' ?>">
  <?= csrf_field() ?>
  <input type="hidden" name="id" value="<?= h($name) ?>">
  <input type="hidden" name="step" value="<?= h($a['name']) ?>">
  <p><?= h($a['confirm']) ?></p>
  <label><input type="checkbox" name="confirm" value="1" required> Yes, I've checked the changes above</label>
  <p><button type="submit" class="<?= $a['danger'] ? 'danger' : '' ?>"><?= h($a['label']) ?></button></p>
</form>
<?php endforeach;
endif;

page_end();
