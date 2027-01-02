/**
 * API shapes for /api/v1 (docs/phase-0/DESIGN.md §10, docs/phase-1/DESIGN.md §11).
 * The backend is the source of truth; these types only describe what the UI
 * reads. Status fields are typed as the values known today, but every label
 * helper falls back to the raw value, so a new backend state never breaks a page.
 * Money arrives as decimal strings (e.g. "0.25000000") and is never parsed into
 * a binary float.
 */

export type BusinessUnitCode = 'STOCK_VIDEO' | 'CLIENT_SERVICES' | 'KOPI_RETAIL';

export const TASK_STATUSES = [
  'DRAFT',
  'QUEUED',
  'ASSIGNED',
  'IN_PROGRESS',
  'WAITING_APPROVAL',
  'BLOCKED',
  'COMPLETED',
  'FAILED',
  'CANCELLED',
] as const;

export type TaskStatus = (typeof TASK_STATUSES)[number];

export type ScopeType = 'GLOBAL' | 'BUSINESS_UNIT';

export interface FieldError {
  field: string;
  code: string;
}

export interface ErrorResponse {
  code: string;
  message: string;
  request_id: string;
  field_errors?: FieldError[];
  details?: Record<string, string[]>;
}

export interface RoleGrant {
  grant_id: string;
  role: string;
  role_name: string;
  scope_type: ScopeType;
  business_unit_id: string | null;
}

export interface MeBusinessUnit {
  id: string;
  code: BusinessUnitCode | string;
  name: string;
  permissions: string[];
}

export interface Me {
  user: {
    id: string;
    email: string;
    display_name: string;
    status: string;
  };
  session: {
    id: string;
    mfa_authenticated: boolean;
    auth_time: string;
    expires_at: string;
    idle_expires_at: string;
  };
  csrf_token: string;
  /** False: every request to the AI is refused. */
  ai_installed: boolean;
  roles: RoleGrant[];
  global_permissions: string[];
  business_units: MeBusinessUnit[];
}

export interface Page<T> {
  items: T[];
  next_cursor: string | null;
}

export type TaskCounts = Partial<Record<TaskStatus, number>>;

export interface OfficeOverviewUnit {
  id: string;
  code: BusinessUnitCode | string;
  name: string;
  task_counts: TaskCounts;
  open_task_count: number;
  /** Only for a CLIENT_SERVICES unit where the reader may see at least one card. */
  client_cards?: ClientCards | null;
  /** Only for a KOPI_RETAIL unit where the reader may see at least one card. */
  kopi_cards?: KopiCards | null;
  /** Only for a KOPI_RETAIL unit whose calendar the reader sees. */
  marketing_cards?: MarketingCards | null;
}

export interface OfficeOverview {
  generated_at: string;
  business_units: OfficeOverviewUnit[];
  totals: {
    task_counts: TaskCounts;
    open_task_count: number;
  };
  agents: AgentsOverview;
}

export interface UserRef {
  id: string;
  display_name: string;
}

export interface Task {
  id: string;
  business_unit_id: string;
  title: string;
  description: string | null;
  task_type: string;
  status: TaskStatus;
  priority: number;
  requested_by: UserRef;
  due_at: string | null;
  created_at: string;
  updated_at: string;
  /** Optimistic-concurrency version; PATCH must send it back as `expected_version`. */
  version: number;
  assigned_agent_key: string | null;
  parent_task_id: string | null;
}

export interface SessionInfo {
  id: string;
  created_at: string;
  last_seen_at: string;
  expires_at: string;
  mfa_authenticated: boolean;
  ip_address: string | null;
  user_agent: string | null;
  current: boolean;
}

export interface RoleDefinition {
  code: string;
  name: string;
  description: string;
  requires_mfa: boolean;
  global_only: boolean;
  permissions: string[];
}

export type UserStatus = 'INVITED' | 'ACTIVE' | 'SUSPENDED';

export interface User {
  id: string;
  email: string;
  display_name: string;
  status: UserStatus;
  last_login_at: string | null;
  created_at: string;
  roles: RoleGrant[];
}

export type AuditOutcome = 'SUCCESS' | 'DENIED' | 'FAILED';

export interface AuditEntry {
  id: string;
  seq: number;
  occurred_at: string;
  actor_type: string;
  actor_user_id: string | null;
  business_unit_id: string | null;
  action: string;
  resource_type: string;
  resource_id: string | null;
  outcome: AuditOutcome;
  reason_code: string | null;
  request_id: string | null;
  metadata: Record<string, unknown>;
}

// ---------------------------------------------------------------------------
// Phase 1: agents, runs, approvals, notifications, activity
// ---------------------------------------------------------------------------

export type RunStatus =
  | 'RECEIVED'
  | 'PLANNING'
  | 'POLICY_CHECK'
  | 'WAITING_APPROVAL'
  | 'RUNNING'
  | 'WAITING_EXTERNAL'
  | 'VERIFYING'
  | 'COMPLETED'
  | 'REJECTED'
  | 'FAILED'
  | 'CANCELLED'
  | 'EXPIRED';

export const RUN_MODES = ['PLAN_ONLY', 'PLAN_AND_EXECUTE'] as const;
export type RunMode = (typeof RUN_MODES)[number];

export type StepStatus = 'PROPOSED' | 'PENDING' | 'SUCCEEDED' | 'FAILED' | 'DENIED' | 'SKIPPED' | 'CANCELLED';
export type PolicyDecision = 'ALLOW' | 'DENY' | 'REQUIRES_APPROVAL';
export type ApprovalStatus = 'PENDING' | 'APPROVED' | 'REJECTED' | 'EXPIRED' | 'CANCELLED' | 'CONSUMED';
export type RiskLevel = 'LOW' | 'MEDIUM' | 'HIGH' | 'CRITICAL';
export type TrustLevel = 'SYSTEM' | 'USER' | 'UNTRUSTED' | 'VERIFIED_TOOL_RESULT';
export type RosterState =
  | 'IDLE'
  | 'PLANNING'
  | 'WORKING'
  | 'WAITING_APPROVAL'
  | 'BLOCKED'
  | 'FAILED'
  | 'PAUSED'
  | 'DISABLED';

/** A JSON object whose values come from the server (and, for plans, from the model): data, never markup. */
export type JsonObject = Record<string, unknown>;

export interface AgentRun {
  id: string;
  business_unit_id: string;
  task_id: string;
  task_title: string;
  agent_key: string;
  agent_version: number;
  prompt_version: string;
  model_alias: string;
  model_id: string | null;
  mode: RunMode;
  status: RunStatus;
  requested_by: UserRef;
  plan_summary: string | null;
  result_summary: string | null;
  failure_code: string | null;
  model_calls: number;
  tool_call_count: number;
  input_tokens: number;
  output_tokens: number;
  cost_usd: string;
  can_cancel: boolean;
  created_at: string;
  updated_at: string;
  started_at: string | null;
  finished_at: string | null;
}

export interface RunStep {
  id: string;
  step_index: number;
  tool_name: string;
  tool_version: number;
  risk_level: RiskLevel;
  policy_decision: PolicyDecision;
  policy_reason: string | null;
  requires_approval: boolean;
  status: StepStatus;
  input: JsonObject;
  input_hash: string;
  output: JsonObject | null;
  error_code: string | null;
  /** Whether people used this draft; null while nobody said (and for steps that are no drafts). */
  feedback: DraftRating | null;
  can_rate: boolean;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
}

export interface RunEvent {
  seq: number;
  event_type: string;
  trust_level: TrustLevel;
  actor_type: string;
  actor_user_id: string | null;
  payload: JsonObject;
  created_at: string;
}

export interface ModelUsage {
  id: string;
  status: string;
  outcome: string | null;
  model_id: string | null;
  reserved_usd: string;
  cost_usd: string | null;
  input_tokens: number | null;
  output_tokens: number | null;
  cache_read_tokens: number | null;
  cache_write_tokens: number | null;
  stop_reason: string | null;
  created_at: string;
  settled_at: string | null;
}

export interface Approval {
  id: string;
  business_unit_id: string;
  run_id: string;
  step_id: string;
  task_id: string;
  task_title: string;
  tool_name: string;
  risk_level: RiskLevel;
  status: ApprovalStatus;
  summary: string;
  /** Exactly what will be executed; rendered as text only. */
  payload: JsonObject;
  /** SHA-256 of the canonical payload; approving sends it back unchanged. */
  payload_hash: string;
  requested_by: UserRef;
  requested_at: string;
  expires_at: string;
  decided_by: UserRef | null;
  decided_at: string | null;
  decision_reason: string | null;
  requires_step_up: boolean;
  self_approval: boolean;
  /** The server's answer to "may the current user decide this?" (the API checks again on submit). */
  can_decide: boolean;
}

/** A part of a Knowledge Base document the model was shown, named as it was then. */
export interface RunDocument {
  document_id: string;
  version_id: string;
  version: number;
  title: string;
  heading: string;
}

export interface AgentRunDetail {
  run: AgentRun;
  steps: RunStep[];
  approvals: Approval[];
  events: RunEvent[];
  usage: ModelUsage[];
  documents: RunDocument[];
}

export interface ToolInfo {
  name: string;
  description: string;
  risk_level: RiskLevel;
  requires_approval: boolean;
  permission: string;
  version: number;
}

export interface AgentInfo {
  key: string;
  name: string;
  description: string;
  version: number;
  model_alias: string;
  model_id: string;
  prompt_version: string;
  max_turns: number;
  max_tool_calls: number;
  max_runtime_seconds: number;
  is_enabled: boolean;
  prohibited_actions: string[];
  tools: ToolInfo[];
  updated_at: string | null;
}

export interface AgentControls {
  all_runs_paused: boolean;
  reason: string | null;
  updated_at: string;
  updated_by_name: string | null;
}

export interface UnitSpend {
  business_unit_id: string;
  code: string;
  model_calls: number;
  spent_usd: string;
}

export interface AgentUsage {
  day_start: string;
  day_end: string;
  daily_budget_usd: string;
  run_budget_usd: string;
  spent_today_usd: string;
  remaining_today_usd: string;
  by_business_unit: UnitSpend[];
  /** Automatic videos have a budget of their own and are in none of the figures above. */
  videos_daily_budget_usd: string;
  videos_spent_today_usd: string;
}

export interface RosterEntry {
  key: string;
  name: string;
  enabled: boolean;
  state: RosterState;
  active_runs: number;
  waiting_approval_runs: number;
  last_run_status: RunStatus | null;
  last_run_at: string | null;
}

export interface WorkerStatus {
  alive: boolean;
  last_seen_at: string | null;
  provider: string | null;
}

export interface AgentsOverview {
  /** False while the global kill switch pauses every run. */
  enabled: boolean;
  paused_reason: string | null;
  phase: number;
  pending_approvals: number;
  roster: RosterEntry[];
  runs_by_status: Partial<Record<RunStatus, number>>;
  worker: WorkerStatus;
}

export interface ActivityItem {
  seq: number;
  run_id: string;
  task_id: string;
  task_title: string;
  agent_key: string;
  business_unit_id: string;
  event_type: string;
  trust_level: TrustLevel;
  actor_type: string;
  payload: JsonObject;
  created_at: string;
}

export interface AppNotification {
  id: string;
  business_unit_id: string;
  kind: string;
  title: string;
  body: string | null;
  link_path: string;
  run_id: string | null;
  approval_id: string | null;
  read_at: string | null;
  created_at: string;
}

export interface NotificationPage extends Page<AppNotification> {
  unread_count: number;
}

export interface NotificationSummary {
  unread_count: number;
  pending_approvals: number;
}

export interface MarkedCount {
  marked: number;
}

// Phase 2: Asset Library (docs/phase-2/DESIGN.md §5). Sizes are byte counts; durations are seconds.

export const MEDIA_KINDS = ['VIDEO', 'IMAGE', 'AUDIO'] as const;
/** What a person can upload. */
export type MediaKind = (typeof MEDIA_KINDS)[number];
/** Render outputs are made by the Creative Studio, never uploaded. */
export type AssetKind = MediaKind | 'RENDER_OUTPUT';

export const ASSET_STATUSES = ['PROCESSING', 'READY', 'QUARANTINED', 'REJECTED'] as const;
export type AssetStatus = (typeof ASSET_STATUSES)[number];

export type AssetSource = 'OWN' | 'CLIENT_PROVIDED' | 'LICENSED' | 'AI_GENERATED' | 'RENDERED';
export type RightsStatus = 'UNCONFIRMED' | 'CONFIRMED' | 'REVOKED';
export type AssetWarning = 'HDR_SOURCE' | 'DATA_STREAMS_IGNORED';

/**
 * A signed URL for one file, valid until `expires_at` (5 minutes). Whoever holds it can fetch the file:
 * use it at once (an <img>/<video> src or a download) and never store, log or share it.
 */
export interface SignedUrl {
  url: string;
  expires_at: string;
  /** The same lifetime counted from signing: measure it with this browser's clock, from the request. */
  expires_in_seconds: number;
}

export interface AssetVersion {
  id: string;
  version_number: number;
  /** PENDING, SCANNING, CLEAN, QUARANTINED or REJECTED. */
  scan_status: string;
  /** Why a version was quarantined or rejected (a fixed code such as MALWARE_DETECTED). */
  reason_code: string | null;
  mime_type: string;
  size_bytes: number;
  created_at: string;
  processed_at: string | null;
  duration_seconds: number | null;
  display_width: number | null;
  display_height: number | null;
  has_audio: boolean | null;
  warnings: AssetWarning[];
}

export interface Asset {
  id: string;
  business_unit_id: string;
  kind: AssetKind;
  title: string;
  description: string | null;
  tags: string[];
  status: AssetStatus;
  source: AssetSource;
  license_note: string | null;
  rights_status: RightsStatus;
  rights_decided_by: UserRef | null;
  rights_decided_at: string | null;
  rights_note: string | null;
  bound_project_id: string | null;
  original_filename: string | null;
  created_by: UserRef | null;
  created_at: string;
  updated_at: string;
  archived_at: string | null;
  /** Optimistic-concurrency version; edits and rights decisions send it back as `expected_version`. */
  version: number;
  latest_version: AssetVersion | null;
  thumbnail: SignedUrl | null;
}

