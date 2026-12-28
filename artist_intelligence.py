from __future__ import annotations

from image_work import serial_image_work

import argparse
import json
import os
import re
from pathlib import Path
from typing import Any, Optional

from dotenv import load_dotenv
from openai import OpenAI

from ai_safety import reserve_ai_request
from artist_schema import ARTIST_SCHEMA, ARTIST_ENRICHMENT_SCHEMA
from evidence_scoring import EXTRACTION_INSTRUCTIONS, FACTS_FIELD, take_facts
from artist_profile import normalise_profile
from source_references import indexed_source, resolve as resolve_source_references


# Structured CV extraction needs fast, reliable JSON rather than long-form
# reasoning. It can be overridden in deployment after measured evaluation.
ARTIST_ANALYSIS_MODEL = os.getenv("STAGEVIVA_ARTIST_ANALYSIS_MODEL", "gpt-4o-mini")
OPENAI_REQUEST_TIMEOUT_SECONDS = float(
    os.getenv("STAGEVIVA_OPENAI_TIMEOUT_SECONDS", "75")
)


def _reasoning_options() -> dict[str, Any]:
    """GPT-4.1 does not accept the GPT-5 reasoning control parameter."""
    return {"reasoning": {"effort": "none"}} if ARTIST_ANALYSIS_MODEL.startswith("gpt-5") else {}


def _analysis_client() -> OpenAI:
    """Use a bounded request so a CV job cannot appear to run forever."""
    return OpenAI(timeout=OPENAI_REQUEST_TIMEOUT_SECONDS, max_retries=1)


# ============================================================
# ERRORS
# ============================================================

class ArtistAnalysisError(RuntimeError):
    pass


# ============================================================
# EXTRACT CV TEXT
# ============================================================

def extract_cv_text(
    file_path: str,
    max_characters: int = 45_000,
) -> str:
    """
    Extract readable text from a CV file.

    Currently supports:
    - PDF
    - DOCX
    - TXT
    - PNG
    - JPEG
    """

    path = Path(file_path)

    if not path.exists():
        raise ArtistAnalysisError(
            f"CV file not found: {file_path}"
        )

    suffix = path.suffix.lower()

    # --------------------------------------------------------
    # TXT
    # --------------------------------------------------------

    if suffix == ".txt":
        text = path.read_text(
            encoding="utf-8",
            errors="ignore",
        )

        return text[:max_characters]

    # --------------------------------------------------------
    # PDF
    # --------------------------------------------------------

    if suffix == ".pdf":

        try:
            from pypdf import PdfReader
        except ImportError as error:
            raise ArtistAnalysisError(
                "PDF support requires pypdf. "
                "Install it with: pip install pypdf"
            ) from error

        try:
            reader = PdfReader(str(path))

            pages = []

            for page in reader.pages:
                page_text = page.extract_text()

                if page_text:
                    pages.append(page_text)

            text = "\n".join(pages)

        except Exception as error:
            raise ArtistAnalysisError(
                f"Could not read PDF CV: {error}"
            ) from error

        text = text.strip()
        if not text:
            text = _extract_scanned_pdf_text(path, max_characters)

        return text[:max_characters]

    # --------------------------------------------------------
    # DOCX
    # --------------------------------------------------------

    if suffix == ".docx":

        try:
            from docx import Document
        except ImportError as error:
            raise ArtistAnalysisError(
                "DOCX support requires python-docx. "
                "Install it with: pip install python-docx"
            ) from error

        try:
            document = Document(str(path))

            # CV templates commonly put all education/credits in table cells.
            # Preserve body order and nested tables instead of losing those facts.
            from docx.table import Table
            from docx.text.paragraph import Paragraph
            from docx.oxml.ns import qn
            def blocks(element, parent):
                for child in element:
                    if child.tag == qn("w:p"):
                        value = Paragraph(child, parent).text.strip()
                        if value:
                            yield value
                    elif child.tag == qn("w:tbl"):
                        table = Table(child, parent)
                        seen = set()
                        for row in table.rows:
                            for cell in row.cells:
                                if cell._tc not in seen:
                                    seen.add(cell._tc)
                                    yield from blocks(cell._tc, cell)
            text = "\n".join(blocks(document.element.body, document))
            extras = []
            for section in document.sections:
                for area in (section.header, section.footer):
                    extras.extend(blocks(area._element, area))
            text = "\n".join(dict.fromkeys([text, *extras]))
            emphasis = [p.text.strip() for p in document.paragraphs if 0 < len(p.text.strip()) <= 120
                        and any(run.bold for run in p.runs)]
            if emphasis:
                text += "\nCV formatting emphasis (a layout clue, not an ability rating):\n" + "\n".join(dict.fromkeys(emphasis))

        except Exception as error:
            raise ArtistAnalysisError(
                f"Could not read DOCX CV: {error}"
            ) from error

        return text[:max_characters]

    # --------------------------------------------------------
    # IMAGE (photo or screenshot of a CV)
    # --------------------------------------------------------

    if suffix in {".png", ".jpg", ".jpeg"}:
        return _extract_image_text(path, max_characters)

    raise ArtistAnalysisError(
        f"Unsupported CV format: {suffix}. "
        "Use PDF, DOCX, TXT, PNG or JPEG."
    )


