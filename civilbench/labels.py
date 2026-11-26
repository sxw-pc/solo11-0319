from datetime import date, datetime, time
import re

from .input import Refused, require


def parse(value, fmt, pattern):
    require(isinstance(value, str) and bool(re.fullmatch(pattern, value)), 'invalid_time_label')
    try:
        parsed = datetime.strptime(value, fmt)
    except ValueError as error:
        raise Refused('invalid_time_label') from error
    require(2 <= parsed.year <= 9998 if '%Y' in fmt else True, 'time_out_of_bounds')
    return parsed


def day(value):
    return parse(value, '%Y-%m-%d', r'[0-9]{4}-[0-9]{2}-[0-9]{2}').date()


def clock(value):
    return parse(value, '%H:%M:%S', r'[0-9]{2}:[0-9]{2}:[0-9]{2}').time()


def local(value):
    return parse(value, '%Y-%m-%dT%H:%M:%S', r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}')


def stamp(value):
    require(isinstance(value, str) and value.endswith('Z'), 'invalid_utc_label')
    return local(value[:-1])


def z(moment):
    return moment.isoformat(timespec='seconds') + 'Z'


def midnight(value: date):
    return datetime.combine(value, time.min)

