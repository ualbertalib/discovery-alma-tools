<?php
/**
 * Shared helpers for the Alma Tools web pages.
 *
 * The pages don't process anything themselves. They ask Python which tools exist
 * (`python -m alma_tools describe`), let Python check a form and make a run folder
 * (`new`), start the run in the background (`run`), and show the files it writes
 * in the run folder. Python checks everything again, including who may use
 * Production, so these pages are never the only safeguard.
 *
 * Adapted from csu-textbook-adoptions/web/lib.php.
 *
 * Sections: settings and output, sign-in and forms, calling Python, run folders,
 * page layout, showing forms and results.
 *
 * @package AlmaTools
 */
declare(strict_types=1);

/** A run folder's name, e.g. "20261208-141500-bib_validator-a1b2c3". Must match RUN_NAME_RE in alma_tools/runs.py. */
const RUN_RE = '/^\d{8}-\d{6}-[a-z][a-z0-9_]{0,40}-[0-9a-f]{6}$/D';
/** A step: "run" or an action such as "apply". Must match STEP_RE in alma_tools/runs.py. */
const STEP_RE = '/^[a-z][a-z0-9_]{0,40}$/D';
/** File types people can download from a run's outputs/ folder => Content-Type. */
const DOWNLOAD_TYPES = [
    'xlsx' => 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    'csv' => 'text/csv; charset=utf-8',
    'txt' => 'text/plain; charset=utf-8',
    'xml' => 'application/xml; charset=utf-8',
];
/** The documents help.php can show: name => [menu title, file relative to the project folder]. */
const DOCS = [
    'staff-guide' => ['Staff guide', 'docs/staff-guide.md'],
    'developer-guide' => ['Developer guide', 'docs/developer-guide.md'],
    'server-installation' => ['Server installation', 'docs/server-installation.md'],
];

// ---------------------------------------------------------------- settings and output

/**
 * Read one setting from web/config.php (loaded once per request).
 *
 * @param string $key Setting name.
 * @return mixed
 */
function cfg(string $key)
{
    static $c = null;
    if ($c === null) {
        $c = require __DIR__ . '/config.php';
    }
    return $c[$key];
}

/**
 * Escape text for HTML. Use for everything that didn't come from this code.
 *
 * @param mixed $s Any value.
 * @return string
 */
function h($s): string
{
    return htmlspecialchars((string)$s, ENT_QUOTES, 'UTF-8');
}

// ---------------------------------------------------------------- sign-in and forms

/**
 * Set up the request: time zone, session, form token and the signed-in user.
 * Stops with 403 if nobody is signed in or the user isn't an owner (ALMA_OWNERS) or on the Users page (Python
 * decides, see Settings.allowed; with ALMA_ACCESS=ad anyone Apache signed in is allowed). Every page calls this first.
 *
 * @return string The signed-in username.
 */
function start(): string
{
    date_default_timezone_set(cfg('timezone'));
    $https = !empty($_SERVER['HTTPS']) && $_SERVER['HTTPS'] !== 'off';
    // Its own cookie name, sent only to this app's folder (e.g. /alma-tools/): other apps on the same
    // host use PHP's default PHPSESSID, and must not see or overwrite this app's session.
    session_name(cfg('session_name'));
    session_start(['cookie_httponly' => true, 'cookie_samesite' => 'Lax', 'cookie_secure' => $https,
        'cookie_path' => app_path()]);
    if (empty($_SESSION['csrf'])) {
        $_SESSION['csrf'] = bin2hex(random_bytes(16));
    }
    $user = (string)($_SERVER[cfg('user_var')] ?? '');
    if ($user === '' && PHP_SAPI === 'cli-server') {
        $user = (string)cfg('dev_user');   // only PHP's own test server (`php -S`), never Apache
    }
    if ($user === '') {
        http_response_code(403);
        exit('Not signed in: the web server didn\'t pass a username to Alma Tools.');
    }
    if (!manifest($user)['allowed']) {
        http_response_code(403);
        exit('You\'re signed in as ' . h($user) . ', but that name isn\'t on the list of Alma Tools users. '
            . 'Ask an Alma Tools admin to add you (exactly as shown here).');
    }
    header('X-Frame-Options: DENY');
    header('X-Content-Type-Options: nosniff');
    header("Content-Security-Policy: default-src 'self'; style-src 'self' 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'");
    return $user;
}

