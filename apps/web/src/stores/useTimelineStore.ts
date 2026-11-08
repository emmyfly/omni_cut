import { create } from "zustand";
import { TimelineData, Track, Clip, Project, Asset } from "../types/timeline";

interface TimelineStore {
  project: Project | null;
  timeline: TimelineData | null;
  assets: Asset[];
  currentTime: number;
  isPlaying: boolean;
  zoom: number; // pixels per second
  selectedClipId: string | null;
  activeTool: 'media' | 'silence' | 'captions' | 'ai' | 'format' | 'trim';
  isDirty: boolean;

  // Undo / Redo History
  undoStack: TimelineData[];
  redoStack: TimelineData[];
  canUndo: boolean;
  canRedo: boolean;

  setProject: (project: Project) => void;
  setTimeline: (timeline: TimelineData) => void;
  setAssets: (assets: Asset[]) => void;
  setCurrentTime: (time: number) => void;
  setIsPlaying: (playing: boolean) => void;
  setZoom: (zoom: number) => void;
  setSelectedClipId: (id: string | null) => void;
  setActiveTool: (tool: 'media' | 'silence' | 'captions' | 'ai' | 'format' | 'trim') => void;

  // Editing Actions
  addClipToTrack: (asset: Asset, trackType?: 'video' | 'audio') => void;
  assignAssetToClip: (clipId: string, asset: Asset) => void;
  splitClipAtPlayhead: () => void;
  deleteSelectedClip: () => void;
  trimClip: (
    clipId: string, 
    sourceIn: number, 
    sourceOut: number, 
    timelineIn?: number, 
    timelineOut?: number
  ) => { success: boolean; error?: string };
  resetClipTrim: (clipId: string) => void;
  toggleTrackMute: (trackId: string) => void;
  setClipVolume: (clipId: string, volume: number) => void;
  toggleClipMute: (clipId: string) => void;
  setCanvasAspectRatio: (aspectRatio: '16:9' | '9:16' | '1:1' | '4:5') => void;

  // History controls
  undo: () => void;
  redo: () => void;

  // Offline recovery
  lastOfflineSavedAt: string | null;
  saveOfflineDraft: () => void;
  restoreOfflineDraft: () => boolean;
}

function calculateMaxDuration(tracks: Track[]): number {
  let maxDuration = 0;
  tracks.forEach((t) => {
    t.clips.forEach((c) => {
      if (c.timeline_out > maxDuration) maxDuration = c.timeline_out;
    });
    t.cues?.forEach((cue) => {
      if (cue.end > maxDuration) maxDuration = cue.end;
    });
  });
  return Math.round(maxDuration * 1000) / 1000;
}

