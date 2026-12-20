"""Create and restore consistent GeoAgent data snapshots."""

from __future__ import annotations

import argparse
import gc
import json
import shutil
import sqlite3
import tarfile
import time
from datetime import datetime, timezone
from pathlib import Path


def data_dir() -> Path:
    import os
    from geoagent.core import config

    override = os.getenv("GEOAGENT_DATA_DIR")
    return Path(override) if override else config.DATA_DIR


def sqlite_db_path() -> Path:
    import os

    override = os.getenv("GEOAGENT_DB_PATH")
    if override:
        return Path(override)
    return data_dir() / "geoagent.db"


def backup_dir() -> Path:
    import os

    override = os.getenv("GEOAGENT_BACKUP_DIR")
    if override:
        return Path(override)
    return data_dir().parent / "backups"


def _copy_sqlite(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    if not source.exists():
        destination.write_bytes(b"")
        return
    src = sqlite3.connect(str(source))
    dst = sqlite3.connect(str(destination))
    try:
        src.backup(dst)
        dst.commit()
    finally:
        dst.close()
        src.close()


def _remove_tree(path: Path) -> None:
    gc.collect()
    for _ in range(5):
        try:
            shutil.rmtree(path)
            return
        except PermissionError:
            time.sleep(0.1)
    shutil.rmtree(path)


def _copy_duckdb_files(source_dir: Path, destination_dir: Path) -> list[str]:
    destination_dir.mkdir(parents=True, exist_ok=True)
    copied: list[str] = []
    for source in sorted(source_dir.rglob("*.duckdb")):
        import duckdb

        with duckdb.connect(str(source)) as conn:
            conn.execute("CHECKPOINT")
        rel = source.relative_to(source_dir)
        target = destination_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
        copied.append(rel.as_posix())
    return copied


def create_backup(destination: Path | None = None) -> Path:
    source = data_dir()
    source.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    target_dir = backup_dir()
    target_dir.mkdir(parents=True, exist_ok=True)
    target = destination or target_dir / f"geoagent-{stamp}.tar.gz"
    target.parent.mkdir(parents=True, exist_ok=True)

    staging = target_dir / ".snapshot"
    if staging.exists():
        _remove_tree(staging)
    staging.mkdir(parents=True)
    _copy_sqlite(sqlite_db_path(), staging / "geoagent.db")

    duck_files = _copy_duckdb_files(source / "spatial", staging / "spatial")
    for relative in ("layers", "staging", "exports", "chroma"):
        source_path = source / relative
        if source_path.exists():
            shutil.copytree(source_path, staging / relative, dirs_exist_ok=True)

    manifest = {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "sqlite": "geoagent.db",
        "duckdb": duck_files,
    }
    (staging / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    with tarfile.open(target, "w:gz") as archive:
        for path in sorted(staging.rglob("*")):
            if path.is_file():
                archive.add(path, arcname=path.relative_to(staging).as_posix())
    _remove_tree(staging)
    return target


def restore_backup(archive_path: Path, destination: Path | None = None) -> Path:
    archive_path = Path(archive_path)
    if not archive_path.is_file():
        raise FileNotFoundError(f"Backup not found: {archive_path}")
    target = destination or data_dir()
    target.mkdir(parents=True, exist_ok=True)

    staging = target.parent / f".restore-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}"
    if staging.exists():
        _remove_tree(staging)
    staging.mkdir(parents=True)
    with tarfile.open(archive_path, "r:gz") as archive:
        for member in archive.getmembers():
            if Path(member.name).is_absolute() or ".." in Path(member.name).parts:
                raise ValueError(f"Unsafe path in backup: {member.name}")
        archive.extractall(staging)

    manifest_path = staging / "manifest.json"
    if not manifest_path.is_file():
        raise ValueError("Backup is missing manifest.json")
    json.loads(manifest_path.read_text(encoding="utf-8"))

    shutil.copy2(staging / "geoagent.db", sqlite_db_path() if destination is None else target / "geoagent.db")
    for relative in ("spatial", "layers", "staging", "exports", "chroma"):
        source_path = staging / relative
        if source_path.exists():
            destination_path = target / relative
            if destination_path.exists():
                shutil.rmtree(destination_path)
            shutil.copytree(source_path, destination_path)
    _remove_tree(staging)
    return target


def status() -> dict:
    target = backup_dir()
    backups = sorted(target.glob("geoagent-*.tar.gz"), reverse=True) if target.exists() else []
    return {
        "data_dir": str(data_dir()),
        "backup_dir": str(target),
        "latest": str(backups[0]) if backups else None,
        "count": len(backups),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="GeoAgent backup utility")
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("now", help="Create a snapshot")
    sub.add_parser("status", help="Show snapshot status")
    restore = sub.add_parser("restore", help="Restore a snapshot")
    restore.add_argument("archive")
    restore.add_argument("--destination")
    args = parser.parse_args()

    if args.action == "now":
        print(create_backup())
    elif args.action == "status":
        print(json.dumps(status(), indent=2))
    else:
        destination = Path(args.destination) if args.destination else None
        print(restore_backup(Path(args.archive), destination))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
