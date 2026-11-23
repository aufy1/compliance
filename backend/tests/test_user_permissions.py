import hashlib
import unittest
import uuid
from datetime import datetime, timedelta, timezone

import storage


@unittest.skipUnless(storage.postgres_enabled(), "PostgreSQL is not configured.")
class UserPermissionStorageTests(unittest.TestCase):
    def setUp(self):
        self.username = f"acl-test-{uuid.uuid4().hex}"
        self.token_hash = hashlib.sha256(uuid.uuid4().bytes).hexdigest()
        self.assertTrue(
            storage.create_user(
                self.username,
                "test-only-password-hash",
                ["materials.read"],
            )
        )
        storage.create_session(
            self.token_hash,
            self.username,
            datetime.now(timezone.utc) + timedelta(minutes=5),
        )
        self.addCleanup(storage.delete_user, self.username)
        self.addCleanup(storage.delete_session, self.token_hash)

    def test_user_permissions_are_saved_and_used_for_session_authorization(self):
        self.assertEqual(
            set(storage.user_profile(self.username)["permissions"]),
            {"materials.read"},
        )
        self.assertTrue(
            storage.update_user_permissions(
                self.username, ["documents.read", "ppwr.write"]
            )
        )
        identity = storage.get_session_identity(self.token_hash)
        self.assertEqual(
            set(identity["permissions"]),
            {"documents.read", "ppwr.write"},
        )
        listed_user = next(
            account for account in storage.list_users()
            if account["username"] == self.username
        )
        self.assertEqual(
            set(listed_user["permissions"]),
            {"documents.read", "ppwr.write"},
        )

    def test_disabling_user_revokes_their_sessions(self):
        self.assertTrue(storage.update_user_access(self.username, False))
        self.assertIsNone(storage.get_session_identity(self.token_hash))


if __name__ == "__main__":
    unittest.main()
