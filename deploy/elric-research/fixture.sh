export QUESTLOG_ENV_FILE="$TMPDIR/synthetic.env" QUESTLOG_ENVIRONMENT=test EXTRA_ALLOWED_HOSTS=testserver
printf 'QUESTLOG_ENVIRONMENT=test\nEXTRA_ALLOWED_HOSTS=testserver\n' > "$QUESTLOG_ENV_FILE"
py="$source_root/chwebsiteprj/bin/python"
export DJANGO_SECRET_KEY=$("$py" -c 'import secrets; print(secrets.token_hex(48))') DB_HOST=127.0.0.1 DB_PORT=1 DB_USER=synthetic DB_PASSWORD=$("$py" -c 'import secrets; print(secrets.token_hex(32))') DB_NAME=synthetic
export DJANGO_CACHE_LOCATION="$TMPDIR/cache"
export WARDEN_DB_PASSWORD="${DB_PASSWORD:?synthetic password missing}" DJANGO_DB_PASSWORD="${DB_PASSWORD:?synthetic password missing}" DJANGO_DB_HOST=127.0.0.1 WARDEN_DB_HOST=127.0.0.1 DJANGO_DB_PORT=1 WARDEN_DB_PORT=1 WARDEN_DB_NAME=fixture_test DJANGO_DB_NAME=fixture_test WARDEN_DB_USER=fixture
export BOT_INTERNAL_SECRET=$("$py" -c 'import secrets; print(secrets.token_hex(48))') ENCRYPTION_KEY=$("$py" -c 'from cryptography.fernet import Fernet;print(Fernet.generate_key().decode())')
export DJANGO_SETTINGS_MODULE=casualsite.settings

export AUDIT_LOG_SALT=$("$py" -c 'import secrets;print(secrets.token_hex(32))')
