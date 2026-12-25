"""
Read-only Google Drive integration for Exam Buddy (zero database required).

Supports two free, read-only auth modes:
1. GDRIVE_API_KEY:
   Best when the Drive root folder is shared as "Anyone with the link can view".
   Uses Python stdlib urllib (no extra dependencies).
2. GDRIVE_SERVICE_ACCOUNT_FILE / GDRIVE_SERVICE_ACCOUNT_JSON:
   Best when the Drive root folder is kept PRIVATE and shared only with the
   service account email (Viewer role). Requires optional `google-auth` & `requests`.

Security note:
This module only ever performs read-only operations against Google Drive.
"""
from __future__ import annotations

import json
import logging
import mimetypes
import re
import urllib.error
import urllib.parse
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from django.conf import settings
from django.core.cache import cache

from core.schemas import CatalogSnapshot, MockTestItem, NoteItem, SubjectItem, UnitItem
from core.services.mock_parser import make_icon_label, parse_mock_file, slugify_label

logger = logging.getLogger(__name__)

DRIVE_API_BASE = "https://www.googleapis.com/drive/v3/files"
DRIVE_UPLOAD_BASE = "https://www.googleapis.com/upload/drive/v3/files"
OAUTH_TOKEN_URL = "https://oauth2.googleapis.com/token"
FOLDER_MIME = "application/vnd.google-apps.folder"
SHEET_MIME = "application/vnd.google-apps.spreadsheet"
DOC_MIME = "application/vnd.google-apps.document"
SLIDES_MIME = "application/vnd.google-apps.presentation"
MOCK_FOLDER_NAMES = {"_mock_tests", "mock_tests", "mock tests"}
README_NAMES = {"readme_notes.txt", "readme.txt", "readme.md"}

CACHE_KEY_CATALOG = "exam_buddy:gdrive:catalog:v2"


def _humanize_folder_name(raw_name: str) -> tuple[str, str, str]:
    """Convert '01_Ocular_Anatomy_and_Embryology' -> ('01', 'Ocular Anatomy and Embryology', '01')."""
    cleaned = raw_name.strip()
    match = re.match(r"^(\d{1,2})[_\-\s]+(.+)$", cleaned)
    if match:
        code = match.group(1).zfill(2)
        title = match.group(2)
    else:
        code = ""
        title = cleaned
    title = re.sub(r"[_]+", " ", title)
    title = re.sub(r"\s+", " ", title).strip()
    order_key = code if code else "99"
    badge = code if code else make_icon_label(title)
    return badge, title, order_key


def _file_type_label(mime_type: str, filename: str) -> str:
    lower = filename.lower()
    if mime_type == "application/pdf" or lower.endswith(".pdf"):
        return "PDF"
    if mime_type == DOC_MIME:
        return "Google Doc"
    if mime_type == SLIDES_MIME:
        return "Slides"
    if mime_type == SHEET_MIME:
        return "Sheet"
    if lower.endswith((".md", ".markdown")):
        return "Markdown"
    if lower.endswith(".txt"):
        return "Text"
    if lower.endswith((".doc", ".docx")):
        return "Word"
    if lower.endswith((".ppt", ".pptx")):
        return "Slides"
    if lower.endswith((".png", ".jpg", ".jpeg", ".webp")):
        return "Image"
    return "File"


def _format_modified(iso_str: str) -> str:
    if not iso_str:
        return ""
    try:
        dt = datetime.fromisoformat(iso_str.replace("Z", "+00:00"))
        return dt.strftime("%b %d, %Y")
    except ValueError:
        return ""


def _is_mock_test_file(file_meta: dict, parent_is_mock_folder: bool = False) -> bool:
    name_lower = str(file_meta.get("name", "")).lower()
    mime = str(file_meta.get("mimeType", ""))
    if name_lower.endswith((".mock.json", ".mock.csv")):
        return True
    if parent_is_mock_folder and (
        name_lower.endswith((".json", ".csv")) or mime == SHEET_MIME
    ):
        return True
    if mime == SHEET_MIME and "mock" in name_lower:
        return True
    return False


def _strip_extension(filename: str) -> str:
    for ext in (".pdf", ".docx", ".doc", ".pptx", ".ppt", ".md", ".txt", ".markdown", ".png", ".jpg", ".jpeg", ".webp"):
        if filename.lower().endswith(ext):
            return filename[: -len(ext)].strip()
    return filename.strip()


