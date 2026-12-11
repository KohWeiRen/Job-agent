from pathlib import Path

path = Path(__file__).resolve()

DEFAULT_EVIDENCE_DIR = path.parents[3] / "evidence"
DEFAULT_SKILL_DIR = path.parents[1] / "skills"
DEFAULT_RESUME_DIR = path.parents[3] / "resumes"