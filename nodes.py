"""Nodes for the CV-to-jobs LangGraph workflow."""

from __future__ import annotations

import json
import re
from typing import Any

import requests
from langchain_core.prompts import ChatPromptTemplate

from company_tiers import classify_company_tier
from config import settings
from cv_insights import clean_job_titles, extract_deterministic_cv_signals, unpack_skill_values
from memory_store import memory
from model_provider import invoke_prompt
from scrape_jobs import scrape_jobs_for_queries, stable_job_id
from state import CVProfile, JobPosting, JobSearchState, MatchedJob


PROFILE_PROMPT = ChatPromptTemplate.from_messages(
    [
        (
            "system",
            "Extract a factual candidate profile from this CV. Return JSON only with keys: full_name, email, phone, links, "
            "job_titles, seniority, primary_skills, domains, years_experience, preferred_location, is_student, "
            "education_level, graduation_year, opportunity_types. Arrays: links, job_titles, primary_skills, domains, "
            "opportunity_types. opportunity_types can contain internship, graduate, part_time, or full_time. "
            "Treat a current university or college learner as a student even if they have projects or internships. "
            "Do not infer a completed degree or paid experience that is not stated.",
        ),
        ("human", "CV:\n{cv_text}"),
    ]
)

QUERY_PROMPT = ChatPromptTemplate.from_messages(
    [
        (
            "system",
            "Create 4 to 6 concise vacancy search queries. Return one query per line without numbering. "
            "Use distinct role titles. If is_student is true, at least half the queries must explicitly target "
            "internship, intern, trainee, graduate, or student opportunities. Keep target roles but adapt them to "
            "the candidate's career stage. Each query must contain only a role title and, when useful, one core skill. "
            "Every role must be a realistic next role supported by the profile; do not turn an individual tool or "
            "database into a different occupation (for example, do not invent 'Docker Engineer'). "
            "Do not include a city, country, remote/hybrid/onsite, full-time/part-time, or the words job/vacancy; "
            "the search engine receives location separately.",
        ),
        ("human", "Profile:\n{profile}\n\nPreferred target roles: {target_roles}\nSearch location (do not repeat it): {location}"),
    ]
)

SEMANTIC_MATCH_PROMPT = ChatPromptTemplate.from_messages(
    [
        (
            "system",
            "Rank each job against the candidate using role meaning, career stage, opportunity type, transferable projects, "
            "and tools. Student candidates should prefer relevant internships, trainee roles, and graduate programs over "
            "ordinary full-time roles with similar skill overlap. Penalize roles whose seniority is unrealistic. "
            "Return JSON only: an array with one object per job containing id, score from 0 to 1, matched_keywords (only "
            "skills explicitly present in the profile), and reasons (up to 3 short factual reasons). "
            "A loosely related role must score below 0.20. Never invent candidate facts.",
        ),
        ("human", "Candidate profile:\n{profile}\n\nJobs:\n{jobs}"),
    ]
)

_STUDENT_TERMS = (
    "current student", "currently a student", "student at", "undergraduate student",
    "university student", "college student", "expected graduation", "expected to graduate",
    "graduating in", "enrolled at", "طالب", "طالبة", "طالب في", "متوقع التخرج",
)
_INTERNSHIP_TERMS = ("internship", "intern", "trainee", "training", "co-op", "summer program")
_GRADUATE_TERMS = ("graduate program", "graduate programme", "new grad", "entry level", "entry-level")
_SENIOR_TERMS = ("mid-level", "mid level", "senior", "lead", "principal", "manager", "director", "head of")
_QUERY_NOISE = (
    "job", "jobs", "vacancy", "vacancies", "opening", "openings", "full time", "full-time",
    "part time", "part-time", "remote", "hybrid", "onsite", "on-site",
)
_ROLE_FAMILIES = {
    "ai": (
        r"\bai\b", r"\bagentic\b", r"\bllms?\b", r"\brag\b", r"machine learning", r"\bml\b", r"\bnlp\b",
        r"deep learning", r"data scien", r"generative", r"artificial intelligence",
    ),
    "backend": (r"backend", r"api developer", r"api engineer", r"django", r"fastapi", r"flask"),
    "frontend": (r"frontend", r"front end", r"react developer", r"ui developer"),
    "data": (r"data engineer", r"data analyst", r"analytics engineer", r"business intelligence", r"sql analyst"),
    "devops": (r"devops", r"site reliability", r"\bsre\b", r"cloud engineer", r"platform engineer"),
    "mobile": (r"mobile developer", r"android", r"ios developer", r"flutter"),
    "qa": (r"qa engineer", r"quality assurance", r"test engineer"),
}
_TOOL_ONLY_ROLE_TERMS = (
    "postgresql", "mysql", "mongodb", "redis", "docker", "kubernetes", "terraform", "git",
)