def _parse_readme_summary(text: str) -> tuple[str, dict[str, str]]:
    """Extract clean title/summary bullets from a README_notes.txt file."""
    lines = [line.strip() for line in text.splitlines()]
    headline = ""
    unit_blurbs: dict[str, str] = {}
    body_parts: list[str] = []

    for line in lines:
        if not line or set(line) <= {"=", "-"}:
            continue
        if not headline and not line.startswith("-"):
            headline = line
            continue
        bullet_match = re.match(r"^[-*]\s+(\d{1,2})\s+([^:]+):\s*(.+)$", line)
        if bullet_match:
            code = bullet_match.group(1).zfill(2)
            blurb = bullet_match.group(3).strip()
            unit_blurbs[code] = blurb
            continue
        if line.lower().startswith("notes / files to add"):
            break
        if line.startswith("-"):
            cleaned = line.lstrip("-* ").strip()
            if cleaned:
                body_parts.append(cleaned)
        else:
            body_parts.append(line)

    summary = " ".join(body_parts[:2]).strip()
    return headline, unit_blurbs if unit_blurbs else ({"_summary": summary} if summary else {})


def _drive_auth_mode() -> str:
    if settings.GDRIVE_SERVICE_ACCOUNT_JSON or settings.GDRIVE_SERVICE_ACCOUNT_FILE:
        return "service_account"
    if settings.GDRIVE_API_KEY:
        return "api_key"
    return ""


def is_drive_configured() -> bool:
    return bool(settings.GDRIVE_ROOT_FOLDER_ID and _drive_auth_mode())


def get_drive_folder_url() -> str:
    if settings.GDRIVE_PUBLIC_FOLDER_URL:
        return settings.GDRIVE_PUBLIC_FOLDER_URL
    if settings.GDRIVE_ROOT_FOLDER_ID:
        return f"https://drive.google.com/drive/folders/{settings.GDRIVE_ROOT_FOLDER_ID}"
    return ""


def get_drive_write_mode() -> str:
    if (
        settings.GDRIVE_OAUTH_CLIENT_ID
        and settings.GDRIVE_OAUTH_CLIENT_SECRET
        and settings.GDRIVE_OAUTH_REFRESH_TOKEN
    ):
        return "oauth"
    if settings.GDRIVE_SERVICE_ACCOUNT_JSON or settings.GDRIVE_SERVICE_ACCOUNT_FILE:
        return "service_account"
    return ""


def is_drive_write_configured() -> bool:
    return bool(settings.GDRIVE_ROOT_FOLDER_ID and get_drive_write_mode())


def invalidate_catalog_cache() -> None:
    cache.delete(CACHE_KEY_CATALOG)


def _get_service_account_headers(scopes: list[str] | None = None) -> dict[str, str]:
    try:
        from google.auth.transport.requests import Request
        from google.oauth2 import service_account
    except ImportError as exc:
        raise RuntimeError(
            "Service account mode requires optional packages: pip install google-auth requests"
        ) from exc

    use_scopes = scopes or ["https://www.googleapis.com/auth/drive.readonly"]
    if settings.GDRIVE_SERVICE_ACCOUNT_JSON:
        info = json.loads(settings.GDRIVE_SERVICE_ACCOUNT_JSON)
        creds = service_account.Credentials.from_service_account_info(info, scopes=use_scopes)
    else:
        creds = service_account.Credentials.from_service_account_file(
            settings.GDRIVE_SERVICE_ACCOUNT_FILE,
            scopes=use_scopes,
        )
    creds.refresh(Request())
    return {"Authorization": f"Bearer {creds.token}"}


