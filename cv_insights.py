"""Strict, evidence-linked CV understanding and review discussions."""

from __future__ import annotations

import json
import re
from datetime import date
from typing import Any

from langchain_core.prompts import ChatPromptTemplate

from company_tiers import recommend_company_tiers
from model_provider import ModelProviderError, invoke_prompt, runtime_models


REQUIRED_INSIGHT_IDS = (
    "experience_years",
    "career_stage",
    "skills",
    "domains",
    "education",
    "location",
    "recommended_roles",
    "opportunity_path",
)

_ANALYSIS_SCHEMA = """{
  "summary": "user-facing text",
  "insights": [
    {"id": "experience_years", "label": "user-facing text", "value": "user-facing text or array", "basis": "explicit or derived", "confidence": 0.0, "evidence_quotes": ["exact CV quote"], "explanation": "user-facing text"},
    {"id": "career_stage", "label": "...", "value": "...", "basis": "derived", "confidence": 0.0, "evidence_quotes": [], "explanation": "..."},
    {"id": "skills", "label": "...", "value": [], "basis": "explicit or derived", "confidence": 0.0, "evidence_quotes": [], "explanation": "..."},
    {"id": "domains", "label": "...", "value": [], "basis": "derived", "confidence": 0.0, "evidence_quotes": [], "explanation": "..."},
    {"id": "education", "label": "...", "value": "...", "basis": "explicit or derived", "confidence": 0.0, "evidence_quotes": [], "explanation": "..."},
    {"id": "location", "label": "...", "value": "...", "basis": "explicit or derived", "confidence": 0.0, "evidence_quotes": [], "explanation": "..."},
    {"id": "recommended_roles", "label": "...", "value": [], "basis": "derived", "confidence": 0.0, "evidence_quotes": [], "explanation": "..."},
    {"id": "opportunity_path", "label": "...", "value": "...", "basis": "derived", "confidence": 0.0, "evidence_quotes": [], "explanation": "..."}
  ],
  "recommendation": {"path": "internship or job or either", "level": "user-facing text", "role_titles": ["user-facing text"], "reason": "user-facing text", "confidence": 0.0}
}"""


def _json_object(text: str) -> dict[str, Any]:
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip(), flags=re.IGNORECASE)
    match = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
    if not match:
        raise ValueError("The model did not return a JSON object.")
    value = json.loads(match.group(0))
    if not isinstance(value, dict):
        raise ValueError("The model response must be an object.")
    return value


