"""CRS-aware window handling for footprints stored as WGS 84 longitude/latitude polygons.

Supported window CRSs: EPSG:4326, EPSG:3857 and WGS 84 UTM zones (EPSG:326zz north, EPSG:327zz south). A window is
an axis-aligned rectangle in the window's CRS. It is densified, transformed to longitude/latitude and compared with
each footprint polygon. Antimeridian wrapping and polar caps are not handled.
"""

from __future__ import annotations

import math
import re

Ring = list[tuple[float, float]]

_A = 6378137.0
_F = 1 / 298.257223563
_N = _F / (2 - _F)
_AA = _A / (1 + _N) * (1 + _N**2 / 4 + _N**4 / 64 + _N**6 / 256)
_K0 = 0.9996
_ALPHA = (
    _N / 2 - 2 * _N**2 / 3 + 5 * _N**3 / 16 + 41 * _N**4 / 180,
    13 * _N**2 / 48 - 3 * _N**3 / 5 + 557 * _N**4 / 1440,
    61 * _N**3 / 240 - 103 * _N**4 / 140,
    49561 * _N**4 / 161280,
)
_BETA = (
    _N / 2 - 2 * _N**2 / 3 + 37 * _N**3 / 96 - _N**4 / 360,
    _N**2 / 48 + _N**3 / 15 - 437 * _N**4 / 1440,
    17 * _N**3 / 480 - 37 * _N**4 / 840,
    4397 * _N**4 / 161280,
)
_DELTA = (
    2 * _N - 2 * _N**2 / 3 - 2 * _N**3 + 116 * _N**4 / 45,
    7 * _N**2 / 3 - 8 * _N**3 / 5 - 227 * _N**4 / 45,
    56 * _N**3 / 15 - 136 * _N**4 / 35,
    4279 * _N**4 / 630,
)
_MERC_R = 6378137.0


class UnsupportedCrs(ValueError):
    pass


def parse_crs(crs: str) -> tuple[str, int]:
    """Return ('geo', 0), ('merc', 0) or ('utm', signed zone); negative zone means southern hemisphere."""
    m = re.fullmatch(r"EPSG:(\d+)", crs.strip().upper())
    if not m:
        raise UnsupportedCrs(crs)
    code = int(m.group(1))
    if code == 4326:
        return "geo", 0
    if code == 3857:
        return "merc", 0
    if 32601 <= code <= 32660:
        return "utm", code - 32600
    if 32701 <= code <= 32760:
        return "utm", -(code - 32700)
    raise UnsupportedCrs(crs)


