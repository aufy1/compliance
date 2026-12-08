import json
import os
from pathlib import Path


JSON_DOCUMENTS = (
    "rcd_material_db.json",
    "ppwr_material_db.json",
    "pdf_documents.json",
    "material_document_links.json",
)

PERMISSIONS = (
    "materials.read",
    "materials.write",
    "ppwr.read",
    "ppwr.write",
    "documents.read",
    "documents.write",
    "backups.read",
    "backups.manage",
    "audit.read",
    "users.manage",
    "roles.manage",
)
DEFAULT_USER_PERMISSIONS = (
    "materials.read",
    "materials.write",
    "ppwr.read",
    "ppwr.write",
    "documents.read",
    "documents.write",
    "backups.read",
    "backups.manage",
    "audit.read",
)


def effective_permissions(permissions: list[str] | None) -> list[str]:
    return [permission for permission in permissions or [] if permission in PERMISSIONS]


class StorageNotConfigured(RuntimeError):
    pass


class LastAccessManagerError(RuntimeError):
    pass


def postgres_enabled() -> bool:
    return bool(os.environ.get("PGHOST"))


def _connect():
    if not postgres_enabled():
        raise StorageNotConfigured("PostgreSQL is not configured.")

    import psycopg

    return psycopg.connect(
        host=os.environ["PGHOST"],
        port=os.environ.get("PGPORT", "5432"),
        dbname=os.environ.get("PGDATABASE", "compliance"),
        user=os.environ.get("PGUSER", "compliance"),
        password=os.environ.get("PGPASSWORD", ""),
    )


def _insert_user_permissions(connection, username: str, permissions: list[str]) -> None:
    with connection.cursor() as cursor:
        cursor.executemany(
            """
            INSERT INTO app_user_permissions (username, permission)
            VALUES (%s, %s)
            """,
            [(username, permission) for permission in permissions],
        )


def _upgrade_material_substances(connection) -> None:
    connection.execute(
        "ALTER TABLE app_material_substances ADD COLUMN IF NOT EXISTS source TEXT"
    )
    connection.execute(
        "ALTER TABLE app_material_substances ADD COLUMN IF NOT EXISTS evidence TEXT"
    )

    has_legacy_details = connection.execute(
        """
        SELECT EXISTS (
            SELECT 1
            FROM pg_attribute
            WHERE attrelid = to_regclass('app_material_substances')
              AND attname = 'details'
              AND NOT attisdropped
        )
        """
    ).fetchone()[0]
    missing_values = connection.execute(
        """
        SELECT count(*)
        FROM app_material_substances
        WHERE source IS NULL OR evidence IS NULL
        """
    ).fetchone()[0]

    if missing_values and has_legacy_details:
        malformed_values = connection.execute(
            """
            SELECT count(*)
            FROM app_material_substances
            WHERE (source IS NULL OR evidence IS NULL)
              AND CASE
                    WHEN jsonb_typeof(details::jsonb) = 'array'
                    THEN jsonb_array_length(details::jsonb) = 2
                     AND jsonb_typeof(details::jsonb -> 0) = 'string'
                     AND jsonb_typeof(details::jsonb -> 1) = 'string'
                    ELSE FALSE
                  END IS FALSE
            """
        ).fetchone()[0]
        if malformed_values:
            raise RuntimeError(
                "Cannot migrate app_material_substances: "
                f"{malformed_values} legacy rows have an unsupported details value."
            )

        connection.execute(
            """
            UPDATE app_material_substances
            SET source = COALESCE(source, details::jsonb ->> 0),
                evidence = COALESCE(evidence, details::jsonb ->> 1)
            WHERE source IS NULL OR evidence IS NULL
            """
        )

    missing_values = connection.execute(
        """
        SELECT count(*)
        FROM app_material_substances
        WHERE source IS NULL OR evidence IS NULL
        """
    ).fetchone()[0]
    if missing_values:
        raise RuntimeError(
            "Cannot initialize app_material_substances: "
            f"{missing_values} rows have no source or evidence."
        )

    if has_legacy_details:
        connection.execute(
            "ALTER TABLE app_material_substances DROP COLUMN details"
        )

    connection.execute(
        "ALTER TABLE app_material_substances ALTER COLUMN source SET NOT NULL"
    )
    connection.execute(
        "ALTER TABLE app_material_substances ALTER COLUMN evidence SET NOT NULL"
    )


