"""GeoAgent - Overpass Feature Fetching Service"""

import asyncio
import re

import httpx
from typing import Optional, Dict, Any, List, Tuple

from geoagent.core.config import (
    OVERPASS_BASE_URL,
    OVERPASS_FALLBACK_URLS,
    OVERPASS_TIMEOUT,
    OVERPASS_USER_AGENT,
)
from geoagent.core.exceptions import OverpassError
from geoagent.core.constants import DEFAULT_RADIUS_KM

# feature-type word -> (tag key, tag value, extra filters).
# None value = bare key match. Extra filters pin e.g. admin levels so
# "districts" doesn't match villages (level 8/10) or states (level 4).
TAG_MAP: Dict[str, Tuple[str, Optional[str], Optional[Dict[str, List[str]]]]] = {
    "school": ("amenity", "school", None),
    "hospital": ("amenity", "hospital", None),
    "park": ("leisure", "park", None),
    "shop": ("shop", None, None),
    "restaurant": ("amenity", "restaurant", None),
    "pharmacy": ("amenity", "pharmacy", None),
    "district": ("boundary", "administrative", {"admin_level": ["5", "6"]}),
    "state": ("boundary", "administrative", {"admin_level": ["4"]}),
    "city": ("place", "city", None),
    "town": ("place", "town", None),
    "village": ("place", "village", None),
}

# Feature types answered by AREA search (X within a named region) instead of
# radial search around a point. "districts in Maharashtra" must return only
# Maharashtra's districts — a 5km circle around its center cannot do that.
AREA_TYPES = {"district", "state", "city", "town", "village"}

# Cap for area-mode statements (a state holds tens of thousands of villages).
AREA_RESULT_CAP = 500


