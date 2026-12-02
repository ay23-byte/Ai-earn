"""Storage abstraction package for Phase 5 PR #104."""

from .artifact_store import (
    ArtifactStore,
    ArtifactStoreError,
    InMemoryArtifactStore,
    LocalArtifactStore,
    resolve_artifact_store,
)
from .backend import (
    AuthStoreProtocol,
    DatabaseBackend,
    DBConnection,
    DBCursor,
    StateStoreProtocol,
    StorageBackendError,
    adapt_sql,
    check_integrity,
    resolve_storage_backend,
    schema_version,
    sqlite_application_id,
    table_columns,
    validate_sql_identifier,
)
from .sqlite_backend import SqliteDatabaseBackend, UnitOfWork

__all__ = [
    "ArtifactStore",
    "ArtifactStoreError",
    "AuthStoreProtocol",
    "DBConnection",
    "DBCursor",
    "DatabaseBackend",
    "InMemoryArtifactStore",
    "LocalArtifactStore",
    "SqliteDatabaseBackend",
    "StateStoreProtocol",
    "StorageBackendError",
    "UnitOfWork",
    "adapt_sql",
    "check_integrity",
    "resolve_artifact_store",
    "resolve_storage_backend",
    "schema_version",
    "sqlite_application_id",
    "table_columns",
    "validate_sql_identifier",
]
