"""Transport-independent shared-state errors."""

class DatabaseUnavailable(Exception):
    """Persistent storage could not complete the request."""

class VersionConflict(Exception):
    """The requested write no longer matches active state."""