class OverpassService:
    """Service for fetching geospatial features from Overpass API."""
    
    def __init__(self, timeout: int = OVERPASS_TIMEOUT):
        self.timeout = timeout
        self.base_url = OVERPASS_BASE_URL
    
    def build_query(self,
                    feature_types: List[str],
                    lat: float,
                    lon: float,
                    radius_km: float = DEFAULT_RADIUS_KM,
                    filters: Dict[str, Any] = None,
                    area_name: Optional[str] = None) -> str:
        """
        Build an Overpass QL query.

        Two modes:
        - Radial (default): features around a point — POIs like schools.
        - Area (area_name set): features of region-scoped types (districts,
          states, cities) strictly inside the named area, e.g. only
          Maharashtra's districts — no radius circle involved.

        Args:
            feature_types: List of feature type words
            lat: Latitude center point (radial mode)
            lon: Longitude center point (radial mode)
            radius_km: Search radius in kilometers (radial mode)
            filters: Additional filter parameters (reserved)
            area_name: Region name for area mode (already sanitized)

        Returns:
            Overpass QL query string
        """
        selectors: List[str] = []
        selector_keys: List[str] = []
        for ft in (feature_types or ["amenity"]):
            ft = ft if isinstance(ft, str) else "amenity"
            key, value, extra = self.tag_selector(ft)
            sel = f'["{key}"' + (f'="{value}"' if value else '') + ']'
            for extra_key, levels in (extra or {}).items():
                sel += f'["{extra_key}"~"^({"|".join(levels)})$"]'
            selectors.append(sel)
            selector_keys.append(key)
        if not selectors:
            selectors = ['["amenity"]']
            selector_keys = ["amenity"]

        if area_name:
            # Area mode: constrain to the named region; cap rows since a
            # state holds thousands of towns/villages. Geometry kinds are
            # restricted per key (districts live in relations; cities in
            # nodes) to keep the area scan cheap.
            area_esc = re.escape(area_name)
            head = (f"[out:json][timeout:{self.timeout}];\n"
                    f'area["name"~"^{area_esc}$",i]->.searchArea;\n(')
            statements = []
            for sel, key in zip(selectors, selector_keys):
                geoms = (("relation", "way") if key == "boundary"
                         else ("node", "way") if key == "place"
                         else ("node", "way", "relation"))
                statements += [f"  {geom}{sel}(area.searchArea);"
                               for geom in geoms]
            tail = f");\nout center {AREA_RESULT_CAP};"
            return (head + "\n" + "\n".join(statements) + "\n" + tail).strip()

        # Radial mode: one node/way/relation statement per selector; `out
        # center` gives ways/relations a center point (nodes carry lat/lon).
        radius_meters = int(radius_km * 1000)
        statements = [
            f"  {geom}{sel}(around:{radius_meters},{lat},{lon});"
            for sel in selectors
            for geom in ("node", "way", "relation")
        ]
        query = (
            f"[out:json][timeout:{self.timeout}];\n"
            "(\n" + "\n".join(statements) + "\n);\n"
            "out center;"
        )

        return query.strip()

    @staticmethod
    def tag_selector(feature_type: str) -> Tuple[str, Optional[str], Optional[Dict[str, List[str]]]]:
        """Map a feature-type word to a (key, value, extra-filters) triple.

        Tolerates plurals ("schools" -> amenity=school) since the interpreter
        echoes user wording. Never raises.
        """
        ft = (feature_type or "").strip().lower()
        if ft in ("amenity", ""):
            return ("amenity", None, None)
        for cand in singular_candidates(ft):
            if cand in TAG_MAP:
                return TAG_MAP[cand]
        # Tag values come from LLM-parsed feature types: allow only a tight
        # charset so no QL metacharacters (quotes, semicolons, comments,
        # whitespace) can ever reach the query string.
        safe = re.sub(r"[^a-z0-9_\-]", "", ft).strip()
        if not safe:
            return ("amenity", None, None)
        return ("amenity", safe, None)


    async def fetch_features(self,
                       query: str,
                       max_retries: int = 2) -> Dict[str, Any]:
        """
        Fetch features from Overpass API (non-blocking httpx).

        Args:
            query: Overpass QL query string
            max_retries: Number of retry attempts

        Returns:
            Dict with parsed feature data

        Raises:
            OverpassError: If the API call fails
        """
        urls = [self.base_url] + [
            u for u in OVERPASS_FALLBACK_URLS if u != self.base_url
        ]
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            for attempt in range(max_retries + 1):
                # Each attempt hits the next public instance: a down mirror
                # must not take the whole query with it.
                url = urls[min(attempt, len(urls) - 1)]
                try:
                    # Identifying UA required: overpass-api.de answers 406
                    # to generic/bot User-Agents.
                    response = await client.get(
                        url,
                        params={"data": query},
                        headers={"User-Agent": OVERPASS_USER_AGENT,
                                 "Accept": "application/json"},
                    )
                    response.raise_for_status()
                    return response.json()

                except ValueError as e:
                    # A 200 carrying HTML (broken mirror) is not an answer.
                    if attempt < max_retries:
                        await asyncio.sleep(2 ** attempt)
                        continue
                    raise OverpassError("Overpass returned invalid JSON") from e

                except httpx.HTTPStatusError as e:
                    if e.response.status_code == 429 and attempt < max_retries:
                        # Fair-use slot exhaustion: ONE respectful retry after
                        # the server's Retry-After (default 60s, capped),
                        # never a hammer loop.
                        wait = e.response.headers.get("Retry-After")
                        try:
                            delay = min(float(wait), 120.0)
                        except (TypeError, ValueError):
                            delay = 60.0
                        await asyncio.sleep(delay)
                        continue
                    if e.response.status_code == 429:
                        raise OverpassError(
                            "Overpass rate limit hit (429) — wait a minute and retry."
                        )
                    if attempt < max_retries:
                        await asyncio.sleep(2 ** attempt)
                        continue
                    raise OverpassError(str(e))

                except httpx.TimeoutException:
                    if attempt < max_retries:
                        await asyncio.sleep(2 ** attempt)
                        continue
                    raise OverpassError("Overpass API request timed out")

                except httpx.HTTPError as e:
                    if attempt < max_retries:
                        await asyncio.sleep(2 ** attempt)
                        continue
                    raise OverpassError(str(e))
    
    def format_results(self, raw_data: Dict[str, Any]) -> List[Dict[str, Any]]:
        """
        Format raw Overpass results into a list of feature dicts.

        Handles nodes (native lat/lon) AND ways/relations (via the `center`
        emitted by `out center`). Elements without coordinates are skipped.

        Args:
            raw_data: Raw JSON from Overpass API

        Returns:
            List of feature dicts with name, type, lat, lon properties
        """
        features = []

        for element in (raw_data or {}).get("elements", []):
            tags = element.get("tags", {}) or {}
            if element.get("type") == "node":
                lat, lon = element.get("lat"), element.get("lon")
            else:
                center = element.get("center") or {}
                lat, lon = center.get("lat"), center.get("lon")
            if lat is None or lon is None:
                continue
            try:
                lat, lon = float(lat), float(lon)
            except (TypeError, ValueError):
                continue
            feature = {
                "name": tags.get("name") or tags.get("brand")
                        or tags.get("operator") or "Unnamed",
                "type": tags.get("amenity") or tags.get("leisure")
                        or tags.get("shop") or "unknown",
                "lat": lat,
                "lon": lon,
            }
            features.append(feature)

        return features


def singular_candidates(word: str) -> List[str]:
    """Plural-tolerant lookup forms: districts -> [districts, district]."""
    cands = [word]
    if word.endswith("ies") and len(word) > 3:
        cands.append(word[:-3] + "y")
    if word.endswith("es") and len(word) > 3:
        cands.append(word[:-2])
    if word.endswith("s") and len(word) > 2:
        cands.append(word[:-1])
    return cands


def is_area_query(feature_types: List[str] | None) -> bool:
    """True when EVERY requested type is region-scoped (district/state/...).

    Mixed queries ("schools and districts") stay radial — area search only
    applies when the whole question is about administrative areas.
    """
    if not feature_types:
        return False
    for ft in feature_types:
        words = singular_candidates((ft or "").strip().lower())
        if not any(w in AREA_TYPES for w in words):
            return False
    return True


def area_name_from_display(display_name: str | None, fallback: str) -> str:
    """Area name for the Overpass area filter, from a Nominatim display name.

    Uses the geocoder's canonical first component ("Maharashtra, India" ->
    "Maharashtra"), so user typos ("maharastra") still resolve. Sanitized
    for safe embedding in a quoted regex (no quotes/backslashes, <=80 chars).
    """
    raw = ((display_name or "").split(",")[0] or fallback or "").strip()
    clean = raw.replace('"', "").replace("\\", "")[:80].strip()
    return clean or (fallback or "").strip()[:80]