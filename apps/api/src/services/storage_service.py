import asyncio
import os
import shutil
import logging
import threading
from abc import ABC, abstractmethod
from typing import Dict, Any, Optional
import boto3
from botocore.config import Config
from botocore.exceptions import ClientError
from apps.api.src.core.config import settings

logger = logging.getLogger(__name__)


class StorageUnavailableError(RuntimeError):
    """Object storage is configured but cannot be used. Never downgraded to local disk silently."""


class BaseStorageService(ABC):
    @abstractmethod
    async def generate_upload_url(self, key: str, content_type: str, expires_in: int = 3600) -> Dict[str, Any]:
        """Generate a presigned upload URL or endpoint for direct client upload."""
        pass

    @abstractmethod
    async def get_download_url(self, key: str, expires_in: int = 3600) -> str:
        """Generate a presigned or public download URL for an asset."""
        pass

    @abstractmethod
    async def save_file_bytes(self, key: str, data: bytes, content_type: Optional[str] = None) -> str:
        """Save raw bytes directly to storage."""
        pass

    @abstractmethod
    async def save_local_file(self, key: str, local_file_path: str, content_type: Optional[str] = None) -> str:
        """Upload a file from local disk to object storage."""
        pass

    @abstractmethod
    async def download_to_file(self, key: str, destination_path: str) -> str:
        """Download an object from storage to local disk."""
        pass

    async def is_healthy(self) -> bool:
        """True when the backing store can be reached. Local disk is always reachable."""
        return True

    async def ensure_ready(self) -> None:
        """One-time setup run at startup (e.g. creating a missing bucket). Never on the request path."""
        return None

    @abstractmethod
    async def file_exists(self, key: str) -> bool:
        """Check if an object exists."""
        pass

    @abstractmethod
    async def delete_file(self, key: str) -> bool:
        """Delete an object from storage."""
        pass


class S3StorageService(BaseStorageService):
    def __init__(self):
        self.bucket = settings.S3_BUCKET_NAME
        self.endpoint_url = settings.S3_ENDPOINT_URL
        self.client = boto3.client(
            "s3",
            endpoint_url=self.endpoint_url if self.endpoint_url else None,
            aws_access_key_id=settings.S3_ACCESS_KEY,
            aws_secret_access_key=settings.S3_SECRET_KEY,
            region_name=settings.S3_REGION,
            config=Config(signature_version="s3v4", s3={"addressing_style": "path"})
        )

    async def ensure_ready(self) -> None:
        """Creates the bucket if it is genuinely missing. Runs once at startup, in a thread."""
        await asyncio.to_thread(self._ensure_bucket_exists)

    def _ensure_bucket_exists(self) -> None:
        try:
            self.client.head_bucket(Bucket=self.bucket)
            return
        except ClientError as e:
            error = e.response.get("Error", {})
            http_status = e.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
            missing = http_status == 404 or str(error.get("Code")) in ("404", "NoSuchBucket", "NotFound")
            if not missing:
                # 403 and provider errors usually mean the bucket exists or storage is struggling.
                logger.warning(f"Could not verify S3 bucket {self.bucket} (HTTP {http_status}); not creating it")
                return
        except Exception as e:
            logger.warning(f"Could not reach object storage to verify bucket {self.bucket}: {type(e).__name__}")
            return

        try:
            self.client.create_bucket(Bucket=self.bucket)
            logger.info(f"Created S3 bucket: {self.bucket}")
        except Exception as e:
            logger.warning(f"Could not create S3 bucket {self.bucket}: {type(e).__name__}")

    async def generate_upload_url(self, key: str, content_type: str, expires_in: int = 3600) -> Dict[str, Any]:
        url = self.client.generate_presigned_url(
            ClientMethod="put_object",
            Params={
                "Bucket": self.bucket,
                "Key": key,
                "ContentType": content_type
            },
            ExpiresIn=expires_in
        )
        return {"upload_url": url, "method": "PUT", "key": key}

    async def get_download_url(self, key: str, expires_in: int = 3600) -> str:
        return self.client.generate_presigned_url(
            ClientMethod="get_object",
            Params={"Bucket": self.bucket, "Key": key},
            ExpiresIn=expires_in
        )

    async def save_file_bytes(self, key: str, data: bytes, content_type: Optional[str] = None) -> str:
        params: Dict[str, Any] = {"Bucket": self.bucket, "Key": key, "Body": data}
        if content_type:
            params["ContentType"] = content_type
        await asyncio.to_thread(self.client.put_object, **params)
        return key

    async def save_local_file(self, key: str, local_file_path: str, content_type: Optional[str] = None) -> str:
        extra_args = {}
        if content_type:
            extra_args["ContentType"] = content_type
        await asyncio.to_thread(
            self.client.upload_file, local_file_path, self.bucket, key, ExtraArgs=extra_args or None
        )
        return key

    async def download_to_file(self, key: str, destination_path: str) -> str:
        os.makedirs(os.path.dirname(destination_path), exist_ok=True)
        await asyncio.to_thread(self.client.download_file, self.bucket, key, destination_path)
        return destination_path

    async def is_healthy(self) -> bool:
        try:
            await asyncio.to_thread(self.client.head_bucket, Bucket=self.bucket)
            return True
        except Exception as e:
            logger.error(f"Object storage health check failed: {type(e).__name__}")
            return False

    async def file_exists(self, key: str) -> bool:
        """False only when the object is genuinely not there. A failed check is an error, not "missing"."""
        try:
            await asyncio.to_thread(self.client.head_object, Bucket=self.bucket, Key=key)
            return True
        except ClientError as e:
            code = str(e.response.get("Error", {}).get("Code"))
            http_status = e.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
            if http_status == 404 or code in ("404", "NoSuchKey", "NotFound"):
                return False
            logger.error(f"Could not check whether an object exists (HTTP {http_status}, {code})")
            raise StorageUnavailableError("Object storage could not be checked") from e
        except Exception as e:
            logger.error(f"Could not check whether an object exists ({type(e).__name__})")
            raise StorageUnavailableError("Object storage could not be checked") from e

    async def delete_file(self, key: str) -> bool:
        try:
            await asyncio.to_thread(self.client.delete_object, Bucket=self.bucket, Key=key)
            return True
        except Exception as e:
            logger.warning(f"Could not delete S3 object {key}: {e}")
            return False


