"""One bounded tick of the owner's Google Calendar reminder delivery."""
import os


def main():
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'casualsite.settings')
    import django

    django.setup()
    from sqlalchemy.exc import SQLAlchemyError
    from .calendar_sync import sync_one
    from .protocol import Denied
    from .reminders import owner_setting

    owner = owner_setting()
    if owner is None:
        return 0
    try:
        sync_one(owner)
    except (SQLAlchemyError, Denied):
        print('Alfador Calendar reminder check unavailable.')
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
