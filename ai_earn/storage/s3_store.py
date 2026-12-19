"""Private S3-compatible ArtifactStore implementation (Phase 5 PR #106)."""

from __future__ import annotations

import json
import mimetypes
from pathlib import PurePosixPath
from typing import Any

from .artifact_store import ArtifactStoreError, _validate_namespace, _validate_segment


def build_private_s3_bucket_policy(
    bucket: str,
    *,
    require_kms: bool = False,
    kms_key_arn: str | None = None,
) -> dict[str, Any]:
    """Build a canonical private S3 bucket policy enforcing TLS and server-side encryption."""
    if not isinstance(bucket, str) or not bucket.strip() or "/" in bucket:
        raise ArtifactStoreError("Invalid S3 bucket name for bucket policy.")
    clean_bucket = bucket.strip()
    bucket_arn = f"arn:aws:s3:::{clean_bucket}"
    object_arn = f"{bucket_arn}/*"

    statements: list[dict[str, Any]] = [
        {
            "Sid": "DenyInsecureTransport",
            "Effect": "Deny",
            "Principal": "*",
            "Action": "s3:*",
            "Resource": [bucket_arn, object_arn],
            "Condition": {"Bool": {"aws:SecureTransport": "false"}},
        },
        {
            "Sid": "DenyUnencryptedObjectUploads",
            "Effect": "Deny",
            "Principal": "*",
            "Action": "s3:PutObject",
            "Resource": object_arn,
            "Condition": (
                {"StringNotEquals": {"s3:x-amz-server-side-encryption": "aws:kms"}}
                if require_kms
                else {"Null": {"s3:x-amz-server-side-encryption": "true"}}
            ),
        },
        {
            "Sid": "DenyPublicAclGrants",
            "Effect": "Deny",
            "Principal": "*",
            "Action": "s3:PutObject*",
            "Resource": object_arn,
            "Condition": {
                "StringEqualsIfExists": {
                    "s3:x-amz-acl": [
                        "public-read",
                        "public-read-write",
                        "authenticated-read",
                    ]
                }
            },
        },
    ]
    if require_kms and kms_key_arn:
        statements.append(
            {
                "Sid": "DenyWrongKmsKey",
                "Effect": "Deny",
                "Principal": "*",
                "Action": "s3:PutObject",
                "Resource": object_arn,
                "Condition": {
                    "StringNotEquals": {
                        "s3:x-amz-server-side-encryption-aws-kms-key-id": kms_key_arn
                    }
                },
            }
        )
    return {"Version": "2012-10-17", "Statement": statements}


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
        kms_key_id: str | None = None,
        addressing_style: str | None = None,
    ) -> None:
        if not isinstance(bucket, str) or not bucket.strip() or "/" in bucket:
            raise ArtifactStoreError("AI_EARN_S3_BUCKET must be a valid non-empty bucket name.")
        self._bucket = bucket.strip()
        self._prefix_parts = _validate_namespace(prefix) if prefix else ()
        self._sse = server_side_encryption
        self._kms_key_id = kms_key_id.strip() if isinstance(kms_key_id, str) and kms_key_id.strip() else None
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

    def ref_for(self, owner_id: str, namespace: str, filename: str) -> str:
        owner_prefix = self._owner_prefix(owner_id)
        ns_parts = _validate_namespace(namespace)
        safe_file = _validate_segment(filename, label="filename")
        rel_key = "/".join((*ns_parts, safe_file)) if ns_parts else safe_file
        return f"s3://{self._bucket}/{owner_prefix}{rel_key}"

    def _put_object_kwargs(
        self, owner_id: str, namespace: str, filename: str, data: bytes
    ) -> dict[str, Any]:
        key = self._resolve_owner_key(
            owner_id, self.ref_for(owner_id, namespace, filename)
        )
        safe_file = _validate_segment(filename, label="filename")
        content_type = mimetypes.guess_type(safe_file)[0] or "application/octet-stream"
        put_kwargs: dict[str, Any] = {
            "Bucket": self._bucket,
            "Key": key,
            "Body": bytes(data),
            "ContentType": content_type,
        }
        if self._sse:
            put_kwargs["ServerSideEncryption"] = self._sse
            if self._sse == "aws:kms" and self._kms_key_id:
                put_kwargs["SSEKMSKeyId"] = self._kms_key_id
        return put_kwargs

    @staticmethod
    def _is_conditional_write_conflict(exc: Exception) -> bool:
        response = getattr(exc, "response", None)
        if not isinstance(response, dict):
            return False
        error = response.get("Error")
        metadata = response.get("ResponseMetadata")
        code = error.get("Code") if isinstance(error, dict) else None
        status = metadata.get("HTTPStatusCode") if isinstance(metadata, dict) else None
        return code in {"PreconditionFailed", "ConditionalRequestConflict", "412", "409"} or status in {409, 412}

    def put_bytes(self, owner_id: str, namespace: str, filename: str, data: bytes) -> str:
        put_kwargs = self._put_object_kwargs(owner_id, namespace, filename, data)
        try:
            self._client.put_object(**put_kwargs)
        except Exception as exc:
            raise ArtifactStoreError("Failed to persist artifact to S3.") from exc
        return f"s3://{self._bucket}/{put_kwargs['Key']}"

    def put_bytes_if_absent(self, owner_id: str, namespace: str, filename: str, data: bytes) -> bool:
        """Use S3's conditional create so retries cannot overwrite an existing object."""
        put_kwargs = self._put_object_kwargs(owner_id, namespace, filename, data)
        put_kwargs["IfNoneMatch"] = "*"
        try:
            self._client.put_object(**put_kwargs)
        except Exception as exc:
            if self._is_conditional_write_conflict(exc):
                return False
            # Do not fall back to an unconditional PUT if an endpoint/SDK does
            # not support conditional writes; fail closed for write-once jobs.
            raise ArtifactStoreError("Failed to persist a write-once artifact to S3.") from exc
        return True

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

    def verify_bucket_security(
        self,
        *,
        require_versioning: bool = True,
        require_public_access_block: bool = True,
        require_encryption: bool = True,
        require_tls_policy: bool = True,
    ) -> dict[str, Any]:
        """Verify private S3 bucket security controls (PublicAccessBlock, SSE, versioning, TLS policy)."""
        issues: list[str] = []
        pab_ok = False
        versioning_status = "Unknown"
        sse_algorithms: list[str] = []
        tls_policy_ok = False

        if require_public_access_block:
            try:
                pab = self._client.get_public_access_block(Bucket=self._bucket)
                cfg = pab.get("PublicAccessBlockConfiguration") or {}
                pab_ok = all(
                    bool(cfg.get(flag))
                    for flag in (
                        "BlockPublicAcls",
                        "IgnorePublicAcls",
                        "BlockPublicPolicy",
                        "RestrictPublicBuckets",
                    )
                )
                if not pab_ok:
                    issues.append("S3 PublicAccessBlock is incomplete; all 4 block/restrict flags must be True.")
            except Exception:
                issues.append("S3 PublicAccessBlock configuration is missing or unreadable.")

        if require_versioning:
            try:
                ver = self._client.get_bucket_versioning(Bucket=self._bucket)
                versioning_status = str(ver.get("Status") or "Disabled")
                if versioning_status != "Enabled":
                    issues.append(f"S3 bucket versioning is '{versioning_status}'; expected 'Enabled'.")
            except Exception:
                issues.append("S3 bucket versioning configuration is missing or unreadable.")

        if require_encryption:
            try:
                enc = self._client.get_bucket_encryption(Bucket=self._bucket)
                rules = (enc.get("ServerSideEncryptionConfiguration") or {}).get("Rules") or []
                for rule in rules:
                    algo = ((rule.get("ApplyServerSideEncryptionByDefault") or {}).get("SSEAlgorithm"))
                    if algo:
                        sse_algorithms.append(str(algo))
                if not any(a in {"AES256", "aws:kms"} for a in sse_algorithms):
                    issues.append("S3 default bucket encryption (AES256 or aws:kms) is not enabled.")
            except Exception:
                issues.append("S3 default bucket encryption is missing or unreadable.")

        if require_tls_policy:
            try:
                pol_resp = self._client.get_bucket_policy(Bucket=self._bucket)
                raw_pol = pol_resp.get("Policy", "")
                pol_doc = json.loads(raw_pol) if isinstance(raw_pol, str) else dict(raw_pol)
                for stmt in pol_doc.get("Statement") or []:
                    if not isinstance(stmt, dict):
                        continue
                    cond = stmt.get("Condition") or {}
                    secure_cond = (cond.get("Bool") or {}).get("aws:SecureTransport")
                    if str(stmt.get("Effect", "")).lower() == "deny" and str(secure_cond).lower() == "false":
                        tls_policy_ok = True
                        break
                if not tls_policy_ok:
                    issues.append("S3 bucket policy is missing Deny statement for aws:SecureTransport=false.")
            except Exception:
                issues.append("S3 bucket TLS-only policy is missing or unreadable.")

        return {
            "ok": not issues,
            "bucket": self._bucket,
            "public_access_block_ok": pab_ok,
            "versioning_status": versioning_status,
            "sse_algorithms": sse_algorithms,
            "tls_policy_ok": tls_policy_ok,
            "issues": issues,
        }
