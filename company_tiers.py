"""Evidence-grounded Company Tiers classification and progression guidance."""

from __future__ import annotations

import re
from typing import Any, Iterable
from urllib.parse import urlsplit


TIER_DEFINITIONS: tuple[dict[str, Any], ...] = (
    {
        "id": "tier_1_global",
        "tier_number": 1,
        "readiness_threshold": 84.0,
        "label_en": "Tier 1 · Global Frontier, Big Tech & Elite Remote",
        "label_ar": "التير الأول · الشركات العالمية الكبرى والـ Elite Remote",
        "short_en": "Tier 1 · Global",
        "short_ar": "تير 1 · عالمي",
        "interview_en": "Multi-stage bar: algorithmic problem solving, system/architecture design, production depth, and rigorous project defense.",
        "interview_ar": "مقابلات متعددة المراحل: Problem Solving، وتصميم أنظمة (System Design)، ودفاع تقني عميق عن المشاريع والإنتاج.",
    },
    {
        "id": "tier_2_scaleup",
        "tier_number": 2,
        "readiness_threshold": 60.0,
        "label_en": "Tier 2 · Regional Unicorns, Scale-ups & Fintech Leaders",
        "label_ar": "التير الثاني · شركات الـ Scale-ups والـ Fintech الإقليمية الرائدة",
        "short_en": "Tier 2 · Scale-up",
        "short_ar": "تير 2 · إقليمي رائد",
        "interview_en": "Practical engineering bar: live coding or take-home service, API/data modeling, testing, reliability, and product trade-offs.",
        "interview_ar": "تركيز عملي قوي: تقييم كود حي أو مشروع عملي، تصميم APIs وقواعد بيانات، اختبارات، وقدرة على بناء منتج يتحمل الضغط.",
    },
    {
        "id": "tier_3_growth",
        "tier_number": 3,
        "readiness_threshold": 40.0,
        "label_en": "Tier 3 · Applied AI/Tech Startups & Multinational Hubs",
        "label_ar": "التير الثالث · الشركات الناشئة التقنية ومراكز التطوير الدولية",
        "short_en": "Tier 3 · Growth & Hubs",
        "short_ar": "تير 3 · ناشئة ومراكز دولية",
        "interview_en": "Execution-focused bar: stack fluency, shipping end-to-end features, debugging real workflows, and inspectable GitHub projects.",
        "interview_ar": "تركيز على التنفيذ السريع: إتقان الـ Stack الأساسي، تسليم Features كاملة، ومشاريع حقيقية واضحة على GitHub.",
    },
    {
        "id": "tier_4_launchpad",
        "tier_number": 4,
        "readiness_threshold": 20.0,
        "label_en": "Tier 4 · Local Software Houses, Agencies & National Launchpads",
        "label_ar": "التير الرابع · شركات البرمجة المحلية وبرامج التأهيل المكثفة",
        "short_en": "Tier 4 · Launchpad",
        "short_ar": "تير 4 · انطلاق وتأهيل",
        "interview_en": "Foundational bar: core language/SQL/web fundamentals, clear communication, learning speed, and one working project.",
        "interview_ar": "تركيز على الأساسيات: إتقان أساسيات اللغة وقواعد البيانات، سرعة التعلم، ومشروع تطبيقي واحد على الأقل.",
    },
)

KNOWN_EMPLOYERS_BY_TIER: dict[str, tuple[str, ...]] = {
    "tier_1_global": (
        "google", "microsoft", "amazon", "aws", "meta", "apple", "openai", "anthropic",
        "nvidia", "deepmind", "stripe", "cloudflare", "datadog", "snowflake", "uber",
        "databricks", "siemens", "siemens eda", "dell", "dell technologies", "instabug",
        "luciq", "huggingface", "hugging face", "cohere", "mistral", "palantir", "spotify",
        "netflix", "booking.com", "gitlab", "github", "vercel", "canonical", "ibm", "oracle",
    ),
    "tier_2_scaleup": (
        "careem", "noon", "talabat", "delivery hero", "paymob", "fawry", "breadfast",
        "thndr", "valu", "bosta", "moneyfellows", "money fellows", "khazna", "maxab",
        "sylndr", "vezeeta", "swvl", "wuzzuf", "basharsoft", "procore", "sumerge",
        "foodics", "tabby", "tamara", "salla", "zid", "jahez", "trukker", "trella",
        "shahry", "telda", "klivvr", "halan", "mnt-halan", "mnt halan", "incorta",
        "nagwa", "anghami", "property finder", "bayut", "dubizzle",
    ),
    "tier_3_growth": (
        "vois", "vodafone intelligent solutions", "vodafone", "orange innovation", "orange",
        "etisalat", "e&", "integrant", "robusta", "itworx", "widebot", "intella",
        "synapse analytics", "praxilabs", "flyrank", "flyrank ai", "foursw", "trufla",
        "cequens", "gameball", "kashier", "paynas", "nawy", "sakneen", "homzmart",
        "rabbit", "taager", "cartona", "yodawy", "shezlong", "esaal", " Valeo", "valeo",
        "atos", "eviden", "ejada", "asset technology", "raya", "giza systems",
    ),
    "tier_4_launchpad": (
        "iti", "information technology institute", "nti", "national telecommunication institute",
        "depi", "digital egypt pioneers", "egensolve", "instant software",
        "instant software solutions", "amit", "route academy", "eraasoft",
    ),
}