export const useTimelineStore = create<TimelineStore>((set, get) => ({
  project: null,
  timeline: null,
  assets: [],
  currentTime: 0,
  isPlaying: false,
  zoom: 60, // 60px per second default
  selectedClipId: null,
  activeTool: "media",
  isDirty: false,
  undoStack: [],
  redoStack: [],
  canUndo: false,
  canRedo: false,

  setProject: (project) => set({ project }),
  setTimeline: (timeline) => set({ 
    timeline, 
    isDirty: false,
    undoStack: [],
    redoStack: [],
    canUndo: false,
    canRedo: false
  }),
  setAssets: (assets) => set({ assets }),
  setCurrentTime: (currentTime) => set({ currentTime: Math.max(0, currentTime) }),
  setIsPlaying: (isPlaying) => set({ isPlaying }),
  setZoom: (zoom) => set({ zoom: Math.min(200, Math.max(20, zoom)) }),
  setSelectedClipId: (selectedClipId) => set({ selectedClipId }),
  setActiveTool: (activeTool) => set({ activeTool }),

  undo: () => {
    const { timeline, undoStack, redoStack } = get();
    if (!timeline || undoStack.length === 0) return;

    const previous = undoStack[undoStack.length - 1];
    const newUndoStack = undoStack.slice(0, -1);
    const newRedoStack = [...redoStack, JSON.parse(JSON.stringify(timeline))];

    set({
      timeline: previous,
      undoStack: newUndoStack,
      redoStack: newRedoStack,
      canUndo: newUndoStack.length > 0,
      canRedo: true,
      isDirty: true,
    });
  },

  redo: () => {
    const { timeline, undoStack, redoStack } = get();
    if (!timeline || redoStack.length === 0) return;

    const next = redoStack[redoStack.length - 1];
    const newRedoStack = redoStack.slice(0, -1);
    const newUndoStack = [...undoStack, JSON.parse(JSON.stringify(timeline))];

    set({
      timeline: next,
      undoStack: newUndoStack,
      redoStack: newRedoStack,
      canUndo: true,
      canRedo: newRedoStack.length > 0,
      isDirty: true,
    });
  },

  addClipToTrack: (asset, trackType = "video") => {
    const { timeline, undoStack } = get();
    if (!timeline) return;

    const newUndoStack = [...undoStack.slice(-49), JSON.parse(JSON.stringify(timeline))];
    const tracks = [...timeline.tracks];
    let targetTrack = tracks.find((t) => t.type === trackType);

    if (!targetTrack) {
      targetTrack = {
        id: `trk_${trackType}_${Date.now()}`,
        name: `${trackType.charAt(0).toUpperCase() + trackType.slice(1)} Track`,
        type: trackType,
        muted: false,
        locked: false,
        order: tracks.length,
        clips: [],
      };
      tracks.push(targetTrack);
    }

    const lastClipEnd = targetTrack.clips.reduce(
      (max, c) => Math.max(max, c.timeline_out),
      0
    );
    const duration = asset.duration_seconds || 5.0;

    const newClip: Clip = {
      id: `clip_${Date.now()}_${Math.random().toString(36).substr(2, 5)}`,
      asset_id: asset.id,
      timeline_in: lastClipEnd,
      timeline_out: lastClipEnd + duration,
      source_in: 0,
      source_out: duration,
      speed: 1.0,
      volume: 1.0,
      name: asset.file_name,
    };

    targetTrack.clips = [...targetTrack.clips, newClip];
    const maxDuration = calculateMaxDuration(tracks);

    set({
      timeline: {
        ...timeline,
        duration_seconds: maxDuration,
        tracks,
      },
      selectedClipId: newClip.id,
      undoStack: newUndoStack,
      redoStack: [],
      canUndo: true,
      canRedo: false,
      isDirty: true,
    });
  },

  assignAssetToClip: (clipId: string, asset: Asset) => {
    const { timeline, undoStack } = get();
    if (!timeline) return;

    const newUndoStack = [...undoStack.slice(-49), JSON.parse(JSON.stringify(timeline))];
    const tracks = timeline.tracks.map((track) => {
      const clips = track.clips.map((clip) => {
        if (clip.id === clipId) {
          const clipLength = clip.timeline_out - clip.timeline_in;
          const maxSource = asset.duration_seconds || clipLength || 5.0;
          return {
            ...clip,
            asset_id: asset.id,
            name: asset.file_name,
            source_in: 0,
            source_out: Math.min(clipLength, maxSource),
          };
        }
        return clip;
      });
      return { ...track, clips };
    });

    set({
      timeline: { ...timeline, tracks },
      undoStack: newUndoStack,
      redoStack: [],
      canUndo: true,
      canRedo: false,
      isDirty: true,
    });
  },

  splitClipAtPlayhead: () => {
    const { timeline, currentTime, selectedClipId, undoStack } = get();
    if (!timeline) return;

    let modified = false;
    const tracks = timeline.tracks.map((track) => {
      const newClips: Clip[] = [];
      track.clips.forEach((clip) => {
        const shouldSplit =
          (!selectedClipId || clip.id === selectedClipId) &&
          currentTime > clip.timeline_in &&
          currentTime < clip.timeline_out;

        if (shouldSplit) {
          modified = true;
          const splitOffset = currentTime - clip.timeline_in;
          const sourceSplit = clip.source_in + splitOffset * clip.speed;

          const clipLeft: Clip = {
            ...clip,
            timeline_out: currentTime,
            source_out: sourceSplit,
          };

          const clipRight: Clip = {
            ...clip,
            id: `clip_${Date.now()}_${Math.random().toString(36).substr(2, 5)}`,
            timeline_in: currentTime,
            source_in: sourceSplit,
          };

          newClips.push(clipLeft, clipRight);
        } else {
          newClips.push(clip);
        }
      });
      return { ...track, clips: newClips };
    });

    if (modified) {
      const newUndoStack = [...undoStack.slice(-49), JSON.parse(JSON.stringify(timeline))];
      set({
        timeline: { ...timeline, tracks },
        undoStack: newUndoStack,
        redoStack: [],
        canUndo: true,
        canRedo: false,
        isDirty: true,
      });
    }
  },

  deleteSelectedClip: () => {
    const { timeline, selectedClipId, undoStack } = get();
    if (!timeline || !selectedClipId) return;

    const newUndoStack = [...undoStack.slice(-49), JSON.parse(JSON.stringify(timeline))];
    const tracks = timeline.tracks.map((track) => ({
      ...track,
      clips: track.clips.filter((c) => c.id !== selectedClipId),
    }));

    const maxDuration = calculateMaxDuration(tracks);

    set({
      timeline: {
        ...timeline,
        duration_seconds: maxDuration,
        tracks,
      },
      selectedClipId: null,
      undoStack: newUndoStack,
      redoStack: [],
      canUndo: true,
      canRedo: false,
      isDirty: true,
    });
  },

  trimClip: (clipId, sourceIn, sourceOut, timelineIn, timelineOut) => {
    const { timeline, assets, undoStack } = get();
    if (!timeline) return { success: false, error: "Timeline not loaded" };

    if (sourceIn < 0) return { success: false, error: "Start cut timestamp cannot be negative" };
    if (sourceOut <= sourceIn) return { success: false, error: "End cut timestamp must be greater than start cut" };

    let targetClip: Clip | null = null;
    let targetTrack: Track | null = null;
    for (const t of timeline.tracks) {
      for (const c of t.clips) {
        if (c.id === clipId) {
          targetClip = c;
          targetTrack = t;
          break;
        }
      }
      if (targetClip) break;
    }

    if (!targetClip || !targetTrack) return { success: false, error: "Clip not found on timeline" };

    const asset = assets.find((a) => a.id === targetClip?.asset_id);
    if (asset && asset.duration_seconds && sourceOut > (asset.duration_seconds + 0.05)) {
      return { 
        success: false, 
        error: `End timestamp (${sourceOut.toFixed(1)}s) exceeds source video duration (${asset.duration_seconds.toFixed(1)}s)` 
      };
    }

    const newUndoStack = [...undoStack.slice(-49), JSON.parse(JSON.stringify(timeline))];
    const newDuration = (sourceOut - sourceIn) / targetClip.speed;
    const startTl = timelineIn !== undefined ? Math.max(0, timelineIn) : targetClip.timeline_in;
    const endTl = timelineOut !== undefined ? timelineOut : (startTl + newDuration);

    const updatedTracks = timeline.tracks.map((track) => {
      if (track.id !== targetTrack?.id) return track;
      return {
        ...track,
        clips: track.clips.map((c) => {
          if (c.id !== clipId) return c;
          return {
            ...c,
            source_in: sourceIn,
            source_out: sourceOut,
            timeline_in: startTl,
            timeline_out: endTl,
          };
        }),
      };
    });

    const maxDuration = calculateMaxDuration(updatedTracks);

    set({
      timeline: {
        ...timeline,
        duration_seconds: maxDuration,
        tracks: updatedTracks,
      },
      undoStack: newUndoStack,
      redoStack: [],
      canUndo: true,
      canRedo: false,
      isDirty: true,
    });

    return { success: true };
  },

  resetClipTrim: (clipId) => {
    const { timeline, assets, undoStack } = get();
    if (!timeline) return;

    let targetClip: Clip | null = null;
    for (const t of timeline.tracks) {
      for (const c of t.clips) {
        if (c.id === clipId) {
          targetClip = c;
          break;
        }
      }
      if (targetClip) break;
    }
    if (!targetClip) return;

    const asset = assets.find((a) => a.id === targetClip?.asset_id);
    const fullDuration = asset?.duration_seconds || (targetClip.source_out - targetClip.source_in);

    const newUndoStack = [...undoStack.slice(-49), JSON.parse(JSON.stringify(timeline))];
    const updatedTracks = timeline.tracks.map((track) => ({
      ...track,
      clips: track.clips.map((c) => {
        if (c.id !== clipId) return c;
        return {
          ...c,
          source_in: 0,
          source_out: fullDuration,
          timeline_out: c.timeline_in + fullDuration,
        };
      }),
    }));

    const maxDuration = calculateMaxDuration(updatedTracks);

    set({
      timeline: {
        ...timeline,
        duration_seconds: maxDuration,
        tracks: updatedTracks,
      },
      undoStack: newUndoStack,
      redoStack: [],
      canUndo: true,
      canRedo: false,
      isDirty: true,
    });
  },

  toggleTrackMute: (trackId) => {
    const { timeline, undoStack } = get();
    if (!timeline) return;

    const newUndoStack = [...undoStack.slice(-49), JSON.parse(JSON.stringify(timeline))];
    const updatedTracks = timeline.tracks.map((track) => {
      if (track.id !== trackId) return track;
      return {
        ...track,
        muted: !track.muted,
      };
    });

    set({
      timeline: { ...timeline, tracks: updatedTracks },
      undoStack: newUndoStack,
      redoStack: [],
      canUndo: true,
      canRedo: false,
      isDirty: true,
    });
  },

  setClipVolume: (clipId, volume) => {
    const { timeline, undoStack } = get();
    if (!timeline) return;

    const safeVolume = Math.max(0, Math.min(2.0, volume));
    const newUndoStack = [...undoStack.slice(-49), JSON.parse(JSON.stringify(timeline))];
    const updatedTracks = timeline.tracks.map((track) => ({
      ...track,
      clips: track.clips.map((c) => {
        if (c.id !== clipId) return c;
        return { ...c, volume: safeVolume };
      }),
    }));

    set({
      timeline: { ...timeline, tracks: updatedTracks },
      undoStack: newUndoStack,
      redoStack: [],
      canUndo: true,
      canRedo: false,
      isDirty: true,
    });
  },

  toggleClipMute: (clipId) => {
    const { timeline, undoStack } = get();
    if (!timeline) return;

    let targetClip: Clip | null = null;
    for (const t of timeline.tracks) {
      for (const c of t.clips) {
        if (c.id === clipId) {
          targetClip = c;
          break;
        }
      }
      if (targetClip) break;
    }
    if (!targetClip) return;

    const newVolume = targetClip.volume > 0 ? 0 : 1.0;
    const newUndoStack = [...undoStack.slice(-49), JSON.parse(JSON.stringify(timeline))];

    const updatedTracks = timeline.tracks.map((track) => ({
      ...track,
      clips: track.clips.map((c) => {
        if (c.id !== clipId) return c;
        return { ...c, volume: newVolume };
      }),
    }));

    set({
      timeline: { ...timeline, tracks: updatedTracks },
      undoStack: newUndoStack,
      redoStack: [],
      canUndo: true,
      canRedo: false,
      isDirty: true,
    });
  },

  setCanvasAspectRatio: (aspectRatio) => {
    const { timeline, project, undoStack } = get();
    if (!timeline) return;

    const aspectMap: Record<string, { width: number; height: number }> = {
      "16:9": { width: 1920, height: 1080 },
      "9:16": { width: 1080, height: 1920 },
      "1:1": { width: 1080, height: 1080 },
      "4:5": { width: 1080, height: 1350 },
    };

    const dims = aspectMap[aspectRatio] || { width: 1920, height: 1080 };
    const newUndoStack = [...undoStack.slice(-49), JSON.parse(JSON.stringify(timeline))];

    set({
      timeline: {
        ...timeline,
        canvas: {
          ...timeline.canvas,
          aspect_ratio: aspectRatio,
          width: dims.width,
          height: dims.height,
        },
      },
      project: project ? {
        ...project,
        aspect_ratio: aspectRatio,
        target_width: dims.width,
        target_height: dims.height,
      } : null,
      undoStack: newUndoStack,
      redoStack: [],
      canUndo: true,
      canRedo: false,
      isDirty: true,
    });
  },

  lastOfflineSavedAt: null,

  saveOfflineDraft: () => {
    const { project, timeline } = get();
    if (!project || !timeline || typeof window === "undefined") return;
    try {
      const key = `omnicut_draft_${project.id}`;
      const payload = {
        savedAt: new Date().toISOString(),
        timeline,
        projectId: project.id
      };
      localStorage.setItem(key, JSON.stringify(payload));
      set({ lastOfflineSavedAt: payload.savedAt });
    } catch (e) {
      console.warn("Failed to save offline draft to localStorage:", e);
    }
  },

  restoreOfflineDraft: () => {
    const { project } = get();
    if (!project || typeof window === "undefined") return false;
    try {
      const key = `omnicut_draft_${project.id}`;
      const item = localStorage.getItem(key);
      if (!item) return false;
      const data = JSON.parse(item);
      if (data && data.timeline) {
        set({
          timeline: data.timeline,
          lastOfflineSavedAt: data.savedAt,
          isDirty: true
        });
        return true;
      }
    } catch (e) {
      console.warn("Failed to restore offline draft:", e);
    }
    return false;
  },
}));
