"""Distances, arrival estimates and the batching rule. Pure functions."""

import math
from dataclasses import dataclass

Point = tuple[float, float]  # (lat, lng)

CITY_SPEED_KMH = 25.0
MIN_SPEED_KMH, MAX_SPEED_KMH = 8.0, 60.0
BATCH_RADIUS_KM = 2.0
KM_PER_DEGREE = 111.195


def haversine_km(a: Point, b: Point) -> float:
    (lat1, lng1), (lat2, lng2) = ((math.radians(x), math.radians(y)) for x, y in (a, b))
    h = (
        math.sin((lat2 - lat1) / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin((lng2 - lng1) / 2) ** 2
    )
    return 12742 * math.asin(math.sqrt(h))


def distance_to_segment_km(p: Point, a: Point, b: Point) -> float:
    """Shortest distance from p to the segment a-b, on a plane that is fine at city scale."""
    shrink = math.cos(math.radians(p[0]))

    def flat(q: Point) -> Point:
        return ((q[1] - p[1]) * shrink * KM_PER_DEGREE, (q[0] - p[0]) * KM_PER_DEGREE)

    (ax, ay), (bx, by) = flat(a), flat(b)
    dx, dy = bx - ax, by - ay
    length = dx * dx + dy * dy
    t = 0.0 if length == 0 else max(0.0, min(1.0, -(ax * dx + ay * dy) / length))
    return math.hypot(ax + t * dx, ay + t * dy)


def fits_route(pickup: Point, dropoff: Point | None, route: list[Point]) -> bool:
    """Is either end of a new order within 2 km of the route a rider is already on?"""
    ends = [pickup] if dropoff is None else [pickup, dropoff]
    legs = list(zip(route, route[1:], strict=False)) or [(p, p) for p in route]
    return any(distance_to_segment_km(p, *leg) <= BATCH_RADIUS_KM for p in ends for leg in legs)


@dataclass(frozen=True)
class Eta:
    distance_km: float
    seconds: int
    speed_kmh: float


def estimate(stops: list[Point], speed_kmh: float | None) -> Eta:
    """Straight-line time through the stops, at the rider's recent speed if it is known."""
    km = sum(haversine_km(a, b) for a, b in zip(stops, stops[1:], strict=False))
    speed = min(max(speed_kmh or CITY_SPEED_KMH, MIN_SPEED_KMH), MAX_SPEED_KMH)
    return Eta(round(km, 2), round(km / speed * 3600), round(speed, 1))
