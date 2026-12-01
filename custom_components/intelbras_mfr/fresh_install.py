"""Seed only a demonstrably new Registry, before any MQTT subscription.
Existing installations never receive defaults for missing preference files.
"""
from datetime import timedelta
from pathlib import Path
from copy import deepcopy
from .const import DOMAIN
from .alert_preferences import VerifiedPreferenceStore
from . import alert_preferences as alerts, notification_audit as na
from . import policy_storage as ps, administrative_results as ar, enrollment_mode_storage as em
from . import access_audit_storage as aa, enrollment_observation_storage as eo
from . import removal_storage as rs, user_removal as ur, user_policy_edit as ce
from . import clock_sync as clock


def plan(today):
    end = (today + timedelta(days=1)).isoformat()
    draft = {**{f'{kind}_start_date': today.isoformat() for kind in ('cd','ce')},
             **{f'{kind}_end_date': end for kind in ('cd','ce')},
             'ce_start_time':'00:00:00','ce_end_time':'23:59:00',
             **{f'ce_{day}':True for day in ps.DAYS}}
    def native(module):
        return {'native':True,'values':{**dict.fromkeys(module.COUNTERS,0),**dict.fromkeys(module.TEXT,'')}}
    return {
        'alert_preferences':(alerts.DEFAULTS,alerts.valid_snapshot),
        'notification_audit':(na.DEFAULTS,na.valid_audit),
        'policy_drafts':(draft,ps.valid_policy_storage),
        'administrative_results':(dict.fromkeys(ar.RESULT_KEYS,''),ar.valid_result_storage),
        'enrollment_mode':({'mode':'Digital'},em.valid_mode_storage),
        'access_audit':(native(aa),aa.valid_access_audit_file),
        'enrollment_observation':(native(eo),eo.valid_enrollment_observation_file),
        'credential_removal':(rs.IDLE,rs.valid_snapshot),
        'user_removal':(rs.IDLE,ur.valid_snapshot),
        'user_policy_edit':(rs.IDLE,ce.valid_snapshot),
        'clock_preferences':({'time_zone_override':''},clock.valid_snapshot),
    }


def fresh_disk(config_dir):
    """False for ANY previous integration artifact, even partial/corrupt files."""
    root = Path(config_dir)
    return not any((root/'.storage').glob(DOMAIN+'*'))


def legacy_ids(ids):
    return sorted(e for e in ids if e.partition('.')[0] in {
        'input_boolean','input_number','input_select','input_text','input_datetime','script','timer','automation'
    } and e.partition('.')[2].startswith('mfr_'))


async def seed(hass, store_factory, today):
    """Caller proves new install; all files must be absent before first write."""
    stores = []
    for suffix,(data, validator) in plan(today).items():
        key = f'{DOMAIN}_{suffix}'
        if not validator(data):
            raise ValueError(f'Invalid default: {suffix}')
        store = VerifiedPreferenceStore(hass,store_factory(hass,1,key,private=True,atomic_writes=True),key,validator)
        if await store.async_load() is not None:
            raise ValueError(f'Existing storage: {suffix}')
        stores.append((store,deepcopy(data)))
    for store,data in stores:
        await store.async_save(data)
    return len(stores)
