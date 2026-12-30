"""Bounded raster storage for the QuestLog navigation and browser tab icon."""
from base64 import b64decode, b64encode
from hashlib import sha256
from io import BytesIO
import time

from django.core.cache import cache
from django.templatetags.static import static
from django.urls import NoReverseMatch, reverse
from PIL import Image, ImageOps
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.db import get_db_session
from .models import WebSiteConfig

KEY = 'questlog_site_icon_png_v1'
CACHE_SECONDS = 30
MAX_UPLOAD = 4 * 1024 * 1024
MAX_SIDE = 2048
ICON_SIDE = 128
MAX_PNG = 45 * 1024  # Base64 must fit the existing MySQL TEXT column.
FORMATS = ('PNG', 'JPEG', 'WEBP')
PNG_SIGNATURE = bytes.fromhex('89504e470d0a1a0a')


def normalize_icon(data: bytes) -> bytes:
    if not data or len(data) > MAX_UPLOAD:
        raise ValueError('Choose a PNG, JPEG, or WebP image up to 4 MB.')
    try:
        with Image.open(BytesIO(data), formats=FORMATS) as source:
            if max(source.size) > MAX_SIDE or getattr(source, 'is_animated', False):
                raise ValueError('Choose a still image no larger than 2048 × 2048 pixels.')
            source.verify()
        with Image.open(BytesIO(data), formats=FORMATS) as source:
            fitted = ImageOps.contain(ImageOps.exif_transpose(source).convert('RGBA'),
                                      (ICON_SIDE, ICON_SIDE), Image.Resampling.LANCZOS)
            clean = Image.new('RGBA', (ICON_SIDE, ICON_SIDE))
            clean.paste(fitted, ((ICON_SIDE - fitted.width) // 2, (ICON_SIDE - fitted.height) // 2))
            output = BytesIO()
            clean.save(output, format='PNG', optimize=True)
            if output.tell() > MAX_PNG:
                output = BytesIO()
                clean.quantize(colors=256, method=Image.Quantize.FASTOCTREE).save(output, format='PNG')
            return output.getvalue()
    except (OSError, SyntaxError, Image.DecompressionBombError) as exc:
        raise ValueError('The file could not be read as a PNG, JPEG, or WebP image.') from exc


def active_icon() -> bytes:
    cached = cache.get(KEY)
    if cached is not None:
        return cached
    try:
        with get_db_session() as db:
            stored = db.scalar(select(WebSiteConfig.value).where(WebSiteConfig.key == KEY))
        if stored and len(stored) <= 4 * ((MAX_PNG + 2) // 3):
            png = b64decode(stored, validate=True)
            if png.startswith(PNG_SIGNATURE) and len(png) <= MAX_PNG:
                cache.set(KEY, png, CACHE_SECONDS)
                return png
    except (SQLAlchemyError, ValueError):
        pass
    cache.set(KEY, b'', CACHE_SECONDS)
    return b''


def icon_url() -> str:
    png = active_icon()
    if png:
        try:
            return reverse('questlog_web_site_icon', args=[sha256(png).hexdigest()])
        except NoReverseMatch:
            # Older workers can load the shared template before the icon route.
            pass
    return static('img/siteassets/ql-logo.png') + '?v=2'


def save_icon(png: bytes | None) -> None:
    from sqlalchemy.dialects.mysql import insert as mysql_insert
    from sqlalchemy.dialects.sqlite import insert as sqlite_insert

    if png is not None and (not png.startswith(PNG_SIGNATURE) or len(png) > MAX_PNG):
        raise ValueError('Invalid icon size or format.')
    values = {
        'key': KEY, 'value': b64encode(png).decode('ascii') if png else None, 'updated_at': int(time.time()),
    }
    with get_db_session() as db:
        table = WebSiteConfig.__table__
        if db.get_bind().dialect.name == 'sqlite':
            statement = sqlite_insert(table).values(**values).on_conflict_do_update(
                index_elements=[table.c.key], set_={'value': values['value'], 'updated_at': values['updated_at']})
        else:
            statement = mysql_insert(table).values(**values).on_duplicate_key_update(
                value=values['value'], updated_at=values['updated_at'])
        db.execute(statement)
    cache.delete(KEY)
