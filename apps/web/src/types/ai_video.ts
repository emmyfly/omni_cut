export type AIVideoStatus =
  | 'QUEUED'
  | 'SUBMITTED'
  | 'PROCESSING'
  | 'DOWNLOADING'
  | 'VALIDATING'
  | 'COMPLETED'
  | 'FAILED'
  | 'CANCELLED';

export type AIGenerationMode = 'TEXT_TO_VIDEO' | 'IMAGE_TO_VIDEO';

export type AIAspectRatio = '16:9' | '9:16' | '1:1' | '4:5';

export type AIResolution = '720p' | '1080p' | '4k';

export interface AIVideoGeneration {
  id: string;
  user_id: string;
  project_id?: string | null;
  provider: string;
  model: string;
  generation_mode: AIGenerationMode | string;
  prompt: string;
  negative_prompt?: string | null;
  source_image_asset_id?: string | null;
  aspect_ratio: AIAspectRatio | string;
  requested_duration: number;
  requested_resolution: AIResolution | string;
  status: AIVideoStatus;
  progress_percentage: number;
  storage_key?: string | null;
  output_duration?: number | null;
  output_resolution?: string | null;
  output_file_size?: number | null;
  mime_type?: string | null;
  error_code?: string | null;
  error_message?: string | null;
  idempotency_key?: string | null;
  created_at: string;
  updated_at: string;
  estimated_provider_cost: number;
  actual_provider_cost: number;
  converted_amount: number;
  converted_currency: string;
}

export interface AIVideoQuota {
  tier: string;
  total_quota_seconds: number;
  used_seconds: number;
  reserved_seconds: number;
  remaining_seconds: number;
  active_jobs_count: number;
  total_jobs_count: number;
}

export interface AIVideoJobList {
  items: AIVideoGeneration[];
  total: number;
  limit: number;
  offset: number;
}

export interface TextToVideoPayload {
  prompt: string;
  negative_prompt?: string;
  aspect_ratio?: AIAspectRatio | string;
  duration_seconds?: number;
  resolution?: AIResolution | string;
  project_id?: string;
  idempotency_key: string;
  model?: string;
  provider?: string;
  parameters?: Record<string, any>;
}

export interface ImageToVideoPayload {
  image_asset_id: string;
  prompt: string;
  negative_prompt?: string;
  aspect_ratio?: AIAspectRatio | string;
  duration_seconds?: number;
  resolution?: AIResolution | string;
  project_id?: string;
  idempotency_key: string;
  model?: string;
  provider?: string;
  parameters?: Record<string, any>;
}

export interface AIVideoCancelResponse {
  generation_id: string;
  status: string;
  message: string;
}

