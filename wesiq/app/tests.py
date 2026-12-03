from datetime import timedelta
from pathlib import Path

from django.contrib.auth.hashers import check_password, make_password
from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from app.models import Activity, ChatAttachment, Post, Users
from app.security import (
    PASSWORD_RESET_MAX_ATTEMPTS, issue_password_reset_code, max_activity_xp, verify_password_reset_code
)

TEST_SETTINGS = dict(
    CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}},
    EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend",
    RATELIMIT_ENABLE = False,
)

OLD_PASSWORD = "Old-Pass-1234!"

def make_user(username, **extra):
    defaults = dict(
        first_name = "Test",
        last_name = "User",
        email_address = f"{username}@example.com",
        password = make_password(OLD_PASSWORD),
        account_status = "OK",
    )
    defaults.update(extra)
    return Users.objects.create(username = username, **defaults)

@override_settings(**TEST_SETTINGS)
class SecurityTestCase(TestCase):
    def setUp(self):
        from django.core.cache import cache
        cache.clear()
        self.api = APIClient()

class PasswordResetTests(SecurityTestCase):
    def test_web_reset_without_code_does_not_change_password(self):
        # Previously: password_reset_code (None) == user.password_reset_code (None) -> password changed for any e-mail in the cookie
        user = make_user("victim")
        self.client.cookies["email_address"] = user.email_address

        self.client.post(reverse("password_reset_url"), {"new_password": "Attacker-Pass-999"})

        user.refresh_from_db()
        self.assertTrue(check_password(OLD_PASSWORD, user.password))

    def test_api_reset_works_logged_out(self):
        user = make_user("alice")

        response = self.api.post("/native-api/get-password-reset-code/", {"identifier": "alice"}, format = "json")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(mail.outbox), 1)

        user.refresh_from_db()
        response = self.api.post("/native-api/password-reset/", {
            "identifier": "alice@example.com",
            "password_reset_code": user.password_reset_code,
            "new_password": "Brand-New-Pass-42",
        }, format = "json")

        self.assertEqual(response.status_code, 200, response.content)
        user.refresh_from_db()
        self.assertTrue(check_password("Brand-New-Pass-42", user.password))
        self.assertIsNone(user.password_reset_code) # Single use

    def test_unknown_identifier_gives_same_response(self):
        response = self.api.post("/native-api/get-password-reset-code/", {"identifier": "nobody"}, format = "json")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(mail.outbox), 0)

    def test_code_locks_after_max_attempts(self):
        user = make_user("bob")
        code = issue_password_reset_code(user)
        wrong = "000000" if code != "000000" else "111111"

        for _attempt in range(PASSWORD_RESET_MAX_ATTEMPTS):
            self.assertEqual(verify_password_reset_code(user, wrong), "invalid")

        # Even the right code is refused once the attempts are used up
        self.assertEqual(verify_password_reset_code(user, code), "locked")

class WebPasswordResetFlowTests(SecurityTestCase):
    """
    The homepage, login and profile flows stored the code without its expiry marker, so every code was "expired" (shown as
    "Overovací kód sa nezhoduje"), and the mail mixed the page's language with the account's language prefix
    (e.g. "/es/obnova-hesla", a 404). The whole mail now uses the language of the page the code was requested from.
    """

    def reset_with_mailed_code(self, user, new_password):
        import re
        from urllib.parse import urlparse

        self.assertEqual(len(mail.outbox), 1)
        body = mail.outbox[-1].body
        link = re.search(r"(\S*\?password-reset-code=(\d{6}))", body)
        self.assertIsNotNone(link, body)

        # The Reset Page Identifies The Account By The Cookie Set When The Code Was Requested (The Profile Script Sets It Too)
        self.client.cookies["email_address"] = user.email_address

        # The Link From The Mail Opens The Reset Page (Like A Browser, It Follows The Trailing Slash Redirect)
        path = urlparse(link.group(1)).path
        query = urlparse(link.group(1)).query
        response = self.client.get(f"{path}?{query}", follow = True)
        self.assertEqual(response.status_code, 200, path)
        self.assertEqual(response.context["password_reset_code"], link.group(2)) # The Page Received The Code From The Link

        self.client.post(response.request["PATH_INFO"], {"password_reset_code": link.group(2), "new_password": new_password})

        user.refresh_from_db()
        return path

    def test_login_page_flow_with_spanish_account_from_english_page(self):
        # Logged Out, The Footer Flags Only Change The Page, So The Account Can Still Be Spanish
        user = make_user("carlos", language = "es")
        self.client.cookies["email_address"] = user.email_address

        self.client.get("/en/login/?password-reset=true") # Requested From An English Page

        self.assertIn("Password reset", mail.outbox[-1].subject) # English Subject
        self.assertIn("Hi carlos", mail.outbox[-1].body) # English Greeting, Not "Hola"

        path = self.reset_with_mailed_code(user, "Brand-New-Pass-2026!")
        self.assertTrue(path.startswith("/en/password-reset"), path) # The English Route Under The English Prefix
        self.assertTrue(check_password("Brand-New-Pass-2026!", user.password))
        self.assertIsNone(user.password_reset_code) # Single Use

    def test_homepage_flow_from_spanish_page(self):
        user = make_user("hana", language = "sk")
        self.client.cookies["email_address"] = user.email_address

        self.client.get("/es/?password-reset=true") # Requested From A Spanish Page

        self.assertIn("Hola hana", mail.outbox[-1].body)

        path = self.reset_with_mailed_code(user, "Nuevo-Pass-2026!")
        self.assertTrue(path.startswith("/es/recuperacion-de-contrasena"), path) # The Spanish Route, Not "/es/obnova-hesla"
        self.assertTrue(check_password("Nuevo-Pass-2026!", user.password))

    def test_profile_flow(self):
        user = make_user("emma", language = "en")
        session = self.client.session
        session["logged_in_user_id"] = user.id
        session.save()

        self.client.get(reverse("profile_url", args = [user.username]) + "?password-reset=true")

        path = self.reset_with_mailed_code(user, "Brand-New-Pass-2026!")
        self.assertTrue(path.startswith("/en/password-reset"), path)
        self.assertTrue(check_password("Brand-New-Pass-2026!", user.password))

class EditPostSettingsTests(SecurityTestCase):
    def test_cannot_change_post_owner(self):
        owner = make_user("owner")
        attacker = make_user("attacker")
        post = Post.objects.create(user = attacker)
        self.api.force_authenticate(attacker)

        response = self.api.post("/native-api/edit-post-settings/", {"post_id": post.public_id, "setting": "user_id", "action": owner.id}, format = "json")

        self.assertEqual(response.status_code, 400)
        post.refresh_from_db()
        self.assertEqual(post.user_id, attacker.id)

    def test_allowed_setting_still_works(self):
        user = make_user("poster")
        post = Post.objects.create(user = user, allow_comments = True)
        self.api.force_authenticate(user)

        response = self.api.post("/native-api/edit-post-settings/", {"post_id": post.public_id, "setting": "allow_comments", "action": False}, format = "json")

        self.assertEqual(response.status_code, 200)
        post.refresh_from_db()
        self.assertFalse(post.allow_comments)

