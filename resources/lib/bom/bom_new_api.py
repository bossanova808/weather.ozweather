# -*- coding: utf-8 -*-
"""
The BOM's new API (api.bom.gov.au/apikey/v1), as used by the BOM website since the classic api.weather.bom.gov.au
API was blocked in December 2026.  It's undocumented - see https://github.com/bremor/bureau_of_meteorology
'api doc/NewAPI.md' for the best description of it.

Locations are 'places' (e.g. o2141205888 = Ascot Vale, or bvic_pt140 = Kyneton), each with a forecast grid cell,
a precis forecast area (e.g. VIC_PT042), and a nearest observations station (e.g. 86038 = Essendon Airport).
"""

import datetime
from decimal import Decimal, ROUND_DOWN

import pytz
import requests

from bossanova808.constants import USER_AGENT
from bossanova808.logger import Logger

# noinspection PyPackages
from ..weather_common import (build_weather_data, bom_icon_code_to_descriptor, parse_utc, mps_to_kmh, degrees_to_compass,
                              first_not_none, round_or_none)

BOM_NEW_API_URL = 'https://api.bom.gov.au/apikey/v1'

# The API only answers requests that look like they come from the BOM website
BOM_NEW_API_HEADERS = {
    'User-Agent': USER_AGENT,
    'Accept': 'application/json',
    'Origin': 'https://www.bom.gov.au',
    'Referer': 'https://www.bom.gov.au/',
}

# For place details - only stations that actually measure temperature
PLACE_DETAILS_PARAMS = {
    'filter': 'nearby_type:bom_stn,elevation:300,capability:SENSOR_TEMPERATURE_DB,match_coastal_status:true',
    'radius': 100000,
    'nearby_limit': 10,
}


def _get(path, params=None, timeout=15):
    url = f'{BOM_NEW_API_URL}/{path}'
    r = requests.get(url, params=params, headers=BOM_NEW_API_HEADERS, timeout=timeout)
    if r.status_code != 200:
        raise RuntimeError(f'BOM new API returned HTTP {r.status_code} for {r.url}')
    return r.json()


def _optional(description, path, params=None):
    """
    Get an optional extra - log, and return None, on any failure
    """
    try:
        return _get(path, params)
    except Exception as inst:
        Logger.warning(f'Could not get {description} from the BOM new API: {inst}')
        return None


def search_places(text):
    """
    Return the BOM places matching the given text, as a list of dicts with id, name, state, postcode (if given),
    and coordinate {latitude, longitude}
    """
    json = _get('locations/places/autocomplete', {'name': text, 'limit': 20, 'website-sort': 'true'})
    candidates = [c for c in json.get('candidates', []) if c.get('id') and c.get('type', 'place') == 'place']
    Logger.debug(candidates)
    return candidates


def place_at(latitude, longitude):
    """
    Return the BOM place ID at the given coordinates (as the BOM website's 'use my location' does)
    """
    json = _get('locations/places/search', {
        'coordinate': f'"{longitude:.3f},{latitude:.3f}"',
        'filter': 'type:place,nearby_type:bom_stn',
        'radius': 100000,
        'website-sort': 'true',
    })
    place = json.get('place') or {}
    if not place.get('id'):
        raise RuntimeError(f'No BOM place found at {latitude},{longitude}')
    Logger.info(f"BOM place at {latitude},{longitude} is {place.get('name')}, {place.get('state')} ({place['id']})")
    return place['id']


def place_details(place_id):
    json = _get(f'locations/places/details/place/{place_id}', PLACE_DETAILS_PARAMS)
    place = json.get('place') or {}
    hierarchy = place.get('location_hierarchy') or {}
    if not (place.get('gridcells') or {}).get('forecast') or not (hierarchy.get('nearest') or {}).get('id'):
        raise RuntimeError(f'Incomplete BOM place details for {place_id}: {json}')
    return place


def _text_aac_groups(hierarchy):
    """
    The area codes to get the extended forecast text & fire danger for - the BOM rejects (HTTP 422) some mixes of area
    types in one request, so this is a list of groups, one request each:
    the public (forecast) district & fire weather district together (as the BOM website does), then the
    metropolitan area named the same as the precis area (e.g. Melbourne), if there is one
    """
    groups = []
    districts = [(hierarchy.get(key) or {}).get('aac') for key in ('public_district', 'fire_district')]
    districts = [aac for aac in districts if aac]
    if districts:
        groups.append(districts)
    precis_description = (hierarchy.get('precis_fcst') or {}).get('description')
    for area in hierarchy.get('metropolitan') or []:
        if area.get('aac') and precis_description and area.get('description') == precis_description:
            groups.append([area['aac']])
            break
    return groups


def _texts_by_date(texts_json):
    return {item.get('date_utc'): item for item in ((texts_json or {}).get('fcst') or {}).get('daily', [])}


def _merge_texts_by_date(texts_jsons):
    """
    Merge several texts responses into one dict of date -> list of the items for that date
    """
    merged = {}
    for texts_json in texts_jsons:
        for date_utc, item in _texts_by_date(texts_json).items():
            merged.setdefault(date_utc, []).append(item)
    return merged