MARKET_EXAMPLES: dict[str, dict[str, dict[str, tuple[str, ...]]]] = {
    "egypt": {
        "ai": {
            "tier_1_global": ("Microsoft ATDC Cairo", "Instabug (Luciq)", "Siemens EDA Egypt", "Dell Technologies Cairo", "Amazon / AWS MENA", "Remote US/EU AI Labs"),
            "tier_2_scaleup": ("Breadfast", "Paymob", "Thndr", "Incorta Egypt", "MNT-Halan", "Wuzzuf (BasharSoft)", "Nagwa", "Bosta"),
            "tier_3_growth": ("Intella", "WideBot AI", "Synapse Analytics", "VOIS (Vodafone Intelligent Solutions)", "Orange Innovation Egypt", "Integrant", "FlyRank AI"),
            "tier_4_launchpad": ("Local AI/Software Studios", "Instant Software Solutions", "ITI 9-Month AI Track", "DEPI ML/AI Track", "NTI AI Programs"),
        },
        "default": {
            "tier_1_global": ("Microsoft ATDC Cairo", "Amazon Egypt", "Siemens EDA", "Instabug (Luciq)", "Dell Technologies", "Global Remote Product Teams"),
            "tier_2_scaleup": ("Paymob", "Breadfast", "Fawry", "Thndr", "MNT-Halan", "Bosta", "ValU", "Sumerge", "Procore Cairo", "Talabat"),
            "tier_3_growth": ("VOIS (Vodafone)", "Integrant", "Robusta", "ITWorx", "Valeo Egypt", "Gameball", "Nawy", "Cequens", "Giza Systems"),
            "tier_4_launchpad": ("Local Software Houses & Digital Agencies", "ERP & Custom Dev Studios", "ITI 9-Month / Intensive Code Camp", "NTI", "DEPI"),
        },
    },
    "global": {
        "ai": {
            "tier_1_global": ("OpenAI / Anthropic / DeepMind", "Microsoft", "Google", "NVIDIA", "Hugging Face", "Databricks"),
            "tier_2_scaleup": ("Series B-D AI & Fintech Scale-ups", "Careem", "Noon", "Tabby", "Scale AI", "Weights & Biases"),
            "tier_3_growth": ("Seed / Series A Applied AI Startups", "Remote SaaS Product Teams", "Multinational R&D Centers"),
            "tier_4_launchpad": ("Boutique AI Consultancies", "Local Software Studios", "Open-Source Fellowships & Graduate Bootcamps"),
        },
        "default": {
            "tier_1_global": ("Google", "Microsoft", "Amazon / AWS", "Stripe", "Cloudflare", "Datadog", "GitLab"),
            "tier_2_scaleup": ("High-Growth Unicorns & Regional Scale-ups", "Careem", "Talabat", "Noon", "Tabby", "Tamara"),
            "tier_3_growth": ("Venture-Backed SaaS Startups", "Multinational Engineering Hubs", "Mid-Market Product Companies"),
            "tier_4_launchpad": ("Local Software Houses", "Digital Agencies", "Structured Graduate & Trainee Programs"),
        },
    },
}


def _clean(value: str) -> str:
    return re.sub(r"\s+", " ", (value or "").strip()).casefold()


def _role_track(target_role: str, skills: Iterable[str]) -> str:
    haystack = f"{target_role} {' '.join(skills)}".casefold()
    if any(term in haystack for term in ("ai", "llm", "agent", "machine learning", "ml", "nlp", "data scien", "rag", "deep learning")):
        return "ai"
    return "default"


def _market_region(market: str) -> str:
    lowered = _clean(market)
    if any(term in lowered for term in ("egypt", "cairo", "giza", "alexandria", "مصر", "القاهرة", "الجيزة")):
        return "egypt"
    return "global"