def _get_oauth_write_headers() -> dict[str, str]:
    form_data = urllib.parse.urlencode(
        {
            "client_id": settings.GDRIVE_OAUTH_CLIENT_ID,
            "client_secret": settings.GDRIVE_OAUTH_CLIENT_SECRET,
            "refresh_token": settings.GDRIVE_OAUTH_REFRESH_TOKEN,
            "grant_type": "refresh_token",
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        OAUTH_TOKEN_URL,
        data=form_data,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            token_payload = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = _extract_google_error(exc)
        raise RuntimeError(f"OAuth2 token refresh failed: {detail}") from exc

    access_token = token_payload.get("access_token", "")
    if not access_token:
        raise RuntimeError("OAuth2 token response did not include an access_token.")
    return {"Authorization": f"Bearer {access_token}"}


def _get_write_headers() -> dict[str, str]:
    mode = get_drive_write_mode()
    if mode == "oauth":
        return _get_oauth_write_headers()
    if mode == "service_account":
        return _get_service_account_headers(scopes=["https://www.googleapis.com/auth/drive"])
    raise RuntimeError(
        "Google Drive uploads are not configured yet. Add OAuth2 credentials "
        "(GDRIVE_OAUTH_CLIENT_ID, GDRIVE_OAUTH_CLIENT_SECRET, GDRIVE_OAUTH_REFRESH_TOKEN) "
        "or a Service Account JSON to your .env file."
    )


def _extract_google_error(exc: urllib.error.HTTPError) -> str:
    body = exc.read().decode("utf-8", errors="replace")
    try:
        payload = json.loads(body)
        err = payload.get("error")
        if isinstance(err, dict):
            return err.get("message") or str(err)
        if isinstance(err, str):
            return payload.get("error_description") or err
    except Exception:
        pass
    return f"HTTP {exc.code}: {body[:200]}"


def get_allowed_folder_ids(snapshot: CatalogSnapshot | None = None) -> set[str]:
    snap = snapshot or load_catalog()
    ids = set()
    if settings.GDRIVE_ROOT_FOLDER_ID:
        ids.add(settings.GDRIVE_ROOT_FOLDER_ID)
    for subj in snap.subjects:
        if subj.id and not subj.id.endswith("-general"):
            ids.add(subj.id)
        for unit in subj.units:
            if unit.id and not unit.id.endswith("-general"):
                ids.add(unit.id)
    return ids


def sanitize_upload_filename(filename: str) -> str:
    cleaned = filename.replace("\\", "/").split("/")[-1].strip()
    cleaned = re.sub(r'[\r\n\t\x00-\x1f<>:"|?*]+', "_", cleaned)
    return cleaned or "uploaded_file"


def upload_file_to_folder(
    folder_id: str,
    filename: str,
    content_bytes: bytes,
    content_type: str = "",
) -> dict:
    """Upload a file into a specific Google Drive folder using multipart/related upload."""
    headers = _get_write_headers()
    safe_name = sanitize_upload_filename(filename)
    guessed_mime = content_type or mimetypes.guess_type(safe_name)[0] or "application/octet-stream"

    boundary = f"exam_buddy_{uuid.uuid4().hex}"
    metadata = json.dumps({"name": safe_name, "parents": [folder_id]}).encode("utf-8")

    body = b"".join(
        [
            f"--{boundary}\r\n".encode("utf-8"),
            b"Content-Type: application/json; charset=UTF-8\r\n\r\n",
            metadata,
            b"\r\n",
            f"--{boundary}\r\n".encode("utf-8"),
            f"Content-Type: {guessed_mime}\r\n\r\n".encode("utf-8"),
            content_bytes,
            b"\r\n",
            f"--{boundary}--\r\n".encode("utf-8"),
        ]
    )

    params = urllib.parse.urlencode(
        {
            "uploadType": "multipart",
            "fields": "id, name, mimeType, webViewLink",
            "supportsAllDrives": "true",
        }
    )
    req_headers = {
        **headers,
        "Content-Type": f"multipart/related; boundary={boundary}",
        "Content-Length": str(len(body)),
    }
    req = urllib.request.Request(f"{DRIVE_UPLOAD_BASE}?{params}", data=body, headers=req_headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            result = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"Drive upload failed: {_extract_google_error(exc)}") from exc

    invalidate_catalog_cache()
    return result


def create_folder_in_drive(parent_folder_id: str, folder_name: str) -> dict:
    """Create a new Subject or Unit folder inside Google Drive."""
    headers = _get_write_headers()
    clean_name = re.sub(r"[\r\n\t\x00-\x1f]+", " ", folder_name).strip()
    if not clean_name:
        raise ValueError("Folder name cannot be empty.")

    payload = json.dumps(
        {
            "name": clean_name,
            "mimeType": FOLDER_MIME,
            "parents": [parent_folder_id],
        }
    ).encode("utf-8")
    params = urllib.parse.urlencode(
        {
            "fields": "id, name, webViewLink",
            "supportsAllDrives": "true",
        }
    )
    req_headers = {
        **headers,
        "Content-Type": "application/json; charset=UTF-8",
    }
    req = urllib.request.Request(f"{DRIVE_API_BASE}?{params}", data=payload, headers=req_headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            result = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"Could not create folder: {_extract_google_error(exc)}") from exc

    invalidate_catalog_cache()
    return result


def rename_file_in_drive(file_id: str, new_name: str) -> dict:
    """Rename an existing file in Google Drive (requires full drive scope for manual uploads)."""
    headers = _get_write_headers()
    safe_name = sanitize_upload_filename(new_name)
    if not safe_name or safe_name == "uploaded_file":
        raise ValueError("Please provide a valid new filename.")
    payload = json.dumps({"name": safe_name}).encode("utf-8")
    params = urllib.parse.urlencode({"fields": "id, name, webViewLink", "supportsAllDrives": "true"})
    req_headers = {
        **headers,
        "Content-Type": "application/json; charset=UTF-8",
    }
    req = urllib.request.Request(
        f"{DRIVE_API_BASE}/{file_id}?{params}",
        data=payload,
        headers=req_headers,
        method="PATCH",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            result = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"Could not rename file: {_extract_google_error(exc)}") from exc

    invalidate_catalog_cache()
    return result


def replace_file_in_drive(
    file_id: str,
    content_bytes: bytes,
    *,
    filename: str = "",
    content_type: str = "",
) -> dict:
    """Replace an existing Drive file's content in-place (keeps the exact same file ID & share link)."""
    headers = _get_write_headers()
    safe_name = sanitize_upload_filename(filename) if filename else ""
    guessed_mime = (
        content_type
        or (mimetypes.guess_type(safe_name)[0] if safe_name else None)
        or "application/octet-stream"
    )

    boundary = f"exam_buddy_replace_{uuid.uuid4().hex}"
    meta_dict = {"name": safe_name} if safe_name else {}
    metadata = json.dumps(meta_dict).encode("utf-8")

    body = b"".join(
        [
            f"--{boundary}\r\n".encode("utf-8"),
            b"Content-Type: application/json; charset=UTF-8\r\n\r\n",
            metadata,
            b"\r\n",
            f"--{boundary}\r\n".encode("utf-8"),
            f"Content-Type: {guessed_mime}\r\n\r\n".encode("utf-8"),
            content_bytes,
            b"\r\n",
            f"--{boundary}--\r\n".encode("utf-8"),
        ]
    )

    params = urllib.parse.urlencode(
        {
            "uploadType": "multipart",
            "fields": "id, name, mimeType, webViewLink",
            "supportsAllDrives": "true",
        }
    )
    req_headers = {
        **headers,
        "Content-Type": f"multipart/related; boundary={boundary}",
        "Content-Length": str(len(body)),
    }
    req = urllib.request.Request(
        f"{DRIVE_UPLOAD_BASE}/{file_id}?{params}",
        data=body,
        headers=req_headers,
        method="PATCH",
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            result = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"Could not replace file: {_extract_google_error(exc)}") from exc

    invalidate_catalog_cache()
    return result


def trash_file_in_drive(file_id: str) -> dict:
    """Safely move an Exam Buddy Drive file to Google Drive Trash."""
    headers = _get_write_headers()
    payload = json.dumps({"trashed": True}).encode("utf-8")
    params = urllib.parse.urlencode({"fields": "id, name, trashed", "supportsAllDrives": "true"})
    req_headers = {
        **headers,
        "Content-Type": "application/json; charset=UTF-8",
    }
    req = urllib.request.Request(
        f"{DRIVE_API_BASE}/{file_id}?{params}",
        data=payload,
        headers=req_headers,
        method="PATCH",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            result = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"Could not remove file: {_extract_google_error(exc)}") from exc

    invalidate_catalog_cache()
    return result


def _http_get_bytes(url: str, params: dict[str, str], headers: dict[str, str]) -> bytes:
    full_url = f"{url}?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(full_url, headers=headers, method="GET")
    with urllib.request.urlopen(req, timeout=15) as response:
        return response.read()


def _list_folder_children(folder_id: str, headers: dict[str, str], use_api_key: bool) -> list[dict]:
    items: list[dict] = []
    page_token = ""
    while True:
        params = {
            "q": f"'{folder_id}' in parents and trashed = false",
            "fields": "nextPageToken, files(id, name, mimeType, webViewLink, webContentLink, modifiedTime, description)",
            "pageSize": "100",
            "orderBy": "folder,name",
            "supportsAllDrives": "true",
            "includeItemsFromAllDrives": "true",
        }
        if use_api_key:
            params["key"] = settings.GDRIVE_API_KEY
        if page_token:
            params["pageToken"] = page_token

        raw = _http_get_bytes(DRIVE_API_BASE, params, headers)
        data = json.loads(raw.decode("utf-8"))
        items.extend(data.get("files", []))
        page_token = data.get("nextPageToken", "")
        if not page_token:
            break
    return items


def _download_file_bytes(file_meta: dict, headers: dict[str, str], use_api_key: bool) -> bytes:
    file_id = file_meta["id"]
    mime = file_meta.get("mimeType", "")
    if mime == SHEET_MIME:
        url = f"{DRIVE_API_BASE}/{file_id}/export"
        params = {"mimeType": "text/csv"}
    else:
        url = f"{DRIVE_API_BASE}/{file_id}"
        params = {"alt": "media", "supportsAllDrives": "true"}

    if use_api_key:
        params["key"] = settings.GDRIVE_API_KEY

    return _http_get_bytes(url, params, headers)


def load_catalog(*, force_refresh: bool = False) -> CatalogSnapshot:
    """Load organized subjects, units, notes, README summaries, and mock tests from Drive."""
    if not is_drive_configured():
        return CatalogSnapshot(configured=False, source="unconfigured")

    if not force_refresh:
        cached = cache.get(CACHE_KEY_CATALOG)
        if cached is not None:
            return cached

    auth_mode = _drive_auth_mode()
    use_api_key = auth_mode == "api_key"

    try:
        headers = {} if use_api_key else _get_service_account_headers()
        root_children = _list_folder_children(settings.GDRIVE_ROOT_FOLDER_ID, headers, use_api_key)

        catalog_title = "Exam Buddy Syllabus"
        notes: list[NoteItem] = []
        mock_tests: list[MockTestItem] = []
        warnings: list[str] = []
        subjects_list: list[SubjectItem] = []

        # Collect top-level folders and root files
        subject_folders = []
        mock_folders = []
        root_readme = None
        root_misc_files = []

        for entry in root_children:
            name = entry.get("name", "").strip()
            mime = entry.get("mimeType", "")
            if mime == FOLDER_MIME:
                if name.lower() in MOCK_FOLDER_NAMES:
                    mock_folders.append(entry)
                else:
                    subject_folders.append(entry)
            elif name.lower() in README_NAMES:
                root_readme = entry
            else:
                root_misc_files.append(entry)

        # Fetch root README title + all subject folder contents in parallel
        def fetch_readme_text(file_meta: dict) -> str:
            try:
                return _download_file_bytes(file_meta, headers, use_api_key).decode("utf-8", errors="replace")
            except Exception as exc:
                logger.debug("Could not read README %s: %s", file_meta.get("name"), exc)
                return ""

        with ThreadPoolExecutor(max_workers=8) as pool:
            root_readme_future = pool.submit(fetch_readme_text, root_readme) if root_readme else None
            subject_children_futures = {
                folder["id"]: pool.submit(_list_folder_children, folder["id"], headers, use_api_key)
                for folder in subject_folders
            }
            mock_folder_futures = {
                folder["id"]: pool.submit(_list_folder_children, folder["id"], headers, use_api_key)
                for folder in mock_folders
            }

            if root_readme_future:
                headline, _ = _parse_readme_summary(root_readme_future.result())
                if headline:
                    catalog_title = headline

            # Gather unit folders and subject README files for a second parallel batch
            subject_children_map = {fid: fut.result() for fid, fut in subject_children_futures.items()}
            unit_children_futures = {}
            subject_readme_futures = {}

            for folder in subject_folders:
                for child in subject_children_map[folder["id"]]:
                    cname = child.get("name", "").strip()
                    cmime = child.get("mimeType", "")
                    if cmime == FOLDER_MIME:
                        unit_children_futures[child["id"]] = pool.submit(
                            _list_folder_children, child["id"], headers, use_api_key
                        )
                    elif cname.lower() in README_NAMES:
                        subject_readme_futures[folder["id"]] = pool.submit(fetch_readme_text, child)

            unit_children_map = {uid: fut.result() for uid, fut in unit_children_futures.items()}
            subject_readme_map = {fid: fut.result() for fid, fut in subject_readme_futures.items()}
            mock_folder_children_map = {fid: fut.result() for fid, fut in mock_folder_futures.items()}

        def handle_mock_file(file_meta: dict, fallback_subject: str) -> MockTestItem | None:
            file_id = file_meta["id"]
            filename = file_meta.get("name", "Untitled")
            mime = file_meta.get("mimeType", "")
            view_url = file_meta.get("webViewLink") or f"https://drive.google.com/file/d/{file_id}/view"
            try:
                raw_bytes = _download_file_bytes(file_meta, headers, use_api_key)
                test_item, file_warnings = parse_mock_file(
                    raw_bytes,
                    file_id=file_id,
                    filename=filename,
                    mime_type=mime,
                    fallback_subject=fallback_subject,
                    view_url=view_url,
                )
                warnings.extend(file_warnings)
                if test_item.question_count > 0:
                    mock_tests.append(test_item)
                    return test_item
                warnings.append(f"{filename}: no valid questions found.")
            except Exception as exc:
                warnings.append(f"Could not parse mock test '{filename}': {exc}")
            return None

        # Process root-level mock test folders & loose files
        subject_extra_tests: dict[str, int] = {}
        for mfolder in mock_folders:
            for entry in mock_folder_children_map[mfolder["id"]]:
                if entry.get("mimeType") != FOLDER_MIME and _is_mock_test_file(entry, parent_is_mock_folder=True):
                    parsed = handle_mock_file(entry, "General")
                    if parsed:
                        subject_extra_tests[parsed.subject_slug] = subject_extra_tests.get(parsed.subject_slug, 0) + 1

        for entry in root_misc_files:
            if _is_mock_test_file(entry, parent_is_mock_folder=False):
                parsed = handle_mock_file(entry, "General")
                if parsed:
                    subject_extra_tests[parsed.subject_slug] = subject_extra_tests.get(parsed.subject_slug, 0) + 1

        # Build subjects -> units -> notes
        for folder in subject_folders:
            raw_name = folder.get("name", "").strip()
            badge, clean_name, order_key = _humanize_folder_name(raw_name)
            subj_slug = slugify_label(clean_name)
            subj_url = folder.get("webViewLink") or f"https://drive.google.com/drive/folders/{folder['id']}"

            readme_text = subject_readme_map.get(folder["id"], "")
            _, readme_info = _parse_readme_summary(readme_text) if readme_text else ("", {})
            unit_blurbs = {k: v for k, v in readme_info.items() if k != "_summary"}

            subj_description = readme_info.get("_summary", "")
            if not subj_description and unit_blurbs:
                first_keys = sorted(unit_blurbs.keys())[:2]
                subj_description = " ".join(unit_blurbs[k] for k in first_keys)

            subj_units: list[UnitItem] = []
            subj_notes_count = 0
            subj_tests_count = 0
            direct_notes: list[NoteItem] = []

            for child in subject_children_map[folder["id"]]:
                cname = child.get("name", "").strip()
                cmime = child.get("mimeType", "")

                if cmime == FOLDER_MIME:
                    is_mock_sub = cname.lower() in MOCK_FOLDER_NAMES
                    nested_items = unit_children_map.get(child["id"], [])
                    if is_mock_sub:
                        for nested in nested_items:
                            if nested.get("mimeType") != FOLDER_MIME and _is_mock_test_file(nested, parent_is_mock_folder=True):
                                if handle_mock_file(nested, clean_name):
                                    subj_tests_count += 1
                        continue

                    ubadge, uname, uorder = _humanize_folder_name(cname)
                    unit_url = child.get("webViewLink") or f"https://drive.google.com/drive/folders/{child['id']}"
                    unit_notes: list[NoteItem] = []

                    for nested in nested_items:
                        nname = nested.get("name", "").strip()
                        nmime = nested.get("mimeType", "")
                        if nmime == FOLDER_MIME or nname.lower() in README_NAMES:
                            continue
                        if _is_mock_test_file(nested, parent_is_mock_folder=False):
                            if handle_mock_file(nested, clean_name):
                                subj_tests_count += 1
                            continue
                        note_item = NoteItem(
                            id=nested["id"],
                            title=_strip_extension(nname),
                            subject_name=clean_name,
                            subject_slug=subj_slug,
                            icon_label=badge,
                            unit=f"{ubadge} {uname}" if ubadge.isdigit() else uname,
                            file_type=_file_type_label(nmime, nname),
                            view_url=nested.get("webViewLink") or f"https://drive.google.com/file/d/{nested['id']}/view",
                            download_url=nested.get("webContentLink", ""),
                            modified_label=_format_modified(nested.get("modifiedTime", "")),
                        )
                        unit_notes.append(note_item)
                        notes.append(note_item)
                        subj_notes_count += 1

                    subj_units.append(
                        UnitItem(
                            id=child["id"],
                            code=uorder if uorder != "99" else ubadge,
                            name=uname,
                            slug=slugify_label(uname),
                            summary=unit_blurbs.get(uorder, ""),
                            drive_url=unit_url,
                            notes=tuple(unit_notes),
                        )
                    )
                else:
                    if cname.lower() in README_NAMES:
                        continue
                    if _is_mock_test_file(child, parent_is_mock_folder=False):
                        if handle_mock_file(child, clean_name):
                            subj_tests_count += 1
                        continue
                    note_item = NoteItem(
                        id=child["id"],
                        title=_strip_extension(cname),
                        subject_name=clean_name,
                        subject_slug=subj_slug,
                        icon_label=badge,
                        unit="General Notes",
                        file_type=_file_type_label(cmime, cname),
                        view_url=child.get("webViewLink") or f"https://drive.google.com/file/d/{child['id']}/view",
                        download_url=child.get("webContentLink", ""),
                        modified_label=_format_modified(child.get("modifiedTime", "")),
                    )
                    direct_notes.append(note_item)
                    notes.append(note_item)
                    subj_notes_count += 1

            if direct_notes:
                subj_units.append(
                    UnitItem(
                        id=f"{folder['id']}-general",
                        code="•",
                        name="General Notes",
                        slug="general-notes",
                        summary="Additional study materials in this subject folder.",
                        drive_url=subj_url,
                        notes=tuple(direct_notes),
                    )
                )

            subj_units.sort(key=lambda u: (u.code, u.name.lower()))
            subj_tests_count += subject_extra_tests.get(subj_slug, 0)

            subjects_list.append(
                SubjectItem(
                    id=folder["id"],
                    name=clean_name,
                    slug=subj_slug,
                    icon_label=badge,
                    description=subj_description,
                    drive_url=subj_url,
                    note_count=subj_notes_count,
                    test_count=subj_tests_count,
                    order_key=order_key,
                    units=tuple(subj_units),
                )
            )

        subjects_list.sort(key=lambda s: (s.order_key, s.name.lower()))
        snapshot = CatalogSnapshot(
            configured=True,
            source="gdrive",
            title=catalog_title,
            subjects=tuple(subjects_list),
            notes=tuple(notes),
            mock_tests=tuple(mock_tests),
            warnings=tuple(warnings),
            synced_at=datetime.now(timezone.utc).strftime("%b %d, %Y · %H:%M UTC"),
        )
        cache.set(CACHE_KEY_CATALOG, snapshot, timeout=settings.GDRIVE_CACHE_TTL)
        return snapshot

    except (urllib.error.URLError, json.JSONDecodeError, RuntimeError) as exc:
        logger.warning("Google Drive sync failed: %s", exc)
        return CatalogSnapshot(
            configured=True,
            source="gdrive",
            error=f"Could not read Google Drive folder: {exc}",
        )


def get_mock_test_by_id(file_id: str) -> MockTestItem | None:
    snapshot = load_catalog()
    for test in snapshot.mock_tests:
        if test.id == file_id:
            return test
    return None