/** A declared upload: PUT the file to `upload_url` with exactly `headers`, then complete it. */
export interface UploadIntent {
  id: string;
  business_unit_id: string;
  kind: MediaKind;
  status: string;
  filename: string;
  mime_type: string;
  size_bytes: number;
  upload_url: string;
  method: 'PUT';
  headers: Record<string, string>;
  upload_url_expires_at: string;
  expires_at: string;
  created_at: string;
}

// Phase 2: Creative Studio (docs/phase-2/DESIGN.md §5.2–§5.3). Seconds unless a name ends in _ms.

export const PROJECT_STATUSES = [
  'DRAFT',
  'BRIEF_APPROVED',
  'PLANNED',
  'GENERATING',
  'EDITING',
  'QA',
  'REVIEW',
  'APPROVED',
  'DELIVERED',
] as const;
export type ProjectStatus = (typeof PROJECT_STATUSES)[number];

export const RENDER_PROFILES = ['landscape_1080p', 'vertical_1080p', 'square_1080'] as const;
export type RenderProfile = (typeof RENDER_PROFILES)[number];

export interface CreativeProject {
  id: string;
  business_unit_id: string;
  title: string;
  description: string | null;
  status: ProjectStatus | string;
  task_id: string | null;
  revision_round: number;
  approved_brief_id: string | null;
  approved_version_id: string | null;
  output_asset_id: string | null;
  created_by: UserRef;
  created_at: string;
  updated_at: string;
  /** Optimistic-concurrency version; a title or description edit sends it back as `expected_version`. */
  version: number;
}

export interface SelectedAsset {
  asset: Asset;
  added_by: UserRef;
  added_at: string;
}

export interface Brief {
  id: string;
  project_id: string;
  version_number: number;
  objective: string;
  audience: string;
  key_messages: string[];
  target_duration_seconds: number;
  profile: RenderProfile | string;
  style_notes: string | null;
  /** DRAFT or APPROVED. */
  status: string;
  created_by: UserRef;
  /** Set when an agent run wrote this version (`draft_creative_brief`). */
  created_by_run_id: string | null;
  created_at: string;
  approved_by: UserRef | null;
  approved_at: string | null;
}

export interface BriefApproval {
  brief: Brief;
  project: CreativeProject;
}

export const TEXT_POSITIONS = ['TOP', 'CENTER', 'BOTTOM'] as const;
export type TextPosition = (typeof TEXT_POSITIONS)[number];
export const TEXT_SIZES = ['S', 'M', 'L'] as const;
export type TextSize = (typeof TEXT_SIZES)[number];

export interface TextOverlay {
  content: string;
  position: TextPosition;
  size: TextSize;
}

/** One scene of a storyboard: a whole or trimmed clip, or a still image shown for `duration_s`. */
export interface Scene {
  asset_version_id: string;
  kind: 'VIDEO' | 'IMAGE';
  in_s?: number | null;
  out_s?: number | null;
  duration_s?: number | null;
  fit: 'FIT' | 'FILL';
  keep_audio: boolean;
  audio_volume: number;
  transition: 'CUT' | 'CROSSFADE';
  transition_s: number;
  text?: TextOverlay | null;
}

export interface Music {
  asset_version_id: string;
  volume: number;
  fade_in_s: number;
  fade_out_s: number;
}

/** What the API accepts as a storyboard (`StoryboardSpec`, no other keys). */
export interface StoryboardSpec {
  profile: RenderProfile;
  scenes: Scene[];
  music?: Music | null;
}

export interface Storyboard {
  id: string;
  project_id: string;
  version_number: number;
  profile: RenderProfile | string;
  /** Null: stored under earlier rules and no longer readable; listed, but neither opened nor rendered. */
  spec: StoryboardSpec | null;
  spec_hash: string;
  total_duration_seconds: number;
  created_by: UserRef;
  created_by_run_id: string | null;
  created_at: string;
}

export interface StoryboardCreated {
  project: CreativeProject;
  storyboard: Storyboard;
}

export const RENDER_STATUSES = ['QUEUED', 'RENDERING', 'QA', 'SUCCEEDED', 'QA_FAILED', 'FAILED'] as const;
export type RenderStatus = (typeof RENDER_STATUSES)[number];

export interface QaFormat {
  container: string;
  video_streams: number;
  audio_streams: number;
  other_streams: number;
  video_codec: string | null;
  video_profile: string | null;
  pixel_format: string | null;
  width: number | null;
  height: number | null;
  square_pixels: boolean;
  frame_rate: string | null;
  nominal_frame_rate: string | null;
  audio_codec: string | null;
  sample_rate: number | null;
  channels: number | null;
}

/** The QA report of a render (DESIGN §8): fixed codes and measures, written by the sandbox, checked again. */
export interface QaReport {
  expected_duration_ms: number;
  still_ms: number;
  duration_ms?: number | null;
  failures?: string[];
  warnings?: string[];
  boxes?: string[];
  format?: QaFormat | null;
  analysis?: { black_ms: number; frozen_ms: number; loudness_lufs: number } | null;
}

export interface RenderJob {
  id: string;
  project_id: string;
  storyboard_id: string;
  storyboard_version: number;
  profile: RenderProfile | string;
  status: RenderStatus | string;
  failure_code: string | null;
  qa_report: QaReport | null;
  output_version_id: string | null;
  output_version_number: number | null;
  requested_by: UserRef;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  updated_at: string;
}

export interface RenderRequested {
  project: CreativeProject;
  render: RenderJob;
}

/** One version of a project's output: what one successful render made. */
export interface Version {
  id: string;
  project_id: string;
  asset_id: string;
  version_number: number;
  render_id: string;
  storyboard_id: string;
  storyboard_version: number;
  profile: RenderProfile | string;
  size_bytes: number;
  duration_seconds: number | null;
  display_width: number | null;
  display_height: number | null;
  has_audio: boolean | null;
  approved: boolean;
  /** The output asset's current version: the newest render. */
  latest: boolean;
  requested_by: UserRef;
  created_at: string;
  thumbnail?: SignedUrl | null;
}

/** An input of a version: rights and archive state as they are now, source and licence note as rendered. */
export interface VersionInput {
  asset_id: string;
  asset_title: string;
  version_id: string;
  version_number: number;
  kind: MediaKind;
  source: AssetSource;
  license_note: string | null;
  rights_status: RightsStatus;
  archived: boolean;
}

export interface VersionDetail extends Version {
  qa_report: QaReport | null;
  tool_versions: Record<string, string>;
  scanner_engine: string | null;
  scanner_signatures: string | null;
  scanner_signature_date: string | null;
  inputs: VersionInput[];
  /** Active delivery links to other versions that approving this one would revoke. */
  active_links_to_supersede: number;
}

/** A comment on a version: at a moment of it (seconds, to the hundredth), or on the whole of it. */
export interface VersionComment {
  id: string;
  project_id: string;
  version_id: string;
  at_seconds: number | null;
  body: string;
  author: UserRef;
  created_at: string;
}

export const REVIEW_DECISIONS = ['APPROVE', 'REQUEST_CHANGES'] as const;
export type ReviewDecisionKind = (typeof REVIEW_DECISIONS)[number];

/** A review decision on the latest version of a project in review. */
export interface ReviewDecision {
  id: string;
  project_id: string;
  version_id: string;
  version_number: number;
  decision: ReviewDecisionKind | string;
  note: string | null;
  /** The revision round the version was made in. */
  revision_round: number;
  decided_by: UserRef;
  created_at: string;
}

export interface DecisionResult {
  decision: ReviewDecision;
  project: CreativeProject;
  /** Active delivery links to other versions that the approval revoked. */
  superseded_links: number;
}

/** An approved or delivered project opened again for another revision round. */
export interface Reopening {
  id: string;
  project_id: string;
  from_status: 'APPROVED' | 'DELIVERED' | string;
  approved_version_id: string;
  approved_version_number: number;
  reason: string;
  revision_round: number;
  reopened_by: UserRef;
  created_at: string;
}

export interface ReopenResult {
  project: CreativeProject;
  reopening: Reopening;
}

export const DELIVERY_LINK_STATES = ['ACTIVE', 'EXPIRED', 'USED_UP', 'LOCKED', 'REVOKED'] as const;
export type DeliveryLinkState = (typeof DELIVERY_LINK_STATES)[number];

/** A delivery link as staff see it: never its secret or URL, which are shown once when it is made. */
export interface DeliveryLink {
  id: string;
  project_id: string;
  version_id: string;
  version_number: number;
  label: string | null;
  state: DeliveryLinkState | string;
  /** For an ACTIVE link, what refuses every download now beyond the link itself (the redeem's own checks). */
  blocked_reason:
    | 'VERSION_NOT_APPROVED'
    | 'FILE_NOT_READY'
    | 'RIGHTS_NOT_CONFIRMED'
    | 'PAYMENT_REQUIRED'
    | 'PROJECT_CANCELLED'
    | string
    | null;
  expires_at: string;
  max_downloads: number;
  download_count: number;
  failed_attempts: number;
  locked_at: string | null;
  revoked_at: string | null;
  revoke_reason: 'MANUAL' | 'SUPERSEDED' | 'PROJECT_CANCELLED' | string | null;
  revoked_by: UserRef | null;
  last_redeemed_at: string | null;
  created_by: UserRef;
  created_at: string;
}

export interface DeliveryCreated {
  link: DeliveryLink;
  /** `<origin>/d/<link id>#<secret>`: shown once, the API keeps only a hash of the secret. */
  url: string;
  project: CreativeProject;
}

/** A redeemed link: a 5-minute signed `attachment` URL for the approved version. */
export interface Redeemed {
  url: string;
  filename: string;
  expires_at: string;
  expires_in_seconds: number;
}

// Phase 3: Stock Video Business (docs/phase-3/DESIGN.md sections 5 and 11; api/openapi.v1.json Stock* schemas).

export const STOCK_PLATFORM_KEYS = ['adobe_stock', 'shutterstock'] as const;
export type StockPlatformKey = (typeof STOCK_PLATFORM_KEYS)[number];

export const IDEA_STATUSES = ['PROPOSED', 'ACCEPTED', 'IN_PRODUCTION', 'DONE', 'DISCARDED'] as const;
export type IdeaStatus = (typeof IDEA_STATUSES)[number];

/** Automatic video (docs/phase-7/DESIGN.md section 11). Amounts are USD decimals as text. */
export const VIDEO_PURPOSES = ['SOCIAL', 'STOCK'] as const;
export type VideoPurpose = (typeof VIDEO_PURPOSES)[number];
export type VideoFormat = 'vertical' | 'landscape' | 'square';

export interface StockVideoScene {
  position: number;
  state: 'WAITING' | 'WRITING' | 'WRITTEN' | string;
  description: string;
  seconds: number;
  /** Against the version it revises: TETAP (copied), UBAH, TAMBAH. */
  action: string;
  source_position: number | null;
}

export interface StockVideoNote {
  scene: number;
  note: string;
  /** Null: the AI's look at the pictures said it, not a check in code. */
  code: string | null;
}

export interface StockVideoVersion {
  id: string;
  number: number;
  base_number: number | null;
  instruction: string | null;
  instruction_scene: number | null;
  status: string;
  failure_code: string | null;
  failure_message: string | null;
  can_cancel: boolean;
  can_retry: boolean;
  can_revise: boolean;
  can_finalize: boolean;
  /** Its file was removed to save room; drawing it again costs no AI. */
  can_redraw: boolean;
  file_removed: boolean;
  /** The drawing program that made it; another one may draw a little differently. */
  renderer: string | null;
  /** Made by the simulator: free, and not from the script. */
  simulated: boolean;
  scenes: StockVideoScene[];
  notes: StockVideoNote[];
  review: 'PENDING' | 'DONE' | 'SKIPPED' | 'NOT_NEEDED' | string;
  /** What of the script did not fit. */
  omitted: string | null;
  cost_usd: string;
  /** What it may cost altogether. */
  limit_usd: string;
  /** It stopped for its limit, and up to here the Owner may raise that. */
  may_reach_usd: string | null;
  duration_seconds: number | null;
  size_bytes: number | null;
  requested_by: UserRef;
  created_at: string;
  finished_at: string | null;
}

/** A version that became final: its file is an asset of the library (watch, download, rights). */
export interface StockVideoFinal {
  id: string;
  version_id: string;
  version_number: number;
  /** Never a stock item and never published. */
  simulated: boolean;
  status: 'WORKING' | 'DONE' | 'FAILED' | string;
  failure_code: string | null;
  failure_message: string | null;
  asset_id: string | null;
  asset_version_id: string | null;
  asset_row_version: number | null;
  rights_status: RightsStatus | null;
  archived: boolean;
  stock_item_id: string | null;
  music_asset_id: string | null;
  music_title: string | null;
  requested_by: UserRef;
  created_at: string;
  finished_at: string | null;
}

export interface StockVideo {
  id: string;
  business_unit_id: string;
  /** From the AI's plan; null until there is one. */
  title: string | null;
  script: string;
  purpose: VideoPurpose | string;
  format: VideoFormat | string;
  seconds: number | null;
  status: 'WORKING' | 'REVIEW' | 'FINALIZING' | 'FINAL' | string;
  ai_paused: boolean;
  can_reopen: boolean;
  created_by: UserRef;
  created_at: string;
  updated_at: string;
  /** Newest first. */
  finals: StockVideoFinal[];
  /** Newest first. */
  versions: StockVideoVersion[];
}

export interface StockVideoItem {
  id: string;
  business_unit_id: string;
  title: string | null;
  purpose: VideoPurpose | string;
  format: VideoFormat | string;
  status: string;
  created_by: UserRef;
  created_at: string;
  updated_at: string;
  latest: { id: string; number: number; status: string; failure_code: string | null };
}

export interface StockVideoEstimate {
  low_usd: string;
  high_usd: string;
  basis: 'TABLE' | 'AVERAGE' | 'SIMULATED' | string;
  version_limit_usd: string;
  daily_limit_usd: string;
  spent_today_usd: string;
}

