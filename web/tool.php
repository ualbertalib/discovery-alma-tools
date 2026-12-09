<?php
/**
 * One tool's form. The fields come from the tool's description in Python, so a new
 * tool needs no PHP.
 *
 * GET  tool.php?t=<tool>     the form
 * POST tool.php?t=<tool>     check it (Python does the checking), make a run folder,
 *                            start the run in the background and go to its page
 *
 * Uploaded files are saved under a random name in <runs>/.uploads/, given to Python,
 * which copies them into the run folder, and then deleted.
 *
 * @package AlmaTools
 */
require __DIR__ . '/lib.php';
$user = start();
$tool = find_tool($user, (string)($_GET['t'] ?? ''));
if ($tool === null) {
    not_found('No such tool.');
}

$values = [];
$errors = [];
foreach ($tool['fields'] as $f) {
    $values[$f['name']] = $f['default'];
}

if ($_SERVER['REQUEST_METHOD'] === 'POST') {
    check_post();
    $args = ['new', $tool['slug'], '--user', $user];
    $staged = [];
    foreach ($tool['fields'] as $f) {
        $n = $f['name'];
        if ($f['type'] === 'file') {
            $up = $_FILES[$n] ?? null;
            if (!$up || $up['error'] === UPLOAD_ERR_NO_FILE) {
                continue;   // Python reports a missing required file
            }
            $ext = strtolower(pathinfo((string)$up['name'], PATHINFO_EXTENSION));
            if ($up['error'] !== UPLOAD_ERR_OK || $up['size'] > cfg('max_upload_mb') * 1048576) {
                $errors[$n] = 'The file could not be uploaded (it may be larger than ' . cfg('max_upload_mb') . ' MB).';
                continue;
            }
            if (!preg_match('/^[a-z0-9]{1,8}$/', $ext)) {
                $errors[$n] = 'The file needs an extension such as .' . (explode(',', $f['accept'])[0] ?: 'xlsx') . '.';
                continue;
            }
            $dir = rtrim(cfg('runs_dir'), '/') . '/.uploads';
            if (!is_dir($dir)) {
                mkdir($dir, 0770, true);
            }
            $dest = "$dir/" . bin2hex(random_bytes(8)) . ".$ext";
            if (!move_uploaded_file($up['tmp_name'], $dest)) {
                $errors[$n] = 'The file could not be saved on the server.';
                continue;
            }
            $staged[] = $dest;
            $args[] = '--file';
            $args[] = "$n=$dest";
        } else {
            $v = $f['type'] === 'checkbox' ? (isset($_POST[$n]) ? '1' : '') : (string)($_POST[$n] ?? '');
            $values[$n] = $f['type'] === 'checkbox' ? $v === '1' : $v;
            $args[] = '--set';
            $args[] = "$n=$v";
        }
    }

    if (!$errors) {
        [$code, $out, $err] = py($args);
        $reply = json_decode($out, true) ?: [];
        if ($code === 0 && isset($reply['run'])) {
            $problem = start_step($reply['run'], 'run', $user);
            foreach ($staged as $s) {
                @unlink($s);
            }
            if ($problem === null) {
                header('Location: run.php?id=' . rawurlencode($reply['run']));
                exit;
            }
            $errors['_'] = $problem;
        } elseif (isset($reply['errors'])) {
            $errors = $reply['errors'];
        } else {
            $errors['_'] = 'Something went wrong starting the tool. ' . $err;
        }
    }
    foreach ($staged as $s) {
        @unlink($s);
    }
}

page_start($tool['name'], $user, '', tool_env($tool));
?>
<p><a href="index.php">← All tools</a></p>
<h1><?= h($tool['name']) ?></h1>
<p><?= h($tool['description']) ?></p>
<?php if ($tool['writes_to_alma']): ?>
<div class="box warn"><span class="warn-text">This tool can change records in Alma.</span>
  It shows you exactly what would change and asks before saving anything.</div>
<?php endif; ?>
<?php if (!empty($tool['uses_oclc']) && empty(manifest($user)['oclc_configured'])): ?>
<div class="box bad"><span class="bad-text">OCLC isn't set up yet.</span> This tool needs a WorldCat Metadata API key;
  the administrator adds it to the project's .env file (OCLC_CLIENT_ID and OCLC_CLIENT_SECRET).</div>
<?php endif; ?>
<?php if (isset($errors['_'])): ?><div class="box bad"><span class="bad-text"><?= h($errors['_']) ?></span></div><?php endif; ?>
<?php if (array_diff(array_keys($errors), ['_'])): ?><div class="box bad"><span class="bad-text">Please check the fields marked below.</span></div><?php endif; ?>

<form class="tool" method="post" enctype="multipart/form-data" action="tool.php?t=<?= h(rawurlencode($tool['slug'])) ?>">
  <?= csrf_field() ?>
<?php foreach ($tool['fields'] as $f) {
    render_field($f, $values[$f['name']] ?? '', (string)($errors[$f['name']] ?? ''));
} ?>
  <p style="margin-top:22px"><button type="submit"><?= $tool['writes_to_alma'] ? 'Check' : 'Run' ?></button></p>
</form>
<?php
page_end();