def _tier_meta(tier_id: str) -> dict[str, Any]:
    for item in TIER_DEFINITIONS:
        if item["id"] == tier_id:
            return item
    return TIER_DEFINITIONS[-1]


def match_known_employer_tier(company: str) -> str | None:
    cleaned = _clean(company)
    if not cleaned or cleaned in {"n/a", "unknown", "confidential"}:
        return None
    for tier_id, names in KNOWN_EMPLOYERS_BY_TIER.items():
        for name in names:
            target = name.strip().casefold()
            if cleaned == target or re.search(rf"(?:^|\b){re.escape(target)}(?:\b|$)", cleaned):
                return tier_id
    return None


def classify_company_tier(
    company: str,
    *,
    url: str = "",
    title: str = "",
    description: str = "",
    candidate_readiness: float | None = None,
    is_student: bool = False,
    opportunity_type: str = "job",
    locale: str = "en",
) -> dict[str, Any]:
    """Classify an employer/listing into one of four transparent market tiers."""
    arabic = locale == "ar"
    known_tier = match_known_employer_tier(company)
    host = (urlsplit((url or "").strip()).hostname or "").casefold()
    text = f"{company} {title} {description}".casefold()

    basis = "listing_signal"
    confidence = 0.66
    if known_tier:
        tier_id = known_tier
        basis = "known_employer"
        confidence = 0.92
    elif any(h in host for h in ("myworkdayjobs.com", "careers.google.com", "careers.microsoft.com", "amazon.jobs")) or any(
        term in text for term in ("fortune 500", "global scale", "millions of users", "distributed systems at scale")
    ):
        tier_id = "tier_1_global"
        basis = "ats_and_scale_signal"
        confidence = 0.78
    elif any(h in host for h in ("greenhouse.io", "lever.co", "ashbyhq.com", "smartrecruiters.com")) or any(
        term in text for term in ("series b", "series c", "unicorn", "fintech", "high-traffic", "microservices")
    ):
        tier_id = "tier_2_scaleup"
        basis = "ats_and_scale_signal"
        confidence = 0.76
    elif opportunity_type == "training" or any(
        term in text for term in ("software house", "agency", "bootcamp", "trainee", "scholarship", "academy")
    ):
        tier_id = "tier_4_launchpad"
        confidence = 0.74
    else:
        tier_id = "tier_3_growth"
        confidence = 0.68

    meta = _tier_meta(tier_id)
    threshold = float(meta["readiness_threshold"])
    if opportunity_type in {"internship", "graduate"} or is_student:
        threshold = max(15.0, threshold - 12.0)

    readiness = 50.0 if candidate_readiness is None else float(candidate_readiness)
    if readiness >= threshold:
        fit_band = "ready_now"
        fit_label = "مناسب لمستواك الحالي" if arabic else "Ready for this tier"
    elif readiness >= threshold - 18.0:
        fit_band = "target_next"
        fit_label = "التير المستهدف القريب" if arabic else "Target next tier"
    else:
        fit_band = "stretch"
        fit_label = "تحدي (Stretch)" if arabic else "Stretch tier"

    if basis == "known_employer":
        rationale = (
            f"تم تصنيف {company} ضمن {meta['short_ar']} بناءً على حجمها ومعايير التوظيف المعروفة في السوق."
            if arabic
            else f"{company} maps to {meta['short_en']} based on established engineering scale and hiring bar."
        )
    elif basis == "ats_and_scale_signal":
        rationale = (
            f"مؤشرات منصة التوظيف ونطاق المنتج تضع {company or 'الجهة'} في {meta['short_ar']}."
            if arabic
            else f"ATS platform and product-scale signals place {company or 'this employer'} in {meta['short_en']}."
        )
    else:
        rationale = (
            f"الإعلان يتماشى مع متطلبات {meta['short_ar']} من حيث نطاق المسؤوليات."
            if arabic
            else f"Role scope and hiring signals align with {meta['short_en']}."
        )

    return {
        "id": tier_id,
        "tier_number": meta["tier_number"],
        "label": meta["label_ar"] if arabic else meta["label_en"],
        "short_label": meta["short_ar"] if arabic else meta["short_en"],
        "basis": basis,
        "confidence": round(confidence, 2),
        "readiness_threshold": round(threshold, 1),
        "fit_band": fit_band,
        "fit_label": fit_label,
        "rationale": rationale,
        "interview_bar": meta["interview_ar"] if arabic else meta["interview_en"],
    }


