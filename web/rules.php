<?php
/**
 * The Rules page: the settings catalogers change instead of the code (alma_tools/rules.py).
 * Anyone who may use Alma Tools may change them, and a change counts at once. Every change
 * is kept, so an earlier version can be restored.
 *
 * GET  rules.php                               the areas, their profiles and the history
 * GET  rules.php?area=A&profile=P              one profile's settings, as a form
 * POST rules.php  do=save     area, profile, base_version, s[...]   save the form
 *                 do=copy     area, profile, new_name, base_version  copy a profile under a new name
 *                 do=delete   area, profile, base_version            delete a profile (not the default)
 *                 do=default  area, profile, base_version            make a profile the default
 *                 do=restore  area, version, base_version            put an area back as it was
 *
 * The form is built from the settings' descriptions (`python -m alma_tools rules show`), so
 * a new setting needs no PHP. Python checks every value and every change.
 *
 * @package AlmaTools
 */
require __DIR__ . '/lib.php';
$user = start();

/** Run a rules command; returns the decoded JSON reply. */
function rules_py(array $args): array
{
    [, $out] = py(array_merge(['rules'], $args));
    return json_decode($out, true) ?: ['error' => 'Something went wrong. Try again.'];
}

$errors = [];
$posted = null;
if ($_SERVER['REQUEST_METHOD'] === 'POST') {
    check_post();
    $do = (string)($_POST['do'] ?? '');
    $area = (string)($_POST['area'] ?? '');
    $profile = (string)($_POST['profile'] ?? '');
    $base = ['--base-version', (string)(int)($_POST['base_version'] ?? 0), '--user', $user];
    $back = 'rules.php?area=' . rawurlencode($area) . '&profile=' . rawurlencode($profile);
    $reply = null;
    if ($do === 'save') {
        $file = tempnam(sys_get_temp_dir(), 'almarules');
        file_put_contents($file, json_encode($_POST['s'] ?? new stdClass()));
        $reply = rules_py(array_merge(['save', $area, $profile, '--values-file', $file], $base));
        unlink($file);
        if (isset($reply['errors'])) {
            $errors = $reply['errors'];     // show the form again with what was typed
            $posted = $_POST['s'] ?? [];
        }
    } elseif ($do === 'copy') {
        $new = trim((string)($_POST['new_name'] ?? ''));
        $reply = rules_py(array_merge(['copy', $area, $profile, $new], $base));
        if (isset($reply['message'])) {
            $back = 'rules.php?area=' . rawurlencode($area) . '&profile=' . rawurlencode($new);
        }
    } elseif ($do === 'delete') {
        $reply = rules_py(array_merge(['delete', $area, $profile], $base));
        if (isset($reply['message'])) {
            $back = 'rules.php';
        }
    } elseif ($do === 'default') {
        $reply = rules_py(array_merge(['default', $area, $profile], $base));
    } elseif ($do === 'restore') {
        $reply = rules_py(array_merge(['restore', $area, (string)(int)($_POST['version'] ?? -1)], $base));
        $back = 'rules.php?area=' . rawurlencode($area);
    }
    if ($posted === null) {
        if ($reply !== null) {
            $_SESSION['rules_flash'] = isset($reply['message']) ? ['ok', $reply['message']] : ['bad', (string)($reply['error'] ?? '')];
        }
        header('Location: ' . $back);   // so reloading the page doesn't repeat the change
        exit;
    }
}

$data = rules_py(['show', '--user', $user]);
if (isset($data['error'])) {
    page_start('Rules', $user);
    echo '<div class="box bad"><span class="bad-text">' . h($data['error']) . '</span></div>';
    page_end();
    exit;
}
$flash = $_SESSION['rules_flash'] ?? null;
unset($_SESSION['rules_flash']);
$areas = [];
foreach ($data['areas'] as $a) {
    $areas[$a['name']] = $a;
}
$areaName = (string)($_GET['area'] ?? ($_POST['area'] ?? ''));
$profileName = (string)($_GET['profile'] ?? ($_POST['profile'] ?? ''));
$area = $areas[$areaName] ?? null;
if ($area !== null && $profileName === '') {
    $profileName = $area['default'];
}

