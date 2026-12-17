<?php
/**
 * Settings for the web pages.
 *
 * The Alma settings and API keys are in the project's .env file, which only the
 * Python package reads; these pages never see the keys. Each server has one key, so one
 * Alma environment, and nobody chooses it. Who may use Alma Tools is also set there
 * (ALMA_OWNERS, ALMA_ACCESS) and on the Users page, and Python checks it itself.
 * Read a setting with cfg('name') (lib.php). See docs/server-installation.md.
 *
 * @package AlmaTools
 * @return array<string, mixed>
 */

return [
    // The project folder (the one with alma_tools/ and .env). Python runs from here.
    'project_dir' => dirname(__DIR__),

    // Python inside the project's virtual environment.
    'python' => dirname(__DIR__) . '/.venv/bin/python',

    // Run folders: must be writable by the web server user and NOT inside the web folder.
    // The pages pass this to Python, so it wins over ALMA_RUNS_DIR in .env. The environment
    // variable ALMA_RUNS_DIR overrides it here, for testing on your own computer.
    'runs_dir' => getenv('ALMA_RUNS_DIR') ?: dirname(__DIR__) . '/runs',

    // The server variable that holds the signed-in user (set by the web server's SSO).
    'user_var' => 'REMOTE_USER',

    // Only for testing on your own computer with `php -S` (no SSO there). Ignored under Apache.
    'dev_user' => getenv('ALMA_DEV_USER') ?: '',

    // Who may use the tools: owners in .env (ALMA_OWNERS), everyone else on the Users page (users.php).

    // Largest file accepted for uploads. PHP's upload_max_filesize and post_max_size must be at least this.
    'max_upload_mb' => 10,

    // The session cookie's name. Every app on the same host needs its own (PHP's default is PHPSESSID),
    // so one app's session can't be read or overwritten by another. The cookie is also limited to
    // this app's URL folder.
    'session_name' => 'almatools',

    // Time zone for the dates shown on the pages.
    'timezone' => 'America/Edmonton',

    // A run that hasn't finished after this many seconds is shown as failed (e.g. the server restarted).
    'background_timeout_s' => 7200,

    // Used to start runs in the background (util-linux 2.31 or newer, for the -f option).
    'setsid' => '/usr/bin/setsid',
];