def _normalise(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip().casefold()


def _quote_is_present(quote: str, cv_text: str) -> bool:
    clean_quote = _normalise(quote).strip("… .,:;\"'“”")
    return len(clean_quote) >= 3 and clean_quote in _normalise(cv_text)


def _has_arabic(value: object) -> bool:
    return bool(re.search(r"[\u0600-\u06ff]", str(value or "")))


# --- Deterministic CV pre-extraction -------------------------------------------------

_MONTH_RE = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|"
    r"sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
)
_PRESENT_RE = r"(?:present|current(?:ly)?|now|ongoing|today|to date|till date|حتى الآن|حتي الان|الآن|حاليا|حاليًا|حالياً)"
_ENDPOINT_RE = (
    rf"(?:{_MONTH_RE}\.?,?\s+(?:19|20)\d\d(?!\d)|(?:0?[1-9]|1[0-2])\s*/\s*(?:19|20)\d\d(?!\d)|(?:19|20)\d\d(?!\d))"
)
_RANGE_RE = re.compile(
    rf"(?<![\w/])(?P<start>{_ENDPOINT_RE})\s*(?:[-–—‒―]|\bto\b|\buntil\b|\btill\b|\bthrough\b)\s*"
    rf"(?P<end>{_ENDPOINT_RE}|{_PRESENT_RE})",
    re.IGNORECASE,
)
_HEADING_WORDS = frozenset(
    "experience work professional employment history internships internship career education academic background "
    "qualifications qualification training selected projects project personal technical skills skill core key "
    "technologies tech stack tools competencies expertise summary profile objective about me languages certifications "
    "certificates certification awards achievements honors publications volunteer volunteering references interests "
    "links contact courses activities extracurricular hobbies and of additional relevant details information other "
    "programming frameworks soft open source highlights".split()
) | {"&"}
_HEADING_KEYWORDS = (
    ("experience", ("experience", "employment", "work history", "internship", "career history", "work")),
    ("education", ("education", "academic", "qualification")),
    ("projects", ("project",)),
    ("skills", ("skill", "technologies", "tech stack", "competenc", "expertise", "technical", "programming", "tools", "frameworks")),
    ("summary", ("summary", "profile", "objective", "about")),
    ("languages", ("languages",)),
    (
        "other",
        (
            "certif", "award", "achievement", "honor", "publication", "volunteer", "reference", "interest", "link",
            "contact", "training", "course", "activities", "extracurricular", "hobbies", "open source", "highlights",
        ),
    ),
)
_ROLE_NOUN_RE = re.compile(
    r"\b(?:engineer|developer|dev|architect|scientist|analyst|designer|manager|lead|head of|intern|specialist|"
    r"consultant|programmer|researcher|administrator|trainee|technician|director|coordinator|founder)\b",
    re.IGNORECASE,
)
_WORK_TYPE_RE = re.compile(
    r"^(?:part[- ]?time|full[- ]?time|remote|hybrid|on[- ]?site|contract|freelance|internship|temporary|"
    r"self[- ]?employed|volunteer|seasonal)$",
    re.IGNORECASE,
)
_LOCATION_WORDS = frozenset(
    "cairo giza alexandria egypt remote hybrid riyadh jeddah saudi arabia dubai uae emirates abu dhabi doha qatar "
    "kuwait usa us uk london berlin germany new city maadi nasr mansoura tanta of october 6th 6 sheikh zayed heliopolis "
    "dokki mohandessin amman jordan beirut lebanon remotely united states kingdom".split()
)
_SPOKEN_LANGUAGES = frozenset(
    "english arabic french german spanish italian chinese mandarin turkish russian japanese korean portuguese hindi "
    "urdu dutch native fluent proficient advanced intermediate basic beginner bilingual professional working "
    "proficiency mother tongue conversational elementary limited full and".split()
)
_KNOWN_TECH = frozenset(
    term.strip().casefold()
    for term in (
        "Python,Java,JavaScript,TypeScript,C,C++,C#,Go,Golang,Rust,Kotlin,Swift,PHP,Ruby,Scala,MATLAB,Bash,SQL,NoSQL,"
        "HTML,CSS,SASS,Dart,Solidity,FastAPI,Flask,Django,Spring,Spring Boot,Express,Express.js,Node.js,NestJS,Next.js,"
        "React,React.js,ReactJS,Vue,Vue.js,Angular,Svelte,Tailwind,Tailwind CSS,Bootstrap,jQuery,Redux,Flutter,"
        "React Native,.NET,ASP.NET,Laravel,LangChain,LangGraph,LlamaIndex,Ollama,OpenAI,Hugging Face,Transformers,"
        "PyTorch,TensorFlow,Keras,scikit-learn,Pandas,NumPy,SciPy,Matplotlib,OpenCV,spaCy,NLTK,XGBoost,LightGBM,RAG,LLM,"
        "LLMs,LLM agents,Multi-agent systems,Agentic AI,Prompt Engineering,Fine-tuning,Embeddings,Vector Databases,"
        "ChromaDB,Chroma,FAISS,Pinecone,Weaviate,Qdrant,Milvus,MCP,Kafka,RabbitMQ,Redis,Celery,MySQL,PostgreSQL,Postgres,"
        "SQLite,MongoDB,Cassandra,DynamoDB,Elasticsearch,Neo4j,Firebase,Supabase,Snowflake,BigQuery,Spark,PySpark,Hadoop,"
        "Airflow,dbt,Docker,Kubernetes,Terraform,Ansible,Jenkins,GitHub Actions,GitLab CI,CI/CD,Linux,Git,GitHub,GitLab,"
        "Nginx,AWS,GCP,Azure,Vercel,Heroku,Cloudflare,WebSockets,WebSocket,REST,REST APIs,GraphQL,gRPC,OAuth,JWT,"
        "Pydantic,SQLAlchemy,Alembic,Playwright,Selenium,Pytest,Jest,Cypress,Postman,Swagger,OpenAPI,Microservices,Agile,"
        "Scrum,Jira,Figma,Power BI,Tableau,Excel,Streamlit,Gradio,Jupyter,Computer Vision,NLP,Machine Learning,"
        "Deep Learning,Data Science,Data Engineering,ETL,Prometheus,Grafana"
    ).split(",")
)
_GENERIC_SEGMENT_WORDS = frozenset(
    "project projects github link demo live personal course team solo open source repo repository website".split()
)
_TECH_LINE_RE = re.compile(
    r"^(?:tech(?:nologies)?(?:\s+stack|\s+used)?|stack|built\s+with|tools(?:\s+used)?)\s*[:\-–]\s*(?P<rest>.+)$",
    re.IGNORECASE,
)
_INLINE_HEADING_RE = re.compile(r"^[#>\s*_\-•]*(?P<head>[A-Za-z &/]{3,40}?)\s*:\s*(?P<rest>\S.*)$")
_BULLET_RE = re.compile(r"^\s*(?:[-•*·▪►‣●]|\d+[.)])\s+")
_STUDENT_PATTERNS = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"\b(?:current|currently|final[- ]year|senior[- ]year|last[- ]year|(?:first|second|third|fourth|fifth|1st|2nd|3rd|4th|5th)[- ]year)\s+(?:[\w-]+\s+){0,3}?(?:student|undergraduate)\b",
        r"\bcurrently\s+(?:a\s+)?(?:studying|pursuing|enrolled|completing)\b",
        r"\b(?:i am|i'm)\s+(?:a|an)\s+(?:[\w-]+\s+){0,4}student\b",
        r"\b(?:undergraduate|university|college|cs|computer science|engineering|bachelor'?s?)\s+student\b",
        r"\bstudent\s+(?:at|in)\s+(?:the\s+)?(?:faculty|university|college|school|institute|academy)\b",
        r"\b(?:pursuing|studying)\s+(?:a\s+|an\s+)?(?:bachelor|b\.?sc|bsc|degree|master|m\.?sc)",
        r"\b(?:expected|anticipated)\s+graduation\b",
        r"\bgraduating\s+(?:in\s+)?(?:\w+\s+)?20\d\d\b",
        r"\bclass\s+of\s+20\d\d\b",
        r"(?<![\w\u0600-\u06ff])طالب(?:ة)?(?![\w\u0600-\u06ff])",
        r"متوقع\s+التخرج",
    )
)
_EXPECTED_YEAR_RE = re.compile(
    rf"\b(?:expected|anticipated|exp\.?)\b[^\n]{{0,40}}?(?:(?P<m>{_MONTH_RE})\.?,?\s+)?(?P<y>20\d\d)(?!\d)",
    re.IGNORECASE,
)


