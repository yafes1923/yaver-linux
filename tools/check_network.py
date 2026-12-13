"""Explicit public-provider smoke test using the place named in the task."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from yaver_linux.network.services import locate, forecast, search

places = locate('Palandöken')
print('Geocoding matches:', len(places))
for place in places:
    print('Place:', place['name'])
    if 'Erzurum' in place['name']:
        result = forecast(place, 15)
        print('Forecast days returned:', result['days'])
        print('First day:', result['text'].splitlines()[2])
        break
else:
    print('No unambiguous Erzurum match: forecast was not requested.')
result = search('Linux')
print('Wikipedia results:', len(result['sources']))