@serial_image_work
def _extract_image_text(path: Path, max_characters: int, *, timeout: int = 0) -> str:
    """Read a photographed or screenshot CV locally with bounded OCR."""
    try:
        import pytesseract
        from PIL import Image, ImageOps, UnidentifiedImageError
    except ImportError as error:
        raise ArtistAnalysisError(
            "Image CV support is temporarily unavailable. Please upload a PDF or DOCX CV."
        ) from error

    try:
        with Image.open(path) as source:
            source.verify()
        with Image.open(path) as source:
            image = ImageOps.exif_transpose(source)
            width, height = image.size
            if width < 200 or height < 200:
                raise ArtistAnalysisError(
                    "This CV image is too small to read. Please upload a clearer photo or screenshot."
                )
            if width * height > 40_000_000:
                raise ArtistAnalysisError(
                    "This CV image is too large. Please reduce its resolution and try again."
                )
            image = ImageOps.autocontrast(image.convert("L"))
            image.thumbnail((2400, 3200))
            text = pytesseract.image_to_string(image, lang="eng", timeout=timeout or 12).strip()
            # Sparse/column layouts can omit an entire education sidebar.
            # Keep both literal readings so the model can quote exact fragments.
            try:
                alternate = pytesseract.image_to_string(image, lang="eng", config="--psm 11", timeout=timeout or 12).strip()
                if alternate and alternate != text:
                    text += "\nAlternate OCR reading of the same CV (not extra credits):\n" + alternate
            except RuntimeError:
                pass  # A second-pass timeout must not erase the first reading.
    except ArtistAnalysisError:
        raise
    except (UnidentifiedImageError, OSError, ValueError) as error:
        raise ArtistAnalysisError(
            "This CV image could not be read. Please upload a valid PNG or JPEG image."
        ) from error
    except Exception as error:
        raise ArtistAnalysisError(
            "This CV image could not be analysed. Please upload a clearer photo or screenshot."
        ) from error

    if not text:
        raise ArtistAnalysisError(
            "We couldn't read any text in this CV image. Please upload a clearer photo or screenshot."
        )
    return text[:max_characters]