def utm_zone_of(lon: float, lat: float) -> int:
    return int((lon + 180.0) // 6) % 60 + 1 if -180 <= lon < 180 else 60


def utm_epsg(zone: int, north: bool = True) -> str:
    return f"EPSG:{(32600 if north else 32700) + zone}"


def lonlat_to_utm(lon: float, lat: float, zone: int) -> tuple[float, float]:
    south = zone < 0
    z = abs(zone)
    lam = math.radians(lon - (6 * z - 183))
    phi = math.radians(lat)
    c = 2 * math.sqrt(_N) / (1 + _N)
    t = math.sinh(math.atanh(math.sin(phi)) - c * math.atanh(c * math.sin(phi)))
    xi0 = math.atan2(t, math.cos(lam))
    eta0 = math.atanh(math.sin(lam) / math.sqrt(1 + t * t))
    xi = xi0 + sum(a * math.sin(2 * j * xi0) * math.cosh(2 * j * eta0) for j, a in enumerate(_ALPHA, 1))
    eta = eta0 + sum(a * math.cos(2 * j * xi0) * math.sinh(2 * j * eta0) for j, a in enumerate(_ALPHA, 1))
    return 500000.0 + _K0 * _AA * eta, (10000000.0 if south else 0.0) + _K0 * _AA * xi


def utm_to_lonlat(x: float, y: float, zone: int) -> tuple[float, float]:
    south = zone < 0
    z = abs(zone)
    xi0 = ((y - (10000000.0 if south else 0.0)) / (_K0 * _AA))
    eta0 = (x - 500000.0) / (_K0 * _AA)
    xi = xi0 - sum(b * math.sin(2 * j * xi0) * math.cosh(2 * j * eta0) for j, b in enumerate(_BETA, 1))
    eta = eta0 - sum(b * math.cos(2 * j * xi0) * math.sinh(2 * j * eta0) for j, b in enumerate(_BETA, 1))
    chi = math.asin(math.sin(xi) / math.cosh(eta))
    phi = chi + sum(d * math.sin(2 * j * chi) for j, d in enumerate(_DELTA, 1))
    lam = math.atan2(math.sinh(eta), math.cos(xi))
    return math.degrees(lam) + (6 * z - 183), math.degrees(phi)


def to_lonlat(crs: str, x: float, y: float) -> tuple[float, float]:
    kind, zone = parse_crs(crs)
    if kind == "geo":
        return x, y
    if kind == "merc":
        return math.degrees(x / _MERC_R), math.degrees(2 * math.atan(math.exp(y / _MERC_R)) - math.pi / 2)
    return utm_to_lonlat(x, y, zone)


def from_lonlat(crs: str, lon: float, lat: float) -> tuple[float, float]:
    kind, zone = parse_crs(crs)
    if kind == "geo":
        return lon, lat
    if kind == "merc":
        return math.radians(lon) * _MERC_R, math.log(math.tan(math.pi / 4 + math.radians(lat) / 2)) * _MERC_R
    return lonlat_to_utm(lon, lat, zone)


def rect_ring(x0: float, y0: float, x1: float, y1: float, per_edge: int = 1) -> Ring:
    """Closed counter-clockwise ring of a rectangle, each edge split into per_edge segments."""
    pts: Ring = []
    for (ax, ay), (bx, by) in (((x0, y0), (x1, y0)), ((x1, y0), (x1, y1)), ((x1, y1), (x0, y1)), ((x0, y1), (x0, y0))):
        for i in range(per_edge):
            f = i / per_edge
            pts.append((ax + (bx - ax) * f, ay + (by - ay) * f))
    pts.append(pts[0])
    return pts


def window_ring(window: tuple[float, float, float, float], crs: str, per_edge: int = 8) -> Ring:
    """Window rectangle in crs as a densified longitude/latitude ring."""
    ring = rect_ring(*window, per_edge=per_edge)
    return [to_lonlat(crs, x, y) for x, y in ring]


def ring_bbox(ring) -> tuple[float, float, float, float]:
    xs = [p[0] for p in ring]
    ys = [p[1] for p in ring]
    return min(xs), min(ys), max(xs), max(ys)


def _orient(a, b, c) -> float:
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _on_segment(a, b, c) -> bool:
    return min(a[0], b[0]) <= c[0] <= max(a[0], b[0]) and min(a[1], b[1]) <= c[1] <= max(a[1], b[1])


def segments_intersect(p1, p2, p3, p4) -> bool:
    d1, d2, d3, d4 = _orient(p3, p4, p1), _orient(p3, p4, p2), _orient(p1, p2, p3), _orient(p1, p2, p4)
    if ((d1 > 0 > d2) or (d1 < 0 < d2)) and ((d3 > 0 > d4) or (d3 < 0 < d4)):
        return True
    return ((d1 == 0 and _on_segment(p3, p4, p1)) or (d2 == 0 and _on_segment(p3, p4, p2))
            or (d3 == 0 and _on_segment(p1, p2, p3)) or (d4 == 0 and _on_segment(p1, p2, p4)))


def point_in_ring(pt, ring) -> bool:
    x, y = pt
    inside = False
    for a, b in zip(ring, ring[1:]):
        if (a[1] > y) != (b[1] > y) and x < (b[0] - a[0]) * (y - a[1]) / (b[1] - a[1]) + a[0]:
            inside = not inside
    return inside


def rings_intersect(a, b) -> bool:
    """True when two closed rings (simple polygons) share any point."""
    ba, bb = ring_bbox(a), ring_bbox(b)
    if ba[0] > bb[2] or bb[0] > ba[2] or ba[1] > bb[3] or bb[1] > ba[3]:
        return False
    for p, q in zip(a, a[1:]):
        for r, s in zip(b, b[1:]):
            if segments_intersect(p, q, r, s):
                return True
    return point_in_ring(a[0], b) or point_in_ring(b[0], a)


def footprint_ring(bbox, geom) -> Ring:
    if geom:
        ring = list(geom)
        return ring if ring[0] == ring[-1] else ring + [ring[0]]
    return rect_ring(*bbox)


def planar_hit(bbox, window) -> bool:
    x0, y0, x1, y1 = window
    return bbox is not None and bbox[0] <= x1 and bbox[2] >= x0 and bbox[1] <= y1 and bbox[3] >= y0


def footprint_hit(bbox, geom, ring, wbox) -> bool:
    """Exact test of a lon/lat footprint against a lon/lat window ring, with a bounding-box pre-check."""
    if bbox is None or bbox[0] > wbox[2] or bbox[2] < wbox[0] or bbox[1] > wbox[3] or bbox[3] < wbox[1]:
        return False
    return rings_intersect(footprint_ring(bbox, geom), ring)


def ring_area_km2(ring) -> float:
    """Approximate area of a lon/lat ring by projecting to the UTM zone of its centroid."""
    cx = sum(p[0] for p in ring[:-1]) / (len(ring) - 1)
    cy = sum(p[1] for p in ring[:-1]) / (len(ring) - 1)
    zone = utm_zone_of(cx, cy) * (1 if cy >= 0 else -1)
    pts = [lonlat_to_utm(x, y, zone) for x, y in ring]
    return abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(pts, pts[1:]))) / 2 / 1e6
