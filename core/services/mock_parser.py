"""
Stateless parser for Exam Buddy mock test files uploaded to Google Drive.

Supported formats:
1. JSON (.mock.json / .json):
   {
     "title": "OS Unit 1 Quiz",
     "subject": "Operating Systems",
     "difficulty": "Moderate",
     "duration_minutes": 20,
     "description": "Short description",
     "questions": [
       {
         "prompt": "Question text?",
         "options": {"A": "...", "B": "...", "C": "...", "D": "..."},
         "correct_option": "B",
         "explanation": "Optional explanation"
       }
     ]
   }

2. CSV (.mock.csv / .csv or Google Sheets exported as CSV):
   Columns: prompt, option_a, option_b, option_c, option_d, correct_option, explanation
   (Optional columns: title, subject, difficulty, duration_minutes)
"""
from __future__ import annotations

import csv
import io
import json
import re
from typing import Iterable

from core.schemas import MockTestItem, QuestionItem

VALID_OPTIONS = ("A", "B", "C", "D")
VALID_DIFFICULTIES = {"easy": "Easy", "moderate": "Moderate", "challenging": "Challenging", "hard": "Challenging"}


def slugify_label(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.strip().lower()).strip("-")
    return slug or "general"


def make_icon_label(name: str) -> str:
    words = [w for w in re.split(r"[\s_\-&]+", name.strip()) if w]
    if len(words) >= 2:
        return (words[0][0] + words[1][0]).upper()
    if words:
        return words[0][:2].upper()
    return "EB"


def clean_title_from_filename(filename: str) -> str:
    name = re.sub(r"\.(mock\.)?(json|csv)$", "", filename.strip(), flags=re.IGNORECASE)
    name = re.sub(r"[_]+", " ", name)
    name = re.sub(r"\s+", " ", name).strip()
    return name.title() if name.islower() else (name or "Untitled Mock Test")


def _normalize_difficulty(value: object) -> str:
    raw = str(value or "Moderate").strip().lower()
    return VALID_DIFFICULTIES.get(raw, "Moderate")


def _normalize_duration(value: object, default: int = 20) -> int:
    try:
        minutes = int(str(value).strip())
        return minutes if 1 <= minutes <= 300 else default
    except (TypeError, ValueError):
        return default


def _normalize_answer(value: object) -> str:
    ans = str(value or "").strip().upper()
    if ans in VALID_OPTIONS:
        return ans
    return ""


def _build_question(raw_index: int, prompt: str, options: dict[str, str], answer: str, explanation: str) -> QuestionItem | None:
    prompt_clean = (prompt or "").strip()
    if not prompt_clean:
        return None
    opts = {key: str(options.get(key, "")).strip() for key in VALID_OPTIONS}
    if not all(opts.values()):
        return None
    norm_ans = _normalize_answer(answer)
    if not norm_ans:
        return None
    return QuestionItem(
        order=raw_index,
        prompt=prompt_clean,
        options=opts,
        correct_option=norm_ans,
        explanation=(explanation or "").strip(),
    )


def parse_mock_json(
    raw_bytes: bytes,
    *,
    file_id: str,
    filename: str,
    fallback_subject: str = "General",
    view_url: str = "",
) -> tuple[MockTestItem, list[str]]:
    """Parse a JSON mock test file into a MockTestItem and any non-fatal warnings."""
    warnings: list[str] = []
    text = raw_bytes.decode("utf-8-sig")
    payload = json.loads(text)

    if isinstance(payload, list):
        meta = {}
        raw_questions = payload
    elif isinstance(payload, dict):
        meta = payload
        raw_questions = payload.get("questions", [])
    else:
        raise ValueError(f"{filename}: JSON root must be an object or array of questions.")

    if not isinstance(raw_questions, list):
        raise ValueError(f"{filename}: 'questions' must be a list.")

    questions: list[QuestionItem] = []
    for idx, entry in enumerate(raw_questions, start=1):
        if not isinstance(entry, dict):
            warnings.append(f"{filename}: skipped question #{idx} (not an object).")
            continue

        if isinstance(entry.get("options"), dict):
            opts = {str(k).upper(): str(v) for k, v in entry["options"].items()}
        else:
            opts = {
                "A": str(entry.get("option_a", "")),
                "B": str(entry.get("option_b", "")),
                "C": str(entry.get("option_c", "")),
                "D": str(entry.get("option_d", "")),
            }

        prompt = str(entry.get("prompt") or entry.get("question") or "")
        answer = str(entry.get("correct_option") or entry.get("answer") or "")
        explanation = str(entry.get("explanation") or "")

        q = _build_question(len(questions) + 1, prompt, opts, answer, explanation)
        if q is None:
            warnings.append(f"{filename}: skipped incomplete question #{idx}.")
            continue
        questions.append(q)

    subject_name = str(meta.get("subject") or fallback_subject).strip() or "General"
    title = str(meta.get("title") or clean_title_from_filename(filename)).strip()
    description = str(meta.get("description") or "").strip()

    item = MockTestItem(
        id=file_id,
        title=title,
        subject_name=subject_name,
        subject_slug=slugify_label(subject_name),
        icon_label=make_icon_label(subject_name),
        difficulty=_normalize_difficulty(meta.get("difficulty")),
        duration_minutes=_normalize_duration(meta.get("duration_minutes")),
        description=description,
        source_format="JSON",
        view_url=view_url,
        questions=tuple(questions),
    )
    return item, warnings


