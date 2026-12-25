import json
from unittest.mock import patch

from django.conf import settings
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, override_settings
from django.urls import reverse

from core.schemas import CatalogSnapshot, MockTestItem, NoteItem, QuestionItem, SubjectItem, UnitItem
from core.services.mock_parser import parse_mock_csv, parse_mock_json


class ZeroDatabaseAndParserTests(SimpleTestCase):
    def test_no_real_database_configured(self):
        self.assertEqual(settings.DATABASES["default"]["ENGINE"], "django.db.backends.dummy")

    def test_parse_mock_json_valid_and_skips_incomplete(self):
        payload = {
            "title": "DSA Diagnostic",
            "subject": "Data Structures",
            "difficulty": "Challenging",
            "duration_minutes": 25,
            "questions": [
                {
                    "prompt": "Which structure uses LIFO?",
                    "options": {"A": "Queue", "B": "Stack", "C": "Graph", "D": "Heap"},
                    "correct_option": "b",
                    "explanation": "Stack pops the most recently pushed item first.",
                },
                {
                    "prompt": "Incomplete question missing options",
                    "options": {"A": "Only A"},
                    "correct_option": "A",
                },
            ],
        }
        item, warnings = parse_mock_json(
            json.dumps(payload).encode("utf-8"),
            file_id="json-1",
            filename="dsa_diagnostic.mock.json",
        )
        self.assertEqual(item.title, "DSA Diagnostic")
        self.assertEqual(item.subject_name, "Data Structures")
        self.assertEqual(item.difficulty, "Challenging")
        self.assertEqual(item.duration_minutes, 25)
        self.assertEqual(item.question_count, 1)
        self.assertEqual(item.questions[0].correct_option, "B")
        self.assertEqual(len(warnings), 1)

    def test_parse_mock_csv_with_bom_and_metadata(self):
        csv_text = (
            "\ufefftitle,subject,difficulty,duration_minutes,prompt,option_a,option_b,option_c,option_d,correct_option,explanation\n"
            'OS Quiz,Operating Systems,Easy,12,"FIFO stands for?",First In First Out,Fast IO,File Order,None,A,"Standard queue order."\n'
        )
        item, warnings = parse_mock_csv(
            csv_text.encode("utf-8"),
            file_id="csv-1",
            filename="os_quiz.mock.csv",
        )
        self.assertEqual(warnings, [])
        self.assertEqual(item.title, "OS Quiz")
        self.assertEqual(item.subject_name, "Operating Systems")
        self.assertEqual(item.duration_minutes, 12)
        self.assertEqual(item.question_count, 1)
        self.assertEqual(item.questions[0].correct_option, "A")

    def test_public_routes_render_without_drive_or_db(self):
        for route in ("core:landing", "core:notes", "core:mock_tests"):
            response = self.client.get(reverse(route))
            self.assertEqual(response.status_code, 200)
            # Student-facing pages must stay free of admin/developer plumbing
            self.assertNotContains(response, "GDRIVE_ROOT_FOLDER_ID")
            self.assertNotContains(response, "GDRIVE_API_KEY")
            self.assertNotContains(response, "OAuth2")

    def test_public_routes_reject_post_writes(self):
        for route in ("core:landing", "core:notes", "core:mock_tests"):
            response = self.client.post(reverse(route), {"hack": "nope"})
            self.assertEqual(response.status_code, 405)

    def test_synced_catalog_and_mock_runner(self):
        fake_test = MockTestItem(
            id="file-123",
            title="Networks Mock 1",
            subject_name="Computer Networks",
            subject_slug="computer-networks",
            icon_label="CN",
            difficulty="Moderate",
            duration_minutes=10,
            description="TCP/IP fundamentals.",
            source_format="JSON",
            questions=(
                QuestionItem(
                    order=1,
                    prompt="Which layer handles routing?",
                    options={"A": "Physical", "B": "Data Link", "C": "Network", "D": "Application"},
                    correct_option="C",
                    explanation="IP routing operates at Layer 3 (Network).",
                ),
            ),
        )
        fake_note = NoteItem(
            id="note-1",
            title="Unit 1 - Orbit and Adnexa",
            subject_name="Ocular Anatomy",
            subject_slug="ocular-anatomy",
            icon_label="01",
            unit="01 Orbit and Adnexa",
            file_type="PDF",
            view_url="https://drive.google.com/file/d/note-1/view",
        )
        fake_snapshot = CatalogSnapshot(
            configured=True,
            source="gdrive",
            title="Part I: COA & COSA Theory Syllabus (60 Marks)",
            subjects=(
                SubjectItem(
                    id="folder-1",
                    name="Ocular Anatomy",
                    slug="ocular-anatomy",
                    icon_label="01",
                    description="Bony orbit, eyelids, and eyeball coats.",
                    note_count=1,
                    test_count=1,
                    order_key="01",
                    units=(
                        UnitItem(
                            id="unit-1",
                            code="01",
                            name="Orbit and Adnexa",
                            slug="orbit-and-adnexa",
                            summary="Bony orbit walls and lacrimal apparatus.",
                            drive_url="https://drive.google.com/drive/folders/unit-1",
                            notes=(fake_note,),
                        ),
                    ),
                ),
            ),
            notes=(fake_note,),
            mock_tests=(fake_test,),
        )

        with patch("core.views.load_catalog", return_value=fake_snapshot), patch(
            "core.views.get_mock_test_by_id", return_value=fake_test
        ):
            landing = self.client.get(reverse("core:landing"))
            self.assertContains(landing, "Ocular Anatomy")
            self.assertContains(landing, "COA &amp; COSA Theory Syllabus")

            notes = self.client.get(reverse("core:notes"))
            self.assertContains(notes, "Orbit and Adnexa")
            self.assertContains(notes, "Unit 1 - Orbit and Adnexa")

            runner = self.client.get(reverse("core:mock_test_runner", args=["file-123"]))
            self.assertEqual(runner.status_code, 200)
            self.assertContains(runner, "Networks Mock 1")
            self.assertContains(runner, "exam-buddy-quiz-data")


