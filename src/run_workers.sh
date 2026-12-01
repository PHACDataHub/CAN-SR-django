#!/bin/sh
set -eu

# django-tasks-db's db_worker has no built-in concurrency option, so this
# script fans out several worker processes (concurrency controlled via
# WORKER_COUNT) and waits on them, keeping the container alive.
#
# Azure Web App Site Containers' startup command isn't run through a shell
# and doesn't support quoting, so this logic can't be inlined there - it has
# to live in a script that's invoked by a single, space-free path.
: "${WORKER_COUNT:=4}"

i=1
while [ "$i" -le "$WORKER_COUNT" ]; do
    python manage.py db_worker --interval=10 --no-reload --worker-id="worker-$i" &
    i=$((i + 1))
done

wait
