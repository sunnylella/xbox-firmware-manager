export type SafetyLevel = "verified" | "limited" | "unverified" | "unsupported";
export type IssueSeverity = "info" | "warning" | "error";
export type AssessmentStatus =
  | "up_to_date"
  | "update_available"
  | "issue_detected"
  | "unsupported"
  | "unknown";

export interface FirmwareOffer {
  file: string;
  version: string;
  direction: "upgrade" | "downgrade" | "same" | "unknown";
  from_catalogue: boolean;
  downloaded: boolean;
  corrupt: boolean;
}

export interface FirmwareIssue {
  code: string;
  severity: IssueSeverity;
  title: string;
  description: string;
  recommendation: string;
}

export interface ControllerAssessment {
  status: AssessmentStatus;
  needs_update: boolean;
  can_flash_now: boolean;
  latest_offer: FirmwareOffer | null;
  offers: FirmwareOffer[];
  issues: FirmwareIssue[];
}

export interface SafeCheckStage {
  stage: number;
  controller: string;
  file: string;
  same: boolean;
  understood: boolean;
  raw: string;
}

export interface SafeCheckResult {
  ok: boolean;
  verdict?: "same_current" | "same_different" | "unfamiliar" | "silent";
  text?: string;
  stages?: SafeCheckStage[];
  answered?: number;
  total?: number;
  same?: number;
  report_path?: string;
  error?: string;
}

export interface StageVersion {
  stage: number;
  version: string;
}

export interface DetectedController {
  id: string;
  transport: "usb" | "bluetooth";
  vid: string;
  pid: string;
  usb_pid: string;
  name: string;
  model_code: string;
  model_name: string;
  safety_level: SafetyLevel;
  allow_downgrade: boolean;
  firmware: string | null;
  firmware_exact: boolean;
  firmware_source: "exact_gip" | "ble_gatt" | "usb_bcd" | "none";
  bus: number | null;
  address: number | null;
  bt_address: string | null;
  serial: string | null;
  battery_percent: number | null;
  readable: boolean;
  driver: string | null;
  driver_missing: boolean;
  stage_versions: StageVersion[];
  unfinished_update: boolean;
  assessment: ControllerAssessment;
  safe_check: SafeCheckResult | null;
}

export interface CatalogueInfo {
  source: "microsoft" | "built-in";
  version: string | null;
  age_seconds: number | null;
  files: number;
  base_url?: string;
}

export interface EngineInfo {
  available: boolean;
  binary_path: string | null;
  version: string | null;
  flash_enabled: boolean;
  usb_error: string;
  interrupted: Record<string, unknown> | null;
  fw_dir: string;
}

export interface UpdateResult {
  ok: boolean;
  dry_run: boolean;
  unchanged?: boolean;
  verified: boolean;
  usb_verified?: boolean;
  exact_verified?: boolean;
  expected_version: string;
  from_version?: string | null;
  reported_version?: string | null;
  unfinished?: boolean;
  restored?: boolean | null;
  stages?: StageVersion[];
  sessions?: number;
  error?: string;
  fault?: {
    code?: string;
    detail?: string;
    stage?: number | null;
    state?: string;
  } | null;
  advice?: string | null;
  trace_path?: string | null;
  summary: string;
}

export interface UpdateState {
  active: boolean;
  phase: string;
  percent: number;
  message: string;
  target_version: string | null;
  target_file: string | null;
  dry_run: boolean;
  logs: string[];
  last_result: UpdateResult | null;
}

export interface PluginSettings {
  auto_check_on_connect: boolean;
  toast_notifications: boolean;
  dry_run_mode: boolean;
}

export interface PluginSnapshot {
  timestamp: number;
  controllers: DetectedController[];
  catalogue: CatalogueInfo;
  engine: EngineInfo;
  update_state: UpdateState;
  settings: PluginSettings;
}

export interface FirmwareAlertEvent {
  controller_id: string;
  title: string;
  body: string;
  severity: "warning" | "error";
  transport: "usb" | "bluetooth";
}

export interface RumbleTestResult {
  ok: boolean;
  name?: string;
  path?: string;
  rumble_supported?: boolean;
  rumble_status?: string;
  missing_buttons?: string[];
  error?: string;
}