def initialize(
    data_dir: Path,
    seed_file: Path,
    bootstrap_username: str | None,
    bootstrap_password_hash: str | None,
) -> None:
    statements = (
        """
        CREATE TABLE IF NOT EXISTS app_materials (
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
        """,
        """
        CREATE TABLE IF NOT EXISTS app_material_aliases (
            material_key TEXT NOT NULL REFERENCES app_materials(item_key)
                ON UPDATE CASCADE ON DELETE CASCADE,
            position INTEGER NOT NULL,
            alias TEXT NOT NULL,
            PRIMARY KEY (material_key, position)
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS app_material_substances (
            material_key TEXT NOT NULL REFERENCES app_materials(item_key)
                ON UPDATE CASCADE ON DELETE CASCADE,
            substance_id TEXT NOT NULL,
            source TEXT NOT NULL,
            evidence TEXT NOT NULL,
            PRIMARY KEY (material_key, substance_id)
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS app_material_missing_data (
            material_key TEXT NOT NULL REFERENCES app_materials(item_key)
                ON UPDATE CASCADE ON DELETE CASCADE,
            position INTEGER NOT NULL,
            field_name TEXT NOT NULL,
            PRIMARY KEY (material_key, position)
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS app_material_exemptions (
            material_key TEXT NOT NULL REFERENCES app_materials(item_key)
                ON UPDATE CASCADE ON DELETE CASCADE,
            position INTEGER NOT NULL,
            exemption TEXT NOT NULL,
            PRIMARY KEY (material_key, position)
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS app_material_notes (
            material_key TEXT NOT NULL REFERENCES app_materials(item_key)
                ON UPDATE CASCADE ON DELETE CASCADE,
            position INTEGER NOT NULL,
            note TEXT NOT NULL,
            PRIMARY KEY (material_key, position)
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS app_material_attributes (
            material_key TEXT NOT NULL REFERENCES app_materials(item_key)
                ON UPDATE CASCADE ON DELETE CASCADE,
            name TEXT NOT NULL,
            value JSONB NOT NULL,
            PRIMARY KEY (material_key, name)
        )
        """,
        """
        CREATE INDEX IF NOT EXISTS app_materials_supplier_idx
        ON app_materials (supplier)
        """,
        """
        CREATE TABLE IF NOT EXISTS app_ppwr_items (
            material_key TEXT PRIMARY KEY REFERENCES app_materials(item_key)
                ON UPDATE CASCADE ON DELETE CASCADE,
            packaging_type TEXT,
            weight DOUBLE PRECISION,
            manufacturer TEXT,
            heavy_metals_status TEXT
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS app_ppwr_stages (
            material_key TEXT NOT NULL REFERENCES app_ppwr_items(material_key)
                ON UPDATE CASCADE ON DELETE CASCADE,
            position INTEGER NOT NULL,
            stage TEXT NOT NULL,
            PRIMARY KEY (material_key, position)
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS app_ppwr_legacy_files (
            material_key TEXT NOT NULL REFERENCES app_ppwr_items(material_key)
                ON UPDATE CASCADE ON DELETE CASCADE,
            position INTEGER NOT NULL,
            document_id TEXT NOT NULL,
            name TEXT NOT NULL,
            size_bytes BIGINT NOT NULL,
            PRIMARY KEY (material_key, position)
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS app_documents (
            document_id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            size_bytes BIGINT NOT NULL,
            sha256 TEXT NOT NULL,
            document_type TEXT,
            declaration_date DATE
        )
        """,
        """
        CREATE INDEX IF NOT EXISTS app_documents_sha256_idx
        ON app_documents (sha256)
        """,
        """
        CREATE TABLE IF NOT EXISTS app_material_documents (
            material_key TEXT NOT NULL REFERENCES app_materials(item_key)
                ON UPDATE CASCADE ON DELETE CASCADE,
            document_id TEXT NOT NULL REFERENCES app_documents(document_id)
                ON DELETE CASCADE,
            position INTEGER NOT NULL,
            PRIMARY KEY (material_key, document_id),
            UNIQUE (material_key, position)
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS app_metadata (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS app_users (
            username TEXT PRIMARY KEY,
            password_hash TEXT NOT NULL,
            role_name TEXT NOT NULL DEFAULT 'admin',
            enabled BOOLEAN NOT NULL DEFAULT TRUE,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS app_user_permissions (
            username TEXT NOT NULL REFERENCES app_users(username) ON DELETE CASCADE,
            permission TEXT NOT NULL,
            PRIMARY KEY (username, permission)
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS app_roles (
            name TEXT PRIMARY KEY,
            description TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS app_role_permissions (
            role_name TEXT NOT NULL REFERENCES app_roles(name) ON DELETE CASCADE,
            permission TEXT NOT NULL,
            PRIMARY KEY (role_name, permission)
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS app_sessions (
            token_hash TEXT PRIMARY KEY,
            username TEXT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            expires_at TIMESTAMPTZ NOT NULL
        )
        """,
        """
        ALTER TABLE app_sessions
        DROP CONSTRAINT IF EXISTS app_sessions_username_fkey
        """,
        """
        CREATE INDEX IF NOT EXISTS app_sessions_expires_at_idx
        ON app_sessions (expires_at)
        """,
        """
        CREATE TABLE IF NOT EXISTS app_audit_log (
            id BIGSERIAL PRIMARY KEY,
            occurred_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            username TEXT,
            method TEXT NOT NULL,
            action TEXT NOT NULL,
            status_code INTEGER NOT NULL,
            client_ip TEXT
        )
        """,
        """
        CREATE INDEX IF NOT EXISTS app_audit_log_occurred_at_idx
        ON app_audit_log (occurred_at DESC)
        """,
    )

    with _connect() as connection:
        for statement in statements:
            connection.execute(statement)

        _upgrade_material_substances(connection)

        connection.execute(
            "ALTER TABLE app_users ADD COLUMN IF NOT EXISTS role_name TEXT"
        )
        connection.execute(
            "ALTER TABLE app_users ADD COLUMN IF NOT EXISTS enabled BOOLEAN NOT NULL DEFAULT TRUE"
        )
        connection.execute(
            """
            INSERT INTO app_roles (name, description)
            VALUES ('admin', 'Full application access'),
                   ('user', 'Configurable data access')
            ON CONFLICT (name) DO NOTHING
            """
        )
        connection.execute(
            """
            UPDATE app_users
            SET role_name = 'admin'
            WHERE role_name IS NULL
               OR NOT EXISTS (
                    SELECT 1 FROM app_roles WHERE name = app_users.role_name
               )
            """
        )
        connection.execute(
            """
            DO $$
            BEGIN
                IF NOT EXISTS (
                    SELECT 1 FROM pg_constraint
                    WHERE conname = 'app_users_role_name_fkey'
                ) THEN
                    ALTER TABLE app_users
                    ADD CONSTRAINT app_users_role_name_fkey
                    FOREIGN KEY (role_name) REFERENCES app_roles(name);
                END IF;
            END
            $$
            """
        )
        connection.execute(
            """
            INSERT INTO app_role_permissions (role_name, permission)
            SELECT 'admin', permission
            FROM unnest(%s::text[]) AS p(permission)
            ON CONFLICT DO NOTHING
            """,
            (list(PERMISSIONS),),
        )
        connection.execute(
            """
            INSERT INTO app_role_permissions (role_name, permission)
            SELECT 'user', permission
            FROM unnest(%s::text[]) AS p(permission)
            ON CONFLICT DO NOTHING
            """,
            (list(DEFAULT_USER_PERMISSIONS),),
        )
        user_permissions_migration = connection.execute(
            "SELECT value FROM app_metadata WHERE key = %s",
            ("user_permissions_migrated",),
        ).fetchone()
        if user_permissions_migration is None:
            connection.execute(
                """
                INSERT INTO app_user_permissions (username, permission)
                SELECT u.username, rp.permission
                FROM app_users u
                JOIN app_role_permissions rp ON rp.role_name = u.role_name
                WHERE rp.permission = ANY(%s::text[])
                ON CONFLICT DO NOTHING
                """,
                (list(PERMISSIONS),),
            )
            connection.execute(
                """
                INSERT INTO app_metadata (key, value)
                VALUES (%s, %s)
                ON CONFLICT (key) DO NOTHING
                """,
                ("user_permissions_migrated", "true"),
            )

        legacy_table_exists = connection.execute(
            "SELECT to_regclass('app_json') IS NOT NULL"
        ).fetchone()[0]
        migration = connection.execute(
            "SELECT value FROM app_metadata WHERE key = %s",
            ("relational_data_migrated",),
        ).fetchone()
        if migration is None:
            migration_payloads = {}
            if legacy_table_exists:
                legacy_rows = dict(
                    connection.execute(
                        "SELECT name, payload FROM app_json"
                    ).fetchall()
                )
                for name in JSON_DOCUMENTS:
                    if name in legacy_rows:
                        migration_payloads[name] = legacy_rows[name]
                        _write_json(connection, name, legacy_rows[name])

            for name in JSON_DOCUMENTS:
                path = data_dir / name
                if path.is_file() and name not in migration_payloads:
                    with path.open(encoding="utf-8") as file:
                        payload = json.load(file)
                    migration_payloads[name] = payload
                    if _read_json(connection, name) is None:
                        _write_json(
                            connection, name, payload, only_if_missing=True
                        )

            if _read_json(connection, "rcd_material_db.json") is None:
                with seed_file.open(encoding="utf-8") as file:
                    payload = json.load(file)
                migration_payloads["rcd_material_db.json"] = payload
                _write_json(
                    connection, "rcd_material_db.json", payload
                )

            for name, payload in migration_payloads.items():
                _verify_relational_payload(connection, name, payload)

            connection.execute(
                """
                INSERT INTO app_metadata (key, value)
                VALUES (%s, %s)
                ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value
                """,
                ("relational_data_migrated", "true"),
            )
            if legacy_table_exists:
                connection.execute("DROP TABLE app_json")

        legacy_migration = connection.execute(
            "SELECT value FROM app_metadata WHERE key = %s",
            ("legacy_json_migrated",),
        ).fetchone()
        if legacy_migration is None:
            connection.execute(
                """
                INSERT INTO app_metadata (key, value)
                VALUES (%s, %s)
                ON CONFLICT (key) DO NOTHING
                """,
                ("legacy_json_migrated", "true"),
            )

        user_count = connection.execute(
            "SELECT count(*) FROM app_users"
        ).fetchone()[0]
        if user_count == 0:
            if not bootstrap_username or not bootstrap_password_hash:
                raise RuntimeError(
                    "Set BOOTSTRAP_ADMIN_USERNAME and "
                    "BOOTSTRAP_ADMIN_PASSWORD before first startup."
                )
            connection.execute(
                """
                INSERT INTO app_users (username, password_hash)
                VALUES (%s, %s)
                """,
                (bootstrap_username, bootstrap_password_hash),
            )
            _insert_user_permissions(connection, bootstrap_username, list(PERMISSIONS))

        connection.execute(
            "DELETE FROM app_sessions WHERE expires_at <= now()"
        )


