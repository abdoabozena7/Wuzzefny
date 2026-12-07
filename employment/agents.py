"""Evidence-bound AI agents and deterministic fallbacks."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

from langchain_core.prompts import ChatPromptTemplate

from model_provider import ModelProviderError, invoke_prompt, runtime_models

from .repository import EmploymentRepository, repository


def _json_object(text: str) -> dict[str, Any]:
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip(), flags=re.IGNORECASE)
    match = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
    if not match:
        raise ValueError("Model did not return a JSON object.")
    value = json.loads(match.group(0))
    if not isinstance(value, dict):
        raise ValueError("Model response must be an object.")
    return value


def _tokens(value: str) -> set[str]:
    return set(re.findall(r"[a-z0-9+#.]{3,}", value.casefold()))


# Concept or trade-off, realistic failure mode, and an artifact to defend.
_SKILL_PROOF_TOPICS = {
    "python": ("generators versus lists for processing a stream", "a batch worker's memory grows with input size", "a typed Python data processor with tests for malformed and empty input"),
    "sql": ("LEFT JOIN versus INNER JOIN and how join cardinality affects aggregates", "a revenue report doubles totals after joining orders to line items", "a query and schema with validated joins, edge cases, and an execution plan"),
    "nosql": ("document, key-value, and relational data models and their access-pattern trade-offs", "a frequently accessed key causes latency spikes during peak traffic", "a datastore schema with a justified key, lookup paths, and recovery strategy"),
    "javascript": ("the event loop, microtasks, and promise rejection", "a slow request overwrites fresher UI data", "an asynchronous feature with cancellation, error handling, and tests"),
    "typescript": ("discriminated unions versus type assertions at runtime boundaries", "a valid compile still produces an undefined field from an API response", "an API client with type narrowing and runtime validation"),
    "react": ("derived state versus effects and how component keys affect identity", "a list editor resets input or reads stale state after rows reorder", "a component tree with explicit state ownership and a regression test"),
    "nodejs": ("stream backpressure and event-loop blocking", "uploading a large file stalls unrelated requests", "a streaming Node.js endpoint with resource limits and a load test"),
    "fastapi": ("async handlers versus blocking I/O and how dependency injection handles lifetimes", "an I/O-heavy endpoint slows the whole service under concurrency", "a FastAPI endpoint with validation, isolated dependencies, and integration tests"),
    "django": ("select_related versus prefetch_related", "a detail page issues a database query for every related object", "a Django view with an authorization rule and a query-budget test"),
    "rest_api": ("idempotency and HTTP status codes when clients retry", "a timed-out write creates duplicate records when retried", "an API contract with validation, error responses, and a repeat-request test"),
    "websockets": ("heartbeat signals, reconnection, and how message ordering is preserved", "reconnecting clients miss updates or receive them twice", "a subscription flow with reconnect, replay, and slow-client handling"),
    "kafka": ("partition keys, ordering, consumer offsets, and delivery guarantees", "a consumer restart causes duplicated records and growing lag", "an event pipeline with idempotent writes and a replay strategy"),
    "llm_agents": ("tool calling versus free-form generation and when to prefer a bounded workflow", "an agent retries a failing tool indefinitely and returns unsupported claims", "an agent workflow with validated tool outputs, bounded retries, and regression cases"),
    "rag": ("lexical versus embedding retrieval and how chunk size affects recall", "the answer is fluent but cites irrelevant or stale passages", "a retrieval flow with source citations and measured retrieval quality on a held-out query set"),
    "machine_learning": ("data leakage and how split strategy changes apparent performance", "validation scores are high but predictions fail on next month's data", "a reproducible model pipeline with a baseline, a split strategy, and an error analysis"),
    "deep_learning": ("fine-tuning versus frozen features and their compute and data trade-offs", "training loss falls while validation loss rises on a small labeled dataset", "a training run with a baseline, representative validation data, and failure analysis"),
    "model_eval": ("when to use task success, precision/recall, and human rubric ratings", "an overall score improves while an important subset regresses", "an evaluation suite with labeled cases, slice metrics, and a regression threshold"),
    "docker": ("image layers, multi-stage builds, and runtime versus build-time settings", "a container works locally but exits or cannot accept traffic in deployment", "a reproducible image with a small runtime, health check, and failure logs"),
    "kubernetes": ("readiness versus liveness probes and rollout consequences", "a new deployment returns intermittent 503s despite healthy containers", "a rollout manifest with health checks, resource settings, and rollback criteria"),
    "cloud": ("managed versus self-hosted services and their recovery and cost trade-offs", "one availability zone fails and the service becomes unavailable", "a deployment diagram with failure boundaries, telemetry, and a recovery test"),
    "ci_cd": ("build artifacts versus caches and how promotion differs from rebuilding", "a release passes CI but deploys a different build than the one tested", "a pipeline that tests an immutable artifact and supports a rollback"),
    "testing": ("unit, integration, and end-to-end testing and how to choose the right boundary", "a CI test is intermittently failing despite passing locally", "a deterministic regression suite with an explained test double and expected failure"),
    "linux": ("process permissions, file ownership, and how services inherit environment variables", "a service starts in a shell but fails under its configured service account", "a service runbook with checks for processes, logs, resources, and permissions"),
    "git": ("merge, rebase, and revert on a shared branch", "a regression appears after two individually passing changes merge", "a minimal commit history showing how you isolated and safely reverted a regression"),
    "data_analysis": ("grouping choices, missing values, and selection bias", "two teams report different conversion rates from the same raw events", "a reproducible analysis with a metric definition, sanity checks, and a decision"),
    "etl_pipelines": ("incremental loads, idempotency, and backfills", "a retry duplicates records and late events disappear from daily totals", "a pipeline with deduplication, data quality assertions, and a repeatable backfill"),
    "excel": ("lookup keys, absolute references, and when to prefer a pivot table", "a refreshed workbook silently drops new rows from its totals", "a workbook with source reconciliation, refresh checks, and an audit example"),
    "power_bi": ("DAX row context versus filter context and why star schemas help", "a measure looks correct per category but gives an unexpected total", "a Power BI report with a defined measure, model relationships, and validated totals"),
    "tableau": ("level-of-detail expressions versus table calculations", "a dashboard filter unexpectedly changes a benchmark", "a Tableau dashboard with explicit metric grain and an independently verified result"),
    "statistics": ("confidence intervals versus p-values and minimum detectable effect", "an experiment reports a lift after several unplanned looks at the results", "a study design with a sample plan, assumptions, and an uncertainty statement"),
    "figma": ("component variants, auto layout, and design tokens", "a shared component breaks with longer translated text", "a Figma prototype with responsive states and a reusable component decision"),
    "ux_research": ("moderated usability testing versus interviews and what evidence each supports", "users say they understand a form but repeatedly abandon one step", "a research plan with representative tasks, observations, and a decision grounded in results"),
    "prototyping": ("what low- versus high-fidelity prototypes can validate", "test participants complete the happy path but cannot recover from an error", "a prototype iteration with alternatives, usability evidence, and a design decision"),
    "html_css": ("semantic HTML, CSS layout, and how responsive rules interact", "a form clips at 320 pixels and keyboard users lose focus after validation", "a responsive accessible page with a verified narrow layout and keyboard flow"),
    "mobile": ("application lifecycle, offline state, and sync consistency", "offline changes duplicate when a phone reconnects", "a mobile flow with persisted state, retry behavior, and a device test"),
    "communication": ("separating an observation, an assumption, and a recommendation", "stakeholders disagree about priorities and use different success metrics", "a decision memo with a clear request, alternatives, and evidence"),
    "system_design": ("consistency, reliability, and throughput trade-offs when adding a cache or queue", "p95 latency doubles and retries overload a dependency", "a service diagram with boundaries, capacity assumptions, and a failure-mode test"),
    "ui_design": ("hierarchy, reusable components, and accessible interaction states", "buttons look identical even though one action has irreversible consequences", "a component set demonstrating readable states, keyboard focus, and rationale"),
    "algorithms": ("choosing a data structure based on time and space complexity", "a solution passes small inputs but times out on skewed input", "an implementation with invariants, boundary tests, and measured complexity"),
    "accessibility": ("native semantics, ARIA, and keyboard focus management", "a screen reader cannot announce a form error after submission", "an accessible interaction with keyboard and assistive-technology test notes"),
    "terraform": ("state, drift, and how plans review changes", "a plan will replace a live resource after an out-of-band edit", "a reusable module with reviewed state changes and a recovery plan"),
    "graphql": ("resolver batching and how schema nullability influences errors", "a nested query causes a burst of database requests", "a GraphQL schema with a batched resolver and an integration test"),
    "observability": ("logs, traces, and metrics as different diagnostic signals", "p95 rises while average latency and error rates remain steady", "a service dashboard with a trace example and actionable alert threshold"),
    "java": ("checked exceptions versus unchecked exceptions at a service boundary", "a request thread pool saturates under blocking calls", "a Java service with bounded concurrency, meaningful errors, and a load test"),
    "go": ("goroutine cancellation and channel ownership", "a worker pool leaks goroutines after timeout", "a Go pipeline with context propagation and a reproducible shutdown test"),
    "r": ("vectorized operations, grouped transformations, and missing values", "an analysis changes totals after regrouping", "an R report with a reproducible data transform and expected-output assertions"),
    "c": ("buffer ownership, lifetimes, and error cleanup", "a parser leaks allocations after rejecting malformed input", "a C module with clear ownership rules and boundary tests"),
    "cpp": ("RAII, move semantics, and smart-pointer ownership", "a refactor leaves a resource alive too long or frees it twice", "a C++ component with explicit ownership and a test for error-path cleanup"),
    "csharp": ("async task cancellation and dependency-injection scopes", "a .NET service resource survives longer than its intended scope", "a C# service with cancellation-aware I/O and lifetime tests"),
    "rust": ("borrowing versus transferring ownership and when shared ownership is appropriate", "a shared cache cannot be updated safely across concurrent tasks", "a Rust component with clear error handling, ownership, and concurrent tests"),
    "php": ("request lifetimes, service containers, and transaction boundaries", "a PHP endpoint creates a partial record when saving a related entity fails", "a PHP endpoint with validated input and an integration test for rollback"),
    "ruby": ("lazy enumeration and its trade-offs for fetching records", "a background job loads too much data and repeatedly times out", "a Ruby workflow with bounded batches and a restart test"),
    "bash": ("quoting, exit statuses, and how pipelines report errors", "a maintenance script reports success after a pipeline stage fails", "a shell script with guarded inputs, failure reporting, and a dry-run test"),
    "agile": ("lead time, work in progress, and what velocity can and cannot tell you", "a sprint finishes many tickets but a critical deliverable never reaches users", "a delivery board with an explicit work limit and a measured policy change"),
    "project_management": ("distinguishing the critical path from the longest individual task", "an external dependency misses its date and threatens a release", "a delivery plan with dependencies, risks, owners, and a revised milestone"),
    "data_warehousing": ("fact-table grain and slowly changing dimensions", "a quarterly report retroactively changes after a customer dimension refresh", "a warehouse schema with documented grain and reconciled historical totals"),
    "mlops": ("model registration, serving, and the difference between data and concept drift", "offline metrics hold but serving predictions deteriorate", "a model deployment workflow with versioning, a canary, and regression monitoring"),
    "browser_performance": ("render-blocking work and the differences among LCP, INP, and CLS", "a dashboard feels sluggish on slower devices although desktop performance looks fine", "a browser profile with a trace, a targeted optimization, and before-and-after measurements"),
    "product_analytics": ("event definitions, identity resolution, and how denominator choices change a funnel", "a tracking release changes conversion with no visible product change", "a funnel analysis with an event contract and a reconciliation check"),
    "security": ("least-privilege access and server-side authorization checks", "a release gives a role access to records outside its assigned organization", "an authorization design showing tenant isolation, tests, and an audit trail"),
}


def skill_assessment_question(skill_key: str, label: str, locale: str, kind: str) -> str:
    concept, incident, artifact = _SKILL_PROOF_TOPICS.get(skill_key, (
        f"the most important constraint when applying {label} and a viable alternative",
        f"a {label} workflow works on a small sample but fails on a boundary case",
        f"an inspectable {label} deliverable with inputs, outputs, and repeatable checks",
    ))
    if locale == "ar":
        prompts = {
            "concept": f"في {label}، اشرح هذا المفهوم: {concept}. متى تستخدمه، وما المقايضة الرئيسية؟",
            "scenario": f"سيناريو في {label}: {incident}. كيف تعيد إنتاج المشكلة وتتحقق من إصلاحها؟",
            "project_defense": f"ناقش دليلك العملي في {label}: {artifact}. ما دورك وما البديل الذي استبعدته وكيف تحققت من النتيجة؟",
        }
    else:
        prompts = {
            "concept": f"In {label}, explain {concept}. Give a concrete example and one limitation.",
            "scenario": f"Debug this {label} scenario: {incident}. How would you reproduce it, narrow down the cause, and verify your fix?",
            "project_defense": f"Defend your work in {label} using {artifact} as a reference. What did you own, what alternative did you reject, and how did you verify the result?",
        }
    return prompts[kind]


def generate_skill_assessment_questions(label: str, locale: str, fallback: dict[str, str]) -> dict[str, str]:
    if not runtime_models.public().get("model"):
        return fallback
    prompt = ChatPromptTemplate.from_messages([
        ("system", "Write three concise skill-proof questions, not answers. Ask a technical concept and trade-off, a realistic debugging scenario, and a project defence requiring inspectable evidence. Return JSON with string fields concept, scenario, and project_defense. Do not assume the candidate has delivered a particular project. Use Arabic when locale is ar, English otherwise."),
        ("human", "Skill: {label}\nLocale: {locale}\nExample questions: {examples}"),
    ])
    try:
        generated = _json_object(invoke_prompt(prompt, {"label": label, "locale": locale, "examples": json.dumps(fallback, ensure_ascii=False)}, json_mode=True, timeout=4))
    except (ModelProviderError, ValueError):
        return fallback
    if not all(isinstance(generated.get(key), str) and 20 <= len(generated[key].strip()) <= 700 for key in fallback):
        return fallback
    return {key: generated[key].strip() for key in fallback}


@dataclass
class AgentResult:
    output: dict[str, Any]
    provider: str
    model: str
    confidence: float
    generated: bool


class SupervisorAgent:
    """Routes domain tasks while preserving evidence and human approval boundaries."""

    def __init__(self, repo: EmploymentRepository | None = None) -> None:
        self.repo = repo or repository

    def interview_plan(self, *, title: str, company: str, description: str, profile: dict[str, Any], mode: str, language: str, user_id: str = "local-user") -> AgentResult:
        facts = json.dumps(profile, ensure_ascii=False, default=str)[:9000]
        evidence = f"Role: {title}\nCompany: {company}\nListing: {description[:9000]}\nCandidate: {facts}"
        fallback_questions = self._fallback_questions(title, company, mode, language)
        fallback = {"summary": f"Practice a {mode} interview for {title} at {company}.", "questions": fallback_questions, "candidate_questions": self._candidate_questions(language), "source_note": "Questions are based on the role context supplied to Wazzefni."}
        prompt = ChatPromptTemplate.from_messages([
            ("system", "You are Wazzefni's interview coach. Use only the supplied role and candidate evidence. Never invent candidate achievements or company facts. Return JSON with summary, questions (5 strings), candidate_questions (3 strings), and source_note. Write in Arabic when language is ar, otherwise English."),
            ("human", "{evidence}\nInterview mode: {mode}\nLanguage: {language}"),
        ])
        result = self._invoke("interview", "build_plan", prompt, {"evidence": evidence, "mode": mode, "language": language}, fallback, evidence={"title": title, "company": company, "mode": mode}, user_id=user_id)
        questions = [str(item).strip() for item in result.output.get("questions", []) if str(item).strip()][:7]
        if len(questions) < 3:
            result.output["questions"] = fallback_questions
            result.confidence = min(result.confidence, .65)
        return result

    def evaluate_interview_answer(self, *, question: str, answer: str, duration_seconds: float, evidence: dict[str, Any], language: str, user_id: str = "local-user") -> AgentResult:
        clean_answer = " ".join(answer.split())
        base = self._deterministic_evaluation(question, clean_answer, duration_seconds, language)
        prompt = ChatPromptTemplate.from_messages([
            ("system", "Evaluate an interview answer using only the supplied question, answer, and confirmed evidence. Do not infer personality, emotion, protected traits, or hiring probability. Return JSON with a scores object containing relevance, structure, evidence, clarity, and conciseness from 0-100; strengths (max 3); improvements (max 3); improved_outline (max 5 steps); and source_note."),
            ("human", "Question: {question}\nAnswer: {answer}\nDuration seconds: {duration}\nConfirmed evidence: {evidence}\nLanguage: {language}"),
        ])
        result = self._invoke("interview", "evaluate_answer", prompt, {"question": question, "answer": clean_answer, "duration": duration_seconds, "evidence": json.dumps(evidence, ensure_ascii=False, default=str)[:7000], "language": language}, base, evidence={"question": question, "answer_length": len(clean_answer)}, user_id=user_id)
        result.output["delivery"] = base["delivery"]
        result.output["safety_note"] = "Delivery feedback uses transcript timing and filler words only; it does not infer emotion or personality."
        return result

    def follow_up_draft(self, application: dict[str, Any], *, language: str = "en", user_id: str = "local-user") -> AgentResult:
        company = application.get("company") or "the hiring team"
        title = application.get("title") or "the role"
        days = 0
        fallback = {
            "subject": f"Following up — {title}",
            "body": (f"Hello {company} team,\n\nI’m following up on my application for {title}. I remain interested in the role and would be happy to provide any additional information.\n\nBest regards") if language != "ar" else (f"مرحبًا فريق {company}،\n\nأتابع معكم بخصوص طلبي لوظيفة {title}. ما زلت مهتمًا بالفرصة ويسعدني إرسال أي معلومات إضافية.\n\nمع خالص التحية"),
            "send_after_days": 5,
            "source_note": "Draft uses only the application title and company.",
        }
        prompt = ChatPromptTemplate.from_messages([
            ("system", "Write a concise professional application follow-up. Use only supplied facts. Do not claim interviews, deadlines, referrals, or achievements not provided. Return JSON: subject, body, send_after_days, source_note."),
            ("human", "Application: {application}\nLanguage: {language}"),
        ])
        return self._invoke("follow_up", "draft_message", prompt, {"application": json.dumps(application, ensure_ascii=False, default=str)[:7000], "language": language}, fallback, evidence={"application_id": application.get("id"), "company": company, "title": title}, user_id=user_id)

    def negotiation_draft(self, offer: dict[str, Any], *, purpose: str = "negotiate", language: str = "en", user_id: str = "local-user") -> AgentResult:
        company = offer.get("company") or "the company"
        title = offer.get("title") or "the role"
        salary = offer.get("base_salary")
        currency = offer.get("currency") or ""
        stated_salary = f"{salary:g} {currency}" if isinstance(salary, (int, float)) else "Not stated"
        if purpose == "accept":
            body = f"Thank you for the offer for {title}. I’m pleased to accept and look forward to joining {company}. Please share the next steps and final documents."
        elif purpose == "decline":
            body = f"Thank you for the offer for {title} and for the time invested in the process. After careful consideration, I need to decline. I appreciate the opportunity and hope we can stay in touch."
        else:
            body = f"Thank you for the offer for {title}. I’m excited about the opportunity. Before I confirm, could we discuss the compensation package and whether there is flexibility in the base salary?"
        fallback = {"subject": f"{title} offer — {purpose}", "body": body, "stated_compensation": stated_salary, "questions": ["Could you confirm the complete compensation and benefits package?", "Could you confirm the start date, probation period, and notice terms?"], "source_note": "No market benchmark or unstated compensation was added."}
        prompt = ChatPromptTemplate.from_messages([
            ("system", "Draft an offer response using only the supplied structured offer. Never invent market salary, competing offers, leverage, or benefits. Return JSON: subject, body, stated_compensation, questions, source_note. The user must approve before sending."),
            ("human", "Purpose: {purpose}\nOffer: {offer}\nLanguage: {language}"),
        ])
        return self._invoke("offer", f"draft_{purpose}", prompt, {"purpose": purpose, "offer": json.dumps(offer, ensure_ascii=False, default=str)[:8000], "language": language}, fallback, evidence={"offer_id": offer.get("id"), "company": company, "title": title, "base_salary": salary, "currency": currency}, user_id=user_id)

    def classify_recruiting_message(self, *, subject: str, body: str, known_company: str = "", user_id: str = "local-user") -> AgentResult:
        text = f"{subject}\n{body}".casefold()
        patterns = {
            "offer": ("offer letter", "pleased to offer", "عرض عمل", "يسرنا أن نقدم"),
            "rejected": ("not moving forward", "other candidates", "unfortunately", "regret to inform", "لن نتمكن", "مرشحين آخرين"),
            "assessment": ("assessment", "coding challenge", "take-home", "اختبار", "تقييم"),
            "interview": ("interview", "schedule a call", "availability", "مقابلة", "موعد"),
        }
        kind = "reply"
        confidence = .55
        for candidate, markers in patterns.items():
            if any(marker in text for marker in markers):
                kind, confidence = candidate, .9
                break
        output = {"kind": kind, "confidence": confidence, "company": known_company, "requires_review": confidence < .75, "evidence_quote": next((line.strip() for line in body.splitlines() if line.strip()), subject)[:300]}
        self.repo.record_agent_run(agent="communication", task="classify_message", provider="deterministic", model="rules-v1", confidence=confidence, evidence={"subject": subject, "known_company": known_company}, output=output, user_id=user_id)
        return AgentResult(output=output, provider="deterministic", model="rules-v1", confidence=confidence, generated=False)

    def _invoke(self, agent: str, task: str, prompt: ChatPromptTemplate, variables: dict[str, Any], fallback: dict[str, Any], *, evidence: dict[str, Any], user_id: str = "local-user") -> AgentResult:
        settings = runtime_models.public()
        if not str(settings.get("model") or "").strip():
            self.repo.record_agent_run(agent=agent, task=task, provider="deterministic", model="fallback-v1", confidence=.7, evidence=evidence, output=fallback, user_id=user_id)
            return AgentResult(fallback, "deterministic", "fallback-v1", .7, False)
        try:
            output = _json_object(invoke_prompt(prompt, variables, json_mode=True))
            provider = str(settings.get("provider") or "ollama_local")
            model = str(settings.get("model") or "")
            self.repo.record_agent_run(agent=agent, task=task, provider=provider, model=model, confidence=.85, evidence=evidence, output=output, user_id=user_id)
            return AgentResult(output, provider, model, .85, True)
        except (ModelProviderError, ValueError, KeyError, json.JSONDecodeError) as exc:
            self.repo.record_agent_run(agent=agent, task=task, provider="deterministic", model="fallback-v1", confidence=.65, evidence=evidence, output=fallback, error=str(exc), user_id=user_id)
            return AgentResult(fallback, "deterministic", "fallback-v1", .65, False)

    @staticmethod
    def _fallback_questions(title: str, company: str, mode: str, language: str) -> list[str]:
        if language == "ar":
            common = [f"لماذا تهتم بوظيفة {title} في {company}؟", "احكِ عن موقف استخدمت فيه مهارة مرتبطة بهذه الوظيفة.", "صف مشكلة واجهتك وكيف حددت الحل ونفذته.", "كيف ترتب أولوياتك عندما تتعارض المواعيد؟", "ما السؤال الذي تريد طرحه على فريق التوظيف؟"]
        else:
            common = [f"Why are you interested in the {title} role at {company}?", "Tell me about a time you used a skill relevant to this role.", "Describe a problem you faced and how you chose and implemented a solution.", "How do you prioritize when deadlines conflict?", "What would you like to ask the hiring team?"]
        if mode == "technical":
            common[1] = "Walk through a relevant project, your exact contribution, and the trade-offs you made." if language != "ar" else "اشرح مشروعًا مرتبطًا بالوظيفة، مساهمتك الدقيقة، والمفاضلات التي اتخذتها."
        return common

    @staticmethod
    def _candidate_questions(language: str) -> list[str]:
        return (["كيف تقيسون النجاح في أول 90 يومًا؟", "ما أهم تحدٍ سيعمل عليه الشخص في هذا الدور؟", "كيف يحصل أعضاء الفريق على الملاحظات والتوجيه؟"] if language == "ar" else ["How do you measure success in the first 90 days?", "What is the most important challenge this person will work on?", "How do team members receive feedback and mentoring?"])

    @staticmethod
    def _deterministic_evaluation(question: str, answer: str, duration: float, language: str) -> dict[str, Any]:
        words = answer.split()
        word_count = len(words)
        question_overlap = len(_tokens(question) & _tokens(answer))
        has_evidence = any(token in answer.casefold() for token in ("because", "result", "built", "improved", "used", "لأن", "النتيجة", "استخدمت", "طورت"))
        structure_markers = sum(marker in answer.casefold() for marker in ("situation", "task", "action", "result", "first", "then", "موقف", "مهمتي", "قمت", "النتيجة", "أولاً", "ثم"))
        filler_markers = sum(answer.casefold().count(marker) for marker in (" um ", " uh ", " like ", " يعني ", " اممم "))
        pace = round(word_count / (duration / 60), 1) if duration > 5 else None
        scores = {
            "relevance": min(100, 45 + question_overlap * 12),
            "structure": min(100, 45 + structure_markers * 10),
            "evidence": 78 if has_evidence else 42,
            "clarity": 80 if 35 <= word_count <= 220 else 60,
            "conciseness": 88 if 45 <= word_count <= 180 else 62,
        }
        strengths = ["The answer stays focused on the question."] if question_overlap else ["You completed a full response."]
        improvements = []
        if not has_evidence:
            improvements.append("Add one concrete action and a factual result from your experience.")
        if structure_markers < 2:
            improvements.append("Use a clear situation, action, and result structure.")
        if word_count < 35:
            improvements.append("Add enough context to make your contribution understandable.")
        elif word_count > 220:
            improvements.append("Shorten the setup and spend more time on your actions and result.")
        return {"scores": scores, "strengths": strengths, "improvements": improvements[:3], "improved_outline": ["Context", "Your responsibility", "Actions you took", "Factual result", "What you learned"], "delivery": {"word_count": word_count, "words_per_minute": pace, "filler_word_count": filler_markers}, "source_note": "Fallback evaluation uses answer structure, wording, and timing only."}


supervisor = SupervisorAgent()
