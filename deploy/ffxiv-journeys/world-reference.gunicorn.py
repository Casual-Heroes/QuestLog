"""Bounded reference reads, isolated from reserved control capacity."""
bind='unix:/run/questlog-ffxiv-world/reference.sock'
workers=2
threads=1
backlog=16
timeout=12
graceful_timeout=10
umask=0o007
limit_request_line=2048
limit_request_fields=32
limit_request_field_size=20000
raw_env=['QUESTLOG_AI_PRIVATE_MTLS_LISTENER=1']
logger_class='app.gunicorn_logging.RedactingLogger'


def on_starting(server):
    if server.cfg.bind!=['unix:/run/questlog-ffxiv-world/reference.sock']:
        raise RuntimeError('World references require the dedicated private Unix listener')