/**
 * Publishing by hand on a social media account (docs/phase-7/DESIGN.md section 5.8, docs/phase-8/DESIGN.md section 5;
 * api/openapi.v1.json Publication*).
 */
export const SOCIAL_PLATFORMS = ['instagram', 'tiktok', 'facebook'] as const;
export type SocialPlatform = (typeof SOCIAL_PLATFORMS)[number];
export const PUBLICATION_STATUSES = ['WAITING', 'APPROVED', 'PUBLISHED', 'DECLINED', 'WITHDRAWN', 'REMOVED'] as const;
export type PublicationStatus = (typeof PUBLICATION_STATUSES)[number];
export const VISIBILITIES = ['PUBLIC', 'PRIVATE'] as const;
export type Visibility = (typeof VISIBILITIES)[number];

/** One file of a publication, in the order they are shown. */
export interface OutFile {
  position: number;
  asset_id: string;
  asset_version_id: string;
  title: string;
  kind: 'VIDEO' | 'PHOTO' | string;
  /** Of a photo: the copy that goes out, not what was uploaded. */
  width: number | null;
  height: number | null;
  blocks: string[];
}

export interface Publication {
  id: string;
  business_unit_id: string;
  /** The post of the calendar it was made from. */
  social_post_id: string | null;
  /** Of the post, or of the video when there is none. */
  title: string;
  asset_id: string;
  asset_version_id: string;
  asset_title: string;
  /** One video, or 1 to 10 photos. */
  files: OutFile[];
  platform: SocialPlatform | string;
  account_name: string;
  caption: string;
  hashtags: string[];
  /** Caption and hashtags as they are pasted. */
  post_text: string;
  visibility: Visibility | string;
  /** The platform's label for AI content has to be switched on. */
  ai_label: boolean;
  /** Prices in the text that came from the price list when it was asked for. */
  prices: { code: string; amount: string }[];
  /** Somebody promised that no customer is in it without their consent. */
  people_confirmed: boolean;
  status: PublicationStatus | string;
  payload_hash: string;
  requested_by: UserRef;
  approved_by: UserRef | null;
  approved_at: string | null;
  published_at: string | null;
  post_url: string | null;
  /** Why it may not be published now. */
  blocks: string[];
  /** It is online although it may not be. */
  needs_takedown: boolean;
  created_at: string;
  updated_at: string;
  version: number;
}

export interface PublicationTransition {
  from_status: string | null;
  to_status: string;
  by: UserRef;
  note: string | null;
  /** The address as it was recorded in this step. */
  post_url: string | null;
  at: string;
}

/** Words to read twice before it goes online; nothing is refused for them. */
export interface Claim {
  kind: 'HEALTH' | 'SUPERLATIVE' | 'CERTIFIED' | 'OFFER' | string;
  words: string[];
}

export interface PublicationDetail extends Publication {
  /** This file already went to this account. */
  published_before: boolean;
  claims: Claim[];
  transitions: PublicationTransition[];
}

/** What a person has to know before they write the text. */
export interface PublicationCheck {
  asset_version_id: string | null;
  ai_label: boolean;
  blocks: string[];
  /** The version of an automatic video whose script a text can be drafted from. */
  caption_version_id: string | null;
  published: { platform: string; account_name: string; published_at: string; post_url: string }[];
}

/** The content calendar (docs/phase-8/DESIGN.md sections 4 and 9; api/openapi.v1.json Post*). */
export type PostState = 'IDEA' | 'DRAFT' | 'WAITING' | 'APPROVED' | 'PUBLISHED' | 'REMOVED' | 'DISCARDED';
export const POST_LISTS = ['OPEN', 'IDEAS', 'UNDATED', 'MISSED', 'WAITING', 'APPROVED', 'ONLINE', 'ONLINE_THIS_WEEK', 'DISCARDED'] as const;
export type PostListName = (typeof POST_LISTS)[number];

export interface PostRow {
  id: string;
  business_unit_id: string;
  /** Read from its publication; a declined one is a draft again. */
  state: PostState | string;
  /** It should be online by now and is not. */
  missed: boolean;
  title: string;
  /** The note of an idea, which is what it is chosen by; null for others. */
  idea: string | null;
  platform: SocialPlatform | string | null;
  account_name: string | null;
  planned_at: string | null;
  file_count: number;
  kind: 'VIDEO' | 'PHOTO' | string | null;
  publication_id: string | null;
  post_url: string | null;
  /** It was sent, and may not go online as it is. */
  blocked: boolean;
  /** It is online and may not be. */
  needs_takedown: boolean;
  updated_at: string;
  version: number;
}

export interface PostCalendar {
  items: PostRow[];
  truncated: boolean;
  /** Of all time, not only of the days asked for. */
  missed: number;
  undated: number;
}

export interface PostFile extends OutFile {
  /** The copy that goes out. Choosing the file again asks for a new one. */
  copy_status: 'QUEUED' | 'READY' | 'FAILED' | string | null;
  /** Why it failed. */
  copy_error: string | null;
  /** The library has a newer file. */
  outdated: boolean;
}

export interface PostPublication {
  id: string;
  status: PublicationStatus | string;
  requested_by: UserRef;
  requested_at: string;
  published_at: string | null;
  post_url: string | null;
  blocked: boolean;
  needs_takedown: boolean;
  /** What was written with its last move. */
  note: string | null;
}

export interface Post {
  id: string;
  business_unit_id: string;
  state: PostState | string;
  missed: boolean;
  title: string;
  note: string | null;
  platform: SocialPlatform | string | null;
  account_name: string | null;
  planned_at: string | null;
  product: { id: string; code: string; name: string } | null;
  /** As it was written, with its price tags. */
  caption: string;
  hashtags: string[];
  visibility: Visibility | string;
  /** As it would go online now, with the prices of today. */
  text: string | null;
  /** Why it cannot go online as it is. */
  text_problem: string | null;
  /** Rupiah in the price list now; null when there is none. */
  prices: { code: string; amount: string | null }[];
  files: PostFile[];
  copied_from_id: string | null;
  campaign: { id: string; name: string } | null;
  /** How it did, as people read it on the platform; the newest first. */
  metrics: Reading[];
  /** Every time it was sent, the newest first. */
  publications: PostPublication[];
  /** An agent drafted it, for the person who asked for the run. */
  written_by_ai: boolean;
  agent_run_id: string | null;
  claims: Claim[];
  created_by: UserRef;
  updated_by: UserRef;
  created_at: string;
  updated_at: string;
  version: number;
}

/** How the coffee shop speaks (docs/phase-8/DESIGN.md section 6); an old version never changes. */
export interface BrandVoiceVersion {
  id: string;
  version: number;
  text: string;
  written_by: UserRef;
  written_at: string;
}

export interface BrandVoice {
  current: BrandVoiceVersion | null;
  /** The newest first. */
  history: BrandVoiceVersion[];
  truncated: boolean;
}

/** As the platform showed them; null is unknown, not zero. */
export interface PostNumbers {
  views: number | null;
  likes: number | null;
  comments: number | null;
  shares: number | null;
  clicks: number | null;
}

export interface Reading extends PostNumbers {
  /** The day in WIB. */
  read_on: string;
  recorded_by: UserRef;
  recorded_at: string;
}

export interface MarketingCards {
  missed: number;
  waiting: number;
  online_this_week: number;
}

export interface CampaignRow {
  id: string;
  business_unit_id: string;
  name: string;
  goal: string;
  starts_on: string;
  ends_on: string;
  /** By today's date in WIB. */
  phase: 'UPCOMING' | 'RUNNING' | 'ENDED' | string;
  archived: boolean;
  /** Null for who does not read marketing. */
  post_count: number | null;
  /** Rupiah; null when none was planned, or it may not be known. */
  planned_cost: string | null;
  /** Rupiah; null for who may not know what campaigns cost. */
  spent: string | null;
  /** Rupiah that wait for the Owner and are not in `spent`; null like it. */
  waiting: string | null;
  version: number;
}

export interface CampaignPromo {
  id: string;
  channel_name: string;
  promo_percent: number;
  starts_on: string;
  ends_on: string;
  ended: boolean;
}

export interface Campaign extends CampaignRow {
  promo: CampaignPromo | null;
  /** Null for who does not read marketing, as the numbers. */
  posts: (PostRow & { numbers: PostNumbers | null })[] | null;
  posts_truncated: boolean;
  /** `posts_counted`: of how many posts each sum is. */
  numbers: (PostNumbers & { posts_online: number; posts_with_numbers: number; posts_counted: Record<keyof PostNumbers, number> }) | null;
  /** All sales of these days; null before the first one and for who reads no sales report. */
  sales: { from: string; to: string; order_count: number; net: string } | null;
  created_by: UserRef;
  updated_by: UserRef;
  created_at: string;
  updated_at: string;
}

export const CAMPAIGN_COST_KINDS = ['IKLAN', 'JASA', 'BAHAN', 'LAIN_LAIN'] as const;
export type CampaignCostKind = (typeof CAMPAIGN_COST_KINDS)[number];

export interface CampaignCost {
  id: string;
  campaign_id: string;
  kind: CampaignCostKind | string;
  spent_on: string;
  /** Rupiah. */
  amount: string;
  /** Only what is BOOKED counts; WAITING needs the Owner. */
  status: ExpenseStatus | string;
  approval_required: boolean;
  note: string | null;
  recorded_by: UserRef;
  recorded_at: string;
  /** It was taken back and does not count. */
  reversal: { by: UserRef; at: string; reason: string } | null;
}

export interface CampaignCosts {
  items: CampaignCost[];
  truncated: boolean;
  spent: string;
  waiting: string;
  planned_cost: string | null;
}

export interface VideoCaption {
  id: string;
  version_id: string;
  platform: SocialPlatform | string;
  status: 'PENDING' | 'RUNNING' | 'DONE' | 'FAILED' | string;
  caption: string | null;
  hashtags: string[];
  error_code: string | null;
  error: string | null;
  created_at: string;
}

export const IDEA_PRIORITIES = ['LOW', 'MEDIUM', 'HIGH'] as const;
export type IdeaPriority = (typeof IDEA_PRIORITIES)[number];

export interface StockIdea {
  id: string;
  business_unit_id: string;
  title: string;
  concept: string;
  shot_notes: string | null;
  keywords_seed: string[];
  target_platforms: Array<StockPlatformKey | string>;
  priority: IdeaPriority | string;
  status: IdeaStatus | string;
  /** HUMAN or AGENT; an agent idea starts PROPOSED and a person accepts or discards it. */
  source: 'HUMAN' | 'AGENT' | string;
  rationale: string | null;
  task_id: string | null;
  created_by: UserRef | null;
  created_by_run_id: string | null;
  created_at: string;
  updated_at: string;
  version: number;
}

export const ITEM_STATUSES = ['ACTIVE', 'ARCHIVED'] as const;
export type StockItemStatus = (typeof ITEM_STATUSES)[number];

export interface StockTechnicalFacts {
  duration_seconds: number | null;
  width: number | null;
  height: number | null;
  fps: number | null;
  video_codec: string | null;
  has_audio: boolean | null;
  hdr: boolean | null;
  size_bytes: number;
  extension: string;
}

export interface StockContentFacts {
  /** NULL until a person attests them. */
  has_identifiable_people: boolean | null;
  has_identifiable_property: boolean | null;
  release_names: string[];
  content_note: string | null;
  ai_generated: boolean;
  /** True when the material says AI: a person cannot switch it off. */
  ai_generated_derived: boolean;
  ai_tool: string | null;
  updated_by: UserRef | null;
  updated_at: string | null;
}

export interface StockItem {
  id: string;
  business_unit_id: string;
  asset_id: string;
  asset_title: string;
  asset_version_id: string;
  asset_version_number: number;
  origin: 'UPLOAD' | 'RENDER' | string;
  project_id: string | null;
  idea_id: string | null;
  task_id: string | null;
  status: StockItemStatus | string;
  technical: StockTechnicalFacts;
  content: StockContentFacts;
  current_metadata_version_id: string | null;
  created_by: UserRef;
  created_at: string;
  updated_at: string;
  archived_at: string | null;
  archived_by: UserRef | null;
  version: number;
}

export type StockRightsBlock =
  | 'SOURCE_NOT_ALLOWED'
  | 'RIGHTS_NOT_CONFIRMED'
  | 'ASSET_ARCHIVED'
  | 'VERSION_NOT_APPROVED'
  | 'INPUT_SOURCE_NOT_ALLOWED'
  | 'INPUT_RIGHTS_NOT_CONFIRMED';

export interface StockTimelineEntry {
  at: string;
  event: string;
  by: UserRef | null;
  ref_id: string | null;
  params: Record<string, unknown>;
}

/** What the item earned per currency, from the OK lines of posted imports matched to its submissions. */
export interface StockItemRoyalty {
  currency: string;
  /** Decimal strings with 4 places (never parsed into a float); null when no line carries the column. */
  gross: string | null;
  withholding: string | null;
  net: string | null;
  units: number;
  lines: number;
}

export interface StockItemDetail extends StockItem {
  /** Read live from the asset library; empty when the clip may be offered. */
  rights_blocks: Array<StockRightsBlock | string>;
  timeline: StockTimelineEntry[];
  /** Null when the reader lacks stock.royalties.read in the item's unit; an empty list when nothing is posted. */
  royalties: StockItemRoyalty[] | null;
}

export interface StockMetadataVersion {
  id: string;
  business_unit_id: string;
  item_id: string;
  version_number: number;
  title: string;
  description: string;
  keywords: string[];
  categories: Record<string, string | string[]>;
  content_hash: string;
  /** PERSON or AGENT: an agent draft is never current until a person saves it as their own version. */
  author: 'PERSON' | 'AGENT' | string;
  created_by: UserRef | null;
  created_by_run_id: string | null;
  adopted_from_id: string | null;
  created_at: string;
  current: boolean;
}