class ActivityXPTests(SecurityTestCase):
    def test_fake_xp_is_capped(self):
        user = make_user("runner")
        self.api.force_authenticate(user)

        # 1 hour without boost can earn at most 100 XP; the client claims a million
        response = self.api.post("/native-api/new-activity/", {"new_activity_data": {
            "elapsed_time": 3600 * 1000, "gained_xp": 1_000_000, "type": None, "day": None, "training_plan_summary": None
        }}, format = "json")

        self.assertEqual(response.status_code, 201, response.content)
        user.refresh_from_db()
        self.assertEqual(user.xp, 100)
        self.assertEqual(Activity.objects.get(user = user).gained_xp, 100)

    def test_boost_doubles_only_while_active(self):
        user = make_user("booster")
        now = timezone.now()
        user.creation_time = now - timedelta(days = 30)
        user.xp_boost_expiration_time = now # Boost covered the last 30 minutes
        self.assertEqual(max_activity_xp(user, 3600, now), 150) # 30 min x1 + 30 min x2

    def test_xp_boost_cannot_be_claimed_without_eligibility(self):
        user = make_user("noboost")
        original_expiration = user.xp_boost_expiration_time
        self.api.force_authenticate(user)

        # No activity yesterday -> not eligible
        response = self.api.get("/native-api/use-xp-boost/")

        self.assertEqual(response.status_code, 400)
        user.refresh_from_db()
        self.assertEqual(user.xp_boost_expiration_time, original_expiration)

class PostVisibilityTests(SecurityTestCase):
    def test_followers_only_post_hidden_from_strangers(self):
        author = make_user("author")
        stranger = make_user("stranger")
        post = Post.objects.create(user = author, public_visibility = False)
        self.api.force_authenticate(stranger)

        response = self.api.get(f"/native-api/get-post/{post.public_id}/")

        self.assertNotEqual(response.status_code, 200)

class ChatAttachmentTests(SecurityTestCase):
    def test_cannot_attach_someone_elses_attachment(self):
        from app.consumers import ChatConsumer

        alice, bob, mallory = make_user("alice2"), make_user("bob2"), make_user("mallory")
        foreign = ChatAttachment.objects.create(sent_by = alice, original_filename = "secret.pdf", type = "file")

        consumer = ChatConsumer()
        consumer.sender, consumer.receiver = mallory, bob

        # Calls The Wrapped Sync Function Directly (database_sync_to_async Would Close The Test DB Connection)
        result = ChatConsumer.__dict__["save_attachments"].func(consumer, None, [foreign.id])

        self.assertIsNone(result)
        foreign.refresh_from_db()
        self.assertIsNone(foreign.chat_id)

class WebPublicIdTests(SecurityTestCase):
    """The web frontend sends post public IDs (strings); these flows broke when posts moved to public IDs."""

    def login(self, user):
        session = self.client.session
        session["logged_in_user_id"] = user.id
        session.save()

    def web_post(self, action, payload):
        import json
        return self.client.post(
            reverse("community_url"), data = json.dumps(payload), content_type = "application/json",
            HTTP_X_REQUESTED_ACTION = action
        )

    def test_add_comment_with_public_id(self):
        from app.models import PostForum
        author = make_user("webauthor")
        post = Post.objects.create(user = author, allow_comments = True)
        self.login(author)

        response = self.web_post("add-comment", {"post_id": post.public_id, "comment": "Nice!", "parent_id": None})

        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(PostForum.objects.get().post_id, post.id)

    def test_add_comment_respects_allow_comments(self):
        author = make_user("quietauthor")
        post = Post.objects.create(user = author, allow_comments = False)
        self.login(author)

        response = self.web_post("add-comment", {"post_id": post.public_id, "comment": "Hi", "parent_id": None})

        self.assertEqual(response.status_code, 400)

    def test_toggle_save_with_public_id(self):
        user = make_user("saver")
        post = Post.objects.create(user = user)
        self.login(user)

        self.web_post("toggle-post-save", post.public_id)

        self.assertTrue(user.saved_posts.filter(id = post.id).exists())

    def test_post_absolute_url_uses_public_id(self):
        post = Post.objects.create(user = make_user("urlauthor"))
        self.assertIn(post.public_id, post.get_absolute_url())

class RegistrationAgeConfirmationTests(SecurityTestCase):
    REGISTRATION = {
        "username": "newbie",
        "email_address": "newbie@example.com",
        "phone_number": "",
        "password": "New-Pass-1234!",
        "password_check": "New-Pass-1234!",
        "language": "en",
    }

    def test_api_registration_requires_age_confirmation(self):
        # The privacy policy sets a minimum age of 13, so the app must send the confirmation
        response = self.api.post("/native-api/register/", self.REGISTRATION, format = "json")

        self.assertEqual(response.status_code, 400)
        self.assertFalse(Users.objects.filter(username = "newbie").exists())

    def test_api_registration_with_age_confirmation(self):
        response = self.api.post("/native-api/register/", {**self.REGISTRATION, "age_confirmation": True}, format = "json")

        self.assertEqual(response.status_code, 200)
        self.assertTrue(Users.objects.filter(username = "newbie").exists())

class AccountDeletionTests(SecurityTestCase):
    def test_api_deletion_starts_the_30_day_period_now(self):
        # cleanupSuspendedUsers counts 30 days from last_login, so an old login must not shorten the period
        user = make_user("leaving", last_login = timezone.now() - timedelta(days = 29))
        self.api.force_authenticate(user)

        self.api.post("/native-api/edit-account/", {"delete_account": "true"})

        user.refresh_from_db()
        self.assertEqual(user.account_status, "suspended")
        self.assertGreater(user.last_login, timezone.now() - timedelta(minutes = 1))

class LogCleanupTests(TestCase):
    def test_old_entries_and_their_detail_lines_are_removed(self):
        import datetime, tempfile
        from pathlib import Path
        from app.tasks import pruneLogFile

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "login.log"
            path.write_text(
                "[01.01. 2020 10:00:00 UTC] - Old Login\n\t- IP Address: 1.2.3.4\n"
                "[01.06. 2026 10:00:00 UTC] - New Login\n\t- IP Address: 5.6.7.8\n",
                encoding = "utf-8",
            )

            removed = pruneLogFile(path, datetime.date(2025, 1, 1))

            self.assertEqual(removed, 1)
            self.assertEqual(path.read_text(encoding = "utf-8"), "[01.06. 2026 10:00:00 UTC] - New Login\n\t- IP Address: 5.6.7.8\n")

