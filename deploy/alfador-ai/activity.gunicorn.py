"""Isolated activity capacity. Does not change introspection worker deadlines."""
bind = 'unix:/run/questlog-ai-activity/activity.sock'
workers = 2
threads = 1
backlog = 32
timeout = 10
graceful_timeout = 10
umask = 0o007
limit_request_line = 2048
limit_request_fields = 32
limit_request_field_size = 20000
raw_env = ['QUESTLOG_AI_PRIVATE_MTLS_LISTENER=1']
access_log_format = '%(h)s %(t)s "%(m)s %(U)s %(H)s" %(s)s %(b)s'
logger_class = 'app.gunicorn_logging.RedactingLogger'


def on_starting(server):
    if server.cfg.bind != ['unix:/run/questlog-ai-activity/activity.sock']:
        raise RuntimeError('AI activity requires its dedicated private Unix listener')