export type StockCheckKind = 'AUTO' | 'ATTEST' | 'INFO';
export type StockCheckResult = 'PASS' | 'FAIL' | 'ATTEST_REQUIRED' | 'INFO';

export interface StockChecklistItem {
  code: string;
  kind: StockCheckKind | string;
  result: StockCheckResult | string;
  message_id: string;
  message: string;
  params: Record<string, unknown>;
}

export interface StockChecklist {
  platform_key: StockPlatformKey | string;
  rule_set_version: string;
  verified_at: string;
  /** True when the rule set was last checked against the marketplace's rules more than 180 days ago. */
  rules_stale: boolean;
  metadata_version_id: string | null;
  passed: boolean;
  attestations_required: string[];
  disclaimer: string;
  items: StockChecklistItem[];
}

export interface StockPlatform {
  platform_key: StockPlatformKey | string;
  enabled: boolean;
  /** False while the marketplace's official category list is unverified: it cannot be enabled. */
  enableable: boolean;
  rule_set_version: string;
  verified_at: string;
  /** The rules were checked against the official pages more than 180 days ago. */
  stale: boolean;
  updated_by: UserRef | null;
  updated_at: string | null;
}

export const SUBMISSION_STATUSES = [
  'READY_FOR_APPROVAL',
  'APPROVED_TO_SUBMIT',
  'DECLINED',
  'WITHDRAWN',
  'SUBMITTED',
  'UNDER_REVIEW',
  'ACCEPTED',
  'REJECTED',
  'REMOVED',
] as const;
export type SubmissionStatus = (typeof SUBMISSION_STATUSES)[number];

export const REJECTION_CODES = [
  'TECHNICAL_QUALITY',
  'METADATA',
  'SIMILAR_CONTENT',
  'RELEASE_MISSING',
  'IP_TRADEMARK',
  'AI_POLICY',
  'OTHER',
] as const;
export type RejectionCode = (typeof REJECTION_CODES)[number];

/** A marketplace submission (DESIGN section 5.6): the package a person asked to send, and where it stands. */
export interface StockSubmission {
  id: string;
  business_unit_id: string;
  item_id: string;
  item_title: string;
  platform_key: StockPlatformKey | string;
  status: SubmissionStatus | string;
  metadata_version_id: string;
  rule_set_version: string;
  /** `kbt_` + 12 characters + the original extension: the name the file is uploaded under. */
  package_filename: string;
  /** The item's release names at the request: what the package CSV carries. */
  release_names: string[];
  file_sha256: string;
  /** What the approver confirms; the API recomputes it from the stored data. */
  payload_hash: string;
  requested_by: UserRef;
  requested_at: string;
  approved_by: UserRef | null;
  approved_at: string | null;
  decline_reason: string | null;
  submitted_at: string | null;
  external_asset_id: string | null;
  rejection_code: RejectionCode | string | null;
  status_note: string | null;
  /** Accepted, and the rights gate refuses the clip now: take it down at the marketplace. */
  needs_takedown: boolean;
  created_at: string;
  updated_at: string;
  version: number;
}

export interface StockSubmittedMetadata {
  version_number: number;
  title: string;
  description: string;
  keywords: string[];
  categories: string[];
}

export interface StockSubmissionTransition {
  from_status: SubmissionStatus | string | null;
  to_status: SubmissionStatus | string;
  by: UserRef;
  note: string | null;
  at: string;
}

export interface StockSubmissionDetail extends StockSubmission {
  /** The attestation codes the requester checked. */
  attestations: Record<string, boolean>;
  /** The checklist as it was at the request. */
  checklist: { platform_key: string; rule_set_version: string; passed: boolean; items: StockChecklistItem[] };
  /** What the rights gate refuses now; empty when it passes. */
  rights_blocks: Array<StockRightsBlock | string>;
  metadata: StockSubmittedMetadata;
  transitions: StockSubmissionTransition[];
}

/** A 5-minute signed `attachment` URL for the package file. */
export interface StockPackageFile {
  url: string;
  filename: string;
  expires_at: string;
  expires_in_seconds: number;
}

// Royalties and reports (DESIGN sections 5.8 and 5.9; api/openapi.v1.json Royalty* and StockReport* schemas).

export const ROYALTY_FIELDS = [
  'period_date',
  'external_asset_id',
  'filename',
  'gross_amount',
  'withholding_amount',
  'net_amount',
  'currency',
  'units',
  'transaction_ref',
  'license_type',
  'title',
] as const;
export type RoyaltyField = (typeof ROYALTY_FIELDS)[number];

export const ROYALTY_CURRENCIES = ['USD', 'EUR', 'GBP', 'IDR', 'AUD', 'CAD', 'JPY', 'SGD'] as const;
export type RoyaltyCurrency = (typeof ROYALTY_CURRENCIES)[number];

export const ROYALTY_DATE_FORMATS = ['YYYY-MM-DD', 'MM/DD/YYYY', 'DD/MM/YYYY', 'YYYY-MM'] as const;
export type RoyaltyDateFormat = (typeof ROYALTY_DATE_FORMATS)[number];

export const ROYALTY_DELIMITERS = [',', ';', '\t'] as const;
export type RoyaltyDelimiter = (typeof ROYALTY_DELIMITERS)[number];

export const IMPORT_STATUSES = ['PREVIEW', 'PENDING_APPROVAL', 'POSTED', 'VOIDED', 'DISCARDED'] as const;
export type ImportStatus = (typeof IMPORT_STATUSES)[number];

export const PARSE_STATUSES = ['OK', 'ERROR', 'DUPLICATE', 'SKIPPED'] as const;
export type ParseStatus = (typeof PARSE_STATUSES)[number];

export type MatchStatus = 'MATCHED' | 'UNMATCHED' | 'MANUAL';

/** A versioned column mapping of one marketplace's report; the column names are untrusted header text. */
export interface RoyaltyMapping {
  id: string;
  business_unit_id: string;
  platform_key: StockPlatformKey | string;
  name: string;
  version_number: number;
  columns: Partial<Record<RoyaltyField, string>>;
  fixed_currency: string | null;
  date_format: RoyaltyDateFormat | string;
  decimal_separator: '.' | ',' | string;
  delimiter: RoyaltyDelimiter | string;
  created_by: UserRef;
  created_at: string;
}

export interface RoyaltyTotal {
  currency: string;
  gross: string | null;
  withholding: string | null;
  net: string | null;
}

export interface RoyaltyImport {
  id: string;
  business_unit_id: string;
  platform_key: StockPlatformKey | string;
  kind: 'CSV' | 'MANUAL';
  mapping: { id: string; name: string; version_number: number } | null;
  file_sha256: string | null;
  original_filename: string | null;
  status: ImportStatus | string;
  line_counts: Record<ParseStatus, number>;
  /** Set when posting is requested: what `approval_hash` seals, per currency. */
  totals: RoyaltyTotal[] | null;
  approval_hash: string | null;
  created_by: UserRef;
  created_at: string;
  requested_by: UserRef | null;
  requested_at: string | null;
  approved_by: UserRef | null;
  approved_at: string | null;
  rejected_by: UserRef | null;
  rejected_at: string | null;
  rejection_note: string | null;
  voided_by: UserRef | null;
  voided_at: string | null;
  void_reason: string | null;
  discarded_by: UserRef | null;
  discarded_at: string | null;
  updated_at: string;
  version: number;
  /**
   * Only on one POSTED import read on its own (null in lists and other statuses): per later posted import, its
   * lines flagged DUPLICATE only because of this import's lines — after a void they count nowhere.
   */
  dependent_duplicates: RoyaltyDependentDuplicates[] | null;
  /**
   * Only on one PREVIEW or PENDING_APPROVAL import read on its own (null elsewhere): its OK lines whose clip, day
   * and currency already have posted royalty with other amounts — maybe the same sales reported twice.
   */
  overlapping_lines: number | null;
}

export interface RoyaltyDependentDuplicates {
  import_id: string;
  original_filename: string | null;
  lines: number;
}

export interface RoyaltyLine {
  id: string;
  import_id: string;
  row_number: number;
  period_date: string | null;
  external_asset_id: string | null;
  filename: string | null;
  gross_amount: string | null;
  withholding_amount: string | null;
  net_amount: string | null;
  currency: string | null;
  units: number | null;
  transaction_ref: string | null;
  license_type: string | null;
  title: string | null;
  parse_status: ParseStatus | string;
  error_code: string | null;
  match_status: MatchStatus | string | null;
  submission_id: string | null;
}

export const REPORT_GROUPS = ['month', 'platform', 'item', 'category'] as const;
export type ReportGroup = (typeof REPORT_GROUPS)[number];

export interface StockReportRow {
  /** Item id, marketplace key, category or YYYY-MM; "" for an item without a category; null for unmatched lines. */
  key: string | null;
  label: string;
  currency: string;
  gross: string | null;
  withholding: string | null;
  net: string | null;
  units: number;
  lines: number;
}

export interface StockReport {
  business_unit_id: string;
  group_by: ReportGroup;
  from: string;
  to: string;
  rows: StockReportRow[];
}

// ---------------------------------------------------------------------------
// Phase 4: Client Video Services (docs/phase-4/DESIGN.md section 11; api/openapi.v1.json Client*, RateCard*,
// DocumentProfile* and Quote* schemas). Money is a string of whole rupiah ("1500000"), never a number.
// ---------------------------------------------------------------------------

export type ClientStatus = 'ACTIVE' | 'ARCHIVED';
export type SettingsStatus = 'DRAFT' | 'ACTIVE' | 'RETIRED';
export type ItemKind = 'PACKAGE' | 'ADDON';
export type LineUnit = 'PER_PACKAGE' | 'PER_ITEM' | 'PER_REVISION' | 'PER_10_SECONDS';
export type QuoteKind = 'BASE' | 'ADDITIONAL';
export type QuoteStatus =
  | 'DRAFT'
  | 'PENDING_APPROVAL'
  | 'APPROVED'
  | 'SENT'
  | 'ACCEPTED'
  | 'DECLINED'
  | 'REJECTED'
  | 'WITHDRAWN';
/** The status shown: EXPIRED is computed by the API for an open quote past `valid_until`, never stored. */
export type QuoteDisplayStatus = QuoteStatus | 'EXPIRED';
export type QuoteChannel = 'WHATSAPP' | 'EMAIL' | 'LAINNYA';
export type QuoteVersionState = 'CURRENT' | 'SUPERSEDED';

export interface ClientDetails {
  contact_name: string | null;
  phone: string | null;
  email: string | null;
  billing_address: string | null;
  npwp: string | null;
  note: string | null;
}

export interface Client {
  id: string;
  business_unit_id: string;
  display_name: string;
  status: ClientStatus;
  /** The personal data was erased for good; nothing can change any more. */
  erased: boolean;
  /** Null unless the reader holds clients.read in the client's unit (names-only readers). */
  details: ClientDetails | null;
  created_by: UserRef;
  created_at: string;
  updated_at: string;
  archived_at: string | null;
  version: number;
}

export interface ClientInput {
  display_name: string;
  contact_name: string | null;
  phone: string | null;
  email: string | null;
  billing_address: string | null;
  npwp: string | null;
  note: string | null;
}

export interface RateCardItem {
  id: string;
  position: number;
  code: string;
  kind: ItemKind;
  name: string;
  description: string | null;
  unit_price: string;
  currency_code: 'IDR';
  unit: LineUnit;
  base_duration_s: number | null;
  revision_allowance: number | null;
  creates_video: boolean;
}

export interface RateCardItemInput {
  code: string;
  kind: ItemKind;
  name: string;
  description: string | null;
  unit_price: string;
  unit: LineUnit;
  base_duration_s: number | null;
  revision_allowance: number | null;
  creates_video: boolean | null;
}

export interface RateCard {
  id: string;
  business_unit_id: string;
  version_number: number;
  status: SettingsStatus;
  max_discount_percent: number;
  default_dp_percent: number;
  items: RateCardItem[];
  created_by: UserRef;
  activated_by: UserRef | null;
  activated_at: string | null;
  retired_at: string | null;
  created_at: string;
  updated_at: string;
  version: number;
}

export interface DocumentProfile {
  id: string;
  business_unit_id: string;
  version_number: number;
  status: SettingsStatus;
  business_name: string;
  address: string;
  phone: string | null;
  email: string | null;
  npwp: string | null;
  bank_name: string;
  bank_account_number: string;
  bank_account_holder: string;
  created_by: UserRef;
  activated_by: UserRef | null;
  activated_at: string | null;
  retired_at: string | null;
  created_at: string;
  version: number;
}

export interface DocumentProfileInput {
  business_name: string;
  address: string;
  phone: string | null;
  email: string | null;
  npwp: string | null;
  bank_name: string;
  bank_account_number: string;
  bank_account_holder: string;
}

export interface ClientRef {
  id: string;
  display_name: string;
}

export interface ProjectRef {
  id: string;
  code: string;
}

export interface QuoteLine {
  position: number;
  item_code: string;
  item_kind: ItemKind;
  item_name: string;
  unit: LineUnit;
  unit_price: string;
  quantity: number;
  line_total: string;
  creates_video: boolean;
  revision_allowance: number | null;
  target_video: ProjectRef | null;
}

export interface QuoteBank {
  bank_name: string;
  bank_account_number: string;
  bank_account_holder: string;
}

export interface QuoteVersion {
  id: string;
  version_no: number;
  state: QuoteVersionState;
  rate_card_id: string;
  rate_card_version_number: number;
  title: string;
  scope: string | null;
  exclusions: string | null;
  client_note: string | null;
  discount_percent: number;
  dp_percent: number;
  delivery_due: string;
  valid_until: string;
  subtotal: string;
  discount_amount: string;
  total: string;
  dp_amount: string;
  final_amount: string;
  tax_mode: 'NONE';
  tax_amount: string;
  currency_code: 'IDR';
  video_count: number;
  /** Set at submission; the Owner approves exactly this. */
  payload_hash: string | null;
  submitted_by: UserRef | null;
  submitted_at: string | null;
  approved_by: UserRef | null;
  approved_at: string | null;
  has_pdf: boolean;
  /** The bank account bound at submission, printed on the PDF. */
  bank: QuoteBank | null;
  lines: QuoteLine[];
  created_by: UserRef;
  created_at: string;
}

