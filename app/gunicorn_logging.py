"""Gunicorn handler-boundary redaction, including parser and exception errors."""
from gunicorn.glogging import Logger
import logging
from app.security_logging import protect_handler


class RedactingLogger(Logger):
    def setup(self,cfg):
        super().setup(cfg)
        # Run after optional logconfig/syslog setup; protect every selected sink.
        for logger in (self.error_log,self.access_log):
            for handler in logger.handlers:
                protect_handler(handler)
        # Third-party warnings before Django config must not use a raw fallback.
        if logging.lastResort:
            protect_handler(logging.lastResort)