class LocalStorageService(BaseStorageService):
    """Local disk storage adapter for instant development and offline fallback."""
    def __init__(self, base_dir: str = settings.LOCAL_STORAGE_DIR):
        self.base_dir = base_dir
        os.makedirs(self.base_dir, exist_ok=True)

    def _get_abs_path(self, key: str) -> str:
        canonical_base = os.path.realpath(self.base_dir)
        # Normalize and remove leading separators
        clean_key = os.path.normpath(key).lstrip("/\\")
        candidate_path = os.path.abspath(os.path.join(canonical_base, clean_key))
        # Verify boundary
        if not candidate_path.startswith(canonical_base + os.sep) and candidate_path != canonical_base:
            raise ValueError(f"Security error: Path traversal attempt detected for key '{key}'")
        return candidate_path

    async def generate_upload_url(self, key: str, content_type: str, expires_in: int = 3600) -> Dict[str, Any]:
        # Return internal upload endpoint
        return {
            "upload_url": f"/api/v1/assets/upload-direct?key={key}",
            "method": "POST",
            "key": key
        }

    async def get_download_url(self, key: str, expires_in: int = 3600) -> str:
        return f"/api/v1/assets/stream?key={key}"

    async def save_file_bytes(self, key: str, data: bytes, content_type: Optional[str] = None) -> str:
        path = self._get_abs_path(key)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)
        return key

    async def save_local_file(self, key: str, local_file_path: str, content_type: Optional[str] = None) -> str:
        dest_path = self._get_abs_path(key)
        os.makedirs(os.path.dirname(dest_path), exist_ok=True)
        shutil.copy2(local_file_path, dest_path)
        return key

    async def download_to_file(self, key: str, destination_path: str) -> str:
        src_path = self._get_abs_path(key)
        os.makedirs(os.path.dirname(destination_path), exist_ok=True)
        shutil.copy2(src_path, destination_path)
        return destination_path

    async def file_exists(self, key: str) -> bool:
        return os.path.isfile(self._get_abs_path(key))

    async def delete_file(self, key: str) -> bool:
        path = self._get_abs_path(key)
        if os.path.exists(path):
            try:
                os.remove(path)
                return True
            except OSError as e:
                logger.warning(f"Could not delete local file {path}: {e}")
                return False
        return False


_s3_cache: Optional[tuple] = None  # (settings key, service)
_s3_lock = threading.Lock()


def _s3_settings_key() -> tuple:
    return (
        settings.S3_ENDPOINT_URL,
        settings.S3_BUCKET_NAME,
        settings.S3_ACCESS_KEY,
        settings.S3_SECRET_KEY,
        settings.S3_REGION,
    )


def reset_storage_cache() -> None:
    """Forgets the cached S3 client (used by tests and after configuration changes)."""
    global _s3_cache
    with _s3_lock:
        _s3_cache = None


def get_storage_service() -> BaseStorageService:
    if settings.USE_LOCAL_STORAGE_FALLBACK:
        return LocalStorageService()

    global _s3_cache
    key = _s3_settings_key()
    with _s3_lock:
        # One boto3 client per process (clients are thread-safe). Rebuilt only if the settings change.
        if _s3_cache is not None and _s3_cache[0] == key:
            return _s3_cache[1]
        try:
            service = S3StorageService()
        except Exception as e:
            # Do NOT fall back to local disk: on a hosted container that disk is wiped on every
            # redeploy, so uploads would appear to work and then vanish. Fail visibly instead.
            # Only the exception type is logged; the message can contain endpoint details.
            logger.critical(
                f"Object storage could not be initialised ({type(e).__name__}). "
                "Check S3_ENDPOINT_URL, S3_REGION and the S3 credentials."
            )
            raise StorageUnavailableError("Object storage is unavailable") from e
        _s3_cache = (key, service)
        return service