def _pick_extended_text(text_items):
    """
    The most local extended forecast text in the items (from the different areas) for a day
    """
    weathers = [(((item or {}).get('atm') or {}).get('surf_air') or {}).get('weather') or {} for item in text_items]
    for key in ('locality_text', 'metropolitan_text', 'public_district_text', 'district_text', 'region_text'):
        for weather in weathers:
            if weather.get(key):
                return weather[key]
    return None


def _pick_fire_danger(text_items):
    """
    The fire danger rating (e.g. 'Moderate') for a day, from the fire weather district's texts, which look like:
    {'rating': {'fire_district_code': 'Moderate', 'public_district_code': 'Moderate', 'fire_behaviour_index': 13},
     'metropolitan_text': None, 'public_district_text': None, 'locality_text': None, 'region_text': None}
    """
    for item in text_items:
        fire_danger = (((item or {}).get('terr') or {}).get('surf_land') or {}).get('fire_danger')
        if not isinstance(fire_danger, dict):
            continue
        rating = fire_danger.get('rating') if isinstance(fire_danger.get('rating'), dict) else {}
        for value in (rating.get('fire_district_code'), rating.get('public_district_code'), fire_danger.get('locality_text'),
                      fire_danger.get('metropolitan_text'), fire_danger.get('public_district_text'), fire_danger.get('region_text')):
            if isinstance(value, str) and value.strip():
                return value.strip()
    return None


def _warnings_text(warnings_json, location_name, now):
    """
    Format current major warnings, as bom_forecast.py does for the classic API
    """
    text = ""
    for warning in (warnings_json or {}).get('warnings', []):
        title = warning.get('title') or warning.get('short_title')
        if not title:
            continue
        # Marine warnings (e.g. 'Marine Wind Warning' for the whole Victorian coast) aren't useful for a land location
        if 'marine' in title.lower() or str(warning.get('type') or '').upper().startswith('WM'):
            Logger.debug(f'Skipping marine warning: {title}')
            continue
        if warning.get('sub_title'):
            title = f"{title} - {warning['sub_title']}"
        expiry = parse_utc(first_not_none(warning.get('expires_datetime_utc'), warning.get('expiry_time'), warning.get('expiry_time_utc')))
        if expiry and expiry < now:
            continue
        expiry_text = ""
        if expiry:
            local_expiry = expiry.astimezone(now.tzinfo)
            expiry_text = local_expiry.strftime('%I:%M%p').lstrip('0').lower()
            if local_expiry.date() != now.date():
                expiry_text = local_expiry.strftime('%d/%m ') + expiry_text
            expiry_text = f' (expires {expiry_text})'
        text += f'- {title}{expiry_text}\n'
    if text:
        text = f"[B]Major Warnings[/B], current for {location_name}:\n" + text
    return text