MATERIAL_SCALAR_FIELDS = {
    "i": "item",
    "d": "description",
    "a": "status",
    "sup": "supplier",
    "r": "rohs",
    "dt": "declaration_date",
    "rn": "reach_version",
    "rc": "reach_compliant",
    "mod": "manual_modified",
    "updatedBy": "updated_by",
    "dup": "duplicate_count",
}
MATERIAL_CHILD_FIELDS = {"al", "h", "u", "ex", "w"}
MATERIAL_COLUMNS = (
    "item_key", "item", "description", "status", "supplier", "rohs",
    "declaration_date", "reach_version", "reach_compliant", "manual_modified",
    "updated_by", "duplicate_count", "is_packing", "present_fields",
)


def _storage_item_key(value: object) -> str:
    import re

    return re.sub(r"\s+", "", str(value or "")).upper()


def _material_key_for_record(key: str, item: dict) -> str:
    normalized_key = _storage_item_key(key)
    if not normalized_key:
        raise ValueError(f"Nieprawidłowy klucz materiału: {key}.")
    return normalized_key


def _material_row(key: str, item: dict) -> tuple:
    text_fields = ("i", "d", "a", "sup", "r", "dt", "mod", "updatedBy")
    for field in text_fields:
        if field in item and item[field] is not None and not isinstance(item[field], str):
            raise ValueError(f"Nieprawidłowa wartość pola {field} dla ITEM {key}.")
    for field in ("rn", "dup"):
        if field in item and item[field] is not None and (
            type(item[field]) is not int
        ):
            raise ValueError(f"Nieprawidłowa wartość pola {field} dla ITEM {key}.")
    if "rc" in item and item["rc"] is not None and type(item["rc"]) is not bool:
        raise ValueError(f"Nieprawidłowa wartość pola rc dla ITEM {key}.")
    if "packing" in item and type(item["packing"]) is not bool:
        raise ValueError(f"Nieprawidłowa wartość pola packing dla ITEM {key}.")
    values = {column: item.get(field) for field, column in MATERIAL_SCALAR_FIELDS.items()}
    return (
        _material_key_for_record(key, item),
        values["item"],
        values["description"],
        values["status"],
        values["supplier"],
        values["rohs"],
        values["declaration_date"],
        values["reach_version"],
        values["reach_compliant"],
        values["manual_modified"],
        values["updated_by"],
        values["duplicate_count"],
        bool(item.get("packing", False)),
        list(item),
    )