class SocialLoginTests(SecurityTestCase):
    GOOGLE_URL = "/native-api/auth/google/"
    APPLE_URL = "/native-api/auth/apple/"

    def google_login(self, **claims):
        from unittest import mock

        payload = {"sub": "google-sub-1", "email": "social@example.com", "email_verified": True, "given_name": "Social", "family_name": "User"}
        payload.update(claims)

        with mock.patch("app.api.views.google_id_token.verify_oauth2_token", return_value = payload) as verify:
            response = self.api.post(self.GOOGLE_URL, {"id_token": "token"}, format = "json")

        return response, verify

    def apple_login(self, data = None, **claims):
        # Signs A Real RS256 Token, So Audience, Issuer And Signature Checks Run For Real
        import time, jwt
        from unittest import mock
        from cryptography.hazmat.primitives.asymmetric import rsa
        from django.conf import settings

        private_key = rsa.generate_private_key(public_exponent = 65537, key_size = 2048)
        payload = {
            "iss": "https://appleid.apple.com", "aud": settings.APPLE_BUNDLE_ID, "iat": int(time.time()), "exp": int(time.time()) + 600,
            "sub": "apple-sub-1", "email": "abc@privaterelay.appleid.com", "email_verified": "true",
        }
        payload.update(claims)
        token = jwt.encode(payload, private_key, algorithm = "RS256")

        with mock.patch("app.api.views.APPLE_JWKS_CLIENT.get_signing_key_from_jwt", return_value = mock.Mock(key = private_key.public_key())):
            return self.api.post(self.APPLE_URL, {"identity_token": token, **(data or {})}, format = "json")

    def test_google_creates_user_and_stores_sub(self):
        response, verify = self.google_login()

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data["success"])
        self.assertEqual(verify.call_args.kwargs["clock_skew_in_seconds"], 10)

        user = Users.objects.get(google_id = "google-sub-1")
        self.assertEqual(user.username, "social")
        self.assertFalse(user.has_usable_password())

    def test_google_finds_user_by_sub_after_email_change(self):
        user = make_user("linked", google_id = "google-sub-1")

        response, _ = self.google_login(email = "new-address@example.com")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(Users.objects.count(), 1)
        self.assertEqual(Users.objects.get().id, user.id)

    def test_google_links_existing_verified_account_by_email(self):
        user = make_user("existing", email_address = "social@example.com")

        self.google_login()

        user.refresh_from_db()
        self.assertEqual(user.google_id, "google-sub-1")
        self.assertTrue(check_password(OLD_PASSWORD, user.password)) # A Verified Owner Keeps Their Password

    def test_google_does_not_take_over_account_linked_to_other_google_account(self):
        other = make_user("other", email_address = "social@example.com", google_id = "google-sub-OTHER")

        self.google_login()

        other.refresh_from_db()
        self.assertEqual(other.google_id, "google-sub-OTHER")
        self.assertEqual(Users.objects.filter(google_id = "google-sub-1").count(), 1)

    def test_unverified_squatter_password_is_discarded(self):
        # An Attacker Registers With The Victim's E-mail; The Victim Then Signs In With Google
        squatter = make_user("squatter", email_address = "social@example.com", account_status = "unverified", verification_code = "123456")

        self.google_login()

        squatter.refresh_from_db()
        self.assertEqual(squatter.account_status, "OK")
        self.assertFalse(squatter.has_usable_password())
        self.assertIsNone(squatter.verification_code)

        response = self.api.post("/native-api/login/", {"identifier": "social@example.com", "password": OLD_PASSWORD}, format = "json")
        self.assertFalse(response.data["success"])

    def test_google_unverified_email_is_rejected(self):
        response, _ = self.google_login(email_verified = False)

        self.assertEqual(response.status_code, 401)
        self.assertFalse(Users.objects.exists())

    def test_long_names_are_truncated(self):
        response, _ = self.google_login(email = "a.really.long.email.local.part.1990@example.com", given_name = "X" * 40, family_name = "Y" * 80)

        self.assertEqual(response.status_code, 200)
        user = Users.objects.get()
        self.assertLessEqual(len(user.username), 20)
        self.assertEqual(len(user.first_name), 20)
        self.assertEqual(len(user.last_name), 50)

    def test_long_username_collisions_stay_within_limit(self):
        email = "averyveryverylongname@example.com"
        for index in range(3):
            response, _ = self.google_login(sub = f"sub-{index}", email = email)
            self.assertEqual(response.status_code, 200)

        usernames = list(Users.objects.values_list("username", flat = True))
        self.assertEqual(len(set(usernames)), 3)
        self.assertTrue(all(len(username) <= 20 for username in usernames))

    def test_forbidden_username_is_not_generated(self):
        from unittest import mock

        with mock.patch("app.api.views.FORBIDDEN_USERNAMES", {"admin"}):
            self.google_login(email = "admin@example.com")

        self.assertNotEqual(Users.objects.get().username.lower(), "admin")

    def test_stale_bearer_token_does_not_block_social_login(self):
        self.api.credentials(HTTP_AUTHORIZATION = "Bearer expired.invalid.token")

        response, _ = self.google_login()

        self.assertEqual(response.status_code, 200)

    def test_apple_creates_user_with_name_from_request(self):
        response = self.apple_login({"first_name": "Jane", "last_name": "Doe"})

        self.assertEqual(response.status_code, 200)
        user = Users.objects.get(apple_id = "apple-sub-1")
        self.assertEqual((user.first_name, user.last_name), ("Jane", "Doe"))

    def test_apple_accepts_boolean_email_verified(self):
        response = self.apple_login(email_verified = True)

        self.assertEqual(response.status_code, 200)

    def test_apple_unverified_email_is_rejected(self):
        response = self.apple_login(email_verified = "false")

        self.assertEqual(response.status_code, 401)
        self.assertFalse(Users.objects.exists())

    def test_apple_wrong_audience_is_rejected(self):
        response = self.apple_login(aud = "com.someone.else")

        self.assertEqual(response.status_code, 401)

    def test_new_social_user_is_marked_as_app_user_with_language(self):
        from unittest import mock

        payload = {"sub": "google-sub-1", "email": "social@example.com", "email_verified": True}

        with mock.patch("app.api.views.google_id_token.verify_oauth2_token", return_value = payload):
            self.api.post(self.GOOGLE_URL, {"id_token": "token", "language": "de"}, format = "json")

        user = Users.objects.get(google_id = "google-sub-1")
        self.assertTrue(user.is_registered_with_app)
        self.assertEqual(user.language, "de")

    def test_unsupported_language_falls_back_to_english(self):
        self.apple_login(data = {"language": "xx-evil"})

        self.assertEqual(Users.objects.get(apple_id = "apple-sub-1").language, "en")

    def test_existing_user_language_is_not_overwritten(self):
        user = make_user("existing", email_address = "social@example.com", language = "sk")

        self.google_login()

        user.refresh_from_db()
        self.assertEqual(user.language, "sk")

    def test_moderation_suspended_user_cannot_log_in(self):
        user = make_user("banned", google_id = "google-sub-1", account_status = "suspended", suspension_time = timezone.now(), last_login = timezone.now() - timedelta(days = 1))

        response, _ = self.google_login()

        self.assertEqual(response.status_code, 403)
        self.assertFalse(response.data["success"])
        user.refresh_from_db()
        self.assertEqual(user.account_status, "suspended")

    def test_deleted_user_cannot_log_in(self):
        make_user("gone", google_id = "google-sub-1", account_status = "deleted")

        response, _ = self.google_login()

        self.assertEqual(response.status_code, 403)

    def test_self_deletion_is_cancelled_by_social_login(self):
        # Asked For Deletion (Stamps last_login) After An Old, Lifted Ban
        user = make_user("leaving", google_id = "google-sub-1", account_status = "suspended", suspension_time = timezone.now() - timedelta(days = 60), last_login = timezone.now() - timedelta(days = 2))

        response, _ = self.google_login()

        self.assertEqual(response.status_code, 200)
        user.refresh_from_db()
        self.assertEqual(user.account_status, "OK")

    def test_ban_during_deletion_window_still_holds(self):
        make_user("both", google_id = "google-sub-1", account_status = "suspended", last_login = timezone.now() - timedelta(days = 2), suspension_time = timezone.now() - timedelta(days = 1))

        response, _ = self.google_login()

        self.assertEqual(response.status_code, 403)

