"""
Admin Portal views for Exam Buddy (zero database, Google Drive backend).

All write actions require:
1. Valid signed HttpOnly admin cookie (@admin_required)
2. HTTP POST (@require_POST)
3. CSRF token (enforced by CsrfViewMiddleware)
"""
from __future__ import annotations

import json
import math
from pathlib import Path

from django.conf import settings
from django.core.signing import BadSignature, SignatureExpired, TimestampSigner
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods, require_POST

from core.services.admin_auth import (
    admin_required,
    clear_admin_cookie,
    clear_failed_logins,
    get_authenticated_admin,
    get_login_lockout_remaining,
    is_admin_auth_configured,
    record_failed_login,
    set_admin_cookie,
    verify_admin_credentials,
)
from core.services.gdrive import (
    create_folder_in_drive,
    get_allowed_folder_ids,
    get_drive_write_mode,
    invalidate_catalog_cache,
    is_drive_write_configured,
    load_catalog,
    rename_file_in_drive,
    replace_file_in_drive,
    trash_file_in_drive,
    upload_file_to_folder,
)
from core.services.mock_parser import parse_mock_file

FLASH_COOKIE = "eb_portal_flash"
_flash_signer = TimestampSigner(salt="exam-buddy-portal-flash-v1")


def _redirect_with_flash(level: str, message: str):
    response = redirect("core:admin_portal")
    payload = _flash_signer.sign(json.dumps({"level": level, "message": message}))
    response.set_cookie(
        key=FLASH_COOKIE,
        value=payload,
        max_age=60,
        httponly=True,
        samesite="Lax",
        secure=bool(getattr(settings, "ADMIN_COOKIE_SECURE", not settings.DEBUG)),
    )
    return response


def _pop_flash(request) -> dict | None:
    raw = request.COOKIES.get(FLASH_COOKIE, "")
    if not raw:
        return None
    try:
        return json.loads(_flash_signer.unsign(raw, max_age=60))
    except (BadSignature, SignatureExpired, json.JSONDecodeError):
        return None


def _build_folder_choices(snapshot):
    """Build grouped folder choices for the target upload dropdown."""
    groups = []
    for subject in snapshot.subjects:
        options = [
            {
                "id": subject.id,
                "label": f"{subject.icon_label} {subject.name} (Subject root)",
            }
        ]
        for unit in subject.units:
            if unit.id and not unit.id.endswith("-general"):
                options.append(
                    {
                        "id": unit.id,
                        "label": f"Unit {unit.code} — {unit.name}",
                    }
                )
        groups.append({"group_label": f"{subject.icon_label} · {subject.name}", "options": options})
    return groups


def _build_managed_files(snapshot):
    files = []
    for note in snapshot.notes:
        ext = note.file_type.lower()
        suggested_name = note.title
        if ext == "pdf" and not suggested_name.lower().endswith(".pdf"):
            suggested_name = f"{suggested_name}.pdf"
        files.append(
            {
                "id": note.id,
                "title": note.title,
                "raw_name": suggested_name,
                "category": "Note",
                "subject_name": note.subject_name,
                "location": note.unit,
                "file_type": note.file_type,
                "modified_label": note.modified_label,
                "view_url": note.view_url,
            }
        )
    for test in snapshot.mock_tests:
        ext = ".mock.json" if test.source_format.upper() == "JSON" else ".mock.csv"
        files.append(
            {
                "id": test.id,
                "title": test.title,
                "raw_name": f"{test.title}{ext}",
                "category": "Mock Test",
                "subject_name": test.subject_name,
                "location": f"{test.question_count} Qs · {test.duration_minutes} min",
                "file_type": test.source_format,
                "modified_label": "",
                "view_url": test.view_url,
            }
        )
    return files


def _is_mock_filename(filename: str) -> bool:
    lower = filename.lower()
    return lower.endswith((".mock.json", ".mock.csv", ".json", ".csv"))


