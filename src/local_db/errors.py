class LocalDBError(Exception):
    """Base class for all local_db errors."""


class DuplicateKeyError(LocalDBError):
    """Insert with a primary key that already exists."""


class NotFoundError(LocalDBError):
    """Update or delete of a primary key that does not exist."""


class SerializationError(LocalDBError):
    """Model type is unsupported or a value cannot be encoded/decoded."""


class CorruptWALError(LocalDBError):
    """A non-final WAL line is unreadable; state cannot be trusted."""