def recommend_company_tiers(
    *,
    target_role: str = "",
    market: str = "Cairo, Egypt",
    readiness_score: float = 0.0,
    evidence_strength: float = 0.0,
    years_experience: float = 0.0,
    is_student: bool = False,
    skills: Iterable[str] = (),
    past_employers: Iterable[str] = (),
    missing_skills: Iterable[str] = (),
    locale: str = "en",
) -> dict[str, Any]:
    """Recommend realistic company tiers and concrete progression unlocks for a candidate."""
    arabic = locale == "ar"
    skill_list = [str(s).strip() for s in skills if str(s).strip()]
    missing_list = [str(s).strip() for s in missing_skills if str(s).strip()]
    employers = [str(e).strip() for e in past_employers if str(e).strip()]

    region = _market_region(market)
    track = _role_track(target_role, skill_list)
    examples_map = MARKET_EXAMPLES[region][track]

    proven_tiers: dict[str, list[str]] = {item["id"]: [] for item in TIER_DEFINITIONS}
    for emp in employers:
        matched = match_known_employer_tier(emp)
        if matched:
            proven_tiers[matched].append(emp)

    # Blend verified readiness snapshot with concrete profile signals so even before
    # manual skill-proof turns, real CV skills/experience produce a realistic baseline.
    profile_signal = min(
        85.0,
        (min(len(skill_list), 14) * 3.4)
        + (min(max(years_experience, 0.0), 5.0) * 7.5)
        + (10.0 if any(proven_tiers.values()) else 0.0),
    )
    if readiness_score > 0:
        effective_score = round((0.65 * float(readiness_score)) + (0.20 * float(evidence_strength)) + (0.15 * profile_signal), 1)
    else:
        effective_score = round(profile_signal, 1)

    highest_proven_number = min(
        (
            _tier_meta(tid)["tier_number"]
            for tid, matched_emps in proven_tiers.items()
            if matched_emps
        ),
        default=5,
    )

    tiers_out: list[dict[str, Any]] = []
    recommended_tier_id = "tier_4_launchpad"
    next_unlock_tier_id = "tier_3_growth"

    for meta in reversed(TIER_DEFINITIONS):  # Evaluate progression 4 -> 3 -> 2 -> 1
        tid = meta["id"]
        tnum = meta["tier_number"]
        threshold = float(meta["readiness_threshold"])
        if is_student and tnum == 2:
            # Students can enter Tier 2 scale-ups via internships/working-student tracks slightly earlier.
            threshold = max(25.0, threshold - 6.0)

        matched_past = proven_tiers.get(tid, [])
        tier1_full_ready = (
            effective_score >= threshold
            and (years_experience >= 2.5 or bool(proven_tiers.get("tier_1_global")))
            and not (is_student and years_experience < 2.5)
        )
        if tnum > highest_proven_number and effective_score >= threshold:
            status = "proven"
            status_label = "محقق بالفعل في خبرتك" if arabic else "Already proven in your CV"
        elif (tnum > 1 and (effective_score >= threshold or tnum == highest_proven_number)) or (tnum == 1 and tier1_full_ready):
            status = "best_fit_now"
            status_label = "مناسب جدًا دلوقتي" if arabic else "Best fit now"
            recommended_tier_id = tid
        elif effective_score >= threshold - 22.0:
            status = "target_next"
            status_label = (
                "الخطوة الجاية المستهدفة (وتدريبات النخبة)" if (arabic and is_student and tnum == 1)
                else "Target next · Selective Internships" if (is_student and tnum == 1)
                else ("الخطوة الجاية المستهدفة" if arabic else "Target next")
            )
        else:
            status = "stretch"
            status_label = "تحدي (يحتاج تجهيز إضافي)" if arabic else "Stretch tier"

        unlocks: list[str] = []
        if status in {"target_next", "stretch"}:
            if missing_list:
                top_gaps = ", ".join(missing_list[:3])
                unlocks.append(
                    f"سد الفجوات الأساسية المطلوبة لهذا التير: {top_gaps}."
                    if arabic
                    else f"Close verified gaps expected at this tier: {top_gaps}."
                )
            if tnum == 1:
                unlocks.extend(
                    [
                        "التدرب على أسئلة Algorithms / Problem Solving وتصميم الأنظمة (System Design)." if arabic
                        else "Practice timed algorithmic problem solving and end-to-end system design.",
                        "تجهيز Benchmarks وقياسات أداء حقيقية لمشاريعك على GitHub." if arabic
                        else "Add measurable latency, evaluation, or reliability benchmarks to flagship projects.",
                    ]
                )
            elif tnum == 2:
                unlocks.append(
                    "إثبات خبرة عملية في بناء خدمات Production مع اختبارات (Tests) وDocker وقواعد بيانات." if arabic
                    else "Prove production-ready service architecture with automated tests, Docker, and data persistence."
                )
            elif tnum == 3:
                unlocks.append(
                    "بناء مشروعين كاملين قابلين للتجربة والكود واضح على GitHub." if arabic
                    else "Publish 2 inspectable end-to-end projects on GitHub matching target role stack."
                )
        else:
            unlocks.append(
                "أدلتك الحالية تغطي متطلبات الدخول — ركّز على تخصيص الـ CV والتحضير للمقابلات." if arabic
                else "Your current evidence covers entry expectations — focus on tailored CVs and interview defense."
            )

        if matched_past:
            why_text = (
                f"لديك سجل عملي فعلي في هذا المستوى ({', '.join(matched_past[:2])}) مع تغطية تقنية تدعم التقديم المباشر."
                if arabic
                else f"Your CV already shows real experience in this tier ({', '.join(matched_past[:2])}) backed by matching technical skills."
            )
        elif status == "best_fit_now":
            why_text = (
                f"تغطيتك الحالية ({effective_score:.0f}%) تتجاوز الحد المطلوب ({threshold:.0f}%) لشركات {meta['short_ar']}."
                if arabic
                else f"Your current capability signal ({effective_score:.0f}%) clears the {threshold:.0f}% bar for {meta['short_en']}."
            )
        elif status == "target_next":
            gap_pts = max(1.0, threshold - effective_score)
            why_text = (
                f"تبعد حوالي {gap_pts:.0f} نقطة جاهزية عن فتح فرص {meta['short_ar']} بشكل قوي."
                if arabic
                else f"You are roughly {gap_pts:.0f} readiness points away from competing consistently in {meta['short_en']}."
            )
        else:
            why_text = (
                f"يتطلب هذا التير ({threshold:.0f}%+) عمقًا أكبر في الأنظمة الموزعة وإثباتات عملية إضافية قبل استهدافه بشكل أساسي."
                if arabic
                else f"This tier ({threshold:.0f}%+ bar) expects deeper production verification before making it your primary volume target."
            )

        tiers_out.append(
            {
                "id": tid,
                "tier_number": tnum,
                "label": meta["label_ar"] if arabic else meta["label_en"],
                "short_label": meta["short_ar"] if arabic else meta["short_en"],
                "status": status,
                "status_label": status_label,
                "readiness_threshold": round(threshold, 1),
                "candidate_score": effective_score,
                "example_companies": list(examples_map.get(tid, ())),
                "matched_past_employers": matched_past,
                "why_it_fits": why_text,
                "unlock_requirements": unlocks,
                "interview_process": meta["interview_ar"] if arabic else meta["interview_en"],
            }
        )

    # Order from Tier 1 down to Tier 4 for clear visual hierarchy, and compute next_unlock_tier_id
    tiers_by_num = sorted(tiers_out, key=lambda item: item["tier_number"])
    rec_num = _tier_meta(recommended_tier_id)["tier_number"]
    next_num = max(1, rec_num - 1)
    next_unlock_tier_id = next(
        (item["id"] for item in tiers_by_num if item["tier_number"] == next_num),
        recommended_tier_id,
    )
    rec_meta = _tier_meta(recommended_tier_id)
    next_meta = _tier_meta(next_unlock_tier_id)

    role_label = target_role.strip() or ("المسمى المستهدف" if arabic else "your target role")
    if recommended_tier_id == "tier_1_global":
        summary = (
            f"ملفك مؤهل للمنافسة في {rec_meta['short_ar']} لوظائف {role_label}، مع الاستمرار في التقديم الانتقائي على الفرص الأعلى توافقًا."
            if arabic
            else f"Your verified profile can compete in {rec_meta['short_en']} for {role_label}; prioritize high-fit product and AI teams."
        )
    else:
        summary = (
            f"أنسب تركيز حالي لك في {role_label} هو {rec_meta['short_ar']}، بالتوازي مع بناء الإثباتات اللازمة لفتح {next_meta['short_ar']}."
            if arabic
            else f"Your strongest immediate target for {role_label} is {rec_meta['short_en']}, while closing targeted proof gaps to unlock {next_meta['short_en']}."
        )

    return {
        "target_role": role_label,
        "market": market,
        "effective_score": effective_score,
        "recommended_tier_id": recommended_tier_id,
        "next_unlock_tier_id": next_unlock_tier_id,
        "summary": summary,
        "tiers": tiers_by_num,
    }
