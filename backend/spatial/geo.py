"""Spherical distances and a bounding box suitable for OpenAQ discovery."""

from math import asin, cos, degrees, radians, sin, sqrt

EARTH_KM = 6371.0088


def haversine(lat, lon, other_lat, other_lon):
    p, q = radians(lat), radians(other_lat)
    a = sin((q - p) / 2)**2 + cos(p)*cos(q)*sin(radians(other_lon - lon) / 2)**2
    return 2 * EARTH_KM * asin(sqrt(min(1, max(0, a))))


def bounding_boxes(lat, lon, radius):
    angular = radius / EARTH_KM
    delta = degrees(angular)
    south, north = max(-90, lat-delta), min(90, lat+delta)
    if south == -90 or north == 90:
        return [(-180, south, 180, north)]
    width = degrees(asin(min(1, sin(angular) / cos(radians(lat)))))
    west, east = lon-width, lon+width
    if west < -180:
        return [(west+360, south, 180, north), (-180, south, east, north)]
    if east > 180:
        return [(west, south, 180, north), (-180, south, east-360, north)]
    return [(west, south, east, north)]
