"""Resolve automatic order and saved manual choices without migrating a profile."""
from collections.abc import Mapping

PROVIDER_LABELS = {'exa': 'Exa', 'tavily': 'Tavily', 'serper': 'Google (Serper)', 'brave': 'Brave'}
RECOMMENDED = ('exa', 'serper', 'tavily', 'brave')


def valid_order(order):
    return isinstance(order, list) and len(order) == len(RECOMMENDED) and all(isinstance(p, str) for p in order) and set(order) == set(RECOMMENDED)


def ordered_providers(values):
    pinned = values.get('searchProviderOrder', [])
    if valid_order(pinned):
        return tuple(pinned)
    primary = values.get('searchProvider')
    return (primary, *[p for p in RECOMMENDED if p != primary]) if primary in PROVIDER_LABELS else RECOMMENDED


def effective_provider(values):
    return 'auto' if values.get('searchRoutingMode')=='auto' else values.get('searchProvider','auto')


def uses_order(values):
    if not isinstance(values, Mapping):
        return False
    provider = effective_provider(values)
    if provider == 'searxng':
        return False
    if valid_order(values.get('searchProviderOrder')) or values.get('searchDisabledProviders'):
        return True
    return provider == 'auto' and any(values.get(name + 'Configured') for name in RECOMMENDED)


def active_order(values):
    return RECOMMENDED if effective_provider(values)=='auto' else ordered_providers(values)


def available_order(values):
    disabled = values.get('searchDisabledProviders', ())
    return tuple(p for p in active_order(values) if p not in disabled and values.get(p + 'Configured'))
