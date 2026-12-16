<?php
/**
 * Who may use Alma Tools. Everyone can see the list; admins and owners can add people,
 * change their level (user or admin) and remove them. Owners are set in .env and can't
 * be changed here, and nobody can change their own access.
 *
 * GET  users.php                                      the list (and the forms, for admins and owners)
 * POST users.php  do=add|set-role|remove, name, role  make a change, then show the list again
 *
 * Python (alma_tools/users.py) checks every change; this page only passes it on.
 *
 * @package AlmaTools
 */
require __DIR__ . '/lib.php';
$user = start();

if ($_SERVER['REQUEST_METHOD'] === 'POST') {
    check_post();
    $do = (string)($_POST['do'] ?? '');
    $role = (string)($_POST['role'] ?? 'user');
    if (in_array($do, ['add', 'set-role', 'remove'], true) && in_array($role, ['user', 'admin'], true)) {
        [, $out] = py(['users', $do, (string)($_POST['name'] ?? ''), '--role', $role, '--user', $user, '--json']);
        $reply = json_decode($out, true) ?: ['error' => 'Something went wrong. Try again.'];
        $_SESSION['users_flash'] = isset($reply['message']) ? ['ok', $reply['message']] : ['bad', (string)($reply['error'] ?? '')];
    }
    header('Location: users.php');   // so reloading the page doesn't repeat the change
    exit;
}

[$code, $out] = py(['users', 'list', '--user', $user, '--json']);
$data = json_decode($out, true) ?: [];
$people = $data['users'] ?? [];
$canManage = (bool)($data['can_manage'] ?? false);
$flash = $_SESSION['users_flash'] ?? null;
unset($_SESSION['users_flash']);
$me = strtolower(trim($user));

/** A one-button form that changes one person. */
function user_button(string $do, string $name, string $role, string $label, bool $danger = false): string
{
    return '<form method="post" action="users.php" style="display:inline">' . csrf_field()
        . '<input type="hidden" name="do" value="' . h($do) . '"><input type="hidden" name="name" value="' . h($name) . '">'
        . '<input type="hidden" name="role" value="' . h($role) . '">'
        . '<button type="submit"' . ($danger ? ' class="danger"' : '') . '>' . h($label) . '</button></form>';
}

page_start('Users', $user);
if (($data['access'] ?? '') === 'ad'):
?>
<h1>Users</h1>
<div class="box"><?= h((string)$data['error']) ?></div>
<?php page_end(); exit; endif; ?>
<h1>Users</h1>
<p class="muted">Everyone listed here can use Alma Tools. <strong>Admins</strong> can add people, make them admins
  and remove them. <strong>Owners</strong> are set by the server administrator and can't be changed here.
  Nobody can change their own access.</p>
<?php if ($flash): ?>
<div class="box <?= $flash[0] === 'ok' ? 'ok' : 'bad' ?>"><span class="<?= $flash[0] === 'ok' ? 'ok-text' : 'bad-text' ?>"><?= h($flash[1]) ?></span></div>
<?php endif; ?>
<?php if ($canManage): ?>
<form method="post" action="users.php" class="box tool">
  <?= csrf_field() ?><input type="hidden" name="do" value="add">
  <label class="f" for="f_name">Add someone</label>
  <input id="f_name" type="text" name="name" maxlength="100" required placeholder="campus username (CCID)" style="max-width:260px">
  <select name="role" style="max-width:140px"><option value="user">as a user</option><option value="admin">as an admin</option></select>
  <button type="submit">Add</button>
  <p class="help">Use the username exactly as campus sign-in reports it. Admins can add and remove people, so only make someone an admin if they need to.</p>
</form>
<?php endif; ?>
<table>
  <tr><th>Username</th><th>Level</th><th>Added</th><?php if ($canManage): ?><th></th><?php endif; ?></tr>
<?php foreach ($people as $p):
    $name = (string)$p['name']; $role = (string)$p['role'];
    $changed = !empty($p['changed']) ? ' · level changed by ' . $p['changed_by'] . ' ' . substr((string)$p['changed'], 0, 10) : ''; ?>
  <tr>
    <td><?= h($name) ?><?= $name === $me ? ' <span class="muted">(you)</span>' : '' ?></td>
    <td><?= $role === 'owner' ? '<strong>Owner</strong>' : ($role === 'admin' ? '<strong>Admin</strong>' : 'User') ?></td>
    <td class="muted"><?= $role === 'owner' ? 'set in .env' : h('by ' . $p['added_by'] . ' ' . substr((string)$p['added'], 0, 10) . $changed) ?></td>
<?php if ($canManage): ?>
    <td style="white-space:nowrap"><?php if ($role !== 'owner' && $name !== $me): ?>
      <?= $role === 'admin' ? user_button('set-role', $name, 'user', 'Make user') : user_button('set-role', $name, 'admin', 'Make admin') ?>
      <?= user_button('remove', $name, 'user', 'Remove', true) ?>
    <?php endif; ?></td>
<?php endif; ?>
  </tr>
<?php endforeach; ?>
</table>
<?php
page_end();