def _month_number(text: str) -> int | None:
    match = re.match(_MONTH_RE, text.strip().casefold())
    if not match:
        return None
    return ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"].index(
        match.group(0)[:3]
    ) + 1


def _parse_endpoint(text: str) -> tuple[int, int | None]:
    """Return (year, month); month is None when the CV only states a year."""
    value = text.strip()
    year = int(re.search(r"(?:19|20)\d\d", value).group(0))  # type: ignore[union-attr]
    numeric = re.match(r"^(0?[1-9]|1[0-2])\s*/", value)
    if numeric:
        return year, int(numeric.group(1))
    return year, _month_number(value)


def _interval(start_text: str, end_text: str, today: date) -> tuple[int, int] | None:
    """Convert a stated range to inclusive month indexes, or None when it is not a valid past/present range."""
    start_year, start_month = _parse_endpoint(start_text)
    today_index = today.year * 12 + today.month - 1
    if re.fullmatch(_PRESENT_RE, end_text.strip(), re.IGNORECASE):
        end_year, end_month, year_only_end = today.year, today.month, False
    else:
        end_year, end_month = _parse_endpoint(end_text)
        year_only_end = end_month is None
    if start_month is None and year_only_end and start_year == end_year:
        start_month, end_month = 1, 12
    else:
        # Year-only boundaries are read as mid-year so "2022 - 2024" counts as two years, not three.
        start_month = start_month or 7
        end_month = end_month or 6
    start = start_year * 12 + start_month - 1
    end = min(end_year * 12 + end_month - 1, today_index)
    if start > today_index or end < start:
        return None
    return start, end


def _merged_months(intervals: list[tuple[int, int]]) -> int:
    total = 0
    current: list[int] | None = None
    for start, end in sorted(intervals):
        if current and start <= current[1]:
            current[1] = max(current[1], end)
            continue
        if current:
            total += current[1] - current[0] + 1
        current = [start, end]
    if current:
        total += current[1] - current[0] + 1
    return total


def _heading_kind(line: str) -> str:
    cleaned = re.sub(r"^[#>\s*_\-•]+|[\s*_:]+$", "", line)
    if not cleaned or len(cleaned) > 45 or re.search(r"[^A-Za-z &/]", cleaned):
        return ""
    text = cleaned.casefold()
    tokens = re.findall(r"[a-z]+|&", text)
    if not tokens or any(token not in _HEADING_WORDS for token in tokens):
        return ""
    best, best_position = "", len(text) + 1
    for kind, keys in _HEADING_KEYWORDS:
        for key in keys:
            position = text.find(key)
            if 0 <= position < best_position:
                best, best_position = kind, position
    if best == "languages" and re.search(r"framework|tool|technolog|programming", text):
        return "skills"
    return best


def _is_spoken_language_text(text: str) -> bool:
    words = re.findall(r"[a-z]+", re.sub(r"\([^)]*\)", " ", text.casefold()))
    return bool(words) and all(word in _SPOKEN_LANGUAGES for word in words)


def _split_sections(text: str) -> list[tuple[str, list[str]]]:
    sections: list[tuple[str, list[str]]] = [("preamble", [])]
    for raw in text.splitlines():
        line = re.sub(r"\*\*|__|`", "", raw).strip()
        if not line:
            sections[-1][1].append("")
            continue
        kind = _heading_kind(line)
        if kind:
            sections.append((kind, []))
            continue
        inline = _INLINE_HEADING_RE.match(line)
        if inline and not _BULLET_RE.match(line):
            inline_kind = _heading_kind(inline.group("head"))
            if inline_kind in {"skills", "languages"}:
                is_spoken = inline_kind == "languages" and _is_spoken_language_text(inline.group("rest"))
                sections.append(("languages" if is_spoken else "skills", [inline.group("rest").strip()]))
                continue
        sections[-1][1].append(line)
    return sections


def _clean_header_piece(piece: str) -> str:
    return re.sub(r"\s+", " ", piece).strip(" \t,;:-–—·•|.")


def _is_location_piece(piece: str) -> bool:
    words = re.findall(r"[a-z0-9]+", piece.casefold())
    return bool(words) and all(word in _LOCATION_WORDS for word in words)


def _entry_fields(text: str) -> tuple[list[str], list[str]]:
    text = re.sub(r"\(([^)]*)\)", lambda match: f" | {match.group(1)} | ", text)
    pieces = re.split(r"\s*(?:\||•|·|–|—|\s-\s|@|\bat\b|,)\s*", text, flags=re.IGNORECASE)
    titles: list[str] = []
    employers: list[str] = []
    for raw_piece in pieces:
        piece = _clean_header_piece(raw_piece)
        if not piece or _WORK_TYPE_RE.match(piece) or _is_location_piece(piece):
            continue
        words = piece.split()
        if _ROLE_NOUN_RE.search(piece):
            if len(words) <= 7:
                titles.append(piece)
        elif (
            not employers
            and len(words) <= 6
            and len(piece) <= 45
            and piece[0].isalnum()
            and not re.search(r"\d{4}|@|https?:|www\.", piece)
            and piece.casefold() not in {"present", "current", "now"}
        ):
            employers.append(piece)
    return titles, employers