/** A stored or typed value as text for an input: lists become "a, b, c". */
function rule_text($v): string
{
    return is_array($v) ? implode(', ', array_map('strval', $v)) : (string)$v;
}

/** One input for a simple value (a setting or a table cell). */
function rule_input(string $name, string $type, $value, array $choices, bool $bad, string $width = ''): string
{
    $cls = $bad ? ' class="bad-input"' : '';
    $style = $width !== '' ? ' style="width:' . h($width) . '"' : '';
    switch ($type) {
        case 'flag':
            $on = $value === true || in_array((string)$value, ['1', 'on', 'true'], true);
            return '<input type="checkbox" name="' . h($name) . '" value="1"' . ($on ? ' checked' : '') . $cls . '>';
        case 'choice':
            $out = '<select name="' . h($name) . '"' . $cls . '>';
            foreach ($choices as [$v, $label]) {
                $out .= '<option value="' . h($v) . '"' . ((string)$value === (string)$v ? ' selected' : '') . '>' . h($label) . '</option>';
            }
            return $out . '</select>';
        case 'number':
            return '<input type="number" step="any" name="' . h($name) . '" value="' . h(rule_text($value)) . '"' . $cls . $style . '>';
        default:
            return '<input type="text" maxlength="500" name="' . h($name) . '" value="' . h(rule_text($value)) . '"' . $cls . $style . '>';
    }
}

