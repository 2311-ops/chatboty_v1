"""Sales-facing summary generation for completed compliance reports."""

from __future__ import annotations

import logging
from collections import Counter

from langchain_core.language_models import BaseChatModel
from pydantic import BaseModel, Field

from app.agent.schemas import RequirementAssessment
from app.llm.rate_limit import invoke_with_quota_pacing
from app.llm.structured import with_structured_output

logger = logging.getLogger(__name__)

SUPPORTED_SUMMARY_LANGUAGES = {"en", "ar"}


class ComplianceReportSummary(BaseModel):
    overall_summary: str = Field(
        description="Executive narrative explaining the report outcome for technical sales"
    )
    status_explanation: str = Field(
        description="Why the YES/PARTIALLY/NO distribution looks the way it does"
    )
    pros: list[str] = Field(description="Strengths or supported areas sales can lean on")
    cons: list[str] = Field(description="Weaknesses, risks, or unsupported areas")
    obstacles: list[str] = Field(description="Blocking gaps, customer constraints, or evidence limitations")
    applicable_reasons: list[str] = Field(description="Why supported or partially supported items apply")
    non_applicable_reasons: list[str] = Field(
        description="Why unsupported items are not applicable or not documented"
    )
    sales_next_steps: list[str] = Field(description="Concrete next actions for technical sales")
    requirement_highlights: list[str] = Field(description="Important requirement-level observations")
    caveats: list[str] = Field(description="Evidence boundaries and review caveats")


def _compact_list(values: list[str], max_items: int = 4) -> str:
    cleaned = [v.strip() for v in values if v and v.strip()]
    if not cleaned:
        return "none"
    return "; ".join(dict.fromkeys(cleaned[:max_items]))


def _compact_assessment_lines(assessments: list[RequirementAssessment]) -> str:
    lines: list[str] = []
    for index, assessment in enumerate(assessments, start=1):
        missing: list[str] = []
        conditions: list[str] = []
        capabilities: list[str] = []
        alternatives: list[str] = []
        rationales: list[str] = []

        for atomic in assessment.atomic_assessments:
            missing.extend(atomic.missing_elements)
            conditions.extend(atomic.implementation_conditions)
            if atomic.supported_capability:
                capabilities.append(atomic.supported_capability)
            if atomic.alternative_solution:
                alternatives.append(atomic.alternative_solution)
            if atomic.rationale:
                rationales.append(atomic.rationale)

        evidence = [ev.format_compact() for ev in assessment.evidence]
        flags = [flag.message for flag in assessment.reviewer_flags]
        lines.append(
                    "\n".join(
                [
                    f"{index}. status={assessment.final_status}",
                    f"requirement={assessment.original_text[:220]}",
                    f"comment={assessment.customer_comment[:180]}",
                    f"supported_capabilities={_compact_list(capabilities, max_items=2)}",
                    f"missing_elements={_compact_list(missing, max_items=2)}",
                    f"implementation_conditions={_compact_list(conditions, max_items=2)}",
                    f"alternatives={_compact_list(alternatives, max_items=1)}",
                    f"rationales={_compact_list(rationales, max_items=1)}",
                    f"evidence={_compact_list(evidence, max_items=2)}",
                    f"reviewer_flags={_compact_list(flags, max_items=2)}",
                ]
            )
        )
    return "\n\n".join(lines)


def _top_items(values: list[str], limit: int = 6) -> list[str]:
    return list(dict.fromkeys(item for item in values if item and item.strip()))[:limit]


def normalize_summary_language(language: str | None) -> str:
    value = (language or "en").strip().lower()
    if value in {"en", "eng", "english"}:
        return "en"
    if value in {"ar", "ara", "arabic", "arabic_ar"}:
        return "ar"
    raise ValueError("Summary language must be 'en' or 'ar'.")


