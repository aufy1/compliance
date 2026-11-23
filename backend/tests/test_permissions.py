import unittest

import main
import storage


class PermissionPolicyTests(unittest.TestCase):
    def test_permissions_are_per_user_even_when_legacy_role_is_admin(self):
        self.assertEqual(
            set(storage.effective_permissions([])),
            set(),
        )
        self.assertEqual(
            set(storage.effective_permissions(["materials.read"])),
            {"materials.read"},
        )

    def test_user_permissions_remain_configurable(self):
        permissions = ["materials.read"]
        self.assertEqual(
            storage.effective_permissions(permissions),
            permissions,
        )
        self.assertEqual(
            storage.effective_permissions(["unknown.permission", "materials.read"]),
            ["materials.read"],
        )

    def test_admin_authorization_uses_assigned_permissions(self):
        self.assertEqual(
            main.missing_permissions(("users.manage",), set()),
            {"users.manage"},
        )

    def test_user_must_have_the_required_permission(self):
        self.assertEqual(
            main.missing_permissions(
                ("roles.manage",), {"users.manage"}
            ),
            {"roles.manage"},
        )

    def test_permission_lists_are_allowlisted_and_unique(self):
        permissions = ["users.manage", "roles.manage"]
        self.assertEqual(main.validated_permissions(permissions), permissions)
        for invalid in (
            None,
            "users.manage",
            ["unknown.permission"],
            ["users.manage", "users.manage"],
        ):
            with self.subTest(invalid=invalid):
                with self.assertRaises(main.HTTPException) as raised:
                    main.validated_permissions(invalid)
                self.assertEqual(raised.exception.status_code, 400)

    def test_authentication_routes_are_public_to_authenticated_clients(self):
        for path in (
            "/api/health",
            "/api/auth/login",
            "/api/auth/me",
            "/api/auth/logout",
            "/api/auth/change-password",
        ):
            with self.subTest(path=path):
                self.assertEqual(main.permission_requirements(path, {"POST"}), ())

    def test_material_and_ppwr_routes_have_separate_permissions(self):
        self.assertEqual(
            main.permission_requirements("/api/items", {"GET"}),
            ("materials.read",),
        )
        self.assertEqual(
            main.permission_requirements("/api/items", {"POST"}),
            ("materials.write",),
        )
        self.assertEqual(
            main.permission_requirements("/api/ppwr", {"GET"}),
            ("ppwr.read",),
        )
        self.assertEqual(
            main.permission_requirements("/api/ppwr", {"POST"}),
            ("ppwr.write",),
        )

    def test_admin_routes_split_user_management_from_role_management(self):
        self.assertEqual(
            main.permission_requirements("/api/admin/users", {"GET"}),
            ("users.manage",),
        )
        self.assertEqual(main.permission_requirements(
            "/api/admin/users/{username}/permissions", {"POST"}
        ), ("roles.manage",))
        self.assertEqual(
            main.permission_requirements("/api/admin/users/{username}", {"POST"}),
            ("users.manage",),
        )
        self.assertEqual(
            main.permission_requirements(
                "/api/admin/users/{username}/delete", {"POST"}
            ),
            ("users.manage",),
        )

    def test_user_management_mutations_are_available_via_post(self):
        routes = {
            (route.path, method)
            for route in main.app.routes
            for method in getattr(route, "methods", set())
        }
        self.assertIn(("/api/admin/users/{username}", "POST"), routes)
        self.assertIn(("/api/admin/users/{username}/permissions", "POST"), routes)
        self.assertIn(("/api/admin/users/{username}/delete", "POST"), routes)

    def test_complete_backup_restore_requires_all_write_permissions(self):
        self.assertEqual(
            main.permission_requirements("/api/db/import-zip", {"POST"}),
            ("materials.write", "ppwr.write", "documents.write"),
        )

    def test_unknown_api_routes_fail_closed(self):
        with self.assertRaises(RuntimeError):
            main.permission_requirements("/api/unclassified", {"GET"})


if __name__ == "__main__":
    unittest.main()
