"""GeoAgent - Custom Exceptions"""

class GeoAgentError(Exception):
    """Base exception for GeoAgent errors."""
    
    def __init__(self, message: str, error_code: str = "general"):
        self.message = message
        self.error_code = error_code
        super().__init__(self.message)


class GeocodeError(GeoAgentError):
    """Raised when geocoding fails."""
    
    def __init__(self, location: str):
        self.location = location
        super().__init__(
            message=f"Could not geocode location: {location}",
            error_code="geocode_failed"
        )


class OverpassError(GeoAgentError):
    """Raised when Overpass API call fails."""
    
    def __init__(self, detail: str = "Overpass API request failed"):
        self.detail = detail
        super().__init__(
            message=detail,
            error_code="overpass_error"
        )


class LLMError(GeoAgentError):
    """Raised when LLM call fails."""
    
    def __init__(self, provider: str, detail: str):
        self.provider = provider
        super().__init__(
            message=f"LLM provider {provider} failed: {detail}",
            error_code="llm_error"
        )


class ClarificationError(GeoAgentError):
    """Raised when user clarification is needed."""
    
    def __init__(self, question: str):
        self.question = question
        super().__init__(
            message=question,
            error_code="clarification_needed"
        )


class RateLimitError(GeoAgentError):
    """Raised when API rate limit is exceeded."""
    
    def __init__(self, provider: str, retry_after: int):
        self.provider = provider
        self.retry_after = retry_after
        super().__init__(
            message=f"Rate limit exceeded for {provider}. Retry after {retry_after} seconds.",
            error_code="rate_limit"
        )