export const API = import.meta.env.VITE_API_URL || '/api'

export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API}${path}`, {
    credentials: 'include',
    ...init,
    headers: init?.body instanceof FormData ? init.headers : { 'Content-Type': 'application/json', ...(init?.headers || {}) },
  })
  const data = await response.json().catch(() => ({}))
  if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'Request failed')
  return data as T
}

export type CompanyTier = {
  id: string; tier_number: number; label: string; short_label: string; basis?: string; confidence?: number
  readiness_threshold?: number; fit_band?: 'ready_now' | 'target_next' | 'stretch' | string; fit_label?: string
  rationale?: string; interview_bar?: string
}
export type CompanyTierStatus = 'proven' | 'best_fit_now' | 'target_next' | 'stretch'
export type CompanyTierRecommendation = {
  target_role?: string; market?: string; effective_score?: number; recommended_tier_id?: string; next_unlock_tier_id?: string
  summary?: string
  tiers: {
    id: string; tier_number: number; label: string; short_label: string; status: CompanyTierStatus | string; status_label: string
    readiness_threshold: number; candidate_score: number; example_companies: string[]; matched_past_employers: string[]
    why_it_fits: string; unlock_requirements: string[]; interview_process: string
  }[]
}
export type AgentRun = {
  id: string; agent: string; task: string; status: string; provider: string; model: string
  confidence: number; error?: string; started_at?: string; completed_at?: string
}

export function tierNumberOf(tier?: Pick<CompanyTier, 'tier_number' | 'id'> | null): number {
  if (!tier) return 5
  if (typeof tier.tier_number === 'number') return tier.tier_number
  const match = /tier_(\d)/.exec(tier.id || '')
  return match ? Number(match[1]) : 5
}

export type ApplicationEvent = {
  id: string; from_status: string; to_status: string; source: string; message: string; created_at: string
}
export type TrackedApplication = {
  id: string; opportunity_id?: string; title: string; company: string; location: string; url: string
  status: string; match_score: number; document_id?: string; payload?: Record<string, unknown>; events: ApplicationEvent[]; updated_at: string
}
export type NextAction = {
  id: string; application_id?: string; kind: string; title: string; detail: string; priority: number
  impact: string; confidence: number; due_at?: string; evidence: Record<string, unknown>
}
export type Approval = {
  id: string; action_type: string; target_type: string; target_id: string; summary: string
  payload: Record<string, unknown>; status: string; expires_at?: string
}
export type Interview = {
  id: string; application_id?: string; mode: string; language: 'en' | 'ar'; status: string
  plan: { summary?: string; questions?: string[]; candidate_questions?: string[]; source_note?: string; confidence?: number }
  turns: { id: string; sequence: number; question: string; answer: string; evaluation: InterviewEvaluation }[]
  created_at: string
}
export type InterviewEvaluation = {
  scores: Record<string, number>; strengths: string[]; improvements: string[]; improved_outline: string[]
  delivery?: { word_count?: number; words_per_minute?: number | null; filler_word_count?: number }
  safety_note?: string
}
export type Offer = {
  id: string; application_id?: string; company: string; title: string; currency: string; pay_period: string
  base_salary?: number; bonus?: number; status: string; details: Record<string, unknown>; company_tier?: CompanyTier | null
  components: { id: string; kind: string; label: string; value: string; monetary_value?: number }[]
  created_at: string
}

export type RequirementEvidence = {
  skill_key: string; label: string; level: string; weight: number
  evidence?: Record<string, unknown>
}
export type Readiness = {
  configured: boolean; id?: string; version?: number
  target_role?: { id: string; title: string; domain: string; level: string; location: string; country: string }
  scores?: { role_readiness: number; evidence_strength: number; cv_representation: number }
  track?: 'apply_now' | 'apply_while_improving' | 'development'
  covered_requirements?: RequirementEvidence[]; missing_requirements?: RequirementEvidence[]; hard_gaps?: RequirementEvidence[]
  explanation?: string; score_note?: string; created_at?: string
  company_tiers?: CompanyTierRecommendation | null
}
export type DevelopmentTask = {
  id: string; plan_id: string; skill_key: string; task_type: string; title: string; detail: string
  priority: number; status: string; dependencies: string[]; deliverable: string; assessment_method: string
  readiness_impact: number; market_evidence: { sample_size?: number; frequency?: number; importance?: number; hard_requirement?: boolean; examples?: unknown[] }
  unlocks: string[]; due_at?: string; completed_at?: string; created_at: string
}
export type DevelopmentPlan = {
  configured: boolean; id?: string; version?: number; status?: string; summary?: string
  rationale?: Record<string, unknown>; items: DevelopmentTask[]
  milestones: { id: string; sequence: number; kind: string; title: string; description: string; status: string }[]
  updated_at?: string
}
export type LearningOpportunity = {
  id: string; provider: string; title: string; url: string; source_type: string; opportunity_type: string
  status: string; requirements: string[]; skill_tags: string[]; cost: string; location: string; deadline?: string
  relevance: number; eligibility_readiness: number; verified_at?: string; expired: boolean; recommendable: boolean; verification_note: string
  already_in_cv?: boolean
}
export type SkillAssessment = {
  id: string; task_id: string; skill_key: string; assessment_type: string; status: string; outcome: string
  rubric: Record<string, number>; scores: Record<string, number>; confidence: number
  questions?: unknown[]
  turns: { id: string; sequence: number; question_type: string; question: string; answer: string; evaluation: { scores?: Record<string, number>; improvements?: string[] } }[]
}
