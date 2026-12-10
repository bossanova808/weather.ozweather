# -*- coding: utf-8 -*-
"""
The BOM's public FTP products - per state XML files with the latest observations from every station,
and the 7-day precis (town) forecasts.  See http://www.bom.gov.au/catalogue/anon-ftp.shtml

These need the location's precis forecast area code (e.g. VIC_PT042) and observations station - cached in the
settings from the new API where possible, otherwise found by name (precis area) and distance (station).
"""

import datetime
import re
import urllib.request
import xml.etree.ElementTree as ElementTree

import pytz

from bossanova808.logger import Logger

# noinspection PyPackages
from ..weather_common import build_weather_data, bom_icon_code_to_descriptor, distance_km, sun_times, to_number

BOM_FTP_URL = 'ftp://ftp.bom.gov.au/anon/gen/fwo/'

# State -> (precis forecasts product, observations product, default timezone)
# (The ACT's forecasts and observations are in the NSW products)
STATE_PRODUCTS = {
    'VIC': ('IDV10753', 'IDV60920', 'Australia/Melbourne'),
    'NSW': ('IDN11060', 'IDN60920', 'Australia/Sydney'),
    'ACT': ('IDN11060', 'IDN60920', 'Australia/Sydney'),
    'QLD': ('IDQ11295', 'IDQ60920', 'Australia/Brisbane'),
    'SA': ('IDS10044', 'IDS60920', 'Australia/Adelaide'),
    'WA': ('IDW14199', 'IDW60920', 'Australia/Perth'),
    'TAS': ('IDT16710', 'IDT60920', 'Australia/Hobart'),
    'NT': ('IDD10207', 'IDD60920', 'Australia/Darwin'),
}


def _get_xml(product):
    url = f'{BOM_FTP_URL}{product}.xml'
    Logger.debug(f'Getting {url}')
    with urllib.request.urlopen(url, timeout=30) as response:
        return ElementTree.fromstring(response.read())


def _station_elements(station):
    """
    The latest observations for a station, as a dict of element type -> element
    """
    level = station.find('period/level')
    return {} if level is None else {element.get('type'): element for element in level.findall('element')}


def _find_station(observations_xml, station_id, coordinates):
    """
    The cached station, if it's in the observations, otherwise the nearest station with a temperature
    """
    stations = [s for s in observations_xml.iter('station') if 'air_temperature' in _station_elements(s)]
    if station_id:
        for station in stations:
            if to_number(station.get('bom-id')) == to_number(station_id):
                return station
        Logger.warning(f'Station {station_id} not in the BOM FTP observations - using the nearest station')
    if not coordinates or not stations:
        return None
    return min(stations, key=lambda s: distance_km(coordinates[0], coordinates[1], float(s.get('lat')), float(s.get('lon'))))


def _find_precis_area(forecasts_xml, aac, name, station):
    """
    The cached precis area, else the area named the same as the location, else an area in the station's district
    """
    areas = [a for a in forecasts_xml.iter('area') if a.get('type') == 'location']
    if aac:
        for area in areas:
            if area.get('aac') == aac:
                return area
        Logger.warning(f'Precis area {aac} not in the BOM FTP forecasts')
    for area in areas:
        if name and (area.get('description') or '').lower() == name.lower():
            return area
    if station is not None:
        in_district = [a for a in areas if a.get('parent-aac') == station.get('forecast-district-id')]
        station_name = (station.get('description') or '').lower()
        for area in in_district:
            if (area.get('description') or '').lower() in station_name:
                return area
        if in_district:
            return in_district[0]
    return None


