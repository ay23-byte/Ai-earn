"""Private S3-compatible ArtifactStore implementation (Phase 5 PR #106)."""

from __future__ import annotations

import mimetypes
from pathlib import PurePosixPath
from typing import Any

from .artifact_store import ArtifactStoreError, _validate_namespace, _validate_segment


class S3ArtifactStore:
    """Owner-scoped private S3-compatible ArtifactStore.

    Object keys are server-generated under ``tenants/{owner_id}/...`` with
    private server-side encryption and short-lived presigned GET URLs only.
    """

    def __init__(
        self,
        *,
        bucket: str,
        prefix: str = "",
        region: str | None = None,
        endpoint_url: str | None = None,
        client: Any = None,
        server_side_encryption: str | None = "AES256",
        addressing_style: str | None = None,
    ) -> None:
        if not isinstance(bucket, str) or not bucket.strip() or "/" in bucket:
            raise ArtifactStoreError("AI_EARN_S3_BUCKET must be a valid non-empty bucket name.")
        self._bucket = bucket.strip()
        self._prefix_parts = _validate_namespace(prefix) if prefix else ()
        self._sse = server_side_encryption
        if client is not None:
            self._client = client
        else:
            try:
                boto3 = __import__("boto3")
            except ImportError as exc:
                raise ArtifactStoreError(
                    "AI_EARN_ARTIFACT_BACKEND=s3 requires boto3; refusing to fall back to local disk."
                ) from exc
            kwargs: dict[str, Any] = {}
            if region:
                kwargs["region_name"] = region
            if endpoint_url:
                kwargs["endpoint_url"] = endpoint_url
            resolved_style = addressing_style or ("path" if endpoint_url else None)
            if resolved_style:
                try:
                    botocore_cfg = __import__("botocore.config", fromlist=["Config"])
                    kwargs["config"] = botocore_cfg.Config(s3={"addressing_style": resolved_style})
                except ImportError:
                    pass
            self._client = boto3.client("s3", **kwargs)

    @property
    def bucket(self) -> str:
        return self._bucket

    def _owner_prefix(self, owner_id: str) -> str:
        safe_owner = _validate_segment(owner_id, label="owner_id")
        parts = (*self._prefix_parts, "tenants", safe_owner)
        return "/".join(parts) + "/"

    def _resolve_owner_key(self, owner_id: str, ref: str) -> str:
        owner_prefix = self._owner_prefix(owner_id)
        expected_uri_prefix = f"s3://{self._bucket}/"
        if not isinstance(ref, str) or not ref.startswith(expected_uri_prefix):
            raise ArtifactStoreError("Artifact reference does not belong to this S3 bucket.")
        key = ref[len(expected_uri_prefix) :]
        if not key.startswith(owner_prefix) or "\\" in key or ".." in key.split("/"):
            raise ArtifactStoreError("Artifact reference escapes owner scope.")
        remainder = key[len(owner_prefix) :]
        if not remainder:
            raise ArtifactStoreError("Artifact reference is missing an object name.")
        for seg in remainder.split("/"):
            _validate_segment(seg, label="key segment")
        return key

    def put_bytes(self, owner_id: str, namespace: str, filename: str, data: bytes) -> str:
        owner_prefix = self._owner_prefix(owner_id)
        ns_parts = _validate_namespace(namespace)
        safe_file = _validate_segment(filename, label="filename")
        rel_key = "/".join((*ns_parts, safe_file)) if ns_parts else safe_file
        key = f"{owner_prefix}{rel_key}"
        content_type = mimetypes.guess_type(safe_file)[0] or "application/octet-stream"
        put_kwargs: dict[str, Any] = {
            "Bucket": self._bucket,
            "Key": key,
            "Body": bytes(data),
            "ContentType": content_type,
        }
        if self._sse:
            put_kwargs["ServerSideEncryption"] = self._sse
        try:
            self._client.put_object(**put_kwargs)
        except Exception as exc:
            raise ArtifactStoreError("Failed to persist artifact to S3.") from exc
        return f"s3://{self._bucket}/{key}"

    def get_bytes(self, owner_id: str, ref: str) -> bytes:
        key = self._resolve_owner_key(owner_id, ref)
        try:
            resp = self._client.get_object(Bucket=self._bucket, Key=key)
            body = resp["Body"]
            raw = body.read()
            return bytes(raw)
        except Exception as exc:
            raise ArtifactStoreError("Artifact object does not exist in S3.") from exc

    def exists(self, owner_id: str, ref: str) -> bool:
        try:
            key = self._resolve_owner_key(owner_id, ref)
        except ArtifactStoreError:
            return False
        try:
            self._client.head_object(Bucket=self._bucket, Key=key)
            return True
        except Exception:
            return False

    def delete(self, owner_id: str, ref: str) -> bool:
        key = self._resolve_owner_key(owner_id, ref)
        if not self.exists(owner_id, ref):
            return False
        try:
            self._client.delete_object(Bucket=self._bucket, Key=key)
            return True
        except Exception as exc:
            raise ArtifactStoreError("Failed to delete artifact from S3.") from exc

    def display_name(self, ref: str) -> str:
        return PurePosixPath(ref).name

    def presigned_get_url(self, owner_id: str, ref: str, *, expires_in: int = 300) -> str:
        if type(expires_in) is not int or not 1 <= expires_in <= 300:
            raise ArtifactStoreError("Presigned URL expiry must be between 1 and 300 seconds.")
        key = self._resolve_owner_key(owner_id, ref)
        if not self.exists(owner_id, ref):
            raise ArtifactStoreError("Artifact object does not exist in S3.")
        safe_name = _validate_segment(self.display_name(ref), label="filename")
        try:
            url = self._client.generate_presigned_url(
                "get_object",
                Params={
                    "Bucket": self._bucket,
                    "Key": key,
                    "ResponseContentDisposition": f'attachment; filename="{safe_name}"',
                },
                ExpiresIn=expires_in,
            )
            return str(url)
        except Exception as exc:
            raise ArtifactStoreError("Failed to generate presigned download URL.") from exc

    def delete_owner_prefix(self, owner_id: str) -> int:
        """Delete all S3 objects belonging to *owner_id* (used during account deletion)."""
        prefix = self._owner_prefix(owner_id)
        deleted = 0
        continuation: str | None = None
        while True:
            kwargs: dict[str, Any] = {"Bucket": self._bucket, "Prefix": prefix}
            if continuation is not None:
                kwargs["ContinuationToken"] = continuation
            resp = self._client.list_objects_v2(**kwargs)
            contents = resp.get("Contents") or []
            keys = [{"Key": str(item["Key"])} for item in contents if str(item.get("Key", "")).startswith(prefix)]
            if keys:
                self._client.delete_objects(Bucket=self._bucket, Delete={"Objects": keys, "Quiet": True})
                deleted += len(keys)
            if not resp.get("IsTruncated"):
                break
            continuation = resp.get("NextContinuationToken")
            if not continuation:
                break
        return deleted

    def healthcheck(self) -> bool:
        try:
            self._client.head_bucket(Bucket=self._bucket)
            return True
        except Exception:
            return False
