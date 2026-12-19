#!/bin/sh
# Runs once, on an empty data directory, as the bootstrap superuser (POSTGRES_USER) over the local socket.
# The roles and the schema are defined in infra/postgres/roles.sh (mounted at /opt/kbt/roles.sh), which the
# db-roles service also runs on every start; see that file.
set -eu

export PGUSER="$POSTGRES_USER" PGDATABASE="$POSTGRES_DB"
exec sh /opt/kbt/roles.sh
