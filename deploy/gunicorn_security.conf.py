"""Gunicorn logging additions for QuestLog production.

Load this file with ``--config deploy/gunicorn_security.conf.py`` or copy the
setting into the existing Gunicorn config.  ``%(U)s`` logs only the URL path;
``%(r)s`` and ``%(q)s`` are intentionally absent because they contain the
query string (OAuth codes and other transient credentials can appear there).
"""

access_log_format = (
    '%(h)s %(t)s "%(m)s %(U)s %(H)s" %(s)s %(b)s'
)

# Format errors (including parser failures and tracebacks) before file/syslog/
# stderr persistence. Django has its own equivalent handler-boundary formatter.
logger_class = 'app.gunicorn_logging.RedactingLogger'
