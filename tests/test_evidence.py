"""Evidence save/load tests. Synthetic data only."""

from pathlib import Path

import pytest

from lang_agent.profile.evidence import load_profile, save_evidence
from lang_agent.profile.evidenceSchema import (
    CertificationEvidenceItem,
    ExperienceEvidenceItem,
    ProjectEvidenceItem,
    YearMonth,
)

FIXTURE_PROFILE = Path(__file__).parent / "fixtures" / "profile"

PROJECT = ProjectEvidenceItem(
    id="123", name="demo", description="A demo project.", project_url="https://example.test/demo"
)
EXPERIENCE = ExperienceEvidenceItem(
    id="linkedin-experience-acme-intern-2016-10",
    company="Acme",
    role="Intern",
    start_date=YearMonth(year=2016, month=10),
    end_date="present",
)


def test_save_then_load_round_trips_a_list_file(tmp_path):
    save_evidence([PROJECT, EXPERIENCE], tmp_path / "nested" / "evidence.json")  # creates the folder

    assert load_profile(tmp_path) == [PROJECT, EXPERIENCE]


def test_loads_single_record_files_and_list_files_together(tmp_path):
    (tmp_path / "one.json").write_text(PROJECT.model_dump_json(), encoding="utf-8")
    save_evidence([EXPERIENCE], tmp_path / "many.json")

    assert {item.id for item in load_profile(tmp_path)} == {PROJECT.id, EXPERIENCE.id}


def test_contact_file_is_not_read_as_evidence(tmp_path):
    save_evidence([PROJECT], tmp_path / "evidence.json")
    (tmp_path / "contact.json").write_text('{"name": "Jane Tan"}', encoding="utf-8")

    assert load_profile(tmp_path) == [PROJECT]


def test_fixture_profile_loads_every_kind():
    items = load_profile(FIXTURE_PROFILE)

    assert {type(item) for item in items} == {CertificationEvidenceItem, ProjectEvidenceItem}


def test_duplicate_ids_across_files_are_rejected(tmp_path):
    save_evidence([PROJECT], tmp_path / "a.json")
    save_evidence([PROJECT], tmp_path / "b.json")

    with pytest.raises(ValueError, match="duplicate evidence ID '123'"):
        load_profile(tmp_path)


def test_bad_record_in_a_list_names_its_position(tmp_path):
    (tmp_path / "bad.json").write_text('[{"id": "x", "kind": "project"}]', encoding="utf-8")

    with pytest.raises(ValueError, match=r"bad\.json\[0\]: name"):
        load_profile(tmp_path)


def test_unknown_kind_is_rejected(tmp_path):
    (tmp_path / "old.json").write_text('{"id": "1", "name": "snapshot", "projects": []}', encoding="utf-8")

    with pytest.raises(ValueError, match="unknown evidence kind None"):
        load_profile(tmp_path)
