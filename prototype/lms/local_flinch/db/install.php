<?php
// @package local_flinch

defined('MOODLE_INTERNAL') || die();

/**
 * A random salt for this site, so attempt ids sent to Flinch are hashes nobody else can reverse or match.
 */
function xmldb_local_flinch_install() {
    set_config('salt', random_string(32), 'local_flinch');
    return true;
}
