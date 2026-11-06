<?php
// @package local_flinch

namespace local_flinch;

/**
 * Adds the Flinch SDK, in shadow mode, to the pages an admin chose (quiz attempt pages by default).
 */
class hook_callbacks {
    /** Page types that may be recorded. Everything else is never touched. */
    const PAGES = ['mod-quiz-attempt', 'mod-quiz-summary'];

    public static function before_standard_head_html_generation(
        \core\hook\output\before_standard_head_html_generation $hook
    ): void {
        global $PAGE, $CFG;
        $cfg = get_config('local_flinch');
        if (empty($cfg->enabled) || empty($cfg->publickey) || during_initial_install()) {
            return;
        }
        $pages = array_filter(explode(',', $cfg->pages ?? 'mod-quiz-attempt'));
        if (!in_array($PAGE->pagetype, array_intersect($pages, self::PAGES), true)) {
            return;
        }
        $attempt = $PAGE->url->get_param('attempt');
        $attrs = [
            'src' => $cfg->sdkurl ?: 'https://cdn.flinchhq.dev/v0/flinch.js',
            'data-key' => $cfg->publickey,
            'data-env' => 'moodle',
            'data-endpoint' => $cfg->endpoint ?: 'https://api.flinchhq.dev',
            'async' => 'async',
        ];
        if (!empty($cfg->consent)) {
            $attrs['data-consent'] = 'required';
        }
        $quiz = [
            'src' => $CFG->wwwroot . '/local/flinch/quiz.js?v=' . get_config('local_flinch', 'version'),
            'data-attempt' => $attempt ? self::attempt_ref((int) $attempt, $cfg->salt ?? '') : '',
            'data-page' => (int) $PAGE->url->get_param('page'),
            'data-pagetype' => $PAGE->pagetype,
            'defer' => 'defer',
        ];
        $hook->add_html(\html_writer::tag('script', '', $attrs) . \html_writer::tag('script', '', $quiz));
    }

    /**
     * Links the pages of one attempt together without telling Flinch which attempt (or student) it is.
     */
    public static function attempt_ref(int $attemptid, string $salt): string {
        return substr(hash_hmac('sha256', 'attempt:' . $attemptid, $salt), 0, 24);
    }
}
