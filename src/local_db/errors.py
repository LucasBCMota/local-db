class LocalDBError(Exception):
    """Base class for all local_db errors."""


class DuplicateKeyError(LocalDBError):
    """Insert with a primary key that already exists."""


class NotFoundError(LocalDBError, KeyError):
    """Update, delete, or lookup of a primary key that does not exist.

    Also a KeyError so dict-style access (col[pk], del col[pk]) follows mapping
    conventions.
    """

    def __str__(self) -> str:  # KeyError.__str__ shows repr(args[0]); keep plain messages
        return Exception.__str__(self)


class SerializationError(LocalDBError):
    """Model type is unsupported or a value cannot be encoded/decoded."""


class CorruptWALError(LocalDBError):
    """A non-final WAL line is unreadable; state cannot be trusted."""