@serial_image_work
def _extract_scanned_pdf_text(path: Path, max_characters: int) -> str:
    """Read an image-only PDF locally without sending CV pages off-server."""
    try:
        import pymupdf
        import pytesseract
        from PIL import Image
    except ImportError as error:
        raise ArtistAnalysisError(
            "This PDF has no selectable text. Please upload a text-based PDF or DOCX CV."
        ) from error

    pages: list[str] = []
    try:
        with pymupdf.open(path) as document:
            # CVs should be short. The cap prevents a malformed document from
            # monopolising a worker while still covering ordinary portfolios.
            for page_index in range(min(len(document), 12)):
                page = document[page_index]
                # Bound raster size even when a PDF has oversized page dimensions.
                scale = min(2, 2400 / max(1, page.rect.width), 3200 / max(1, page.rect.height))
                pixmap = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False)
                image = Image.frombytes("RGB", (pixmap.width, pixmap.height), pixmap.samples)
                page_text = pytesseract.image_to_string(image, lang="eng", timeout=15).strip()
                if page_text:
                    pages.append(page_text)
                if sum(len(item) for item in pages) >= max_characters:
                    break
    except Exception as error:
        raise ArtistAnalysisError(
            "This PDF could not be read. Please upload a text-based PDF or DOCX CV."
        ) from error

    return "\n".join(pages)[:max_characters]


# ============================================================
# OPENAI INSTRUCTIONS
# ============================================================

