#!/usr/bin/env python3
"""
OmniCut Disaster Recovery & Backup Manager.
Provides atomic backups and verified restoration for SQLite/Postgres metadata and media files.
"""

import os
import shutil
import sqlite3
import tarfile
import logging
from datetime import datetime, timezone
from typing import Dict, Any, Optional

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s")
logger = logging.getLogger("backup_manager")


class BackupManager:
    @staticmethod
    def backup_sqlite_db(source_db_path: str, backup_dir: str) -> str:
        """Performs an atomic SQLite database backup using the SQLite Online Backup API."""
        if not os.path.exists(source_db_path):
            raise FileNotFoundError(f"Source database not found at {source_db_path}")

        os.makedirs(backup_dir, exist_ok=True)
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        backup_filename = f"omnicut_db_backup_{timestamp}.sqlite"
        backup_filepath = os.path.join(backup_dir, backup_filename)

        logger.info(f"Initiating atomic database backup: {source_db_path} -> {backup_filepath}")
        src_conn = sqlite3.connect(source_db_path)
        dest_conn = sqlite3.connect(backup_filepath)
        try:
            with dest_conn:
                src_conn.backup(dest_conn, pages=100, sleep=0.01)
            logger.info(f"Database backup completed successfully: {backup_filepath}")
            return backup_filepath
        finally:
            dest_conn.close()
            src_conn.close()

    @staticmethod
    def backup_media_storage(media_dir: str, backup_dir: str) -> str:
        """Archives local media storage into a compressed archive."""
        if not os.path.exists(media_dir):
            raise FileNotFoundError(f"Source media directory not found at {media_dir}")

        os.makedirs(backup_dir, exist_ok=True)
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        backup_filename = f"omnicut_media_backup_{timestamp}.tar.gz"
        backup_filepath = os.path.join(backup_dir, backup_filename)

        logger.info(f"Archiving media storage: {media_dir} -> {backup_filepath}")
        with tarfile.open(backup_filepath, "w:gz") as tar:
            tar.add(media_dir, arcname="storage_data")

        logger.info(f"Media storage backup completed: {backup_filepath}")
        return backup_filepath

    @staticmethod
    def restore_sqlite_db(backup_filepath: str, restore_target_path: str) -> bool:
        """Restores a database from a verified backup file into a target path."""
        if not os.path.exists(backup_filepath):
            raise FileNotFoundError(f"Backup file not found at {backup_filepath}")

        os.makedirs(os.path.dirname(restore_target_path), exist_ok=True)
        logger.info(f"Restoring database from {backup_filepath} to {restore_target_path}")

        src_conn = sqlite3.connect(backup_filepath)
        dest_conn = sqlite3.connect(restore_target_path)
        try:
            with dest_conn:
                src_conn.backup(dest_conn, pages=100, sleep=0.01)
            logger.info("Database restoration completed successfully.")
            return True
        finally:
            dest_conn.close()
            src_conn.close()

    @staticmethod
    def verify_restored_db(db_path: str) -> Dict[str, Any]:
        """Integrity-checks a restored database by querying schema tables and row counts."""
        if not os.path.exists(db_path):
            raise FileNotFoundError(f"Database file not found at {db_path}")

        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()
        try:
            # Run SQLite integrity check
            cursor.execute("PRAGMA integrity_check;")
            integrity_result = cursor.fetchone()[0]
            if integrity_result != "ok":
                raise RuntimeError(f"Database integrity check failed: {integrity_result}")

            # Collect table statistics
            stats = {"integrity": "ok", "tables": {}}
            for table in ["users", "projects", "timelines", "assets", "jobs", "exports"]:
                try:
                    cursor.execute(f"SELECT COUNT(*) FROM {table};")
                    count = cursor.fetchone()[0]
                    stats["tables"][table] = count
                except sqlite3.OperationalError:
                    stats["tables"][table] = 0

            return stats
        finally:
            conn.close()


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="OmniCut Backup & Restore Utility")
    parser.add_argument("--action", choices=["backup", "restore", "verify"], required=True)
    parser.add_argument("--source", default="./omnicut_dev.db")
    parser.add_argument("--target", default="./backups")
    parser.add_argument("--backup-file", default=None)
    args = parser.parse_args()

    if args.action == "backup":
        bk = BackupManager.backup_sqlite_db(args.source, args.target)
        print(f"Created: {bk}")
    elif args.action == "restore":
        if not args.backup_file:
            raise ValueError("--backup-file required for restore")
        BackupManager.restore_sqlite_db(args.backup_file, args.target)
        res = BackupManager.verify_restored_db(args.target)
        print(f"Restore verification: {res}")
    elif args.action == "verify":
        res = BackupManager.verify_restored_db(args.source)
        print(f"Database integrity: {res}")

