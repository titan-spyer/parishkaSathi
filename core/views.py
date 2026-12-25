from django.http import Http404
from django.shortcuts import render
from django.views.decorators.http import require_GET

from core.services.gdrive import get_mock_test_by_id, load_catalog


@require_GET
def landing(request):
    """Public read-only landing page powered by Google Drive (zero database)."""
    snapshot = load_catalog()
    return render(
        request,
        "core/landing.html",
        {
            "catalog": snapshot,
            "subjects": snapshot.subjects[:8],
            "total_subjects": len(snapshot.subjects),
            "total_units": snapshot.total_units,
            "total_notes": len(snapshot.notes),
            "total_tests": len(snapshot.mock_tests),
        },
    )


@require_GET
def notes_library(request):
    """Read-only organized notes view grouped by Subject -> Unit from Google Drive."""
    selected_slug = request.GET.get("subject", "").strip()
    snapshot = load_catalog()
    filtered_subjects = snapshot.subjects
    if selected_slug:
        filtered_subjects = tuple(s for s in snapshot.subjects if s.slug == selected_slug)

    return render(
        request,
        "core/notes_list.html",
        {
            "catalog": snapshot,
            "subjects": snapshot.subjects,
            "display_subjects": filtered_subjects,
            "selected_slug": selected_slug,
        },
    )


@require_GET
def mock_tests_list(request):
    """Read-only mock tests catalog parsed from JSON/CSV/Sheet files in Drive."""
    selected_slug = request.GET.get("subject", "").strip()
    snapshot = load_catalog()
    mock_tests = snapshot.mock_tests
    if selected_slug:
        mock_tests = tuple(t for t in mock_tests if t.subject_slug == selected_slug)

    return render(
        request,
        "core/mock_tests.html",
        {
            "catalog": snapshot,
            "subjects": snapshot.subjects,
            "mock_tests": mock_tests,
            "selected_slug": selected_slug,
        },
    )


@require_GET
def mock_test_runner(request, file_id: str):
    """Stateless timed mock test runner (graded in-browser, zero DB writes)."""
    mock_test = get_mock_test_by_id(file_id)
    if mock_test is None:
        raise Http404("Mock test not found in Google Drive catalog.")

    quiz_payload = {
        "title": mock_test.title,
        "duration_minutes": mock_test.duration_minutes,
        "questions": [
            {
                "order": q.order,
                "prompt": q.prompt,
                "options": q.options,
                "correct_option": q.correct_option,
                "explanation": q.explanation,
            }
            for q in mock_test.questions
        ],
    }
    return render(
        request,
        "core/mock_test_runner.html",
        {
            "mock_test": mock_test,
            "quiz_payload": quiz_payload,
        },
    )