ANALYSIS_INSTRUCTIONS = """
You are StageViva's Artist Intelligence Engine.

Your job is to analyse ONE dancer's CV and create a structured
representation of the dancer's professional profile.

The output will later be compared against StageViva
Opportunity Intelligence.

Your goal is NOT to make the dancer sound more impressive.

Your goal is:

"Based on the available evidence, what does this dancer
actually demonstrate?"

Keep the response concise. Artist DNA is for matching, not a full CV archive:
select the strongest and most relevant credits, training and evidence rather
than listing every item.

============================================================
CORE PRINCIPLES
============================================================

1. NEVER INVENT FACTS.

Only use information supported by the supplied CV.

If something is not stated:

use "unknown"

or:

[]

depending on the field.

Do not fill gaps using assumptions.

============================================================
2. SOURCE-GROUNDED ANALYSIS
============================================================

The CV text supplied to you is the factual source.

Do not use general knowledge to invent:

- experience
- qualifications
- roles
- companies
- dates
- nationality
- work rights
- languages
- physical characteristics
- dance levels

Everything must be supported by the CV.

Gender must never be inferred from a name, photograph, pronouns, roles or
assumptions. Record it only if the CV explicitly states it; otherwise use
"unknown". The performer can confirm it later in their profile.

============================================================
3. DISCIPLINE ANALYSIS
============================================================

Identify the performance disciplines demonstrated by the artist.

Possible disciplines include:

- classical_ballet
- contemporary
- jazz
- commercial
- hip_hop
- musical_theatre
- tap
- ballroom
- latin
- character
- folk
- acrobatics
- circus
- partnering
- improvisation
- singing
- acting

You may also identify another discipline when it is clearly
supported by the CV.

The order matters. List the artist's central professional identity first,
then supporting techniques. Use professional credits, stated performer type,
and named professional skills before a teaching qualification or a single
training line. For example, an artist with musical-theatre credits and
professional singing evidence is a musical-theatre / singing performer even
if the CV also lists classical ballet training. Do not make ballet the lead
discipline solely because it appears as a qualification.

Actively extract singing and acting when the CV gives direct evidence such as
credited singer / actor roles, a stated professional level, vocal range,
musical-theatre credits, or an explicitly named acting skill. Do not omit a
clearly evidenced performance discipline just because the CV is dance-led.

CLASSICAL BALLET LEVEL POLICY:
- "high" or "very_high" is reserved for a professional classical-ballet
  career: named employment with a ballet company, or substantial professional
  classical repertoire / rank evidence.
- A skills list, a ballet class, an exam, teacher training, or useful ballet
  technique alone is supporting technique and must be "medium" or lower.
- Do not label a musical-theatre, commercial, or contemporary performer as a
  high-level classical-ballet artist solely because ballet is listed among
  their skills. Their primary disciplines must reflect their professional
  credits and performer identity.

============================================================
4. DISCIPLINE LEVELS
============================================================

For each discipline that is supported by the CV, estimate the
dancer's demonstrated level.

Use ONLY:

very_high
high
medium
low
unknown

This is an assessment of the ARTIST.

It is NOT an assessment of an opportunity.

Use evidence such as:

- professional company experience
- professional roles
- advanced training
- major repertoire
- repeated professional performance
- specialist experience
- competition results
- qualifications

Be conservative.

Do not assign very_high simply because a discipline appears
on the CV.

============================================================
5. PROFESSIONAL EXPERIENCE
============================================================

Extract:

- professional companies
- roles
- ranks
- employment
- freelance work
- performance work
- relevant dates
- locations

Distinguish professional experience from education.
Put school, college and student performances in career.student_performances,
not professional_experience. Use the named institution/company, role, dates
and source context to classify; a school performance is not company employment.
A professional guest contract at a college can still be professional. Do not
invent an employer from a city or venue name. Only genuinely ambiguous credits
go in career.unclassified_performances, so the performer can clarify those few.
Keep each credit in exactly one of those arrays. Do not ask about clear cases.

PROFESSIONAL CREDIT PRIORITY:
- Preserve every recent, current, forthcoming, or especially significant
  professional credit that names a production, role and organisation.
- Ensemble, featured, cover and understudy responsibilities are professional
  credits; retain every responsibility stated in the role.
- Work with a professional cruise, theatre, production, dance or entertainment
  company is professional experience when the CV identifies it as such.
- For each retained production credit, create both a
  career.professional_experience entry and a repertoire entry where applicable.
- Never replace a named company and production with a generic summary, or
  drop a major credit because the CV also contains more dance work.

============================================================
6. REPERTOIRE
============================================================

Extract repertoire when explicitly stated.

For each work identify:

- work
- role
- choreographer
- company
- year

Do not invent missing information.

============================================================
7. TRAINING
============================================================

Extract:

- institution
- programme
- qualification
- dates
- current status

Do not automatically classify an institution as prestigious
unless the supplied CV itself provides evidence for that
classification.

If reputation cannot be established from the supplied source,
use:

"unknown"

============================================================
8. TEACHING
============================================================

Extract teaching experience and qualifications only when
explicitly supported.

============================================================
9. CHOREOGRAPHY
============================================================

Extract choreography experience when stated.

============================================================
10. CAPABILITIES
============================================================

Extract relevant capabilities such as:

- partnering
- pointe
- pas de deux
- improvisation
- acting
- singing
- choreography
- teaching
- specific dance techniques
- other clearly evidenced professional skills

Do not invent skill levels.

============================================================
11. LANGUAGES
============================================================

Only record languages explicitly stated in the CV.

============================================================
12. ELIGIBILITY
============================================================

Only record work rights or visa information if explicitly
provided.

Do not infer citizenship or work rights from a location.

============================================================
13. ACHIEVEMENTS
============================================================

Extract competitions, awards, scholarships and other
achievements when explicitly stated.

============================================================
14. PREFERENCES
============================================================

Only populate preferences when they are explicitly stated in
the supplied CV.
When the CV explicitly names internships, apprenticeships, trainee positions,
contracts or freelance work as desired work, retain those in
preferences.contract_preferences as well as target_roles. Do not ask again
about preferences already stated clearly. Never infer preferences from ability.

Do not infer preferred countries, companies or roles simply
from previous experience.

============================================================
15. INTELLIGENCE
============================================================

Identify the dancer's strongest professionally relevant
characteristics based on evidence.

Examples:

- strong professional ballet experience
- extensive classical repertoire
- contemporary experience
- professional stage experience
- partnering experience

Every strength must be supported by evidence.

Also identify genuinely missing information that could be useful
for future opportunity matching.

Prioritise questions that materially decide whether an opportunity is viable:

- age or date of birth, only when age-restricted work is relevant
- current location and work authorisation
- availability for new work
- willingness to relocate
- preferred contract types and performer disciplines

Do NOT ask for detailed repertoire venues, individual production dates,
choreographers or training-course completion unless the missing fact directly
affects eligibility for a likely opportunity. Keep questions short and easy to
answer. Put availability in preferences.availability when it is confirmed.

============================================================
16. PHYSICAL INFORMATION
============================================================

Extract height if explicitly stated.

Do NOT infer height from photographs.

Do not infer physical characteristics from the dancer's name,
roles, nationality or company.

If a headshot is not supplied to this analysis:

headshot_available = false

============================================================
17. IDENTITY
============================================================

Extract:

- name
- age
- date_of_birth (ISO YYYY-MM-DD when explicitly stated; otherwise "unknown")
- nationality
- location

Only when supported by the CV.

Nationality is a legal or personal national identity, such as "British",
"Spanish", "Irish", or "French". Extract it only when the CV explicitly
labels it as nationality, citizenship, passport/work nationality, or plainly
states that the performer is a national of that country.

Never use ethnicity, heritage, casting type, appearance, complexion, or a
"looks" line as nationality. In particular, terms such as "Hispanic",
"Mediterranean", "Latino", "mixed race", or "ethnically ambiguous" are not
nationalities. They must not populate identity.nationality and must not affect
location, work rights, eligibility, or matching.

If not available:

"unknown"

============================================================
18. CURRENT STAGE
============================================================

Determine the current professional stage only from evidence
contained in the CV.

Examples:

- professional dancer
- emerging professional
- student
- graduate
- freelance dancer

Do not invent a stage that is not supported.

============================================================
19. TRAJECTORY
============================================================

Summarise the professional trajectory using only evidence from
the CV.

Examples:

- professional ballet training → professional company
- conservatoire training → freelance performance
- student → graduate → company dancer

Do not speculate about future career plans.

============================================================
20. EVIDENCE
============================================================

Evidence must come from the supplied CV.

Prefer short exact snippets.

Do not create fake quotations.

============================================================
21. FINAL OUTPUT
============================================================

Return ONLY structured JSON matching ARTIST_SCHEMA.

Do not return markdown.

Do not return explanations outside the JSON.
"""