def _parse_experience(lines: list[str], today: date) -> dict[str, Any]:
    intervals: list[tuple[int, int]] = []
    ranges: list[str] = []
    quotes: list[str] = []
    titles: list[str] = []
    employers: list[str] = []
    for index, line in enumerate(lines):
        if not line or _BULLET_RE.match(line):
            continue
        found = False
        for match in _RANGE_RE.finditer(line):
            interval = _interval(match.group("start"), match.group("end"), today)
            if interval is None:
                continue
            found = True
            intervals.append(interval)
            ranges.append(re.sub(r"\s+", " ", match.group(0)).strip())
        if not found:
            continue
        quotes.append(line[:200])
        leftover = _RANGE_RE.sub(" ", line)
        headers = [leftover] if re.search(r"[A-Za-z]{2}", leftover) else []
        if not headers:
            back = index - 1
            while back >= 0 and len(headers) < 2 and lines[back] and not _BULLET_RE.match(lines[back]) and not _RANGE_RE.search(lines[back]):
                headers.insert(0, lines[back])
                back -= 1
        entry_titles: list[str] = []
        entry_employers: list[str] = []
        for header in headers:
            header_titles, header_employers = _entry_fields(header)
            entry_titles.extend(header_titles)
            entry_employers.extend(header_employers)
        following = lines[index + 1] if index + 1 < len(lines) else ""
        if (
            not entry_employers
            and following
            and not _BULLET_RE.match(following)
            and not _RANGE_RE.search(following)
            and len(following.split()) <= 8
            and not following.endswith(".")
        ):
            follow_titles, follow_employers = _entry_fields(following)
            entry_titles.extend(follow_titles)
            entry_employers.extend(follow_employers)
        titles.extend(entry_titles)
        employers.extend(entry_employers[:1])
    return {
        "intervals": intervals,
        "ranges": list(dict.fromkeys(ranges)),
        "quotes": list(dict.fromkeys(quotes)),
        "titles": titles,
        "employers": employers,
    }


def _split_top_level(text: str) -> list[str]:
    parts: list[str] = []
    depth = 0
    current: list[str] = []
    for char in text:
        if char in "([":
            depth += 1
        elif char in ")]":
            depth = max(0, depth - 1)
        if depth == 0 and char in ",;|•·▪":
            parts.append("".join(current))
            current = []
        else:
            current.append(char)
    parts.append("".join(current))
    return parts


def _clean_skill_items(text: str) -> list[str]:
    items: list[str] = []
    for part in _split_top_level(_BULLET_RE.sub("", text)):
        part = part.strip(" \t-–—•*·.:")
        if not part:
            continue
        inner_match = re.match(r"^(?P<outer>[^()]*?)\s*[(\[](?P<inner>[^)\]]*)[)\]]\s*(?P<tail>.*)$", part)
        if inner_match:
            outer = inner_match.group("outer").strip(" -–—.:")
            inner = inner_match.group("inner").strip()
            descriptive = (
                not inner
                or bool(re.search(r"\d", inner))
                or bool(re.fullmatch(r"(?:advanced|intermediate|basic|beginner|fluent|native|proficient|expert|familiar)", inner, re.I))
            )
            if descriptive:
                items.append(outer)
            else:
                if outer.casefold() in _KNOWN_TECH:
                    items.append(outer)
                items.extend(_clean_skill_items(inner))
            continue
        items.append(part)
    cleaned: list[str] = []
    for item in items:
        item = item.strip(" \t-–—•*·.:")
        words = item.split()
        if (
            not item
            or len(item) > 40
            or len(words) > 5
            or ":" in item
            or _is_spoken_language_text(item)
            or re.fullmatch(r"[\d\W]+", item)
        ):
            continue
        cleaned.append(item)
    return cleaned


def _skills_from_lines(lines: list[str], categories: list[str]) -> list[str]:
    skills: list[str] = []
    for line in lines:
        if not line:
            continue
        text = _BULLET_RE.sub("", line).strip()
        if len(text.split()) > 14 and "," not in text:
            continue
        category = re.match(r"^(?P<cat>[^:|,]{2,40}):\s*(?P<rest>.+)$", text)
        if category and len(category.group("cat").split()) <= 5:
            categories.append(category.group("cat").strip())
            text = category.group("rest")
        skills.extend(_clean_skill_items(text))
    return skills


def _project_tech(lines: list[str]) -> list[str]:
    skills: list[str] = []
    for line in lines:
        if not line:
            continue
        text = _BULLET_RE.sub("", line).strip()
        tech_line = _TECH_LINE_RE.match(text)
        if tech_line:
            skills.extend(_clean_skill_items(tech_line.group("rest")))
            continue
        segments = [segment.strip() for segment in text.split("|")]
        if len(segments) < 3 or any(len(segment.split()) > 4 for segment in segments):
            continue
        if not any(segment.casefold() in _KNOWN_TECH for segment in segments):
            continue
        for position, segment in enumerate(segments):
            words = set(re.findall(r"[a-z]+", segment.casefold()))
            known = segment.casefold() in _KNOWN_TECH
            if known or (
                position >= 1
                and segment
                and not words & _GENERIC_SEGMENT_WORDS
                and not re.search(r"\d{4}|@|https?:", segment)
            ):
                skills.extend(_clean_skill_items(segment))
    return skills


def _dedupe(values: list[str]) -> list[str]:
    seen: dict[str, str] = {}
    for value in values:
        key = value.casefold().strip()
        if key and key not in seen:
            seen[key] = value.strip()
    return list(seen.values())


def _headline_titles(lines: list[str]) -> list[str]:
    titles: list[str] = []
    for line in [line for line in lines if line][:8]:
        if re.search(r"@|https?:|www\.|linkedin|github|\d{7,}", line, re.IGNORECASE):
            continue
        for piece in re.split(r"\s*(?:\||•|·|–|—|\s/\s)\s*", line):
            piece = _clean_header_piece(piece)
            if piece and _ROLE_NOUN_RE.search(piece) and len(piece.split()) <= 7 and not re.search(r"\d", piece):
                titles.append(piece)
    return titles