def _canonical_role_text(value: str) -> str:
    return " ".join(str(value).casefold().replace("back-end", "backend").replace("back end", "backend").split())


def _role_families(value: str) -> set[str]:
    """Every role family named in a (possibly pipe-separated) title; AI is evaluated before backend."""
    families: set[str] = set()
    for piece in re.split(r"\s*[|•·]\s*", str(value)):
        normalized = _canonical_role_text(piece)
        for family, patterns in _ROLE_FAMILIES.items():
            if any(re.search(pattern, normalized) for pattern in patterns):
                families.add(family)
    return families


def _role_family(value: str) -> str:
    families = _role_families(value)
    return next((family for family in _ROLE_FAMILIES if family in families), "")


def _json_from_model(content: Any) -> Any:
    text = content if isinstance(content, str) else str(content)
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip(), flags=re.IGNORECASE)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}|\[.*\]", text, flags=re.DOTALL)
        if not match:
            raise
        return json.loads(match.group(0))


def _ranking_items(ranked: Any) -> list[Any]:
    """Accept bare arrays and the wrapped objects Ollama's JSON mode tends to produce."""
    if isinstance(ranked, list):
        return ranked
    if not isinstance(ranked, dict):
        return []
    for key in ("jobs", "rankings", "results", "ranked_jobs", "matches", "items", "data"):
        if isinstance(ranked.get(key), list):
            return ranked[key]
    lists = [value for value in ranked.values() if isinstance(value, list)]
    if len(lists) == 1:
        return lists[0]
    if "id" in ranked:
        return [ranked]
    if ranked and all(isinstance(value, dict) for value in ranked.values()):
        return [{"id": key, **value} for key, value in ranked.items()]
    return []


