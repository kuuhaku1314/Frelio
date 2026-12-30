export type PageKey = "home" | "pipelines" | "performance" | "diag" | "settings";

export interface ModelEntry {
  key: string;
  label: string;
  installed: boolean;
}

export interface RuleCondition {
  width_min?: number;
  width_max?: number;
  height_min?: number;
  height_max?: number;
  fps_min?: number;
  fps_max?: number;
  bit_depth?: number;
  requires_backend?: "animejanai" | "vfg" | "vsr" | "rifecpp" | string;
}

export interface PipelineRule {
  name?: string;
  enabled?: boolean;
  if: RuleCondition;
}

export interface PipelineNode {
  node:
    | "rife"
    | "vfg"
    | "rifecpp"
    | "upscale"
    | "vsr"
    | "vsr_denoise"
    | "vsr_deblur"
    | "restore"
    | "temporalfix"
    | "depth8"
    | "resize"
    | "crop"
    | "shader"
    | "vs"
    | string;
  enabled?: boolean;
  // RIFE / VFG
  model?: string;
  player?: "all" | "mpv" | "potplayer";
  target_fps?: number;
  max_fps?: number;
  factor?: number;
  scene?: number;
  mode?: "low" | "medium" | "high" | string;
  // RIFE Vulkan
  level?: "smooth" | "balanced" | "quality" | string;
  // VSR
  source?: "standard" | "high_bitrate" | "streaming" | string;
  quality?: "low" | "medium" | "high" | "ultra" | string;
  // Resize
  width?: number;
  height?: number;
  method?: "spline36" | "bicubic" | "lanczos" | string;
  // Crop
  left?: number;
  top?: number;
  right?: number;
  bottom?: number;
  // Shader
  file?: string;
  // Custom VS
  filter?: string;
  args?: Record<string, unknown>;
}

export interface PipelineConfig {
  id: string;
  name?: string;
  enabled?: boolean;
  rules_enabled?: boolean;
  rules: PipelineRule[];
  nodes: PipelineNode[];
}

export interface FrelioDocument {
  schema_version?: number;
  enabled: boolean;
  active_pipeline: string;
  models: Record<string, Record<string, { label?: string; file?: string; code?: number }>>;
  pipelines: PipelineConfig[];
}

export interface FrelioSettings {
  interpolation: { node: "rife" } | { node: "vfg"; mode: string };
  rife: string;
  upscale: string;
  reuse_duplicates: boolean;
  gpu_delivery: boolean;
  vfg_parallel: "auto" | "single" | "dual";
  [key: string]: unknown;
}

export interface BackendHardwareState {
  pending?: boolean;
  ready: boolean;
  issue: string;
  label: string;
}

export interface HardwareInfo {
  devices: Array<{ name: string; capability: [number, number]; ordinal: number }>;
  driver_version: string;
  cuda_driver_api: string;
  backends: Record<string, BackendHardwareState>;
}

export interface TelemetryStage {
  node?: string;
  display_title?: string;
  state?: string;
  error?: string;
}

export interface PlayerSnapshot {
  available?: boolean;
  running?: boolean;
  filter_ready?: boolean;
  filter_note?: string;
  profile?: string;
  rule?: string;
  input?: { width?: number; height?: number; fps?: number; bit_depth?: number };
  output?: { width?: number; height?: number; fps?: number; bit_depth?: number };
  output_state?: "ready" | "target" | "unconfirmed";
  refresh?: number;
  updated_at?: number;
  pass_through?: boolean;
  stages?: TelemetryStage[];
  backend_summary?: string;
  renderer_name?: string;
  fvr_active?: boolean;
  delivery?: "gpu" | "mixed" | "cpu" | "pending";
  delivery_note?: string;
  backend_tone?: "accent" | "cyan" | "amber" | "rose" | "muted" | string;
  gpu?: string;
  error?: string;
}

export interface TelemetryPayload {
  rifecpp?: BackendHardwareState;
  renderer?: { ready: boolean; owned: boolean; note: string } | null;
  potplayer: PlayerSnapshot;
  mpv: PlayerSnapshot;
  filter_ready: boolean;
  filter_note: string;
}

export interface PerformanceGroup {
  title: string;
  note?: string;
  throughput?: boolean;
  columns: string[];
  rows: Array<Array<string | number>>;
}

export interface PerformanceSection {
  conditions?: string;
  summary?: string;
  note: string;
  groups: PerformanceGroup[];
}

export interface PerformanceData {
  conditions: string;
  chains: PerformanceSection;
  native4k: PerformanceSection;
  models: PerformanceSection;
  playback: PerformanceSection;
  scheduling?: PerformanceSection;
}

export interface CatalogMeta {
  modes: Record<string, string>;
  defaults: FrelioSettings;
  default_target_fps: number;
  rule_bit_depths: number[];
  min_target_fps: number;
  max_target_fps: number;
  interpolation_factors: number[];
  default_vfg_mode: string;
  vfg_mode_labels: Record<string, string>;
  default_rifecpp_level: string;
  rifecpp_level_labels: Record<string, string>;
  default_vsr_quality: string;
  vsr_quality_labels: Record<string, string>;
  default_vsr_source: string;
  vsr_source_labels: Record<string, string>;
  vsr_streaming_qualities: Record<string, string>;
  vsr_node_labels: Record<string, string>;
  vsr_default_quality: Record<string, string>;
  default_repair_models: Record<string, string>;
  backend_labels: Record<string, string>;
  potplayer_operations: Record<string, string>;
  reserved_pipeline_ids: string[];
  resolutions: Array<[number, number]>;
  sd_size: [number, number];
}

export interface BootstrapPayload {
  renderer?: TelemetryPayload["renderer"];
  doc: FrelioDocument;
  config_error: string;
  settings: FrelioSettings;
  filter_ready: boolean;
  filter_note: string;
  hardware: HardwareInfo;
  models: Record<string, ModelEntry[]>;
  performance: PerformanceData | null;
  telemetry: { potplayer: PlayerSnapshot; mpv: PlayerSnapshot };
  paths: {
    root: string;
    data: string;
    userdata: string;
    user_models: string;
    rules: string;
    mpv_script: string;
  };
  catalog: CatalogMeta;
}
