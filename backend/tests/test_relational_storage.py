from pathlib import Path
import uuid
import unittest
from unittest import mock

import storage


class Result:
    def __init__(self, rows):
        self.rows = rows

    def fetchall(self):
        return self.rows

    def fetchone(self):
        return self.rows[0] if self.rows else None


class MaterialReadConnection:
    def __enter__(self):
        return self

    def __exit__(self, exception_type, exception, traceback):
        return False

    def execute(self, query, parameters=None):
        if "WHERE key = %s" in query:
            return Result([("true",)])
        if "FROM app_materials" in query:
            return Result([
                (
                    "ITEM1", "ITEM1", None, None, "Supplier", None, None,
                    None, None, None, None, None, False,
                    ["i", "sup", "r", "h", "al", "u", "ex", "w", "packing", "legacy"],
                ),
                (
                    "ITEM2", "ITEM2", None, None, None, None, None,
                    None, None, None, None, None, False,
                    ["i", "h", "al", "u", "ex", "w"],
                ),
            ])
        if "FROM app_material_aliases" in query:
            return Result([("ITEM1", 0, "ALT1")])
        if "FROM app_material_substances" in query:
            return Result([("ITEM1", "cu", "d", "Copper")])
        if "FROM app_material_missing_data" in query:
            return Result([("ITEM1", 0, "pfas")])
        if "FROM app_material_exemptions" in query:
            return Result([("ITEM1", 0, "7(a)")])
        if "FROM app_material_notes" in query:
            return Result([("ITEM1", 0, "reviewed")])
        if "FROM app_material_attributes" in query:
            return Result([("ITEM1", "legacy", {"source": "import"})])
        if "FROM app_metadata" in query:
            return Result([
                ("rcd_db:v", "1"),
                ("rcd_db:src", '"legacy.csv"'),
                ("rcd_db:rows", "1"),
            ])
        raise AssertionError(f"Unexpected query: {query}")


class RelationalStorageTests(unittest.TestCase):
    def test_material_read_rebuilds_child_tables_and_empty_collections(self):
        with mock.patch(
            "storage._connect", return_value=MaterialReadConnection()
        ):
            database = storage.read_json("rcd_material_db.json")

        self.assertEqual(
            database,
            {
                "v": 1,
                "src": "legacy.csv",
                "rows": 1,
                "items": {
                    "ITEM1": {
                        "i": "ITEM1",
                        "sup": "Supplier",
                        "r": None,
                        "h": {"cu": ["d", "Copper"]},
                        "al": ["ALT1"],
                        "u": ["pfas"],
                        "ex": ["7(a)"],
                        "w": ["reviewed"],
                        "packing": False,
                        "legacy": {"source": "import"},
                    },
                    "ITEM2": {
                        "i": "ITEM2",
                        "h": {},
                        "al": [],
                        "u": [],
                        "ex": [],
                        "w": [],
                    },
                },
            },
        )

    @unittest.skipUnless(
        storage.postgres_enabled(), "PostgreSQL is not configured."
    )
    def test_initialize_migrates_legacy_substance_details_column(self):
        schema = f"storage_migration_{uuid.uuid4().hex}"
        original_connect = storage._connect

        with original_connect() as connection:
            connection.execute(f'CREATE SCHEMA "{schema}"')

        def connect_to_test_schema():
            connection = original_connect()
            connection.execute(f'SET search_path TO "{schema}"')
            return connection

        try:
            with original_connect() as connection:
                connection.execute(f'SET search_path TO "{schema}"')
                connection.execute(
                    """
                    CREATE TABLE app_materials (
                        item_key TEXT PRIMARY KEY,
                        item TEXT,
                        description TEXT,
                        status TEXT,
                        supplier TEXT,
                        rohs TEXT,
                        declaration_date TEXT,
                        reach_version INTEGER,
                        reach_compliant BOOLEAN,
                        manual_modified TEXT,
                        updated_by TEXT,
                        duplicate_count INTEGER,
                        is_packing BOOLEAN NOT NULL DEFAULT FALSE,
                        present_fields TEXT[] NOT NULL DEFAULT '{}'
                    )
                    """
                )
                connection.execute(
                    """
                    CREATE TABLE app_material_substances (
                        material_key TEXT NOT NULL
                            REFERENCES app_materials(item_key),
                        substance_id TEXT NOT NULL,
                        details JSONB NOT NULL,
                        PRIMARY KEY (material_key, substance_id)
                    )
                    """
                )
                connection.execute(
                    """
                    CREATE TABLE app_metadata (
                        key TEXT PRIMARY KEY,
                        value TEXT NOT NULL
                    )
                    """
                )
                connection.execute(
                    """
                    INSERT INTO app_metadata (key, value)
                    VALUES ('relational_data_migrated', 'true'),
                           ('legacy_json_migrated', 'true')
                    """
                )
                connection.execute(
                    """
                    INSERT INTO app_materials (item_key)
                    VALUES ('ITEM1')
                    """
                )
                connection.execute(
                    """
                    INSERT INTO app_material_substances
                        (material_key, substance_id, details)
                    VALUES ('ITEM1', 'cu', '["legacy source", "legacy evidence"]')
                    """
                )

            with mock.patch("storage._connect", side_effect=connect_to_test_schema):
                storage.initialize(
                    data_dir=Path("/unused"),
                    seed_file=Path("/unused/seed.json"),
                    bootstrap_username="migration-test",
                    bootstrap_password_hash="test-hash",
                )

                updated_item = {
                    "i": "ITEM1",
                    "h": {"pvc": ["d", "PVC/Sb2O3 = 1"]},
                }
                storage.write_material(
                    updated_item,
                    {"items": {"ITEM1": updated_item}},
                )

            with original_connect() as connection:
                connection.execute(f'SET search_path TO "{schema}"')
                migrated = connection.execute(
                    """
                    SELECT source, evidence
                    FROM app_material_substances
                    WHERE material_key = 'ITEM1' AND substance_id = 'pvc'
                    """
                ).fetchone()

            self.assertEqual(migrated, ("d", "PVC/Sb2O3 = 1"))
        finally:
            with original_connect() as connection:
                connection.execute(f'DROP SCHEMA "{schema}" CASCADE')


if __name__ == "__main__":
    unittest.main()