def _first_present(row: dict[str, str], keys: Iterable[str]) -> str:
    for key in keys:
        if key in row and str(row[key] or "").strip():
            return str(row[key]).strip()
    return ""


def parse_mock_csv(
    raw_bytes: bytes,
    *,
    file_id: str,
    filename: str,
    fallback_subject: str = "General",
    view_url: str = "",
) -> tuple[MockTestItem, list[str]]:
    """Parse a CSV (or exported Google Sheet) mock test file into a MockTestItem."""
    warnings: list[str] = []
    text = raw_bytes.decode("utf-8-sig")
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise ValueError(f"{filename}: CSV file is missing a header row.")

    questions: list[QuestionItem] = []
    title = clean_title_from_filename(filename)
    subject_name = fallback_subject or "General"
    difficulty = "Moderate"
    duration_minutes = 20
    description = ""

    for row_num, raw_row in enumerate(reader, start=2):
        row = {
            str(k).strip().lower().replace(" ", "_"): (v or "").strip()
            for k, v in raw_row.items()
            if k is not None
        }
        if not any(row.values()):
            continue

        if row_num == 2:
            title = _first_present(row, ("title", "test_title")) or title
            subject_name = _first_present(row, ("subject",)) or subject_name
            difficulty = _normalize_difficulty(_first_present(row, ("difficulty",)))
            duration_minutes = _normalize_duration(_first_present(row, ("duration_minutes", "duration")), default=20)
            description = _first_present(row, ("description",))

        prompt = _first_present(row, ("prompt", "question"))
        opts = {
            "A": _first_present(row, ("option_a", "a")),
            "B": _first_present(row, ("option_b", "b")),
            "C": _first_present(row, ("option_c", "c")),
            "D": _first_present(row, ("option_d", "d")),
        }
        answer = _first_present(row, ("correct_option", "answer", "correct_answer"))
        explanation = _first_present(row, ("explanation",))

        q = _build_question(len(questions) + 1, prompt, opts, answer, explanation)
        if q is None:
            warnings.append(f"{filename}: skipped incomplete row #{row_num}.")
            continue
        questions.append(q)

    item = MockTestItem(
        id=file_id,
        title=title,
        subject_name=subject_name,
        subject_slug=slugify_label(subject_name),
        icon_label=make_icon_label(subject_name),
        difficulty=difficulty,
        duration_minutes=duration_minutes,
        description=description,
        source_format="CSV",
        view_url=view_url,
        questions=tuple(questions),
    )
    return item, warnings


def parse_mock_file(
    raw_bytes: bytes,
    *,
    file_id: str,
    filename: str,
    mime_type: str = "",
    fallback_subject: str = "General",
    view_url: str = "",
) -> tuple[MockTestItem, list[str]]:
    """Dispatch parser based on filename or Google MIME type."""
    lower = filename.lower()
    if lower.endswith(".json") or mime_type == "application/json":
        return parse_mock_json(
            raw_bytes,
            file_id=file_id,
            filename=filename,
            fallback_subject=fallback_subject,
            view_url=view_url,
        )
    return parse_mock_csv(
        raw_bytes,
        file_id=file_id,
        filename=filename,
        fallback_subject=fallback_subject,
        view_url=view_url,
    )