def _validate_upload_file(filename: str, content_bytes: bytes, file_size: int) -> tuple[bool, str, list[str]]:
    """
    Validate extension, max size, and (for JSON/CSV) mock test schema before uploading to Drive.
    Returns (is_valid, error_message, non_fatal_warnings).
    """
    ext = Path(filename).suffix.lower()
    allowed_exts = {item.lower() for item in settings.ALLOWED_UPLOAD_EXTENSIONS}
    if ext not in allowed_exts:
        return False, f"Unsupported file type '{ext or 'none'}'.", []

    max_bytes = settings.MAX_UPLOAD_MB * 1024 * 1024
    if file_size > max_bytes:
        return False, f"Exceeds maximum upload size of {settings.MAX_UPLOAD_MB} MB.", []

    if file_size == 0:
        return False, "File is empty.", []

    if _is_mock_filename(filename):
        try:
            parsed, parse_warnings = parse_mock_file(
                content_bytes,
                file_id="pre-upload-check",
                filename=filename,
            )
        except Exception as exc:
            return False, f"Mock test validation failed: {exc}", []
        if parsed.question_count == 0:
            return (
                False,
                "Mock test validation failed: 0 valid questions found. Check the Format Guide for required columns/keys.",
                parse_warnings,
            )
        return True, "", parse_warnings

    return True, "", []


@require_http_methods(["GET", "POST"])
def admin_login(request):
    if get_authenticated_admin(request):
        return redirect("core:admin_portal")

    auth_configured = is_admin_auth_configured()
    lockout_remaining = get_login_lockout_remaining(request)
    error = ""
    status_code = 200

    if lockout_remaining > 0:
        mins = max(1, math.ceil(lockout_remaining / 60))
        error = f"Too many failed attempts. Login is temporarily locked for about {mins} minute(s)."
        status_code = 429 if request.method == "POST" else 200
    elif request.method == "POST":
        if not auth_configured:
            error = "Admin login is disabled until ADMIN_USERNAME and ADMIN_PASSWORD are set in your .env file."
        else:
            username = request.POST.get("username", "")
            password = request.POST.get("password", "")
            if verify_admin_credentials(username, password):
                clear_failed_logins(request)
                response = redirect("core:admin_portal")
                set_admin_cookie(response, settings.ADMIN_USERNAME)
                return response
            remaining, locked_for = record_failed_login(request)
            if locked_for > 0:
                mins = max(1, math.ceil(locked_for / 60))
                lockout_remaining = locked_for
                error = f"Too many failed attempts. Login is locked for {mins} minute(s)."
                status_code = 429
            else:
                error = f"Invalid administrator username or password. {remaining} attempt(s) left before lockout."

    return render(
        request,
        "core/admin_login.html",
        {
            "auth_configured": auth_configured,
            "lockout_remaining": lockout_remaining,
            "error": error,
        },
        status=status_code,
    )


@require_POST
def admin_logout(request):
    response = redirect("core:landing")
    clear_admin_cookie(response)
    return response


