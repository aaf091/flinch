<?php
// @package local_flinch

defined('MOODLE_INTERNAL') || die();

if ($hassiteconfig) {
    $settings = new admin_settingpage('local_flinch', get_string('pluginname', 'local_flinch'));
    $ADMIN->add('localplugins', $settings);

    $settings->add(new admin_setting_configcheckbox('local_flinch/enabled',
        get_string('enabled', 'local_flinch'), get_string('enabled_desc', 'local_flinch'), 0));
    $settings->add(new admin_setting_configtext('local_flinch/publickey',
        get_string('publickey', 'local_flinch'), get_string('publickey_desc', 'local_flinch'), '', '/^(pk_[A-Za-z0-9_-]{8,})?$/'));
    $settings->add(new admin_setting_configtext('local_flinch/endpoint',
        get_string('endpoint', 'local_flinch'), get_string('endpoint_desc', 'local_flinch'),
        'https://api.flinchhq.dev', PARAM_URL));
    $settings->add(new admin_setting_configtext('local_flinch/sdkurl',
        get_string('sdkurl', 'local_flinch'), get_string('sdkurl_desc', 'local_flinch'),
        'https://cdn.flinchhq.dev/v0/flinch.js', PARAM_URL));
    $settings->add(new admin_setting_configmulticheckbox('local_flinch/pages',
        get_string('pages', 'local_flinch'), get_string('pages_desc', 'local_flinch'),
        ['mod-quiz-attempt' => 1],
        ['mod-quiz-attempt' => get_string('page_attempt', 'local_flinch'),
         'mod-quiz-summary' => get_string('page_summary', 'local_flinch')]));
    $settings->add(new admin_setting_configcheckbox('local_flinch/consent',
        get_string('consent', 'local_flinch'), get_string('consent_desc', 'local_flinch'), 0));
}
