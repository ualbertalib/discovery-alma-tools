<?php
/**
 * A small Markdown-to-HTML converter for the documentation in docs/.
 *
 * It handles only what the docs use: headings, paragraphs, bulleted and numbered
 * lists (nested by indenting), tables, fenced code blocks, `code`, **bold**,
 * *italic* and [links](target). Everything is HTML-escaped first, so nothing in
 * a .md file can add its own HTML or scripts to the page.
 *
 * Links are passed to a callback that turns a Markdown target ("overview.md")
 * into a page URL ("help.php?doc=overview"), or returns null to show the link
 * text without a link.
 *
 * @package AlmaTools
 */
declare(strict_types=1);

/**
 * Convert Markdown text to HTML.
 *
 * @param string   $md   The Markdown text.
 * @param callable $link fn(string $target): ?string, the URL for a link target (null = no link).
 * @return string HTML.
 */
function markdown_to_html(string $md, callable $link): string
{
    $lines = preg_split('/\R/', $md);
    $html = '';
    $para = [];        // lines of the paragraph being collected
    $lists = [];       // open lists: [['tag' => 'ul'|'ol', 'indent' => n], ...]
    $n = count($lines);

    $flushPara = function () use (&$para, &$html, $link) {
        if ($para) {
            $html .= '<p>' . md_inline(implode(' ', $para), $link) . "</p>\n";
            $para = [];
        }
    };
    $closeLists = function (int $toIndent = -1) use (&$lists, &$html) {
        while ($lists && end($lists)['indent'] > $toIndent) {
            $html .= '</li></' . array_pop($lists)['tag'] . ">\n";
        }
    };

    for ($i = 0; $i < $n; $i++) {
        $line = $lines[$i];

        // Fenced code block: ``` ... ```
        if (preg_match('/^\s*```/', $line)) {
            $flushPara();
            $closeLists();
            $code = [];
            for ($i++; $i < $n && !preg_match('/^\s*```/', $lines[$i]); $i++) {
                $code[] = $lines[$i];
            }
            $html .= '<pre class="code">' . h(implode("\n", $code)) . "</pre>\n";
            continue;
        }

        // Blank line: ends a paragraph or a list.
        if (trim($line) === '') {
            $flushPara();
            $closeLists();
            continue;
        }

        // Heading: # to ####
        if (preg_match('/^(#{1,4})\s+(.*)$/', $line, $m)) {
            $flushPara();
            $closeLists();
            $level = strlen($m[1]);
            $html .= "<h$level>" . md_inline($m[2], $link) . "</h$level>\n";
            continue;
        }

        // Table: a "|" row followed by a |---|---| row.
        if (preg_match('/^\s*\|/', $line) && $i + 1 < $n && preg_match('/^\s*\|[\s:|-]+\|\s*$/', $lines[$i + 1])) {
            $flushPara();
            $closeLists();
            $html .= '<table class="doc">' . "\n<tr>";
            foreach (md_cells($line) as $cell) {
                $html .= '<th>' . md_inline($cell, $link) . '</th>';
            }
            $html .= "</tr>\n";
            for ($i += 2; $i < $n && preg_match('/^\s*\|/', $lines[$i]); $i++) {
                $html .= '<tr>';
                foreach (md_cells($lines[$i]) as $cell) {
                    $html .= '<td>' . md_inline($cell, $link) . '</td>';
                }
                $html .= "</tr>\n";
            }
            $i--;
            $html .= "</table>\n";
            continue;
        }

        // List item: "- text", "* text" or "1. text", nested by indenting.
        if (preg_match('/^(\s*)([-*]|\d+\.)\s+(.*)$/', $line, $m)) {
            $flushPara();
            $indent = strlen($m[1]);
            $tag = ctype_digit($m[2][0]) ? 'ol' : 'ul';
            $closeLists($indent);
            if ($lists && end($lists)['indent'] === $indent && end($lists)['tag'] !== $tag) {
                $closeLists($indent - 1);
            }
            if (!$lists || end($lists)['indent'] < $indent) {
                $html .= "<$tag>\n<li>";
                $lists[] = ['tag' => $tag, 'indent' => $indent];
            } else {
                $html .= "</li>\n<li>";
            }
            // Join the item's wrapped lines first, so **bold** etc. can span them.
            $text = $m[3];
            while ($i + 1 < $n && preg_match('/^\s+\S/', $lines[$i + 1])
                   && !preg_match('/^\s*([-*]|\d+\.)\s+|^\s*```/', $lines[$i + 1])) {
                $text .= ' ' . trim($lines[++$i]);
            }
            $html .= md_inline($text, $link);
            continue;
        }

        // An indented line inside a list continues the current item.
        if ($lists && preg_match('/^\s+\S/', $line)) {
            $html .= ' ' . md_inline(trim($line), $link);
            continue;
        }

        $closeLists();
        $para[] = trim($line);
    }
    $flushPara();
    $closeLists();
    return $html;
}

/**
 * The cells of one table row: "| a | b |" -> ["a", "b"].
 *
 * @param string $row The row's Markdown.
 * @return string[] Cell texts, trimmed.
 */
function md_cells(string $row): array
{
    return array_map('trim', explode('|', trim(trim($row), '|')));
}

/**
 * Convert the inline parts of one line: `code`, **bold**, *italic*, [links](target).
 *
 * Code spans are taken out first, so nothing inside them is changed.
 *
 * @param string   $text The Markdown text.
 * @param callable $link See markdown_to_html().
 * @return string HTML.
 */
function md_inline(string $text, callable $link): string
{
    $codes = [];
    $text = preg_replace_callback('/`([^`]+)`/', function ($m) use (&$codes) {
        $codes[] = '<code>' . h($m[1]) . '</code>';
        return "\x00" . (count($codes) - 1) . "\x00";
    }, $text);

    $text = h($text);
    $text = preg_replace('/\*\*(.+?)\*\*/', '<strong>$1</strong>', $text);
    $text = preg_replace('/(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])/', '<em>$1</em>', $text);
    $text = preg_replace_callback('/\[([^\]]+)\]\(([^)\s]+)\)/', function ($m) use ($link) {
        $url = $link(html_entity_decode($m[2], ENT_QUOTES, 'UTF-8'));
        return $url === null ? $m[1] : '<a href="' . h($url) . '">' . $m[1] . '</a>';
    }, $text);

    return preg_replace_callback("/\x00(\d+)\x00/", fn($m) => $codes[(int)$m[1]], $text);
}
