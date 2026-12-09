<?php
/**
 * Start an action a run offered (e.g. "apply" for the Bib Validator), then go back to the run.
 *
 * POST action.php   id=<run name>, step=<action>, confirm=1
 *
 * The page only offers actions to the person who started the run, but Python checks
 * again before doing anything: the action must have been offered, by this run, to this
 * user, not already done, and the environment must still be allowed for them.
 *
 * @package AlmaTools
 */
require __DIR__ . '/lib.php';
$user = start();
check_post();
$name = (string)($_POST['id'] ?? '');
run_dir_for($name, $user);   // stops with 404 unless it's a run this user may see
$step = (string)($_POST['step'] ?? '');
if (($_POST['confirm'] ?? '') !== '1' || $step === 'run') {
    http_response_code(400);
    exit('Tick the confirmation box first.');
}
$problem = start_step($name, $step, $user);
if ($problem !== null) {
    http_response_code(409);
    exit(h($problem) . ' <a href="run.php?id=' . h(rawurlencode($name)) . '">Back to the run</a>');
}
header('Location: run.php?id=' . rawurlencode($name));
