from pathlib import Path
import json
from pydantic import ValidationError

from .evidenceSchema import (
    CertificationEvidenceItem,
    EducationEvidenceItem,
    EvidenceItem,
    ExperienceEvidenceItem,
    ProjectEvidenceItem,
)

model_by_kind = {
    "project": ProjectEvidenceItem,
    "experience": ExperienceEvidenceItem,
    "education": EducationEvidenceItem,
    "certification": CertificationEvidenceItem,
}

# JSON files that live in the evidence folder but are not evidence records.
# contact.json holds the name and contact details for the resume header (see jobs/resume.py).
NOT_EVIDENCE_FILES = {"contact.json"}

# currently only does json files, but could be extended to other formats in the future


def save_evidence(items: list[EvidenceItem], path: Path) -> None:
    """Save evidence records to one JSON file as a list. Every source uses this format."""
    data = [item.model_dump(mode="json") for item in items]
    text = json.dumps(data, ensure_ascii=False, indent=4)  # build it first: if this fails, the old file is untouched
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _parse_record(record: object, location: str) -> EvidenceItem:
    """Validate one JSON record against the model its ``kind`` names."""
    if not isinstance(record, dict):
        raise ValueError(f"{location}: expected a JSON object, got {type(record).__name__}")

    kind = model_by_kind.get(record.get("kind"))
    if kind is None:
        raise ValueError(f"{location}: unknown evidence kind {record.get('kind')!r}")

    try:
        return kind.model_validate(record)
    except ValidationError as error:
        problem = error.errors(include_input=False, include_url=False)[0]
        field = ".".join(map(str, problem["loc"])) or "record"
        raise ValueError(f"{location}: {field}: {problem['msg']}") from error


def load_profile(directory: Path) -> list[EvidenceItem]:
    """Read every JSON file under ``directory``, including subdirectories.

    A file holds either one record (``{...}``) or a list of records (``[{...}, {...}]``).
    """
    if not directory.is_dir():
        raise NotADirectoryError(f"Profile directory is missing or invalid: {directory}")

    items: list[EvidenceItem] = []
    source_by_id: dict[str, str] = {}

    for path in sorted(directory.rglob("*.json")):
        if not path.is_file() or path.name in NOT_EVIDENCE_FILES:
            continue

        try:
            content = json.loads(path.read_text(encoding="utf-8-sig"))
        except UnicodeError as error:
            raise ValueError(f"{path}: expected a UTF-8 JSON file") from error
        except json.JSONDecodeError as error:
            raise ValueError(f"{path}: invalid JSON: {error}") from error

        if isinstance(content, list):
            records = [(record, f"{path}[{index}]") for index, record in enumerate(content)]
        else:
            records = [(content, str(path))]

        for record, location in records:
            item = _parse_record(record, location)
            if item.id in source_by_id:
                raise ValueError(f"{location}: duplicate evidence ID {item.id!r} from {source_by_id[item.id]}")
            source_by_id[item.id] = location
            items.append(item)

    return items