def build_deterministic_summary(
    *,
    customer_name: str,
    project_name: str,
    assessments: list[RequirementAssessment],
    language: str = "en",
) -> ComplianceReportSummary:
    language = normalize_summary_language(language)
    counts = Counter(a.final_status for a in assessments)
    supported: list[str] = []
    missing: list[str] = []
    conditions: list[str] = []
    caveats: list[str] = []
    highlights: list[str] = []

    for assessment in assessments:
        if assessment.final_status != "YES":
            highlights.append(f"{assessment.final_status}: {assessment.original_text[:120]}")
        for flag in assessment.reviewer_flags:
            caveats.append(flag.message)
        for atomic in assessment.atomic_assessments:
            if atomic.supported_capability:
                supported.append(atomic.supported_capability)
            missing.extend(atomic.missing_elements)
            conditions.extend(atomic.implementation_conditions)

    if language == "ar":
        overall = (
            f"بالنسبة إلى {customer_name} / {project_name}، يحتوي جدول الامتثال على {len(assessments)} "
            f"متطلبات: {counts['YES']} YES، و{counts['PARTIALLY']} PARTIALLY، و{counts['NO']} NO. "
            "أقوى النقاط هي البنود المدعومة بمصادر معتمدة واضحة. البنود المصنفة PARTIALLY أو NO تحتاج "
            "متابعة لأن الدليل غير مكتمل، أو يعتمد على التنفيذ، أو غير موثق في مصادر Symbiot المعتمدة."
        )
        return ComplianceReportSummary(
            overall_summary=overall,
            status_explanation=(
                "YES يعني أن الدليل المعتمد يدعم المتطلب. PARTIALLY يعني أن جزءا من القدرة موجود "
                "لكن توجد شروط أو فجوات أو تأكيدات مطلوبة. NO يعني أن القدرة أو الالتزام المطلوب "
                "غير موثق في المصادر المعتمدة التي تمت مراجعتها."
            ),
            pros=_top_items(supported) or ["قرارات الامتثال مبنية على أدلة معتمدة وليست على افتراضات."],
            cons=_top_items(missing) or ["بعض المتطلبات تحتاج أدلة معتمدة إضافية أو تأكيدا من المالكين."],
            obstacles=_top_items(missing + conditions)
            or ["قد لا تغطي الوثائق المعتمدة كل تفاصيل العطاء."],
            applicable_reasons=_top_items(supported)
            or ["البنود القابلة للتطبيق هي البنود المرتبطة بدليل معتمد ومذكور."],
            non_applicable_reasons=_top_items(missing)
            or ["البنود غير المدعومة لا يوجد لها دليل معتمد في قاعدة المعرفة الحالية."],
            sales_next_steps=[
                "راجع صفوف PARTIALLY وNO أولا مع فرق المنتج والتنفيذ.",
                "اجمع أدلة معتمدة للقدرات أو الشهادات أو التزامات التنفيذ الناقصة.",
                "أكد افتراضات العميل الخاصة بالنشر والاستضافة والمعايرة والامتثال.",
                "حدث الحقائق أو الأدلة المعتمدة قبل إعادة توليد التقرير النهائي للعميل.",
            ],
            requirement_highlights=_top_items(highlights) or ["تم تقييم كل المتطلبات وتصديرها."],
            caveats=_top_items(caveats)
            or ["هذا الملخص محدود بالتقييمات المحفوظة والأدلة المعتمدة فقط."],
        )

    overall = (
        f"For {customer_name} / {project_name}, the compliance sheet contains {len(assessments)} "
        f"requirements: {counts['YES']} YES, {counts['PARTIALLY']} PARTIALLY, and {counts['NO']} NO. "
        "The strongest areas are the requirements with explicit approved-source support. Items marked "
        "PARTIALLY or NO need follow-up because evidence is incomplete, implementation-dependent, or not "
        "documented in the approved Symbiot sources."
    )
    return ComplianceReportSummary(
        overall_summary=overall,
        status_explanation=(
            "YES means approved evidence supported the requirement. PARTIALLY means some capability was found "
            "but conditions, gaps, or confirmations remain. NO means the required capability or commitment was "
            "not documented in the approved sources reviewed."
        ),
        pros=_top_items(supported) or ["Completed report uses evidence-bound compliance decisions."],
        cons=_top_items(missing) or ["Several requirements need additional approved evidence or confirmation."],
        obstacles=_top_items(missing + conditions)
        or ["Approved documentation may not cover every tender detail."],
        applicable_reasons=_top_items(supported)
        or ["Applicable items are those tied to cited approved evidence."],
        non_applicable_reasons=_top_items(missing)
        or ["Unsupported items lack approved evidence in the current knowledge base."],
        sales_next_steps=[
            "Review PARTIALLY and NO rows first with product and delivery owners.",
            "Collect approved evidence for missing capabilities, certifications, and implementation commitments.",
            "Confirm customer-specific deployment, hosting, calibration, and compliance assumptions.",
            "Update approved facts/manual evidence before regenerating the final customer-facing report.",
        ],
        requirement_highlights=_top_items(highlights) or ["All requirements were assessed and exported."],
        caveats=_top_items(caveats)
        or ["Summary is limited to the saved compliance assessments and approved evidence."],
    )


def summarize_compliance_report(
    llm: BaseChatModel,
    *,
    customer_name: str,
    project_name: str,
    assessments: list[RequirementAssessment],
    use_llm: bool = True,
    language: str = "en",
) -> ComplianceReportSummary:
    language = normalize_summary_language(language)
    if not use_llm:
        return build_deterministic_summary(
            customer_name=customer_name,
            project_name=project_name,
            assessments=assessments,
            language=language,
        )

    counts = Counter(a.final_status for a in assessments)
    language_instruction = (
        "Write the whole narrative and all list items in Arabic. Keep the compliance status labels "
        "YES, PARTIALLY, and NO exactly in English."
        if language == "ar"
        else "Write the whole narrative and all list items in English."
    )
    prompt = (
        "You are helping a technical sales team understand a generated compliance sheet.\n"
        "Use only the assessment data below. Do not invent product capabilities, certifications, "
        "implementation commitments, page references, or future roadmap claims.\n\n"
        f"Customer: {customer_name}\n"
        f"Project: {project_name}\n"
        f"Output language: {'Arabic' if language == 'ar' else 'English'}\n"
        f"Status counts: YES={counts['YES']} PARTIALLY={counts['PARTIALLY']} NO={counts['NO']} "
        f"TOTAL={len(assessments)}\n\n"
        f"{language_instruction}\n"
        "Write a concise but practical sales-facing summary. Keep overall_summary under 120 words. "
        "Keep each list to 3-6 short items. Explain why statuses are what they are, what is applicable, "
        "what is not documented, obstacles, pros, cons, and next steps.\n\n"
        "Requirement assessments:\n"
        f"{_compact_assessment_lines(assessments)}"
    )
    structured = with_structured_output(llm, ComplianceReportSummary)
    try:
        return invoke_with_quota_pacing(lambda: structured.invoke(prompt))
    except Exception as exc:
        logger.warning("AI compliance summary failed; using deterministic fallback: %s", exc)
        return build_deterministic_summary(
            customer_name=customer_name,
            project_name=project_name,
            assessments=assessments,
            language=language,
        )
