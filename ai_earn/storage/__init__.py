"""Storage abstraction package for Phase 5 (PR #104 & PR #105)."""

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
    create_storage_stores,
    resolve_storage_backend,
    schema_version,
    sqlite_application_id,
    table_columns,
    table_exists,
    validate_sql_identifier,
)
from .postgres_backend import (
    HybridRow,
    PostgresAuthStorage,
    PostgresConnectionAdapter,
    PostgresCursorAdapter,
    PostgresDatabaseBackend,
    PostgresStateStorage,
)
from .postgres_schema import (
    PostgresSchema,
    build_postgres_schema,
    translate_sqlite_ddl_to_postgres,
)
from .s3_store import S3ArtifactStore, build_private_s3_bucket_policy
from .sqlite_backend import SqliteDatabaseBackend, UnitOfWork

__all__ = [
    "ArtifactStore",
    "ArtifactStoreError",
    "AuthStoreProtocol",
    "DBConnection",
    "DBCursor",
    "DatabaseBackend",
    "HybridRow",
    "InMemoryArtifactStore",
    "LocalArtifactStore",
    "PostgresAuthStorage",
    "PostgresConnectionAdapter",
    "PostgresCursorAdapter",
    "PostgresDatabaseBackend",
    "PostgresSchema",
    "PostgresStateStorage",
    "S3ArtifactStore",
    "SqliteDatabaseBackend",
    "StateStoreProtocol",
    "StorageBackendError",
    "UnitOfWork",
    "adapt_sql",
    "build_postgres_schema",
    "build_private_s3_bucket_policy",
    "check_integrity",
    "create_storage_stores",
    "resolve_artifact_store",
    "resolve_storage_backend",
    "schema_version",
    "sqlite_application_id",
    "table_columns",
    "table_exists",
    "translate_sqlite_ddl_to_postgres",
    "validate_sql_identifier",
]