def _detect_student(text: str, today: date) -> tuple[bool, int | None, str]:
    for match in _EXPECTED_YEAR_RE.finditer(text):
        year = int(match.group("y"))
        month = _month_number(match.group("m")) if match.group("m") else None
        if year > today.year or (year == today.year and (month is None or month >= today.month)):
            return True, year, match.group(0).strip()
    for pattern in _STUDENT_PATTERNS:
        match = pattern.search(text)
        if match:
            return True, None, match.group(0).strip()
    for match in _RANGE_RE.finditer(text):
        end = match.group("end")
        if re.fullmatch(_PRESENT_RE, end.strip(), re.IGNORECASE):
            line_start = text.rfind("\n", 0, match.start()) + 1
            line_end = text.find("\n", match.end())
            line = text[line_start : line_end if line_end >= 0 else len(text)]
            if re.search(r"\b(?:b\.?sc|bsc|bachelor|b\.?eng|degree|university|college|faculty|institute)\b", line, re.I):
                return True, None, line.strip()
    return False, None, ""


def extract_deterministic_cv_signals(cv_text: str, today: date | None = None) -> dict[str, Any]:
    """Extract verifiable CV facts without a model: merged experience duration, student status, skills, titles."""
    today = today or date.today()
    sections = _split_sections(cv_text or "")
    has_headings = len(sections) > 1

    experience: dict[str, list[Any]] = {"intervals": [], "ranges": [], "quotes": [], "titles": [], "employers": []}
    for kind, lines in sections:
        if kind == "experience":
            parsed = _parse_experience(lines, today)
            for key, values in parsed.items():
                experience[key].extend(values)
    # Concurrent roles (even across separate sections) must never be double-counted.
    months = _merged_months(experience["intervals"])
    years = round(months / 12, 2) if months else None

    student_text = "\n".join(
        line
        for kind, lines in sections
        if kind in {"education", "summary", "preamble"} or not has_headings
        for line in lines
    )
    is_student, graduation_year, student_evidence = _detect_student(student_text, today)

    categories: list[str] = []
    skills: list[str] = []
    project_skills: list[str] = []
    for kind, lines in sections:
        if kind == "skills":
            skills.extend(_skills_from_lines(lines, categories))
        elif kind == "projects":
            project_skills.extend(_project_tech(lines))
    if not skills:
        lowered = (cv_text or "").casefold()
        skills = [
            term for term in sorted(_KNOWN_TECH, key=len, reverse=True)
            if re.search(rf"(?<![a-z0-9+#]){re.escape(term)}(?![a-z0-9+#])", lowered)
        ]
        skills = [t for t in skills if len(t) > 1][:25]
    all_skills = _dedupe([*skills, *project_skills])[:60]

    headline_lines = next((lines for kind, lines in sections if kind == "preamble"), [])
    job_titles = _dedupe([*_headline_titles(headline_lines), *experience["titles"]])[:10]

    return {
        "years_experience": years,
        "experience_months": months,
        "experience_ranges": experience["ranges"],
        "experience_quotes": experience["quotes"][:8],
        "past_employers": _dedupe(experience["employers"]),
        "is_student": is_student,
        "graduation_year": graduation_year,
        "student_evidence": student_evidence,
        "skills": all_skills,
        "skill_categories": _dedupe(categories),
        "job_titles": job_titles,
        "explicit_years_phrase": bool(_EXPLICIT_YEARS_RE.search(cv_text or "")),
    }


def unpack_skill_values(values: list[str]) -> list[str]:
    """Flatten 'Category: a, b, c' and comma/semicolon-separated strings into atomic skills."""
    skills: list[str] = []
    for value in values:
        text = str(value or "").strip()
        category = re.match(r"^(?P<cat>[^:|,()]{2,40}):\s*(?P<rest>.+)$", text)
        if category and len(category.group("cat").split()) <= 5:
            text = category.group("rest")
        skills.extend(_clean_skill_items(text))
    return _dedupe(skills)


def clean_job_titles(values: list[str]) -> list[str]:
    """Split 'A | B' headlines and drop bare tools/topics that are not role titles."""
    titles: list[str] = []
    for value in values:
        for piece in re.split(r"\s*(?:\||•|·|\s/\s)\s*", str(value or "")):
            piece = _clean_header_piece(piece)
            if piece and _ROLE_NOUN_RE.search(piece) and len(piece.split()) <= 8:
                titles.append(piece)
    return _dedupe(titles)


def _clean_insight(item: dict[str, Any], cv_text: str) -> dict[str, Any]:
    insight_id = str(item.get("id") or "").strip()
    if insight_id not in REQUIRED_INSIGHT_IDS:
        raise ValueError(f"Unexpected CV insight: {insight_id}")
    label = " ".join(str(item.get("label") or "").split())
    raw_value = item.get("value")
    if isinstance(raw_value, list):
        value: str | list[str] = list(dict.fromkeys(" ".join(str(part).split()) for part in raw_value if str(part).strip()))[:30]
    else:
        value = " ".join(str(raw_value or "").split())
    if not label or not value:
        raise ValueError(f"Incomplete CV insight: {insight_id}")
    quotes = [" ".join(str(quote).split()) for quote in item.get("evidence_quotes") or [] if str(quote).strip()][:5]
    valid_quotes = [quote for quote in quotes if _quote_is_present(quote, cv_text)]
    requested_basis = str(item.get("basis") or "derived")
    basis = "explicit" if requested_basis == "explicit" and valid_quotes else "derived"
    confidence = max(0.0, min(1.0, float(item.get("confidence") or 0)))
    return {
        "id": insight_id,
        "label": label,
        "value": value,
        "basis": basis,
        "confidence": confidence,
        "evidence_quotes": valid_quotes,
        "explanation": " ".join(str(item.get("explanation") or "").split()),
        "review_state": "original",
    }


