# -*- coding: utf-8 -*-
"""
Shared helpers for the weather data sources (the BOM's new API, the BOM's FTP products, and Open-Meteo).

Each source converts its data to the simple 'normalised' observations and forecast day dicts below,
then build_weather_data() turns those into the same Kodi weather window labels the BOM's classic API has
always set (see bom_forecast.py), so skins see the same labels whichever source is in use.

Normalised observations (all values may be None, except temp):
    {'temp', 'feels_like', 'humidity', 'wind_kmh', 'wind_dir', 'gust_kmh', 'rain_since_9am',
     'dew_point', 'pressure', 'station', 'time' (aware datetime)}

Normalised forecast days (a list starting with today, all values may be None):
    {'date' (aware local datetime, midnight), 'short_text', 'extended_text', 'descriptor' (a Store.WEATHER_CODES key),
     'temp_max', 'temp_min', 'rain_chance', 'rain_min', 'rain_max', 'uv_index', 'uv_start', 'uv_end' (aware datetimes),
     'sunrise', 'sunset' (aware datetimes), 'fire_danger'}
"""

import datetime
import math

from bossanova808.logger import Logger
from resources.lib.store import Store
# noinspection PyPackages
from .bom.bom_forecast import set_key, set_keys

# The BOM's forecast icon codes (new API icon_code, and forecast_icon_code in the FTP XML products)
# See http://www.bom.gov.au/schema/v1.7/product.xsd - mapped to Store.WEATHER_CODES descriptors
# (3, partly cloudy, maps to mostly_sunny to match the icon the classic API has always given it)
BOM_ICON_CODE_TO_DESCRIPTOR = {
    1: 'sunny',
    2: 'clear',
    3: 'mostly_sunny',
    4: 'cloudy',
    6: 'hazy',
    8: 'light_rain',
    9: 'windy',
    10: 'fog',
    11: 'shower',
    12: 'rain',
    13: 'hazy',
    14: 'frost_then_sunny',
    15: 'snow',
    16: 'storm',
    17: 'light_shower',
    18: 'heavy_showers',
    19: 'storm',
}

COMPASS_POINTS = ('N', 'NNE', 'NE', 'ENE', 'E', 'ESE', 'SE', 'SSE', 'S', 'SSW', 'SW', 'WSW', 'W', 'WNW', 'NW', 'NNW')

GEOHASH_BASE32 = '0123456789bcdefghjkmnpqrstuvwxyz'


def bom_icon_code_to_descriptor(icon_code):
    try:
        return BOM_ICON_CODE_TO_DESCRIPTOR.get(int(icon_code))
    except (TypeError, ValueError):
        return None


