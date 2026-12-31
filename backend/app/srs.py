import io
import re
import zipfile
from pathlib import Path
from typing import Any

from .settings import MAX_UPLOAD_BYTES


SUPPORTED_EXTENSIONS = {".txt", ".md", ".pdf", ".docx"}
MAX_REQUIREMENTS = 500
REQUIREMENT_LINE = re.compile(
    r"^\s*(?:(?P<id>[A-Z]{2,10}(?:[-_][A-Z0-9]{1,10}){0,2}[-_ ]?\d{1,5})\s*[:.)-]?\s*|"
    r"(?:\d+(?:\.\d+)*[.)]\s+)|(?:[-*•]\s+))(?P<text>.+?)\s*$"
)
TITLE_ONLY_PREFIX = re.compile(r"^[A-Z]{2,10}(?:[-_][A-Z0-9]{1,10}){0,2}[-_ ]?\d{1,5}$")
NON_REQUIREMENT_PREFIX = re.compile(
    r"^(?:explanation|note|example|figure|table|section|chapter|page|version|date)\s*:",
    re.IGNORECASE,
)
SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9])")


def _extract_docx_text(data: bytes) -> str:
    from docx import Document

    try:
        document = Document(io.BytesIO(data))
    except zipfile.BadZipFile as error:
        raise ValueError("The uploaded DOCX file is invalid or unreadable.") from error
    blocks: list[str] = []
    for paragraph in document.paragraphs:
        if paragraph.text.strip():
            blocks.append(paragraph.text)
    for table in document.tables:
        for row in table.rows:
            cells = [
                re.sub(r"\s+", " ", cell.text).strip()
                for cell in row.cells
                if cell.text.strip()
            ]
            if not cells:
                continue
            deduped: list[str] = []
            for cell in cells:
                if not deduped or deduped[-1] != cell:
                    deduped.append(cell)
            blocks.append(" | ".join(deduped))
    return "\n".join(blocks)


def read_srs(filename: str, data: bytes) -> str:
    suffix = Path(filename).suffix.lower()
    if suffix not in SUPPORTED_EXTENSIONS:
        raise ValueError("Unsupported SRS format. Upload a .txt, .md, .pdf, or .docx file.")
    if not data:
        raise ValueError("The uploaded SRS is empty.")
    if len(data) > MAX_UPLOAD_BYTES:
        raise ValueError("The SRS exceeds the 10 MiB upload limit.")
    if suffix == ".pdf":
        from pypdf.errors import PdfReadError
        from pypdf import PdfReader

        try:
            pages = PdfReader(io.BytesIO(data)).pages
        except PdfReadError as error:
            raise ValueError("The uploaded PDF is invalid or unreadable.") from error
        text = "\n".join(page.extract_text() or "" for page in pages)
    elif suffix == ".docx":
        text = _extract_docx_text(data)
    else:
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError as error:
            raise ValueError("Text SRS files must be encoded as UTF-8.") from error
    text = text.strip()
    if not text:
        raise ValueError("No readable text was found in the SRS.")
    return text


def _looks_like_short_title(statement: str) -> bool:
    words = statement.split()
    return (
        len(words) <= 6
        and not statement.endswith((".", "!", "?"))
        and not re.search(
            r"\b(shall|must|should|may|will|can|allows?|enables?|supports?|provides?)\b",
            statement,
            re.IGNORECASE,
        )
    )