_AR_LABELS = {
    "experience_years": "سنوات الخبرة",
    "career_stage": "المرحلة المهنية",
    "skills": "المهارات",
    "domains": "المجالات",
    "education": "التعليم",
    "location": "الموقع",
    "recommended_roles": "الأدوار المقترحة",
    "opportunity_path": "مسار الفرصة",
}
_SENIOR_STAGE_RE = re.compile(
    r"\b(?:mid(?:[- ]?(?:career|level))?|senior|sr\.?|lead|principal|staff|expert)\b|متوسط|متقدم|خبير|كبير|سينيور|ميد",
    re.IGNORECASE,
)
_EXPLICIT_YEARS_RE = re.compile(r"\b\d+(?:\.\d+)?\+?\s*(?:years?|yrs?)\b|\d+\s*(?:سنة|سنوات|سنين)", re.IGNORECASE)
_ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")


def _first_number(value: object) -> float | None:
    match = re.search(r"\d+(?:[.,]\d+)?", str(value or "").translate(_ARABIC_DIGITS))
    return float(match.group(0).replace(",", ".")) if match else None


def _student_stage(years: float, language: str) -> str:
    if years >= 0.75:
        return "مبتدئ جاهز للعمل / طالب في سنة التخرج" if language == "ar" else "Early-Career / Final-Year Student (Junior-Ready)"
    return "طالب / مستوى مبتدئ" if language == "ar" else "Student / Entry-Level"


def _ground_experience(insight: dict[str, Any], signals: dict[str, Any], cv_text: str, language: str) -> float:
    """Replace a model duration that contradicts the CV's own dates; return the best-known years."""
    verified = signals.get("years_experience")
    claimed = _first_number(insight["value"])
    if verified is None:
        return claimed or 0.0
    has_years_phrase = bool(_EXPLICIT_YEARS_RE.search(cv_text))
    deviates = claimed is None or abs(claimed - verified) > max(0.5, verified * 0.35)
    unsupported_explicit = insight["basis"] == "explicit" and not has_years_phrase
    if not (deviates or unsupported_explicit) or (insight["basis"] == "explicit" and has_years_phrase):
        return claimed if claimed is not None else verified
    months = int(signals["experience_months"])
    if verified < 1:
        insight["value"] = f"حوالي {months} أشهر" if language == "ar" else f"About {months} month{'s' if months != 1 else ''}"
    else:
        insight["value"] = f"حوالي {verified:.1f} سنة" if language == "ar" else f"About {verified:.1f} years"
    ranges = "; ".join(signals["experience_ranges"][:5])
    insight["explanation"] = (
        f"تم حسابها من تواريخ الأدوار في السيرة ({ranges}) مع دمج الفترات المتداخلة حتى لا تُحسب الأدوار المتزامنة مرتين."
        if language == "ar"
        else f"Calculated from the dated roles in the CV ({ranges}); overlapping periods were merged so concurrent roles are not double-counted."
    )
    insight["basis"] = "derived"
    insight["evidence_quotes"] = [
        quote for quote in signals["experience_quotes"] if _quote_is_present(quote, cv_text)
    ][:5] or signals["experience_ranges"][:5]
    insight["confidence"] = max(insight["confidence"], 0.85)
    return verified


def _ground_skills(insight: dict[str, Any], signals: dict[str, Any]) -> None:
    """Repair skill lists that contain category headers or dropped a large part of the CV's own skills."""
    verified = list(signals.get("skills") or [])
    if not verified:
        return
    categories = {name.casefold() for name in signals.get("skill_categories") or []}
    value = insight["value"]
    claimed = value if isinstance(value, list) else _clean_skill_items(str(value))
    has_header = any(item.casefold().rstrip(":") in categories for item in claimed)
    claimed_keys = {item.casefold() for item in claimed}
    coverage = sum(1 for skill in verified if skill.casefold() in claimed_keys) / len(verified)
    if not (has_header or coverage < 0.6 or not isinstance(value, list)):
        return
    extras = [item for item in claimed if item.casefold().rstrip(":") not in categories]
    insight["value"] = _dedupe([*verified, *extras])[:40]


def _company_tiers(
    language: str, roles: list[str], by_id: dict[str, dict[str, Any]], signals: dict[str, Any], years: float
) -> dict[str, Any]:
    skills = by_id["skills"]["value"]
    location = by_id["location"]["value"]
    try:
        return recommend_company_tiers(
            target_role=roles[0] if roles else "",
            market=", ".join(location) if isinstance(location, list) else str(location),
            years_experience=years,
            is_student=bool(signals.get("is_student")),
            skills=skills if isinstance(skills, list) else [str(skills)],
            past_employers=signals.get("past_employers") or [],
            locale=language,
        )
    except Exception:
        return {}