def degrees_to_compass(degrees):
    if degrees is None:
        return None
    return COMPASS_POINTS[int((float(degrees) + 11.25) // 22.5) % 16]


def mps_to_kmh(speed):
    return None if speed is None else round(speed * 3.6)


def first_not_none(*values):
    for value in values:
        if value is not None:
            return value
    return None


def to_number(value):
    """
    Return a float from a number or a numeric string (e.g. '17.2', '5%'), or None
    """
    if value is None:
        return None
    try:
        return float(str(value).strip().rstrip('%'))
    except ValueError:
        return None


def round_or_none(value, digits=None):
    if value is None:
        return None
    return round(value, digits) if digits else int(round(value))


def local_time_str(dt, tz):
    """
    e.g. 6:01am
    """
    if not dt:
        return ""
    return dt.astimezone(tz).strftime('%I:%M%p').lstrip('0').lower()


def parse_utc(utc_str):
    """
    Parse '2026-12-09T23:20:00Z' (or with fractional seconds/offsets) to an aware datetime, or None
    """
    if not utc_str:
        return None
    try:
        text = str(utc_str).replace('Z', '+00:00')
        if '.' in text:
            # Strip fractional seconds - fromisoformat in older Pythons is fussy about them
            head, _, tail = text.partition('.')
            offset = tail[next((i for i, c in enumerate(tail) if c in '+-'), len(tail)):]
            text = head + offset
        dt = datetime.datetime.fromisoformat(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
        return dt
    except ValueError:
        Logger.warning(f"Could not parse time [{utc_str}]")
        return None


def distance_km(lat1, lon1, lat2, lon2):
    lat1, lon1, lat2, lon2 = map(math.radians, (lat1, lon1, lat2, lon2))
    a = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 6371 * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def geohash_decode(geohash):
    """
    Return (latitude, longitude) of the centre of a geohash, or None
    """
    if not geohash:
        return None
    lat_range, lon_range = [-90.0, 90.0], [-180.0, 180.0]
    is_lon = True
    for char in geohash.lower():
        if char not in GEOHASH_BASE32:
            return None
        bits = GEOHASH_BASE32.index(char)
        for shift in range(4, -1, -1):
            bit = (bits >> shift) & 1
            target = lon_range if is_lon else lat_range
            mid = (target[0] + target[1]) / 2
            if bit:
                target[0] = mid
            else:
                target[1] = mid
            is_lon = not is_lon
    return (lat_range[0] + lat_range[1]) / 2, (lon_range[0] + lon_range[1]) / 2


def geohash_encode(latitude, longitude, precision=7):
    """
    Return the geohash for a latitude & longitude (the BOM's classic API used 7 character geohashes)
    """
    lat_range, lon_range = [-90.0, 90.0], [-180.0, 180.0]
    geohash, bits, bit_count, is_lon = "", 0, 0, True
    while len(geohash) < precision:
        target, value = (lon_range, longitude) if is_lon else (lat_range, latitude)
        mid = (target[0] + target[1]) / 2
        bits <<= 1
        if value >= mid:
            bits |= 1
            target[0] = mid
        else:
            target[1] = mid
        is_lon = not is_lon
        bit_count += 1
        if bit_count == 5:
            geohash += GEOHASH_BASE32[bits]
            bits, bit_count = 0, 0
    return geohash


def sun_times(local_midnight, latitude, longitude):
    """
    Calculate sunrise & sunset (aware datetimes) for the given local date, using the NOAA approximations.
    (Accurate to within a minute or two - only used when the data source doesn't supply them)

    :param local_midnight: aware datetime of local midnight on the day in question
    """
    try:
        day_of_year = local_midnight.timetuple().tm_yday
        gamma = 2 * math.pi / 365 * (day_of_year - 1)
        equation_of_time = 229.18 * (0.000075 + 0.001868 * math.cos(gamma) - 0.032077 * math.sin(gamma)
                                     - 0.014615 * math.cos(2 * gamma) - 0.040849 * math.sin(2 * gamma))
        declination = (0.006918 - 0.399912 * math.cos(gamma) + 0.070257 * math.sin(gamma)
                       - 0.006758 * math.cos(2 * gamma) + 0.000907 * math.sin(2 * gamma)
                       - 0.002697 * math.cos(3 * gamma) + 0.00148 * math.sin(3 * gamma))
        lat = math.radians(latitude)
        cos_hour_angle = (math.cos(math.radians(90.833)) / (math.cos(lat) * math.cos(declination))
                          - math.tan(lat) * math.tan(declination))
        if not -1 <= cos_hour_angle <= 1:
            return None, None
        hour_angle = math.degrees(math.acos(cos_hour_angle))
        utc_midnight = datetime.datetime(local_midnight.year, local_midnight.month, local_midnight.day, tzinfo=datetime.timezone.utc)
        sunrise_minutes = 720 - 4 * (longitude + hour_angle) - equation_of_time
        sunset_minutes = 720 - 4 * (longitude - hour_angle) - equation_of_time
        return (utc_midnight + datetime.timedelta(minutes=sunrise_minutes),
                utc_midnight + datetime.timedelta(minutes=sunset_minutes))
    except Exception as inst:
        Logger.warning(f"Could not calculate sunrise/sunset: {inst}")
        return None, None


def uv_category(uv_index):
    if uv_index is None:
        return None
    if uv_index < 3:
        return 'Low'
    if uv_index < 6:
        return 'Moderate'
    if uv_index < 8:
        return 'High'
    if uv_index < 11:
        return 'Very High'
    return 'Extreme'


def now_and_later(days, now):
    """
    The classic BOM API's 'now' & 'later' labels for the current day, which the OzWeather skin files use:
    before sunrise, today's Min then Max; during the day, today's Max then the Overnight Min;
    after sunset (or once today's max is no longer given), the Overnight Min then Tomorrow's Max

    :return: (now_label, now_value, later_label, later_value)
    """
    today = days[0]
    tomorrow = days[1] if len(days) > 1 else {}
    sunrise, sunset = today.get('sunrise'), today.get('sunset')
    if sunrise and now < sunrise and today.get('temp_min') is not None:
        return 'Min', today.get('temp_min'), 'Max', today.get('temp_max')
    if (sunset and now > sunset) or today.get('temp_max') is None:
        return 'Overnight Min', tomorrow.get('temp_min'), "Tomorrow's Max", tomorrow.get('temp_max')
    return 'Max', today.get('temp_max'), 'Overnight Min', tomorrow.get('temp_min')


def _outlook_text(day):
    """
    The short outlook, falling back to the first sentence of the extended text, then the icon descriptor
    """
    if day.get('short_text'):
        return day['short_text']
    if day.get('extended_text'):
        text = day['extended_text'].split('. ')[0].strip()
        return text if text.endswith('.') else text + '.'
    if day.get('descriptor'):
        return day['descriptor'].replace('_', ' ').capitalize() + '.'
    return ""


def _icon_code(day, is_night):
    """
    Prefer the short text as the icon descriptor where it is one (as the classic code does), else the descriptor
    """
    descriptor = day.get('descriptor')
    if day.get('short_text'):
        from_short_text = day['short_text'].lower().replace(' ', '_').replace('.', '').strip()
        if from_short_text in Store.WEATHER_CODES:
            descriptor = from_short_text
    codes = Store.WEATHER_CODES_NIGHT if is_night else Store.WEATHER_CODES
    return codes.get(descriptor, 'na') if descriptor else 'na'


def _format_rain_amount(rain_min, rain_max):
    rain_min = rain_min or 0
    rain_max = rain_max if rain_max is not None else rain_min
    if not rain_min and not rain_max:
        return 'None'
    if rain_min == rain_max:
        return f'{rain_max:g}mm'
    return f'{rain_min:g}-{rain_max:g}mm'


def build_weather_data(observations, days, tz, now, warnings_text="", region="", forecast_type="",
                       observations_note="", forecast_issued=None):
    """
    Build the Kodi weather window labels from normalised observations and forecast days.

    :param observations: normalised observations (see module docstring)
    :param days: normalised forecast days, starting with today
    :param tz: the location's (pytz) timezone
    :param now: aware datetime, now
    :param warnings_text: any current major warnings, formatted for the extended outlook
    :param region: the forecast region name
    :param forecast_type: the forecast type name
    :param observations_note: replaces the default '(Current weather observations retrieved from X station)' note
    :param forecast_issued: aware datetime the forecast was issued, if known
    :return: dict of window property names to values
    """
    weather_data = {}

    # OBSERVATIONS
    temp = observations['temp']
    station = observations.get('station') or ""
    weather_data['ObservationsStation'] = station
    if observations.get('time'):
        weather_data['ObservationsUpdated'] = local_time_str(observations['time'], tz)
    if forecast_issued:
        weather_data['ForecastUpdated'] = local_time_str(forecast_issued, tz)
    weather_data['ForecastRegion'] = (region or "").title()
    weather_data['ForecastType'] = (forecast_type or "").title()

    # See bom_forecast.py - OzW_ versions of the labels avoid Kodi's numeric 'magic' on the standard labels
    weather_data['Current.Temperature'] = temp
    weather_data['Current.Ozw_Temperature'] = temp
    humidity = round_or_none(observations.get('humidity'))
    weather_data['Current.Humidity'] = humidity or 0
    weather_data['Current.Ozw_Humidity'] = "N/A" if humidity is None else humidity
    wind_kmh = observations.get('wind_kmh')
    if wind_kmh is not None:
        weather_data['Current.WindSpeed'] = wind_kmh
        weather_data['Current.OzW_WindSpeed'] = wind_kmh
        weather_data['Current.Wind'] = wind_kmh
    if observations.get('wind_dir'):
        weather_data['Current.WindDirection'] = observations['wind_dir']
    gust_kmh = observations.get('gust_kmh')
    weather_data['Current.WindGust'] = "N/A " if gust_kmh is None else f'{gust_kmh}'
    rain_since_9am = observations.get('rain_since_9am')
    weather_data['Current.Precipitation'] = weather_data['Current.RainSince9'] = 0 if rain_since_9am is None else rain_since_9am

    feels_like = observations.get('feels_like')
    if feels_like is None and humidity is not None and wind_kmh is not None:
        # Australian Apparent Temperature (as bom_forecast.py)
        water_vapour_pressure = (humidity / 100) * 6.105 * math.exp((17.27 * temp) / (237.7 + temp))
        feels_like = round(temp + (0.33 * water_vapour_pressure) - (0.70 * wind_kmh / 3.6) - 4.00, 1)
    if feels_like is None:
        feels_like = temp
    weather_data['Current.FeelsLike'] = feels_like
    weather_data['Current.OzW_FeelsLike'] = feels_like
    weather_data['Current.Ozw_FeelsLike'] = feels_like

    dew_point = observations.get('dew_point')
    pressure = observations.get('pressure')
    weather_data['Current.DewPoint'] = "N/A" if dew_point is None else dew_point
    weather_data['Current.Pressure'] = "N/A" if pressure is None else pressure
    weather_data['Current.FireDangerText'] = ""

    # Where the observations are from goes on the end of the extended text (after any warnings)
    observations_note = observations_note or f"(Current weather observations retrieved from {station} station)."
    warnings_text = f"{warnings_text}\n{observations_note}\n\n"
    weather_data['Current.WarningsText'] = warnings_text

    if not days:
        return weather_data

    # TODAY
    today = days[0]
    is_night = bool(today.get('sunrise') and today.get('sunset') and (now < today['sunrise'] or now > today['sunset']))
    weather_data['Current.Condition'] = _outlook_text(today)
    weather_data['Current.ConditionLong'] = today.get('extended_text') or ""
    weather_data['Current.Sunrise'] = weather_data['Today.Sunrise'] = local_time_str(today.get('sunrise'), tz)
    weather_data['Current.Sunset'] = weather_data['Today.Sunset'] = local_time_str(today.get('sunset'), tz)
    weather_data['Current.FireDanger'] = today.get('fire_danger') or 'None'
    now_label, now_value, later_label, later_value = now_and_later(days, now)
    weather_data['Current.NowLabel'] = now_label
    weather_data['Current.NowValue'] = "" if now_value is None else now_value
    weather_data['Current.LaterLabel'] = later_label
    weather_data['Current.LaterValue'] = "" if later_value is None else later_value

    # EACH FORECAST DAY
    for i, day in enumerate(days):
        date = day['date']
        set_key(weather_data, i, "ShortDay", date.strftime('%a'))
        set_key(weather_data, i, "Title", date.strftime('%A'))
        set_key(weather_data, i, "LongDay", date.strftime('%A'))
        set_key(weather_data, i, "ShortDate", date.strftime('%b ') + date.strftime('%d').lstrip('0'))

        outlook_text = _outlook_text(day)
        set_key(weather_data, i, "Outlook", outlook_text)
        set_key(weather_data, i, "Condition", outlook_text)

        icon_code = _icon_code(day, is_night and i == 0)
        if icon_code == 'na' and (day.get('descriptor') or day.get('short_text')):
            Logger.error(f"Could not find an icon code for descriptor [{day.get('descriptor')}] / short text [{day.get('short_text')}]")
        set_keys(weather_data, i, ["OutlookIcon", "ConditionIcon"], f'{icon_code}.png')
        set_keys(weather_data, i, ["FanartCode"], icon_code)

        # Today's max (or min) may not be given at some times of day - use the now/later values, as bom_forecast.py
        temp_max, temp_min = day.get('temp_max'), day.get('temp_min')
        if i == 0 and temp_max is None:
            temp_max = now_value if now_label == "Tomorrow's Max" else later_value if later_label == "Tomorrow's Max" else None
        if i == 0 and temp_min is None:
            temp_min = now_value if now_label == "Overnight Min" else later_value if later_label == "Overnight Min" else None
        set_keys(weather_data, i, ["HighTemp", "HighTemperature"], "" if temp_max is None else temp_max)
        set_keys(weather_data, i, ["LowTemp", "LowTemperature"], "" if temp_min is None else temp_min)

        rain_chance = day.get('rain_chance')
        if rain_chance is None:
            set_keys(weather_data, i, ["RainChance", "ChancePrecipitation"], "")
            set_keys(weather_data, i, ["RainChanceAmount", "RainAmount", "Precipitation"], "")
        else:
            set_keys(weather_data, i, ["RainChance", "ChancePrecipitation"], f'{round_or_none(rain_chance)}%')
            set_keys(weather_data, i, ["RainChanceAmount", "RainAmount", "Precipitation"], _format_rain_amount(day.get('rain_min'), day.get('rain_max')))

        uv_index = round_or_none(day.get('uv_index'))
        if uv_index is not None:
            set_key(weather_data, i, 'UVIndex', f'{uv_index} ({uv_category(uv_index)})')
            set_key(weather_data, i, 'UVCategory', uv_category(uv_index))
        else:
            set_key(weather_data, i, 'UVIndex', "")
            set_key(weather_data, i, 'UVCategory', "")

        extended_text = day.get('extended_text') or outlook_text
        if i == 0 and day.get('uv_start') and day.get('uv_end'):
            extended_text += f"\n\nSun protection is recommended from {local_time_str(day['uv_start'], tz)} to {local_time_str(day['uv_end'], tz)}."
        if i == 0 and warnings_text:
            extended_text = f'{extended_text}\n\n{warnings_text}'
        set_key(weather_data, i, "OutlookLong", extended_text)
        set_key(weather_data, i, "ConditionLong", extended_text)

    return weather_data
