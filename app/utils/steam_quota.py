"""Shared Steam Web API admission. Schema installation is operator-only."""
import json

from requests.exceptions import RequestException
from sqlalchemy import Column, Integer, MetaData, Table, Text, func, select, update
from sqlalchemy.exc import SQLAlchemyError

from app.alfador_tracker.database import engine

LIMIT = 99_000
LEDGER = Table(
    "web_steam_api_quota", MetaData(),
    Column("slot", Integer, primary_key=True, autoincrement=False),
    Column("buckets", Text, nullable=False),
    mysql_engine="InnoDB", mysql_charset="utf8mb4",
)


class SteamUnavailable(RequestException):
    """Map admission failures to the existing transport failure path."""


def charge(raw: str, hour: int) -> str:
    """Validate all stored buckets before expiring any, including on clock rollback."""
    if type(raw) is not str or len(raw) > 2048 or type(hour) is not int or hour < 0:
        raise ValueError
    pairs = json.loads(raw)
    if type(pairs) is not list or not 1 <= len(pairs) <= 25:
        raise ValueError
    active = []
    previous = -1
    for pair in pairs:
        if type(pair) is not list or len(pair) != 2:
            raise ValueError
        stamp, count = pair
        if (type(stamp) is not int or type(count) is not int
                or not previous < stamp <= hour or not 1 <= count <= LIMIT):
            raise ValueError
        previous = stamp
        if stamp >= hour - 24:
            active.append(pair)
    if sum(pair[1] for pair in pairs) > LIMIT or pairs[-1][0] - pairs[0][0] > 24:
        raise ValueError
    if sum(pair[1] for pair in active) >= LIMIT:
        raise ValueError
    if active and active[-1][0] == hour:
        active[-1][1] += 1
    else:
        active.append([hour, 1])
    return json.dumps(active, separators=(",", ":"))


def reserve() -> None:
    """Commit before sending. Never refund timeouts or initialize missing state."""
    try:
        with engine().begin() as db:
            raw = db.execute(select(LEDGER.c.buckets).where(
                LEDGER.c.slot == 1).with_for_update()).scalar_one()
            # Get database time after any lock wait, independent of worker timezone.
            epoch = db.scalar(select(func.unix_timestamp()))
            if type(epoch) is not int:
                raise ValueError
            value = charge(raw, epoch // 3600)
            changed = db.execute(update(LEDGER).where(LEDGER.c.slot == 1).values(buckets=value))
            if changed.rowcount != 1:
                raise ValueError
    except (SQLAlchemyError, ValueError, OSError, RecursionError):
        raise SteamUnavailable("Steam unavailable") from None