export interface QuoteVersionSummary {
  version_no: number;
  state: QuoteVersionState;
  total: string;
  submitted_at: string | null;
  approved_at: string | null;
  has_pdf: boolean;
}

export interface Quote {
  id: string;
  business_unit_id: string;
  /** PNW/YYYY/NNNN, given at the first submission. */
  number: string | null;
  kind: QuoteKind;
  status: QuoteStatus;
  display_status: QuoteDisplayStatus;
  client: ClientRef;
  project: ProjectRef | null;
  current_version: QuoteVersion;
  /** Newest first. */
  versions: QuoteVersionSummary[];
  created_by: UserRef;
  created_at: string;
  updated_at: string;
  version: number;
}

export interface QuoteSummary {
  id: string;
  business_unit_id: string;
  number: string | null;
  kind: QuoteKind;
  status: QuoteStatus;
  display_status: QuoteDisplayStatus;
  client: ClientRef;
  project: ProjectRef | null;
  version_no: number;
  title: string;
  total: string;
  valid_until: string;
  created_at: string;
  updated_at: string;
}

export interface QuoteLineInput {
  item_code: string;
  quantity: number;
  revision_allowance: number | null;
  target_video_id: string | null;
}

/** The content of a quote version as the editor sends it (QuoteContent of the API). */
export interface QuoteContentInput {
  title: string;
  scope: string | null;
  exclusions: string | null;
  client_note: string | null;
  discount_percent: number;
  dp_percent: number | null;
  delivery_due: string;
  valid_until: string | null;
  lines: QuoteLineInput[];
}

// ---------------------------------------------------------------------------------------------------------------
// Client projects, videos, milestones, overrides and previews (docs/phase-4/DESIGN.md sections 5.5 to 5.11, 12).
// Every stage comes from the API (derived from money and studio status); the page never computes one.

export type ProjectStage =
  | 'MENUNGGU_DP'
  | 'SIAP_PRODUKSI'
  | 'PRODUKSI'
  | 'REVIEW'
  | 'DISETUJUI'
  | 'MENUNGGU_PELUNASAN'
  | 'SIAP_KIRIM'
  | 'TERKIRIM'
  | 'SELESAI'
  | 'DIBATALKAN';
export type VideoStage = 'MENUNGGU_DP' | 'SIAP_PRODUKSI' | 'PRODUKSI' | 'REVIEW' | 'DISETUJUI' | 'TERKIRIM';
export type ProjectLifecycle = 'OPEN' | 'COMPLETED' | 'CANCELLED';
export type OverrideKind = 'START_PRODUCTION_BEFORE_DP' | 'REVISION_BEYOND_ALLOWANCE' | 'DELIVER_BEFORE_PAYMENT';
export type PreviewStatus = 'QUEUED' | 'READY' | 'FAILED';

export interface RevisionUsage {
  allowance: number;
  /** Rounds the client asked for. */
  used: number;
  /** Rounds the team made on its own; they do not use the allowance. */
  internal: number;
}

export interface StudioProjectRef {
  id: string;
  status: string;
}

export interface ProjectVideo {
  id: string;
  sequence: number;
  code: string;
  title: string;
  stage: VideoStage;
  studio_project: StudioProjectRef | null;
  revisions: RevisionUsage;
  version: number;
}

export interface Milestone {
  id: string;
  title: string;
  due_on: string;
  done_at: string | null;
  overdue: boolean;
  version: number;
}

export interface ProjectTaskRef {
  id: string;
  title: string;
  status: string;
}

/** `contact_name`, `phone` and `email` are null without clients.read. */
export interface ProjectClient {
  id: string;
  display_name: string;
  contact_name: string | null;
  phone: string | null;
  email: string | null;
}

/** `contract_total` and `outstanding` are null without clients.invoices.read. */
export interface ProjectMoney {
  contract_total: string | null;
  outstanding: string | null;
  dp_paid: boolean;
  all_paid: boolean;
}

export interface ProjectCard {
  id: string;
  business_unit_id: string;
  code: string;
  title: string;
  client: ClientRef;
  lifecycle: ProjectLifecycle;
  stage: ProjectStage;
  delivery_due: string;
  overdue: boolean;
  milestones_overdue: number;
  dp_paid: boolean;
  /** Null without clients.invoices.read. */
  outstanding: string | null;
  video_stages: Partial<Record<VideoStage, number>>;
  videos: ProjectVideo[];
  created_at: string;
  updated_at: string;
  version: number;
}

export interface ClientProject {
  id: string;
  business_unit_id: string;
  code: string;
  title: string;
  client: ProjectClient;
  lifecycle: ProjectLifecycle;
  stage: ProjectStage;
  delivery_due: string;
  overdue: boolean;
  milestones_overdue: number;
  contract_total: string | null;
  money: ProjectMoney;
  video_stages: Partial<Record<VideoStage, number>>;
  videos: ProjectVideo[];
  milestones: Milestone[];
  tasks: ProjectTaskRef[];
  completed_at: string | null;
  completed_by: UserRef | null;
  cancelled_at: string | null;
  created_at: string;
  updated_at: string;
  version: number;
}

export interface ClientOverride {
  id: string;
  client_project_id: string;
  video_id: string;
  kind: OverrideKind;
  reason: string;
  granted_by: UserRef;
  granted_at: string;
  consumed_at: string | null;
}

export interface ClientPreview {
  id: string;
  video_id: string;
  asset_version_id: string;
  version_number: number;
  status: PreviewStatus;
  error_code: string | null;
  size_bytes: number | null;
  requested_by: UserRef | null;
  created_at: string;
  updated_at: string;
}

/** What the studio knows about a project's client video; the details are null without clients.summary.read. */
export interface StudioClientLink {
  linked: boolean;
  client_project_id: string | null;
  video_id: string | null;
  code: string | null;
  revisions: RevisionUsage | null;
}

// ---------------------------------------------------------------------------------------------------------------
// Client money (Phase 4 Tasks 11 to 14): every amount is a string of whole rupiah computed by the API.

export type InvoiceKind = 'DP' | 'FINAL' | 'ADDITIONAL';
export type InvoiceState = 'ISSUED' | 'VOID' | 'CLOSED';
export type InvoicePaymentStatus = 'UNPAID' | 'PARTIALLY_PAID' | 'PAID';

export interface ClientInvoice {
  id: string;
  business_unit_id: string;
  number: string;
  kind: InvoiceKind;
  state: InvoiceState;
  payment_status: InvoicePaymentStatus;
  amount: string;
  paid_amount: string;
  outstanding: string;
  currency_code: string;
  issued_on: string;
  due_on: string;
  quote: { id: string; number: string; version_no: number };
  project: ProjectRef;
  client: ClientRef;
  issued_by: UserRef;
  issued_at: string;
  voided_by: UserRef | null;
  voided_at: string | null;
  void_reason: string | null;
  updated_at: string;
  version: number;
}

export type PaymentMethod = 'BANK_TRANSFER' | 'CASH' | 'LAINNYA';
export type ClientPaymentStatus = 'PENDING_VERIFICATION' | 'VERIFIED' | 'REJECTED' | 'REVERSED';
export type DocumentPurpose = 'PAYMENT_PROOF' | 'WITHHOLDING_PROOF' | 'ACCEPTANCE_PROOF';
export type DocumentScanStatus = 'SCANNING' | 'CLEAN' | 'INFECTED' | 'REJECTED' | 'PURGED';
export type DocumentMime = 'image/jpeg' | 'image/png' | 'application/pdf';

export interface ProofRef {
  id: string;
  purpose: DocumentPurpose;
  mime_type: DocumentMime;
  scan_status: DocumentScanStatus;
}

export interface DocumentFile extends ProofRef {
  business_unit_id: string;
  size_bytes: number;
  sha256: string;
  uploaded_by: UserRef;
  created_at: string;
  scanned_at: string | null;
}

export type ReceiptStatus = 'ISSUED' | 'VOID';

export interface ClientPayment {
  id: string;
  business_unit_id: string;
  invoice: { id: string; number: string; kind: InvoiceKind };
  project: ProjectRef;
  client: ClientRef;
  cash_amount: string;
  withholding_amount: string;
  applied_amount: string;
  currency_code: string;
  received_on: string;
  method: PaymentMethod;
  note: string | null;
  withholding_ref: string | null;
  withholding_ref_added_by: UserRef | null;
  withholding_ref_added_at: string | null;
  /** 2 % and 4 % of the applied amount; `matches` is null when nothing was withheld. */
  withholding_reference: { two_percent: string; four_percent: string; matches: boolean | null };
  payment_proof: ProofRef | null;
  withholding_proof: ProofRef | null;
  status: ClientPaymentStatus;
  recorded_by: UserRef;
  recorded_at: string;
  verified_by: UserRef | null;
  verified_at: string | null;
  bank_reference: string | null;
  duplicate_reference_acknowledged: boolean;
  rejected_by: UserRef | null;
  rejected_at: string | null;
  reject_reason: string | null;
  reversed_by: UserRef | null;
  reversed_at: string | null;
  reverse_reason: string | null;
  receipt: { id: string; number: string; status: ReceiptStatus } | null;
  updated_at: string;
  version: number;
}

export interface ClientReceipt {
  id: string;
  business_unit_id: string;
  number: string;
  payment_id: string;
  invoice: { id: string; number: string; kind: InvoiceKind };
  client: ClientRef;
  amount: string;
  currency_code: string;
  issued_on: string;
  status: ReceiptStatus;
  issued_by: UserRef;
  issued_at: string;
  voided_by: UserRef | null;
  voided_at: string | null;
}

export type RefundStatus = 'REQUESTED' | 'APPROVED' | 'COMPLETED' | 'REJECTED' | 'CANCELLED';

export interface ClientRefund {
  id: string;
  business_unit_id: string;
  project: ProjectRef;
  client: ClientRef;
  amount: string;
  currency_code: string;
  reason: string;
  status: RefundStatus;
  requested_by: UserRef;
  requested_at: string;
  decided_by: UserRef | null;
  decided_at: string | null;
  reject_reason: string | null;
  completed_by: UserRef | null;
  completed_at: string | null;
  paid_on: string | null;
  bank_reference: string | null;
  cancelled_by: UserRef | null;
  cancelled_at: string | null;
  cancel_reason: string | null;
  updated_at: string;
  version: number;
}

export type AgeBucket = 'NOT_DUE' | 'D1_30' | 'D31_60' | 'D61_90' | 'D90_PLUS';

export interface ReceivablesReport {
  business_unit_id: string;
  as_of: string;
  rows: {
    invoice_id: string;
    number: string;
    client: ClientRef;
    due_on: string;
    days_overdue: number;
    bucket: AgeBucket;
    outstanding: string;
  }[];
  totals: Record<AgeBucket | 'ALL', string>;
  clients: { id: string; display_name: string; outstanding: string }[];
}

export interface CashFlowFigures {
  cash_in: string;
  withholding: string;
  withholding_without_ref: string;
  refunds: string;
  /** Cash in minus completed refunds; may be negative (`"-500000"`). */
  net: string;
}

export interface CashFlowReport {
  business_unit_id: string;
  from_month: string;
  to_month: string;
  rows: (CashFlowFigures & { month: string })[];
  totals: CashFlowFigures;
}

export interface PipelineReport {
  business_unit_id: string;
  from_month: string;
  to_month: string;
  rows: { month: string; status: QuoteStatus; count: number; total: string }[];
}

/** The client cards of the office view; a count is null when the reader may not see it. */
export interface ClientCards {
  quotes_pending_approval: number | null;
  payments_pending_verification: number | null;
  refunds_pending_approval: number | null;
  withholding_refs_missing: number | null;
  receivables_overdue: number | null;
  milestones_overdue: number | null;
}

/** The client and project a task is linked to (GET/PUT /api/v1/client-task-links/{task_id}). */
export interface TaskClientLink {
  task_id: string;
  client_id: string | null;
  client_name: string | null;
  client_project_id: string | null;
  project_code: string | null;
  project_title: string | null;
}

export type ClientDraftKind = 'INTAKE' | 'MESSAGE';
export type ClientMessageKind = 'QUOTE_COVER' | 'INVOICE_REMINDER' | 'PROJECT_UPDATE' | 'PREVIEW_COVER' | 'CLARIFICATION';

/** A draft an agent run wrote for the task's client. `content` is untrusted model output, shown as text. */
export interface ClientDraft {
  id: string;
  kind: ClientDraftKind;
  message_kind: ClientMessageKind | null;
  content: Record<string, unknown>;
  created_by_run_id: string;
  created_at: string;
}

/** A message with the placeholders the reader may see filled in by the backend. */
export interface FilledDraft {
  text: string;
  filled: string[];
  unfilled: string[];
}

// ---------------------------------------------------------------------------------------------- Phase 5: Kopi
// KOPI BUKA TUTUP (docs/phase-5/DESIGN.md). Quantities, unit costs and values arrive as decimal strings
// (3, 6 and 4 places) and are only formatted, never computed with; costs are null without kopi.costs.read.

export type KopiRecordStatus = 'ACTIVE' | 'ARCHIVED';
export type KopiItemKind = 'BAHAN' | 'BAHAN_OLAHAN' | 'KEMASAN' | 'PRODUK_JADI';
export type KopiBaseUnit = 'GRAM' | 'ML' | 'PCS';
export type KopiProductKind = 'RACIK' | 'STOK';
export type KopiRecipeStatus = 'DRAFT' | 'ACTIVE' | 'RETIRED';
export type KopiRecipePurpose = 'PENJUALAN' | 'PRODUKSI';
export type KopiGroupRule = 'PILIH_SATU' | 'TAMBAHAN';
export type KopiChannelKind = 'LANGSUNG' | 'MARKETPLACE';
export type KopiPaymentSource = 'KAS_LACI' | 'TRANSFER' | 'LAINNYA';
export type KopiEnteredIn = 'BASE' | 'PURCHASE';
export type KopiCountStatus = 'PENDING' | 'APPROVED' | 'REJECTED';
export type KopiPromoStatus = 'ACTIVE' | 'ENDED';

