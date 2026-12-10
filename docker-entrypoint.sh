#!/bin/sh
# The data folder is mounted from the server and may belong to root.
# Give it to the app's own user, then run the app as that user (not root).
set -e
mkdir -p /data
chown -R captions:captions /data
exec setpriv --reuid=captions --regid=captions --init-groups python -m app.main