def _normalise_profile_data(profile_data: dict[str, Any], cv_text: str = "") -> dict[str, Any]:
    list_value_keys = {
        "job_titles": ("title", "name", "value"),
        "primary_skills": ("skill", "name", "value"),
        "domains": ("domain", "name", "value"),
        "opportunity_types": ("type", "name", "value"),
    }
    for key, candidate_keys in list_value_keys.items():
        raw_values = profile_data.get(key)
        if not isinstance(raw_values, list):
            raw_values = [raw_values] if isinstance(raw_values, str) and raw_values.strip() else []
        normalized_values: list[str] = []
        for value in raw_values:
            if isinstance(value, str) and value.strip():
                normalized_values.append(value.strip())
            elif isinstance(value, dict):
                extracted = next(
                    (value.get(candidate) for candidate in candidate_keys if isinstance(value.get(candidate), str)),
                    "",
                )
                if extracted.strip():
                    normalized_values.append(extracted.strip())
        profile_data[key] = list(dict.fromkeys(normalized_values))
    profile_data["primary_skills"] = unpack_skill_values(profile_data["primary_skills"])
    profile_data["job_titles"] = clean_job_titles(profile_data["job_titles"])
    signals = extract_deterministic_cv_signals(cv_text) if cv_text.strip() else {}
    raw_links = profile_data.get("links")
    if not isinstance(raw_links, list):
        raw_links = [raw_links] if isinstance(raw_links, (str, dict)) else []
    links: list[str] = []
    for link in raw_links:
        if isinstance(link, str) and link.strip():
            links.append(link.strip())
        elif isinstance(link, dict):
            url = next(
                (link.get(key) for key in ("url", "href", "link", "value") if isinstance(link.get(key), str)),
                "",
            )
            if url.strip():
                links.append(url.strip())
    profile_data["links"] = list(dict.fromkeys(links))

    for key in ("full_name", "email", "phone", "preferred_location", "education_level"):
        value = profile_data.get(key)
        if isinstance(value, list):
            value = next((item for item in value if isinstance(item, str) and item.strip()), None)
        elif isinstance(value, dict):
            value = next(
                (value.get(item) for item in ("value", "name", "text") if isinstance(value.get(item), str)),
                None,
            )
        profile_data[key] = value.strip() if isinstance(value, str) and value.strip() else None
    if not isinstance(profile_data.get("seniority"), str) or not profile_data["seniority"].strip():
        profile_data["seniority"] = "Student" if profile_data.get("is_student") else "Not specified"
    try:
        profile_data["years_experience"] = float(profile_data.get("years_experience") or 0)
    except (TypeError, ValueError):
        profile_data["years_experience"] = 0.0
    verified_years = signals.get("years_experience")
    if verified_years is not None:
        claimed_years = profile_data["years_experience"]
        hallucinated = (
            not signals.get("explicit_years_phrase")
            and abs(claimed_years - verified_years) > max(0.75, verified_years * 0.4)
        )
        if claimed_years <= 0 or hallucinated:
            profile_data["years_experience"] = float(verified_years)
    verified_skills = signals.get("skills") or []
    if verified_skills:
        present = {skill.casefold() for skill in profile_data["primary_skills"]}
        coverage = sum(1 for skill in verified_skills if skill.casefold() in present) / len(verified_skills)
        if coverage < 0.6:
            missing = [skill for skill in verified_skills if skill.casefold() not in present]
            profile_data["primary_skills"] = [*profile_data["primary_skills"], *missing][:40]
    if not profile_data["job_titles"]:
        profile_data["job_titles"] = list(signals.get("job_titles") or [])[:6]
    try:
        year = int(profile_data.get("graduation_year")) if profile_data.get("graduation_year") else None
        profile_data["graduation_year"] = year if year and 2000 <= year <= 2100 else None
    except (TypeError, ValueError):
        profile_data["graduation_year"] = None
    explicit_student = any(term in cv_text.casefold() for term in _STUDENT_TERMS)
    profile_data["is_student"] = bool(profile_data.get("is_student") or explicit_student or signals.get("is_student"))
    if profile_data["is_student"] and not profile_data["graduation_year"]:
        profile_data["graduation_year"] = signals.get("graduation_year")
    if profile_data["is_student"]:
        profile_data["seniority"] = "Student"
        preferred = [str(item).casefold() for item in profile_data["opportunity_types"]]
        for item in ("internship", "graduate"):
            if item not in preferred:
                profile_data["opportunity_types"].append(item)
    elif not profile_data["opportunity_types"]:
        profile_data["opportunity_types"] = ["full_time"]
    return profile_data


