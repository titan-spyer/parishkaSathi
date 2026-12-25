from dataclasses import dataclass, field


@dataclass(frozen=True)
class NoteItem:
    id: str
    title: str
    subject_name: str
    subject_slug: str
    icon_label: str
    unit: str
    file_type: str
    view_url: str
    download_url: str = ""
    modified_label: str = ""


@dataclass(frozen=True)
class UnitItem:
    id: str
    code: str
    name: str
    slug: str
    summary: str = ""
    drive_url: str = ""
    notes: tuple[NoteItem, ...] = field(default_factory=tuple)

    @property
    def note_count(self) -> int:
        return len(self.notes)


@dataclass(frozen=True)
class SubjectItem:
    id: str
    name: str
    slug: str
    icon_label: str
    description: str = ""
    drive_url: str = ""
    note_count: int = 0
    test_count: int = 0
    order_key: str = "99"
    units: tuple[UnitItem, ...] = field(default_factory=tuple)

    @property
    def unit_count(self) -> int:
        return len(self.units)


@dataclass(frozen=True)
class QuestionItem:
    order: int
    prompt: str
    options: dict[str, str]
    correct_option: str
    explanation: str = ""


@dataclass(frozen=True)
class MockTestItem:
    id: str
    title: str
    subject_name: str
    subject_slug: str
    icon_label: str
    difficulty: str
    duration_minutes: int
    description: str = ""
    source_format: str = "JSON"
    view_url: str = ""
    questions: tuple[QuestionItem, ...] = field(default_factory=tuple)

    @property
    def question_count(self) -> int:
        return len(self.questions)


@dataclass(frozen=True)
class CatalogSnapshot:
    configured: bool
    source: str  # "gdrive" or "unconfigured"
    title: str = "Exam Buddy Syllabus"
    subjects: tuple[SubjectItem, ...] = field(default_factory=tuple)
    notes: tuple[NoteItem, ...] = field(default_factory=tuple)
    mock_tests: tuple[MockTestItem, ...] = field(default_factory=tuple)
    warnings: tuple[str, ...] = field(default_factory=tuple)
    error: str = ""
    synced_at: str = ""

    @property
    def total_units(self) -> int:
        return sum(s.unit_count for s in self.subjects)
