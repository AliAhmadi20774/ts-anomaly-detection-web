from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.urls import reverse
from rest_framework.test import APIClient, APITestCase

from devices.models import MeasurementBatch


class SessionApiTests(APITestCase):
    @classmethod
    def setUpTestData(cls) -> None:
        cls.user = get_user_model().objects.create_superuser(
            username="001", password="test-session-password"
        )
        cls.inactive_user = get_user_model().objects.create_user(
            username="002", password="test-session-password", is_active=False
        )

    def setUp(self) -> None:
        self.client = APIClient(enforce_csrf_checks=True)

    def csrf_token(self) -> str:
        response = self.client.get(reverse("auth-csrf"))
        self.assertEqual(response.status_code, 200)
        self.assertIn("csrfToken", response.data)
        return self.client.cookies["csrftoken"].value

    def sign_in(self, username: str = "001", password: str = "test-session-password"):
        return self.client.post(
            reverse("auth-login"),
            {"username": username, "password": password},
            format="json",
            HTTP_X_CSRFTOKEN=self.csrf_token(),
        )

    def test_login_persists_session_and_returns_permissions_without_email(self) -> None:
        response = self.sign_in()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["username"], "001")
        self.assertIn("devices.view_devicetype", response.data["permissions"])
        self.assertNotIn("email", response.data)
        self.assertNotIn("password", response.data)
        self.assertEqual(self.client.get(reverse("auth-me")).data["username"], "001")
        self.assertEqual(self.client.get(reverse("device-type-list")).status_code, 200)
        self.assertIn("no-store", response["Cache-Control"])

    def test_login_requires_csrf_even_when_anonymous(self) -> None:
        response = self.client.post(
            reverse("auth-login"),
            {"username": "001", "password": "test-session-password"},
            format="json",
        )
        self.assertEqual(response.status_code, 403)

    def test_invalid_or_inactive_credentials_are_rejected(self) -> None:
        for username, password in (
            ("001", "incorrect"),
            ("missing", "incorrect"),
            ("002", "test-session-password"),
        ):
            with self.subTest(username=username):
                response = self.client.post(
                    reverse("auth-login"),
                    {"username": username, "password": password},
                    format="json",
                    HTTP_X_CSRFTOKEN=self.csrf_token(),
                )
                self.assertEqual(response.status_code, 403)
        self.assertEqual(self.client.get(reverse("auth-me")).status_code, 403)

    def test_logout_requires_csrf_and_invalidates_session(self) -> None:
        self.assertEqual(self.sign_in().status_code, 200)
        self.assertEqual(
            self.client.post(reverse("auth-logout"), {}, format="json").status_code, 403
        )
        response = self.client.post(
            reverse("auth-logout"),
            {},
            format="json",
            HTTP_X_CSRFTOKEN=self.client.cookies["csrftoken"].value,
        )
        self.assertEqual(response.status_code, 204)
        self.assertEqual(self.client.get(reverse("auth-me")).status_code, 403)
        self.assertEqual(self.client.get(reverse("device-type-list")).status_code, 403)

    def test_forwarded_frontend_host_is_allowed_but_untrusted_origin_is_rejected(self) -> None:
        token = self.csrf_token()
        response = self.client.post(
            reverse("auth-login"),
            {"username": "001", "password": "test-session-password"},
            format="json",
            HTTP_X_CSRFTOKEN=token,
            HTTP_HOST="localhost:3000",
            HTTP_ORIGIN="http://untrusted.example",
        )
        self.assertEqual(response.status_code, 403)
        response = self.client.post(
            reverse("auth-login"),
            {"username": "001", "password": "test-session-password"},
            format="json",
            HTTP_X_CSRFTOKEN=token,
            HTTP_HOST="localhost:3000",
            HTTP_ORIGIN="http://localhost:3000",
        )
        self.assertEqual(response.status_code, 200)

    def test_authenticated_user_can_change_own_password_and_keep_session(self) -> None:
        operator = get_user_model().objects.create_superuser(
            username="009", password="Old-Password-901!"
        )
        self.assertEqual(self.sign_in("009", "Old-Password-901!").status_code, 200)
        csrf = self.client.cookies["csrftoken"].value

        bad = self.client.post(
            reverse("auth-password"),
            {"current_password": "wrong", "new_password": "New-Password-902!"},
            format="json",
            HTTP_X_CSRFTOKEN=csrf,
        )
        self.assertEqual(bad.status_code, 400)
        self.assertIn("current_password", bad.data)

        ok = self.client.post(
            reverse("auth-password"),
            {"current_password": "Old-Password-901!", "new_password": "New-Password-902!"},
            format="json",
            HTTP_X_CSRFTOKEN=csrf,
        )
        self.assertEqual(ok.status_code, 204)
        self.assertEqual(self.client.get(reverse("auth-me")).status_code, 200)
        operator.refresh_from_db()
        self.assertTrue(operator.check_password("New-Password-902!"))