/** This app's URL folder with a trailing slash, e.g. "/alma-tools/" ("/" when served at the top). */
function app_path(): string
{
    $dir = str_replace('\\', '/', dirname((string)($_SERVER['SCRIPT_NAME'] ?? '/')));
    return rtrim($dir, '/') . '/';
}

/** The hidden field carrying the session's form token. Put it in every POST form. */
function csrf_field(): string
{
    return '<input type="hidden" name="csrf" value="' . h($_SESSION['csrf']) . '">';
}

/** Stop unless this request is a POST from one of our own forms (stops cross-site request forgery). */
function check_post(): void
{
    if ($_SERVER['REQUEST_METHOD'] !== 'POST'
        || !hash_equals($_SESSION['csrf'] ?? '', (string)($_POST['csrf'] ?? ''))) {
        http_response_code(400);
        exit('This form has expired. Go back, reload the page and try again.');
    }
}

/** Stop with 404 and a message. */
function not_found(string $what = 'Not found.'): void
{
    http_response_code(404);
    exit($what);
}

// ---------------------------------------------------------------- calling Python

/**
 * Environment for Python: the web server's own, unbuffered output, and the runs folder
 * (so PHP and Python always agree where run folders are).
 *
 * @return array<string, string>
 */
function child_env(): array
{
    $env = getenv();
    $env['PYTHONUNBUFFERED'] = '1';
    $env['ALMA_RUNS_DIR'] = cfg('runs_dir');
    return $env;
}

/** The start of every Python command line. @return string[] */
function python_base(): array
{
    return [cfg('python'), '-m', 'alma_tools'];
}

/**
 * Run a Python command and wait for it. The command is an array, so no shell is
 * involved and no value can inject commands. Standard input is /dev/null.
 *
 * @param string[] $args e.g. ['describe', '--user', 'jsmith'].
 * @return array{0: int, 1: string, 2: string} [exit code, standard output, error output].
 */
function py(array $args): array
{
    // Error output goes to a temporary file: reading two pipes in turn can hang if the second fills up.
    $errFile = tempnam(sys_get_temp_dir(), 'almatools');
    $proc = proc_open(array_merge(python_base(), $args),
        [0 => ['file', '/dev/null', 'r'], 1 => ['pipe', 'w'], 2 => ['file', $errFile, 'w']],
        $pipes, cfg('project_dir'), child_env());
    if (!is_resource($proc)) {
        @unlink($errFile);
        return [2, '', 'Could not start Python. Check "python" in web/config.php.'];
    }
    $out = (string)stream_get_contents($pipes[1]);
    fclose($pipes[1]);
    $code = proc_close($proc);
    $err = trim((string)file_get_contents($errFile));
    unlink($errFile);
    return [$code, $out, $err];
}

/**
 * The tools and their form fields for this user (from `python -m alma_tools describe`).
 * Stops with a message if Python can't be run.
 *
 * @param string $user Signed-in user.
 * @return array{environments: string[], keys_configured: array<string,bool>, tools: array[]}
 */
function manifest(string $user): array
{
    static $m = null;
    if ($m === null) {
        [$code, $out, $err] = py(['describe', '--user', $user]);
        $m = $code === 0 ? json_decode($out, true) : null;
        $GLOBALS['alma_tools_version'] = (string)($m['version'] ?? '');
        if (!is_array($m)) {
            http_response_code(500);
            exit('Alma Tools could not start its Python part. ' . h($err));
        }
    }
    return $m;
}

/** One tool's description from the manifest, or null. */
function find_tool(string $user, string $slug): ?array
{
    foreach (manifest($user)['tools'] as $t) {
        if ($t['slug'] === $slug) {
            return $t;
        }
    }
    return null;
}

// ---------------------------------------------------------------- run folders

