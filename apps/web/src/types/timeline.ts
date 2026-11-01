export type TrackType = 'video' | 'audio' | 'caption' | 'effect';

export interface ClipTransform {
  scale?: number;
  x?: number;
  y?: number;
  rotation?: number;
  crop?: {
    top: number;
    bottom: number;
    left: number;
    right: number;
  };
}

export type TransitionType =
  | 'none'
  | 'cut'
  | 'crossfade'
  | 'dissolve'
  | 'fade_in'
  | 'fade_out'
  | 'dip_to_black'
  | 'fade_to_black'
  | 'fade_to_white';

export interface Transition {
  id: string;
  type: TransitionType;
  duration_seconds: number;
  from_clip_id?: string;
  to_clip_id?: string;
  alignment?: 'center' | 'start' | 'end';
  parameters?: Record<string, unknown>;
}

export interface Clip {
  id: string;
  asset_id: string;
  timeline_in: number;
  timeline_out: number;
  source_in: number;
  source_out: number;
  speed: number;
  volume: number;
  name?: string;
  transforms?: ClipTransform;
  transition_in?: Transition;
  transition_out?: Transition;
}

export interface CaptionStyle {
  font_family?: string;
  font_size?: number;
  color?: string;
  background_color?: string;
  highlight_color?: string;
  outline_color?: string;
  outline_width?: number;
  position?: 'bottom' | 'top' | 'center';
  alignment?: 'left' | 'center' | 'right';
  line_spacing?: number;
  safe_area?: boolean;
  safe_area_margin_y?: number;
  animation?: 'none' | 'pop' | 'typewriter' | 'karaoke';
  speaker_color?: string;
}

export interface CaptionCue {
  id: string;
  start: number;
  end: number;
  text: string;
  style?: CaptionStyle;
  speaker_id?: string;
  speaker_name?: string;
  confidence?: number;
  words?: Array<{
    word: string;
    start: number;
    end: number;
    confidence?: number;
    speaker_id?: string;
  }>;
}

export interface Track {
  id: string;
  name: string;
  type: TrackType;
  muted: boolean;
  locked: boolean;
  order: number;
  clips: Clip[];
  cues?: CaptionCue[];
  speaker_id?: string;
  language?: string;
  is_original?: boolean;
  source_track_id?: string;
  transitions?: Transition[];
}

export interface CanvasConfig {
  width: number;
  height: number;
  fps: number;
  aspect_ratio: '16:9' | '9:16' | '1:1' | '4:5';
}

export interface TimelineData {
  version: number;
  canvas: CanvasConfig;
  duration_seconds: number;
  tracks: Track[];
}

export interface Asset {
  id: string;
  project_id: string;
  file_name: string;
  mime_type: string;
  file_size_bytes: number;
  duration_seconds: number;
  width?: number;
  height?: number;
  fps?: number;
  video_codec?: string;
  audio_codec?: string;
  status: 'pending_upload' | 'processing' | 'ready' | 'failed';
  error_message?: string;
  storage_key?: string;
  thumbnail_url?: string;
  proxy_url?: string;
  waveform_url?: string;
  waveform_data?: {
    peaks: number[];
    duration: number;
    points_per_second: number;
  };
  created_at: string;
}

export interface Project {
  id: string;
  title: string;
  description?: string;
  aspect_ratio: '16:9' | '9:16' | '1:1' | '4:5';
  target_width: number;
  target_height: number;
  target_fps: number;
  active_timeline_id?: string;
  created_at: string;
  updated_at: string;
}