class UserManagementApiTests(APITestCase):
    @classmethod
    def setUpTestData(cls) -> None:
        User = get_user_model()
        cls.superuser = User.objects.create_superuser(
            username="001", password="Admin-Password-901!", first_name="System", last_name="Admin"
        )
        cls.non_superuser = User.objects.create_user(
            username="010", password="User-Password-901!", first_name="Regular", last_name="User"
        )
        cls.non_superuser.user_permissions.add(
            *Permission.objects.filter(
                content_type__app_label="accounts",
                codename__in=["view_user", "add_user", "change_user", "delete_user"],
            )
        )

    def setUp(self) -> None:
        self.client.force_authenticate(self.superuser)

    def test_only_superusers_can_manage_users(self) -> None:
        self.client.force_authenticate(user=None)
        self.assertEqual(self.client.get(reverse("user-list")).status_code, 403)

        self.client.force_authenticate(self.non_superuser)
        self.assertEqual(self.client.get(reverse("user-list")).status_code, 403)
        self.assertEqual(
            self.client.post(
                reverse("user-list"),
                {"username": "099", "password": "Strong-User-Pass-901!"},
                format="json",
            ).status_code,
            403,
        )

    def test_created_users_are_always_system_superusers_with_admin_access(self) -> None:
        create_res = self.client.post(
            reverse("user-list"),
            {
                "username": "0042",
                "password": "Strong-User-Pass-901!",
                "first_name": "Sara",
                "last_name": "Mohammadi",
                "is_active": True,
                "is_staff": False,
                "is_superuser": False,
            },
            format="json",
        )
        self.assertEqual(create_res.status_code, 201)
        self.assertEqual(create_res.data["username"], "0042")
        self.assertEqual(create_res.data["name"], "Sara Mohammadi")
        self.assertTrue(create_res.data["is_staff"])
        self.assertTrue(create_res.data["is_superuser"])
        self.assertNotIn("password", create_res.data)
        user_id = create_res.data["id"]

        created_user = get_user_model().objects.get(pk=user_id)
        self.assertTrue(created_user.is_staff)
        self.assertTrue(created_user.is_superuser)

        # Verify the newly created user can access Django Admin and full UI permissions.
        web_client = APIClient()
        self.assertTrue(web_client.login(username="0042", password="Strong-User-Pass-901!"))
        self.assertEqual(web_client.get(reverse("admin:index")).status_code, 200)
        me = web_client.get(reverse("auth-me"))
        self.assertEqual(me.status_code, 200)
        self.assertTrue(me.data["is_superuser"])

        list_res = self.client.get(reverse("user-list"), {"search": "0042", "is_active": "true"})
        self.assertEqual(list_res.status_code, 200)
        self.assertEqual(list_res.data["count"], 1)

        patch_res = self.client.patch(
            reverse("user-detail", args=[user_id]),
            {
                "first_name": "Zahra",
                "is_active": False,
                "is_staff": False,
                "is_superuser": False,
                "password": "Updated-Pass-902!",
            },
            format="json",
        )
        self.assertEqual(patch_res.status_code, 200)
        self.assertFalse(patch_res.data["is_active"])
        self.assertTrue(patch_res.data["is_staff"])
        self.assertTrue(patch_res.data["is_superuser"])
        created_user.refresh_from_db()
        self.assertTrue(created_user.check_password("Updated-Pass-902!"))

        delete_res = self.client.delete(reverse("user-detail", args=[user_id]))
        self.assertEqual(delete_res.status_code, 204)
        self.assertFalse(get_user_model().objects.filter(pk=user_id).exists())

    def test_self_protection_and_protected_user_deletion_rules(self) -> None:
        self_deactivate = self.client.patch(
            reverse("user-detail", args=[self.superuser.id]),
            {"is_active": False},
            format="json",
        )
        self.assertEqual(self_deactivate.status_code, 400)
        self.assertIn("is_active", self_deactivate.data)

        self_delete = self.client.delete(reverse("user-detail", args=[self.superuser.id]))
        self.assertEqual(self_delete.status_code, 400)

        MeasurementBatch.objects.create(recorded_by=self.non_superuser)
        protected_delete = self.client.delete(reverse("user-detail", args=[self.non_superuser.id]))
        self.assertEqual(protected_delete.status_code, 409)

    def test_updating_own_password_via_user_endpoint_preserves_admin_session(self) -> None:
        admin = get_user_model().objects.create_superuser(
            username="008", password="Admin-Old-Password-901!",
        )
        session_client = APIClient(enforce_csrf_checks=True)
        csrf = session_client.get(reverse("auth-csrf")).data["csrfToken"]
        login_res = session_client.post(
            reverse("auth-login"),
            {"username": "008", "password": "Admin-Old-Password-901!"},
            format="json",
            HTTP_X_CSRFTOKEN=csrf,
        )
        self.assertEqual(login_res.status_code, 200)

        patch_res = session_client.patch(
            reverse("user-detail", args=[admin.pk]),
            {"password": "Admin-New-Password-902!"},
            format="json",
            HTTP_X_CSRFTOKEN=session_client.cookies["csrftoken"].value,
        )
        self.assertEqual(patch_res.status_code, 200)
        self.assertEqual(session_client.get(reverse("auth-me")).status_code, 200)
        self.assertEqual(session_client.get(reverse("user-list")).status_code, 200)
        admin.refresh_from_db()
        self.assertTrue(admin.check_password("Admin-New-Password-902!"))
