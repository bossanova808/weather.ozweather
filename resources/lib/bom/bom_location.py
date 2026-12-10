import requests
import sys
import xbmc
import xbmcgui

# Allow for unit testing this file (remember to install kodistubs!)
# This brings this addon's resources, and bossanova808 module stuff into scope
# (only when running this module *outside* of Kodi)
if not xbmc.getUserAgent():
    sys.path.insert(0, '../../..')
    sys.path.insert(0, '../../../../script.module.bossanova808/resources/lib')

from resources.lib.store import Store
from resources.lib.bom.bom_radar import closest_radar_to_lat_lon
from resources.lib.bom.bom_new_api import search_places
from resources.lib.location_settings import LocationSettings
from bossanova808.constants import ADDON, ADDON_NAME, TRANSLATE
from bossanova808.logger import Logger


def get_bom_places_for(text):
    """
    Return a list of locations matching the given text, from the BOM's new API
    Each is a dict with the display name, place ID, latitude & longitude (and no geohash)
    """
    places = []
    for place in search_places(text):
        coordinate = place.get('coordinate') or {}
        if coordinate.get('latitude') is None or coordinate.get('longitude') is None:
            continue
        state = place.get('state')
        state = state.get('abbrev') if isinstance(state, dict) else state
        postcode = place.get('postcode')
        if isinstance(postcode, dict):
            postcode = postcode.get('name')
        postcode = f" {postcode}" if postcode else ""
        places.append({
            'name': f'{place.get("name")}, {state}{postcode} ({place["id"]})',
            'place_id': place['id'],
            'geohash': "",
            'latitude': coordinate['latitude'],
            'longitude': coordinate['longitude'],
        })
    return places


def get_classic_bom_places_for(text):
    """
    As get_bom_places_for, but from the BOM's classic API (each with a geohash, and no place ID)
    """
    locations, location_geohashes = get_bom_locations_for(text)
    places = []
    for location, geohash in zip(locations, location_geohashes):
        location_info = requests.get(f'{Store.BOM_API_LOCATIONS_URL}/{geohash}', timeout=15).json()['data']
        places.append({
            'name': location,
            'place_id': "",
            'geohash': geohash,
            'latitude': location_info['latitude'],
            'longitude': location_info['longitude'],
        })
    return places


def get_bom_locations_for(text):
    """
    Return list of location names and geohashes the match the given text (classic API)
    """

    locations = []
    location_geohashes = []

    try:
        r = requests.get(Store.BOM_API_LOCATIONS_URL, params={'search': text}, timeout=15)
        for result in r.json()['data']:
            Logger.debug(result)
            locations.append(f'{result["name"]}, {result["state"]} {result["postcode"]} ({result["geohash"]})')
            location_geohashes.append(result["geohash"])
        Logger.debug(locations)
        Logger.debug(location_geohashes)

        return locations, location_geohashes

    except Exception as inst:
        Logger.error(f'Exception getting locations from {Store.BOM_API_LOCATIONS_URL} for search term {text}')
        Logger.error(str(inst))
        raise


def find_bom_location():
    """
    Find BOM locations when the user inputs a postcode or suburb
    Searches with the BOM's new API (or the classic API, if the new one fails), and saves the chosen result,
    e.g. 'Ascot Vale, VIC (o2141205888)' with its place ID (new API) or geohash (classic API), latitude & longitude
    """
    keyboard = xbmc.Keyboard('', TRANSLATE(32195), False)
    keyboard.doModal()

    if keyboard.isConfirmed() and keyboard.getText() != '':
        text = keyboard.getText()

        Logger.info("Doing locations search for " + text)
        try:
            places = get_bom_places_for(text)
        except Exception as inst:
            Logger.error(f'Error searching the BOM new API for locations matching {text}: {inst} - trying the classic API')
            places = get_classic_bom_places_for(text)

        # Now get them to choose an actual location from the returned matched
        dialog = xbmcgui.Dialog()

        # None  found?
        if not places:
            dialog.ok(ADDON_NAME, xbmc.getLocalizedString(284))
        # Show the list, let the user choose
        else:
            selected = dialog.select(xbmc.getLocalizedString(396), [place['name'] for place in places])
            if selected != -1:
                place = places[selected]
                Logger.info(f'Chosen location: {place}')

                # Save the location, its place ID or geohash, latitude and longitude, and forget any details cached for the previous location
                location = LocationSettings(sys.argv[1][-1])
                location.clear_cache()
                ADDON.setSetting(sys.argv[1] + 'BOM', place['name'])
                ADDON.setSetting(sys.argv[1] + 'BOMPlaceID', place['place_id'])
                ADDON.setSetting(sys.argv[1] + 'BOMGeoHash', place['geohash'])
                ADDON.setSetting(sys.argv[1] + 'Lat', str(place['latitude']))
                ADDON.setSetting(sys.argv[1] + 'Lon', str(place['longitude']))
                # Use the lat, long to find the closest radar
                radar = closest_radar_to_lat_lon((place['latitude'], place['longitude']))
                Logger.info(f'Closest radar found: {radar}')
                ADDON.setSetting('Radar' + sys.argv[1][-1] + 'Lat', str(radar[0]))
                ADDON.setSetting('Radar' + sys.argv[1][-1] + 'Lon', str(radar[1]))
                ADDON.setSetting(sys.argv[1] + 'ClosestRadar', f'{radar[2]} - {radar[3]}')


###########################################################
# MAIN (only for unit testing outside Kodi)

if __name__ == "__main__":

    places_to_test = ['3032', 'ascot vale', 'MYRTLE BANK', 'no_results']
    for place in places_to_test:
        Logger.info(f'Testing location term "{place}"')
        get_bom_places_for(place)
        Logger.info('')

"""
{
    "data": {
        "geohash": "r659gg5", 
        "has_wave": true, 
        "id": "Gosford-r659gg5", 
        "latitude": -33.42521667480469, 
        "longitude": 151.3414764404297, 
        "marine_area_id": "NSW_MW009", 
        "name": "Gosford", 
        "state": "NSW", 
        "tidal_point": "NSW_TP036", 
        "timezone": "Australia/Sydney"
    }, 
    "metadata": {
        "response_timestamp": "2021-04-28T04:50:20Z"
    }
}
"""