def bom_new_api_forecast(location):
    """
    Get the observations and forecast for the location from the BOM's new API.
    Caches the place's details (ID, precis area, station, timezone, state) in the location's settings.

    :param location: LocationSettings
    :return: dict of window properties, or None if the key data (observations & forecast) can't be retrieved
    """

    # The place - from the settings if known, else the place at the location's coordinates (and remember it)
    place_id = location.get('BOMPlaceID')
    if not place_id:
        coordinates = location.coordinates
        if not coordinates:
            Logger.error(f'No coordinates for location {location.display_name} - can not find its BOM place')
            return None
        place_id = place_at(*coordinates)
        location.set('BOMPlaceID', place_id)

    place = place_details(place_id)
    hierarchy = place.get('location_hierarchy') or {}
    grid = place['gridcells']['forecast']
    station = hierarchy['nearest']
    precis_aac = (hierarchy.get('precis_fcst') or {}).get('aac')
    timezone_name = place.get('timezone') or 'Australia/Sydney'
    state = place.get('state')
    state = state.get('abbrev') if isinstance(state, dict) else state
    coordinate = place.get('coordinate') or {}
    Logger.info(f"BOM place {place.get('name')} ({place_id}): forecast grid {grid['x']},{grid['y']}, "
                f"station {station.get('name')} ({station['id']}), precis area {precis_aac}")
    Logger.debug(f"BOM place location hierarchy: { {k: v for k, v in hierarchy.items() if k not in ('nearest', 'nearby')} }")

    # Remember the details the BOM FTP products need, in case this API goes down
    location.set('BOMPrecisAAC', precis_aac)
    location.set('BOMStationID', station['id'])
    location.set('BOMTimezone', timezone_name)
    location.set('BOMState', state)

    tz = pytz.timezone(timezone_name)
    now = datetime.datetime.now(tz)

    # The key data - observations and the daily forecast
    observations_json = _get(f"observations/latest/{station['id']}/atm/surf_air", {'include_qc_results': 'false'})
    daily_json = _get(f"forecasts/daily/{grid['x']}/{grid['y']}", {'timezone': timezone_name})

    # The optional extras
    precis_texts = _optional('precis forecast texts', 'forecasts/texts', {'aac': precis_aac, 'timezone': timezone_name}) if precis_aac else None
    other_texts = [_optional(f'extended forecast texts for {aacs}', 'forecasts/texts', [('aac', aac) for aac in aacs] + [('timezone', timezone_name)])
                   for aacs in _text_aac_groups(hierarchy)]
    astro_json = None
    if coordinate.get('longitude') is not None and coordinate.get('latitude') is not None:
        astro_json = _optional('sunrise/sunset times', f"forecasts/astro/{coordinate['longitude']}/{coordinate['latitude']}")
        lon = Decimal(str(coordinate['longitude'])).quantize(Decimal('0.01'), rounding=ROUND_DOWN)
        lat = Decimal(str(coordinate['latitude'])).quantize(Decimal('0.01'), rounding=ROUND_DOWN)
        warnings_json = _optional('warnings', 'warnings/list', {'area_type': 'coordinate', 'area_code': f'{lon},{lat}'})
        Logger.debug(f"Warnings: {warnings_json}")
    else:
        warnings_json = None

    # OBSERVATIONS
    obs = observations_json.get('obs') or {}
    obs_temp = obs.get('temp') or {}
    obs_wind = obs.get('wind') or {}
    temp = obs_temp.get('dry_bulb_1min_cel')
    if temp is None:
        Logger.error(f'No temperature in the observations from station {station["id"]}: {observations_json}')
        return None
    identity = (observations_json.get('stn') or {}).get('identity') or {}
    observations = {
        'temp': round(temp, 1),
        'feels_like': round_or_none(obs_temp.get('apparent_1min_cel'), 1),
        'humidity': obs_temp.get('rel_hum_percent'),
        'wind_kmh': mps_to_kmh(first_not_none(obs_wind.get('speed_10m_mps'), obs_wind.get('speed_10m_avg_mps'))),
        'wind_dir': obs_wind.get('dirn_10m_ord') or degrees_to_compass(obs_wind.get('dirn_10m_deg_t')),
        'gust_kmh': mps_to_kmh(first_not_none(obs_wind.get('gust_speed_10m_max_mps'), obs_wind.get('gust_speed_10m_mps'))),
        'rain_since_9am': (obs.get('precip') or {}).get('since_0900lct_total_mm'),
        'station': identity.get('bom_stn_name') or station.get('name'),
        'time': parse_utc(obs.get('datetime_utc')),
    }

    # FORECAST - the daily data includes past days, so start from today (the last day starting before now)
    daily = ((daily_json.get('fcst') or {}).get('daily')) or []
    today_index = 0
    for i, day in enumerate(daily):
        date = parse_utc(day.get('date_utc'))
        if date and date <= now:
            today_index = i
    daily = daily[today_index:]
    if not daily:
        Logger.error(f'No daily forecast from the BOM new API: {daily_json}')
        return None

    precis_by_date = _texts_by_date(precis_texts)
    Logger.debug(f'Extended forecast texts: {other_texts}')
    others_by_date = _merge_texts_by_date(other_texts)
    astro_by_date = {item.get('date_utc'): item.get('astro') or {} for item in ((astro_json or {}).get('fcst') or {}).get('daily', [])}

    days = []
    for day in daily:
        date_utc = day.get('date_utc')
        surf_air = (day.get('atm') or {}).get('surf_air') or {}
        precip = surf_air.get('precip') or {}
        radiation = surf_air.get('radiation') or {}
        precis_item = precis_by_date.get(date_utc) or {}
        other_items = others_by_date.get(date_utc) or []
        astro = astro_by_date.get(date_utc) or day.get('astro') or {}
        rain_high = first_not_none(precip.get('exceeding_25percentchance_total_mm'), precip.get('exceeding_50percentchance_total_mm'))
        rain_low = first_not_none(precip.get('exceeding_75percentchance_total_mm'), 0)
        days.append({
            'date': parse_utc(date_utc).astimezone(tz),
            'short_text': ((((precis_item.get('atm') or {}).get('surf_air') or {}).get('weather') or {}).get('precis_text')),
            'extended_text': _pick_extended_text(other_items),
            'descriptor': bom_icon_code_to_descriptor((surf_air.get('weather') or {}).get('icon_code')),
            'temp_max': round_or_none(surf_air.get('temp_max_cel')),
            'temp_min': round_or_none(surf_air.get('temp_min_cel')),
            'rain_chance': precip.get('any_probability_percent'),
            'rain_min': None if rain_high is None else int(rain_low // 1),
            'rain_max': round_or_none(rain_high),
            'uv_index': radiation.get('uv_clear_sky_max_code'),
            'uv_start': parse_utc(radiation.get('uv_period_start')),
            'uv_end': parse_utc(radiation.get('uv_period_end')),
            'sunrise': parse_utc(astro.get('sunrise_utc')),
            'sunset': parse_utc(astro.get('sunset_utc')),
            'fire_danger': _pick_fire_danger(other_items),
        })

    return build_weather_data(observations, days, tz, now,
                              warnings_text=_warnings_text(warnings_json, place.get('name') or location.name, now),
                              region=(hierarchy.get('precis_fcst') or {}).get('description') or "",
                              forecast_issued=parse_utc((daily_json.get('meta') or {}).get('issue_time_utc')))
