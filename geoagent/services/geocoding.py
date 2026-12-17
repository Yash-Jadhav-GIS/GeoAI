"""GeoAgent - Geocoding Service (Nominatim, truly async via httpx)"""

import asyncio

import httpx
from typing import Dict, Any

from geoagent.core.config import NOMINATIM_USER_AGENT
from geoagent.core.exceptions import GeocodeError


class GeocodingService:
    """Service for geocoding location strings using Nominatim."""

    def __init__(self, timeout: int = 10):
        self.timeout = timeout
        self.base_url = "https://nominatim.openstreetmap.org/search"

    async def geocode(self, location: str) -> Dict[str, Any]:
        """
        Geocode a location string to latitude/longitude.

        Args:
            location: Human-readable location string

        Returns:
            Dict with lat, lon, display_name

        Raises:
            GeocodeError: If geocoding fails
        """
        params = {"q": location, "format": "json", "limit": 1}
        # Nominatim policy requires a valid User-Agent HEADER (it was
        # previously sent as a no-op query param, which Nominatim ignores).
        headers = {"User-Agent": NOMINATIM_USER_AGENT}

        try:
            async with httpx.AsyncClient(timeout=self.timeout, headers=headers) as client:
                response = await client.get(self.base_url, params=params)
                response.raise_for_status()
                results = response.json()

            if not results:
                raise GeocodeError(location)

            result = results[0]
            return {
                "lat": float(result["lat"]),
                "lon": float(result["lon"]),
                "display_name": result.get("display_name", location),
                "boundingbox": result.get("boundingbox"),
            }

        except httpx.HTTPError as e:
            raise GeocodeError(location) from e

    async def geocode_with_retry(self, location: str, max_retries: int = 2) -> Dict[str, Any]:
        """Geocode with retry logic for transient failures."""
        for attempt in range(max_retries + 1):
            try:
                return await self.geocode(location)
            except GeocodeError:
                if attempt < max_retries:
                    await asyncio.sleep(2 ** attempt)  # Exponential backoff
                else:
                    raise