@admin_required
@require_http_methods(["GET"])
def admin_portal(request):
    snapshot = load_catalog()
    flash = _pop_flash(request)

    security_warnings = []
    if getattr(settings, "IS_DEFAULT_SECRET_KEY", False):
        security_warnings.append("DJANGO_SECRET_KEY is still using the default dev value. Set a strong secret in .env before deploying.")
    if not settings.DEBUG and not request.is_secure():
        security_warnings.append("This request was not over HTTPS. Always serve /portal/ over HTTPS in production.")

    response = render(
        request,
        "core/admin_portal.html",
        {
            "admin_user": request.admin_user,
            "catalog": snapshot,
            "folder_groups": _build_folder_choices(snapshot),
            "managed_files": _build_managed_files(snapshot),
            "root_folder_id": settings.GDRIVE_ROOT_FOLDER_ID,
            "write_configured": is_drive_write_configured(),
            "write_mode": get_drive_write_mode(),
            "max_upload_mb": settings.MAX_UPLOAD_MB,
            "allowed_exts": ", ".join(settings.ALLOWED_UPLOAD_EXTENSIONS),
            "flash": flash,
            "security_warnings": security_warnings,
            "max_login_attempts": settings.ADMIN_MAX_LOGIN_ATTEMPTS,
            "lockout_minutes": max(1, settings.ADMIN_LOCKOUT_SECONDS // 60),
        },
    )
    if request.COOKIES.get(FLASH_COOKIE):
        response.delete_cookie(FLASH_COOKIE, samesite="Lax")
    return response


@admin_required
@require_POST
def admin_upload(request):
    snapshot = load_catalog()
    target_folder_id = request.POST.get("folder_id", "").strip()
    custom_name = request.POST.get("custom_name", "").strip()
    uploaded_files = request.FILES.getlist("files")

    allowed_folders = get_allowed_folder_ids(snapshot)
    if not target_folder_id or target_folder_id not in allowed_folders:
        return _redirect_with_flash("error", "Please select a valid target folder inside your Exam Buddy Drive.")

    if not uploaded_files:
        return _redirect_with_flash("error", "Please choose at least one file to upload.")

    if not is_drive_write_configured():
        return _redirect_with_flash(
            "error",
            "Drive uploads require OAuth2 credentials or a Service Account JSON in .env (an API key is read-only).",
        )

    uploaded_names = []
    warnings = []
    errors = []

    for fobj in uploaded_files:
        ext = Path(fobj.name).suffix.lower()
        filename = fobj.name
        if custom_name and len(uploaded_files) == 1:
            filename = custom_name if Path(custom_name).suffix else f"{custom_name}{ext}"

        content_bytes = fobj.read()
        is_valid, err_msg, parse_warnings = _validate_upload_file(filename, content_bytes, fobj.size)
        if not is_valid:
            errors.append(f"Skipped '{filename}': {err_msg}")
            continue
        warnings.extend(parse_warnings)

        try:
            result = upload_file_to_folder(
                folder_id=target_folder_id,
                filename=filename,
                content_bytes=content_bytes,
                content_type=getattr(fobj, "content_type", "") or "",
            )
            uploaded_names.append(result.get("name", filename))
        except Exception as exc:
            errors.append(f"Failed to upload '{filename}': {exc}")

    if uploaded_names and not errors and not warnings:
        return _redirect_with_flash(
            "success",
            f"Uploaded {len(uploaded_names)} file(s) to Google Drive: {', '.join(uploaded_names)}.",
        )
    if uploaded_names and (errors or warnings):
        details = " ".join(errors + warnings)
        return _redirect_with_flash(
            "warn",
            f"Uploaded {len(uploaded_names)} file(s) ({', '.join(uploaded_names)}) with notes: {details}",
        )
    return _redirect_with_flash("error", " ".join(errors) or "Upload failed.")


@admin_required
@require_POST
def admin_rename_file(request):
    file_id = request.POST.get("file_id", "").strip()
    new_name = request.POST.get("new_name", "").strip()
    snapshot = load_catalog()
    known_ids = {n.id for n in snapshot.notes} | {t.id for t in snapshot.mock_tests}

    if not file_id or file_id not in known_ids:
        return _redirect_with_flash("error", "File not found in the Exam Buddy Drive catalog.")
    if not new_name:
        return _redirect_with_flash("error", "Please enter a new filename.")
    if not is_drive_write_configured():
        return _redirect_with_flash(
            "error",
            "Renaming files requires OAuth2 credentials or a Service Account JSON in .env.",
        )

    try:
        renamed = rename_file_in_drive(file_id, new_name)
        return _redirect_with_flash("success", f"Renamed file to '{renamed.get('name', new_name)}'.")
    except Exception as exc:
        return _redirect_with_flash("error", str(exc))


@admin_required
@require_POST
def admin_replace_file(request):
    file_id = request.POST.get("file_id", "").strip()
    keep_name = request.POST.get("keep_name", "").strip()
    replacement = request.FILES.get("file")

    snapshot = load_catalog()
    known_ids = {n.id for n in snapshot.notes} | {t.id for t in snapshot.mock_tests}

    if not file_id or file_id not in known_ids:
        return _redirect_with_flash("error", "File not found in the Exam Buddy Drive catalog.")
    if replacement is None:
        return _redirect_with_flash("error", "Please choose a replacement file.")
    if not is_drive_write_configured():
        return _redirect_with_flash(
            "error",
            "Replacing files requires OAuth2 credentials or a Service Account JSON in .env.",
        )

    content_bytes = replacement.read()
    target_name = keep_name or replacement.name
    is_valid, err_msg, parse_warnings = _validate_upload_file(target_name, content_bytes, replacement.size)
    if not is_valid:
        return _redirect_with_flash("error", f"Replacement rejected: {err_msg}")

    try:
        updated = replace_file_in_drive(
            file_id,
            content_bytes,
            filename=target_name,
            content_type=getattr(replacement, "content_type", "") or "",
        )
        if parse_warnings:
            return _redirect_with_flash(
                "warn",
                f"Replaced '{updated.get('name', target_name)}' with notes: {' '.join(parse_warnings)}",
            )
        return _redirect_with_flash(
            "success",
            f"Replaced '{updated.get('name', target_name)}' in place (Drive link preserved).",
        )
    except Exception as exc:
        return _redirect_with_flash("error", str(exc))


@admin_required
@require_POST
def admin_create_folder(request):
    snapshot = load_catalog()
    parent_id = request.POST.get("parent_folder_id", "").strip()
    folder_name = request.POST.get("folder_name", "").strip()

    allowed_folders = get_allowed_folder_ids(snapshot)
    if not parent_id or parent_id not in allowed_folders:
        return _redirect_with_flash("error", "Please select a valid parent folder.")
    if not folder_name:
        return _redirect_with_flash("error", "Please enter a name for the new folder.")
    if not is_drive_write_configured():
        return _redirect_with_flash(
            "error",
            "Creating folders requires OAuth2 credentials or a Service Account JSON in .env.",
        )

    try:
        created = create_folder_in_drive(parent_id, folder_name)
        return _redirect_with_flash("success", f"Created Drive folder '{created.get('name', folder_name)}'.")
    except Exception as exc:
        return _redirect_with_flash("error", str(exc))


@admin_required
@require_POST
def admin_delete_file(request):
    file_id = request.POST.get("file_id", "").strip()
    snapshot = load_catalog()
    known_ids = {n.id for n in snapshot.notes} | {t.id for t in snapshot.mock_tests}

    if not file_id or file_id not in known_ids:
        return _redirect_with_flash("error", "File not found in the Exam Buddy Drive catalog.")
    if not is_drive_write_configured():
        return _redirect_with_flash(
            "error",
            "Removing files requires OAuth2 credentials or a Service Account JSON in .env.",
        )

    try:
        trashed = trash_file_in_drive(file_id)
        return _redirect_with_flash("success", f"Moved '{trashed.get('name', 'file')}' to Google Drive Trash.")
    except Exception as exc:
        return _redirect_with_flash("error", str(exc))


@admin_required
@require_http_methods(["GET"])
def admin_format_guide(request):
    """Admin-only Drive folder layout & mock test schema reference."""
    return render(
        request,
        "core/format_guide.html",
        {"admin_user": request.admin_user},
    )


@admin_required
@require_POST
def admin_refresh_cache(request):
    invalidate_catalog_cache()
    snap = load_catalog(force_refresh=True)
    if snap.error:
        return _redirect_with_flash("error", f"Sync failed: {snap.error}")
    if snap.warnings:
        return _redirect_with_flash(
            "warn",
            f"Synced with {len(snap.warnings)} parser warning(s): {len(snap.subjects)} subjects, {len(snap.notes)} files, {len(snap.mock_tests)} mock tests.",
        )
    return _redirect_with_flash(
        "success",
        f"Synced live from Drive: {len(snap.subjects)} subjects, {snap.total_units} units, {len(snap.notes)} files, {len(snap.mock_tests)} mock tests.",
    )
