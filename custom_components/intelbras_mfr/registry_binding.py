"""Bind a durable Registry to a physical IEEE before starting MQTT runtime."""
from .router import normalize_ieee

KEY = 'bound_lock_ieee'


def binding_target(data, configured, cached=None):
    """Never infer a legacy populated Registry's identity from new discovery.

    The old verified radio position and native enrollment transactions provide
    independent legacy evidence. All available evidence must agree. Empty
    Registries may be bound by the explicitly confirmed configuration flow.
    """
    evidence = set()
    if KEY in data:
        evidence.add(normalize_ieee(data[KEY]))
    if cached is not None:
        evidence.add(normalize_ieee(cached['ieee_address']))
    for op in data['operations']:
        if 'enrollment_transaction' in op:
            evidence.add(normalize_ieee(op['enrollment_transaction']['ieee']))
    selected = normalize_ieee(configured) if configured else None
    if len(evidence) > 1 or (evidence and selected and selected not in evidence):
        raise ValueError('IEEE divergente do cadastro persistido. Nenhum comando autorizado.')
    if evidence:
        return next(iter(evidence))
    occupied = (data.get('generation', 0) != 0 or any(data.get(key) for key in
                ('users', 'credentials', 'temporary_pins', 'operations', 'history',
                 'user_snapshots', 'released_user_ids')))
    if occupied:
        raise ValueError('Cadastro anterior sem evidência independente do IEEE; verificação manual necessária.')
    if not selected:
        raise ValueError('Confirme o IEEE da fechadura na configuração da integração.')
    return selected
