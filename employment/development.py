"""Deterministic qualification loop for Wazzefni.

The service deliberately separates readiness from hiring probability.  Language
models may explain these records elsewhere, but the stored scores and state
transitions are derived from evidence that can be inspected and replayed.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable

from sqlalchemy import func, select

from company_tiers import KNOWN_EMPLOYERS_BY_TIER, recommend_company_tiers
from document_store import get_active_document, get_cv_text

from .agents import generate_skill_assessment_questions, skill_assessment_question

from .database import SessionLocal, init_database
from .models import (
    AssessmentTurn,
    AuditEvent,
    CareerFact,
    CareerMilestone,
    CVChangeProposal,
    DevelopmentPlan,
    DevelopmentTask,
    LearningOpportunity,
    MarketRequirement,
    Opportunity,
    ReadinessSnapshot,
    SkillAssessment,
    SkillEvidence,
    TargetRole,
    UserProfile,
    utcnow,
)
from .repository import LOCAL_USER_ID


EVIDENCE_LEVELS = {
    "none": 0.0,
    "exposed": 0.2,
    "knowledge_verified": 0.5,
    "applied": 0.8,
    "interview_verified": 1.0,
}

SKILL_ALIASES: dict[str, tuple[str, ...]] = {
    "python": ("python",),
    "sql": ("sql", "mysql", "postgresql", "postgres", "sql server"),
    "nosql": ("nosql", "mongodb", "redis", "dynamodb", "sqlite", "cassandra"),
    "javascript": ("javascript", "js", "ecmascript"),
    "typescript": ("typescript", "ts"),
    "react": ("react", "react.js", "reactjs", "next.js"),
    "nodejs": ("node.js", "nodejs", "node"),
    "fastapi": ("fastapi", "fast api"),
    "django": ("django",),
    "rest_api": ("rest api", "rest apis", "restful", "api development", "api integration", "openapi"),
    "websockets": ("websockets", "websocket", "socket.io"),
    "kafka": ("kafka", "event-driven", "event driven", "rabbitmq", "streaming"),
    "llm_agents": ("llm agents", "llm", "llms", "multi-agent", "langgraph", "langchain", "agentic ai", "tool calling", "agent orchestration", "generative ai", "genai", "ai agents", "ai agent", "ai"),
    "rag": ("rag", "retrieval-augmented", "retrieval augmented", "vector", "embeddings", "semantic retrieval", "vector search"),
    "machine_learning": ("machine learning", "ml", "scikit-learn", "scikit learn", "xgboost", "feature engineering"),
    "deep_learning": ("deep learning", "pytorch", "tensorflow", "transformers", "huggingface", "hugging face", "nlp"),
    "model_eval": ("model evaluation", "evals", "benchmarking", "prompt engineering"),
    "docker": ("docker", "containers", "containerization"),
    "kubernetes": ("kubernetes", "k8s", "helm"),
    "cloud": ("cloud", "aws", "gcp", "azure", "google cloud"),
    "ci_cd": ("ci/cd", "ci cd", "github actions", "gitlab ci", "continuous integration", "continuous delivery"),
    "testing": ("testing", "tests", "pytest", "unit testing", "playwright", "jest", "tdd", "test automation"),
    "linux": ("linux", "ubuntu", "debian"),
    "git": ("git", "github", "version control"),
    "data_analysis": ("data analysis", "data analytics", "pandas", "exploratory data analysis"),
    "etl_pipelines": ("etl pipelines", "airflow", "dbt", "spark", "etl", "elt", "data pipelines"),
    "excel": ("excel", "spreadsheets", "power query"),
    "power_bi": ("power bi", "powerbi", "bi", "dax"),
    "tableau": ("tableau",),
    "statistics": ("statistics", "statistical", "hypothesis testing", "a/b testing"),
    "figma": ("figma",),
    "ux_research": ("ux research", "user research", "usability testing", "ux"),
    "prototyping": ("prototyping", "prototype", "wireframe", "wireframing"),
    "html_css": ("html/css", "html", "css", "tailwind", "sass"),
    "mobile": ("mobile", "flutter", "react native", "kotlin", "swift", "android", "ios"),
    "communication": ("communication", "presentation", "stakeholder"),
    "system_design": ("system design", "distributed systems", "microservices", "architecture"),
    "ui_design": ("ui design", "user interface design", "ui", "visual design", "design systems"),
    "java": ("java", "spring boot"),
    "go": ("golang", "go"),
    "r": ("r", "rstudio", "tidyverse"),
    "c": ("c", "ansi c"),
    "cpp": ("c++", "cpp", "modern c++"),
    "csharp": ("c#", "csharp", ".net", "asp.net"),
    "rust": ("rust", "cargo"),
    "php": ("php", "laravel"),
    "ruby": ("ruby", "rails", "ruby on rails"),
    "bash": ("bash", "shell scripting", "powershell"),
    "graphql": ("graphql", "graphql api"),
    "terraform": ("terraform", "infrastructure as code", "iac", "pulumi"),
    "observability": ("observability", "prometheus", "grafana", "opentelemetry", "metrics and logging"),
    "algorithms": ("algorithms", "data structures", "algorithm design"),
    "accessibility": ("accessibility", "a11y", "wcag", "screen reader"),
    "agile": ("agile", "scrum", "kanban"),
    "project_management": ("project management", "delivery management", "project planning"),
    "data_warehousing": ("data warehousing", "data warehouse", "snowflake", "bigquery", "redshift"),
    "mlops": ("mlops", "mlflow", "model serving", "model monitoring"),
    "browser_performance": ("web performance", "core web vitals", "lighthouse", "browser performance"),
    "product_analytics": ("product analytics", "amplitude", "mixpanel", "funnel analysis"),
    "security": ("application security", "cloud security", "secure development", "security"),
}

ROLE_BLUEPRINTS: tuple[tuple[tuple[str, ...], tuple[tuple[str, str, float, bool], ...]], ...] = (
    (("agentic ai", "llm engineer", "ai agent", "ai agents", "generative ai", "genai"), (
        ("python", "Python", 1.0, True), ("llm_agents", "LLM agents", 1.0, True),
        ("rag", "Retrieval-augmented generation", .85, True), ("fastapi", "FastAPI", .8, False),
        ("model_eval", "Model evaluation", .75, False), ("sql", "SQL", .65, False),
        ("docker", "Docker", .6, False), ("testing", "Testing", .6, False), ("git", "Git", .55, False),
        ("system_design", "System design & observability", .6, False), ("cloud", "Cloud deployment", .55, False),
    )),
    (("machine learning", "ai engineer", "ml engineer", "nlp", "data scientist", "data science", "artificial intelligence"), (
        ("python", "Python", 1.0, True), ("machine_learning", "Machine learning", 1.0, True),
        ("deep_learning", "Deep learning", .85, False), ("model_eval", "Model evaluation", .8, True),
        ("sql", "SQL", .7, False), ("fastapi", "FastAPI", .65, False), ("docker", "Docker", .55, False), ("git", "Git", .55, False),
        ("cloud", "Cloud & MLOps deployment", .55, False),
    )),
    (("data engineer", "analytics engineer", "big data"), (
        ("python", "Python", .95, True), ("sql", "SQL", 1.0, True), ("etl_pipelines", "ETL pipelines", .9, True),
        ("kafka", "Kafka and events", .7, False), ("docker", "Docker", .65, False), ("cloud", "Cloud", .65, False),
    )),
    (("data analyst", "business intelligence", "bi analyst", "bi developer"), (
        ("sql", "SQL", 1.0, True), ("excel", "Excel", .85, False),
        ("data_analysis", "Data analysis", 1.0, True), ("power_bi", "Power BI", .75, False),
        ("statistics", "Statistics", .65, False), ("communication", "Data storytelling", .55, False),
    )),
    (("full stack", "fullstack", "full-stack"), (
        ("javascript", "JavaScript", .95, True), ("react", "React", .85, True), ("rest_api", "REST APIs", .9, True),
        ("sql", "SQL", .8, True), ("testing", "Testing", .6, False), ("docker", "Docker", .55, False), ("git", "Git", .6, False),
    )),
    (("frontend", "front-end", "front end", "react developer"), (
        ("javascript", "JavaScript", 1.0, True), ("typescript", "TypeScript", .65, False), ("react", "React", .9, True),
        ("html_css", "HTML and CSS", .9, True), ("testing", "Testing", .65, False),
        ("git", "Git", .6, False), ("rest_api", "API integration", .65, False), ("prototyping", "UI implementation", .45, False),
    )),
    (("devops", "sre", "cloud engineer", "platform engineer", "site reliability"), (
        ("linux", "Linux", 1.0, True), ("docker", "Docker", 1.0, True), ("kubernetes", "Kubernetes", .85, False),
        ("cloud", "Cloud", .9, True), ("ci_cd", "CI/CD", .85, True), ("git", "Git", .7, False),
    )),
    (("mobile", "flutter", "react native", "android", "ios"), (
        ("mobile", "Mobile development", 1.0, True), ("rest_api", "REST APIs", .8, True),
        ("testing", "Testing", .6, False), ("git", "Git", .65, False),
    )),
    (("qa", "quality assurance", "test engineer", "sdet", "test automation"), (
        ("testing", "Testing", 1.0, True), ("python", "Python", .7, False), ("rest_api", "REST APIs", .75, True),
        ("ci_cd", "CI/CD", .55, False), ("git", "Git", .6, False),
    )),
    (("ui", "ux", "product designer"), (
        ("figma", "Figma", 1.0, True), ("ux_research", "UX research", .75, False),
        ("prototyping", "Prototyping", .9, True), ("communication", "Design communication", .6, False),
    )),
    (("backend", "back-end", "back end", "api developer", "python developer", "software engineer"), (
        ("python", "Python", .9, True), ("sql", "SQL", .85, True), ("rest_api", "REST APIs", 1.0, True),
        ("testing", "Testing", .7, False), ("docker", "Docker", .65, False), ("git", "Git", .65, False), ("linux", "Linux", .5, False),
    )),
)

OFFICIAL_PROGRAM_WATCHLIST = (
    {
        "provider": "Information Technology Institute (ITI)",
        "title": "ITI Professional Training Program (9-month)",
        "url": "https://iti.gov.eg/assets/pdfs/Student%20Handbook%20for%20ITI%20Programs.pdf",
        "requirements": ["Egyptian national", "Bachelor's degree", "Recent graduate", "Full-time commitment"],
        "skill_tags": ["python", "sql", "javascript", "react", "data_analysis", "ux_research"],
        "location": "Egypt — multiple branches",
    },
    {
        "provider": "Information Technology Institute (ITI)",
        "title": "ITI Intensive Code Camp",
        "url": "https://iti.gov.eg/assets/pdfs/Student%20Handbook%20for%20ITI%20Programs.pdf",
        "requirements": ["Egyptian graduate", "Bachelor's degree", "Full-time commitment"],
        "skill_tags": ["python", "sql", "javascript", "react", "docker", "linux"],
        "location": "Egypt — multiple branches",
    },
    {
        "provider": "National Telecommunication Institute (NTI)",
        "title": "NTI Training Programs",
        "url": "https://www.nti.sci.eg/",
        "requirements": [],
        "skill_tags": ["linux", "python", "communication"],
        "location": "Egypt",
    },
    {
        "provider": "Digital Egypt Pioneers Initiative (DEPI)",
        "title": "Digital Egypt Pioneers Initiative",
        "url": "https://depi.gov.eg/",
        "requirements": [],
        "skill_tags": ["python", "sql", "data_analysis", "javascript", "react", "ux_research"],
        "location": "Egypt",
    },
)


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat()


def _alias_pattern(alias: str) -> str:
    suffix = r"(?![a-z0-9+#])" if alias == "c" else r"(?![a-z0-9])"
    return rf"(?<![a-z0-9]){re.escape(alias)}{suffix}"


def _skill_key(value: str) -> str:
    lowered = " ".join(value.casefold().split())
    canonical = re.sub(r"[^a-z0-9+#.]+", "_", lowered).strip("_")
    if canonical in SKILL_ALIASES:
        return canonical
    matches = ((len(alias), key) for key, aliases in SKILL_ALIASES.items() for alias in aliases if re.search(_alias_pattern(alias), lowered))
    return max(matches, default=(0, canonical[:120]), key=lambda match: match[0])[1]


def _matches_skill(text: str, skill_key: str) -> bool:
    haystack = " ".join(text.casefold().split())
    canonical = skill_key.replace("_", " ")
    aliases = (*SKILL_ALIASES.get(skill_key, ()), canonical)
    return any(re.search(_alias_pattern(alias), haystack) for alias in aliases)


def _clamp(value: float) -> float:
    return round(max(0.0, min(100.0, value)), 1)


_CV_SECTIONS = {
    "experience": ("experience", "work experience", "professional experience", "employment history", "work history", "الخبرة", "الخبرة العملية", "الخبرات العملية"),
    "projects": ("projects", "selected projects", "personal projects", "technical projects", "academic projects", "المشاريع", "المشروعات"),
    "skills": ("skills", "technical skills", "core skills", "skills and tools", "core competencies", "technologies", "المهارات", "المهارات التقنية"),
    "summary": ("summary", "professional summary", "career summary", "profile", "objective", "about me", "نبذة", "الملخص المهني"),
    "other": ("contact", "education", "certifications", "training", "courses", "languages", "links", "awards", "activities", "volunteering", "references", "interests", "التعليم", "الشهادات", "اللغات"),
}
_CV_HEADINGS = {alias: section for section, aliases in _CV_SECTIONS.items() for alias in aliases}


def _active_cv(user_id: str) -> tuple[str, str]:
    document = get_active_document(user_id)
    document_id = str((document or {}).get("document_id") or "")
    if document_id:
        try:
            return document_id, get_cv_text(document_id, user_id)
        except FileNotFoundError:
            pass
    return "", ""


def _cv_sections(text: str) -> dict[str, list[str]]:
    sections: dict[str, list[str]] = {section: [] for section in _CV_SECTIONS}
    current = "other"
    for raw in text.splitlines():
        line = raw.strip(" #*\t")
        if not line:
            continue
        heading, _, content = line.partition(":")
        normalised = " ".join(heading.casefold().split())
        if normalised in _CV_HEADINGS:
            current = _CV_HEADINGS[normalised]
            line = content.strip()
        if line:
            sections[current].append(line)
    return sections


def _skill_text(lines: Iterable[str]) -> str:
    return re.sub(r"(?:https?://|www\.)\S+|\S+@\S+", " ", " ".join(lines), flags=re.IGNORECASE)


def _fact_skill_text(fact: CareerFact) -> str:
    value = fact.value.replace("_", " ")
    return f"{fact.fact_key.replace('_', ' ')} {value}" if fact.category.casefold() == "skill" else value


def sync_cv_skill_evidence(user_id: str) -> None:
    """Merge account-owned CV evidence and confirmed skill facts without lowering stronger proof."""
    document_id, text = _active_cv(user_id)
    sections = _cv_sections(text)
    applied = _skill_text(sections["experience"] + sections["projects"])
    listed = _skill_text(sections["skills"] + sections["summary"])
    with SessionLocal.begin() as session:
        facts = session.scalars(select(CareerFact).where(CareerFact.user_id == user_id, CareerFact.confirmed.is_(True))).all()
        skill_facts = [fact for fact in facts if fact.category.casefold() == "skill" or fact.fact_key == "primary_skills"]
        if not document_id and not skill_facts:
            return
        existing = {row.skill_key: row for row in session.scalars(select(SkillEvidence).where(SkillEvidence.user_id == user_id))}
        for key, aliases in SKILL_ALIASES.items():
            in_project = _matches_skill(applied, key)
            in_cv = in_project or _matches_skill(listed, key)
            matching_facts = [fact for fact in skill_facts if _matches_skill(_fact_skill_text(fact), key)]
            row = existing.get(key)
            if not (in_cv or matching_facts):
                if document_id and row is not None and row.source_type == "cv":
                    row.level = "none"
                    row.confirmed = False
                    row.source_id = ""
                    row.description = ""
                    row.metadata_json = {}
                elif document_id and row is not None and (row.metadata_json or {}).get("cv_document_id"):
                    row.metadata_json = {name: value for name, value in row.metadata_json.items() if name not in {"cv_document_id", "cv_source"}}
                continue
            source = "cv_experience_or_project" if in_project else "cv_skills_section" if in_cv else "confirmed_career_fact"
            level = "applied" if in_project else "knowledge_verified"
            if row is None:
                row = SkillEvidence(user_id=user_id, skill_key=key, label=aliases[0].title())
                session.add(row)
            metadata = dict(row.metadata_json or {})
            current = EVIDENCE_LEVELS.get(row.level, 0) if row.confirmed else 0
            refresh_cv_source = in_cv and row.source_type == "cv" and EVIDENCE_LEVELS.get(level, 0) == current
            if EVIDENCE_LEVELS[level] > current or refresh_cv_source:
                row.level = level
                row.confirmed = True
                row.source_type = "cv" if in_cv else "career_fact"
                row.source_id = document_id if in_cv else matching_facts[0].id
                row.description = "Mentioned in CV experience or projects." if in_project else "Listed in CV skills or summary." if in_cv else "Recorded in a confirmed career fact."
                metadata = {"source": source}
            if in_cv:
                metadata.update({"cv_document_id": document_id, "cv_source": source})
            elif document_id:
                metadata.pop("cv_document_id", None)
                metadata.pop("cv_source", None)
            if matching_facts:
                metadata["fact_ids"] = sorted(fact.id for fact in matching_facts)
            row.metadata_json = metadata


def _profile_terms(value: Any) -> list[str]:
    if isinstance(value, str):
        return [part.strip() for part in re.split(r"[,;\n]", value) if part.strip()]
    if isinstance(value, dict):
        name = value.get("company") or value.get("employer") or value.get("organization") or value.get("name")
        return [str(name).strip()] if name else []
    if isinstance(value, (list, tuple)):
        return [part for item in value for part in _profile_terms(item)]
    return []


def _experience_years(profile: dict[str, Any], text: str, experience: list[str]) -> float:
    try:
        years = float(profile.get("years_experience") or profile.get("experience_years") or 0)
        if 0 < years < 80:
            return years
    except (ValueError, TypeError):
        pass
    claimed = re.search(r"(?i)\b(\d{1,2}(?:\.\d+)?)\s*\+?\s*years?\s+(?:of\s+)?(?:[a-z-]+\s+){0,3}experience\b", text)
    if claimed and 0 < float(claimed.group(1)) < 80:
        return float(claimed.group(1))
    current_year = utcnow().year
    ranges = re.finditer(r"(?i)\b((?:19|20)\d{2})\s*(?:[-–—]|to)\s*(?:[a-z]+\s+)?((?:19|20)\d{2}|present|current|now)\b", " ".join(experience))
    intervals = [(int(start), int(end) if end.isdigit() else current_year) for start, end in (match.groups() for match in ranges)]
    return float(len({year for start, end in intervals if 0 <= end - start <= 60 for year in range(start, min(end, current_year))}))


def _cv_employers(experience: Iterable[str]) -> list[str]:
    employers = []
    known = {name.casefold(): name for names in KNOWN_EMPLOYERS_BY_TIER.values() for name in names}
    for line in experience:
        if line.startswith(("-", "•", "*")):
            continue
        at = re.search(r"(?i)\s+(?:at|@)\s+(.+)", line)
        labelled = re.match(r"(?i)^(?:company|employer|organization)\s*:\s*(.+)", line)
        parts = re.split(r"\s+(?:[|–—]|-)\s+", line)
        if at or labelled:
            candidate = re.split(r"\s*[|–—]|\s+[-(]\s*(?=(?:[a-z]{3}\s+)?(?:19|20)\d{2})", (at or labelled).group(1), maxsplit=1, flags=re.IGNORECASE)[0]
        elif len(parts) >= 2 and re.search(r"(?i)\b(engineer|developer|analyst|designer|manager|lead|intern|consultant|specialist)\b", parts[0]):
            candidate = parts[1]
        else:
            employers.extend(known[part.casefold()] for part in parts if part.casefold() in known)
            continue
        candidate = candidate.strip(" ,;|")
        if candidate and len(candidate) <= 120 and not re.search(r"\b(?:19|20)\d{2}\b", candidate):
            employers.append(candidate)
    return employers


_PROGRAM_MARKERS = (
    ("depi", "digital egypt pioneers"),
    ("iti", "information technology institute"),
    ("nti", "national telecommunication institute"),
)


def _program_in_cv(program: LearningOpportunity, cv_text: str) -> bool:
    program_text = f"{program.provider} {program.title}".casefold()
    return any(
        any(re.search(_alias_pattern(marker), program_text) for marker in aliases)
        and any(re.search(_alias_pattern(marker), cv_text) for marker in aliases)
        for aliases in _PROGRAM_MARKERS
    )


class DevelopmentService:
    def __init__(self) -> None:
        init_database()

    def diagnose(self, payload: dict[str, Any], user_id: str = LOCAL_USER_ID) -> dict[str, Any]:
        title = " ".join(str(payload.get("target_role") or "").split())
        if not title:
            raise ValueError("A target role is required.")
        level = str(payload.get("level") or "entry").strip().lower()
        location = str(payload.get("location") or "Egypt").strip()
        supplied_requirements = payload.get("market_requirements") or []
        jobs = payload.get("jobs") or []
        sync_cv_skill_evidence(user_id)
        with SessionLocal.begin() as session:
            self._ensure_user(session, user_id)
            if not jobs:
                role_terms = {token for token in re.findall(r"[a-z0-9+#.]{3,}", title.casefold()) if token not in {"junior", "entry", "intern"}}
                opportunity_rows = session.scalars(select(Opportunity).where(Opportunity.user_id == user_id).order_by(Opportunity.updated_at.desc()).limit(80)).all()
                relevant_rows = [row for row in opportunity_rows if not role_terms or role_terms & set(re.findall(r"[a-z0-9+#.]{3,}", f"{row.title} {(row.payload or {}).get('description', '')}".casefold()))]
                jobs = [row.payload or {"title": row.title, "company": row.company, "location": row.location, "keywords": (row.evidence or {}).get("keywords", [])} for row in relevant_rows[:30]]
            for old in session.scalars(select(TargetRole).where(TargetRole.user_id == user_id, TargetRole.active.is_(True))).all():
                old.active = False
            role = TargetRole(user_id=user_id, title=title, domain=str(payload.get("domain") or ""), level=level, location=location, country="EG", active=True)
            session.add(role)
            session.flush()

            requirements = self._normalise_requirements(title, supplied_requirements, jobs)
            for item in requirements:
                session.add(MarketRequirement(target_role_id=role.id, **item))

            facts = session.scalars(select(CareerFact).where(CareerFact.user_id == user_id, CareerFact.confirmed.is_(True))).all()
            stored_evidence = session.scalars(select(SkillEvidence).where(SkillEvidence.user_id == user_id)).all()
            evidence_map = self._evidence_map(facts, stored_evidence, requirements)
            snapshot = self._build_snapshot(session, role, requirements, evidence_map, user_id, source="diagnose")
            self._audit(session, user_id, "development.diagnosed", "target_role", role.id, {"title": title, "sample_size": max((r["sample_size"] for r in requirements), default=0)})
            session.flush()
            return self._snapshot_view(session, snapshot, role, requirements, evidence_map)

    def latest_readiness(self, user_id: str = LOCAL_USER_ID) -> dict[str, Any]:
        with SessionLocal() as session:
            role = session.scalar(select(TargetRole).where(TargetRole.user_id == user_id, TargetRole.active.is_(True)).order_by(TargetRole.updated_at.desc()))
            if role is None:
                return {"configured": False, "message": "Choose a target role to calculate readiness.", "company_tiers": self._tier_recommendations(session, user_id)}
            snapshot = session.scalar(select(ReadinessSnapshot).where(ReadinessSnapshot.target_role_id == role.id).order_by(ReadinessSnapshot.version.desc()))
            requirements = session.scalars(select(MarketRequirement).where(MarketRequirement.target_role_id == role.id).order_by(MarketRequirement.importance.desc())).all()
            evidence = session.scalars(select(SkillEvidence).where(SkillEvidence.user_id == user_id)).all()
            if snapshot is None:
                return {"configured": False, "message": "Run a diagnosis to calculate readiness.", "company_tiers": self._tier_recommendations(session, user_id, role)}
            facts = session.scalars(select(CareerFact).where(CareerFact.user_id == user_id, CareerFact.confirmed.is_(True))).all()
            return self._snapshot_view(session, snapshot, role, requirements, self._evidence_map(facts, evidence, requirements))

    def company_tiers(self, user_id: str = LOCAL_USER_ID, *, target_role: str = "", market: str = "Cairo, Egypt", locale: str = "en") -> dict[str, Any]:
        with SessionLocal() as session:
            return self._tiers_for_active_role(session, user_id, target_role=target_role.strip(), market=market, locale=locale)

    def _tiers_for_active_role(self, session, user_id: str, **overrides: str) -> dict[str, Any]:
        role = session.scalar(select(TargetRole).where(TargetRole.user_id == user_id, TargetRole.active.is_(True)).order_by(TargetRole.updated_at.desc()))
        target = overrides.get("target_role")
        snapshot = None
        if role and (not target or target.casefold() == role.title.casefold()):
            snapshot = session.scalar(select(ReadinessSnapshot).where(ReadinessSnapshot.target_role_id == role.id).order_by(ReadinessSnapshot.version.desc()))
        return self._tier_recommendations(session, user_id, role, snapshot, **overrides)

    def _tier_recommendations(self, session, user_id: str, role: TargetRole | None = None, snapshot: ReadinessSnapshot | None = None, *, target_role: str = "", market: str = "", locale: str = "") -> dict[str, Any]:
        user = session.get(UserProfile, user_id)
        profile = (user.profile or {}) if user else {}
        _, cv_text = _active_cv(user_id)
        sections = _cv_sections(cv_text)
        career_text = _skill_text(sections["summary"] + sections["skills"] + sections["experience"] + sections["projects"])
        db_skills = session.scalars(select(SkillEvidence.skill_key).where(SkillEvidence.user_id == user_id, SkillEvidence.confirmed.is_(True))).all()
        profile_skills = _profile_terms(profile.get("primary_skills")) + _profile_terms(profile.get("skills"))
        skills = dict.fromkeys([_skill_key(skill) for skill in profile_skills] + list(db_skills) + [key for key in SKILL_ALIASES if _matches_skill(career_text, key)])
        employers = _cv_employers(sections["experience"])
        for field in ("past_employers", "employers", "employment_history", "work_experience"):
            employers.extend(_profile_terms(profile.get(field)))
        student_value = profile.get("is_student")
        is_student = str(student_value).casefold() in {"true", "1", "yes", "student"} if student_value is not None else bool(re.search(r"(?i)\b(?:student|undergraduate)\b|\bطالب(?:ة)?\b", _skill_text(sections["summary"] + sections["other"])))
        return recommend_company_tiers(
            target_role=target_role or (role.title if role else str(profile.get("headline") or "")),
            market=market or (role.location if role else str(profile.get("location") or "Cairo, Egypt")),
            readiness_score=snapshot.role_readiness if snapshot else 0,
            evidence_strength=snapshot.evidence_strength if snapshot else 0,
            years_experience=_experience_years(profile, cv_text, sections["experience"]),
            is_student=is_student, skills=(key.replace("_", " ") for key in skills if key),
            past_employers=list({name.casefold(): name for name in employers}.values()),
            missing_skills=[gap["label"] for gap in (snapshot.missing_requirements or [])] if snapshot else [],
            locale=locale or (user.locale if user else "en"),
        )

    def create_plan(self, user_id: str = LOCAL_USER_ID) -> dict[str, Any]:
        with SessionLocal.begin() as session:
            role = session.scalar(select(TargetRole).where(TargetRole.user_id == user_id, TargetRole.active.is_(True)).order_by(TargetRole.updated_at.desc()))
            if role is None:
                raise ValueError("Run readiness diagnosis before creating a qualification plan.")
            snapshot = session.scalar(select(ReadinessSnapshot).where(ReadinessSnapshot.target_role_id == role.id).order_by(ReadinessSnapshot.version.desc()))
            if snapshot is None:
                raise ValueError("No readiness snapshot exists for this role.")
            for old in session.scalars(select(DevelopmentPlan).where(DevelopmentPlan.user_id == user_id, DevelopmentPlan.status == "active")).all():
                old.status = "superseded"
            version = int(session.scalar(select(func.max(DevelopmentPlan.version)).where(DevelopmentPlan.user_id == user_id)) or 0) + 1
            plan = DevelopmentPlan(
                user_id=user_id,
                target_role_id=role.id,
                version=version,
                summary=f"A focused qualification path for {role.title}, based on verified evidence and current sampled requirements.",
                rationale={"weights": {"market_frequency": 35, "role_importance": 25, "evidence_weakness": 20, "deadline": 10, "preferences": 10}, "readiness_snapshot_id": snapshot.id},
            )
            session.add(plan)
            session.flush()
            requirements = session.scalars(select(MarketRequirement).where(MarketRequirement.target_role_id == role.id)).all()
            evidence_rows = session.scalars(select(SkillEvidence).where(SkillEvidence.user_id == user_id)).all()
            evidence = {item.skill_key: item for item in evidence_rows}
            missing = sorted(requirements, key=lambda req: self._task_priority(req, evidence.get(req.skill_key)), reverse=True)
            created: list[DevelopmentTask] = []
            for req in missing:
                level_value = EVIDENCE_LEVELS.get(evidence.get(req.skill_key).level if evidence.get(req.skill_key) else "none", 0)
                if level_value >= .8 and evidence[req.skill_key].confirmed:
                    continue
                task_type = "project" if level_value >= .2 else "learn"
                priority = self._task_priority(req, evidence.get(req.skill_key))
                impact = self._readiness_impact(req, requirements, level_value)
                task = DevelopmentTask(
                    user_id=user_id,
                    plan_id=plan.id,
                    skill_key=req.skill_key,
                    task_type=task_type,
                    title=(f"Build proof for {req.label}" if task_type == "project" else f"Learn the working foundations of {req.label}"),
                    detail=f"{req.label} appears in {round(req.frequency * 100)}% of the sampled requirements for {role.title}. Completing material alone will not mark it as verified.",
                    priority=priority,
                    dependencies=[],
                    deliverable=(f"A small, reviewable project that uses {req.label} and includes a README explaining your decisions." if task_type == "project" else f"Complete a focused foundation resource and write a one-page worked example using {req.label}."),
                    assessment_method="Concept questions, an applied scenario, and a short defence of your deliverable.",
                    readiness_impact=impact,
                    market_evidence={"sample_size": req.sample_size, "frequency": req.frequency, "importance": req.importance, "hard_requirement": req.hard_requirement, "examples": req.evidence[:3]},
                    unlocks=["A stronger project task", "Recalculated saved opportunities"] if task_type == "learn" else ["Skill assessment", "CV change proposal after passing"],
                )
                session.add(task)
                created.append(task)
            self._create_milestones(session, plan, role, bool(created))
            self._seed_program_watchlist(session, user_id)
            self._audit(session, user_id, "development.plan_created", "development_plan", plan.id, {"version": version, "task_count": len(created)})
            session.flush()
            return self._plan_view(session, plan)

    def list_tasks(self, user_id: str = LOCAL_USER_ID) -> dict[str, Any]:
        return self.latest_plan(user_id)

    def latest_plan(self, user_id: str = LOCAL_USER_ID) -> dict[str, Any]:
        with SessionLocal() as session:
            plan = session.scalar(select(DevelopmentPlan).where(DevelopmentPlan.user_id == user_id, DevelopmentPlan.status == "active").order_by(DevelopmentPlan.updated_at.desc()))
            if plan is None:
                return {"configured": False, "items": [], "milestones": [], "company_tiers": self._tiers_for_active_role(session, user_id)}
            return self._plan_view(session, plan)

    def update_task(self, task_id: str, command: str, payload: dict[str, Any], user_id: str = LOCAL_USER_ID) -> dict[str, Any]:
        if command not in {"start", "complete", "snooze", "skip", "resume"}:
            raise ValueError("Command must be start, complete, snooze, skip, or resume.")
        with SessionLocal.begin() as session:
            task = session.get(DevelopmentTask, task_id)
            if task is None or task.user_id != user_id:
                raise KeyError("Development task was not found.")
            task.status = {"start": "in_progress", "complete": "awaiting_assessment", "snooze": "snoozed", "skip": "skipped", "resume": "pending"}[command]
            if command == "complete":
                task.completed_at = utcnow()
                completion = {
                    "deliverable_note": str(payload.get("deliverable_note") or "").strip(),
                    "deliverable_url": str(payload.get("deliverable_url") or "").strip(),
                }
                task.market_evidence = {**(task.market_evidence or {}), "completion": completion}
                evidence = session.scalar(select(SkillEvidence).where(SkillEvidence.user_id == user_id, SkillEvidence.skill_key == task.skill_key))
                if evidence is None:
                    evidence = SkillEvidence(user_id=user_id, skill_key=task.skill_key, label=task.skill_key.replace("_", " ").title())
                    session.add(evidence)
                if not evidence.confirmed and EVIDENCE_LEVELS.get(evidence.level, 0) <= EVIDENCE_LEVELS["exposed"]:
                    evidence.level = "exposed"
                    evidence.source_type = task.task_type
                    evidence.source_id = task.id
                    evidence.description = completion["deliverable_note"] or task.deliverable
                    evidence.confirmed = False
                    evidence.metadata_json = {"deliverable_url": completion["deliverable_url"], "completion_is_not_verification": True}
            task.updated_at = utcnow()
            self._audit(session, user_id, f"development.task_{command}", "development_task", task.id, payload)
            session.flush()
            return self._task_view(task)

    def start_assessment(self, task_id: str, assessment_type: str, user_id: str = LOCAL_USER_ID, *, locale: str = "", use_model: bool = False) -> dict[str, Any]:
        with SessionLocal.begin() as session:
            task = session.get(DevelopmentTask, task_id)
            if task is None or task.user_id != user_id:
                raise KeyError("Development task was not found.")
            if task.status not in {"awaiting_assessment", "in_progress"}:
                raise ValueError("Complete the task deliverable before starting its assessment.")
            existing = session.scalar(select(SkillAssessment).where(SkillAssessment.task_id == task.id, SkillAssessment.status == "active"))
            if existing:
                return self._assessment_view(session, existing)
            kind = assessment_type if assessment_type in {"concept", "scenario", "project_defense", "mixed"} else "mixed"
            plan = session.get(DevelopmentPlan, task.plan_id)
            requirement = session.scalar(select(MarketRequirement).where(MarketRequirement.target_role_id == plan.target_role_id, MarketRequirement.skill_key == task.skill_key))
            label = requirement.label if requirement else task.skill_key.replace("_", " ")
            profile = session.get(UserProfile, user_id)
            language = locale or (profile.locale if profile else "en")
            fallback = {style: self._assessment_question(task.skill_key, label, language, style) for style in ("concept", "scenario", "project_defense")}
            questions = generate_skill_assessment_questions(label, language, fallback) if use_model else fallback
            order = [style for style in fallback if style != kind]
            if kind in fallback:
                order.insert(0, kind)
            assessment = SkillAssessment(
                user_id=user_id,
                task_id=task.id,
                skill_key=task.skill_key,
                assessment_type=kind,
                rubric={"relevance": 20, "correctness": 25, "reasoning": 25, "evidence": 20, "clarity": 10, "pass_score": 70},
                provenance={"generator": "model" if questions != fallback else "deterministic-v2", "task_id": task.id, "skill_key": task.skill_key, "label": label, "locale": language, "question_order": order, "questions": questions},
            )
            session.add(assessment)
            session.flush()
            session.add(AssessmentTurn(assessment_id=assessment.id, sequence=1, question_type=order[0], question=questions[order[0]]))
            session.flush()
            return self._assessment_view(session, assessment)

    def answer_assessment(self, assessment_id: str, answer: str, evidence: dict[str, Any], user_id: str = LOCAL_USER_ID) -> dict[str, Any]:
        clean = " ".join(answer.split())
        if len(clean) < 12:
            raise ValueError("Give enough detail for the assessment to evaluate your reasoning.")
        with SessionLocal.begin() as session:
            assessment = session.get(SkillAssessment, assessment_id)
            if assessment is None or assessment.user_id != user_id:
                raise KeyError("Skill assessment was not found.")
            if assessment.status != "active":
                raise ValueError("This assessment is already complete.")
            turn = session.scalar(select(AssessmentTurn).where(AssessmentTurn.assessment_id == assessment.id, AssessmentTurn.answer == "").order_by(AssessmentTurn.sequence.asc()))
            if turn is None:
                sequence = int(session.scalar(select(func.max(AssessmentTurn.sequence)).where(AssessmentTurn.assessment_id == assessment.id)) or 0) + 1
                question_type, question = self._question_for_turn(assessment, sequence)
                turn = AssessmentTurn(assessment_id=assessment.id, sequence=sequence, question_type=question_type, question=question)
                session.add(turn)
                session.flush()
            evaluation = self._evaluate_answer(assessment.skill_key, turn.question, clean, evidence)
            turn.answer = clean
            turn.evaluation = evaluation
            turn.evidence = evidence or {}
            next_question = None
            if turn.sequence < 3:
                next_sequence = turn.sequence + 1
                question_type, next_question = self._question_for_turn(assessment, next_sequence)
                session.add(AssessmentTurn(assessment_id=assessment.id, sequence=next_sequence, question_type=question_type, question=next_question))
            session.flush()
            return {"turn": self._turn_view(turn), "next_question": next_question, "assessment_id": assessment.id}

    def finish_assessment(self, assessment_id: str, user_id: str = LOCAL_USER_ID) -> dict[str, Any]:
        with SessionLocal.begin() as session:
            assessment = session.get(SkillAssessment, assessment_id)
            if assessment is None or assessment.user_id != user_id:
                raise KeyError("Skill assessment was not found.")
            turns = session.scalars(select(AssessmentTurn).where(AssessmentTurn.assessment_id == assessment.id, AssessmentTurn.answer != "").order_by(AssessmentTurn.sequence.asc())).all()
            if not turns:
                raise ValueError("Answer at least one assessment question before finishing.")
            metrics = ("relevance", "correctness", "reasoning", "evidence", "clarity")
            scores = {metric: round(sum(float((turn.evaluation or {}).get("scores", {}).get(metric, 0)) for turn in turns) / len(turns), 1) for metric in metrics}
            weights = {metric: (assessment.rubric or {}).get(metric, 1) for metric in metrics}
            total = round(sum(scores[metric] * weights[metric] for metric in metrics) / (sum(weights.values()) or 1), 1)
            outcome = "pass" if total >= 70 and scores["evidence"] >= 60 else "partial" if total >= 45 else "not_yet"
            assessment.status = "complete"
            assessment.outcome = outcome
            assessment.scores = {**scores, "overall": total}
            assessment.confidence = min(.95, .55 + .12 * len(turns))
            assessment.completed_at = utcnow()
            task = session.get(DevelopmentTask, assessment.task_id)
            proposal = None
            remediation = None
            if outcome == "pass":
                task.status = "completed"
                evidence = session.scalar(select(SkillEvidence).where(SkillEvidence.user_id == user_id, SkillEvidence.skill_key == assessment.skill_key))
                if evidence is None:
                    evidence = SkillEvidence(user_id=user_id, skill_key=assessment.skill_key, label=assessment.skill_key.replace("_", " ").title())
                    session.add(evidence)
                verified_level = "interview_verified" if task.task_type == "project" else "knowledge_verified"
                if not evidence.confirmed or EVIDENCE_LEVELS[verified_level] >= EVIDENCE_LEVELS.get(evidence.level, 0):
                    evidence.level = verified_level
                    evidence.source_type = "assessment"
                    evidence.source_id = assessment.id
                    evidence.confirmed = True
                    evidence.metadata_json = {**(evidence.metadata_json or {}), "source": "skill_assessment", "scores": assessment.scores, "assessment_type": assessment.assessment_type}
                if task.task_type == "project":
                    plan = session.get(DevelopmentPlan, task.plan_id)
                    role = session.get(TargetRole, plan.target_role_id)
                    label = (assessment.provenance or {}).get("label", evidence.label)
                    completion = (task.market_evidence or {}).get("completion") or {}
                    strongest = max(turns, key=lambda turn: (turn.evaluation or {}).get("scores", {}).get("evidence", 0))
                    note = " ".join(str(completion.get("deliverable_note") or "").split())
                    scope = re.sub(r"^(?:I|We)\s+", "", note, flags=re.IGNORECASE).rstrip(".")[:300]
                    project_copy = f"{scope[:1].upper()}{scope[1:]} ({label}; {role.title} portfolio project)." if scope else f"Presented a {label} project for {role.title} practice and explained the implementation and how it was checked in a project assessment."
                    artifact = completion.get("deliverable_url") or next(((turn.evidence or {}).get(key) for turn in turns for key in ("deliverable_url", "url", "repository") if (turn.evidence or {}).get(key)), "")
                    proposal = CVChangeProposal(
                        user_id=user_id,
                        assessment_id=assessment.id,
                        skill_key=assessment.skill_key,
                        section="projects",
                        old_text="",
                        proposed_text=project_copy,
                        evidence={"assessment_id": assessment.id, "task_id": task.id, "target_role": role.title, "scores": assessment.scores, "level": verified_level, "deliverable_url": artifact, "deliverable_note": note, "answer_excerpt": strongest.answer[:350]},
                    )
                    session.add(proposal)
            else:
                task.status = "needs_revision"
                remediation = DevelopmentTask(
                    user_id=user_id,
                    plan_id=task.plan_id,
                    skill_key=task.skill_key,
                    task_type="remediation",
                    title=f"Strengthen {task.skill_key.replace('_', ' ').title()} before reassessment",
                    detail="The assessment found a specific proof or reasoning gap. Your previous readiness score is unchanged.",
                    priority=min(100, task.priority + 5),
                    dependencies=[task.id],
                    deliverable="Revise the weakest answer and add one concrete, inspectable example.",
                    assessment_method="Short reassessment focused on the weakest rubric dimensions.",
                    readiness_impact=0,
                    market_evidence={"assessment_id": assessment.id, "weak_scores": {key: value for key, value in scores.items() if value < 70}},
                    unlocks=["Reassessment"],
                )
                session.add(remediation)
            self._audit(session, user_id, "development.assessment_finished", "skill_assessment", assessment.id, {"outcome": outcome, "scores": assessment.scores})
            session.flush()
            return {"assessment": self._assessment_view(session, assessment), "verdict": outcome, "passed": outcome == "pass", "cv_proposal": self._proposal_view(proposal) if proposal else None, "remediation_task": self._task_view(remediation) if remediation else None, "readiness_changed": False, "note": "Passing creates verified evidence; project passes can produce a CV proposal. Readiness changes only after recalculation."}

    def decide_cv_proposal(self, proposal_id: str, decision: str, user_id: str = LOCAL_USER_ID) -> dict[str, Any]:
        if decision not in {"approved", "rejected"}:
            raise ValueError("Decision must be approved or rejected.")
        with SessionLocal.begin() as session:
            proposal = session.get(CVChangeProposal, proposal_id)
            if proposal is None or proposal.user_id != user_id:
                raise KeyError("CV change proposal was not found.")
            if proposal.status != "pending":
                return self._proposal_view(proposal)
            proposal.status = decision
            proposal.decided_at = utcnow()
            if decision == "approved":
                fact_key = f"verified_skill_{proposal.skill_key}"
                fact = session.scalar(select(CareerFact).where(CareerFact.user_id == user_id, CareerFact.fact_key == fact_key))
                if fact is None:
                    fact = CareerFact(user_id=user_id, fact_key=fact_key, value=proposal.proposed_text)
                    session.add(fact)
                fact.value = proposal.proposed_text
                fact.category = proposal.section
                fact.source = "approved_skill_assessment"
                fact.evidence = proposal.evidence
                fact.confirmed = True
                fact.cv_safe = True
            self._audit(session, user_id, f"development.cv_proposal_{decision}", "cv_change_proposal", proposal.id, {"skill_key": proposal.skill_key})
            session.flush()
            return self._proposal_view(proposal)

    def recalculate(self, user_id: str = LOCAL_USER_ID) -> dict[str, Any]:
        sync_cv_skill_evidence(user_id)
        with SessionLocal.begin() as session:
            role = session.scalar(select(TargetRole).where(TargetRole.user_id == user_id, TargetRole.active.is_(True)).order_by(TargetRole.updated_at.desc()))
            if role is None:
                raise ValueError("Choose a target role first.")
            requirements = session.scalars(select(MarketRequirement).where(MarketRequirement.target_role_id == role.id)).all()
            facts = session.scalars(select(CareerFact).where(CareerFact.user_id == user_id, CareerFact.confirmed.is_(True))).all()
            evidence = session.scalars(select(SkillEvidence).where(SkillEvidence.user_id == user_id)).all()
            evidence_map = self._evidence_map(facts, evidence, requirements)
            snapshot = self._build_snapshot(session, role, requirements, evidence_map, user_id, source="recalculate")
            for opportunity in session.scalars(select(Opportunity).where(Opportunity.user_id == user_id)).all():
                ranking = self._rank_opportunity(opportunity, requirements, evidence_map)
                opportunity.payload = {**(opportunity.payload or {}), **ranking}
                opportunity.updated_at = utcnow()
            session.flush()
            return self._snapshot_view(session, snapshot, role, requirements, evidence_map)

    def opportunity_readiness(self, opportunity_id: str, user_id: str = LOCAL_USER_ID) -> dict[str, Any]:
        with SessionLocal() as session:
            opportunity = session.get(Opportunity, opportunity_id)
            if opportunity is None or opportunity.user_id != user_id:
                raise KeyError("Opportunity was not found.")
            role = session.scalar(select(TargetRole).where(TargetRole.user_id == user_id, TargetRole.active.is_(True)))
            requirements = session.scalars(select(MarketRequirement).where(MarketRequirement.target_role_id == role.id)).all() if role else []
            payload_text = self._job_requirements_text(opportunity.payload or {})
            relevant = [req for req in requirements if _matches_skill(payload_text, req.skill_key)] or list(requirements)
            evidence = {item.skill_key: item for item in session.scalars(select(SkillEvidence).where(SkillEvidence.user_id == user_id)).all()}
            total_weight = sum(max(.1, req.importance) for req in relevant) or 1
            def verified_value(skill_key: str) -> float:
                item = evidence.get(skill_key)
                return EVIDENCE_LEVELS.get(item.level, 0) if item and item.confirmed else 0
            score = _clamp(100 * sum(max(.1, req.importance) * verified_value(req.skill_key) for req in relevant) / total_weight)
            hard_gaps = [req.label for req in relevant if req.hard_requirement and verified_value(req.skill_key) < .5]
            covered_requirements = [req.label for req in relevant if verified_value(req.skill_key) >= .5]
            track = "unlock_later" if hard_gaps or score < 65 else "apply_while_improving" if score < 80 else "apply_now"
            return {"opportunity_id": opportunity.id, "readiness": score, "track": track, "hard_gaps": hard_gaps, "covered_requirements": covered_requirements, "recommend_apply": track != "unlock_later", "label": "Readiness based on verifiable requirements — not acceptance probability.", "requirements": [req.label for req in relevant]}

    def learning_opportunities(self, include_watchlist: bool = True, user_id: str = LOCAL_USER_ID) -> dict[str, Any]:
        _, cv_text = _active_cv(user_id)
        cv_text = " ".join(cv_text.casefold().split())
        with SessionLocal.begin() as session:
            self._ensure_user(session, user_id)
            if include_watchlist:
                self._seed_program_watchlist(session, user_id)
            now = utcnow()
            rows = session.scalars(select(LearningOpportunity).where(LearningOpportunity.user_id == user_id).order_by(LearningOpportunity.relevance.desc(), LearningOpportunity.updated_at.desc())).all()
            items = []
            for row in rows:
                expired = bool(row.deadline and self._aware(row.deadline) < now)
                verified_recently = bool(row.verified_at and self._aware(row.verified_at) >= now - timedelta(days=14))
                recommendable = row.status == "open" and verified_recently and not expired
                items.append({**self._learning_view(row), "expired": expired, "already_in_cv": _program_in_cv(row, cv_text), "recommendable": recommendable, "verification_note": "Verified from the official source within 14 days." if recommendable else "Open the official source to verify the current intake, deadline, and eligibility before treating this as active."})
            return {"items": items, "score_note": "Relevance and eligibility readiness are separate. Neither is an acceptance probability."}

    def sync_learning_opportunities(self, items: Iterable[dict[str, Any]], user_id: str = LOCAL_USER_ID) -> dict[str, Any]:
        """Store externally verified results or live-probe the official watchlist when items is empty."""
        supplied = list(items)
        if not supplied:
            import requests as _requests

            now_iso = _iso(utcnow())
            official_urls = {entry["url"] for entry in OFFICIAL_PROGRAM_WATCHLIST}
            with SessionLocal() as check_session:
                self._ensure_user(check_session, user_id)
                self._seed_program_watchlist(check_session, user_id)
                watchlist_rows = check_session.scalars(
                    select(LearningOpportunity).where(LearningOpportunity.user_id == user_id)
                ).all()
                snapshots = [
                    {
                        "provider": r.provider,
                        "title": r.title,
                        "url": r.url,
                        "source_type": r.source_type,
                        "opportunity_type": r.opportunity_type,
                        "status": r.status,
                        "requirements": r.requirements or [],
                        "skill_tags": r.skill_tags or [],
                        "cost": r.cost,
                        "location": r.location,
                        "deadline": _iso(r.deadline),
                        "relevance": r.relevance,
                        "eligibility_readiness": r.eligibility_readiness,
                        "source_evidence": dict(r.source_evidence or {}),
                    }
                    for r in watchlist_rows
                    if r.url in official_urls
                ]
            for snap in snapshots:
                reachable = False
                try:
                    resp = _requests.get(
                        snap["url"],
                        timeout=5,
                        headers={"User-Agent": "WazzefniVerifier/1.0"},
                        stream=True,
                        allow_redirects=False,
                    )
                    reachable = resp.status_code < 400
                    resp.close()
                except Exception:
                    reachable = False
                prior_status = snap["status"]
                next_status = "closed" if prior_status == "closed" else ("open" if reachable else "needs_verification")
                supplied.append(
                    {
                        **snap,
                        "status": next_status,
                        "verified_at": now_iso if reachable else None,
                        "source_evidence": {**snap["source_evidence"], "live_http_verified": reachable, "checked_at": now_iso},
                    }
                )
        with SessionLocal.begin() as session:
            self._ensure_user(session, user_id)
            output = []
            for item in supplied:
                url = str(item.get("url") or "").strip()
                title = str(item.get("title") or "").strip()
                if not url or not title:
                    continue
                row = session.scalar(select(LearningOpportunity).where(LearningOpportunity.user_id == user_id, LearningOpportunity.url == url))
                if row is None:
                    row = LearningOpportunity(user_id=user_id, provider=str(item.get("provider") or "Unknown provider"), title=title, url=url)
                    session.add(row)
                row.provider = str(item.get("provider") or row.provider)
                row.title = title
                row.source_type = str(item.get("source_type") or "official")
                row.opportunity_type = str(item.get("opportunity_type") or "training")
                row.status = str(item.get("status") or "needs_verification")
                row.requirements = list(item.get("requirements") or [])
                row.skill_tags = [_skill_key(str(value)) for value in item.get("skill_tags") or []]
                row.cost = str(item.get("cost") or "Not stated")
                row.location = str(item.get("location") or "Not stated")
                row.deadline = self._parse_datetime(item.get("deadline"))
                row.relevance = _clamp(float(item.get("relevance") or 0))
                row.eligibility_readiness = _clamp(float(item.get("eligibility_readiness") or 0))
                row.source_evidence = dict(item.get("source_evidence") or {})
                row.verified_at = self._parse_datetime(item.get("verified_at"))
                row.updated_at = utcnow()
                session.flush()
                output.append(self._learning_view(row))
            return {"items": output}

    def get_assessment(self, assessment_id: str, user_id: str = LOCAL_USER_ID) -> dict[str, Any]:
        with SessionLocal() as session:
            assessment = session.get(SkillAssessment, assessment_id)
            if assessment is None or assessment.user_id != user_id:
                raise KeyError("Skill assessment was not found.")
            return self._assessment_view(session, assessment)

    def _normalise_requirements(self, role_title: str, supplied: list[dict[str, Any]], jobs: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if supplied:
            by_skill: dict[str, dict[str, Any]] = {}
            for item in supplied:
                label = str(item.get("label") or item.get("skill") or "").strip()
                if not label:
                    continue
                frequency = float(item.get("frequency") or 0)
                if frequency > 1:
                    frequency /= 100
                key = _skill_key(str(item.get("skill") or label))
                requirement = {"skill_key": key, "label": label, "frequency": max(0, min(1, frequency)), "sample_size": int(item.get("sample_size") or len(jobs) or 1), "importance": max(0, min(1, float(item.get("importance") or .5))), "hard_requirement": bool(item.get("hard_requirement")), "evidence": list(item.get("evidence") or [])[:10], "last_seen_at": utcnow()}
                if previous := by_skill.get(key):
                    for field in ("frequency", "sample_size", "importance", "hard_requirement"):
                        previous[field] = max(previous[field], requirement[field])
                    previous["evidence"] = (previous["evidence"] + requirement["evidence"])[:10]
                else:
                    by_skill[key] = requirement
            if by_skill:
                return list(by_skill.values())
        texts = [self._job_requirements_text(job) for job in jobs]
        if texts:
            result = []
            for key, aliases in SKILL_ALIASES.items():
                hits = [index for index, text in enumerate(texts) if _matches_skill(text, key)]
                if hits:
                    frequency = len(hits) / len(texts)
                    result.append({"skill_key": key, "label": aliases[0].replace("_", " ").title(), "frequency": frequency, "sample_size": len(texts), "importance": min(1, .45 + frequency * .55), "hard_requirement": frequency >= .7, "evidence": [{"job_index": index, "quote": self._quote_for_skill(texts[index], key)} for index in hits[:5]], "last_seen_at": utcnow()})
            if result:
                return sorted(result, key=lambda item: item["frequency"], reverse=True)[:12]
        title = role_title.casefold()
        for markers, requirements in ROLE_BLUEPRINTS:
            if any(re.search(_alias_pattern(marker), title) for marker in markers):
                return [{"skill_key": key, "label": label, "frequency": importance, "sample_size": 0, "importance": importance, "hard_requirement": hard, "evidence": [{"source": "role_blueprint", "note": "Starter requirement only; replace with a current market sample."}], "last_seen_at": utcnow()} for key, label, importance, hard in requirements]
        return [
            {"skill_key": "communication", "label": "Role communication", "frequency": .5, "sample_size": 0, "importance": .5, "hard_requirement": False, "evidence": [{"source": "role_blueprint", "note": "No current market sample was supplied."}], "last_seen_at": utcnow()},
            {"skill_key": "portfolio_evidence", "label": "Relevant work evidence", "frequency": .8, "sample_size": 0, "importance": .8, "hard_requirement": True, "evidence": [{"source": "role_blueprint", "note": "Generic starter requirement."}], "last_seen_at": utcnow()},
        ]

    @staticmethod
    def _job_requirements_text(job: dict[str, Any]) -> str:
        return " ".join(str(job.get(key) or "") for key in ("title", "description", "requirements", "keywords", "matched_keywords", "skills"))

    def _evidence_map(self, facts: Iterable[CareerFact], stored: Iterable[SkillEvidence], requirements: Iterable[Any]) -> dict[str, dict[str, Any]]:
        fact_rows = list(facts)
        result = {item.skill_key: self._evidence_view(item) for item in stored}
        applied_categories = {"project", "projects", "experience", "work"}
        for requirement in requirements:
            key = requirement.skill_key if hasattr(requirement, "skill_key") else requirement["skill_key"]
            label = requirement.label if hasattr(requirement, "label") else requirement["label"]
            matching = [fact for fact in fact_rows if (fact.category.casefold() in applied_categories | {"skill"} or fact.fact_key == "primary_skills") and _matches_skill(_fact_skill_text(fact), key)]
            has_applied = any(fact.category.casefold() in applied_categories for fact in matching)
            current = result.get(key, {})
            if matching and (not current.get("confirmed") or EVIDENCE_LEVELS.get(current.get("level", "none"), 0) < (.8 if has_applied else .5)):
                result[key] = {"skill_key": key, "label": label, "level": "applied" if has_applied else "knowledge_verified", "confirmed": True, "source_type": "career_fact", "source_ids": [fact.id for fact in matching], "cv_represented": current.get("cv_represented", False) or any(fact.cv_safe for fact in matching)}
        return result

    def _build_snapshot(self, session, role: TargetRole, requirements: Iterable[Any], evidence_map: dict[str, dict[str, Any]], user_id: str, source: str) -> ReadinessSnapshot:
        reqs = list(requirements)
        weights = [max(.1, float(req.importance if hasattr(req, "importance") else req["importance"])) for req in reqs]
        total_weight = sum(weights) or 1
        covered, missing, hard_gaps = [], [], []
        role_points = evidence_points = represented_points = represented_total = 0.0
        for req, weight in zip(reqs, weights):
            key = req.skill_key if hasattr(req, "skill_key") else req["skill_key"]
            label = req.label if hasattr(req, "label") else req["label"]
            hard = bool(req.hard_requirement if hasattr(req, "hard_requirement") else req["hard_requirement"])
            evidence = evidence_map.get(key, {})
            level = evidence.get("level", "none")
            # Exposure is useful context but cannot raise readiness until the
            # evidence has passed a verification step.
            value = EVIDENCE_LEVELS.get(level, 0) if evidence.get("confirmed") else 0
            role_points += weight * value
            evidence_points += weight * (1 if value >= .8 else .6 if value >= .5 else .25 if value > 0 else 0)
            if value > 0:
                represented_total += weight
                if evidence.get("cv_represented"):
                    represented_points += weight
            record = {"skill_key": key, "label": label, "level": level, "weight": round(weight, 2), "evidence": evidence}
            (covered if value >= .5 else missing).append(record)
            if hard and value < .5:
                hard_gaps.append(record)
        version = int(session.scalar(select(func.max(ReadinessSnapshot.version)).where(ReadinessSnapshot.target_role_id == role.id)) or 0) + 1
        role_readiness = _clamp(100 * role_points / total_weight)
        snapshot = ReadinessSnapshot(
            user_id=user_id,
            target_role_id=role.id,
            version=version,
            role_readiness=role_readiness,
            evidence_strength=_clamp(100 * evidence_points / total_weight),
            cv_representation=_clamp(100 * represented_points / represented_total) if represented_total else 0,
            covered_requirements=covered,
            missing_requirements=missing,
            hard_gaps=hard_gaps,
            explanation=f"Current readiness for {role.title} is {role_readiness:.0f}% based only on requirements and evidence that could be checked. This is not an acceptance probability.",
            provenance={"calculator": "readiness-v1", "source": source, "weights": "importance weighted", "requirement_count": len(reqs), "calculated_at": _iso(utcnow())},
        )
        session.add(snapshot)
        return snapshot

    @staticmethod
    def _task_priority(req: MarketRequirement, evidence: SkillEvidence | None) -> float:
        frequency = max(0, min(1, req.frequency))
        importance = max(0, min(1, req.importance))
        weakness = 1 - EVIDENCE_LEVELS.get(evidence.level if evidence else "none", 0)
        deadline = 0
        preference = .5
        return _clamp(frequency * 35 + importance * 25 + weakness * 20 + deadline * 10 + preference * 10)

    @staticmethod
    def _readiness_impact(req: MarketRequirement, requirements: Iterable[MarketRequirement], current: float) -> float:
        total = sum(max(.1, item.importance) for item in requirements) or 1
        return round(100 * max(.1, req.importance) * (min(.8, current + .5) - current) / total, 1)

    @staticmethod
    def _assessment_question(skill_key: str, label: str, locale: str, kind: str = "concept") -> str:
        return skill_assessment_question(skill_key, label, locale, kind)

    def _question_for_turn(self, assessment: SkillAssessment, sequence: int) -> tuple[str, str]:
        provenance = assessment.provenance or {}
        order = provenance.get("question_order") or ["concept", "scenario", "project_defense"]
        kind = order[min(sequence, len(order)) - 1]
        label = provenance.get("label") or assessment.skill_key.replace("_", " ")
        locale = provenance.get("locale") or "en"
        question = (provenance.get("questions") or {}).get(kind) or self._assessment_question(assessment.skill_key, label, locale, kind)
        return kind, question

    @staticmethod
    def _evaluate_answer(skill: str, question: str, answer: str, evidence: dict[str, Any]) -> dict[str, Any]:
        words = answer.split()
        text = answer.casefold()
        mentions_skill = _matches_skill(answer, skill)
        concrete_terms = set(re.findall(r"\b\w{4,}\b", question.casefold())) & set(re.findall(r"\b\w{4,}\b", text))
        concrete_terms -= {"what", "your", "with", "from", "when", "this", "that", "using", "would", "example", "result", "project"}
        specificity = min(16, 4 * len(concrete_terms))
        reasoning_markers = sum(token in text for token in ("because", "therefore", "trade-off", "instead", "so that", "لأن", "لذلك", "مقارنة", "بدلاً"))
        applied_markers = sum(token in text for token in ("built", "implemented", "tested", "measured", "result", "project", "بنيت", "نفذت", "اختبرت", "النتيجة", "مشروع"))
        evidence_link = bool(evidence.get("url") or evidence.get("deliverable_url") or evidence.get("repository"))
        scores = {
            "relevance": min(100, 32 + (32 if mentions_skill else 0) + min(20, len(words) // 3) + specificity),
            "correctness": min(100, 42 + min(22, len(words) // 3) + (12 if reasoning_markers else 0) + specificity),
            "reasoning": min(100, 28 + reasoning_markers * 15 + min(20, len(words) // 5)),
            "evidence": min(100, 20 + applied_markers * 12 + (25 if evidence_link else 0)),
            "clarity": 85 if 35 <= len(words) <= 220 else 65 if 20 <= len(words) <= 300 else 45,
        }
        weak = [key for key, value in scores.items() if value < 60]
        return {"scores": scores, "strengths": ["The answer is tied to the assessed skill."] if mentions_skill else ["The answer contains assessable detail."], "improvements": [f"Add stronger {item.replace('_', ' ')}." for item in weak[:2]], "source_note": "Deterministic assessment of the supplied answer and explicit deliverable evidence only."}

    def _create_milestones(self, session, plan: DevelopmentPlan, role: TargetRole, has_tasks: bool) -> None:
        specs = (
            ("foundation", "Build the foundations", "Complete the first prerequisite and explain the core concepts."),
            ("project", "Create a small proof project", "Produce something inspectable instead of relying on course completion."),
            ("entry_training", "Enter a suitable training step", "Use relevance and eligibility readiness separately."),
            ("internship", "Unlock a stronger internship", "Apply selectively while continuing to improve."),
            ("advanced_program", "Prepare for an advanced program", "Close hard prerequisites before a selective program such as ITI."),
            ("junior_role", f"Compete for {role.title}", "Apply when evidence covers the role's hard requirements."),
        )
        for index, (kind, title, detail) in enumerate(specs, start=1):
            session.add(CareerMilestone(user_id=plan.user_id, plan_id=plan.id, sequence=index, kind=kind, title=title, description=detail, status="active" if index == 1 and has_tasks else "locked", unlock_rule={"previous_milestone_required": index > 1}))

    @staticmethod
    def _rank_opportunity(opportunity: Opportunity, requirements: Iterable[MarketRequirement], evidence_map: dict[str, dict[str, Any]]) -> dict[str, Any]:
        reqs = list(requirements)
        text = DevelopmentService._job_requirements_text(opportunity.payload or {})
        relevant = [req for req in reqs if _matches_skill(text, req.skill_key)] or reqs
        total = sum(max(.1, req.importance) for req in relevant) or 1
        def verified(skill_key: str) -> float:
            item = evidence_map.get(skill_key, {})
            return EVIDENCE_LEVELS.get(str(item.get("level") or "none"), 0) if item.get("confirmed") else 0
        score = _clamp(100 * sum(max(.1, req.importance) * verified(req.skill_key) for req in relevant) / total)
        hard_gaps = [req.label for req in relevant if req.hard_requirement and verified(req.skill_key) < .5]
        track = "unlock_later" if hard_gaps or score < 65 else "apply_while_improving" if score < 80 else "apply_now"
        return {"readiness": score, "readiness_track": track, "readiness_hard_gaps": hard_gaps, "readiness_is_not_acceptance_probability": True}

    def _seed_program_watchlist(self, session, user_id: str) -> None:
        existing = {row.url: row for row in session.scalars(select(LearningOpportunity).where(LearningOpportunity.user_id == user_id))}
        for item in OFFICIAL_PROGRAM_WATCHLIST:
            # Two ITI program names intentionally share the source document, so
            # use a stable fragment while keeping the official document URL.
            url = item["url"] + ("#intensive-code-camp" if "Intensive" in item["title"] else "")
            if row := existing.get(url):
                if row.verified_at is None and row.status == "needs_verification" and (row.source_evidence or {}).get("official_source") == item["url"]:
                    row.verified_at = row.created_at
                continue
            session.add(LearningOpportunity(user_id=user_id, provider=item["provider"], title=item["title"], url=url, source_type="official", status="needs_verification", requirements=item["requirements"], skill_tags=item["skill_tags"], location=item["location"], cost="Not stated", relevance=0, eligibility_readiness=0, verified_at=utcnow(), source_evidence={"official_source": item["url"], "verification_scope": "program source only", "missing": ["current intake", "deadline", "application status"]}))

    def _plan_view(self, session, plan: DevelopmentPlan) -> dict[str, Any]:
        tasks = session.scalars(select(DevelopmentTask).where(DevelopmentTask.plan_id == plan.id).order_by(DevelopmentTask.status == "completed", DevelopmentTask.priority.desc(), DevelopmentTask.created_at.asc())).all()
        milestones = session.scalars(select(CareerMilestone).where(CareerMilestone.plan_id == plan.id).order_by(CareerMilestone.sequence.asc())).all()
        role = session.get(TargetRole, plan.target_role_id)
        snapshot = session.scalar(select(ReadinessSnapshot).where(ReadinessSnapshot.target_role_id == plan.target_role_id).order_by(ReadinessSnapshot.version.desc()))
        tiers = self._tier_recommendations(session, plan.user_id, role, snapshot)
        return {"configured": True, "company_tiers": tiers, "id": plan.id, "version": plan.version, "status": plan.status, "summary": plan.summary, "rationale": plan.rationale or {}, "items": [self._task_view(item) for item in tasks], "milestones": [{"id": item.id, "sequence": item.sequence, "kind": item.kind, "title": item.title, "description": item.description, "status": item.status, "unlock_rule": item.unlock_rule or {}} for item in milestones], "updated_at": _iso(plan.updated_at)}

    def _snapshot_view(self, session, snapshot: ReadinessSnapshot, role: TargetRole, requirements: Iterable[Any], evidence_map: dict[str, Any]) -> dict[str, Any]:
        requirement_views = []
        for req in requirements:
            if isinstance(req, MarketRequirement):
                requirement_views.append({"id": req.id, "skill_key": req.skill_key, "label": req.label, "frequency": req.frequency, "sample_size": req.sample_size, "importance": req.importance, "hard_requirement": req.hard_requirement, "evidence": req.evidence or []})
            else:
                requirement_views.append(req)
        score = snapshot.role_readiness
        track = "development" if snapshot.hard_gaps or score < 65 else "apply_while_improving" if score < 80 else "apply_now"
        tiers = self._tier_recommendations(session, role.user_id, role, snapshot)
        return {"configured": True, "company_tiers": tiers, "id": snapshot.id, "version": snapshot.version, "target_role": {"id": role.id, "title": role.title, "domain": role.domain, "level": role.level, "location": role.location, "country": role.country}, "scores": {"role_readiness": snapshot.role_readiness, "evidence_strength": snapshot.evidence_strength, "cv_representation": snapshot.cv_representation}, "track": track, "covered_requirements": snapshot.covered_requirements or [], "missing_requirements": snapshot.missing_requirements or [], "hard_gaps": snapshot.hard_gaps or [], "requirements": requirement_views, "skill_evidence": list(evidence_map.values()), "explanation": snapshot.explanation, "provenance": snapshot.provenance or {}, "created_at": _iso(snapshot.created_at), "score_note": "Readiness describes verified coverage. It is not an acceptance probability or a hiring promise."}

    @staticmethod
    def _task_view(task: DevelopmentTask | None) -> dict[str, Any] | None:
        if task is None:
            return None
        return {"id": task.id, "plan_id": task.plan_id, "skill_key": task.skill_key, "task_type": task.task_type, "title": task.title, "detail": task.detail, "priority": task.priority, "status": task.status, "dependencies": task.dependencies or [], "deliverable": task.deliverable, "assessment_method": task.assessment_method, "readiness_impact": task.readiness_impact, "market_evidence": task.market_evidence or {}, "unlocks": task.unlocks or [], "due_at": _iso(task.due_at), "completed_at": _iso(task.completed_at), "created_at": _iso(task.created_at)}

    def _assessment_view(self, session, assessment: SkillAssessment) -> dict[str, Any]:
        turns = session.scalars(select(AssessmentTurn).where(AssessmentTurn.assessment_id == assessment.id).order_by(AssessmentTurn.sequence.asc())).all()
        return {"id": assessment.id, "task_id": assessment.task_id, "skill_key": assessment.skill_key, "assessment_type": assessment.assessment_type, "status": assessment.status, "outcome": assessment.outcome, "verdict": assessment.outcome, "passed": assessment.outcome == "pass", "rubric": assessment.rubric or {}, "scores": assessment.scores or {}, "confidence": assessment.confidence, "provenance": assessment.provenance or {}, "turns": [self._turn_view(item) for item in turns], "created_at": _iso(assessment.created_at), "completed_at": _iso(assessment.completed_at)}

    @staticmethod
    def _turn_view(turn: AssessmentTurn) -> dict[str, Any]:
        return {"id": turn.id, "sequence": turn.sequence, "question_type": turn.question_type, "question": turn.question, "answer": turn.answer, "evaluation": turn.evaluation or {}, "evidence": turn.evidence or {}}

    @staticmethod
    def _proposal_view(proposal: CVChangeProposal | None) -> dict[str, Any] | None:
        if proposal is None:
            return None
        return {"id": proposal.id, "assessment_id": proposal.assessment_id, "skill_key": proposal.skill_key, "section": proposal.section, "old_text": proposal.old_text, "proposed_text": proposal.proposed_text, "evidence": proposal.evidence or {}, "status": proposal.status, "decided_at": _iso(proposal.decided_at), "created_at": _iso(proposal.created_at)}

    @staticmethod
    def _evidence_view(item: SkillEvidence) -> dict[str, Any]:
        return {"id": item.id, "skill_key": item.skill_key, "label": item.label, "level": item.level, "source_type": item.source_type, "source_id": item.source_id, "description": item.description, "confirmed": item.confirmed, "metadata": item.metadata_json or {}, "cv_represented": bool((item.metadata_json or {}).get("cv_document_id"))}

    @staticmethod
    def _learning_view(item: LearningOpportunity) -> dict[str, Any]:
        return {"id": item.id, "provider": item.provider, "title": item.title, "url": item.url, "source_type": item.source_type, "opportunity_type": item.opportunity_type, "status": item.status, "requirements": item.requirements or [], "skill_tags": item.skill_tags or [], "cost": item.cost or "Not stated", "location": item.location or "Not stated", "deadline": _iso(item.deadline), "relevance": item.relevance, "eligibility_readiness": item.eligibility_readiness, "source_evidence": item.source_evidence or {}, "verified_at": _iso(item.verified_at)}

    @staticmethod
    def _ensure_user(session, user_id: str) -> None:
        if session.get(UserProfile, user_id) is None:
            session.add(UserProfile(id=user_id, locale="en", country="EG", profile={}, preferences={}))
            session.flush()

    @staticmethod
    def _audit(session, user_id: str, action: str, target_type: str, target_id: str, detail: dict[str, Any]) -> None:
        session.add(AuditEvent(user_id=user_id, actor="development_agent", action=action, target_type=target_type, target_id=target_id, detail=detail))

    @staticmethod
    def _quote_for_skill(text: str, skill_key: str) -> str:
        aliases = SKILL_ALIASES.get(skill_key, (skill_key.replace("_", " "),))
        position = min((match.start() for alias in aliases if (match := re.search(_alias_pattern(alias), text.casefold()))), default=-1)
        if position < 0:
            return text[:220]
        return text[max(0, position - 80): position + 140].strip()

    @staticmethod
    def _parse_datetime(value: Any) -> datetime | None:
        if not value:
            return None
        if isinstance(value, datetime):
            return value
        try:
            return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError:
            return None

    @staticmethod
    def _aware(value: datetime) -> datetime:
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


development = DevelopmentService()
