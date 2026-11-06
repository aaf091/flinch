<?php
// Seed the local demo Moodle with one course, four quizzes and ten test students.
// Run by lms/setup.sh inside the Moodle container. Safe to run again: it stops if the course exists.
//
// Students are created with the "nologin" authentication method and no password, so nobody can
// sign in as them until an admin sets a password and switches them to manual accounts
// (docs/moodle-local.md). This script never handles passwords.

define('CLI_SCRIPT', true);
require('/var/www/html/config.php');
require_once($CFG->libdir . '/clilib.php');
require_once($CFG->libdir . '/testing/classes/util.php');
require_once($CFG->dirroot . '/mod/quiz/locallib.php');

const COURSE = 'SYS101';
const STUDENTS = 10;

if ($DB->record_exists('course', ['shortname' => COURSE])) {
    cli_writeln('Demo course already exists, nothing to do.');
    exit(0);
}

\core\session\manager::set_user(get_admin());
$gen = testing_util::get_data_generator();
$qgen = $gen->get_plugin_generator('core_question');
$quizgen = $gen->get_plugin_generator('mod_quiz');

$course = $gen->create_course([
    'fullname' => 'Computer Systems (demo)',
    'shortname' => COURSE,
    'summary' => 'Demo course for Flinch tests. Not a real class.',
]);
$cat = $qgen->create_question_category(['contextid' => context_course::instance($course->id)->id,
                                        'name' => 'Computer Systems demo']);

for ($i = 1; $i <= STUDENTS; $i++) {
    $u = $gen->create_user([
        'username' => sprintf('student%02d', $i),
        'firstname' => 'Test',
        'lastname' => sprintf('Student %02d', $i),
        'email' => sprintf('student%02d@example.com', $i),
        'auth' => 'nologin',
    ]);
    $gen->enrol_user($u->id, $course->id, 'student');
}

/** A multiple-choice question with one right answer (the first). Texts vary in length on purpose. */
function mc($qgen, $cat, string $name, string $text, array $options) {
    $answers = [];
    foreach (array_pad($options, 5, '') as $o) {
        $answers[] = ['text' => $o, 'format' => FORMAT_PLAIN];
    }
    return $qgen->create_question('multichoice', 'one_of_four', [
        'category' => $cat->id, 'name' => $name,
        'questiontext' => ['text' => $text, 'format' => FORMAT_HTML],
        'answer' => $answers, 'fraction' => ['1.0', '0.0', '0.0', '0.0', '0.0'],
    ]);
}

function sa($qgen, $cat, string $name, string $text, string $answer) {
    return $qgen->create_question('shortanswer', 'frogtoad', [
        'category' => $cat->id, 'name' => $name,
        'questiontext' => ['text' => $text, 'format' => FORMAT_HTML],
        'answer' => [$answer, '*'], 'fraction' => ['1.0', '0.0'],
        'feedback' => [['text' => 'Correct.', 'format' => FORMAT_HTML], ['text' => 'Not quite.', 'format' => FORMAT_HTML]],
    ]);
}

$mcq = [
    ['Cache line', 'What is the usual size of a cache line on modern x86 processors?', ['64 bytes', '8 bytes', '4 KB', '1 MB']],
    ['Locality', 'A loop reads <code>a[0]</code>, <code>a[1]</code>, <code>a[2]</code> and so on in order. ' .
        'Which kind of locality does this mostly benefit from?', ['Spatial locality', 'Temporal locality', 'No locality', 'Branch locality']],
    ['TLB', 'What does a TLB cache?', ['Virtual-to-physical address translations', 'Instructions', 'Disk blocks', 'DNS answers']],
    ['Page fault', 'A program touches a page that is valid but not currently in physical memory. Its page table ' .
        'entry is marked not present, the kernel has a copy of the page on disk, and no other process is using ' .
        'it. Which of these best describes what happens next, from the hardware raising the exception to the ' .
        'instruction finishing?',
        ['A page fault: the kernel loads the page, updates the page table, and the instruction is re-run',
         'A segmentation fault ends the program', 'The CPU waits for the disk without the kernel', 'The TLB loads the page itself']],
    ['Write-back', 'In a write-back cache, when is modified data written to memory?',
        ['When the line is evicted', 'On every write', 'Never', 'At every context switch']],
    ['Two\'s complement', 'What is -1 in 8-bit two\'s complement?', ['11111111', '10000001', '00000001', '10000000']],
    ['Endianness', 'On a little-endian machine, the 32-bit value 0x12345678 is stored at address A. ' .
        'Which byte is at address A?', ['0x78', '0x12', '0x34', '0x56']],
    ['Fork', 'How many processes exist after a process with no children calls <code>fork()</code> twice in a row ' .
        '(both calls in the same straight-line code, no checks of the return value)?', ['4', '2', '3', '1']],
];
$saq = [
    ['Syscall', 'Name the system call that replaces the current process image with a new program.', 'exec*'],
    ['Signal', 'Which signal does Ctrl+C send to the foreground process? (for example SIGxxx)', 'SIGINT'],
    ['Bits', 'How many bits are in a byte?', '8'],
    ['Scheduler', 'What do we call the time a process may run on the CPU before the scheduler may switch to another one?',
        '*quantum*'],
    ['Deadlock', 'What is the name for a situation in which two threads each wait for a lock the other one holds?', 'deadlock'],
];

/** A quiz with the given questions; $perpage questions per page (0 = all on one page). */
function quiz($quizgen, $course, string $name, array $questions, int $perpage, int $timelimit = 0) {
    $quiz = $quizgen->create_instance(['course' => $course->id, 'name' => $name, 'questionsperpage' => $perpage,
                                       'timelimit' => $timelimit, 'grade' => 10, 'sumgrades' => count($questions)]);
    foreach ($questions as $n => $q) {
        quiz_add_quiz_question($q->id, $quiz, $perpage ? intdiv($n, $perpage) + 1 : 1);
    }
    return $quiz;
}

$mcs = array_map(fn($q) => mc($qgen, $cat, ...$q), $mcq);
$sas = array_map(fn($q) => sa($qgen, $cat, ...$q), $saq);
$essay = $qgen->create_question('essay', 'plain', [
    'category' => $cat->id, 'name' => 'Reflection',
    'questiontext' => ['text' => 'In a few sentences, explain why caches make programs faster, ' .
                                 'and give one example of code that would not benefit.', 'format' => FORMAT_HTML],
]);

quiz($quizgen, $course, 'Practice quiz: memory and caches', $mcs, 1);
quiz($quizgen, $course, 'Short answers', $sas, 1);
quiz($quizgen, $course, 'Timed check (10 minutes)', array_slice($mcs, 0, 6), 0, 600);
quiz($quizgen, $course, 'Reflection', [$essay], 1);

cli_writeln('Seeded ' . COURSE . ': 4 quizzes, ' . count($mcs) + count($sas) + 1 . ' questions, ' . STUDENTS .
            ' test students (no passwords set).');
