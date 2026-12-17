<?php
/**
 * The API keys: whether each environment has a key, and whether Alma agrees which
 * environment it belongs to (see alma_tools/keycheck.py). "Check the keys now" asks Alma again.
 *
 * GET  keys.php   the status
 * POST keys.php   check the keys now, then show the status
 *
 * @package AlmaTools
 */
require __DIR__ . '/lib.php';
$user = start();
if ($_SERVER['REQUEST_METHOD'] === 'POST') {
    check_post();
    py(['check-keys', '--json']);   // saves each result for the table below
    header('Location: keys.php');
    exit;
}
$m = manifest($user);

page_start('API keys', $user);
?>
<h1>API keys</h1>
<p class="muted">This server has one Alma key, for one environment: the test server works on the Sandbox and
  the production server on Production. Alma is asked which environment the key belongs to, and runs stop if it
  doesn't match. A successful check is reused for a while; a changed key is checked again straight away.</p>
<?php if (!array_filter($m['keys_configured'])): ?>
<div class="box warn"><span class="warn-text">No Alma API key is set up yet.</span>
  Tools that talk to Alma will stop with a message until the administrator adds one to the project's <code>.env</code> file.</div>
<?php else: ?>
<table>
<?php foreach ($m['environments'] as $e): ?>
  <tr><th style="width:18%"><?= env_tag($e) ?></th><td><?= $m['keys_configured'][$e] ? key_check_line($m['key_checks'][$e] ?? null) : '<span class="muted">No key configured.</span>' ?></td></tr>
<?php endforeach; ?>
</table>
<form method="post" action="keys.php" style="margin-top:12px"><?= csrf_field() ?><button type="submit">Check the keys now</button></form>
<?php endif; ?>
<h2>OCLC</h2>
<p><?= $m['oclc_configured'] ? '<span class="ok-text">✓</span> A WorldCat Metadata API key is set up.'
    : '<span class="muted">No WorldCat Metadata API key is set up, so the OCLC to Alma tools are not available.</span>' ?></p>
<?php
page_end();
