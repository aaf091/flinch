#!/usr/bin/env bash
# Local Moodle 4.5 LTS for Flinch demos and red-team tests (http://localhost:8080, this machine only).
#
#   ./setup.sh          start Moodle; once it is installed, seed the demo course
#   ./setup.sh reset    delete the local Moodle database and files, then start again
#
# This script never creates or stores passwords. You choose them:
#   - the database password, in lms/.env (copy .env.example)
#   - the admin password, when you run the install command this script prints
#   - student passwords, in Moodle's admin pages after seeding (see docs/moodle-local.md)
set -euo pipefail
cd "$(dirname "$0")"

if [[ "${1:-}" == "reset" ]]; then
  docker compose down -v
  rm -f moodle/config.php
fi

[[ -d moodle ]] || git clone --depth 1 -b MOODLE_405_STABLE https://github.com/moodle/moodle.git moodle

if [[ ! -f .env ]] || ! grep -q '^MOODLE_DB_PASS=..*' .env; then
  echo "Copy .env.example to .env and set MOODLE_DB_PASS (any value; it only protects the local database)."
  exit 1
fi

docker compose up -d --wait
docker compose exec -T web chown -R www-data:www-data /var/www/moodledata

if [[ ! -f moodle/config.php ]]; then
  cat <<'MSG'
Moodle is running but not installed yet. Install it once with the command below. It asks for the
database password (the one in lms/.env) and for an admin password you choose:

  cd prototype/lms && docker compose exec web php admin/cli/install.php --lang=en --agree-license \
    --wwwroot=http://localhost:8080 --dataroot=/var/www/moodledata \
    --dbtype=pgsql --dbhost=db --dbname=moodle --dbuser=moodle \
    --fullname="Flinch Demo University" --shortname=flinchdemo \
    --adminuser=admin --adminemail=admin@example.com

Then run ./setup.sh again to seed the demo course.
MSG
  exit 0
fi

docker compose exec -T web chown -R www-data:www-data /var/www/moodledata
docker compose exec -T web php admin/cli/upgrade.php --non-interactive > /dev/null   # picks up plugin changes
docker compose exec -T web php /opt/flinch-seed/seed.php
echo "Done. Moodle is at http://localhost:8080. Student accounts can't sign in until you set their passwords."
