"""Create staging-only Warden bootstrap and receipt-signing secrets."""

import hashlib
import os
import secrets
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Create protected Warden secrets without changing service configuration."

    def add_arguments(self, parser):
        parser.add_argument("--signing-key-file", required=True)
        parser.add_argument("--bootstrap-code-file", required=True)
        parser.add_argument("--confirm", required=True)

    def handle(self, *args, **options):
        if options["confirm"] != "PRIVATE-STAGING":
            raise CommandError("confirmation must exactly equal PRIVATE-STAGING")
        signing_path = Path(options["signing_key_file"]).resolve()
        bootstrap_path = Path(options["bootstrap_code_file"]).resolve()
        if signing_path == bootstrap_path:
            raise CommandError("secret output paths must be different")
        signing_key = Ed25519PrivateKey.generate().private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        bootstrap_code = secrets.token_urlsafe(32)
        created = []
        try:
            self._exclusive_write(signing_path, signing_key)
            created.append(signing_path)
            self._exclusive_write(bootstrap_path, bootstrap_code.encode("ascii") + b"\n")
            created.append(bootstrap_path)
        except Exception:
            for path in created:
                try:
                    path.unlink()
                except OSError:
                    pass
            raise
        bootstrap_hash = hashlib.sha256(bootstrap_code.encode("ascii")).hexdigest()
        self.stdout.write(self.style.SUCCESS("Protected staging secrets created."))
        self.stdout.write(f"WARDEN_RECEIPT_SIGNING_KEY_FILE={signing_path}")
        self.stdout.write(f"WARDEN_WEBAUTHN_BOOTSTRAP_CODE_HASH={bootstrap_hash}")
        self.stdout.write(
            "The bootstrap code itself was written only to the protected code file."
        )

    @staticmethod
    def _exclusive_write(path: Path, payload: bytes) -> None:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(descriptor, "wb") as output:
                descriptor = -1
                output.write(payload)
                output.flush()
                os.fsync(output.fileno())
        finally:
            if descriptor >= 0:
                os.close(descriptor)
        os.chmod(path, 0o600)