class GoogleAccountSignalTests(SecurityTestCase):
    def send_signal(self, user, extra_data):
        from unittest import mock
        from allauth.socialaccount.signals import social_account_added

        sociallogin = mock.Mock(user = user, account = mock.Mock(provider = "google", extra_data = extra_data))
        social_account_added.send(sender = None, request = None, sociallogin = sociallogin)

    def test_links_google_to_connected_user_when_email_is_shared(self):
        # Two Accounts With The Same E-mail Used To Raise MultipleObjectsReturned
        first = make_user("first", email_address = "shared@example.com")
        second = make_user("second", email_address = "shared@example.com")

        self.send_signal(second, {"sub": "google-sub-9", "email": "shared@example.com"})

        first.refresh_from_db()
        second.refresh_from_db()
        self.assertIsNone(first.google_id)
        self.assertEqual(second.google_id, "google-sub-9")
        self.assertEqual(Users.objects.count(), 2)

    def test_does_not_replace_existing_google_id(self):
        user = make_user("linked", google_id = "google-sub-OLD")

        self.send_signal(user, {"sub": "google-sub-NEW"})

        user.refresh_from_db()
        self.assertEqual(user.google_id, "google-sub-OLD")

class ChatRoomApiTests(SecurityTestCase):
    def setUp(self):
        super().setUp()
        self.owner = make_user("owner")
        self.anna = make_user("anna")
        self.boris = make_user("boris")
        self.api.force_authenticate(self.owner)

    def create_group(self, name = "Partia", member_ids = None):
        return self.api.post("/native-api/create-group-chat/", {"name": name, "member_ids": member_ids if member_ids is not None else [self.anna.id]}, format = "json")

    def test_create_group_makes_creator_admin_and_adds_system_message(self):
        from app.models import ChatRoom, ChatRoomMember, Chat

        response = self.create_group(member_ids = [self.anna.id, self.boris.id, self.anna.id])

        self.assertEqual(response.status_code, 200, response.data)
        room = ChatRoom.objects.get(id = response.data["room"]["id"])
        self.assertTrue(room.is_group)
        self.assertEqual(room.name, "Partia")
        self.assertEqual(ChatRoomMember.objects.get(room = room, user = self.owner).role, "admin")
        self.assertEqual(ChatRoomMember.objects.filter(room = room).count(), 3)
        self.assertEqual(Chat.objects.get(room = room).message_type, "system")
        self.assertEqual(response.data["system_message"]["message_type"], "system")

    def test_create_group_validates_input(self):
        self.assertEqual(self.create_group(name = "   ").status_code, 400)
        self.assertEqual(self.create_group(name = "x" * 101).status_code, 400)
        self.assertEqual(self.create_group(member_ids = []).status_code, 400)
        self.assertEqual(self.create_group(member_ids = [self.owner.id]).status_code, 400)
        self.assertEqual(self.create_group(member_ids = "nope").status_code, 400)

    def test_private_account_needs_a_follow(self):
        from app.models import FollowRelation

        private = make_user("private", private_account = True)
        self.assertEqual(self.create_group(member_ids = [private.id]).status_code, 400)

        FollowRelation.objects.create(from_user = self.owner, to_user = private, status = "accepted")
        self.assertEqual(self.create_group(member_ids = [private.id]).status_code, 200)

    def test_add_members_by_member_with_system_message(self):
        from app.models import ChatRoomMember, Chat

        room_id = self.create_group().data["room"]["id"]
        self.api.force_authenticate(self.anna) # A Regular Member Can Add People

        response = self.api.post("/native-api/add-chat-room-members/", {"room_id": room_id, "user_ids": [self.boris.id]}, format = "json")

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["added_user_ids"], [self.boris.id])
        self.assertEqual(response.data["room"]["members_count"], 3)
        self.assertTrue(ChatRoomMember.objects.filter(room_id = room_id, user = self.boris, role = "member").exists())
        self.assertEqual(Chat.objects.filter(room_id = room_id, message_type = "system").latest("id").content, "@anna pridal používateľa @boris")

    def test_add_members_rejects_outsiders_existing_members_and_dms(self):
        from app.chat_rooms import get_or_create_dm_room

        room_id = self.create_group().data["room"]["id"]

        self.api.force_authenticate(self.boris) # Not A Member
        self.assertEqual(self.api.post("/native-api/add-chat-room-members/", {"room_id": room_id, "user_ids": [self.boris.id]}, format = "json").status_code, 404)

        self.api.force_authenticate(self.owner)
        self.assertEqual(self.api.post("/native-api/add-chat-room-members/", {"room_id": room_id, "user_ids": [self.anna.id]}, format = "json").status_code, 400)

        dm_room = get_or_create_dm_room(self.owner, self.anna)
        self.assertEqual(self.api.post("/native-api/add-chat-room-members/", {"room_id": dm_room.id, "user_ids": [self.boris.id]}, format = "json").status_code, 400)

    def test_chat_room_history_is_members_only_and_has_sender_usernames(self):
        from app.models import Chat

        room_id = self.create_group().data["room"]["id"]
        Chat.objects.create(room_id = room_id, sender = self.anna, content = "Ahojte!")

        response = self.api.get(f"/native-api/get-chat-room/{room_id}/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["room"]["members_count"], 2)
        self.assertEqual(response.data["chats"][0]["sender"]["username"], "anna")
        self.assertEqual(response.data["chats"][1]["message_type"], "system")

        self.api.force_authenticate(self.boris)
        self.assertEqual(self.api.get(f"/native-api/get-chat-room/{room_id}/").status_code, 404)

    def test_chats_list_has_dms_and_groups_with_unread_counts(self):
        from app.models import Chat, ChatRoomMember
        from app.chat_rooms import get_or_create_dm_room

        room_id = self.create_group().data["room"]["id"]
        ChatRoomMember.objects.filter(room_id = room_id, user = self.owner).update(last_read_at = timezone.now() - timedelta(minutes = 5))
        Chat.objects.create(room_id = room_id, sender = self.anna, content = "Ahojte!")

        dm_room = get_or_create_dm_room(self.owner, self.boris)
        dm_message = Chat.objects.create(room = dm_room, sender = self.boris, receiver = self.owner, content = "Čau")
        Chat.objects.filter(id = dm_message.id).update(created_at = timezone.now() - timedelta(hours = 1)) # created_at Is auto_now_add
        get_or_create_dm_room(self.owner, self.anna) # Empty DM, Stays Hidden

        rooms = self.api.get("/native-api/get-chats/").data["rooms"]

        self.assertEqual([room["room_id"] for room in rooms], [room_id, dm_room.id]) # Newest Activity First
        self.assertEqual(rooms[0]["unread_count"], 1)
        self.assertEqual(rooms[0]["last_message"]["sender"]["username"], "anna")
        self.assertEqual(rooms[1]["user"]["username"], "boris")
        self.assertEqual(rooms[1]["unread_count"], 1)

    def test_poll_is_in_history_and_in_the_chat_list_preview(self):
        from app.models import Chat, ChatPollVote
        from app.chat_rooms import create_poll_for_chat

        room_id = self.create_group().data["room"]["id"]
        Chat.objects.create(room_id = room_id, sender = self.owner, content = "Ahojte!")
        poll_chat = Chat.objects.create(room_id = room_id, sender = self.anna, message_type = "poll", content = "Kedy behá?")
        poll = create_poll_for_chat(poll_chat, "Kedy behá?", ["Ráno", "Večer"], False)
        ChatPollVote.objects.create(option = poll.options.get(text = "Večer"), user = self.owner)

        chats = self.api.get(f"/native-api/get-chat-room/{room_id}/").data["chats"]

        self.assertEqual(chats[0]["message_type"], "poll")
        self.assertEqual(chats[0]["poll"]["question"], "Kedy behá?")
        self.assertEqual(chats[0]["poll"]["total_voters"], 1)
        self.assertEqual([(option["text"], option["votes_count"], option["voter_ids"]) for option in chats[0]["poll"]["options"]], [("Ráno", 0, []), ("Večer", 1, [self.owner.id])])
        self.assertIsNone(chats[1]["poll"]) # Other Messages Have No Poll

        rooms = self.api.get("/native-api/get-chats/").data["rooms"]
        self.assertEqual(rooms[0]["last_message"]["message_type"], "poll")
        self.assertEqual(rooms[0]["last_message"]["content"], "anna: 📊 Kedy behá?")

    def test_get_chat_by_username_moves_old_messages_into_the_room(self):
        from app.models import Chat

        old = Chat.objects.create(sender = self.anna, receiver = self.owner, content = "Staré")
        other = Chat.objects.create(sender = self.anna, receiver = self.boris, content = "Iná konverzácia")

        response = self.api.get("/native-api/get-chat/anna/")

        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.data["is_group"])
        self.assertEqual([chat["id"] for chat in response.data["chats"]], [old.id])
        old.refresh_from_db()
        other.refresh_from_db()
        self.assertEqual(old.room_id, response.data["room_id"])
        self.assertIsNone(other.room_id)

    def test_migration_moves_direct_messages_into_rooms(self):
        import importlib
        from django.apps import apps
        from app.models import Chat, ChatRoom

        migration = importlib.import_module("app.migrations.0087_move_direct_messages_into_rooms")

        first = Chat.objects.create(sender = self.owner, receiver = self.anna, content = "1")
        reply = Chat.objects.create(sender = self.anna, receiver = self.owner, content = "2")
        other = Chat.objects.create(sender = self.boris, receiver = self.anna, content = "3")

        migration.move_direct_messages_into_rooms(apps, None)

        for message in (first, reply, other):
            message.refresh_from_db()

        self.assertIsNotNone(first.room_id)
        self.assertEqual(first.room_id, reply.room_id)
        self.assertNotEqual(first.room_id, other.room_id)
        self.assertEqual(ChatRoom.objects.filter(is_group = False).count(), 2)
        self.assertEqual(ChatRoom.objects.get(id = first.room_id).members.count(), 2)