def _execute_many(connection, query: str, parameters: list[tuple]) -> None:
    if not parameters:
        return
    with connection.cursor() as cursor:
        cursor.executemany(query, parameters)


def _write_material(
    connection, key: str, item: dict, replace_children: bool = True
) -> None:
    from psycopg.types.json import Jsonb

    row = _material_row(key, item)
    connection.execute(
        """
        INSERT INTO app_materials (
            item_key, item, description, status, supplier, rohs,
            declaration_date, reach_version, reach_compliant, manual_modified,
            updated_by, duplicate_count, is_packing, present_fields
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (item_key) DO UPDATE SET
            item = EXCLUDED.item,
            description = EXCLUDED.description,
            status = EXCLUDED.status,
            supplier = EXCLUDED.supplier,
            rohs = EXCLUDED.rohs,
            declaration_date = EXCLUDED.declaration_date,
            reach_version = EXCLUDED.reach_version,
            reach_compliant = EXCLUDED.reach_compliant,
            manual_modified = EXCLUDED.manual_modified,
            updated_by = EXCLUDED.updated_by,
            duplicate_count = EXCLUDED.duplicate_count,
            is_packing = EXCLUDED.is_packing,
            present_fields = EXCLUDED.present_fields
        """,
        row,
    )
    material_key = row[0]
    for field, expected_type in (
        ("al", list),
        ("h", dict),
        ("u", list),
        ("ex", list),
        ("w", list),
    ):
        if field in item and not isinstance(item[field], expected_type):
            raise ValueError(
                f"Nieprawidłowe dane pola {field} dla ITEM {material_key}."
            )
    if replace_children:
        for table in (
            "app_material_aliases",
            "app_material_substances",
            "app_material_missing_data",
            "app_material_exemptions",
            "app_material_notes",
            "app_material_attributes",
        ):
            connection.execute(
                f"DELETE FROM {table} WHERE material_key = %s", (material_key,)
            )

    for field, table, column in (
        ("al", "app_material_aliases", "alias"),
        ("u", "app_material_missing_data", "field_name"),
        ("ex", "app_material_exemptions", "exemption"),
        ("w", "app_material_notes", "note"),
    ):
        values = item.get(field)
        if isinstance(values, list):
            if any(not isinstance(value, str) for value in values):
                raise ValueError(
                    f"Nieprawidłowa lista wartości {field} dla ITEM {material_key}."
                )
            _execute_many(
                connection,
                f"""
                INSERT INTO {table} (material_key, position, {column})
                VALUES (%s, %s, %s)
                """,
                [
                    (material_key, position, value)
                    for position, value in enumerate(values)
                ],
            )

    substances = item.get("h")
    if isinstance(substances, dict):
        substance_rows = []
        for substance_id, details in substances.items():
            if (
                not isinstance(substance_id, str)
                or not isinstance(details, list)
                or len(details) != 2
                or any(not isinstance(value, str) for value in details)
            ):
                raise ValueError(
                    f"Nieprawidłowe dane substancji dla ITEM {material_key}."
                )
            substance_rows.append((material_key, substance_id, *details))
        _execute_many(
            connection,
            """
            INSERT INTO app_material_substances
                (material_key, substance_id, source, evidence)
            VALUES (%s, %s, %s, %s)
            """,
            substance_rows,
        )

    known_fields = set(MATERIAL_SCALAR_FIELDS) | MATERIAL_CHILD_FIELDS | {"packing"}
    _execute_many(
        connection,
        """
        INSERT INTO app_material_attributes (material_key, name, value)
        VALUES (%s, %s, %s)
        """,
        [
            (material_key, name, Jsonb(value))
            for name, value in item.items()
            if name not in known_fields
        ],
    )


