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
  timeline_in: number;    // seconds on timeline
  timeline_out: number;   // seconds on timeline
  source_in: number;      // start cut point in source asset
  source_out: number;     // end cut point in source asset
  speed: number;          // playback speed multiplier (default 1.0)
  volume: number;         // audio gain (0.0 - 2.0, default 1.0)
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
  start: number;          // seconds
  end: number;            // seconds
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
  cues?: CaptionCue[];    // Populated if type === 'caption'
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

export type EditActionType = 
  | 'REMOVE_INTERVAL' 
  | 'SPLIT_CLIP' 
  | 'TRIM_CLIP' 
  | 'APPLY_ASPECT_RATIO' 
  | 'ADD_CAPTION_TRACK' 
  | 'REMOVE_SILENCE' 
  | 'ENHANCE_AUDIO'
  | 'MUTE_AUDIO'
  | 'CREATE_HIGHLIGHT'
  | 'REORDER_CLIPS'
  | 'ADD_TRANSITION';

export interface EditAction {
  action_type: EditActionType;
  description: string;
  parameters: Record<string, unknown>;
}

export interface ProposedEditPlan {
  id: string;
  project_id: string;
  user_prompt: string;
  summary: string;
  actions: EditAction[];
  estimated_duration_delta: number;
  affected_tracks: string[];
  needs_clarification?: boolean;
  clarification_question?: string;
  parent_plan_id?: string;
  validation_warnings?: string[];
}