IN_MEMORY_CHANNEL_LAYERS = {"default": {"BACKEND": "channels.layers.InMemoryChannelLayer"}}

from django.test import TransactionTestCase

@override_settings(CHANNEL_LAYERS = IN_MEMORY_CHANNEL_LAYERS, **TEST_SETTINGS)
class ChatConsumerTests(TransactionTestCase):
    def setUp(self):
        from channels.layers import channel_layers
        channel_layers.backends.clear() # Picks Up The In-Memory Layer

        self.owner = make_user("owner")
        self.anna = make_user("anna")
        self.boris = make_user("boris")

    def communicator(self, user, path):
        from channels.routing import URLRouter
        from channels.testing import WebsocketCommunicator
        from rest_framework_simplejwt.tokens import AccessToken
        from app.routing import websocket_urlpatterns

        return WebsocketCommunicator(URLRouter(websocket_urlpatterns), f"{path}?token={AccessToken.for_user(user)}")

    def test_dm_over_legacy_route_sends_room_fields_and_edit_works(self):
        from asgiref.sync import async_to_sync
        from app.models import Chat

        async def scenario():
            owner_socket = self.communicator(self.owner, "/ws/chat/anna/")
            anna_socket = self.communicator(self.anna, "/ws/chat/owner/")
            self.assertTrue((await owner_socket.connect())[0])
            self.assertTrue((await anna_socket.connect())[0])

            await owner_socket.send_json_to({"action": "new", "message": "Ahoj"})
            event = await anna_socket.receive_json_from(timeout = 5)
            await owner_socket.receive_json_from(timeout = 5)

            # Edit Used To Crash Because The Room Refactor Dropped self.receiver
            await owner_socket.send_json_to({"action": "edit", "chat_id": event["chat_id"], "message": "Ahoj!"})
            edit_event = await anna_socket.receive_json_from(timeout = 5)

            await owner_socket.disconnect()
            await anna_socket.disconnect()
            return event, edit_event

        event, edit_event = async_to_sync(scenario)()

        self.assertEqual(event["sender_username"], "owner")
        self.assertEqual(event["message_type"], "text")
        self.assertIsNotNone(event["room_id"])
        self.assertEqual(edit_event["action"], "edit")

        message = Chat.objects.get(id = event["chat_id"])
        self.assertEqual(message.receiver_id, self.anna.id) # The Website Still Finds DM Messages By Receiver
        self.assertEqual(message.content, "Ahoj!")

    def test_group_message_reaches_members_and_notifications(self):
        from asgiref.sync import async_to_sync
        from channels.testing import WebsocketCommunicator
        from app.chat_rooms import create_group_chat
        from app.consumers import NotificationConsumer
        from rest_framework_simplejwt.tokens import AccessToken

        room, _system_message = create_group_chat(self.owner, "Partia", [self.anna.id, self.boris.id])

        async def scenario():
            owner_socket = self.communicator(self.owner, f"/ws/chat/room/{room.id}/")
            notifications = WebsocketCommunicator(NotificationConsumer.as_asgi(), f"/ws/notifications/?token={AccessToken.for_user(self.boris)}")
            self.assertTrue((await owner_socket.connect())[0])
            self.assertTrue((await notifications.connect())[0])

            await owner_socket.send_json_to({"action": "new", "message": "Ahojte!"})
            event = await owner_socket.receive_json_from(timeout = 5)
            notification = await notifications.receive_json_from(timeout = 5)

            await owner_socket.disconnect()
            await notifications.disconnect()
            return event, notification

        event, notification = async_to_sync(scenario)()

        self.assertEqual(event["room_id"], room.id)
        self.assertEqual(notification["room_id"], room.id)
        self.assertTrue(notification["is_group"])
        self.assertEqual(notification["room_name"], "Partia")

    def test_non_member_cannot_join_group_room(self):
        from asgiref.sync import async_to_sync
        from app.chat_rooms import create_group_chat

        room, _system_message = create_group_chat(self.owner, "Partia", [self.anna.id])

        async def scenario():
            socket = self.communicator(self.boris, f"/ws/chat/room/{room.id}/")
            connected, _code = await socket.connect()
            await socket.disconnect()
            return connected

        self.assertFalse(async_to_sync(scenario)())

    def test_added_members_are_broadcast_as_system_event(self):
        from asgiref.sync import async_to_sync, sync_to_async
        from app.chat_rooms import add_group_members, broadcast_system_message, create_group_chat

        room, _system_message = create_group_chat(self.owner, "Partia", [self.anna.id])

        def add_boris():
            added_users, system_message = add_group_members(self.anna, room, [self.boris.id])
            broadcast_system_message(room, system_message)

        async def scenario():
            socket = self.communicator(self.owner, f"/ws/chat/room/{room.id}/")
            self.assertTrue((await socket.connect())[0])
            await sync_to_async(add_boris)()
            event = await socket.receive_json_from(timeout = 5)
            await socket.disconnect()
            return event

        event = async_to_sync(scenario)()

        self.assertEqual(event["action"], "system")
        self.assertEqual(event["message"], "@anna pridal používateľa @boris")
        self.assertEqual(event["added_users"][0]["username"], "boris")

    def test_group_poll_is_created_voted_and_broadcast(self):
        from asgiref.sync import async_to_sync
        from channels.testing import WebsocketCommunicator
        from app.chat_rooms import create_group_chat
        from app.consumers import NotificationConsumer
        from app.models import Chat, ChatPollVote
        from rest_framework_simplejwt.tokens import AccessToken

        room, _system_message = create_group_chat(self.owner, "Partia", [self.anna.id, self.boris.id])

        async def scenario():
            owner_socket = self.communicator(self.owner, f"/ws/chat/room/{room.id}/")
            anna_socket = self.communicator(self.anna, f"/ws/chat/room/{room.id}/")
            notifications = WebsocketCommunicator(NotificationConsumer.as_asgi(), f"/ws/notifications/?token={AccessToken.for_user(self.boris)}")
            self.assertTrue((await owner_socket.connect())[0])
            self.assertTrue((await anna_socket.connect())[0])
            self.assertTrue((await notifications.connect())[0])

            await owner_socket.send_json_to({"action": "create_poll", "question": "  Kedy behá? ", "options": ["Ráno", " Večer "], "allow_multiple": False})
            created = await anna_socket.receive_json_from(timeout = 5)
            await owner_socket.receive_json_from(timeout = 5)
            notification = await notifications.receive_json_from(timeout = 5)

            morning, evening = created["poll"]["options"]

            # Single Choice: The Second Vote Moves Anna's Vote, Voting Again For The Same Option Takes It Back
            updates = []

            for option in (morning, evening, evening):
                await anna_socket.send_json_to({"action": "vote_poll", "chat_id": created["chat_id"], "option_id": option["id"]})
                updates.append(await owner_socket.receive_json_from(timeout = 5))
                await anna_socket.receive_json_from(timeout = 5)

            await owner_socket.send_json_to({"action": "vote_poll", "chat_id": created["chat_id"], "option_id": morning["id"]})
            owner_vote = await anna_socket.receive_json_from(timeout = 5)
            await owner_socket.receive_json_from(timeout = 5)

            await owner_socket.disconnect()
            await anna_socket.disconnect()
            await notifications.disconnect()
            return created, notification, updates, owner_vote

        created, notification, updates, owner_vote = async_to_sync(scenario)()

        self.assertEqual(created["action"], "new")
        self.assertEqual(created["message_type"], "poll")
        self.assertEqual(created["poll"]["question"], "Kedy behá?")
        self.assertEqual([option["text"] for option in created["poll"]["options"]], ["Ráno", "Večer"])
        self.assertEqual(created["poll"]["total_voters"], 0)
        self.assertEqual(notification["message"], "📊 Kedy behá?")
        self.assertEqual(Chat.objects.get(id = created["chat_id"]).content, "Kedy behá?") # Reply Quotes Show The Question

        first, moved, taken_back = (update["poll"]["options"] for update in updates)
        self.assertEqual(updates[0]["action"], "poll_updated")
        self.assertEqual(updates[0]["chat_id"], created["chat_id"])
        self.assertEqual([option["voter_ids"] for option in first], [[self.anna.id], []])
        self.assertEqual([option["voter_ids"] for option in moved], [[], [self.anna.id]])
        self.assertEqual([option["votes_count"] for option in taken_back], [0, 0])

        self.assertEqual(owner_vote["poll"]["total_voters"], 1)
        self.assertEqual(ChatPollVote.objects.count(), 1)

    def test_multiple_choice_poll_keeps_every_vote_and_counts_voters_once(self):
        from asgiref.sync import async_to_sync
        from app.chat_rooms import create_group_chat

        room, _system_message = create_group_chat(self.owner, "Partia", [self.anna.id])

        async def scenario():
            socket = self.communicator(self.owner, f"/ws/chat/room/{room.id}/")
            self.assertTrue((await socket.connect())[0])

            await socket.send_json_to({"action": "create_poll", "question": "Čo trénujeme?", "options": ["Nohy", "Chrbát", "Ruky"], "allow_multiple": True})
            created = await socket.receive_json_from(timeout = 5)

            for option in created["poll"]["options"][:2]:
                await socket.send_json_to({"action": "vote_poll", "chat_id": created["chat_id"], "option_id": option["id"]})
                update = await socket.receive_json_from(timeout = 5)

            await socket.disconnect()
            return update

        update = async_to_sync(scenario)()

        self.assertEqual([option["votes_count"] for option in update["poll"]["options"]], [1, 1, 0])
        self.assertEqual(update["poll"]["total_voters"], 1)

    def test_invalid_polls_and_foreign_votes_are_rejected(self):
        from asgiref.sync import async_to_sync
        from app.chat_rooms import create_group_chat, create_poll_for_chat
        from app.models import Chat, ChatPoll

        room, _system_message = create_group_chat(self.owner, "Partia", [self.anna.id])
        other_room, _other_system_message = create_group_chat(self.boris, "Iná", [self.anna.id])
        foreign_chat = Chat.objects.create(room = other_room, sender = self.boris, message_type = "poll", content = "Cudzia?")
        foreign_poll = create_poll_for_chat(foreign_chat, "Cudzia?", ["Áno", "Nie"], False)
        foreign_option_id = foreign_poll.options.first().id

        invalid_payloads = [
            {"action": "create_poll", "question": "  ", "options": ["A", "B"]},
            {"action": "create_poll", "question": "Otázka?", "options": ["A"]},
            {"action": "create_poll", "question": "Otázka?", "options": [str(number) for number in range(9)]},
            {"action": "create_poll", "question": "Otázka?", "options": ["A", " "]},
            {"action": "create_poll", "question": "Otázka?", "options": ["Áno", "áno"]},
            {"action": "create_poll", "question": "Otázka?", "options": ["A", "B"], "allow_multiple": "yes"},
            {"action": "create_poll", "question": "x" * 256, "options": ["A", "B"]},
            {"action": "vote_poll", "chat_id": foreign_chat.id, "option_id": foreign_option_id}, # A Poll Of Another Room
        ]

        async def scenario():
            group_socket = self.communicator(self.owner, f"/ws/chat/room/{room.id}/")
            dm_socket = self.communicator(self.owner, "/ws/chat/anna/")
            self.assertTrue((await group_socket.connect())[0])
            self.assertTrue((await dm_socket.connect())[0])

            errors = []

            for payload in invalid_payloads:
                await group_socket.send_json_to(payload)
                errors.append((await group_socket.receive_json_from(timeout = 5))["error"])

            await dm_socket.send_json_to({"action": "create_poll", "question": "Otázka?", "options": ["A", "B"]})
            dm_error = (await dm_socket.receive_json_from(timeout = 5))["error"]

            await group_socket.disconnect()
            await dm_socket.disconnect()
            return errors, dm_error

        errors, dm_error = async_to_sync(scenario)()

        self.assertEqual(errors, ["invalid_poll"] * 7 + ["not_allowed"])
        self.assertEqual(dm_error, "not_allowed") # Polls Are For Group Chats Only
        self.assertEqual(ChatPoll.objects.count(), 1)

    def test_votes_on_closed_poll_and_poll_edits_are_refused(self):
        from asgiref.sync import async_to_sync
        from app.chat_rooms import create_group_chat, create_poll_for_chat
        from app.models import Chat, ChatPoll

        room, _system_message = create_group_chat(self.owner, "Partia", [self.anna.id])
        poll_chat = Chat.objects.create(room = room, sender = self.owner, message_type = "poll", content = "Otázka?")
        poll = create_poll_for_chat(poll_chat, "Otázka?", ["A", "B"], False)
        ChatPoll.objects.filter(id = poll.id).update(is_closed = True)
        option_id = poll.options.first().id

        async def scenario():
            socket = self.communicator(self.owner, f"/ws/chat/room/{room.id}/")
            self.assertTrue((await socket.connect())[0])

            await socket.send_json_to({"action": "vote_poll", "chat_id": poll_chat.id, "option_id": option_id})
            vote_error = await socket.receive_json_from(timeout = 5)
            await socket.send_json_to({"action": "edit", "chat_id": poll_chat.id, "message": "Iná otázka?"})
            edit_error = await socket.receive_json_from(timeout = 5)

            await socket.disconnect()
            return vote_error, edit_error

        vote_error, edit_error = async_to_sync(scenario)()

        self.assertEqual(vote_error["error"], "not_allowed")
        self.assertEqual(edit_error["error"], "not_allowed")
        self.assertEqual(Chat.objects.get(id = poll_chat.id).content, "Otázka?")