def _replace_materials(connection, database: dict) -> None:
    items = database.get("items", {})
    keys = [_storage_item_key(key) for key in items]
    if any(not key for key in keys) or len(keys) != len(set(keys)):
        raise ValueError("Nieprawidłowy lub powtórzony klucz materiału.")
    if keys:
        connection.execute(
            "DELETE FROM app_materials WHERE NOT (item_key = ANY(%s))", (keys,)
        )
        for table in (
            "app_material_aliases",
            "app_material_substances",
            "app_material_missing_data",
            "app_material_exemptions",
            "app_material_notes",
            "app_material_attributes",
        ):
            connection.execute(
                f"DELETE FROM {table} WHERE material_key = ANY(%s)", (keys,)
            )
    else:
        connection.execute("DELETE FROM app_materials")
    for key, item in items.items():
        if not isinstance(item, dict):
            raise ValueError(f"Nieprawidłowy rekord materiału {key}.")
        _write_material(connection, key, item, replace_children=False)
    _write_material_metadata(connection, database)


def _write_material_metadata(connection, database: dict) -> None:
    fields = {key: value for key, value in database.items() if key != "items"}
    connection.execute(
        "DELETE FROM app_metadata WHERE key LIKE 'rcd_db:%'"
    )
    _execute_many(
        connection,
        "INSERT INTO app_metadata (key, value) VALUES (%s, %s)",
        [
            (f"rcd_db:{key}", json.dumps(value, ensure_ascii=False))
            for key, value in fields.items()
        ],
    )


def _read_material_database(connection) -> dict:
    rows = connection.execute(
        """
        SELECT item_key, item, description, status, supplier, rohs,
               declaration_date, reach_version, reach_compliant, manual_modified,
               updated_by, duplicate_count, is_packing, present_fields
        FROM app_materials
        """
    ).fetchall()
    items = {}
    for row in rows:
        key, *values = row
        fields = dict(zip(MATERIAL_COLUMNS[1:], values))
        present = set(fields["present_fields"] or [])
        item = {}
        for field, column in MATERIAL_SCALAR_FIELDS.items():
            if field in present:
                item[field] = fields[column]
        if "packing" in present:
            item["packing"] = fields["is_packing"]
        for field in MATERIAL_CHILD_FIELDS:
            if field in present:
                item[field] = {} if field == "h" else []
        items[key] = item

    child_queries = (
        (
            "SELECT material_key, position, alias FROM app_material_aliases ORDER BY material_key, position",
            "al",
            2,
        ),
        (
            "SELECT material_key, substance_id, source, evidence FROM app_material_substances ORDER BY material_key, substance_id",
            "h",
            2,
        ),
        (
            "SELECT material_key, position, field_name FROM app_material_missing_data ORDER BY material_key, position",
            "u",
            2,
        ),
        (
            "SELECT material_key, position, exemption FROM app_material_exemptions ORDER BY material_key, position",
            "ex",
            2,
        ),
        (
            "SELECT material_key, position, note FROM app_material_notes ORDER BY material_key, position",
            "w",
            2,
        ),
    )
    for query, field, value_index in child_queries:
        for row in connection.execute(query).fetchall():
            key = row[0]
            if key not in items:
                continue
            values = items[key].setdefault(field, {} if field == "h" else [])
            if field == "h":
                values[row[1]] = list(row[value_index:value_index + 2])
            else:
                values.append(row[value_index])

    for key, name, value in connection.execute(
        """
        SELECT material_key, name, value
        FROM app_material_attributes
        ORDER BY material_key, name
        """
    ).fetchall():
        if key in items:
            items[key][name] = value
    metadata = {
        key.removeprefix("rcd_db:"): json.loads(value)
        for key, value in connection.execute(
            """
            SELECT key, value FROM app_metadata
            WHERE key LIKE 'rcd_db:%'
            """
        ).fetchall()
    }
    return {**metadata, "items": items}


def _replace_ppwr(connection, database: dict) -> None:
    items = database.get("items", {})
    connection.execute("DELETE FROM app_ppwr_items")
    for raw_key, item in items.items():
        key = _storage_item_key(raw_key)
        connection.execute(
            """
            INSERT INTO app_ppwr_items
                (material_key, packaging_type, weight, manufacturer, heavy_metals_status)
            VALUES (%s, %s, %s, %s, %s)
            """,
            (key, item.get("t"), item.get("w"), item.get("m"), item.get("h")),
        )
        stages = item.get("s")
        if "s" in item and not isinstance(stages, list):
            raise ValueError(f"Nieprawidłowe etapy PPWR dla ITEM {key}.")
        if stages is not None:
            _execute_many(
                connection,
                """
                INSERT INTO app_ppwr_stages (material_key, position, stage)
                VALUES (%s, %s, %s)
                """,
                [(key, position, stage) for position, stage in enumerate(stages)],
            )
        legacy_files = item.get("f")
        if "f" in item and not isinstance(legacy_files, list):
            raise ValueError(f"Nieprawidłowa lista starych PDF dla ITEM {key}.")
        if legacy_files is not None:
            for position, attachment in enumerate(legacy_files):
                if (
                    not isinstance(attachment, dict)
                    or not isinstance(attachment.get("i"), str)
                    or not isinstance(attachment.get("n"), str)
                    or type(attachment.get("z")) is not int
                ):
                    raise ValueError(
                        f"Nieprawidłowy stary załącznik PPWR dla ITEM {key}."
                    )
                connection.execute(
                    """
                    INSERT INTO app_ppwr_legacy_files
                        (material_key, position, document_id, name, size_bytes)
                    VALUES (%s, %s, %s, %s, %s)
                    """,
                    (
                        key, position, attachment["i"], attachment["n"],
                        attachment["z"],
                    ),
                )


