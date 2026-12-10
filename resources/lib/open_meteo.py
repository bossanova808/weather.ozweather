# -*- coding: utf-8 -*-
"""
Open-Meteo (https://open-meteo.com/) - the last resort, when none of the BOM's sources are available.
(Open-Meteo's BOM model is no longer available, so this is Open-Meteo's own best model for the location.)
Weather data by Open-Meteo.com, licensed under CC BY 4.0.
"""

import datetime

import pytz
import requests

from bossanova808.logger import Logger

# noinspection PyPackages
from .weather_common import build_weather_data, degrees_to_compass, round_or_none

OPEN_METEO_URL = 'https://api.open-meteo.com/v1/forecast'

# WMO weather codes -> (outlook text, Store.WEATHER_CODES descriptor)
# See https://open-meteo.com/en/docs (WMO Weather interpretation codes)
WMO_CODES = {
    0: ('Sunny', 'sunny'),
    1: ('Mostly sunny', 'mostly_sunny'),
    2: ('Partly cloudy', 'mostly_sunny'),
    3: ('Cloudy', 'cloudy'),
    45: ('Fog', 'fog'),
    48: ('Fog', 'fog'),
    51: ('Light drizzle', 'drizzle'),
    53: ('Drizzle', 'drizzle'),
    55: ('Heavy drizzle', 'drizzle'),
    56: ('Freezing drizzle', 'drizzle'),
    57: ('Freezing drizzle', 'drizzle'),
    61: ('Light rain', 'light_rain'),
    63: ('Rain', 'rain'),
    65: ('Heavy rain', 'heavy_rain'),
    66: ('Freezing rain', 'rain'),
    67: ('Freezing rain', 'heavy_rain'),
    71: ('Light snow', 'snow'),
    73: ('Snow', 'snow'),
    75: ('Heavy snow', 'snow'),
    77: ('Snow grains', 'snow'),
    80: ('Light showers', 'light_shower'),
    81: ('Showers', 'showers'),
    82: ('Heavy showers', 'heavy_showers'),
    85: ('Snow showers', 'snow_showers'),
    86: ('Snow showers', 'snow_showers'),
    95: ('Thunderstorms', 'storm'),
    96: ('Thunderstorms with hail', 'storm'),
    99: ('Thunderstorms with hail', 'storm'),
}


def open_meteo_forecast(location):
    """
    Get the current weather and forecast for the location from Open-Meteo

    :param location: LocationSettings
    :return: dict of window properties, or None
    """
    coordinates = location.coordinates
    if not coordinates:
        Logger.error(f'No coordinates for location {location.display_name} - can not use Open-Meteo')
        return None
    latitude, longitude = coordinates

    r = requests.get(OPEN_METEO_URL, timeout=15, params={
        'latitude': f'{latitude:.4f}',
        'longitude': f'{longitude:.4f}',
        'current': 'temperature_2m,apparent_temperature,relative_humidity_2m,dew_point_2m,pressure_msl,'
                   'wind_speed_10m,wind_direction_10m,wind_gusts_10m',
        'hourly': 'precipitation',
        'daily': 'weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,precipitation_sum,'
                 'uv_index_max,sunrise,sunset',
        'timezone': 'auto',
        'timeformat': 'unixtime',
        'past_days': 1,
        'forecast_days': 7,
    })
    if r.status_code != 200:
        raise RuntimeError(f'Open-Meteo returned HTTP {r.status_code} for {r.url}')
    json = r.json()

    tz = pytz.timezone(json.get('timezone') or location.get('BOMTimezone') or 'Australia/Sydney')
    now = datetime.datetime.now(tz)

    def local(unixtime):
        return None if unixtime is None else datetime.datetime.fromtimestamp(unixtime, tz)

    current = json.get('current') or {}
    if current.get('temperature_2m') is None:
        Logger.error(f'No current temperature from Open-Meteo: {json}')
        return None

    # Rain since 9am - the hourly precipitation values are the totals for the preceding hour
    nine_am = now.replace(hour=9, minute=0, second=0, microsecond=0)
    if now < nine_am:
        nine_am -= datetime.timedelta(days=1)
    hourly = json.get('hourly') or {}
    rain_since_9am = sum(amount or 0 for time, amount in zip(hourly.get('time', []), hourly.get('precipitation', []))
                         if nine_am < local(time) <= now)

    observations = {
        'temp': round(current['temperature_2m'], 1),
        'feels_like': round_or_none(current.get('apparent_temperature'), 1),
        'humidity': current.get('relative_humidity_2m'),
        'wind_kmh': round_or_none(current.get('wind_speed_10m')),
        'wind_dir': degrees_to_compass(current.get('wind_direction_10m')),
        'gust_kmh': round_or_none(current.get('wind_gusts_10m')),
        'rain_since_9am': round(rain_since_9am, 1),
        'dew_point': round_or_none(current.get('dew_point_2m'), 1),
        'pressure': round_or_none(current.get('pressure_msl'), 1),
        'station': 'Open-Meteo',
        'time': local(current.get('time')),
    }

    daily = json.get('daily') or {}
    days = []
    for i, time in enumerate(daily.get('time', [])):
        date = local(time)
        if date.date() < now.date():
            continue

        def value(key):
            values = daily.get(key) or []
            return values[i] if i < len(values) else None

        text, descriptor = WMO_CODES.get(value('weather_code'), (None, None))
        rain = value('precipitation_sum')
        days.append({
            'date': date,
            'short_text': f'{text}.' if text else None,
            'extended_text': None,
            'descriptor': descriptor,
            'temp_max': round_or_none(value('temperature_2m_max')),
            'temp_min': round_or_none(value('temperature_2m_min')),
            'rain_chance': value('precipitation_probability_max'),
            'rain_min': None if rain is None else round(rain),
            'rain_max': None if rain is None else round(rain),
            'uv_index': value('uv_index_max'),
            'uv_start': None,
            'uv_end': None,
            'sunrise': local(value('sunrise')),
            'sunset': local(value('sunset')),
            'fire_danger': None,
        })

    return build_weather_data(observations, days, tz, now,
                              observations_note="(Current weather and forecast from Open-Meteo.com.)")
