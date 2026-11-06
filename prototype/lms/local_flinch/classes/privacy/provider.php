<?php
// @package local_flinch

namespace local_flinch\privacy;

use core_privacy\local\metadata\collection;

/**
 * Flinch stores nothing in Moodle. On the pages it is enabled for, it sends input timing to Flinch.
 */
class provider implements \core_privacy\local\metadata\provider {
    public static function get_metadata(collection $collection): collection {
        $collection->add_external_location_link('flinch', [
            'pointer' => 'privacy:metadata:flinch:pointer',
            'keytiming' => 'privacy:metadata:flinch:keytiming',
            'quizevents' => 'privacy:metadata:flinch:quizevents',
            'attempt' => 'privacy:metadata:flinch:attempt',
        ], 'privacy:metadata:flinch');
        return $collection;
    }
}