def _review_from_output(output: dict[str, Any], cv_text: str, language: str) -> dict[str, Any]:
    items = output.get("insights")
    if not isinstance(items, list):
        raise ValueError("The model did not return CV insights.")
    cleaned = [_clean_insight(item, cv_text) for item in items if isinstance(item, dict)]
    by_id = {item["id"]: item for item in cleaned}
    if any(insight_id not in by_id for insight_id in REQUIRED_INSIGHT_IDS):
        raise ValueError("The model omitted a required CV insight.")
    recommendation = output.get("recommendation") or {}
    if not isinstance(recommendation, dict):
        raise ValueError("The model returned an invalid recommendation.")
    path = str(recommendation.get("path") or "").strip()
    if path not in {"internship", "job", "either"}:
        raise ValueError("The model returned an invalid opportunity path.")
    raw_roles = recommendation.get("role_titles") or []
    if not isinstance(raw_roles, list):
        raise ValueError("The model returned invalid role titles.")
    roles = [" ".join(str(role).split()) for role in raw_roles if str(role).strip()][:8]
    if not roles:
        raise ValueError("The model did not recommend any role titles.")
    summary = " ".join(str(output.get("summary") or "").split())
    level = " ".join(str(recommendation.get("level") or "").split())
    reason = " ".join(str(recommendation.get("reason") or "").split())
    if language == "ar":
        for item in cleaned:
            if not _has_arabic(item["label"]):
                item["label"] = _AR_LABELS[item["id"]]
    if not all([summary, level, reason, *(item["label"] for item in cleaned)]):
        raise ValueError("The model omitted user-facing CV review text.")
    # Technical skills and role titles may stay in English; only the prose must follow the locale.
    if language == "ar" and not all(_has_arabic(value) for value in (summary, reason)):
        raise ValueError("The model did not localize the full CV review in Arabic.")
    if language == "en" and any(_has_arabic(value) for value in (summary, reason)):
        raise ValueError("The model did not localize the full CV review in English.")
    for item in cleaned:
        if not item["explanation"]:
            item["explanation"] = "مبني على نص السيرة." if language == "ar" else "Based on the CV text."

    signals = extract_deterministic_cv_signals(cv_text)
    years = _ground_experience(by_id["experience_years"], signals, cv_text, language)
    _ground_skills(by_id["skills"], signals)
    if signals["is_student"] and years < 2.5:
        stage = _student_stage(years, language)
        stage_explanation = (
            f"السيرة تُظهر طالبًا حاليًا بخبرة موثقة حوالي {years:.1f} سنة، لذلك المرحلة مبتدئة وليست متوسطة أو متقدمة."
            if language == "ar"
            else f"The CV shows an active student with about {years:.1f} years of dated experience, so the stage is early-career rather than mid or senior."
        )
        career_stage = by_id["career_stage"]
        if _SENIOR_STAGE_RE.search(str(career_stage["value"])):
            career_stage["value"] = stage
            career_stage["basis"] = "derived"
            career_stage["explanation"] = stage_explanation
        if _SENIOR_STAGE_RE.search(level):
            level = stage
        junior_roles = [role for role in roles if not _SENIOR_STAGE_RE.search(role)]
        roles = junior_roles or roles
    return {
        "summary": summary,
        "insights": [by_id[insight_id] for insight_id in REQUIRED_INSIGHT_IDS],
        "recommendation": {
            "path": path,
            "level": level,
            "role_titles": roles,
            "reason": reason,
            "confidence": max(0.0, min(1.0, float(recommendation.get("confidence") or 0))),
            "basis": "derived",
        },
        "company_tiers": _company_tiers(language, roles, by_id, signals, years),
        "language": language,
        "review_status": "pending",
        "generated_by": "llm",
        "source_note": (
            "كل حقيقة مباشرة مرتبطة بنص موجود فعلًا في السيرة. التوصية تقييم وليست حقيقة." if language == "ar"
            else "Every direct fact is linked to text actually present in the CV. The recommendation is an assessment, not a fact."
        ),
    }


def _anchor_hints(signals: dict[str, Any]) -> str:
    """Compact, code-verified facts that stop small local models from guessing."""
    lines: list[str] = []
    years = signals.get("years_experience")
    if years is not None:
        lines.append(
            f"- Work experience from dated roles, overlapping periods merged: about {years:.1f} years "
            f"({'; '.join(signals['experience_ranges'][:6])})."
        )
    if signals.get("past_employers"):
        lines.append(f"- Employers named in the experience section: {', '.join(signals['past_employers'][:8])}.")
    if signals.get("is_student"):
        graduation = f", expected graduation {signals['graduation_year']}" if signals.get("graduation_year") else ""
        lines.append(f"- The candidate is currently a student{graduation}; do not label them mid-career or senior.")
    if signals.get("skills"):
        lines.append(f"- Skills listed in the CV (atomic): {', '.join(signals['skills'][:40])}.")
    if signals.get("job_titles"):
        lines.append(f"- Role titles found: {', '.join(signals['job_titles'][:6])}.")
    return "\n".join(lines) or "- None could be verified automatically."