class ChatRoomManagementTests(SecurityTestCase):
    def setUp(self):
        import tempfile
        from app.chat_rooms import create_group_chat

        super().setUp()
        self.media_root = tempfile.mkdtemp()
        self.media_override = override_settings(MEDIA_ROOT = self.media_root)
        self.media_override.enable()

        self.owner = make_user("owner")
        self.anna = make_user("anna")
        self.boris = make_user("boris")
        self.room, _system_message = create_group_chat(self.owner, "Partia", [self.anna.id, self.boris.id])

    def tearDown(self):
        import shutil

        self.media_override.disable()
        shutil.rmtree(self.media_root, ignore_errors = True)
        super().tearDown()

    def kick(self, actor, user_id):
        self.api.force_authenticate(actor)
        return self.api.post("/native-api/remove-chat-room-member/", {"room_id": self.room.id, "user_id": user_id}, format = "json")

    def image_upload(self, size = (1200, 800), name = "photo.png"):
        import io
        from PIL import Image
        from django.core.files.uploadedfile import SimpleUploadedFile

        buffer = io.BytesIO()
        Image.new("RGBA", size, (40, 120, 220, 255)).save(buffer, format = "PNG")
        return SimpleUploadedFile(name, buffer.getvalue(), content_type = "image/png")

    def test_admin_removes_member_with_system_message(self):
        from app.models import Chat, ChatRoomMember

        response = self.kick(self.owner, self.boris.id)

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["room"]["members_count"], 2)
        self.assertFalse(ChatRoomMember.objects.filter(room = self.room, user = self.boris).exists())
        self.assertEqual(Chat.objects.filter(room = self.room, message_type = "system").latest("id").content, "@owner odstránil používateľa @boris")

        # The Removed Person Can't Open The Group Anymore
        self.api.force_authenticate(self.boris)
        self.assertEqual(self.api.get(f"/native-api/get-chat-room/{self.room.id}/").status_code, 404)

    def test_member_cannot_remove_and_admins_are_protected(self):
        self.assertEqual(self.kick(self.anna, self.boris.id).status_code, 403) # Not An Admin
        self.assertEqual(self.kick(self.owner, self.owner.id).status_code, 400) # Themself
        self.assertEqual(self.kick(self.anna, self.owner.id).status_code, 403)
        self.assertEqual(self.kick(self.owner, make_user("outsider").id).status_code, 400) # Not A Member

    def test_admin_sets_resized_avatar_and_can_remove_it(self):
        from PIL import Image

        self.api.force_authenticate(self.owner)
        response = self.api.post("/native-api/change-chat-room-avatar/", {"room_id": self.room.id, "avatar": self.image_upload()}, format = "multipart")

        self.assertEqual(response.status_code, 200, response.data)
        self.room.refresh_from_db()
        self.assertTrue(self.room.avatar.name.startswith("chat_avatars/"))
        self.assertEqual(response.data["room"]["avatar"], self.room.avatar.url)

        with Image.open(self.room.avatar.path) as stored:
            self.assertEqual(stored.format, "JPEG")
            self.assertLessEqual(max(stored.size), 512)

        old_path = self.room.avatar.path
        response = self.api.post("/native-api/change-chat-room-avatar/", {"room_id": self.room.id, "remove": "true"}, format = "multipart")

        self.assertEqual(response.status_code, 200, response.data)
        self.room.refresh_from_db()
        self.assertFalse(self.room.avatar)
        self.assertIsNone(response.data["room"]["avatar"])
        self.assertFalse(Path(old_path).exists()) # The Old File Is Deleted

    def test_avatar_rejects_members_and_fake_images(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        self.api.force_authenticate(self.anna)
        self.assertEqual(self.api.post("/native-api/change-chat-room-avatar/", {"room_id": self.room.id, "avatar": self.image_upload()}, format = "multipart").status_code, 403)

        self.api.force_authenticate(self.owner)
        fake = SimpleUploadedFile("evil.png", b"<html><script>alert(1)</script></html>", content_type = "image/png")
        self.assertEqual(self.api.post("/native-api/change-chat-room-avatar/", {"room_id": self.room.id, "avatar": fake}, format = "multipart").status_code, 400)

@override_settings(CHANNEL_LAYERS = IN_MEMORY_CHANNEL_LAYERS, **TEST_SETTINGS)
class ChatRoomRemovalSocketTests(TransactionTestCase):
    def setUp(self):
        from channels.layers import channel_layers
        channel_layers.backends.clear()

        self.owner = make_user("owner")
        self.anna = make_user("anna")

    def test_removed_member_is_told_and_disconnected(self):
        from asgiref.sync import async_to_sync, sync_to_async
        from channels.routing import URLRouter
        from channels.testing import WebsocketCommunicator
        from rest_framework_simplejwt.tokens import AccessToken
        from app.chat_rooms import broadcast_system_message, create_group_chat, remove_group_member
        from app.routing import websocket_urlpatterns

        room, _system_message = create_group_chat(self.owner, "Partia", [self.anna.id])

        def kick_anna():
            _removed_user, system_message = remove_group_member(self.owner, room, self.anna.id)
            broadcast_system_message(room, system_message)

        async def scenario():
            socket = WebsocketCommunicator(URLRouter(websocket_urlpatterns), f"/ws/chat/room/{room.id}/?token={AccessToken.for_user(self.anna)}")
            self.assertTrue((await socket.connect())[0])
            await sync_to_async(kick_anna)()
            event = await socket.receive_json_from(timeout = 5)
            closed = await socket.receive_output(timeout = 5)
            await socket.disconnect()
            return event, closed

        event, closed = async_to_sync(scenario)()

        self.assertEqual(event["removed_user_ids"], [self.anna.id])
        self.assertEqual(closed["type"], "websocket.close")

class FriendsActivityTests(SecurityTestCase):
    def setUp(self):
        super().setUp()
        from app.models import FollowRelation
        self.author = make_user("activity_author")
        self.friend = make_user("activity_friend")
        self.stranger = make_user("activity_stranger")
        FollowRelation.objects.create(from_user = self.friend, to_user = self.author, status = "accepted")

    def share_workout(self):
        from app.models import RecordedActivity
        self.api.force_authenticate(self.author)

        response = self.api.post("/native-api/new-activity/", {"new_activity_data": {
            "elapsed_time": 1800 * 1000, "gained_xp": 50, "type": "Push", "day": 1, "training_plan_summary": []
        }}, format = "json")
        self.assertEqual(response.status_code, 201, response.content)
        workout_id = response.json()["activity_id"]

        response = self.api.post("/native-api/upload-friends-activity/", {"activity_id": str(workout_id), "description": "Leg day", "location": "Bratislava", "latitude": "48.14", "longitude": "17.10", "allow_comments": "True"}, format = "multipart")
        self.assertEqual(response.status_code, 201, response.content)
        return RecordedActivity.objects.get(public_id = response.json()["activity_id"])

    def test_shared_workout_copies_server_metrics_and_can_be_shared_once(self):
        activity = self.share_workout()
        self.assertEqual(activity.elapsed_time, 1800)
        self.assertEqual(activity.type, "Push")
        self.assertAlmostEqual(activity.coordinates.y, 48.14)

        response = self.api.post("/native-api/upload-friends-activity/", {"activity_id": str(activity.activity_id)}, format = "multipart")
        self.assertEqual(response.status_code, 400)

    def test_cannot_share_without_a_workout(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        self.api.force_authenticate(self.author)
        photo = SimpleUploadedFile("photo.jpg", b"not-a-workout", content_type = "image/jpeg")

        response = self.api.post("/native-api/upload-friends-activity/", {"description": "Photos only", "selected_media": [photo]}, format = "multipart")
        self.assertEqual(response.status_code, 400)

    def test_cannot_share_someone_elses_workout(self):
        self.api.force_authenticate(self.stranger)
        other = Activity.objects.create(user = self.author, elapsed_time = 60, gained_xp = 1)

        response = self.api.post("/native-api/upload-friends-activity/", {"activity_id": str(other.id)}, format = "multipart")
        self.assertEqual(response.status_code, 404)

    def test_feed_shows_followed_and_own_activities_only(self):
        activity = self.share_workout()

        for user, expected in ((self.author, [activity.public_id]), (self.friend, [activity.public_id]), (self.stranger, [])):
            self.api.force_authenticate(user)
            response = self.api.get("/native-api/get-friends-activity/")
            self.assertEqual(response.status_code, 200, response.content)
            self.assertEqual([one["id"] for one in response.json()["activities"]], expected)

        self.api.force_authenticate(self.friend)
        item = self.api.get("/native-api/get-friends-activity/").json()["activities"][0]
        self.assertEqual(item["workout"]["elapsed_time"], 1800)
        self.assertTrue(item["user"]["has_follow"])

    def test_like_toggle_and_likers_respect_visibility(self):
        activity = self.share_workout()

        self.api.force_authenticate(self.stranger)
        self.assertEqual(self.api.post("/native-api/toggle-friends-activity-like/", {"activity_id": activity.public_id}, format = "json").status_code, 404)

        self.api.force_authenticate(self.friend)
        response = self.api.post("/native-api/toggle-friends-activity-like/", {"activity_id": activity.public_id}, format = "json")
        self.assertEqual(response.json()["likes"], 1)

        response = self.api.post("/native-api/get-users-who-liked-activity/", {"activity_id": activity.public_id}, format = "json")
        self.assertEqual([one["username"] for one in response.json()["users"]], ["activity_friend"])

        response = self.api.post("/native-api/toggle-friends-activity-like/", {"activity_id": activity.public_id}, format = "json")
        self.assertEqual(response.json()["likes"], 0)

    def test_nested_comments_stop_at_level_five(self):
        activity = self.share_workout()
        self.api.force_authenticate(self.friend)

        parent_id = None

        for level in range(1, 6):
            response = self.api.post("/native-api/add-friends-activity-comment/", {"activity_id": activity.public_id, "comment": f"Level {level}", "parent_id": parent_id}, format = "json")
            self.assertEqual(response.status_code, 201, response.content)
            self.assertEqual(response.json()["comment"]["level"], level)
            parent_id = response.json()["comment"]["id"]

        response = self.api.post("/native-api/add-friends-activity-comment/", {"activity_id": activity.public_id, "comment": "Too deep", "parent_id": parent_id}, format = "json")
        self.assertEqual(response.status_code, 400)

        response = self.api.get("/native-api/get-friends-activity-comments/", {"activity_id": activity.public_id})
        self.assertEqual(len(response.json()["visible_comments"]), 5)

        response = self.api.post("/native-api/toggle-friends-activity-comment-like/", {"comment_id": parent_id}, format = "json")
        self.assertTrue(response.json()["has_like"])

    def test_disabled_comments_reject_new_comments(self):
        activity = self.share_workout()
        self.api.post("/native-api/edit-friends-activity-settings/", {"activity_id": activity.public_id, "setting": "allow_comments", "action": False}, format = "json")

        self.api.force_authenticate(self.friend)
        response = self.api.post("/native-api/add-friends-activity-comment/", {"activity_id": activity.public_id, "comment": "Hi"}, format = "json")
        self.assertEqual(response.status_code, 400)

    def test_only_author_can_delete(self):
        from app.models import RecordedActivity
        activity = self.share_workout()

        self.api.force_authenticate(self.friend)
        self.assertEqual(self.api.post("/native-api/delete-friends-activity/", {"activity_id": activity.public_id}, format = "json").status_code, 404)

        self.api.force_authenticate(self.author)
        self.assertEqual(self.api.post("/native-api/delete-friends-activity/", {"activity_id": activity.public_id}, format = "json").status_code, 200)
        self.assertFalse(RecordedActivity.objects.filter(pk = activity.pk).exists())
