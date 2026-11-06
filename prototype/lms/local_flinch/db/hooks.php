<?php
// @package local_flinch

defined('MOODLE_INTERNAL') || die();

$callbacks = [
    [
        'hook' => \core\hook\output\before_standard_head_html_generation::class,
        'callback' => [\local_flinch\hook_callbacks::class, 'before_standard_head_html_generation'],
    ],
];