/** A run's folder. Stops with 404 unless $name is a valid run name for an existing run. */
function run_dir(string $name): string
{
    $dir = rtrim(cfg('runs_dir'), '/') . '/' . $name;
    if (!preg_match(RUN_RE, $name) || !is_file("$dir/run.json")) {
        not_found('Run not found.');
    }
    return $dir;
}

/**
 * A run's folder, for pages showing it to $user. Production runs are only shown to people
 * allowed to use Production; for anyone else they don't exist (404).
 */
function run_dir_for(string $name, string $user): string
{
    $dir = run_dir($name);
    if (!can_see(read_json("$dir/run.json"), $user)) {
        not_found('Run not found.');
    }
    return $dir;
}

/** May $user see a run with this run.json? Sandbox runs: every Alma Tools user. Production runs: Production users. */
function can_see(array $info, string $user): bool
{
    return ($info['environment'] ?? '') !== 'production' || in_array('production', manifest($user)['environments'], true);
}

/** Read a JSON file, or [] if missing or broken. */
function read_json(string $path): array
{
    $data = is_file($path) ? json_decode((string)file_get_contents($path), true) : null;
    return is_array($data) ? $data : [];
}

/**
 * Start a step of a run in the background and return straight away.
 *
 *   setsid -f   detaches the step from PHP, so it keeps running after this request ends.
 *   /bin/sh -c '"$@" >>"$0" 2>&1; echo $? >"$0.exit"'  LOG  python -m alma_tools run ...
 *               runs Python ("$@" = everything after LOG) with its output appended to LOG ($0),
 *               then writes its exit code to LOG.exit, so the page knows it ended even if
 *               Python couldn't write its own status.
 * The script text is fixed; the run's values are only ever separate arguments.
 *
 * @param string $name Run name (already checked).
 * @param string $step "run" or an action.
 * @param string $user Signed-in user.
 * @return string|null An error message, or null when started.
 */
function start_step(string $name, string $step, string $user): ?string
{
    if (!preg_match(STEP_RE, $step)) {
        return 'Unknown step.';
    }
    $dir = run_dir($name);
    $log = "$dir/$step.log";
    // Mode 'x' creates the log only if it doesn't exist yet, in one step, so two clicks
    // at the same moment can't both start the step.
    $fh = is_file("$dir/$step.status.json") ? false : @fopen($log, 'x');
    if ($fh === false) {
        return 'This has already been started.';
    }
    fclose($fh);
    $cmd = array_merge(
        [cfg('setsid'), '-f', '/bin/sh', '-c', '"$@" >>"$0" 2>&1; echo $? >"$0.exit"', $log],
        python_base(), ['run', $name, '--step', $step, '--user', $user]);
    $proc = proc_open($cmd, [0 => ['file', '/dev/null', 'r'], 1 => ['file', '/dev/null', 'w'],
        2 => ['file', '/dev/null', 'w']], $pipes, cfg('project_dir'), child_env());
    if (!is_resource($proc)) {
        return 'Could not start the run. Check "setsid" in web/config.php.';
    }
    proc_close($proc);   // setsid -f returns at once; the step carries on
    return null;
}

/**
 * Where a step is: not started, running, done, failed, refused (Python wouldn't start it), or stale.
 *
 * @param string $name Run name (already checked).
 * @param string $step "run" or an action.
 * @return array{state: string, log: string, result: array, started: ?int, finished: ?int, user: string}
 */
function step_state(string $name, string $step): array
{
    $dir = run_dir($name);
    $status = read_json("$dir/$step.status.json");
    $exitFile = "$dir/$step.log.exit";
    $log = is_file("$dir/$step.log") ? (string)file_get_contents("$dir/$step.log") : '';
    $state = $status['state'] ?? (is_file("$dir/$step.log") ? 'starting' : 'none');
    if (is_file($exitFile)) {
        if ($state === 'starting') {
            $state = 'refused';          // Python stopped before starting: its reason is in the log
        } elseif ($state === 'running') {
            $state = 'failed';           // ended without saving a result
        }
    } elseif (in_array($state, ['running', 'starting'], true)) {
        $since = (int)($status['started'] ?? filemtime("$dir/$step.log"));
        if (time() - $since > cfg('background_timeout_s')) {
            $state = 'stale';
        }
    }
    return [
        'state' => $state,
        'log' => $log,
        'result' => read_json("$dir/$step.result.json"),
        'started' => isset($status['started']) ? (int)$status['started'] : null,
        'finished' => isset($status['finished']) ? (int)$status['finished'] : null,
        'user' => (string)($status['user'] ?? ''),
    ];
}