def _fallback_profile(cv_text: str) -> dict[str, Any]:
    """Profile built only from facts found directly in the CV text."""
    email = re.search(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", cv_text)
    phone = re.search(r"\+?\d[\d\s().-]{8,}\d", cv_text)
    first_line = next((line.strip() for line in cv_text.splitlines() if line.strip()), "")
    name = first_line if 2 <= len(first_line.split()) <= 4 and not re.search(r"[\d@|:/]", first_line) else None
    links = re.findall(r"(?:https?://|www\.)[^\s|,;)]+|(?:linkedin|github)\.com/[^\s|,;)]+", cv_text, re.IGNORECASE)
    return {
        "full_name": name,
        "email": email.group(0) if email else None,
        "phone": phone.group(0).strip() if phone else None,
        "links": [link.rstrip(".") for link in links],
    }


def extract_profile_node(state: JobSearchState) -> dict:
    if not state.get("refresh_profile"):
        cached = memory.get_profile(state["user_id"])
        if cached:
            return {"profile": cached}
    cv_text = state.get("cv_text", "").strip()
    if not cv_text:
        raise ValueError("A readable CV is required.")
    content = invoke_prompt(PROFILE_PROMPT, {"cv_text": cv_text}, json_mode=True)
    try:
        parsed = _json_from_model(content)
        if not isinstance(parsed, dict):
            raise ValueError("The model profile must be a JSON object.")
    except ValueError:
        # Small local models sometimes emit malformed JSON; the CV itself still yields a usable profile.
        parsed = _fallback_profile(cv_text)
    profile_data = _normalise_profile_data(parsed, cv_text)
    profile = CVProfile.model_validate(profile_data).model_dump()
    memory.save_profile(state["user_id"], profile)
    return {"profile": profile}


def generate_queries_node(state: JobSearchState) -> dict:
    profile = state["profile"]
    location = state.get("location_override") or profile.get("preferred_location") or settings.DEFAULT_LOCATION
    roles = state.get("target_roles") or profile.get("job_titles") or ["software"]
    roles = [piece for role in roles for piece in re.split(r"\s*\|\s*", str(role)) if piece.strip()] or ["software"]
    allowed_families: set[str] = set()
    for role in [*roles, *state.get("target_roles", []), *profile.get("job_titles", [])]:
        allowed_families |= _role_families(role)
    content = invoke_prompt(
        QUERY_PROMPT,
        {
            "profile": json.dumps(profile, ensure_ascii=False),
            "target_roles": ", ".join(state.get("target_roles", [])) or "Use the profile's role titles",
            "location": location,
        },
    )
    queries = []
    for line in str(content).splitlines():
        cleaned = re.sub(r"^\s*(?:\d+[.)]|[-•])\s*", "", line).strip()
        cleaned = re.split(r"\s+(?:at|for)\s+[\w]", cleaned, maxsplit=1, flags=re.IGNORECASE)[0].strip()
        for location_part in re.split(r"[,/|]", str(location)):
            part = location_part.strip()
            if len(part) >= 3:
                cleaned = re.sub(rf"\b{re.escape(part)}\b", " ", cleaned, flags=re.IGNORECASE)
        for noise in _QUERY_NOISE:
            cleaned = re.sub(rf"\b{re.escape(noise)}\b", " ", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s+", " ", cleaned).strip(" -|,")
        query_families = _role_families(cleaned)
        unsupported_family = bool(allowed_families and query_families and not query_families & allowed_families)
        tool_as_occupation = (
            allowed_families
            and not query_families
            and any(re.search(rf"\b{re.escape(tool)}\b", cleaned, re.IGNORECASE) for tool in _TOOL_ONLY_ROLE_TERMS)
        )
        if unsupported_family or tool_as_occupation:
            continue
        if 1 < len(cleaned.split()) <= 8:
            queries.append(cleaned)
    if profile.get("is_student"):
        queries = [f"{role} internship" for role in roles[:3]] + queries
    if not queries:
        queries = [" ".join(roles[:1] + profile.get("primary_skills", [])[:2])]
    return {"search_queries": list(dict.fromkeys(queries))[:6]}


def classify_opportunity(title: str, description: str = "") -> str:
    text = f"{title} {description}".casefold()
    if any(term in text for term in _INTERNSHIP_TERMS):
        return "internship"
    if any(term in text for term in _GRADUATE_TERMS):
        return "graduate"
    if "part time" in text or "part-time" in text:
        return "part_time"
    return "job"


def _search_adzuna(query: str, location: str) -> list[dict]:
    response = requests.get(
        f"https://api.adzuna.com/v1/api/jobs/{settings.ADZUNA_COUNTRY}/search/1",
        params={
            "app_id": settings.ADZUNA_APP_ID,
            "app_key": settings.ADZUNA_APP_KEY,
            "what": query,
            "where": location,
            "results_per_page": settings.RESULTS_PER_QUERY,
            "content-type": "application/json",
        },
        timeout=20,
    )
    response.raise_for_status()
    jobs = []
    for item in response.json().get("results", []):
        title = item.get("title", "")
        description = item.get("description", "")
        jobs.append(
            JobPosting(
                id=str(item.get("id")),
                title=title,
                company=(item.get("company") or {}).get("display_name", "N/A"),
                location=(item.get("location") or {}).get("display_name", location),
                description=description,
                url=item.get("redirect_url", ""),
                source="adzuna",
                opportunity_type=classify_opportunity(title, description),
            ).model_dump()
        )
    return jobs


def _playwright_jobs(queries: list[str], location: str, live_browser: bool) -> list[dict]:
    raw = scrape_jobs_for_queries(queries, location, settings.RESULTS_PER_QUERY, live_browser)
    return [
        JobPosting(
            id=stable_job_id(item["url"], f"{item.get('query', '')}-{index}"),
            title=item["title"],
            company=item.get("company") or "N/A",
            location=item["location"],
            description=item["snippet"],
            url=item["url"],
            source=item.get("source") or "duckduckgo_playwright",
            opportunity_type=classify_opportunity(item["title"], item["snippet"]),
        ).model_dump()
        for index, item in enumerate(raw)
    ]


def search_jobs_node(state: JobSearchState) -> dict:
    location = state.get("location_override") or state["profile"].get("preferred_location") or settings.DEFAULT_LOCATION
    jobs: dict[str, dict] = {}
    live_browser = bool(state.get("live_browser"))
    if settings.has_adzuna and not live_browser:
        for query in state["search_queries"]:
            try:
                found = _search_adzuna(query, location)
            except requests.RequestException:
                found = []
            for job in found:
                jobs[job["id"]] = job
    if not jobs or live_browser:
        for job in _playwright_jobs(state["search_queries"], location, live_browser):
            jobs[job["id"]] = job
    excluded_terms = [term.casefold() for term in state.get("excluded_title_terms", [])]
    return {
        "raw_jobs": [
            job for job in jobs.values()
            if not any(term in job["title"].casefold() for term in excluded_terms)
        ]
    }


def filter_new_jobs_node(state: JobSearchState) -> dict:
    # Manual searches must stay repeatable. Seen IDs are retained for history,
    # but must not make every subsequent search look empty.
    return {"new_jobs": list(state["raw_jobs"])}


def _normalise(text: str) -> set[str]:
    return set(re.findall(r"[a-zA-Z0-9+#.]{2,}", text.casefold()))


def _skill_matches(job: dict, skills: list[str]) -> list[str]:
    text = f"{job['title']} {job['description']}".casefold()
    tokens = _normalise(text)
    matches = []
    for skill in skills:
        normalized = skill.casefold().strip()
        if normalized in text or (len(normalized.split()) == 1 and normalized in tokens):
            matches.append(skill)
    return list(dict.fromkeys(matches))


def _role_title_score(job_title: str, roles: list[str]) -> float:
    """Keep relevant sparse search cards when the source omits a description."""
    ignored = {
        "a", "an", "and", "associate", "entry", "graduate", "intern", "internship", "junior",
        "lead", "mid", "of", "principal", "senior", "sr", "the", "trainee",
    }
    canonical_title = _canonical_role_text(job_title)
    title_tokens = _normalise(canonical_title) - ignored
    if not title_tokens:
        return 0.0
    best = 0.0
    normalized_title = " ".join(canonical_title.replace("-", " ").split())
    for role in roles:
        normalized_role = " ".join(_canonical_role_text(role).replace("-", " ").split())
        role_tokens = _normalise(normalized_role) - ignored
        if not role_tokens:
            continue
        overlap = len(title_tokens & role_tokens) / len(role_tokens)
        phrase_match = normalized_role in normalized_title or normalized_title in normalized_role
        best = max(best, 1.0 if phrase_match else overlap)
    return round(min(1.0, best), 3)


def _stage_adjustment(job: dict, profile: dict) -> tuple[float, list[str]]:
    title = job["title"].casefold()
    opportunity = job.get("opportunity_type") or classify_opportunity(job["title"], job.get("description", ""))
    adjustment = 0.0
    reasons: list[str] = []
    if profile.get("is_student"):
        if opportunity == "internship":
            adjustment += 0.22
            reasons.append("Internship fits the candidate's current student stage.")
        elif opportunity == "graduate":
            adjustment += 0.14
            reasons.append("Graduate opportunity is suitable for an early-career candidate.")
        if any(term in title for term in _SENIOR_TERMS):
            adjustment -= 0.45
            reasons.append("Role seniority conflicts with the student profile.")
    elif any(term in title for term in _SENIOR_TERMS):
        years = float(profile.get("years_experience") or 0)
        seniority = str(profile.get("seniority") or "").casefold()
        if years < 2 or any(term in seniority for term in ("entry", "junior", "graduate")):
            adjustment -= 0.35
            reasons.append("Role seniority is above the candidate's current experience level.")
        elif years < 4:
            adjustment -= 0.18
            reasons.append("This senior title may be a stretch for the candidate's current experience level.")
    return adjustment, reasons


def match_keywords_node(state: JobSearchState) -> dict:
    jobs = state["new_jobs"][:30]
    skills = state["profile"].get("primary_skills", [])
    if not jobs:
        return {"matched_jobs": []}
    llm_items: dict[str, dict] = {}
    try:
        content = invoke_prompt(
            SEMANTIC_MATCH_PROMPT,
            {
                "profile": json.dumps(state["profile"], ensure_ascii=False),
                "jobs": json.dumps(
                    [
                        {
                            "id": job["id"],
                            "title": job["title"],
                            "description": job["description"][:900],
                            "opportunity_type": job.get("opportunity_type", "job"),
                        }
                        for job in jobs
                    ],
                    ensure_ascii=False,
                ),
            },
            json_mode=True,
            timeout=180,
        )
        ranked = _json_from_model(content)
        llm_items = {str(item.get("id")): item for item in _ranking_items(ranked) if isinstance(item, dict)}
    except Exception:
        llm_items = {}

    role_candidates = list(
        dict.fromkeys(
            [
                *(state.get("target_roles") or state["profile"].get("job_titles", [])),
                *state.get("search_queries", []),
            ]
        )
    )
    target_roles = [role.casefold() for role in state.get("target_roles", [])]
    matched_jobs = []
    for job in jobs:
        deterministic_matches = _skill_matches(job, skills)
        llm_item = llm_items.get(job["id"], {})
        allowed = {skill.casefold(): skill for skill in skills}
        model_matches = [
            allowed[value.casefold()]
            for value in (llm_item.get("matched_keywords") if isinstance(llm_item.get("matched_keywords"), list) else [])
            if isinstance(value, str) and value.casefold() in allowed
        ]
        matched = list(dict.fromkeys(model_matches + deterministic_matches))[:8]
        lexical_score = min(1.0, len(matched) / max(min(len(skills), 6), 1))
        try:
            semantic_score = max(0.0, min(1.0, float(llm_item.get("score", lexical_score))))
        except (TypeError, ValueError):
            semantic_score = lexical_score
        stage_boost, stage_reasons = _stage_adjustment(job, state["profile"])
        role_score = _role_title_score(job["title"], role_candidates)
        target_boost = 0.08 if target_roles and any(role in job["title"].casefold() for role in target_roles) else 0.0
        score = max(
            0.0,
            min(1.0, 0.55 * semantic_score + 0.30 * lexical_score + 0.15 * role_score + stage_boost + target_boost),
        )
        reasons = [
            str(reason) for reason in (llm_item.get("reasons") if isinstance(llm_item.get("reasons"), list) else [])
            if isinstance(reason, str) and reason.strip()
        ][:3]
        reasons = list(dict.fromkeys(stage_reasons + reasons))
        if matched and not reasons:
            reasons.append(f"Matches {len(matched)} verified profile skill(s).")
        if score >= 0.18 and (
            matched
            or role_score >= 0.34
            or semantic_score >= 0.35
            or job.get("opportunity_type") in {"internship", "graduate"}
        ):
            match = MatchedJob(
                job=JobPosting(**job),
                matched_keywords=matched,
                match_score=round(score, 3),
                score_breakdown={
                    "semantic": round(semantic_score, 3),
                    "skills": round(lexical_score, 3),
                    "role_title": role_score,
                    "career_stage_adjustment": round(stage_boost, 3),
                    "target_role_boost": round(target_boost, 3),
                },
                match_reasons=reasons,
            ).model_dump()
            tier = classify_company_tier(
                job.get("company") or "",
                url=job.get("url") or "",
                title=job.get("title") or "",
                description=job.get("description") or "",
                is_student=bool(state["profile"].get("is_student")),
                opportunity_type=str(job.get("opportunity_type") or "job"),
            )
            match["job"]["company_tier"] = tier
            match["company_tier"] = tier
            matched_jobs.append(match)
    return {"matched_jobs": matched_jobs}


def rank_and_format_node(state: JobSearchState) -> dict:
    top = sorted(state["matched_jobs"], key=lambda item: item["match_score"], reverse=True)[: settings.TOP_N_JOBS]
    if not top:
        report = "No new matching jobs were found. Try a broader location or role."
    else:
        lines = [f"# Latest matching opportunities ({len(top)})\n"]
        for match in top:
            job = match["job"]
            lines.extend(
                [
                    f"## {job['title']} - {job['company']}",
                    f"{job['location']} | {job.get('opportunity_type', 'job')} | [Open job]({job['url']})",
                    f"Match: {int(match['match_score'] * 100)}%",
                    f"Skills matched: {', '.join(match['matched_keywords']) or 'Career-stage match'}",
                    "",
                ]
            )
        report = "\n".join(lines)
    memory.mark_jobs_seen(state["user_id"], [match["job"]["id"] for match in top])
    return {"final_report": report}
