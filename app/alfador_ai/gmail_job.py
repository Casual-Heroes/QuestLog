"""One bounded tick of the owner-opted-in Gmail reminder delivery."""
import os


def main():
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'casualsite.settings')
    import django

    django.setup()
    from sqlalchemy.exc import SQLAlchemyError
    from .gmail_delivery import send_due
    from .calendar_sync import sync_one
    from .protocol import Denied
    from .reminders import owner_setting

    owner = owner_setting()
    if owner is None:
        return 0
    failed = False
    for provider, tick in (('Gmail', send_due), ('Calendar', sync_one)):
        try:
            tick(owner)
        except (SQLAlchemyError, Denied):
            print(f'Alfador {provider} reminder check unavailable.')
            failed = True
    return int(failed)


if __name__ == '__main__':
    raise SystemExit(main())
