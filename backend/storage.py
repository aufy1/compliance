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


def initialize(
    data_dir: Path,
    seed_file: Path,
    bootstrap_username: str | None,
    bootstrap_password_hash: str | None,
) -> None:
    statements = (
        """
        CREATE TABLE IF NOT EXISTS app_json (
            name TEXT PRIMARY KEY,
            payload JSONB NOT NULL,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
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

        migration = connection.execute(
            "SELECT value FROM app_metadata WHERE key = %s",
            ("legacy_json_migrated",),
        ).fetchone()
        if migration is None:
            for name in JSON_DOCUMENTS:
                path = data_dir / name
                if path.is_file():
                    with path.open(encoding="utf-8") as file:
                        payload = json.load(file)
                    _write_json(connection, name, payload, only_if_missing=True)

            if _read_json(connection, "rcd_material_db.json") is None:
                with seed_file.open(encoding="utf-8") as file:
                    _write_json(
                        connection, "rcd_material_db.json", json.load(file)
                    )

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


def _read_json(connection, name: str):
    row = connection.execute(
        "SELECT payload FROM app_json WHERE name = %s", (name,)
    ).fetchone()
    return row[0] if row else None


def read_json(name: str):
    with _connect() as connection:
        return _read_json(connection, name)


def check_health() -> None:
    with _connect() as connection:
        connection.execute("SELECT 1")


def _write_json(connection, name: str, payload: dict, only_if_missing=False) -> None:
    from psycopg.types.json import Jsonb

    if only_if_missing:
        connection.execute(
            """
            INSERT INTO app_json (name, payload)
            VALUES (%s, %s)
            ON CONFLICT (name) DO NOTHING
            """,
            (name, Jsonb(payload)),
        )
        return
    connection.execute(
        """
        INSERT INTO app_json (name, payload, updated_at)
        VALUES (%s, %s, now())
        ON CONFLICT (name) DO UPDATE
        SET payload = EXCLUDED.payload, updated_at = now()
        """,
        (name, Jsonb(payload)),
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