def analyze_cv(cv_text: str, locale: str = "en") -> dict[str, Any]:
    """Read a CV once and return structured insights with verified evidence links."""
    language = "ar" if locale == "ar" else "en"
    if not cv_text.strip():
        raise ValueError("The CV has no readable text.")
    if not str(runtime_models.public().get("model") or "").strip():
        raise ModelProviderError("Choose an AI model before reviewing this CV.")
    anchors = _anchor_hints(extract_deterministic_cv_signals(cv_text))
    prompt = ChatPromptTemplate.from_messages([
        (
            "system",
            "You are a strict CV evidence auditor. Read the supplied CV and return JSON only. "
            "Never invent dates, skills, seniority, achievements, or experience. Distinguish explicit facts from derived assessments. "
            "Use basis=explicit only when the value is directly written in the CV and include exact short evidence_quotes copied from it. "
            "Use basis=derived when calculating duration, combining several lines, classifying a domain, deciding career stage, or recommending a path. "
            "For derived items, explain the reasoning and include the CV lines used when possible. "
            "Return: summary; insights with exactly these ids: experience_years, career_stage, skills, domains, education, location, recommended_roles, opportunity_path; "
            "and recommendation containing path (internship, job, or either), level, role_titles, reason, confidence. "
            "Experience years must not double-count overlapping roles. If dates are unclear, say that the duration is unclear instead of guessing. "
            "The verified anchors below were computed from the CV by code; trust them over any estimate and never contradict them. "
            "The skills insight must list individual skills, never category headings. "
            "Recommendation is always an assessment, never an explicit fact. "
            "Write every user-facing label, value, explanation, summary, and reason in simple friendly Arabic when language=ar, otherwise English. "
            "CRITICAL: JSON property names, insight ids, basis values, path values, and booleans/numbers must stay in English ASCII exactly as shown. "
            "Never translate a JSON key or enum. insights must be an array, not an object. Follow this exact shape:\n{schema}"
        ),
        ("human", "Language: {language}\nVerified anchors:\n{anchors}\n\nCV text:\n{cv_text}"),
    ])
    raw = invoke_prompt(
        prompt,
        {"language": language, "cv_text": cv_text[:24000], "schema": _ANALYSIS_SCHEMA, "anchors": anchors},
        json_mode=True,
        timeout=75,
    )
    try:
        return _review_from_output(_json_object(raw), cv_text, language)
    except (TypeError, ValueError):
        repair_prompt = ChatPromptTemplate.from_messages([
            (
                "system",
                "Repair the prior CV-audit response into the exact JSON schema below. Return JSON only. "
                "Preserve its evidence-based meaning; do not add facts. User-facing text follows the requested language. "
                "Translate every summary, label, value description, explanation, level, and reason into that language. "
                "Technical skill names and proper role titles may stay in their conventional English form. "
                "All JSON keys, ids, enum values, and numeric values must remain English ASCII and must not be translated. "
                "Respect the verified anchors; the skills insight lists individual skills, not category headings. "
                "insights must be an array with exactly eight items.\n{schema}",
            ),
            (
                "human",
                "Language: {language}\nVerified anchors:\n{anchors}\n\nOriginal CV:\n{cv_text}\n\nPrior response to repair:\n{raw}",
            ),
        ])
        repaired_raw = invoke_prompt(
            repair_prompt,
            {
                "language": language,
                "cv_text": cv_text[:24000],
                "raw": raw[:30000],
                "schema": _ANALYSIS_SCHEMA,
                "anchors": anchors,
            },
            json_mode=True,
            timeout=75,
        )
        return _review_from_output(_json_object(repaired_raw), cv_text, language)


def discuss_insight(
    *,
    cv_text: str,
    insight: dict[str, Any],
    requested_value: str,
    message: str,
    history: list[dict[str, str]],
    locale: str,
) -> dict[str, Any]:
    """Challenge a proposed edit and request evidence instead of silently overwriting the CV."""
    language = "ar" if locale == "ar" else "en"
    if not str(runtime_models.public().get("model") or "").strip():
        raise ModelProviderError("Choose an AI model before discussing this CV insight.")
    prompt = ChatPromptTemplate.from_messages([
        (
            "system",
            "You are a strict CV fact reviewer. The user wants to change one CV insight. "
            "Do not agree just because the user requested a different value. Compare the request with the original CV and conversation. "
            "If evidence is missing, return status=needs_evidence and ask one precise follow-up question. "
            "For experience duration, require the missing role or project, organisation, start date, end date, and whether it overlaps another role. "
            "For skills, require a project, job, course, or inspectable work showing use. For education or location, require the exact corrected fact. "
            "When the user supplies specific evidence, return status=accepted_as_claim. This remains a user claim, not CV-verified evidence. "
            "Return JSON: status (needs_evidence, accepted_as_claim, or rejected), message, follow_up_question, evidence_received (array), and updated_value. "
            "Use simple friendly Arabic when language=ar, otherwise English. "
            "Keep every JSON property name and status enum in English ASCII exactly as specified; translate only the user-facing text values."
        ),
        (
            "human",
            "Language: {language}\nOriginal insight: {insight}\nRequested value: {requested_value}\nLatest message: {message}\nConversation: {history}\nOriginal CV:\n{cv_text}",
        ),
    ])
    raw = invoke_prompt(
        prompt,
        {
            "language": language,
            "insight": json.dumps(insight, ensure_ascii=False),
            "requested_value": requested_value[:1000],
            "message": message[:3000],
            "history": json.dumps(history[-10:], ensure_ascii=False),
            "cv_text": cv_text[:18000],
        },
        json_mode=True,
        timeout=60,
    )
    output = _json_object(raw)
    status = str(output.get("status") or "needs_evidence")
    if status not in {"needs_evidence", "accepted_as_claim", "rejected"}:
        status = "needs_evidence"
    evidence = [" ".join(str(item).split()) for item in output.get("evidence_received") or [] if str(item).strip()][:10]
    if status == "accepted_as_claim" and not evidence:
        status = "needs_evidence"
    return {
        "status": status,
        "message": " ".join(str(output.get("message") or "").split()),
        "follow_up_question": " ".join(str(output.get("follow_up_question") or "").split()),
        "evidence_received": evidence,
        "updated_value": output.get("updated_value") or requested_value,
        "basis": "user_claim" if status == "accepted_as_claim" else insight.get("basis", "derived"),
        "verified_for_cv": False,
    }
