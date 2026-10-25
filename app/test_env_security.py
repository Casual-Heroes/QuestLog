import tempfile
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from casualsite.env_security import (
    UnsafeSecretFile,
    _validate_owner,
    load_secret_env,
    repository_env_allowed,
    validate_secret_file,
)


class SecretFileSecurityTests(TestCase):
    def _file(self, directory, mode):
        path = Path(directory) / "secrets.env"
        path.write_text("KEY=value\n", encoding="utf-8")
        path.chmod(mode)
        return path

    def test_owner_only_file_is_allowed(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self._file(directory, 0o600)
            self.assertEqual(validate_secret_file(path), path)

    def test_repository_env_is_refused_for_production(self):
        self.assertFalse(repository_env_allowed("production"))
        self.assertFalse(repository_env_allowed(None))
        self.assertTrue(repository_env_allowed("development"))
        self.assertTrue(repository_env_allowed("staging"))

    def test_unexpected_secret_file_owner_is_rejected(self):
        with self.assertRaisesRegex(UnsafeSecretFile, "ownership is unsafe"):
            _validate_owner(
                Path("/secure/secrets.env"), 1002, 1002, {1001},
            )
        _validate_owner(Path("/secure/secrets.env"), 1001, 1001, {1001})
        _validate_owner(Path("/secure/secrets.env"), 0, 1001, {1001})

    def test_group_read_file_is_allowed(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self._file(directory, 0o640)
            self.assertEqual(validate_secret_file(path), path)

    def test_group_writable_file_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self._file(directory, 0o660)
            with self.assertRaisesRegex(UnsafeSecretFile, "permissions are unsafe"):
                validate_secret_file(path)

    def test_executable_secret_file_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self._file(directory, 0o750)
            with self.assertRaisesRegex(UnsafeSecretFile, "permissions are unsafe"):
                validate_secret_file(path)

    def test_world_readable_file_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self._file(directory, 0o644)
            with self.assertRaisesRegex(UnsafeSecretFile, "permissions are unsafe"):
                validate_secret_file(path)

    def test_symlink_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            target = self._file(directory, 0o600)
            link = Path(directory) / "linked.env"
            link.symlink_to(target)
            with self.assertRaisesRegex(UnsafeSecretFile, "must not be a symlink"):
                validate_secret_file(link)

    def test_directory_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(UnsafeSecretFile, "regular file"):
                validate_secret_file(directory)

    def test_writable_parent_directory_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            parent = Path(directory) / "shared"
            parent.mkdir(mode=0o770)
            parent.chmod(0o770)
            path = self._file(parent, 0o640)
            with self.assertRaisesRegex(UnsafeSecretFile, "parent permissions are unsafe"):
                validate_secret_file(path)

    def test_secure_loader_reads_validated_handle(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self._file(directory, 0o600)
            with patch("casualsite.env_security.load_dotenv") as loader:
                load_secret_env(path, override=True)
            self.assertTrue(loader.call_args.kwargs["override"])
            self.assertIn("stream", loader.call_args.kwargs)

    def test_wsgi_does_not_load_legacy_secret_file(self):
        source = Path("casualsite/wsgi.py").read_text(encoding="utf-8")
        self.assertNotIn("/srv/secrets/ch_env/.env", source)
        self.assertNotIn("load_dotenv", source)

    def test_runtime_modules_do_not_backfill_from_working_directory(self):
        for module_path in ("app/views.py", "app/discord_auth.py", "views.py"):
            source = Path(module_path).read_text(encoding="utf-8")
            self.assertNotIn("load_dotenv", source, module_path)
