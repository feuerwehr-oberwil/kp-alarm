"""The station's home area: a GeoJSON Polygon or MultiPolygon."""

from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, Field, FiniteFloat

#: [lng, lat]; a third number (the height) is accepted and not used
AreaPosition = Annotated[list[FiniteFloat], Field(min_length=2, max_length=3)]


def _closed_ring(ring: list[list[float]]) -> list[list[float]]:
    if ring[0] != ring[-1]:
        raise ValueError("a ring must end where it starts")
    if any(not (-180 <= p[0] <= 180 and -90 <= p[1] <= 90) for p in ring):
        raise ValueError("a position is [longitude, latitude] in degrees (WGS84)")
    return ring


AreaRing = Annotated[list[AreaPosition], Field(min_length=4), AfterValidator(_closed_ring)]


class AreaPolygon(BaseModel):
    type: Literal["Polygon"] = Field(description="One area.")
    coordinates: list[AreaRing] = Field(min_length=1, description="The outer ring, then holes, as [lng, lat].")


class AreaMultiPolygon(BaseModel):
    type: Literal["MultiPolygon"] = Field(description="Several areas.")
    coordinates: list[Annotated[list[AreaRing], Field(min_length=1)]] = Field(
        min_length=1, description="The rings of each area, as [lng, lat]."
    )


#: A phone checks its place against every point, and the area belongs to one municipality.
AREA_MAX_POINTS = 5000
AREA_MAX_DEGREES = 1.0


def _sane_area(area: "AreaPolygon | AreaMultiPolygon") -> "AreaPolygon | AreaMultiPolygon":
    polygons = [area.coordinates] if isinstance(area, AreaPolygon) else area.coordinates
    points = [p for polygon in polygons for ring in polygon for p in ring]
    if len(points) > AREA_MAX_POINTS:
        raise ValueError(f"the area has {len(points)} points, at most {AREA_MAX_POINTS} are allowed – simplify it")
    for axis in (0, 1):
        span = max(p[axis] for p in points) - min(p[axis] for p in points)
        if not 0 < span <= AREA_MAX_DEGREES:
            raise ValueError(f"the area must have a size, at most {AREA_MAX_DEGREES:g} degree each way")
    return area


HomeArea = Annotated[AreaPolygon | AreaMultiPolygon, Field(discriminator="type"), AfterValidator(_sane_area)]
