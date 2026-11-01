#!/usr/bin/env python3
"""
OmniCut Local-to-S3 Storage Migration Utility.
Transfers local media assets (raw uploads, proxies, thumbnails, waveforms, rendered exports)
to cloud S3-compatible object storage (AWS S3, Cloudflare R2, MinIO) with verification.
"""

import os
import sys
import argparse
import hashlib
import logging
from typing import Dict, Any, List

import boto3
from botocore.config import Config

from apps.api.src.core.config import settings

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger("omnicut.migrate_storage")


def calculate_sha256(filepath: str) -> str:
    h = hashlib.sha256()
    with open(filepath, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


class StorageMigrator:
    def __init__(self, dry_run: bool = False):
        self.dry_run = dry_run
        self.source_dir = os.path.realpath(settings.LOCAL_STORAGE_DIR)
        self.bucket = settings.S3_BUCKET_NAME
        
        self.s3_client = boto3.client(
            "s3",
            endpoint_url=settings.S3_ENDPOINT_URL if settings.S3_ENDPOINT_URL else None,
            aws_access_key_id=settings.S3_ACCESS_KEY,
            aws_secret_access_key=settings.S3_SECRET_KEY,
            region_name=settings.S3_REGION,
            config=Config(signature_version="s3v4", s3={"addressing_style": "path"})
        )

    def verify_s3_connection(self) -> bool:
        try:
            self.s3_client.head_bucket(Bucket=self.bucket)
            logger.info(f"Connected to S3 bucket '{self.bucket}'.")
            return True
        except Exception as e:
            logger.error(f"Failed to connect to S3 bucket '{self.bucket}': {e}")
            return False

    def scan_local_files(self) -> List[Dict[str, Any]]:
        if not os.path.isdir(self.source_dir):
            logger.warning(f"Local storage directory does not exist: {self.source_dir}")
            return []

        files = []
        for root, _, filenames in os.walk(self.source_dir):
            for fname in filenames:
                if fname.startswith("."):
                    continue
                abs_path = os.path.join(root, fname)
                rel_path = os.path.relpath(abs_path, self.source_dir).replace("\\", "/")
                files.append({
                    "abs_path": abs_path,
                    "key": rel_path,
                    "size_bytes": os.path.getsize(abs_path),
                })
        return files

    def migrate(self) -> Dict[str, Any]:
        logger.info(f"Starting storage migration from '{self.source_dir}' to s3://{self.bucket}/")
        if self.dry_run:
            logger.info("[DRY RUN MODE] No files will be modified or uploaded.")

        if not self.dry_run and not self.verify_s3_connection():
            return {"status": "failed", "error": "S3 connection failed"}

        files = self.scan_local_files()
        logger.info(f"Found {len(files)} local files to evaluate.")

        uploaded = 0
        skipped = 0
        failed = 0
        total_bytes = 0

        for f in files:
            key = f["key"]
            abs_path = f["abs_path"]
            size = f["size_bytes"]

            if self.dry_run:
                logger.info(f"Would upload: {key} ({size / (1024*1024):.2f} MB)")
                uploaded += 1
                total_bytes += size
                continue

            # Check if object already exists in S3 with identical size
            try:
                head = self.s3_client.head_object(Bucket=self.bucket, Key=key)
                if head.get("ContentLength") == size:
                    logger.debug(f"Skipping already uploaded object: {key}")
                    skipped += 1
                    continue
            except Exception:
                pass

            try:
                logger.info(f"Uploading {key} ({size / (1024*1024):.2f} MB)...")
                self.s3_client.upload_file(abs_path, self.bucket, key)
                uploaded += 1
                total_bytes += size
            except Exception as e:
                logger.error(f"Failed to upload {key}: {e}")
                failed += 1

        summary = {
            "total_files_scanned": len(files),
            "uploaded": uploaded,
            "skipped": skipped,
            "failed": failed,
            "total_transferred_mb": round(total_bytes / (1024 * 1024), 2),
            "dry_run": self.dry_run
        }
        logger.info(f"Migration completed: {summary}")
        return summary


def main():
    parser = argparse.ArgumentParser(description="OmniCut Local-to-S3 Storage Migration Tool")
    parser.add_argument("--dry-run", action="store_true", help="Simulate migration without uploading")
    args = parser.parse_args()

    migrator = StorageMigrator(dry_run=args.dry_run)
    res = migrator.migrate()
    sys.exit(0 if res.get("failed", 0) == 0 else 1)


if __name__ == "__main__":
    main()