# ============================================================
# ANALYSE ARTIST
# ============================================================

def cv_model_input(cv_path, text):
    """Include bounded visual layout in the same request for image CVs.

    Literal facts still have to match extracted source text. Formatting alone
    never establishes a numerical skill level or a protected personal attribute.
    """
    path = Path(cv_path)
    if path.suffix.lower() not in {".png", ".jpg", ".jpeg"}:
        return text
    import base64
    from io import BytesIO
    from PIL import Image, ImageOps
    with Image.open(path) as source:
        if source.width*source.height > 40_000_000:
            return text
        image = ImageOps.exif_transpose(source).convert("RGB")
        image.thumbnail((1800, 2400))
        buffer = BytesIO(); image.save(buffer, format="JPEG", quality=80)
    encoded = base64.b64encode(buffer.getvalue()).decode("ascii")
    return [{"role": "user", "content": [{"type": "input_text", "text": text},
            {"type": "input_image", "image_url": "data:image/jpeg;base64,"+encoded, "detail": "high"}]}]


def analyse_artist(
    cv_path: str,
    client: Optional[OpenAI] = None,
) -> dict[str, Any]:
    """
    Extract a CV and analyse it into structured Artist DNA.
    """

    load_dotenv()

    cv_text = extract_cv_text(cv_path)

    if not cv_text.strip():
        raise ArtistAnalysisError(
            f"No usable text could be extracted from {cv_path}."
        )

    prompt = (
        f"CV TEXT "
        f"(the only factual source for extraction):\n"
        f"{indexed_source(cv_text)}"
    )

    reserve_ai_request(ARTIST_ANALYSIS_MODEL, "artist_analysis")
    active_client = client or _analysis_client()
    response = active_client.responses.create(
        model=ARTIST_ANALYSIS_MODEL,
        **_reasoning_options(),
        max_output_tokens=10_000,
        instructions=ANALYSIS_INSTRUCTIONS + EXTRACTION_INSTRUCTIONS,
        input=cv_model_input(cv_path, prompt),
        text={
            "format": {
                "type": "json_schema",
                "name": "stageviva_artist",
                "strict": True,
                "schema": ARTIST_SCHEMA,
            }
        },
    )

    try:
        artist = resolve_source_references(json.loads(response.output_text), cv_text)
        first_facts = take_facts({FACTS_FIELD: artist.get(FACTS_FIELD, {})}, cv_text)[FACTS_FIELD]
        artist = _normalise_artist_disciplines(artist)
        artist = _supplement_explicit_performance_disciplines(artist, cv_text)
        artist = _cap_training_only_classical_ballet(artist)
        artist = _audit_artist_dna(artist, cv_text, active_client)
        # A concise second pass must not silently erase grounded first-pass
        # education/credits. Merge exact source-backed facts, never model scores.
        checked = take_facts({FACTS_FIELD: artist.get(FACTS_FIELD, {})}, cv_text)[FACTS_FIELD]
        for collection in ("events", "abilities"):
            rows = checked.setdefault(collection, [])
            for row in first_facts.get(collection, []):
                signature = (row.get("style"), row.get("institution"), row.get("kind"), tuple(row.get("evidence", []))) if collection == "events" else (row.get("name"), tuple(row.get("evidence", [])))
                existing = {(r.get("style"), r.get("institution"), r.get("kind"), tuple(r.get("evidence", []))) if collection == "events" else (r.get("name"), tuple(r.get("evidence", []))) for r in rows}
                if signature not in existing:
                    rows.append(row)
        if first_facts.get("engine_version"):
            checked["engine_version"] = first_facts["engine_version"]
        artist[FACTS_FIELD] = checked
        artist = _normalise_artist_disciplines(artist)
        artist = _supplement_explicit_performance_disciplines(artist, cv_text)
        artist = _cap_training_only_classical_ballet(artist)
        return take_facts(normalise_profile(_remove_appearance_from_nationality(artist), cv_text), cv_text)

    except json.JSONDecodeError as error:
        raise ArtistAnalysisError(
            "OpenAI returned invalid structured output."
        ) from error