def _read_ppwr(connection) -> dict:
    items = {}
    rows = connection.execute(
        """
        SELECT material_key, packaging_type, weight, manufacturer, heavy_metals_status
        FROM app_ppwr_items
        """
    ).fetchall()
    for key, packaging_type, weight, manufacturer, metals in rows:
        items[key] = {
            "t": packaging_type,
            "w": float(weight) if weight is not None else None,
            "m": manufacturer,
            "s": [],
            "h": metals,
        }
    for key, stage in connection.execute(
        """
        SELECT material_key, stage FROM app_ppwr_stages
        ORDER BY material_key, position
        """
    ).fetchall():
        if key in items:
            items[key]["s"].append(stage)
    for key, document_id, name, size in connection.execute(
        """
        SELECT material_key, document_id, name, size_bytes
        FROM app_ppwr_legacy_files
        ORDER BY material_key, position
        """
    ).fetchall():
        if key in items:
            items[key].setdefault("f", []).append(
                {"i": document_id, "n": name, "z": size}
            )
    return {"items": items}


def _verify_relational_payload(connection, name: str, payload: dict) -> None:
    stored = _read_json(connection, name)
    if stored is None:
        raise RuntimeError(f"Relational migration did not store {name}.")
    if name == "rcd_material_db.json":
        expected = {
            **{key: value for key, value in payload.items() if key != "items"},
            "items": {
                _storage_item_key(key): item
                for key, item in payload.get("items", {}).items()
            },
        }
        if stored != expected:
            raise RuntimeError("Material database migration verification failed.")
    elif name == "ppwr_material_db.json":
        expected_items = payload.get("items", {})
        if set(stored.get("items", {})) != {
            _storage_item_key(key) for key in expected_items
        }:
            raise RuntimeError("PPWR database migration verification failed.")
        for key, item in expected_items.items():
            actual = stored["items"][_storage_item_key(key)]
            expected_values = {
                field: value
                for field, value in item.items()
                if field in {"t", "w", "m", "s", "h", "f"}
            }
            if any(actual.get(field) != value for field, value in expected_values.items()):
                raise RuntimeError("PPWR database migration verification failed.")
    elif name == "pdf_documents.json":
        expected_documents = payload.get("documents", {})
        if set(stored.get("documents", {})) != set(expected_documents):
            raise RuntimeError("PDF metadata migration verification failed.")
        for document_id, document in expected_documents.items():
            actual = stored["documents"][document_id]
            if any(
                actual.get(field) != document.get(field)
                for field in ("n", "z", "h", "type", "dt")
            ):
                raise RuntimeError("PDF metadata migration verification failed.")
    elif name == "material_document_links.json":
        expected_links = {
            _storage_item_key(key): document_ids
            for key, document_ids in payload.get("items", {}).items()
            if document_ids
        }
        if stored.get("items") != expected_links:
            raise RuntimeError("Material-document link migration verification failed.")

def _replace_documents(connection, database: dict) -> None:
    from datetime import date

    documents = database.get("documents", {})
    document_ids = list(documents)
    for document_id, document in documents.items():
        declaration_date = document.get("dt")
        connection.execute(
            """
            INSERT INTO app_documents
                (document_id, name, size_bytes, sha256, document_type, declaration_date)
            VALUES (%s, %s, %s, %s, %s, %s)
            ON CONFLICT (document_id) DO UPDATE SET
                name = EXCLUDED.name,
                size_bytes = EXCLUDED.size_bytes,
                sha256 = EXCLUDED.sha256,
                document_type = EXCLUDED.document_type,
                declaration_date = EXCLUDED.declaration_date
            """,
            (
                document_id,
                document["n"],
                document["z"],
                document["h"],
                document.get("type"),
                date.fromisoformat(declaration_date) if declaration_date else None,
            ),
        )
    if document_ids:
        connection.execute(
            "DELETE FROM app_documents WHERE NOT (document_id = ANY(%s))",
            (document_ids,),
        )
    else:
        connection.execute("DELETE FROM app_documents")


def _read_documents(connection) -> dict:
    return {
        "documents": {
            document_id: {
                "n": name,
                "z": size,
                "h": sha256,
                "type": document_type,
                "dt": declaration_date.isoformat() if declaration_date else None,
            }
            for document_id, name, size, sha256, document_type, declaration_date
            in connection.execute(
                """
                SELECT document_id, name, size_bytes, sha256,
                       document_type, declaration_date
                FROM app_documents
                """
            ).fetchall()
        }
    }


def _replace_material_document_links(connection, links: dict) -> None:
    connection.execute("DELETE FROM app_material_documents")
    for raw_key, document_ids in links.get("items", {}).items():
        key = _storage_item_key(raw_key)
        _execute_many(
            connection,
            """
            INSERT INTO app_material_documents (material_key, document_id, position)
            VALUES (%s, %s, %s)
            """,
            [
                (key, document_id, position)
                for position, document_id in enumerate(document_ids)
            ],
        )


def _read_material_document_links(connection) -> dict:
    links = {}
    for key, document_id in connection.execute(
        """
        SELECT material_key, document_id
        FROM app_material_documents
        ORDER BY material_key, position
        """
    ).fetchall():
        links.setdefault(key, []).append(document_id)
    return {"items": links}


