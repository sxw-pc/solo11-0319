import hashlib
import json
import re


class Refused(Exception):
    def __init__(self, code, **details):
        self.outcome = {'status': code, **details}
        super().__init__(code)


def require(condition, code, **details):
    if not condition:
        raise Refused(code, **details)


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(',', ':'), allow_nan=False)


def digest(value):
    return hashlib.sha256(value).hexdigest()


def identity(value):
    require(isinstance(value, str) and bool(re.fullmatch(r'[A-Za-z0-9_.:/-]{1,96}', value)),
            'invalid_identity')
    return value


def integer(value, low=0, high=2**53):
    require(type(value) is int and low <= value <= high, 'invalid_integer', low=low, high=high)
    return value


def choice(value, allowed):
    require(value in allowed, 'invalid_choice', allowed=list(allowed))
    return value


def octets(value, maximum=65536):
    require(isinstance(value, str) and 0 < len(value) <= maximum * 2
            and len(value) % 2 == 0 and bool(re.fullmatch(r'[0-9a-f]+', value)), 'invalid_hex')
    return bytes.fromhex(value)


def sha(value):
    require(isinstance(value, str) and bool(re.fullmatch(r'[0-9a-f]{64}', value)), 'invalid_digest')
    return value


def one(db, sql, args, code='unknown_record'):
    row = db.execute(sql, args).fetchone()
    require(row is not None, code)
    return row


def command_parts(command):
    if not isinstance(command, dict) or set(command) != {'id', 'action', 'data'}:
        raise ValueError('command requires id, action, and data')
    try:
        command_id = identity(command['id'])
        action = identity(command['action'])
    except Refused as error:
        raise ValueError('invalid command identity or action') from error
    data = command['data']
    if not isinstance(data, dict):
        raise ValueError('command data must be an object')
    canonical(command)
    return command_id, action, data

