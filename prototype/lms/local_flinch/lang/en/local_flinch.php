<?php
// @package local_flinch

defined('MOODLE_INTERNAL') || die();

$string['pluginname'] = 'Flinch';
$string['enabled'] = 'Record quiz sessions';
$string['enabled_desc'] = 'Shadow mode: Flinch only observes. It never blocks a student, changes a grade or shows anything to students.';
$string['publickey'] = 'Public key';
$string['publickey_desc'] = 'Your Flinch public key (starts with pk_). It can only send data, never read it.';
$string['endpoint'] = 'Flinch API address';
$string['endpoint_desc'] = 'Where session data is sent.';
$string['sdkurl'] = 'Flinch script address';
$string['sdkurl_desc'] = 'Where the Flinch script is loaded from.';
$string['pages'] = 'Pages to record';
$string['pages_desc'] = 'Flinch is added only to these pages. Nothing else on the site is recorded.';
$string['page_attempt'] = 'Quiz attempt pages';
$string['page_summary'] = 'Quiz summary page (before submitting)';
$string['consent'] = 'Wait for consent';
$string['consent_desc'] = 'Record nothing until the page calls Flinch.consent(), for example from your consent banner.';
$string['privacy:metadata:flinch'] = 'On the pages chosen in the settings, the Flinch script sends input timing to Flinch to tell people from automated agents. Names, user ids, answers and anything typed are never sent.';
$string['privacy:metadata:flinch:pointer'] = 'Mouse and touch movement and clicks, with timing.';
$string['privacy:metadata:flinch:keytiming'] = 'When keys are pressed and released, as a coarse class (letter, digit, space and so on), never which key.';
$string['privacy:metadata:flinch:quizevents'] = 'Quiz page events: a question shown (its type and word count), an answer changed, a paste (size range only), a page submitted.';
$string['privacy:metadata:flinch:attempt'] = 'A one-way hash of the attempt id, salted for this site, so pages of one attempt can be linked without identifying it.';