def bom_ftp_forecast(location):
    """
    Get the observations and forecast for the location from the BOM's FTP products.

    :param location: LocationSettings
    :return: dict of window properties, or None if the key data (observations & forecast) can't be retrieved
    """
    state = location.state
    if state not in STATE_PRODUCTS:
        Logger.error(f'Unknown state [{state}] for location {location.display_name} - can not use the BOM FTP products')
        return None
    forecasts_product, observations_product, default_timezone = STATE_PRODUCTS[state]
    coordinates = location.coordinates

    observations_xml = _get_xml(observations_product)
    station = _find_station(observations_xml, location.get('BOMStationID'), coordinates)
    if station is None:
        Logger.error(f'No BOM FTP observations station found for {location.display_name}')
        return None

    forecasts_xml = _get_xml(forecasts_product)
    area = _find_precis_area(forecasts_xml, location.get('BOMPrecisAAC'), location.name, station)
    if area is None:
        Logger.error(f'No BOM FTP precis forecast area found for {location.display_name}')
        return None
    Logger.info(f"BOM FTP: station {station.get('description')} ({station.get('bom-id')}), "
                f"precis area {area.get('description')} ({area.get('aac')}) for {location.display_name}")

    tz = pytz.timezone(location.get('BOMTimezone') or station.get('tz') or default_timezone)
    now = datetime.datetime.now(tz)

    # OBSERVATIONS
    elements = _station_elements(station)

    def value(element_type):
        element = elements.get(element_type)
        return None if element is None else to_number(element.text)

    period = station.find('period')
    observation_time = None
    if period is not None and period.get('time-utc'):
        observation_time = datetime.datetime.fromisoformat(period.get('time-utc'))
    gust = value('gust_kmh')
    wind = value('wind_spd_kmh')
    observations = {
        'temp': value('air_temperature'),
        'feels_like': value('apparent_temp'),
        'humidity': value('rel-humidity'),
        'wind_kmh': None if wind is None else int(wind),
        'wind_dir': None if elements.get('wind_dir') is None else elements['wind_dir'].text,
        'gust_kmh': None if gust is None else int(gust),
        'rain_since_9am': value('rainfall'),
        'dew_point': value('dew_point'),
        'pressure': value('msl_pres') or value('pres'),
        'station': station.get('description') or (station.get('stn-name') or '').title(),
        'time': observation_time,
    }

    # FORECAST
    if coordinates:
        latitude, longitude = coordinates
    else:
        latitude, longitude = float(station.get('lat')), float(station.get('lon'))
    days = []
    for forecast_period in area.findall('forecast-period'):
        start = forecast_period.get('start-time-local')
        if not start:
            continue
        local_date = datetime.datetime.fromisoformat(start).date()
        if local_date < now.date():
            continue
        date = tz.localize(datetime.datetime(local_date.year, local_date.month, local_date.day))
        period_elements = {e.get('type'): e.text for e in forecast_period.findall('element')}
        period_texts = {t.get('type'): t.text for t in forecast_period.findall('text')}
        rain_range = [int(n) for n in re.findall(r'\d+', period_elements.get('precipitation_range') or '')]
        sunrise, sunset = sun_times(date, latitude, longitude)
        days.append({
            'date': date,
            'short_text': period_texts.get('precis'),
            'extended_text': None,
            'descriptor': bom_icon_code_to_descriptor(period_elements.get('forecast_icon_code')),
            'temp_max': None if to_number(period_elements.get('air_temperature_maximum')) is None else int(to_number(period_elements['air_temperature_maximum'])),
            'temp_min': None if to_number(period_elements.get('air_temperature_minimum')) is None else int(to_number(period_elements['air_temperature_minimum'])),
            'rain_chance': to_number(period_texts.get('probability_of_precipitation')),
            'rain_min': rain_range[0] if rain_range else 0,
            'rain_max': rain_range[-1] if rain_range else 0,
            'uv_index': None,
            'uv_start': None,
            'uv_end': None,
            'sunrise': sunrise,
            'sunset': sunset,
            'fire_danger': None,
        })

    if observations['temp'] is None or not days:
        Logger.error(f'Incomplete BOM FTP data for {location.display_name}')
        return None

    issue_time = None
    issue_time_element = forecasts_xml.find('amoc/issue-time-utc')
    if issue_time_element is not None and issue_time_element.text:
        issue_time = datetime.datetime.fromisoformat(issue_time_element.text.replace('Z', '+00:00'))

    return build_weather_data(observations, days, tz, now,
                              region=area.get('description') or "",
                              forecast_issued=issue_time)