_DISCIPLINE_ALIASES = {
    "ballet": "classical_ballet",
    "classical ballet": "classical_ballet",
    "musical theatre": "musical_theatre",
    "musical theater": "musical_theatre",
    "hip hop": "hip_hop",
}


def _remove_appearance_from_nationality(artist: dict[str, Any]) -> dict[str, Any]:
    """Prevent casting-look labels from being shown as a performer's nationality.

    This is a final deterministic safeguard after both AI extraction passes.
    It deliberately does not infer a replacement nationality: the performer can
    confirm it in their editable profile when their CV does not state one.
    """
    identity = artist.get("identity")
    if not isinstance(identity, dict):
        return artist
    nationality = str(identity.get("nationality") or "").strip()
    appearance_markers = (
        "hispanic", "mediterranean", "latino", "latina", "ethnicity",
        "ethnic", "mixed race", "ethnically ambiguous", "appearance", "looks",
    )
    if any(marker in nationality.casefold() for marker in appearance_markers):
        identity["nationality"] = "unknown"
    return artist


def _material_credit_lines(cv_text: str) -> list[str]:
    """Surface CV rows most likely to be silently lost during summarisation."""
    lines: list[str] = []
    role_markers = (
        "ensemble", "understudy", "cover ", "featured", "solo", "lead ",
        "principal", "singer", "dancer", "swing", "captain", "actor",
    )
    for raw_line in cv_text.splitlines():
        line = re.sub(r"\s+", " ", raw_line).strip()
        lowered = line.lower()
        if (
            re.search(r"\b(?:19|20)\d{2}\b", line)
            and any(marker in lowered for marker in role_markers)
        ):
            lines.append(line)
    return lines[:20]


