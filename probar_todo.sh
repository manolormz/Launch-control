#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

node run.mjs db/schema_base.sql db/missions.sql db/missions.sql db/missions_test.sql
python3 -m unittest tests.test_dispatcher tests.test_e2e tests.test_escenarios -v
python3 -m unittest tests.test_concurrencia_pg -v
python3 -m unittest tests.test_extras_pg -v