/** Is this state still in progress? */
function in_progress(string $state): bool
{
    return $state === 'running' || $state === 'starting';
}

/**
 * The most recent runs $user may see, newest first.
 *
 * @param string $user  Signed-in user.
 * @param int    $limit How many.
 * @return array<int, array{name: string, info: array, state: string, summary: string}>
 */
function recent_runs(string $user, int $limit = 20): array
{
    $names = [];
    foreach (scandir(cfg('runs_dir')) ?: [] as $n) {
        if (preg_match(RUN_RE, $n)) {
            $names[] = $n;
        }
    }
    rsort($names);   // names start with the date and time
    $out = [];
    foreach ($names as $n) {
        if (count($out) >= $limit) {
            break;
        }
        $dir = rtrim(cfg('runs_dir'), '/') . "/$n";
        if (!is_file("$dir/run.json") || !can_see(read_json("$dir/run.json"), $user)) {
            continue;
        }
        $s = step_state($n, 'run');
        $out[] = ['name' => $n, 'info' => read_json("$dir/run.json"), 'state' => $s['state'],
            'summary' => (string)($s['result']['summary'] ?? '')];
    }
    return $out;
}

/**
 * Files people can download from a run: plain files directly in outputs/ with an allowed extension.
 *
 * @return string[]
 */
function output_files(string $name): array
{
    $files = [];
    foreach (scandir(run_dir($name) . '/outputs') ?: [] as $f) {
        if (downloadable($f) && is_file(run_dir($name) . "/outputs/$f")) {
            $files[] = $f;
        }
    }
    return $files;
}

/** May this file name be downloaded? No hidden files, no folders, only DOWNLOAD_TYPES. */
function downloadable(string $f): bool
{
    return $f === basename($f) && $f[0] !== '.' && isset(DOWNLOAD_TYPES[strtolower(pathinfo($f, PATHINFO_EXTENSION))]);
}

// ---------------------------------------------------------------- page layout

/**
 * Print the top of a page.
 *
 * @param string $title Browser tab title.
 * @param string $user  Signed-in user.
 * @param string $head  Extra HTML for <head>, e.g. the auto-refresh while a run is going.
 * @param string $env   Which Alma data the page shows or changes, for the banner under the header:
 *                      "sandbox", "production", "choose" (a form whose environment field decides),
 *                      "copy:<from>:<to>" (a tool that reads one environment and writes the other),
 *                      or "" (no Alma data: no banner).
 */