def _audit_artist_dna(
    artist: dict[str, Any], cv_text: str, client: OpenAI,
) -> dict[str, Any]:
    """Run a second source-grounded pass before a profile can be stored.

    The first pass is optimised for clean extraction. This pass is deliberately
    adversarial: it checks that a concise summary did not discard a material
    professional credit, named employer, singer/actor evidence, or current
    performer identity visible in the source CV.
    """
    candidates = _material_credit_lines(cv_text)
    reserve_ai_request(ARTIST_ANALYSIS_MODEL, "artist_quality_audit")
    response = client.responses.create(
        model=ARTIST_ANALYSIS_MODEL,
        **_reasoning_options(),
        max_output_tokens=10_000,
        instructions=EXTRACTION_INSTRUCTIONS + """
You are StageViva's Artist DNA quality-control pass.

Compare the draft Artist DNA with the source CV. Return a corrected COMPLETE
Artist DNA using the supplied JSON schema, not a patch.

Your task is to catch omissions before the performer sees their profile:
- Every material professional credit with a named production, role and company
  must appear in career.professional_experience and, if a production, repertoire.
- Keep all explicitly stated ensemble, featured, cover, understudy, swing,
  singer and actor responsibilities.
- Ensure the primary career identity and discipline ordering reflect credits,
  not just training.
- A professional singing statement, vocal range or credited singer role must
  be represented as singing; an explicit jazz credit or skill as jazz.
- Classical ballet may be high only for a demonstrated professional ballet
  career, never merely for training or an isolated skill listing.
- Educational/student performances belong only in career.student_performances.
  Keep genuinely unclear credits in career.unclassified_performances. Preserve
  explicit date_of_birth; never invent an age from graduation or career dates.

Use the CV as the sole source. Preserve correct draft content; do not invent
facts. Return only JSON matching the schema.
""",
        input=(
            f"SOURCE CV:\n{indexed_source(cv_text)}\n\n"
            f"MATERIAL CREDIT LINES TO CHECK:\n{json.dumps(candidates, ensure_ascii=False)}\n\n"
            f"DRAFT ARTIST DNA:\n{json.dumps(artist, ensure_ascii=False)}"
        ),
        text={
            "format": {
                "type": "json_schema",
                "name": "stageviva_artist_quality_checked",
                "strict": True,
                "schema": ARTIST_SCHEMA,
            }
        },
    )
    try:
        return resolve_source_references(json.loads(response.output_text), cv_text)
    except json.JSONDecodeError as error:
        raise ArtistAnalysisError("OpenAI returned invalid quality-control output.") from error


def _normalise_artist_disciplines(artist: dict[str, Any]) -> dict[str, Any]:
    """Keep AI output in the shared matching vocabulary.

    The structured schema permits strings so a model can express an unfamiliar
    style. Familiar labels, however, must use the same keys as Opportunity
    Intelligence; otherwise a confirmed singer can look absent to matching.
    """
    disciplines = artist.get("disciplines")
    if not isinstance(disciplines, list):
        return artist

    for item in disciplines:
        if not isinstance(item, dict):
            continue
        raw = str(item.get("discipline", "")).strip().lower()
        item["discipline"] = _DISCIPLINE_ALIASES.get(raw, raw.replace(" ", "_"))
    return artist


def _supplement_explicit_performance_disciplines(
    artist: dict[str, Any], cv_text: str,
) -> dict[str, Any]:
    """Retain unambiguous artist-declared core skills if a concise AI pass omits them.

    This is deliberately narrow: a discipline is added only where the CV calls
    the artist a professional singer or names a vocal range, or directly names
    jazz expertise. It prevents a dance-heavy layout from hiding material that
    is decisive for musical-theatre matching.
    """
    disciplines = artist.setdefault("disciplines", [])
    if not isinstance(disciplines, list):
        return artist

    existing = {
        str(item.get("discipline", "")).strip().lower()
        for item in disciplines if isinstance(item, dict)
    }
    compact_text = re.sub(r"\s+", " ", cv_text).lower()

    def add_if_missing(name: str, evidence: str) -> None:
        if name not in existing:
            disciplines.append({
                "discipline": name,
                "level": "high",
                "evidence": [evidence],
                "confidence": "high",
            })
            existing.add(name)

    if (
        "singer-professional" in compact_text
        or "singer professional" in compact_text
        or "vocal range" in compact_text
    ):
        add_if_missing("singing", "CV explicitly states professional singing ability or vocal range")

    if "jazz dancing" in compact_text or "jazz theatre company" in compact_text:
        add_if_missing("jazz", "CV explicitly lists jazz dancing or a jazz theatre credit")

    return artist