page_start('Rules', $user, '<style>
  form.rules label.f { display:block; font-weight:600; margin:18px 0 4px; }
  form.rules input[type=text], form.rules input[type=number], form.rules select { font:inherit; padding:4px 6px; }
  form.rules > div > input[type=text] { width:100%; max-width:560px; }
  table.rules td, table.rules th { padding:4px; border-bottom:1px solid var(--line); }
  table.rules input[type=text], table.rules input[type=number] { width:100%; min-width:3em; }
  table.rules th { font-size:13px; }
  .bad-input { outline:2px solid var(--bad); }
  ul.errs { color:var(--bad); font-size:14px; margin:4px 0; }
</style>');
?>
<h1>Rules</h1>
<p class="muted">What the tools check and how they choose and prepare records. Anyone who can use Alma Tools can
  change these, and a change counts from the next run. Every change is kept, so an earlier version can be restored.
  A run keeps a copy of the rules it used.</p>
<?php if ($flash): ?>
<div class="box <?= $flash[0] === 'ok' ? 'ok' : 'bad' ?>"><span class="<?= $flash[0] === 'ok' ? 'ok-text' : 'bad-text' ?>"><?= h($flash[1]) ?></span></div>
<?php endif; ?>
<?php if ($area === null): ?>
<?php foreach ($areas as $a): ?>
<h2><?= h($a['label']) ?></h2>
<p><?= h($a['description']) ?> <span class="muted">Used by: <?= h($a['used_by']) ?>.</span></p>
<table>
  <tr><th>Profile</th><th></th></tr>
<?php foreach ($a['profile_names'] as $p): ?>
  <tr><td><a href="rules.php?area=<?= h(rawurlencode($a['name'])) ?>&amp;profile=<?= h(rawurlencode($p)) ?>"><?= h($p) ?></a>
      <?= $p === $a['default'] ? ' <span class="muted">(default)</span>' : '' ?></td>
    <td><a href="rules.php?area=<?= h(rawurlencode($a['name'])) ?>&amp;profile=<?= h(rawurlencode($p)) ?>">View or change</a></td></tr>
<?php endforeach; ?>
</table>
<?php endforeach; ?>
<h2>Recent changes</h2>
<table>
  <tr><th>Version</th><th>When</th><th>Who</th><th>What</th></tr>
<?php foreach (array_slice($data['history'], 0, 20) as $e): ?>
  <tr><td><?= (int)$e['version'] ?></td><td class="muted"><?= h(substr((string)$e['changed'], 0, 16)) ?></td>
    <td><?= h($e['changed_by']) ?></td><td><?= h($e['change']) ?></td></tr>
<?php endforeach; ?>
</table>
<p class="muted">To restore an earlier version, open the area's profile and use “History” at the bottom.</p>
<?php else:
    $values = $posted ?? ($area['profiles'][$profileName] ?? null);
    if ($values === null) {
        echo '<div class="box bad"><span class="bad-text">There is no “' . h($profileName) . '” profile.</span></div>';
        page_end();
        exit;
    }
    $isDefault = $profileName === $area['default'];
    $hidden = csrf_field() . '<input type="hidden" name="area" value="' . h($area['name']) . '">'
        . '<input type="hidden" name="profile" value="' . h($profileName) . '">'
        . '<input type="hidden" name="base_version" value="' . (int)$data['version'] . '">';
?>
<p><a href="rules.php">← All rules</a></p>
<h2 style="margin-top:8px"><?= h($area['label']) ?>: <?= h($profileName) ?><?= $isDefault ? ' <span class="muted">(default)</span>' : '' ?></h2>
<p><?= h($area['description']) ?> <span class="muted">Used by: <?= h($area['used_by']) ?>.</span></p>
<?php if (count($area['profile_names']) > 1): ?>
<p class="muted">Other profiles:
<?php foreach ($area['profile_names'] as $p): if ($p === $profileName) { continue; } ?>
  <a href="rules.php?area=<?= h(rawurlencode($area['name'])) ?>&amp;profile=<?= h(rawurlencode($p)) ?>"><?= h($p) ?></a>
<?php endforeach; ?></p>
<?php endif; ?>
<?php if ($errors): ?><div class="box bad"><span class="bad-text">Nothing was saved: please fix the values marked below.</span>
  <?= isset($errors['_']) ? '<br>' . h($errors['_']) : '' ?></div><?php endif; ?>

<form class="rules" method="post" action="rules.php">
  <?= $hidden ?><input type="hidden" name="do" value="save">
<?php foreach ($area['settings'] as $s):
    $n = $s['name']; $v = $values[$n] ?? null; $field = "s[$n]"; ?>
  <div>
<?php if ($s['type'] === 'flag'): ?>
  <label class="f"><?= rule_input($field, 'flag', $v, [], isset($errors[$n])) ?> <?= h($s['label']) ?></label>
<?php else: ?>
  <label class="f"><?= h($s['label']) ?></label>
<?php endif; ?>
<?php if ($s['type'] === 'options'):
        $chosen = is_array($v) ? (array_is_list($v) ? $v : array_keys(array_filter($v))) : [];
        foreach ($s['choices'] as [$key, $label]): ?>
    <label style="display:block"><input type="checkbox" name="<?= h("{$field}[$key]") ?>" value="1"<?= in_array($key, $chosen, true) ? ' checked' : '' ?>> <?= h($label) ?></label>
<?php   endforeach;
    elseif ($s['type'] === 'table'):
        $rows = is_array($v) ? array_values($v) : [];
        for ($i = 0; $i < 3; $i++) {
            $rows[] = [];       // blank rows for adding
        } ?>
    <table class="rules">
      <tr><?php foreach ($s['columns'] as $c): ?><th title="<?= h($c['help']) ?>"><?= h($c['label']) ?><?= $c['help'] !== '' ? ' <span class="muted">ⓘ</span>' : '' ?></th><?php endforeach; ?><th title="Tick, then save, to delete this row">Delete rule</th></tr>
<?php   foreach ($rows as $i => $row): ?>
      <tr><?php foreach ($s['columns'] as $c):
            $key = "$n.$i.{$c['name']}"; ?>
        <td><?= rule_input("{$field}[$i][{$c['name']}]", $c['type'], $row[$c['name']] ?? ($c['type'] === 'choice' ? '' : ''), $c['choices'], isset($errors[$key]), $c['width']) ?></td>
<?php     endforeach; ?>
        <td><?= $row ? '<input type="checkbox" name="' . h("{$field}[$i][_delete]") . '" value="1">' : '' ?></td></tr>
<?php   endforeach; ?>
    </table>
<?php   $mine = array_filter($errors, fn($k) => str_starts_with((string)$k, "$n."), ARRAY_FILTER_USE_KEY);
        if ($mine || isset($errors[$n])): ?>
    <ul class="errs"><?php if (isset($errors[$n])): ?><li><?= h($errors[$n]) ?></li><?php endif; ?>
<?php     foreach ($mine as $k => $msg):
            [, $row, $col] = explode('.', (string)$k, 3);
            $label = $col;
            foreach ($s['columns'] as $c) { if ($c['name'] === $col) { $label = $c['label'] ?: $col; } } ?>
      <li>Row <?= (int)$row + 1 ?>, <?= h($label) ?>: <?= h($msg) ?></li>
<?php     endforeach; ?></ul>
<?php   endif;
    elseif ($s['type'] !== 'flag'): ?>
    <?= rule_input($field, $s['type'], $v, $s['choices'], isset($errors[$n])) ?>
<?php endif; ?>
<?php if ($s['help'] !== ''): ?><p class="help"><?= h($s['help']) ?></p><?php endif; ?>
<?php if ($s['type'] !== 'table' && isset($errors[$n])): ?><p class="err"><?= h($errors[$n]) ?></p><?php endif; ?>
  </div>
<?php endforeach; ?>
  <p style="margin-top:22px"><button type="submit">Save “<?= h($profileName) ?>”</button>
    <span class="muted">It is used from the next run.</span></p>
</form>

<h2>Profiles</h2>
<form method="post" action="rules.php" class="box">
  <?= $hidden ?><input type="hidden" name="do" value="copy">
  Copy “<?= h($profileName) ?>” as a new profile called
  <input type="text" name="new_name" maxlength="40" required placeholder="e.g. Theses project" style="font:inherit;padding:4px 6px">
  <button type="submit">Copy</button>
  <p class="help">For a project with its own rules: copy, change the copy, and choose it on the tool's form.</p>
</form>
<?php if (!$isDefault): ?>
<form method="post" action="rules.php" style="display:inline"><?= $hidden ?><input type="hidden" name="do" value="default">
  <button type="submit">Make “<?= h($profileName) ?>” the default</button></form>
<form method="post" action="rules.php" style="display:inline" onsubmit="return confirm('Delete the profile “<?= h($profileName) ?>”? It can be restored from the history.')">
  <?= $hidden ?><input type="hidden" name="do" value="delete"><button type="submit" class="danger">Delete “<?= h($profileName) ?>”</button></form>
<?php endif; ?>

<h2>History</h2>
<p class="muted">Restoring puts all of the <?= h($area['label']) ?> profiles back as they were in that version.
  The restore is a change of its own, so it can be undone the same way.</p>
<table>
  <tr><th>Version</th><th>When</th><th>Who</th><th>What</th><th></th></tr>
<?php foreach ($data['history'] as $e): ?>
  <tr><td><?= (int)$e['version'] ?></td><td class="muted"><?= h(substr((string)$e['changed'], 0, 16)) ?></td>
    <td><?= h($e['changed_by']) ?></td><td><?= h($e['change']) ?></td>
    <td><?php if ((int)$e['version'] !== (int)$data['version']): ?>
      <form method="post" action="rules.php" onsubmit="return confirm('Put the <?= h($area['label']) ?> rules back as they were in version <?= (int)$e['version'] ?>?')">
        <?= $hidden ?><input type="hidden" name="do" value="restore"><input type="hidden" name="version" value="<?= (int)$e['version'] ?>">
        <button type="submit">Restore</button></form>
    <?php else: ?><span class="muted">current</span><?php endif; ?></td></tr>
<?php endforeach; ?>
</table>
<?php endif;
page_end();