def _read_json(connection, name: str):
    marker = _store_marker(name)
    if marker is None or connection.execute(
        "SELECT 1 FROM app_metadata WHERE key = %s", (marker,)
    ).fetchone() is None:
        return None
    if name == "rcd_material_db.json":
        return _read_material_database(connection)
    if name == "ppwr_material_db.json":
        return _read_ppwr(connection)
    if name == "pdf_documents.json":
        return _read_documents(connection)
    if name == "material_document_links.json":
        return _read_material_document_links(connection)
    return None


def _store_marker(name: str) -> str | None:
    if name not in JSON_DOCUMENTS:
        return None
    return f"relational_store:{name}"


def read_json(name: str):
    with _connect() as connection:
        return _read_json(connection, name)


def check_health() -> None:
    with _connect() as connection:
        connection.execute("SELECT 1")


def _write_json(connection, name: str, payload: dict, only_if_missing=False) -> None:
    if name not in JSON_DOCUMENTS:
        raise ValueError(f"Unknown application data store: {name}.")
    if only_if_missing and _read_json(connection, name) is not None:
        return
    if name == "rcd_material_db.json":
        _replace_materials(connection, payload)
    elif name == "ppwr_material_db.json":
        _replace_ppwr(connection, payload)
    elif name == "pdf_documents.json":
        _replace_documents(connection, payload)
    elif name == "material_document_links.json":
        _replace_material_document_links(connection, payload)
    _mark_store(connection, name)


def write_material(item: dict, metadata: dict, old_key: str | None = None) -> None:
    new_key = _storage_item_key(item.get("i"))
    with _connect() as connection:
        if old_key and _storage_item_key(old_key) != new_key:
            connection.execute(
                "UPDATE app_materials SET item_key = %s WHERE item_key = %s",
                (new_key, _storage_item_key(old_key)),
            )
        _write_material(connection, new_key, item)
        _write_material_metadata(connection, metadata)
        _mark_store(connection, "rcd_material_db.json")


def delete_material(key: str, metadata: dict) -> None:
    with _connect() as connection:
        connection.execute(
            "DELETE FROM app_materials WHERE item_key = %s",
            (_storage_item_key(key),),
        )
        _write_material_metadata(connection, metadata)
        _mark_store(connection, "rcd_material_db.json")


def _mark_store(connection, name: str) -> None:
    marker = _store_marker(name)
    if marker is not None:
        connection.execute(
            """
            INSERT INTO app_metadata (key, value)
            VALUES (%s, %s)
            ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value
            """,
            (marker, "true"),
        )


def write_json(name: str, payload: dict) -> None:
    with _connect() as connection:
        _write_json(connection, name, payload)


def create_session(token_hash: str, username: str, expires_at) -> None:
    with _connect() as connection:
        connection.execute(
            """
            INSERT INTO app_sessions (token_hash, username, expires_at)
            VALUES (%s, %s, %s)
            """,
            (token_hash, username, expires_at),
        )


def get_session_username(token_hash: str) -> str | None:
    with _connect() as connection:
        row = connection.execute(
            """
            SELECT username FROM app_sessions
            WHERE token_hash = %s AND expires_at > now()
            """,
            (token_hash,),
        ).fetchone()
        return row[0] if row else None


def get_session_identity(token_hash: str) -> dict | None:
    with _connect() as connection:
        row = connection.execute(
            """
            SELECT u.username, array_remove(
                array_agg(up.permission), NULL
            )
            FROM app_sessions s
            JOIN app_users u ON u.username = s.username AND u.enabled
            LEFT JOIN app_user_permissions up ON up.username = u.username
            WHERE s.token_hash = %s AND s.expires_at > now()
            GROUP BY u.username
            """,
            (token_hash,),
        ).fetchone()
    if not row:
        return None
    return {
        "username": row[0],
        "permissions": effective_permissions(row[1]),
    }


def delete_session(token_hash: str) -> None:
    with _connect() as connection:
        connection.execute(
            "DELETE FROM app_sessions WHERE token_hash = %s", (token_hash,)
        )


def authenticate_user(username: str) -> str | None:
    with _connect() as connection:
        row = connection.execute(
            "SELECT password_hash FROM app_users WHERE username = %s AND enabled",
            (username,),
        ).fetchone()
        return row[0] if row else None


def user_profile(username: str) -> dict | None:
    with _connect() as connection:
        row = connection.execute(
            """
            SELECT u.username, u.enabled,
                   array_remove(array_agg(up.permission), NULL)
            FROM app_users u
            LEFT JOIN app_user_permissions up ON up.username = u.username
            WHERE u.username = %s
            GROUP BY u.username, u.enabled
            """,
            (username,),
        ).fetchone()
    if not row:
        return None
    return {
        "username": row[0],
        "enabled": row[1],
        "permissions": effective_permissions(row[2]),
    }


def list_users() -> list[dict]:
    with _connect() as connection:
        rows = connection.execute(
            """
            SELECT u.username, u.enabled, u.created_at,
                   array_remove(array_agg(up.permission), NULL)
            FROM app_users u
            LEFT JOIN app_user_permissions up ON up.username = u.username
            GROUP BY u.username, u.enabled, u.created_at
            ORDER BY u.username
            """
        ).fetchall()
    return [
        {
            "username": row[0],
            "enabled": row[1],
            "createdAt": row[2].isoformat(),
            "permissions": effective_permissions(row[3]),
        }
        for row in rows
    ]