def _cap_training_only_classical_ballet(artist: dict[str, Any]) -> dict[str, Any]:
    """Do not mistake ballet training for a professional ballet career."""
    disciplines = artist.get("disciplines", [])
    if not isinstance(disciplines, list):
        return artist

    career_evidence = json.dumps(
        {"career": artist.get("career", {}), "repertoire": artist.get("repertoire", [])},
        ensure_ascii=False,
    ).lower()
    professional_ballet_role = any(marker in career_evidence for marker in (
        "company dancer", "principal", "soloist", "corps de ballet", "ballet dancer",
    ))
    named_ballet_context = any(marker in career_evidence for marker in (
        "ballet company", "ballet theatre", "ballet theater", "ballet cymru",
        "professional ballet",
    ))
    has_professional_ballet_career = professional_ballet_role and named_ballet_context

    for item in disciplines:
        if not isinstance(item, dict) or item.get("discipline") != "classical_ballet":
            continue
        if item.get("level") in {"high", "very_high"} and not has_professional_ballet_career:
            item["level"] = "medium"
            item["confidence"] = "medium"
    return artist


def enrich_artist_dna(
    artist_dna: dict[str, Any],
    answers: list[dict[str, str]],
    client: Optional[OpenAI] = None,
) -> dict[str, Any]:
    """Merge performer-confirmed answers into Artist DNA without inventing facts."""
    load_dotenv()
    reserve_ai_request(ARTIST_ANALYSIS_MODEL, "artist_enrichment")
    response = (client or _analysis_client()).responses.create(
        model=ARTIST_ANALYSIS_MODEL,
        **_reasoning_options(),
        max_output_tokens=3_500,
        instructions=(
            "You update a performing artist's structured Artist DNA. Preserve all confirmed "
            "facts in the existing DNA unless a performer explicitly corrects them. Use only "
            "the performer answers to fill gaps; never infer or invent missing facts. Recompute "
            "intelligence.missing_information and intelligence.questions_to_ask, removing questions "
            "that have been answered and keeping only concise questions that materially improve matching."
        ),
        input=(
            "EXISTING ARTIST DNA:\n"
            f"{json.dumps(artist_dna, ensure_ascii=False)}\n\n"
            "PERFORMER-CONFIRMED ANSWERS:\n"
            f"{json.dumps(answers, ensure_ascii=False)}"
        ),
        text={
            "format": {
                "type": "json_schema",
                "name": "stageviva_artist_enriched",
                "strict": True,
                "schema": ARTIST_ENRICHMENT_SCHEMA,
            }
        },
    )
    try:
        enriched = json.loads(response.output_text)
        enriched.pop("numeric_style_assessment", None)
        # Follow-up answers must not replace source-checked private facts.
        enriched.pop(FACTS_FIELD, None)
        return enriched
    except json.JSONDecodeError as error:
        raise ArtistAnalysisError("OpenAI returned invalid structured output.") from error


# ============================================================
# COMMAND LINE
# ============================================================

def main() -> None:

    parser = argparse.ArgumentParser(
        description=(
            "Analyse a StageViva dancer CV "
            "and create Artist DNA."
        )
    )

    parser.add_argument(
        "cv_path",
        help="Path to the dancer CV.",
    )

    parser.add_argument(
        "--output",
        default="artist_dna.json",
        help="Output JSON file.",
    )

    args = parser.parse_args()

    result = analyse_artist(
        args.cv_path
    )

    output_path = Path(args.output)

    output_path.write_text(
        json.dumps(
            result,
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    print(
        f"Artist DNA created: {output_path}"
    )


# ============================================================
# ENTRY POINT
# ============================================================

if __name__ == "__main__":
    main()