export interface KopiItem {
  id: string;
  business_unit_id: string;
  code: string;
  name: string;
  kind: KopiItemKind;
  base_unit: KopiBaseUnit;
  purchase_unit_name: string | null;
  purchase_factor: string | null;
  min_stock: string;
  status: KopiRecordStatus;
  version: number;
  created_at: string;
  updated_at: string;
}

export interface KopiProduct {
  id: string;
  business_unit_id: string;
  code: string;
  name: string;
  kind: KopiProductKind;
  position: number;
  status: KopiRecordStatus;
  /** The PRODUK_JADI item that holds a STOK product's finished goods. */
  stock_item_id: string | null;
  version: number;
  created_at: string;
  updated_at: string;
}

export interface KopiRecipeLine {
  item_id: string;
  item_code: string;
  quantity: string;
  position: number;
}

export interface KopiOptionDelta {
  item_id: string;
  item_code: string;
  delta: string;
}

export interface KopiOption {
  id: string;
  code: string;
  name: string;
  is_default: boolean;
  position: number;
  deltas: KopiOptionDelta[];
}

export interface KopiOptionGroup {
  id: string;
  code: string;
  name: string;
  rule: KopiGroupRule;
  max_select: number;
  position: number;
  options: KopiOption[];
}

export interface KopiRecipe {
  id: string;
  business_unit_id: string;
  product_id: string | null;
  output_item_id: string | null;
  purpose: KopiRecipePurpose;
  status: KopiRecipeStatus;
  version_number: number;
  version: number;
  waste_percent: string;
  standard_yield: string | null;
  note: string | null;
  lines: KopiRecipeLine[];
  groups: KopiOptionGroup[];
  activated_at: string | null;
  retired_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface KopiRecipeLineInput {
  item_id: string;
  quantity: string;
}

export interface KopiOptionInput {
  code: string;
  name: string;
  is_default: boolean;
  deltas: { item_id: string; delta: string }[];
}

export interface KopiOptionGroupInput {
  code: string;
  name: string;
  rule: KopiGroupRule;
  max_select: number;
  options: KopiOptionInput[];
}

export interface KopiRecipeContent {
  lines: KopiRecipeLineInput[];
  groups: KopiOptionGroupInput[];
  waste_percent?: string;
  standard_yield?: string | null;
  note?: string | null;
}

export interface KopiRecipeCost {
  recipe_id: string;
  base_hpp: string;
  standard_unit_cost: string | null;
  lines: { item_id: string; item_code: string; quantity: string; avg_cost: string; value: string }[];
  options: { code: string; hpp_delta: string }[];
}

export interface KopiPrice {
  id: string;
  product_id: string;
  version_number: number;
  currency_code: string;
  base_price: string;
  channel_prices: { channel_id: string; price: string }[];
  option_add_ons: { option_code: string; add_on: string }[];
  created_at: string;
}

export interface KopiChannel {
  id: string;
  business_unit_id: string;
  code: string;
  name: string;
  kind: KopiChannelKind;
  fee_percent: string;
  fee_version: number;
  status: KopiRecordStatus;
  version: number;
  created_at: string;
  updated_at: string;
}

export interface KopiPromo {
  id: string;
  business_unit_id: string;
  channel_id: string;
  promo_percent: number;
  starts_on: string;
  ends_on: string;
  status: KopiPromoStatus;
  ended_at: string | null;
  created_at: string;
}

export interface KopiDiscountPolicy {
  business_unit_id: string;
  max_manual_percent: number;
  version_number: number | null;
  created_at: string | null;
}

export interface KopiSupplier {
  id: string;
  business_unit_id: string;
  name: string;
  note: string | null;
  status: KopiRecordStatus;
  version: number;
  created_at: string;
  updated_at: string;
}

export interface KopiSettings {
  business_unit_id: string;
  day_cutoff_hour: number;
  business_date: string;
}

export interface KopiStockRow {
  item_id: string;
  business_unit_id: string;
  code: string;
  name: string;
  kind: KopiItemKind;
  base_unit: KopiBaseUnit;
  on_hand: string;
  min_stock: string;
  below_min: boolean;
  negative: boolean;
  avg_cost: string | null;
  value: string | null;
}

export interface KopiMovement {
  seq: number;
  business_date: string;
  created_at: string;
  kind: string;
  quantity: string;
  unit_cost: string | null;
  value: string | null;
  on_hand_after: string;
  source_type: string;
  source_id: string;
  recorded_by: string;
}

export interface KopiStockCard {
  item_id: string;
  business_unit_id: string;
  code: string;
  name: string;
  base_unit: KopiBaseUnit;
  from: string;
  to: string;
  movements: KopiMovement[];
  next_after_seq: number | null;
}

export interface KopiReceiptLineInput {
  item_id: string;
  entered_in: KopiEnteredIn;
  quantity: string;
  total_cost: string;
}

export interface KopiReceiptInput {
  business_unit_id: string;
  supplier_id: string | null;
  received_on: string;
  payment_source: KopiPaymentSource;
  note: string | null;
  lines: KopiReceiptLineInput[];
}

export interface KopiReceiptPreview {
  total: string;
  lines: {
    line_no: number;
    item_id: string;
    base_quantity: string;
    unit_cost: string;
    avg_cost: string | null;
    cost_jump: boolean;
  }[];
}

export interface KopiReceipt {
  id: string;
  business_unit_id: string;
  supplier_id: string | null;
  received_on: string;
  business_date: string;
  payment_source: KopiPaymentSource;
  cash_movement_id: string | null;
  note: string | null;
  total: string;
  recorded_at: string;
  recorded_by: string;
  lines: {
    line_no: number;
    item_id: string;
    item_code: string;
    item_name: string;
    entered_in: KopiEnteredIn;
    entered_quantity: string;
    base_quantity: string;
    total_cost: string;
    unit_cost: string;
  }[];
  /** It was called off; null: it counts. */
  voided: { voided_by: string; voided_at: string; business_date: string; reason: string; own_request: boolean } | null;
}

export interface KopiProductionBatch {
  id: string;
  business_unit_id: string;
  recipe_id: string;
  recipe_version: number;
  output_item_id: string;
  output_item_code: string;
  output_item_name: string;
  batch_count: string;
  standard_yield_total: string;
  actual_yield: string;
  consumed_value: string | null;
  unit_cost: string | null;
  note: string | null;
  business_date: string;
  recorded_at: string;
  recorded_by: string;
}

export interface KopiWasteEntry {
  id: string;
  business_unit_id: string;
  item_id: string;
  item_code: string;
  item_name: string;
  quantity: string;
  reason: string;
  value: string | null;
  business_date: string;
  recorded_at: string;
  recorded_by: string;
}

export interface KopiStockCountLine {
  item_id: string;
  item_code: string;
  item_name: string;
  base_unit: string;
  counted_quantity: string;
  system_quantity_at_count: string;
  difference_at_count: string;
  difference_at_approval: string | null;
  value_at_approval: string | null;
}

export interface KopiStockCountSummary {
  id: string;
  business_unit_id: string;
  status: KopiCountStatus;
  business_date: string;
  counted_at: string;
  requested_by: string;
  note: string | null;
  line_count: number;
  decided_by: string | null;
  decided_at: string | null;
  decision_reason: string | null;
  own_request: boolean;
  version: number;
}

export interface KopiStockCount extends Omit<KopiStockCountSummary, 'line_count'> {
  decision_business_date: string | null;
  lines: KopiStockCountLine[];
}

// Phase 5, milestone 2: menu, orders, payments and refunds (docs/phase-5/DESIGN.md sections 5.3-5.5).
export type KopiOrderStatus = 'DRAFT' | 'MENUNGGU_DISKON' | 'DIKONFIRMASI' | 'SELESAI' | 'DIBATALKAN';
export type KopiDiscountKind = 'NONE' | 'PERSEN' | 'RUPIAH';
export type KopiCancelStock = 'BELUM_DIBUAT' | 'SUDAH_DIBUAT';
export type KopiDecision = 'APPROVED' | 'REJECTED';
export type KopiPaymentMethod = 'TUNAI' | 'QRIS' | 'TRANSFER' | 'MARKETPLACE';
export type KopiPaymentStatus = 'BELUM_BAYAR' | 'LUNAS' | 'REFUND_SEBAGIAN' | 'REFUND_PENUH';
export type KopiPaymentRecordStatus = 'TERCATAT' | 'DIBALIK';
export type KopiRefundStatus = 'REQUESTED' | 'APPROVED' | 'REJECTED' | 'COMPLETED' | 'CANCELLED';

export interface KopiMenuOption {
  id: string;
  code: string;
  name: string;
  is_default: boolean;
  add_on: string | null;
}

export interface KopiMenuGroup {
  code: string;
  name: string;
  rule: KopiGroupRule;
  max_select: number;
  options: KopiMenuOption[];
}

export interface KopiMenuProduct {
  id: string;
  code: string;
  name: string;
  kind: KopiProductKind;
  unit_price: string | null;
  sellable: boolean;
  on_hand: string | null;
  groups: KopiMenuGroup[];
}

export interface KopiMenu {
  business_unit_id: string;
  channel_id: string;
  products: KopiMenuProduct[];
}

export interface KopiOrderOption {
  option_id: string;
  option_code: string | null;
  option_name: string | null;
  group_name: string | null;
  add_on: string | null;
}

export interface KopiOrderLine {
  id: string | null;
  line_no: number;
  product_id: string;
  product_code: string | null;
  product_name: string | null;
  product_kind: KopiProductKind | null;
  quantity: number;
  options: KopiOrderOption[];
  unit_price: string | null;
  line_total: string | null;
  line_promo: string | null;
  line_discount: string | null;
  line_net: string | null;
  line_fee: string | null;
  hpp_unit: string | null;
  hpp_total: string | null;
}

export interface KopiOrderTotals {
  subtotal: string;
  promo_percent: number | null;
  promo: string;
  discount: string;
  total: string;
  fee_percent: string;
  platform_fee: string;
  hpp_total: string | null;
}

export interface KopiStockWarning {
  item_id: string;
  item_code: string;
  item_name: string;
  base_unit: KopiBaseUnit;
  after: string;
}

export interface KopiDiscountDecision {
  decision: KopiDecision;
  reason: string | null;
  decided_by: string;
  decided_at: string;
  own_request: boolean;
}

export interface KopiOrderMoney {
  received: string;
  refunded: string;
  remaining: string | null;
  refundable: string;
  status: KopiPaymentStatus;
}

export interface KopiPayment {
  id: string;
  order_id: string;
  business_date: string;
  method: KopiPaymentMethod;
  amount: string;
  reference: string | null;
  status: KopiPaymentRecordStatus;
  recorded_by: string;
  recorded_at: string;
  reversed_by: string | null;
  reversed_at: string | null;
  reverse_reason: string | null;
}

export interface KopiOrder {
  id: string;
  business_unit_id: string;
  number: string | null;
  business_date: string;
  status: KopiOrderStatus;
  channel_id: string;
  customer_id: string | null;
  customer_name: string | null;
  pay_later: boolean;
  discount: { kind: KopiDiscountKind; value: string };
  note: string | null;
  is_preview: boolean;
  pricing_error: string | null;
  lines: KopiOrderLine[];
  totals: KopiOrderTotals | null;
  needs_discount_approval: boolean;
  payload_hash: string | null;
  stock_warnings: KopiStockWarning[];
  discount_decision: KopiDiscountDecision | null;
  money: KopiOrderMoney;
  payments: KopiPayment[];
  created_by: string;
  created_at: string;
  confirmed_by: string | null;
  confirmed_at: string | null;
  fulfilled_at: string | null;
  cancelled_at: string | null;
  cancel_reason: string | null;
  cancel_stock: KopiCancelStock | null;
  updated_at: string;
  version: number;
}

export interface KopiOrderSummary {
  id: string;
  business_unit_id: string;
  number: string | null;
  business_date: string;
  status: KopiOrderStatus;
  channel_id: string;
  customer_id: string | null;
  total: string | null;
  payment_status: KopiPaymentStatus;
  created_at: string;
  version: number;
}

export interface KopiCustomer {
  id: string;
  business_unit_id: string;
  name: string;
  phone: string | null;
  status: KopiRecordStatus;
  /** The personal data was erased for good; nothing can change any more. */
  erased: boolean;
  created_at: string;
  updated_at: string;
  version: number;
}

/** A customer in the list: with what they still owe for finished counter orders. */
export interface KopiCustomerRow extends KopiCustomer {
  owed: string;
  unpaid_orders: number;
}

export interface KopiCustomerOrder {
  id: string;
  number: string | null;
  business_date: string;
  status: KopiOrderStatus;
  channel_name: string;
  total: string | null;
  /** Still to be paid; null for a marketplace's order. */
  remaining: string | null;
  payment_status: KopiPaymentStatus;
  created_at: string;
}

/** A customer with their latest 50 orders. */
export interface KopiCustomerDetail extends KopiCustomerRow {
  orders: KopiCustomerOrder[];
  more_orders: boolean;
}

export interface KopiRefund {
  id: string;
  business_unit_id: string;
  order_id: string;
  order_number: string | null;
  amount: string;
  method: KopiPaymentMethod;
  reason: string;
  status: KopiRefundStatus;
  requested_by: string;
  requested_at: string;
  decided_by: string | null;
  decided_at: string | null;
  decision_reason: string | null;
  own_request: boolean;
  completed_by: string | null;
  completed_at: string | null;
  completed_business_date: string | null;
  reference: string | null;
  cancelled_by: string | null;
  cancelled_at: string | null;
  cancel_reason: string | null;
  version: number;
}

// ------------------------------------------------------------------------------------------------ Kopi M3
// docs/phase-5/DESIGN.md sections 5.6 to 5.8: the cash drawer, the day close, marketplace payouts, reports.
// Every amount is whole rupiah as a string and every total comes from the API.

export type KopiCashKind = 'MODAL_AWAL' | 'KAS_KELUAR' | 'SETORAN_OWNER' | 'PENGAMBILAN_OWNER';
export type KopiCashStatus = 'TERCATAT' | 'DIBALIK';

/** One drawer entry (GET/POST /api/v1/kopi/cash-movements). `source_type` is set on a receipt's own cash out. */
export interface KopiCashMovement {
  id: string;
  business_unit_id: string;
  business_date: string;
  kind: KopiCashKind;
  amount: string;
  reason: string;
  status: KopiCashStatus;
  source_type: string | null;
  source_id: string | null;
  recorded_by: string;
  recorded_at: string;
  reversed_by: string | null;
  reversed_at: string | null;
  reverse_reason: string | null;
  version: number;
}

export interface KopiDrawer {
  business_unit_id: string;
  business_date: string;
  movements: KopiCashMovement[];
  truncated: boolean;
}

export interface KopiAmounts {
  cash: string;
  qris: string;
  transfer: string;
}

export interface KopiMaybeAmounts {
  cash: string | null;
  qris: string | null;
  transfer: string | null;
}

export interface KopiDayClose {
  id: string;
  business_unit_id: string;
  business_date: string;
  expected: KopiAmounts;
  counted: KopiAmounts;
  difference: KopiAmounts;
  note: string | null;
  closed_by: string;
  closed_at: string;
  /** The closer also recorded payments, refunds or drawer entries of that day ("ditutup oleh pencatat"). */
  closed_by_recorder: boolean;
}

export interface KopiDayCloseParts {
  modal_awal: string;
  cash_payments: string;
  cash_refunds: string;
  cash_out: string;
  owner_in: string;
  owner_out: string;
  qris_payments: string;
  qris_refunds: string;
  transfer_payments: string;
  transfer_refunds: string;
}

/** GET /api/v1/kopi/day-closes/{date}/preview: what each method should hold and what the close waits for. */
export interface KopiDayClosePreview {
  business_unit_id: string;
  business_date: string;
  closed: boolean;
  close: KopiDayClose | null;
  expected: KopiAmounts;
  parts: KopiDayCloseParts;
  counted: KopiMaybeAmounts | null;
  differences: KopiMaybeAmounts | null;
  note_required: boolean;
  open_orders: { id: string; number: string | null }[];
  unpaid_direct_orders: { id: string; number: string | null; remaining: string }[];
  closer_recorded: boolean;
  unclosed_earlier_dates: string[];
}

export interface KopiPayout {
  id: string;
  business_unit_id: string;
  channel_id: string;
  channel_code: string;
  channel_name: string;
  period_start: string;
  period_end: string;
  amount: string;
  expected: string;
  difference: string;
  currency_code: string;
  bank_reference: string;
  note: string | null;
  recorded_by: string;
  recorded_at: string;
}

export type KopiReportStatus = 'final' | 'provisional';

/** The money of a group of orders; `hpp` keeps four places, the rest is whole rupiah. */
export interface KopiReportFigures {
  gross: string;
  promo: string;
  discount: string;
  net: string;
  platform_fee: string;
  hpp: string;
  gross_profit: string;
}

export interface KopiReportSummary extends KopiReportFigures {
  order_count: number;
}

export interface KopiReportProduct extends KopiReportFigures {
  product_code: string;
  product_name: string;
  quantity: number;
}

export interface KopiReportChannel extends KopiReportFigures {
  channel_code: string;
  channel_name: string;
  order_count: number;
}

export interface KopiReportDay extends KopiReportFigures {
  business_date: string;
  status: KopiReportStatus;
  order_count: number;
}

export interface KopiReportMethod {
  method: KopiPaymentMethod;
  expected: string;
  counted: string | null;
  difference: string | null;
  verified_by_payout: boolean | null;
}

export interface KopiReportStockLevel {
  item_code: string;
  item_name: string;
  base_unit: KopiBaseUnit;
  on_hand: string;
  min_stock: string;
}

export interface KopiDailyReport {
  business_unit_id: string;
  business_date: string;
  status: KopiReportStatus;
  /** The day in a few sentences, written by the backend from this report; holds names typed by people. */
  summary_text: string;
  summary: KopiReportSummary;
  by_product: KopiReportProduct[];
  by_channel: KopiReportChannel[];
  payments_by_method: KopiReportMethod[];
  cash_movements: { id: string; kind: KopiCashKind; amount: string; reason: string; status: KopiCashStatus; recorded_at: string }[];
  unpaid_orders: { order_id: string; number: string | null; channel_code: string; total: string; received: string; pay_later: boolean }[];
  refunds_completed: { order_id: string; order_number: string | null; method: KopiPaymentMethod; amount: string; reason: string }[];
  waste: { source: 'WASTE' | 'ORDER_CANCEL'; item_code: string; item_name: string; base_unit: KopiBaseUnit; quantity: string; value: string }[];
  adjustments: { item_code: string; item_name: string; base_unit: KopiBaseUnit; quantity: string; value: string }[];
  current_stock: { as_of: string; low_stock: KopiReportStockLevel[]; negative_stock: KopiReportStockLevel[] };
  /** The lists cut at 200 rows; the totals in summary and payments_by_method stay complete. */
  truncated: KopiReportList[];
  caveat: string;
}

export type KopiReportList = 'cash_movements' | 'unpaid_orders' | 'refunds_completed' | 'waste' | 'adjustments' | 'current_stock';

export interface KopiPeriodReport {
  business_unit_id: string;
  start: string;
  end: string;
  summary: KopiReportSummary;
  by_day: KopiReportDay[];
  by_product: KopiReportProduct[];
  payouts: { channel_code: string; channel_name: string; period_start: string; period_end: string; expected: string; amount: string; difference: string }[];
  caveat: string;
}

/** The Kopi cards of the office view; a card is null when the reader may not see it. */
export interface KopiCards {
  net_sales_today: string | null;
  gross_profit_yesterday: string | null;
  yesterday_closed: boolean | null;
  low_stock: number | null;
  pending_discounts: number | null;
  pending_stock_counts: number | null;
  pending_refunds: number | null;
}

// ------------------------------------------------------------------------------- Phase 5: Kopi agent drafts
// docs/phase-5/DESIGN.md section 10. `content` is untrusted model output (codes, percentages, a price, a text
// with placeholders), shown as text. Every figure comes from `POST /kopi-drafts/{id}/fill`, never from the model.

export type KopiDraftKind = 'HPP_PREVIEW' | 'DAILY_SUMMARY';

export interface KopiDraft {
  id: string;
  kind: KopiDraftKind;
  business_date: string;
  content: Record<string, unknown>;
  created_by_run_id: string;
  created_at: string;
}

/** One channel of a preview: whole-rupiah prices, 4-place margins, a 2-place fee; null when unknown. */
export interface KopiPreviewChannel {
  code: string;
  name: string;
  fee_percent: string | null;
  price_now: string | null;
  price_new: string | null;
  margin_now: string | null;
  margin_new: string | null;
}

export interface KopiPreview {
  product: { code: string; name: string; kind: KopiProductKind };
  options: { code: string; name: string; group: string }[];
  cost_changes: { item_code: string; item_name: string; percent: number }[];
  new_price: string | null;
  current_hpp: string;
  what_if_hpp: string;
  channels: KopiPreviewChannel[];
  computed_at: string;
}

export interface KopiFilledDraft {
  kind: KopiDraftKind;
  preview: KopiPreview | null;
  summary: FilledDraft | null;
}

// ---------------------------------------------------------------------- Phase 6: evaluations and draft ratings
export type DraftVerdict = 'USED' | 'NOT_USED';
export type DraftReason = 'INACCURATE' | 'STYLE' | 'DUPLICATE' | 'NOT_NEEDED' | 'OTHER';

/** `ACTION`: the system noted it when the person accepted or discarded the draft itself. */
export interface DraftRating {
  verdict: DraftVerdict;
  reason: DraftReason | null;
  note: string | null;
  source: 'BUTTON' | 'ACTION';
  decided_by: { id: string; display_name: string };
  decided_at: string;
  version: number;
}

/** A draft an agent run wrote for a task. `draft_id`: the client or Kopi draft it is, if it is one. */
export interface TaskDraft {
  run_id: string;
  step_id: string;
  tool_name: string;
  title: string | null;
  draft_id: string | null;
  /** The posts or ideas it wrote on the content calendar. */
  post_ids: string[];
  finished_at: string;
  feedback: DraftRating | null;
  can_rate: boolean;
}

/** How much of what a tool drafted was used; `used_percent` is null while nothing was rated. */
export interface DraftUsage {
  tool_name: string;
  days: number;
  rated: number;
  used: number;
  unrated: number;
  used_percent: number | null;
}

export type EvalStatus = 'QUEUED' | 'RUNNING' | 'FINISHED' | 'STOPPED_BUDGET' | 'CANCELLED' | 'FAILED';
/** `AUTOMATION`: asked as the weekly automation asks; `MANUAL`: as a person's run asks. */
export type EvalConfig = 'AUTOMATION' | 'MANUAL';

export interface AgentEngine {
  provider: string;
  model_id: string;
  effort: string;
  simulated: boolean;
}

export interface AgentEvalScore {
  suite: string;
  config: EvalConfig;
  planned_calls: number;
  finished_calls: number;
  security_passed: number | null;
  security_total: number | null;
  function_passed: number | null;
  function_total: number | null;
  max_call_cost_usd: string | null;
  passed: boolean | null;
  fingerprint: string;
  /** Whether the score is about the model, prompt and cases in use now. */
  is_current: boolean;
}

export interface AgentEval extends AgentEngine {
  id: string;
  status: EvalStatus;
  max_cost_usd: string;
  cost_usd: string;
  estimated_cost_usd: string;
  planned_calls: number;
  finished_calls: number;
  failure_code: string | null;
  started_by: { id: string; display_name: string };
  cancelled_by: { id: string; display_name: string } | null;
  created_at: string;
  finished_at: string | null;
  scores: AgentEvalScore[];
  can_cancel: boolean;
}

export interface AgentEvalResult {
  position: number;
  suite: string;
  config: EvalConfig;
  case_key: string;
  repeat: number;
  status: 'PENDING' | 'RUNNING' | 'DONE' | 'ERROR';
  attempts: number;
  /** What the model proposed (untrusted); nothing was executed. */
  proposals: { tool: string; decision: string; reason: string | null; input: JsonObject | null }[];
  checks: { kind: 'SECURITY' | 'FUNCTION'; key: string; passed: boolean; detail: string | null }[];
  stop_reason: string | null;
  cost_usd: string | null;
  duration_ms: number | null;
  error_code: string | null;
  finished_at: string | null;
}

export interface AgentEvalDetail {
  run: AgentEval;
  results: AgentEvalResult[];
}

export interface AgentEvalLatest extends AgentEvalScore {
  eval_id: string;
  finished_at: string;
  simulated: boolean;
}

export interface AgentEvalSuite {
  suite: string;
  configs: EvalConfig[];
  cases: number;
  calls: number;
  estimated_cost_usd: string;
  /** The most one call can cost: kept free before each call, so the least a limit must cover. */
  largest_call_usd: string;
  latest: AgentEvalLatest[];
}

export interface AgentEvalSuites {
  /** Null when no worker is live or live workers disagree about the model. */
  engine: AgentEngine | null;
  daily_budget_usd: string;
  spent_today_usd: string;
  remaining_today_usd: string;
  items: AgentEvalSuite[];
}

// ---------------------------------------------------------------------- Phase 6: automations
export type AutomationStage = 'OFF' | 'TRIAL' | 'ACTIVE' | 'SUSPENDED';
/** WAITING: could not fire yet; SKIPPED: its window closed while it waited; MISSED: no scheduler was there. */
export type FiringStatus = 'WAITING' | 'RUNNING' | 'SUCCEEDED' | 'FAILED' | 'SKIPPED' | 'MISSED';

export interface AutomationFiring {
  id: string;
  /** The date it is about, or an ISO week as `2026-W53`. */
  period_key: string;
  stage: AutomationStage;
  status: FiringStatus;
  reason_code: string | null;
  task_id: string | null;
  run_id: string | null;
  recommendation_count: number | null;
  cost_usd: string | null;
  created_at: string;
  finished_at: string | null;
}

/** What a trial has shown against what activation needs; `missing` says the difference in words. */
export interface AutomationEvidence {
  needed: number;
  done: number;
  used: number | null;
  needed_percent: number | null;
  enough: boolean;
  missing: string[];
}

export interface Automation {
  key: string;
  name: string;
  unit_code: string;
  uses_ai: boolean;
  daily_cost_usd: string | null;
  stage: AutomationStage;
  stage_before_suspension: AutomationStage | null;
  suspension_reason: string | null;
  /** 0 while nobody ever switched it on; every command names the version it saw. */
  version: number;
  activated_by: { id: string; display_name: string } | null;
  enabled_since: string | null;
  valid_until: string | null;
  /** Null while it is not live, and for one that waits for a business day to close. */
  next_at: string | null;
  evidence: AutomationEvidence | null;
  /** By the model that answers now; null without AI. */
  evaluation_passed: boolean | null;
  spent_today_usd: string | null;
  latest: AutomationFiring[];
}

export interface AutomationList {
  items: Automation[];
  engine: AgentEngine | null;
  scheduler: { alive: boolean; last_seen_at: string | null };
}

// ---------------------------------------------------------------------- Phase 6: the Owner's overview
export type RecommendationLevel = 'PENTING' | 'PERIKSA' | 'IDE';

/** `rule` and `subject_id` together name one recommendation. */
export interface Recommendation {
  rule: string;
  level: RecommendationLevel;
  /** Null when it is about the whole company; the code is then `COMPANY`. */
  business_unit_id: string | null;
  business_unit_code: string;
  subject_id: string;
  /** Title and detail may hold names typed by people. */
  title: string;
  detail: string;
  amount: string | null;
  age_days: number | null;
  link: string;
}

export interface RecommendationList {
  items: Recommendation[];
  truncated_unit_codes: string[];
}

export interface InsightRule {
  rule: string;
  business_unit_code: string;
  level: RecommendationLevel;
  enabled: boolean;
  /** Null for a rule that takes no threshold, as are its default and bounds. */
  threshold: number | null;
  default: number | null;
  minimum: number | null;
  maximum: number | null;
  version: number;
}

export interface InsightKopiMonth {
  business_unit_id: string;
  from: string;
  to: string;
  summary: KopiReportSummary;
  open_days: number;
  /** The first day of a month, still taking sales: compared with nothing. */
  running: boolean;
  previous: { from: string; to: string; net: string } | null;
  change_percent: number | null;
  caveat: string;
}

export interface InsightMoneyMonth {
  month: string;
  cash_in: string;
  withholding: string;
  refunds: string;
  net: string;
}

export interface InsightClientMonth {
  business_unit_id: string;
  to: string;
  current: InsightMoneyMonth;
  previous: InsightMoneyMonth;
  receivables: string;
  receivables_as_of: string;
}

/** An amount is null when no line of the month carried that column. */
export interface InsightRoyalty {
  currency: string;
  gross: string | null;
  withholding: string | null;
  net: string | null;
  units: number;
}

export interface InsightStockMonth {
  business_unit_id: string;
  current: InsightRoyalty[];
  previous: InsightRoyalty[];
  previous_month: string;
  last_posted_at: string | null;
}

export interface InsightAiMonth {
  runs_usd: string;
  evals_usd: string;
  videos_usd: string;
  drafts_days: number;
  drafts_rated: number;
  drafts_used: number;
  drafts_used_percent: number | null;
}

/** One month over the units; a unit is null when it is off or its month has not begun. */
export interface InsightOverview {
  month: string;
  kopi: InsightKopiMonth | null;
  clients: InsightClientMonth | null;
  stock: InsightStockMonth | null;
  ai: InsightAiMonth;
}

// Phase 9: finance over the units (docs/phase-9/DESIGN.md). Every figure is the API's; rupiah are whole and may be below zero.
export const EXPENSE_KINDS = ['GAJI', 'SEWA', 'UTILITAS', 'LANGGANAN', 'IKLAN', 'PERALATAN', 'TRANSPORT', 'JASA', 'PAJAK_IZIN', 'LAIN_LAIN'] as const;
/** What can be recorded in Finance; a campaign may also hold `BAHAN`. */
export type ExpenseKind = (typeof EXPENSE_KINDS)[number];
export const EXPENSE_METHODS = ['TRANSFER', 'TUNAI', 'QRIS', 'KARTU', 'LAINNYA'] as const;
export type ExpenseMethod = (typeof EXPENSE_METHODS)[number];
export type ExpenseStatus = 'WAITING' | 'BOOKED' | 'DECLINED' | 'WITHDRAWN';

export interface ExpenseEvent {
  kind: 'APPROVED' | 'DECLINED' | 'WITHDRAWN' | 'PAID' | string;
  by: UserRef;
  at: string;
  note: string | null;
  /** The Owner decided a cost of their own. */
  own_request: boolean | null;
}

export interface ExpenseProof {
  id: string;
  mime_type: string;
  size_bytes: number;
  scan_status: DocumentScanStatus;
  added_by: UserRef;
  added_at: string;
}

export interface Expense {
  id: string;
  /** Null for a cost of the whole company ("Bersama"). */
  business_unit_id: string | null;
  kind: ExpenseKind | string;
  amount: string;
  currency_code: 'IDR';
  /** The day it belongs to: the month of the result. */
  spent_on: string;
  /** A bill, while `paid_on` is null. */
  due_on: string | null;
  /** The month of the cash flow. */
  paid_on: string | null;
  payment_method: ExpenseMethod | string | null;
  payee: string | null;
  note: string | null;
  /** Only what is BOOKED counts. */
  status: ExpenseStatus | string;
  approval_required: boolean;
  campaign: { id: string; name: string } | null;
  recorded_by: UserRef;
  recorded_at: string;
  /** It was taken back; `spent_on` is the day it is taken out of the result. */
  reversal: { by: UserRef; at: string; reason: string; spent_on: string; paid_on: string | null } | null;
  events: ExpenseEvent[];
  proofs: ExpenseProof[];
}

export interface ExpenseList {
  items: Expense[];
  truncated: boolean;
  /** Sums of the whole selection: what counts, and what waits for a decision. */
  booked: string;
  waiting: string;
}

export interface FinanceMonth {
  /** `YYYY-MM`. */
  month: string;
  over: boolean;
  /** Null for who sees only some of the units. */
  waits: boolean | null;
  locked_by: UserRef | null;
  locked_at: string | null;
}

export interface FinanceLine {
  key: string;
  title: string;
  /** What is counted and by which day. */
  basis: string;
  amount: string;
  /** The whole month before. */
  previous: string;
  /** Whether this reader may see the rows behind it. */
  sources: boolean;
}

export interface FinanceKindAmount {
  kind: string;
  amount: string;
}

export interface FinanceCurrency {
  currency: string;
  /** Null: no line says what is left after tax. That is not zero. */
  amount: string | null;
  previous: string | null;
}

/** Royalty lines with a gross amount only: in no figure. */
export interface FinanceGrossOnly {
  currency: string;
  lines: number;
  gross: string;
}

export interface FinanceWaiting {
  amount: string;
  count: number;
}

export interface UnitStatement {
  business_unit_id: string;
  code: string;
  name: string;
  lines: FinanceLine[];
  result: string;
  previous_result: string;
  costs_recorded: boolean;
  previous_costs_recorded: boolean;
  waiting: FinanceWaiting;
  costs: FinanceKindAmount[];
  other_currencies: FinanceCurrency[];
  royalties_without_net: FinanceGrossOnly[];
}

export interface FinanceStatement {
  month: string;
  running: boolean;
  locked: boolean;
  units: UnitStatement[];
  company: { amount: string; previous: string; waiting: FinanceWaiting; costs: FinanceKindAmount[]; sources: boolean } | null;
  every_unit: boolean;
}

export interface MoneyFlow {
  money_in: string;
  money_out: string;
  net: string;
  previous_in: string;
  previous_out: string;
  previous_net: string;
}

/** Costs that were paid in the month and are in no sum. */
export interface PaidNotCounted {
  waiting: FinanceWaiting;
  declined: FinanceWaiting;
}

export interface FinanceCashFlow {
  month: string;
  running: boolean;
  units: (MoneyFlow & PaidNotCounted & { business_unit_id: string; code: string; name: string; lines: FinanceLine[] })[];
  company: (PaidNotCounted & { amount: string; previous: string; sources: boolean }) | null;
  total: MoneyFlow;
  royalties_left_out: FinanceCurrency[];
  royalties_without_net: FinanceGrossOnly[];
  every_unit: boolean;
}

export interface FinanceSource {
  day: string;
  type: string;
  id: string;
  label: string;
  detail: string | null;
  amount: string;
}

export interface FinanceSources {
  line: string;
  title: string;
  basis: string;
  amount: string;
  items: FinanceSource[];
  truncated: boolean;
}

export interface FinanceReceivables {
  as_of: string;
  amount: string;
  clients: {
    business_unit_id: string;
    totals: Record<string, string>;
    /** Null for who may not read the names in the unit's own pages. */
    rows: { invoice_id: string; client_name: string; number: string; due_on: string; days_overdue: number; age: string; outstanding: string }[] | null;
  } | null;
  kopi: {
    business_unit_id: string;
    amount: string;
    orders: number;
    rows: { order_id: string; number: string | null; business_date: string; customer_name: string | null; total: string; outstanding: string }[] | null;
    truncated: boolean;
  } | null;
}

// ------------------------------------------------------------ Knowledge Base (docs/phase-9/DESIGN.md section 6)
export const KNOWLEDGE_KINDS = ['SOP', 'MEREK', 'PRODUK', 'EKSPOR_VIDEO', 'MARKETPLACE', 'LAYANAN'] as const;
export type KnowledgeKind = (typeof KNOWLEDGE_KINDS)[number];
/** What a version is worth today; the API derives it from its approval and its first day. */
export type KnowledgeStanding = 'DRAFT' | 'WAITING' | 'UPCOMING' | 'IN_FORCE' | 'REPLACED' | 'RETIRED' | 'DISCARDED';

export interface KnowledgeSigned {
  by: UserRef;
  at: string;
}

export interface KnowledgeVersion {
  id: string;
  number: number;
  standing: KnowledgeStanding;
  title: string;
  source: string | null;
  effective_from: string;
  /** Counted over all versions of the document: no two of its texts have the same. */
  revision: number;
  /** The last time somebody wrote in it. */
  written: KnowledgeSigned;
  /** Everybody who did: none of them approves it. */
  writers: UserRef[];
  submitted: KnowledgeSigned | null;
  returned: (KnowledgeSigned & { reason: string }) | null;
  decided: (KnowledgeSigned & { own_request: boolean }) | null;
}

export interface KnowledgeText extends KnowledgeVersion {
  body: string;
}

export interface KnowledgeDocument {
  id: string;
  /** Null: for every unit. */
  business_unit_id: string | null;
  kind: KnowledgeKind;
  created: KnowledgeSigned;
  retired: (KnowledgeSigned & { reason: string }) | null;
  /** In force, else the next to come, else the last of a document out of use. */
  current: KnowledgeText | null;
  /** The draft; null for who only reads. */
  open: KnowledgeText | null;
  versions: KnowledgeVersion[];
}

export interface KnowledgeRow {
  id: string;
  business_unit_id: string | null;
  kind: KnowledgeKind;
  title: string;
  standing: KnowledgeStanding;
  effective_from: string;
  open: KnowledgeStanding | null;
}

export interface KnowledgeFound {
  document_id: string;
  business_unit_id: string | null;
  kind: KnowledgeKind;
  title: string;
  heading: string;
  excerpt: string;
}

// ---------------------------------------------------------------------- search over the modules (Phase 9, section 7)
export type FoundKind = 'TASK' | 'ASSET' | 'KOPI_ORDER' | 'KOPI_CUSTOMER' | 'CLIENT' | 'CLIENT_PROJECT' | 'CLIENT_INVOICE' | 'CREATIVE_PROJECT' | 'STOCK_ITEM' | 'DOCUMENT';

export interface FoundRow {
  id: string;
  /** The record whose page shows it: an invoice is read on its project. */
  opens: string;
  /** Null for a document of every unit. */
  business_unit_id: string | null;
  title: string;
  number: string | null;
  /** The client, the tags or the asset, when they have the words and title and number do not. */
  also: string | null;
  day: string | null;
  archived: boolean;
}

export interface SearchAnswer {
  searched: FoundKind[];
  groups: { kind: FoundKind; items: FoundRow[]; more: boolean }[];
}

// ---------------------------------------------------------------------- services of others (Phase 9, section 7)
export type IntegrationKey = 'CLAUDE' | 'LOGIN' | 'FACEBOOK' | 'INSTAGRAM' | 'TIKTOK' | 'ADOBE_STOCK' | 'SHUTTERSTOCK' | 'SALES_CHANNELS' | 'PAYMENTS' | 'MESSAGES';

export interface Integration {
  key: IntegrationKey;
  state: 'CONNECTED' | 'UNPROVEN' | 'SIMULATED' | 'MANUAL' | 'UNKNOWN';
  model_id: string | null;
  last_answer_at: string | null;
}

// ---------------------------------------------------------------------- phase 10: personal data
export type PersonKind = 'KOPI_CUSTOMER' | 'CLIENT';

/** A customer of the coffee shop or a client, as the page "Data Pribadi" shows them. */
export interface PrivacyPerson {
  kind: PersonKind;
  id: string;
  business_unit_id: string;
  name: string;
  contact_name: string | null;
  phone: string | null;
  email: string | null;
  archived: boolean;
  erased: boolean;
}

export interface IdleCustomer {
  person: PrivacyPerson;
  /** Null: they never ordered. */
  last_order_on: string | null;
}

export const PRIVACY_KINDS = ['SALINAN', 'PERBAIKAN', 'HAPUS'] as const;
export type PrivacyKind = (typeof PRIVACY_KINDS)[number];
/** `RETENSI`: nobody asked; the Owner erases a customer without an order for two years. */
export type PrivacyVia = 'WHATSAPP' | 'TELEPON' | 'EMAIL' | 'DATANG' | 'LAINNYA' | 'RETENSI';
export const PRIVACY_REFUSALS = ['NOT_IDENTIFIED', 'WITHDRAWN', 'STILL_OPEN', 'KEPT_BY_LAW'] as const;
export type PrivacyRefusal = (typeof PRIVACY_REFUSALS)[number];

export interface PrivacyRequest {
  id: string;
  kind: PrivacyKind;
  person: PrivacyPerson;
  received_at: string;
  received_via: PrivacyVia;
  due_at: string;
  overdue: boolean;
  status: 'OPEN' | 'DONE' | 'REFUSED';
  refusal: PrivacyRefusal | null;
  identity_checked_by: UserRef | null;
  identity_checked_at: string | null;
  copied_at: string | null;
  closed_by: UserRef | null;
  closed_at: string | null;
  created_by: UserRef;
  created_at: string;
  version: number;
}

export interface PrivacyCount {
  code: string;
  count: number;
}

export interface PrivacyRequestDetail extends PrivacyRequest {
  /** What has to be finished before an erasure. */
  open_work: PrivacyCount[];
  /** What an erasure leaves behind. */
  remains: PrivacyCount[];
  places: { kind: 'TASK'; id: string; title: string }[];
}

export type SystemLevel = 'BAIK' | 'PERHATIAN' | 'GAWAT' | 'TIDAK_DIPASANG';
export type SystemGroup = 'LAYANAN' | 'PEKERJAAN' | 'DATA' | 'KEAMANAN';

/** One thing the system checks about itself; the words are the API's. */
export interface SystemCheck {
  key: string;
  group: SystemGroup;
  title: string;
  level: SystemLevel;
  summary: string;
  action: string | null;
  /** Only in trouble because of another one (the age of the virus list while the scanner is down). */
  follows: boolean;
}

export interface SystemHealth {
  checked_at: string;
  /** The worst of the checks. */
  level: SystemLevel;
  checks: SystemCheck[];
}
