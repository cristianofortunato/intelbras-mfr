"""Verified credential removal control snapshot; activation requires a verified idle state."""
import asyncio
import logging
import re
from copy import deepcopy
from homeassistant.exceptions import HomeAssistantError

_LOGGER = logging.getLogger(__name__)
FLAGS = ('pending', 'attempted', 'confirmed')
IDLE = dict(pending=False, attempted=False, confirmed=False, target=None)


def valid_snapshot(v):
    if type(v) is not dict or set(v) != {*FLAGS, 'target'} or any(type(v[k]) is not bool for k in FLAGS):
        return False
    if not v['attempted']:
        return v == IDLE
    if v['pending'] and v['confirmed']:
        return False
    t = v['target']
    if type(t) is not dict or set(t) != {'user_id','credential_id','generation','started_at','kind','record_id','name'}:
        return False
    return (all(type(t[k]) is int and lo <= t[k] <= hi for k, lo, hi in (
        ('user_id',1,65535),('credential_id',1,65535),('generation',0,65535),('started_at',1,4102444800)))
        and t['kind'] in ('bio','pin') and isinstance(t['record_id'],str) and re.fullmatch('[0-9a-f]{32}',t['record_id']) is not None
        and isinstance(t['name'],str) and 0 < len(t['name']) <= 80 and t['name'] not in ('unknown','unavailable'))


class RemovalStorage:
    def __init__(self, store, validator=valid_snapshot):
        self.store = store
        self.validator = validator
        self.values = None
        self.fault = False
        self.lock = asyncio.Lock()
        self.listeners = set()

    def notify(self):
        for listener in tuple(self.listeners):
            try: listener()
            except Exception: _LOGGER.exception('MFR: RX37 listener failed')

    async def load(self):
        try:
            data = await self.store.async_load()
            if data is not None and not self.validator(data):
                raise ValueError('Invalid RX37 storage')
            self.values = deepcopy(data)
        except Exception:
            self.fault = True
            _LOGGER.exception('MFR: RX37 storage unavailable')
        self.notify()

    async def replace(self, expected, values):
        async with self.lock:
            if self.fault or self.values != expected or not self.validator(values):
                raise HomeAssistantError('Armazenamento RX37 indisponível ou alterado.')
            try:
                await self.store.async_save(deepcopy(values))
            except (Exception, asyncio.CancelledError):
                self.fault = True
                self.notify()
                raise
            self.values = deepcopy(values)
            self.notify()

    def flags(self):
        return {k: None if self.fault or self.values is None else ('on' if self.values[k] else 'off') for k in FLAGS}