function page_start(string $title, string $user, string $head = '', string $env = ''): void
{
    $production = $env === 'production' || (str_starts_with($env, 'copy:') && str_contains($env, 'production'));
    ?><!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title><?= h($title) ?> - Alma Tools</title>
<?= $head ?>
<style>
  :root { --fg:#1d1d1f; --muted:#666; --line:#ddd; --bg:#fff; --soft:#f5f5f3; --ok:#1a7f37; --bad:#b42318; --warn:#9a6700; --accent:#275d8b; }
  * { box-sizing:border-box; }
  body { margin:0; font:15px/1.5 system-ui, sans-serif; color:var(--fg); background:var(--bg); }
  header { padding:12px 20px; border-bottom:1px solid var(--line); display:flex; justify-content:space-between; gap:12px; flex-wrap:wrap; }
  header a { color:var(--fg); text-decoration:none; font-weight:600; }
  main { max-width:980px; margin:0 auto; padding:20px; }
  h1 { font-size:1.4em; margin:0 0 4px; } h2 { font-size:1.1em; margin:28px 0 8px; } h3 { font-size:1em; margin:18px 0 6px; }
  .muted { color:var(--muted); } a { color:var(--accent); }
  table { border-collapse:collapse; width:100%; }
  th, td { text-align:left; padding:8px; border-bottom:1px solid var(--line); vertical-align:top; }
  .box { border:1px solid var(--line); border-radius:6px; padding:12px 14px; margin:16px 0; background:var(--soft); }
  .box.ok { border-color:var(--ok); } .box.bad { border-color:var(--bad); } .box.warn { border-color:var(--warn); }
  .ok-text { color:var(--ok); font-weight:600; } .bad-text { color:var(--bad); font-weight:600; } .warn-text { color:var(--warn); font-weight:600; }
  pre { white-space:pre-wrap; margin:8px 0 0; font-size:13px; max-height:420px; overflow:auto; }
  pre.diff .del { color:var(--bad); } pre.diff .add { color:var(--ok); }
  button { font:inherit; padding:6px 14px; border-radius:5px; border:1px solid var(--accent); background:var(--accent); color:#fff; cursor:pointer; }
  button.danger { background:var(--bad); border-color:var(--bad); }
  .cards { display:grid; grid-template-columns:repeat(auto-fill, minmax(260px, 1fr)); gap:12px; }
  .card { border:1px solid var(--line); border-radius:6px; padding:12px 14px; text-decoration:none; color:var(--fg); display:block; }
  .card:hover { border-color:var(--accent); background:var(--soft); }
  .card strong { color:var(--accent); } .tag { font-size:12px; border:1px solid var(--warn); color:var(--warn); border-radius:4px; padding:0 5px; margin-left:6px; }
  form.tool label.f { display:block; font-weight:600; margin:16px 0 4px; }
  form.tool input[type=text], form.tool input[type=number], form.tool select { font:inherit; padding:5px 7px; width:100%; max-width:440px; }
  .help { color:var(--muted); font-size:13px; margin:2px 0 0; } .err { color:var(--bad); font-size:14px; margin:2px 0 0; }
  .nav { display:flex; align-items:center; gap:18px; flex-wrap:wrap; }
  header.production { background:var(--bad); border-color:var(--bad); }
  header.production, header.production a, header.production .muted, header.production summary { color:#fff; }
  details.menu { position:relative; }
  details.menu summary { cursor:pointer; list-style:none; font-weight:600; color:var(--accent); }
  details.menu summary::-webkit-details-marker { display:none; }
  details.menu summary::after { content:" \25BE"; }
  details.menu ul { position:absolute; right:0; z-index:10; margin:6px 0 0; padding:6px 0; list-style:none; min-width:210px;
                    background:var(--bg); border:1px solid var(--line); border-radius:6px; box-shadow:0 4px 14px rgba(0,0,0,.12); }
  details.menu ul.wide { min-width:340px; }
  details.menu li a { display:block; padding:6px 14px; font-weight:400; color:var(--fg); }
  details.menu li a:hover { background:var(--soft); }
  details.menu li.head { padding:6px 14px 2px; font-size:12px; color:var(--muted); text-transform:uppercase; }
  details.menu li.empty { padding:6px 14px; color:var(--muted); }
  details.menu li.all a { border-top:1px solid var(--line); margin-top:4px; color:var(--accent); font-weight:600; }
  a.navlink { color:var(--accent); }
  /* Which Alma data the page is about: a stripe under the header. */
  .envbanner { padding:10px 20px; font-weight:600; border-bottom:1px solid; }
  .envbanner strong { letter-spacing:.06em; margin-right:8px; }
  .envbanner.sandbox { background:#fff4ce; border-color:#e0c04a; color:#5c4400; }
  .envbanner.production { background:var(--bad); border-color:#8a1a12; color:#fff; }
  /* On a form with an environment choice, show the banner (and header colour) for the option chosen. */
  body:has(#f_environment option[value=production]:checked) .envbanner.sandbox { display:none; }
  body:not(:has(#f_environment option[value=production]:checked)) .envbanner.choose.production { display:none; }
  body:has(#f_environment option[value=production]:checked) header { background:var(--bad); border-color:var(--bad); }
  body:has(#f_environment option[value=production]:checked) header :is(a, .muted, summary) { color:#fff; }
  .env { font-size:12px; font-weight:700; border-radius:4px; padding:1px 6px; white-space:nowrap; }
  .env.production { background:var(--bad); color:#fff; } .env.sandbox { background:#fff4ce; color:#5c4400; border:1px solid #e0c04a; }
  article.doc table { margin:10px 0 16px; font-size:14px; } article.doc th { background:var(--soft); }
  article.doc code { font-size:13px; background:var(--soft); padding:1px 4px; border-radius:3px; }
  article.doc pre.code { background:var(--soft); border:1px solid var(--line); border-radius:6px; padding:10px 12px; white-space:pre; overflow-x:auto; max-height:none; }
</style>
</head>
<body>
<header<?= $production ? ' class="production"' : '' ?>><a href="index.php">Alma Tools</a>
  <span class="nav">
    <details class="menu"><summary>Tools</summary>
      <ul>
<?php $cat = null; foreach (manifest($user)['tools'] as $t): ?>
<?php if ($t['category'] !== $cat): $cat = $t['category']; ?>        <li class="head"><?= h($cat) ?></li>
<?php endif; ?>        <li><a href="tool.php?t=<?= h(rawurlencode($t['slug'])) ?>"><?= h($t['name']) ?></a></li>
<?php endforeach; ?>
      </ul>
    </details>
    <details class="menu"><summary>Recent runs</summary>
      <ul class="wide">
<?php $recent = recent_runs($user, 10); if (!$recent): ?>        <li class="empty">None yet.</li>
<?php endif; foreach ($recent as $r): ?>        <li><a href="run.php?id=<?= h(rawurlencode($r['name'])) ?>"><?= env_tag((string)($r['info']['environment'] ?? '')) ?>
          <?= h(when((int)($r['info']['created'] ?? 0))) ?> · <?= h(tool_name($user, $r['info'])) ?> · <?= h($r['info']['user'] ?? '') ?></a></li>
<?php endforeach; ?>        <li class="all"><a href="runs.php">All recent runs</a></li>
      </ul>
    </details>
    <a class="navlink" href="rules.php">Rules</a>
    <a class="navlink" href="keys.php">API keys</a>
<?php if ((manifest($user)['access'] ?? 'list') !== 'ad'): ?>    <a class="navlink" href="users.php">Users</a>
<?php endif; ?>    <details class="menu"><summary>Help</summary>
      <ul>
<?php foreach (DOCS as $doc => [$label]): ?>        <li><a href="help.php?doc=<?= h($doc) ?>"><?= h($label) ?></a></li>
<?php endforeach; ?>
      </ul>
    </details>
    <span class="muted">Signed in as <?= h($user) ?></span>
  </span>
</header>
<?= env_banner($env) ?>
<main>
<?php
}

/**
 * The stripe under the header saying which Alma data the page shows or changes. See page_start().
 *
 * @param string $env "sandbox", "production", "choose", "copy:<from>:<to>" or "".
 * @return string HTML.
 */
function env_banner(string $env): string
{
    $sandbox = '<div class="envbanner sandbox%s"><strong>SANDBOX</strong>%s</div>';
    $production = '<div class="envbanner production%s"><strong>PRODUCTION</strong>%s</div>';
    $sandboxText = 'You are looking at and changing Alma Sandbox (test) data. Changes here don&rsquo;t affect the live catalogue.';
    $productionText = 'You are looking at and changing LIVE Alma Production data. Changes here affect the real catalogue.';
    if ($env === 'sandbox') {
        return sprintf($sandbox, '', $sandboxText);
    }
    if ($env === 'production') {
        return sprintf($production, '', $productionText);
    }
    if ($env === 'choose') {   // both are printed; CSS shows the one for the option chosen in the form
        return sprintf($sandbox, ' choose', $sandboxText) . "\n" . sprintf($production, ' choose', $productionText);
    }
    if (str_starts_with($env, 'copy:')) {
        [, $from, $to] = array_pad(explode(':', $env), 3, '');
        $text = 'This tool reads Alma ' . h(ucfirst($from)) . ' data and writes to Alma ' . h(ucfirst($to)) . '.'
            . ($to === 'production' ? ' Changes affect the real catalogue.' : ' Production records are not changed.');
        return sprintf($production, '', $text);
    }
    return '';
}

/** A small coloured "Production" / "Sandbox" label, or "" for runs that don't use Alma. */
function env_tag(string $env): string
{
    return in_array($env, ['production', 'sandbox'], true)
        ? '<span class="env ' . $env . '">' . h(ucfirst($env)) . '</span>' : '';
}

/** The tool's name for a run (from run.json), even if the tool no longer exists. */
function tool_name(string $user, array $info): string
{
    $t = find_tool($user, (string)($info['tool'] ?? ''));
    return (string)($t['name'] ?? $info['tool'] ?? '');
}

/**
 * The banner setting (see page_start) for a run: copy tools say both directions.
 *
 * @param array|null $tool The tool's manifest entry, or null.
 * @param array      $info The run's run.json.
 */
function run_env(?array $tool, array $info): string
{
    if (!empty($tool['copies'])) {
        return 'copy:' . $tool['copies'][0] . ':' . $tool['copies'][1];
    }
    return (string)($info['environment'] ?? '');
}

/**
 * The banner setting for a tool's form page.
 *
 * @param array $tool The tool's manifest entry.
 */
function tool_env(array $tool): string
{
    if (!empty($tool['copies'])) {
        return 'copy:' . $tool['copies'][0] . ':' . $tool['copies'][1];
    }
    foreach ($tool['fields'] as $f) {
        if ($f['name'] === 'environment') {   // one choice: that environment; several: the one chosen
            return count($f['choices']) > 1 ? 'choose' : (string)($f['choices'][0][0] ?? '');
        }
    }
    return '';
}

/** Print the end of a page. */
function page_end(): void
{
    $version = (string)($GLOBALS['alma_tools_version'] ?? '');
    echo "</main>\n";
    if ($version !== '') {
        echo '<footer class="muted" style="text-align:center;font-size:12px;padding:16px">Alma Tools ' . h($version) . "</footer>\n";
    }
    echo "</body>\n</html>\n";
}

/**
 * One line about a key check (see alma_tools/keycheck.py): ✓ verified, or ✗ and why.
 *
 * @param array|null $c A saved check, or null if never checked.
 * @return string HTML.
 */
function key_check_line(?array $c): string
{
    if (!$c) {
        return '<span class="muted">Not checked yet.</span>';
    }
    $when = ' <span class="muted">(checked ' . h(when((int)($c['checked'] ?? 0))) . ')</span>';
    return ($c['ok'] ? '<span class="ok-text">✓</span> ' : '<span class="bad-text">✗</span> ') . h($c['message']) . $when;
}

/** A date and time for display. */
function when(?int $t): string
{
    return $t ? date('Y-m-d H:i', $t) : '';
}

// ---------------------------------------------------------------- showing forms and results

/**
 * Print one form field.
 *
 * @param array  $f     Field from the manifest.
 * @param mixed  $value Value to show (what was submitted, or the default).
 * @param string $error Message to show under it ("" for none).
 */
function render_field(array $f, $value, string $error): void
{
    $id = 'f_' . $f['name'];
    $name = h($f['name']);
    $req = $f['required'] ? ' required' : '';
    if ($f['type'] === 'checkbox') {
        echo '<label class="f"><input type="checkbox" name="' . $name . '" value="1"' . ($value ? ' checked' : '') . '> '
            . h($f['label']) . '</label>';
    } else {
        echo '<label class="f" for="' . h($id) . '">' . h($f['label']) . ($f['required'] ? '' : ' <span class="muted">(optional)</span>') . '</label>';
        switch ($f['type']) {
            case 'select':
                echo '<select id="' . h($id) . '" name="' . $name . '">';
                foreach ($f['choices'] as [$v, $label]) {
                    echo '<option value="' . h($v) . '"' . ((string)$value === (string)$v ? ' selected' : '') . '>' . h($label) . '</option>';
                }
                echo '</select>';
                break;
            case 'file':
                $accept = $f['accept'] ? implode(',', array_map(fn($a) => '.' . trim($a), explode(',', $f['accept']))) : '';
                echo '<input id="' . h($id) . '" type="file" name="' . $name . '"' . ($accept ? ' accept="' . h($accept) . '"' : '') . $req . '>';
                break;
            case 'number':
                echo '<input id="' . h($id) . '" type="number" step="any" name="' . $name . '" value="' . h($value) . '"'
                    . ($f['min'] !== null ? ' min="' . h($f['min']) . '"' : '') . ($f['max'] !== null ? ' max="' . h($f['max']) . '"' : '') . $req . '>';
                break;
            case 'mms_id':
                echo '<input id="' . h($id) . '" type="text" inputmode="numeric" pattern="\s*\d{6,25}\s*" name="' . $name . '" value="' . h($value) . '"' . $req . '>';
                break;
            default:
                echo '<input id="' . h($id) . '" type="text" maxlength="500" name="' . $name . '" value="' . h($value) . '"' . $req . '>';
        }
    }
    if ($f['help'] !== '') {
        echo '<p class="help">' . h($f['help']) . '</p>';
    }
    if ($error !== '') {
        echo '<p class="err">' . h($error) . '</p>';
    }
}

/**
 * Print a step's result: summary, sections, download links.
 *
 * @param array  $r    The step's result (from <step>.result.json).
 * @param string $name Run name, for download links.
 */
function render_result(array $r, string $name): void
{
    $ok = (bool)($r['ok'] ?? false);
    echo '<div class="box ' . ($ok ? 'ok' : 'bad') . '"><span class="' . ($ok ? 'ok-text' : 'bad-text') . '">'
        . h($r['summary'] ?? '') . '</span></div>';
    foreach ($r['sections'] ?? [] as $s) {
        echo '<h3>' . h($s['title']) . '</h3>';
        switch ($s['kind']) {
            case 'pairs':
                echo '<table>';
                foreach ($s['pairs'] as [$a, $b]) {
                    echo '<tr><th style="width:30%">' . h($a) . '</th><td>' . h($b) . '</td></tr>';
                }
                echo '</table>';
                break;
            case 'list':
                if (!$s['items']) {
                    echo '<p class="muted">' . h($s['empty'] ?? 'None') . '</p>';
                } else {
                    echo '<ul>';
                    foreach ($s['items'] as $i) {
                        echo '<li>' . h($i) . '</li>';
                    }
                    echo '</ul>';
                }
                break;
            case 'table':
                echo '<table><tr>';
                foreach ($s['columns'] as $c) {
                    echo '<th>' . h($c) . '</th>';
                }
                echo '</tr>';
                foreach ($s['rows'] as $row) {
                    echo '<tr>';
                    foreach ($row as $c) {
                        echo '<td>' . h($c) . '</td>';
                    }
                    echo '</tr>';
                }
                echo '</table>';
                if (!empty($s['note'])) {
                    echo '<p class="muted">' . h($s['note']) . '</p>';
                }
                break;
            default:   // text; lines starting with - / + are shown as removed / added
                echo '<pre class="diff">';
                foreach (preg_split('/\R/', (string)$s['text']) as $line) {
                    $cls = $line !== '' && $line[0] === '-' ? 'del' : ($line !== '' && $line[0] === '+' ? 'add' : '');
                    echo $cls ? '<span class="' . $cls . '">' . h($line) . "</span>\n" : h($line) . "\n";
                }
                echo '</pre>';
        }
    }
    $files = array_values(array_intersect($r['files'] ?? [], output_files($name)));
    if ($files) {
        echo '<h3>Download</h3><ul>';
        foreach ($files as $f) {
            echo '<li><a href="download.php?id=' . h(rawurlencode($name)) . '&amp;file=' . h(rawurlencode($f)) . '">' . h($f) . '</a></li>';
        }
        echo '</ul>';
    }
}