def create_user(
    username: str,
    password_hash: str,
    permissions: list[str] | None = None,
) -> bool:
    permissions = list(DEFAULT_USER_PERMISSIONS if permissions is None else permissions)
    with _connect() as connection:
        created = connection.execute(
            """
            INSERT INTO app_users (username, password_hash, role_name)
            VALUES (%s, %s, 'user')
            ON CONFLICT (username) DO NOTHING
            RETURNING username
            """,
            (username, password_hash),
        ).fetchone() is not None
        if created:
            _insert_user_permissions(connection, username, permissions)
        return created


def update_user_access(username: str, enabled: bool) -> bool:
    with _connect() as connection:
        connection.execute("SELECT pg_advisory_xact_lock(77641109)")
        user = connection.execute(
            "SELECT enabled FROM app_users WHERE username = %s FOR UPDATE",
            (username,),
        ).fetchone()
        if not user:
            return False
        manager = user[0] and _user_has_manager_permissions(connection, username)
        manager_will_remain = (
            enabled and manager
        ) or _has_other_access_manager(connection, username)
        if not manager_will_remain:
            raise LastAccessManagerError("At least one enabled access manager must remain.")
        connection.execute(
            """
            UPDATE app_users
            SET enabled = %s
            WHERE username = %s
            """,
            (enabled, username),
        )
        if not enabled:
            connection.execute(
                "DELETE FROM app_sessions WHERE username = %s", (username,)
            )
    return True


def _has_other_access_manager(connection, username: str) -> bool:
    return connection.execute(
        """
        SELECT EXISTS (
            SELECT 1
            FROM app_users u
            WHERE u.enabled AND u.username <> %s
              AND EXISTS (
                  SELECT 1 FROM app_user_permissions p
                  WHERE p.username = u.username AND p.permission = 'users.manage'
              )
              AND EXISTS (
                  SELECT 1 FROM app_user_permissions p
                  WHERE p.username = u.username AND p.permission = 'roles.manage'
              )
        )
        """,
        (username,),
    ).fetchone()[0]


def _user_has_manager_permissions(connection, username: str) -> bool:
    return connection.execute(
        """
        SELECT count(*) = 2
        FROM app_user_permissions
        WHERE username = %s
          AND permission IN ('users.manage', 'roles.manage')
        """,
        (username,),
    ).fetchone()[0]


def update_user_permissions(username: str, permissions: list[str]) -> bool:
    with _connect() as connection:
        connection.execute("SELECT pg_advisory_xact_lock(77641109)")
        user = connection.execute(
            "SELECT enabled FROM app_users WHERE username = %s FOR UPDATE",
            (username,),
        ).fetchone()
        if not user:
            return False
        retains_manager_access = (
            user[0]
            and "users.manage" in permissions
            and "roles.manage" in permissions
        )
        if (
            not retains_manager_access
            and not _has_other_access_manager(connection, username)
        ):
            raise LastAccessManagerError("At least one enabled access manager must remain.")
        connection.execute(
            "DELETE FROM app_user_permissions WHERE username = %s",
            (username,),
        )
        _insert_user_permissions(connection, username, permissions)
    return True


def set_user_password(username: str, password_hash: str) -> bool:
    with _connect() as connection:
        result = connection.execute(
            "UPDATE app_users SET password_hash = %s WHERE username = %s",
            (password_hash, username),
        )
        if result.rowcount:
            connection.execute(
                "DELETE FROM app_sessions WHERE username = %s", (username,)
            )
        return result.rowcount == 1


def delete_user(username: str) -> bool:
    with _connect() as connection:
        connection.execute("SELECT pg_advisory_xact_lock(77641109)")
        user = connection.execute(
            "SELECT enabled FROM app_users WHERE username = %s FOR UPDATE",
            (username,),
        ).fetchone()
        if not user:
            return False
        if not _has_other_access_manager(connection, username):
            raise LastAccessManagerError("At least one enabled access manager must remain.")
        connection.execute("DELETE FROM app_sessions WHERE username = %s", (username,))
        connection.execute("DELETE FROM app_users WHERE username = %s", (username,))
    return True


def update_user_password(
    username: str, password_hash: str, current_token_hash: str
) -> None:
    with _connect() as connection:
        result = connection.execute(
            "UPDATE app_users SET password_hash = %s WHERE username = %s",
            (password_hash, username),
        )
        if result.rowcount != 1:
            raise RuntimeError("Authenticated user no longer exists.")
        connection.execute(
            """
            DELETE FROM app_sessions
            WHERE username = %s AND token_hash <> %s
            """,
            (username, current_token_hash),
        )


def record_operation(
    username: str | None,
    method: str,
    action: str,
    status_code: int,
    client_ip: str | None,
) -> None:
    with _connect() as connection:
        connection.execute(
            """
            INSERT INTO app_audit_log
                (username, method, action, status_code, client_ip)
            VALUES (%s, %s, %s, %s, %s)
            """,
            (username, method, action, status_code, client_ip),
        )


def list_operations(limit: int) -> list[dict]:
    with _connect() as connection:
        rows = connection.execute(
            """
            SELECT occurred_at, username, method, action, status_code, client_ip
            FROM app_audit_log
            ORDER BY id DESC
            LIMIT %s
            """,
            (limit,),
        ).fetchall()
    return [
        {
            "occurredAt": row[0].isoformat(),
            "username": row[1],
            "method": row[2],
            "action": row[3],
            "statusCode": row[4],
            "clientIp": row[5],
        }
        for row in rows
    ]
