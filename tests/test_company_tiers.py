from __future__ import annotations

from company_tiers import classify_company_tier, match_known_employer_tier, recommend_company_tiers


def test_known_employers_map_to_expected_tiers() -> None:
    assert match_known_employer_tier("Microsoft ATDC Cairo") == "tier_1_global"
    assert match_known_employer_tier("Instabug") == "tier_1_global"
    assert match_known_employer_tier("Breadfast") == "tier_2_scaleup"
    assert match_known_employer_tier("Paymob") == "tier_2_scaleup"
    assert match_known_employer_tier("VOIS (Vodafone Intelligent Solutions)") == "tier_3_growth"
    assert match_known_employer_tier("FlyRank AI") == "tier_3_growth"
    assert match_known_employer_tier("Information Technology Institute (ITI)") == "tier_4_launchpad"


def test_classify_company_tier_evaluates_candidate_fit_band() -> None:
    tier1_for_beginner = classify_company_tier(
        "Microsoft",
        url="https://careers.microsoft.com/jobs/123",
        title="Software Engineer",
        candidate_readiness=32.0,
    )
    assert tier1_for_beginner["id"] == "tier_1_global"
    assert tier1_for_beginner["fit_band"] == "stretch"

    tier2_for_strong_candidate = classify_company_tier(
        "Breadfast",
        url="https://boards.greenhouse.io/breadfast/jobs/999",
        title="Backend AI Engineer",
        candidate_readiness=72.0,
    )
    assert tier2_for_strong_candidate["id"] == "tier_2_scaleup"
    assert tier2_for_strong_candidate["fit_band"] == "ready_now"


def test_recommend_company_tiers_contrasts_experienced_ai_student_with_beginner() -> None:
    abdo_plan = recommend_company_tiers(
        target_role="Agentic AI Engineer",
        market="Cairo, Egypt",
        readiness_score=72.0,
        evidence_strength=78.0,
        years_experience=1.5,
        is_student=True,
        skills=[
            "Python", "FastAPI", "LangGraph", "LLM agents", "RAG",
            "Kafka", "Docker", "SQLite", "MySQL", "pytest", "React", "TypeScript",
        ],
        past_employers=["Foursw", "FlyRank AI", "Instant Software Solutions", "EgenSolve"],
        missing_skills=["Kubernetes", "Automated Eval Benchmarks"],
        locale="en",
    )
    assert abdo_plan["recommended_tier_id"] in {"tier_2_scaleup", "tier_3_growth"}
    tiers_by_id = {item["id"]: item for item in abdo_plan["tiers"]}
    assert "FlyRank AI" in tiers_by_id["tier_3_growth"]["matched_past_employers"]
    assert any("Breadfast" in c or "Paymob" in c for c in tiers_by_id["tier_2_scaleup"]["example_companies"])

    beginner_plan = recommend_company_tiers(
        target_role="Junior Data Analyst",
        market="Cairo, Egypt",
        readiness_score=28.0,
        evidence_strength=20.0,
        years_experience=0.0,
        is_student=False,
        skills=["SQL", "Excel", "Python"],
        past_employers=[],
        missing_skills=["Power BI", "Statistics", "Portfolio Dashboard"],
        locale="ar",
    )
    assert beginner_plan["recommended_tier_id"] == "tier_4_launchpad"
    assert beginner_plan["next_unlock_tier_id"] == "tier_3_growth"
    ar_tiers = {item["id"]: item for item in beginner_plan["tiers"]}
    assert ar_tiers["tier_1_global"]["status"] == "stretch"
    assert "تير" in ar_tiers["tier_4_launchpad"]["short_label"]


def test_deterministic_cv_signals_handles_overlapping_dates_and_grouped_skills() -> None:
    from cv_insights import clean_job_titles, extract_deterministic_cv_signals, unpack_skill_values

    cv_sample = """Karim Nabil
Agentic AI Engineer | LLM & Backend Systems | Python
Giza, Egypt | karim.nabil@example.test
TECHNICAL SKILLS
Agentic AI: LLM agents, multi-agent systems, RAG, LangGraph, Ollama
Backend & Data: Python, FastAPI, REST APIs, Kafka, SQLite
PROFESSIONAL EXPERIENCE
Foursw | Head of Artificial Intelligence | Jun 2026 - Present | Part-time
FlyRank AI | Backend AI Engineering Intern | May 2026 - Present | Remote
Instant Software Solutions | AI & Data Science Engineer | Jan 2026 - Present
EgenSolve | Backend Developer | Mar 2025 - Sep 2025
SELECTED PROJECTS
Local-First Coding Agent
Python | Ollama | SQLite | Multi-Agent Orchestration
EDUCATION & SELECTED TRAINING
Cairo Tech University | B.Sc. in Computer Science | Expected 2027
- Digital Egypt Pioneers Initiative (DEPI) - Machine Learning Engineer Internship
"""
    signals = extract_deterministic_cv_signals(cv_sample)
    # Overlapping 2026 roles must merge instead of inflating to 4+ years
    assert 1.0 <= float(signals["years_experience"]) <= 2.2
    assert signals["is_student"] is True
    skills_lower = {s.casefold() for s in signals["skills"]}
    assert {"python", "fastapi", "langgraph", "rag", "kafka"}.issubset(skills_lower)
    titles = clean_job_titles(["Agentic AI Engineer | LLM & Backend Systems | Python", "Python", "Backend Developer"])
    assert "Python" not in titles
    assert any("Agentic AI Engineer" in t for t in titles)
    unpacked = unpack_skill_values(["Backend & Data: Python, FastAPI, Docker"])
    assert "Python" in unpacked and "FastAPI" in unpacked


def test_list_models_filters_embedding_and_classifier_models(monkeypatch) -> None:
    import model_provider

    class DummyResp:
        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict:
            return {
                "models": [
                    {"name": "qwen2.5-coder:7b", "size": 4700000000, "details": {"family": "qwen2"}, "capabilities": ["completion", "tools"]},
                    {"name": "nomic-embed-text:latest", "size": 274000000, "details": {"family": "nomic-bert"}, "capabilities": ["embedding"]},
                    {"name": "laya:latest", "size": 844000000, "details": {"family": "modern-bert"}, "capabilities": ["decision"]},
                ]
            }

    monkeypatch.setattr(model_provider.requests, "get", lambda *a, **kw: DummyResp())
    names = [m["name"] for m in model_provider.list_models()]
    assert names == ["qwen2.5-coder:7b"]

