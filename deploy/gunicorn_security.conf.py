"""Gunicorn logging additions for QuestLog production.

Load this file with ``--config deploy/gunicorn_security.conf.py`` or copy the
setting into the existing Gunicorn config.  ``%(U)s`` logs only the URL path;
``%(r)s`` and ``%(q)s`` are intentionally absent because they contain the
query string (OAuth codes and other transient credentials can appear there).
"""

access_log_format = (
    '%({cf-connecting-ip}i)s %(l)s %(u)s %(t)s '
    '"%(m)s %(U)s %(H)s" %(s)s %(b)s "%(f)s" "%(a)s"'
)