def extract_locally(text: str) -> list[dict[str, Any]]:
    lines = text.splitlines()
    requirements: list[dict[str, Any]] = []
    explicit_id_count = 0
    for index, line in enumerate(lines):
        match = REQUIREMENT_LINE.match(line)
        if not match:
            continue
        raw_id = match.group("id")
        statement = match.group("text").strip()
        if len(statement) < 8 or NON_REQUIREMENT_PREFIX.match(statement):
            continue
        # When an ID line is just a short heading (e.g. "PERF-01: Response Time"),
        # append the following description sentence if one is immediately present.
        if raw_id and _looks_like_short_title(statement) and index + 1 < len(lines):
            next_line = lines[index + 1].strip()
            if (
                len(next_line) >= 20
                and not REQUIREMENT_LINE.match(next_line)
                and not NON_REQUIREMENT_PREFIX.match(next_line)
            ):
                statement = f"{statement}: {next_line}"
        if raw_id:
            requirement_id = re.sub(r"[\s_]+", "-", raw_id.upper())
            if not TITLE_ONLY_PREFIX.fullmatch(requirement_id):
                continue
            explicit_id_count += 1
        else:
            requirement_id = f"FR-{len(requirements) + 1:03d}"
        requirements.append(
            {
                "id": requirement_id,
                "text": statement[:2000],
                "acceptance_criteria": [],
            }
        )

    # If the SRS already uses explicit requirement IDs (e.g. REQ-CUS-1, PERF-01),
    # ignore stray numbered/bulleted prose lines so requirement lists stay clean.
    if explicit_id_count >= 3:
        explicit_only = [
            req
            for req in requirements
            if not req["id"].startswith("FR-") or re.search(
                r"\b(shall|must|should|allow|provide|support|enable|display|calculate|send|validate|store|track|manage)\b",
                req["text"],
                re.IGNORECASE,
            )
        ]
        # Only drop auto-generated FR-xxx items when enough explicit IDs remain.
        if len(explicit_only) >= explicit_id_count:
            requirements = explicit_only

    if not requirements:
        candidates = [
            sentence.strip(" -*\t")
            for sentence in SENTENCE_SPLIT.split(text.replace("\n", " "))
            if len(sentence.strip()) >= 20
        ]
        requirements = [
            {
                "id": f"FR-{index:03d}",
                "text": sentence[:2000],
                "acceptance_criteria": [],
            }
            for index, sentence in enumerate(candidates, start=1)
        ]

    if not requirements:
        raise ValueError(
            "Could not identify requirements. Add numbered or bulleted requirement "
            "statements, or configure an AI provider for extraction."
        )

    seen: set[str] = set()
    for requirement in requirements:
        if requirement["id"] in seen:
            raise ValueError(f"Duplicate requirement ID: {requirement['id']}")
        seen.add(requirement["id"])
    if len(requirements) > MAX_REQUIREMENTS:
        raise ValueError(
            f"The SRS contains more than {MAX_REQUIREMENTS} requirements; "
            "split it into smaller files."
        )
    return requirements


def normalize_requirements(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list) or not value:
        raise ValueError("The AI provider returned no requirements.")
    requirements: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in value:
        if not isinstance(item, dict):
            raise ValueError("The AI provider returned an invalid requirement entry.")
        requirement_id = str(item.get("id", "")).strip().upper()
        statement = str(item.get("text", "")).strip()
        criteria = item.get("acceptance_criteria", [])
        if (
            not re.fullmatch(r"[A-Z][A-Z0-9_-]{0,20}", requirement_id)
            or not statement
            or not isinstance(criteria, list)
        ):
            raise ValueError("Each AI-extracted requirement needs an ID, text, and criteria list.")
        if requirement_id in seen:
            raise ValueError(f"The AI provider returned duplicate ID {requirement_id}.")
        if len(statement) > 2000:
            raise ValueError(f"Requirement {requirement_id} exceeds the 2,000-character limit.")
        seen.add(requirement_id)
        requirements.append(
            {
                "id": requirement_id,
                "text": statement,
                "acceptance_criteria": [
                    str(criterion).strip()[:1000]
                    for criterion in criteria[:20]
                    if str(criterion).strip()
                ],
            }
        )
    if len(requirements) > MAX_REQUIREMENTS:
        raise ValueError(f"The AI provider returned more than {MAX_REQUIREMENTS} requirements.")
    return requirements


def compare_requirements(
    old: list[dict[str, Any]], new: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    old_by_id = {requirement["id"]: requirement for requirement in old}
    new_by_id = {requirement["id"]: requirement for requirement in new}
    changes: list[dict[str, Any]] = []
    for requirement in new:
        previous = old_by_id.get(requirement["id"])
        if previous is None:
            status = "added"
        elif (
            previous["text"].strip() != requirement["text"].strip()
            or previous.get("acceptance_criteria", [])
            != requirement.get("acceptance_criteria", [])
        ):
            status = "changed"
        else:
            status = "unchanged"
        changes.append({**requirement, "status": status})
    for requirement in old:
        if requirement["id"] not in new_by_id:
            changes.append({**requirement, "status": "removed"})
    return changes
