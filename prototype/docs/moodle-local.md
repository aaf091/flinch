# Local Moodle for Flinch demos

A Moodle 4.5 LTS site on this machine only (http://localhost:8080), with a demo course, four quizzes and the
`local_flinch` plugin. Use it for demos and red-team tests. Never point agents at a real school's Moodle.

You choose every password. The setup scripts never create or store one.

## 1. Start Moodle

```bash
cd prototype/lms
cp .env.example .env        # then set MOODLE_DB_PASS to any value
./setup.sh
```

The first run fetches Moodle (about 450 MB, into `lms/moodle/`, which git ignores), starts it in Docker and prints
an install command.

## 2. Install it once

Run the printed command. It asks for the database password (the one in `.env`) and for an admin password you choose.
Then run `./setup.sh` again. That installs the plugin and seeds:

- the course **Computer Systems (demo)** (`SYS101`)
- quizzes: *Practice quiz: memory and caches* (8 multiple-choice questions, one per page), *Short answers* (5),
  *Timed check (10 minutes)* (6 on one page) and *Reflection* (one essay)
- ten test students, `student01` to `student10`, who can't sign in yet

## 3. Let a test student sign in

As admin: Site administration > Users > Browse list of users > edit `student01`. Set **Authentication method** to
*Manual accounts* and set a **New password**. Do this only for the students you need. If the red-team runner should
sign in as one, put that password in an environment variable and name the variable in the scope file's
`test_accounts` (never the password itself).

## 4. Connect the plugin to your local Flinch API

1. Start the API: `cd prototype && uvicorn server.app:create_app --factory --port 8000`
2. Allow the Moodle origin for the lab customer. `origins` replaces the list, so include the current ones
   (see `python -m server.customers list`):
   `python -m server.customers origins flinch-lab http://localhost:8000 http://localhost:8080`
3. In Moodle: Site administration > Plugins > Local plugins > Flinch. Turn on **Record quiz sessions**, paste the lab
   customer's public key, set **Flinch API address** to `http://localhost:8000` and **Flinch script address** to
   `http://localhost:8000/v0/flinch.js`.

Quiz attempt pages now load the SDK in shadow mode. Students see nothing different.

## What the plugin sends

Only what the SDK sends anywhere (pointer movement, key timing as a coarse class, focus changes) plus quiz events from
`local_flinch/quiz.js`: question shown (type and word count), answer changed, paste (size range), navigation, time on
each page, attempt submitted, and a salted hash that links the pages of one attempt. Never names, user ids, question
text, answers or anything typed. Moodle's privacy registry lists this (Site administration > Users > Privacy and
policies > Plugin privacy registry).

## Reset

`./setup.sh reset` deletes the local database and Moodle files and starts again.
