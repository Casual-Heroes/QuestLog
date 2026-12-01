"""Integer parity with the supplied add-on EorzeaSchedule, not spawn prediction."""
from .index import require


def hhmm_minute(value):
    require(type(value) is int and 0 <= value <= 65535, 'invalid_hhmm')
    if value == 65535 or value//100 > 23 or value%100 > 59:
        return None
    return value//100*60+value%100


def minute_of_day(utc_milliseconds):
    require(type(utc_milliseconds) is int and 0 <= utc_milliseconds <= 4102444800000, 'invalid_utc_milliseconds')
    return (utc_milliseconds*60//175000)%1440


def next_start(utc_milliseconds, hhmm):
    minute_of_day(utc_milliseconds)
    minute = hhmm_minute(hhmm)
    if minute is None:
        return {'availability':'unknown', 'next_start_utc_milliseconds':None,
                'currently_spawned':None, 'personal_access':None}
    day = 4200000
    start = utc_milliseconds//day*day+(minute*175000+59)//60
    if start < utc_milliseconds:
        start += day
    return {'availability':'scheduled_start_only', 'next_start_utc_milliseconds':start,
            'currently_spawned':None, 'personal_access':None}
