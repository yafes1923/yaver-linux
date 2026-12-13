"""Manually checked public service, never a runtime-discovered arbitrary host pool."""
DEFAULT_SEARCH_ENDPOINT=''
# Real HTTP 200, application/json, non-empty results on 2026-11-02.
# Other probed public services denied JSON, challenged clients or failed.
# No unverified service is silently used as a fallback.
VERIFIED_PUBLIC_PROVIDERS=('https://search.lumy.live/search',)
VERIFIED_ON='2026-11-02'
