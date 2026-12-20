import sqlite3

from scripts import backup


def test_backup_and_restore_preserves_sqlite_and_duckdb(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    sqlite_path = data_dir / "geoagent.db"
    spatial_dir = data_dir / "spatial"
    spatial_dir.mkdir()

    monkeypatch.setenv("GEOAGENT_DATA_DIR", str(data_dir))
    monkeypatch.setenv("GEOAGENT_DB_PATH", str(sqlite_path))
    monkeypatch.setenv("GEOAGENT_BACKUP_DIR", str(tmp_path / "backups"))

    with sqlite3.connect(sqlite_path) as conn:
        conn.execute("CREATE TABLE sample (id INTEGER, name TEXT)")
        conn.execute("INSERT INTO sample VALUES (1, 'Pune')")
        conn.commit()

    duckdb_path = spatial_dir / "default.duckdb"
    duckdb = __import__("duckdb")
    with duckdb.connect(str(duckdb_path)) as conn:
        conn.execute("CREATE TABLE places (name VARCHAR, geom VARCHAR)")
        conn.execute("INSERT INTO places VALUES ('Pune', 'POINT(73.8567 18.5204)')")

    archive = backup.create_backup(tmp_path / "snapshot.tar.gz")

    sqlite_path.unlink()
    duckdb_path.unlink()
    restore_dir = tmp_path / "restored"
    backup.restore_backup(archive, restore_dir)

    with sqlite3.connect(restore_dir / "geoagent.db") as conn:
        assert conn.execute("SELECT name FROM sample").fetchone()[0] == "Pune"
    assert (restore_dir / "spatial" / "default.duckdb").is_file()