class AdminPortalSecurityTests(SimpleTestCase):
    def _sample_snapshot(self):
        note = NoteItem(
            id="note-abc",
            title="Orbit Notes",
            subject_name="Ocular Anatomy",
            subject_slug="ocular-anatomy",
            icon_label="01",
            unit="01 Orbit and Adnexa",
            file_type="PDF",
            view_url="https://drive.google.com/file/d/note-abc/view",
        )
        return CatalogSnapshot(
            configured=True,
            source="gdrive",
            title="COA & COSA",
            subjects=(
                SubjectItem(
                    id="subj-1",
                    name="Ocular Anatomy",
                    slug="ocular-anatomy",
                    icon_label="01",
                    note_count=1,
                    test_count=0,
                    order_key="01",
                    units=(
                        UnitItem(
                            id="unit-1",
                            code="01",
                            name="Orbit and Adnexa",
                            slug="orbit-and-adnexa",
                            notes=(note,),
                        ),
                    ),
                ),
            ),
            notes=(note,),
            mock_tests=(),
        )

    def setUp(self):
        cache.clear()

    def test_portal_redirects_when_unauthenticated(self):
        resp = self.client.get(reverse("core:admin_portal"))
        self.assertRedirects(resp, reverse("core:admin_login"))

        for route in (
            "core:admin_upload",
            "core:admin_rename_file",
            "core:admin_replace_file",
            "core:admin_create_folder",
            "core:admin_delete_file",
            "core:admin_refresh",
        ):
            r = self.client.post(reverse(route))
            self.assertRedirects(r, reverse("core:admin_login"))

        guide_resp = self.client.get(reverse("core:format_guide"))
        self.assertRedirects(guide_resp, reverse("core:admin_login"))

    @override_settings(ADMIN_USERNAME="", ADMIN_PASSWORD="")
    def test_login_fails_closed_when_unconfigured(self):
        resp = self.client.post(reverse("core:admin_login"), {"username": "admin", "password": "secret"})
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "ADMIN_USERNAME")

    @override_settings(
        ADMIN_USERNAME="owner",
        ADMIN_PASSWORD="strong-password-123",
        GDRIVE_ROOT_FOLDER_ID="root-1",
        GDRIVE_OAUTH_CLIENT_ID="cid",
        GDRIVE_OAUTH_CLIENT_SECRET="csec",
        GDRIVE_OAUTH_REFRESH_TOKEN="rtok",
    )
    def test_login_upload_validation_and_actions(self):
        # Login sets HttpOnly cookie and grants dashboard access
        login_resp = self.client.post(
            reverse("core:admin_login"),
            {"username": "owner", "password": "strong-password-123"},
        )
        self.assertRedirects(login_resp, reverse("core:admin_portal"), fetch_redirect_response=False)
        cookie = self.client.cookies.get(settings.ADMIN_COOKIE_NAME)
        self.assertIsNotNone(cookie)
        self.assertTrue(cookie["httponly"])

        snap = self._sample_snapshot()
        with patch("core.admin_views.load_catalog", return_value=snap):
            dash = self.client.get(reverse("core:admin_portal"))
            self.assertEqual(dash.status_code, 200)
            self.assertContains(dash, "Upload Notes or Mock Test Files")
            self.assertContains(dash, "Unit 01 — Orbit and Adnexa")
            self.assertContains(dash, "Syllabus Coverage Checklist")
            self.assertContains(dash, "Needs mock test")

            guide = self.client.get(reverse("core:format_guide"))
            self.assertEqual(guide.status_code, 200)
            self.assertContains(guide, "GDRIVE_ROOT_FOLDER_ID")

            # Reject arbitrary folder outside Exam Buddy
            with patch("core.admin_views.upload_file_to_folder") as mock_upload:
                bad_folder = self.client.post(
                    reverse("core:admin_upload"),
                    {
                        "folder_id": "evil-folder-id",
                        "files": SimpleUploadedFile("note.pdf", b"%PDF-1.4", content_type="application/pdf"),
                    },
                )
                self.assertRedirects(bad_folder, reverse("core:admin_portal"), fetch_redirect_response=False)
                mock_upload.assert_not_called()

            # Reject disallowed extension
            with patch("core.admin_views.upload_file_to_folder") as mock_upload:
                bad_ext = self.client.post(
                    reverse("core:admin_upload"),
                    {
                        "folder_id": "unit-1",
                        "files": SimpleUploadedFile("malware.exe", b"MZ", content_type="application/octet-stream"),
                    },
                )
                self.assertRedirects(bad_ext, reverse("core:admin_portal"), fetch_redirect_response=False)
                mock_upload.assert_not_called()

            # Valid upload calls Drive helper with chosen unit folder
            with patch(
                "core.admin_views.upload_file_to_folder",
                return_value={"id": "new-1", "name": "Cornea.pdf"},
            ) as mock_upload:
                ok_upload = self.client.post(
                    reverse("core:admin_upload"),
                    {
                        "folder_id": "unit-1",
                        "custom_name": "Cornea",
                        "files": SimpleUploadedFile("raw.pdf", b"%PDF-1.4", content_type="application/pdf"),
                    },
                )
                self.assertRedirects(ok_upload, reverse("core:admin_portal"), fetch_redirect_response=False)
                mock_upload.assert_called_once()
                self.assertEqual(mock_upload.call_args.kwargs["folder_id"], "unit-1")
                self.assertEqual(mock_upload.call_args.kwargs["filename"], "Cornea.pdf")

            # Reject trashing file outside catalog
            with patch("core.admin_views.trash_file_in_drive") as mock_trash:
                bad_del = self.client.post(reverse("core:admin_delete_file"), {"file_id": "unknown-999"})
                self.assertRedirects(bad_del, reverse("core:admin_portal"), fetch_redirect_response=False)
                mock_trash.assert_not_called()

            # Valid trash moves file safely to Drive Trash
            with patch(
                "core.admin_views.trash_file_in_drive",
                return_value={"id": "note-abc", "name": "Orbit Notes.pdf", "trashed": True},
            ) as mock_trash:
                ok_del = self.client.post(reverse("core:admin_delete_file"), {"file_id": "note-abc"})
                self.assertRedirects(ok_del, reverse("core:admin_portal"), fetch_redirect_response=False)
                mock_trash.assert_called_once_with("note-abc")

            # Create folder calls Drive helper
            with patch(
                "core.admin_views.create_folder_in_drive",
                return_value={"id": "new-dir", "name": "05_Case_Studies"},
            ) as mock_mkdir:
                ok_dir = self.client.post(
                    reverse("core:admin_create_folder"),
                    {"parent_folder_id": "subj-1", "folder_name": "05_Case_Studies"},
                )
                self.assertRedirects(ok_dir, reverse("core:admin_portal"), fetch_redirect_response=False)
                mock_mkdir.assert_called_once_with("subj-1", "05_Case_Studies")

            # Rename rejects unknown file and accepts catalog file
            with patch("core.admin_views.rename_file_in_drive") as mock_ren:
                bad_ren = self.client.post(
                    reverse("core:admin_rename_file"),
                    {"file_id": "unknown-999", "new_name": "New.pdf"},
                )
                self.assertRedirects(bad_ren, reverse("core:admin_portal"), fetch_redirect_response=False)
                mock_ren.assert_not_called()

            with patch(
                "core.admin_views.rename_file_in_drive",
                return_value={"id": "note-abc", "name": "Orbit_v2.pdf"},
            ) as mock_ren:
                ok_ren = self.client.post(
                    reverse("core:admin_rename_file"),
                    {"file_id": "note-abc", "new_name": "Orbit_v2.pdf"},
                )
                self.assertRedirects(ok_ren, reverse("core:admin_portal"), fetch_redirect_response=False)
                mock_ren.assert_called_once_with("note-abc", "Orbit_v2.pdf")

            # Mock test pre-upload validation rejects malformed JSON before hitting Drive
            with patch("core.admin_views.upload_file_to_folder") as mock_upload:
                bad_mock = self.client.post(
                    reverse("core:admin_upload"),
                    {
                        "folder_id": "unit-1",
                        "files": SimpleUploadedFile("bad.mock.json", b"{not valid json", content_type="application/json"),
                    },
                )
                self.assertRedirects(bad_mock, reverse("core:admin_portal"), fetch_redirect_response=False)
                mock_upload.assert_not_called()

            # Valid mock JSON passes validation and uploads
            valid_mock_json = json.dumps(
                {
                    "title": "Orbit Quiz",
                    "questions": [
                        {
                            "prompt": "How many bones form the orbit?",
                            "options": {"A": "5", "B": "6", "C": "7", "D": "8"},
                            "correct_option": "C",
                        }
                    ],
                }
            ).encode("utf-8")
            with patch(
                "core.admin_views.upload_file_to_folder",
                return_value={"id": "mock-new", "name": "orbit.mock.json"},
            ) as mock_upload:
                ok_mock = self.client.post(
                    reverse("core:admin_upload"),
                    {
                        "folder_id": "unit-1",
                        "files": SimpleUploadedFile("orbit.mock.json", valid_mock_json, content_type="application/json"),
                    },
                )
                self.assertRedirects(ok_mock, reverse("core:admin_portal"), fetch_redirect_response=False)
                mock_upload.assert_called_once()

            # Replace rejects empty/invalid mock and succeeds with valid PDF
            with patch("core.admin_views.replace_file_in_drive") as mock_rep:
                bad_rep = self.client.post(
                    reverse("core:admin_replace_file"),
                    {
                        "file_id": "note-abc",
                        "keep_name": "broken.mock.csv",
                        "file": SimpleUploadedFile("broken.mock.csv", b"prompt,option_a\nonly,one", content_type="text/csv"),
                    },
                )
                self.assertRedirects(bad_rep, reverse("core:admin_portal"), fetch_redirect_response=False)
                mock_rep.assert_not_called()

            with patch(
                "core.admin_views.replace_file_in_drive",
                return_value={"id": "note-abc", "name": "Orbit Notes.pdf"},
            ) as mock_rep:
                ok_rep = self.client.post(
                    reverse("core:admin_replace_file"),
                    {
                        "file_id": "note-abc",
                        "keep_name": "Orbit Notes.pdf",
                        "file": SimpleUploadedFile("updated.pdf", b"%PDF-1.7 new", content_type="application/pdf"),
                    },
                )
                self.assertRedirects(ok_rep, reverse("core:admin_portal"), fetch_redirect_response=False)
                mock_rep.assert_called_once()

    @override_settings(
        ADMIN_USERNAME="owner",
        ADMIN_PASSWORD="strong-password-123",
        ADMIN_MAX_LOGIN_ATTEMPTS=3,
        ADMIN_LOCKOUT_SECONDS=600,
    )
    def test_failed_login_rate_limit_locks_out_ip(self):
        r1 = self.client.post(reverse("core:admin_login"), {"username": "owner", "password": "wrong"})
        self.assertEqual(r1.status_code, 200)
        self.assertContains(r1, "2 attempt(s) left")

        r2 = self.client.post(reverse("core:admin_login"), {"username": "owner", "password": "wrong"})
        self.assertEqual(r2.status_code, 200)
        self.assertContains(r2, "1 attempt(s) left")

        r3 = self.client.post(reverse("core:admin_login"), {"username": "owner", "password": "wrong"})
        self.assertEqual(r3.status_code, 429)
        self.assertContains(r3, "locked", status_code=429)

        # Even correct password is blocked while locked out
        r4 = self.client.post(
            reverse("core:admin_login"),
            {"username": "owner", "password": "strong-password-123"},
        )
        self.assertEqual(r4.status_code, 429)

    @override_settings(
        ADMIN_USERNAME="owner",
        ADMIN_PASSWORD="strong-password-123",
    )
    def test_portal_surfaces_catalog_warnings(self):
        self.client.post(
            reverse("core:admin_login"),
            {"username": "owner", "password": "strong-password-123"},
        )
        snap = CatalogSnapshot(
            configured=True,
            source="gdrive",
            title="COA & COSA",
            warnings=("bad_quiz.mock.json: skipped incomplete question #3.",),
            synced_at="Dec 26, 2026 · 01:15 UTC",
        )
        with patch("core.admin_views.load_catalog", return_value=snap):
            resp = self.client.get(reverse("core:admin_portal"))
            self.assertEqual(resp.status_code, 200)
            self.assertContains(resp, "bad_quiz.mock.json: skipped incomplete question #3.")
            self.assertContains(resp, "Last synced: Dec 26, 2026")
            self.assertContains(resp, "Sync Now")
