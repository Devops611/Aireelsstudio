/* AI Reels Studio — Real-Time 60fps Canvas Preview Engine
 * Pure Vanilla JS + HTML5 Canvas 2D + Web APIs.
 * Mirrors engine.py, visual_composer.py, motion3d.py, voice.py,
 * duration_policy.py, style_catalog.py, and projects.py in real time.
 */
(() => {
  'use strict';

  const $ = (id) => (typeof document !== 'undefined' ? document.getElementById(id) : null);
  const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));

  const DEMO_SCENES = [
    { narration: 'Preview your story in real time before rendering.', transition: 'fade', visual: 'orbit', visual_kind: 'auto', duration: 0 },
    { narration: 'Switch platform size, style, voice, and music mood live.', transition: 'fade', visual: 'orbit', visual_kind: 'auto', duration: 0 },
    { narration: 'Watch smooth camera motion, waveform bars, and karaoke captions.', transition: 'fade', visual: 'orbit', visual_kind: 'auto', duration: 0 },
  ];

  // Exact projects.py STYLES (hex without '#')
  const BASE_STYLES = {
    cinematic: { bg: '101124', accent: 'A78BFA' },
    minimal:   { bg: 'F4F4F4', accent: '243447' },
    neon:      { bg: '071A26', accent: '22D3EE' },
    bold:      { bg: '171717', accent: 'FACC15' },
  };

  // Exact engine.py ASPECT_RATIOS scaled to responsive logical canvas sizes
  const RATIOS = {
    '9:16': [540, 960],
    '16:9': [960, 540],
    '21:9': [960, 410],
    '1:1':  [540, 540],
    '4:5':  [540, 675],
  };

  // Exact engine.py _MUSIC_MOODS
  const MUSIC_MOODS = {
    cinematic:   { pulseHz: 1.0,  chordLen: 4.0, energy: 0.65, style: 'warm' },
    epic:        { pulseHz: 2.0,  chordLen: 3.2, energy: 0.95, style: 'punch' },
    upbeat:      { pulseHz: 3.0,  chordLen: 2.5, energy: 0.90, style: 'bright' },
    lofi:        { pulseHz: 0.85, chordLen: 4.5, energy: 0.50, style: 'chill' },
    corporate:   { pulseHz: 1.5,  chordLen: 3.5, energy: 0.60, style: 'clean' },
    documentary: { pulseHz: 0.5,  chordLen: 5.0, energy: 0.55, style: 'tension' },
  };

  // Exact visual_composer.py _TERMS (EN + BN)
  const VISUAL_TERMS = [
    ['model', 6, ['language model', 'local model', 'ai model', 'model', 'models', 'inference', 'gpu', 'neural', 'মডেল', 'মডেলের', 'মডেলটি', 'জিপিইউ', 'ইনফারেন্স', 'কৃত্রিম বুদ্ধিমত্তা']],
    ['voice', 4, ['narration', 'narrator', 'voice', 'voiceover', 'voice-over', 'audio', 'microphone', 'speech', 'sound', 'কণ্ঠ', 'কণ্ঠস্বর', 'বর্ণনা', 'ভয়েস', 'ভয়েস', 'অডিও', 'মাইক্রোফোন']],
    ['workflow', 4, ['workflow', 'connection', 'connect', 'connected', 'pipeline', 'steps', 'process', 'automation', 'ধাপ', 'ধাপে', 'ধাপটি', 'প্রক্রিয়া', 'প্রক্রিয়া', 'সংযোগ', 'সংযুক্ত', 'কর্মপ্রবাহ']],
    ['publishing', 5, ['publishing', 'publish', 'published', 'schedule', 'scheduled', 'calendar', 'upload', 'youtube', 'tiktok', 'instagram', 'facebook', 'linkedin', 'প্রকাশ', 'প্রকাশনা', 'সময়সূচি', 'সময়সূচি', 'ক্যালেন্ডার', 'আপলোড']],
    ['analytics', 5, ['analytics', 'metrics', 'metric', 'statistics', 'chart', 'engagement', 'dashboard', 'insights', 'বারচিত্র', 'বিশ্লেষণ', 'পরিসংখ্যান', 'চার্ট', 'ফলাফল', 'মেট্রিক']],
    ['education', 4, ['education', 'learning', 'learn', 'lesson', 'lessons', 'teach', 'teaching', 'book', 'books', 'study', 'শিক্ষা', 'শেখা', 'শিখুন', 'শিখতে', 'বই', 'বইটি', 'পড়াশোনা', 'পড়াশোনা', 'পাঠ', 'পাঠটি']],
    ['nature', 5, ['nature', 'leaf', 'leaves', 'plant', 'plants', 'tree', 'trees', 'forest', 'garden', 'ecology', 'প্রকৃতি', 'প্রকৃতির', 'পাতা', 'পাতার', 'গাছ', 'গাছের', 'বন', 'বনের', 'বাগান', 'বাগানের']],
    ['idea', 3, ['idea', 'ideas', 'brainstorm', 'brainstorming', 'inspiration', 'creative', 'creativity', 'ধারণা', 'ধারণাটি', 'ভাবনা', 'সৃজনশীল', 'সৃজনশীলতা', 'অনুপ্রেরণা']],
    ['video', 2, ['video', 'videos', 'reel', 'reels', 'film', 'storyboard', 'editing', 'cinema', 'clip', 'clips', 'ভিডিও', 'ভিডিওটি', 'ভিডিওর', 'রিল', 'রিলস', 'চলচ্চিত্র', 'স্টোরিবোর্ড']],
  ];

  const VISUAL_MATCHERS = VISUAL_TERMS.map(([kind, weight, terms], order) => ({
    kind,
    weight,
    order,
    matchers: terms.map((term) => {
      const norm = term.normalize('NFC').toLowerCase();
      const escaped = norm.split(/\s+/).map((p) => p.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('\\s+');
      const word = '[\\w\\u0980-\\u09ff]';
      return { term, re: new RegExp(`(?<!${word})${escaped}(?!${word})`, 'i') };
    }),
  }));

  // Deterministic particles & 3D starfield (matching motion3d.py seed 7)
  const particles = Array.from({ length: 28 }, (_, i) => ({
    x: (i * 0.37) % 1,
    y: (i * 0.61) % 1,
    r: 1.5 + (i % 5) * 1.1,
    sp: 0.012 + (i % 7) * 0.004,
    alpha: 0.14 + (i % 4) * 0.08,
  }));

  const STARS_3D = (() => {
    let s = 7;
    const next = () => {
      s = (s * 1664525 + 1013904223) >>> 0;
      return (s / 4294967296) * 4 - 2;
    };
    return Array.from({ length: 90 }, () => [next(), next(), next()]);
  })();

  const CUBE_VERTS = [];
  for (const x of [-0.65, 0.65]) {
    for (const y of [-0.65, 0.65]) {
      for (const z of [-0.65, 0.65]) {
        CUBE_VERTS.push([x, y, z]);
      }
    }
  }
  const CUBE_FACES = [
    [0, 1, 3, 2], [4, 6, 7, 5], [0, 4, 5, 1],
    [2, 3, 7, 6], [0, 2, 6, 4], [1, 5, 7, 3],
  ];

  const TORUS_MESH = (() => {
    const verts = [];
    const faces = [];
    const n = 28;
    const m = 12;
    for (let i = 0; i < n; i++) {
      const a = (2 * Math.PI * i) / n;
      const ca = Math.cos(a);
      const sa = Math.sin(a);
      for (let j = 0; j < m; j++) {
        const b = (2 * Math.PI * j) / m;
        const r = 0.78 + 0.25 * Math.cos(b);
        verts.push([r * ca, r * sa, 0.25 * Math.sin(b)]);
        faces.push([
          i * m + j,
          ((i + 1) % n) * m + j,
          ((i + 1) % n) * m + ((j + 1) % m),
          i * m + ((j + 1) % m),
        ]);
      }
    }
    return { verts, faces };
  })();

  // Playback & Engine State
  let playing = false;
  let rafId = 0;
  let startTs = 0;
  let elapsed = 0;
  let lastSceneIdx = -1;
  let voiceOn = false;
  let modeState = 'live';
  let latestSnapshot = null;
  let lastProjectEditEpoch = null;
  let cachedPlan = null;

  // Subscribers & Transient Wan Clips & Media Cache
  const subscribers = new Set();
  const transientWanClips = new Map(); // Map<number, { url, label, mediaAssetIdAtAttach }>
  const mediaCache = new Map(); // Bounded max 24 entries
  const MAX_MEDIA_CACHE = 24;
  const styleRecipeCache = new Map(); // id -> recipe detail
  const styleRecipeFetching = new Set();
  const MAX_STYLE_CACHE = 48;

  // Reusable offscreen canvases for transitions
  let outCanvas = null;
  let inCanvas = null;

  // Cached DOM state to avoid layout thrashing in rAF
  let lastUiTime = '';
  let lastUiScrub = '';
  let lastUiPlayLabel = '';
  let lastNotifiedKey = '';
  let resizeObserver = null;
  let resizeScheduled = false;

  // --- Color & Palette Helpers (visual_composer.py + style_catalog.py + engine.py) ---
  function hexToRgb(hex) {
    const clean = String(hex || '').replace(/^#/, '');
    if (!/^[0-9a-fA-F]{6}$/.test(clean)) return [16, 17, 36];
    return [
      parseInt(clean.slice(0, 2), 16),
      parseInt(clean.slice(2, 4), 16),
      parseInt(clean.slice(4, 6), 16),
    ];
  }

  function rgbToCss(rgb, alpha = 1) {
    const r = clamp(Math.round(rgb[0]), 0, 255);
    const g = clamp(Math.round(rgb[1]), 0, 255);
    const b = clamp(Math.round(rgb[2]), 0, 255);
    return alpha >= 1 ? `rgb(${r},${g},${b})` : `rgba(${r},${g},${b},${alpha})`;
  }

  function mixRgb(a, b, ratio) {
    return [
      Math.round(a[0] * (1 - ratio) + b[0] * ratio),
      Math.round(a[1] * (1 - ratio) + b[1] * ratio),
      Math.round(a[2] * (1 - ratio) + b[2] * ratio),
    ];
  }

  function srgbLuminance(hex) {
    const rgb = Array.isArray(hex) ? hex : hexToRgb(hex);
    const linear = rgb.map((c) => {
      const v = c / 255;
      return v <= 0.04045 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4);
    });
    return linear[0] * 0.2126 + linear[1] * 0.7152 + linear[2] * 0.0722;
  }

  function srgbContrast(a, b) {
    const la = srgbLuminance(a);
    const lb = srgbLuminance(b);
    return (Math.max(la, lb) + 0.05) / (Math.min(la, lb) + 0.05);
  }

  function buildPalette(bgHex, fgHex) {
    const bg = hexToRgb(bgHex);
    const rawAccent = hexToRgb(fgHex);
    const light = (bg[0] + bg[1] + bg[2]) / 3 > 155;
    const ink = light ? [42, 36, 30] : [249, 246, 242];
    const diff = Math.abs(bg[0] - rawAccent[0]) + Math.abs(bg[1] - rawAccent[1]) + Math.abs(bg[2] - rawAccent[2]);
    const accent = diff < 100 ? ink : rawAccent;
    const bgTop = mixRgb(bg, ink, 0.018);
    const glow = mixRgb(accent, light ? [14, 165, 233] : [56, 189, 248], 0.35);
    const headline = srgbContrast(bg, [24, 35, 53]) >= srgbContrast(bg, [247, 248, 252])
      ? '#182335'
      : '#F7F8FC';
    return {
      bgHex,
      fgHex,
      light,
      bg,
      bgTop,
      accent,
      glow,
      ink,
      headline,
      panel: mixRgb(bg, ink, 0.055),
      fill: mixRgb(bg, accent, 0.12),
      line: mixRgb(bg, ink, 0.22),
      muted: mixRgb(bg, ink, 0.5),
      shadow: mixRgb(bg, [0, 0, 0], 0.16),
    };
  }

  function cacheStyleRecipePalette(id, palette) {
    const rid = Number(id);
    if (!Number.isInteger(rid) || rid < 1 || rid > 630) return false;
    if (!Array.isArray(palette) || palette.length < 2) return false;
    const clean = palette.map((c) => String(c || '').replace(/^#/, '')).filter((c) => /^[0-9a-fA-F]{6}$/.test(c));
    if (clean.length < 2) return false;
    if (styleRecipeCache.size >= MAX_STYLE_CACHE && !styleRecipeCache.has(rid)) {
      const firstKey = styleRecipeCache.keys().next().value;
      styleRecipeCache.delete(firstKey);
    }
    styleRecipeCache.set(rid, { id: rid, palette: clean });
    return true;
  }

  function fetchStyleRecipeOnce(id) {
    const rid = Number(id);
    if (!Number.isInteger(rid) || rid < 1 || rid > 630) return;
    if (styleRecipeCache.has(rid) || styleRecipeFetching.has(rid) || typeof fetch !== 'function') return;
    styleRecipeFetching.add(rid);
    fetch(`/api/style-library/${rid}`, { credentials: 'same-origin', cache: 'no-store' })
      .then((res) => (res.ok ? res.json() : null))
      .then((data) => {
        if (data && cacheStyleRecipePalette(rid, data.palette)) {
          if (!playing) renderNow();
        }
      })
      .catch(() => {})
      .finally(() => {
        styleRecipeFetching.delete(rid);
      });
  }

  function resolveSceneColors(scene, baseBg, baseFg) {
    let bg = baseBg;
    let fg = baseFg;
    const rid = scene?.style_recipe_id;
    const mode = scene?.style_recipe_mode || 'reference';
    const inlinePal = scene?.style_review?.palette || scene?.style_detail?.palette;
    if (Number.isInteger(rid) && inlinePal) {
      cacheStyleRecipePalette(rid, inlinePal);
    }
    if (Number.isInteger(rid) && mode === 'palette') {
      const review = scene.style_review;
      if (review?.palette_applied && /^[0-9a-fA-F]{6}$/.test(review.background || '') && /^[0-9a-fA-F]{6}$/.test(review.foreground || '')) {
        return { bg: review.background, fg: review.foreground };
      }
      const pal = inlinePal || styleRecipeCache.get(rid)?.palette;
      if (Array.isArray(pal) && pal.length >= 2) {
        const cleanPal = pal.map((c) => String(c).replace(/^#/, '')).filter((c) => /^[0-9a-fA-F]{6}$/.test(c));
        if (cleanPal.length >= 2) {
          bg = cleanPal[0];
          let bestFg = cleanPal[1];
          let bestContrast = srgbContrast(bg, bestFg);
          for (let i = 2; i < cleanPal.length; i++) {
            const c = srgbContrast(bg, cleanPal[i]);
            if (c > bestContrast) {
              bestContrast = c;
              bestFg = cleanPal[i];
            }
          }
          if (bestContrast < 3.0) {
            bestFg = srgbContrast(bg, 'FFFFFF') >= srgbContrast(bg, '000000') ? 'FFFFFF' : '000000';
          }
          fg = bestFg;
        }
      } else {
        fetchStyleRecipeOnce(rid);
      }
    }
    return { bg, fg };
  }

  // --- Data Ingestion & Scene Alignment (§4.1) ---
  function readDomSettings() {
    const s = latestSnapshot?.document?.settings || {};
    const str = (id, fallback) => {
      const el = $(id);
      return el ? el.value : (s[id] ?? fallback);
    };
    const num = (id, fallback) => {
      const el = $(id);
      if (el && el.value !== '') {
        const n = Number(el.value);
        if (Number.isFinite(n)) return n;
      }
      return Number.isFinite(s[id]) ? s[id] : fallback;
    };
    const chk = (id, fallback) => {
      const el = $(id);
      return el ? Boolean(el.checked) : (s[id] ?? fallback);
    };

    const rawScript = ($('s')?.value ?? s.script ?? '').trim();
    const title = (($('t')?.value ?? s.title ?? '') || 'AI REELS STUDIO').trim().toUpperCase();
    const style = str('style', 'cinematic') || 'cinematic';
    const transition = str('transition', 'fade') || 'fade';
    const ratio = str('aspect_ratio', '9:16') || '9:16';
    const captions = str('caption_mode', 'karaoke') || 'karaoke';
    const targetSeconds = num('target-seconds', num('target_seconds', 0));
    const pacingMode = $('pacing-mode')?.value || s.pacing_mode || 'exact';
    const musicMood = str('music_mood', 'cinematic') || 'cinematic';
    const language = str('language', 'en') || 'en';
    const speed = clamp(num('speed', 0), -30, 30);
    const music = chk('music', true);
    const sfx = chk('sfx', true);
    const voiceVolume = clamp(num('voice_volume', 1), 0, 2);
    const musicVolume = clamp(num('music_volume', 1), 0, 2);
    const refStyleId = $('refstyle')?.value ?? s.reference_style ?? '';

    return {
      rawScript,
      title,
      style,
      transition,
      ratio: RATIOS[ratio] ? ratio : '9:16',
      captions,
      targetSeconds,
      pacingMode,
      musicMood: MUSIC_MOODS[musicMood] ? musicMood : 'cinematic',
      language,
      speed,
      music,
      sfx,
      voiceVolume,
      musicVolume,
      refStyleId,
    };
  }

  function resolveScenes(settings) {
    const snapScenes = Array.isArray(latestSnapshot?.scenes) ? latestSnapshot.scenes : [];
    const lines = settings.rawScript
      ? settings.rawScript.split(/\r?\n/).map((l) => l.trim()).filter(Boolean)
      : [];

    if (!snapScenes.length && !lines.length) {
      return DEMO_SCENES.map((sc) => ({ ...sc }));
    }

    if (snapScenes.length) {
      if (!lines.length) {
        return snapScenes.map((sc) => ({ ...sc }));
      }
      const V = window.StudioVideo;
      if (V?.aligned && V.aligned(settings.rawScript, snapScenes)) {
        return snapScenes.map((sc) => ({ ...sc }));
      }
      if (lines.length === snapScenes.length) {
        return snapScenes.map((sc, i) => ({
          ...sc,
          narration: lines[i] || sc.narration || '',
        }));
      }
      // Temporarily unaligned while user edits #s directly: preserve matching index metadata where narration matches
      return lines.map((line, i) => {
        const candidate = snapScenes[i];
        if (candidate && (candidate.narration || '').trim() === line) {
          return { ...candidate };
        }
        return {
          narration: line,
          transition: settings.transition,
          visual: 'orbit',
          visual_kind: 'auto',
          duration: 0,
        };
      });
    }

    return lines.map((line) => ({
      narration: line,
      transition: settings.transition,
      visual: 'orbit',
      visual_kind: 'auto',
      duration: 0,
    }));
  }

  function estimateSceneSpeechSeconds(text, speed) {
    const words = String(text || '').trim().split(/\s+/).filter(Boolean);
    if (!words.length) return 0;
    const rate = (155 * (1 + clamp(speed, -30, 30) / 100)) / 60;
    const units = words.reduce((sum, w) => sum + Math.max(1.0, Array.from(w).length / 6.0), 0);
    const punctCount = (text.match(/[.!?।！？…]/g) || []).length;
    const commaCount = (text.match(/[,;:，؛]/g) || []).length;
    return Math.round((units / rate + punctCount * 0.16 + commaCount * 0.08) * 100) / 100;
  }

  function buildTimelinePlan() {
    const settings = readDomSettings();
    const scenes = resolveScenes(settings);
    const B = window.StudioWorkbench;
    const activeProject = latestSnapshot?.projects?.find((p) => p.id === latestSnapshot.active) || null;
    const wbPlan = (B?.timeline && latestSnapshot && latestSnapshot.scenes?.length === scenes.length)
      ? B.timeline(latestSnapshot)
      : null;

    const speeches = scenes.map((sc) => estimateSceneSpeechSeconds(sc.narration, settings.speed));
    let clips = [];
    let totalDuration = 0;
    let basis = 'untimed';

    if (wbPlan && (wbPlan.basis === 'measured' || wbPlan.basis === 'estimated') && wbPlan.clips.length === scenes.length && wbPlan.total > 0) {
      basis = wbPlan.basis;
      totalDuration = wbPlan.total;
      clips = wbPlan.clips.map((c, i) => {
        const speechSec = basis === 'measured'
          ? (activeProject?.scene_timing?.[i]?.narration_seconds ?? speeches[i])
          : (latestSnapshot?.fit?.scenes?.[i]?.estimated_speech_seconds ?? speeches[i]);
        return {
          index: i,
          start: c.start,
          duration: c.seconds,
          end: c.start + c.seconds,
          speech: Math.min(c.seconds, Math.max(0.4, speechSec)),
        };
      });
    } else {
      const target = settings.targetSeconds > 0 ? Math.min(240, settings.targetSeconds) : 0;
      const tail = (settings.pacingMode === 'exact' && target > 0) ? 0.1 : 0.55;
      const req = scenes.map((sc, i) => Math.max(Number(sc.duration) || 0, speeches[i] + tail));
      const sumReq = req.reduce((a, b) => a + b, 0);
      let durations = req.slice();

      if (settings.pacingMode === 'exact' && target > 0) {
        if (sumReq < target) {
          const spare = target - sumReq;
          const weights = speeches.map((v) => Math.max(0.01, v));
          const weightSum = weights.reduce((a, b) => a + b, 0) || 1;
          durations = req.map((r, i) => r + spare * (weights[i] / weightSum));
          totalDuration = target;
        } else {
          totalDuration = Math.min(240, Math.max(0.1, sumReq));
          if (sumReq > 240) {
            const k = 240 / sumReq;
            durations = req.map((r) => r * k);
          }
        }
      } else {
        if (settings.pacingMode === 'natural' && sumReq < 1 && durations.length) {
          durations[durations.length - 1] += 1 - sumReq;
        }
        const rawTotal = durations.reduce((a, b) => a + b, 0);
        totalDuration = Math.min(240, Math.max(0.1, rawTotal));
        if (rawTotal > 240) {
          const k = 240 / rawTotal;
          durations = durations.map((d) => d * k);
        }
      }

      let cursor = 0;
      clips = durations.map((dur, i) => {
        const start = cursor;
        cursor += dur;
        return {
          index: i,
          start,
          duration: dur,
          end: cursor,
          speech: Math.min(dur, speeches[i]),
        };
      });
      totalDuration = cursor || 1;
    }

    // Resolve project base colors + optional #refstyle
    const baseStyle = BASE_STYLES[settings.style] || BASE_STYLES.cinematic;
    let baseBg = baseStyle.bg;
    let baseFg = baseStyle.accent;
    let refStyle = null;
    if (settings.refStyleId && window.StudioCreator?.styles) {
      try {
        const list = window.StudioCreator.styles();
        refStyle = Array.isArray(list) ? list.find((item) => item.id === settings.refStyleId) : null;
        if (refStyle && /^[0-9a-fA-F]{6}$/.test(refStyle.background || '') && /^[0-9a-fA-F]{6}$/.test(refStyle.foreground || '')) {
          baseBg = refStyle.background;
          baseFg = refStyle.foreground;
        }
      } catch (_) {}
    }

    return {
      settings,
      scenes,
      clips,
      totalDuration: Math.max(0.1, totalDuration),
      basis,
      activeProject,
      baseBg,
      baseFg,
      refStyle,
    };
  }

  // --- Keyword Matching & Headlines (visual_composer.py) ---
  function computeHeadline(scene) {
    const raw = (scene?.headline || '').trim();
    if (raw) return Array.from(raw).slice(0, 72).join('');
    const normalized = String(scene?.narration || '').replace(/\s+/g, ' ').trim();
    if (!normalized) return 'AI Reels Studio';
    const first = normalized.split(/(?<=[.!?।])\s+/)[0] || normalized;
    const chars = Array.from(first);
    if (chars.length <= 72) {
      return first.replace(/[.!। ]+$/, '') || first;
    }
    const prefix = chars.slice(0, 71).join('');
    const lastSpace = prefix.lastIndexOf(' ');
    const cut = lastSpace >= 0
      ? prefix.slice(0, lastSpace)
      : prefix.replace(/[\p{M}\u200c\u200d]+$/u, '');
    return cut.replace(/[ ,;:]+$/, '') + '…';
  }

  function resolveSceneMedia(sceneIdx, scene) {
    if (transientWanClips.has(sceneIdx)) {
      const entry = transientWanClips.get(sceneIdx);
      const currentMediaId = scene?.media_asset_id || '';
      if (currentMediaId === entry.mediaAssetIdAtAttach) {
        return {
          kind: 'video',
          url: entry.url,
          fit: scene?.media_fit || 'cover',
          start: 0,
          label: entry.label || 'Wan 2.2 clip',
          isWan: true,
        };
      }
      // media_asset_id changed after attachment -> clear stale transient Wan entry
      const cached = mediaCache.get(entry.url);
      if (cached?.el && cached.kind === 'video') {
        try { cached.el.pause(); } catch (_) {}
      }
      transientWanClips.delete(sceneIdx);
    }

    if (scene?.media_asset_id) {
      const assets = window.StudioWorkbenchUI?.assets;
      const asset = Array.isArray(assets) ? assets.find((a) => a.id === scene.media_asset_id) : null;
      const kind = asset?.kind || scene.media_review?.kind || 'image';
      return {
        kind,
        url: asset?.url || `/media/${scene.media_asset_id}/content`,
        fit: scene.media_fit || 'cover',
        start: Number(scene.media_start) || 0,
        label: asset?.name || 'Imported media',
        isWan: false,
      };
    }
    return null;
  }

  function resolveVisualKind(sceneIdx, scene) {
    const media = resolveSceneMedia(sceneIdx, scene);
    if (media) return { kind: 'imported_media', media };

    const explicit = scene?.visual_kind || 'auto';
    if (explicit !== 'auto') return { kind: explicit, media: null };

    if (scene?.visual === 'cube3d' || scene?.visual === 'torus3d') {
      return { kind: scene.visual, media: null };
    }

    if (scene?.visual_review?.kind && scene.visual_review.kind !== 'auto') {
      return { kind: scene.visual_review.kind, media: null };
    }

    const normalized = String(scene?.narration || '').normalize('NFC').toLowerCase();
    let best = null;
    for (const item of VISUAL_MATCHERS) {
      let minPos = Infinity;
      let count = 0;
      for (const { re } of item.matchers) {
        const m = re.exec(normalized);
        if (m) {
          count += 1;
          if (m.index < minPos) minPos = m.index;
        }
      }
      if (count > 0) {
        const score = item.weight * 100 + Math.min(count, 20);
        if (
          !best ||
          score > best.score ||
          (score === best.score && minPos < best.minPos) ||
          (score === best.score && minPos === best.minPos && item.order < best.order)
        ) {
          best = { kind: item.kind, score, minPos, order: item.order };
        }
      }
    }
    return { kind: best ? best.kind : 'typography', media: null };
  }

  // --- Media Cache & Video Sync (§4.9) ---
  function isCrossOriginUrl(url) {
    try {
      const parsed = new URL(url, window.location?.href || 'http://localhost');
      return parsed.origin !== (window.location?.origin || '');
    } catch (_) {
      return false;
    }
  }

  function evictMediaIfNeeded() {
    while (mediaCache.size >= MAX_MEDIA_CACHE) {
      const oldestKey = mediaCache.keys().next().value;
      const entry = mediaCache.get(oldestKey);
      if (entry?.el && entry.kind === 'video') {
        try {
          entry.el.pause();
          entry.el.removeAttribute('src');
          entry.el.load();
        } catch (_) {}
      }
      mediaCache.delete(oldestKey);
    }
  }

  function getMediaEntry(url, kind) {
    if (mediaCache.has(url)) {
      const existing = mediaCache.get(url);
      // Refresh LRU position
      mediaCache.delete(url);
      mediaCache.set(url, existing);
      if (existing.kind === kind) return existing;
    }

    evictMediaIfNeeded();
    const entry = { url, kind, el: null, failed: false, tainted: false };
    if (typeof document === 'undefined') return entry;

    if (kind === 'video') {
      const vid = document.createElement('video');
      vid.muted = true;
      vid.playsInline = true;
      vid.preload = 'auto';
      if (isCrossOriginUrl(url)) vid.crossOrigin = 'anonymous';
      const redraw = () => { if (!playing) renderNow(); };
      vid.addEventListener('loadeddata', redraw);
      vid.addEventListener('canplay', redraw);
      vid.addEventListener('seeked', redraw);
      vid.addEventListener('error', () => {
        entry.failed = true;
        if (!playing) renderNow();
      });
      vid.src = url;
      entry.el = vid;
    } else {
      const img = new Image();
      if (isCrossOriginUrl(url)) img.crossOrigin = 'anonymous';
      img.addEventListener('load', () => { if (!playing) renderNow(); });
      img.addEventListener('error', () => {
        entry.failed = true;
        if (!playing) renderNow();
      });
      img.src = url;
      entry.el = img;
    }

    mediaCache.set(url, entry);
    return entry;
  }

  function pauseInactiveVideos(activeUrls) {
    for (const entry of mediaCache.values()) {
      if (entry.kind === 'video' && entry.el && !activeUrls.has(entry.url)) {
        if (!entry.el.paused) {
          try { entry.el.pause(); } catch (_) {}
        }
      }
    }
  }

  function pauseAllVideos() {
    for (const entry of mediaCache.values()) {
      if (entry.kind === 'video' && entry.el && !entry.el.paused) {
        try { entry.el.pause(); } catch (_) {}
      }
    }
  }

  // --- Vector Artwork & 3D Primitives (§4.6) ---
  function roundRectPath(ctx, x, y, w, h, r) {
    const rad = Math.max(0, Math.min(r, w / 2, h / 2));
    ctx.beginPath();
    ctx.moveTo(x + rad, y);
    ctx.lineTo(x + w - rad, y);
    ctx.quadraticCurveTo(x + w, y, x + w, y + rad);
    ctx.lineTo(x + w, y + h - rad);
    ctx.quadraticCurveTo(x + w, y + h, x + w - rad, y + h);
    ctx.lineTo(x + rad, y + h);
    ctx.quadraticCurveTo(x, y + h, x, y + h - rad);
    ctx.lineTo(x, y + rad);
    ctx.quadraticCurveTo(x, y, x + rad, y);
    ctx.closePath();
  }

  function drawRoundBox(ctx, x1, y1, x2, y2, r, fill, stroke, lineW = 2) {
    roundRectPath(ctx, x1, y1, x2 - x1, y2 - y1, r);
    if (fill) {
      ctx.fillStyle = fill;
      ctx.fill();
    }
    if (stroke) {
      ctx.strokeStyle = stroke;
      ctx.lineWidth = lineW;
      ctx.stroke();
    }
  }

  function drawPolyline(ctx, pts, color, width = 6, closed = false, fill = null) {
    if (!pts.length) return;
    ctx.beginPath();
    ctx.moveTo(pts[0][0], pts[0][1]);
    for (let i = 1; i < pts.length; i++) ctx.lineTo(pts[i][0], pts[i][1]);
    if (closed) ctx.closePath();
    if (fill) {
      ctx.fillStyle = fill;
      ctx.fill();
    }
    if (color) {
      ctx.strokeStyle = color;
      ctx.lineWidth = width;
      ctx.lineCap = 'round';
      ctx.lineJoin = 'round';
      ctx.stroke();
    }
  }

  function drawCircle(ctx, cx, cy, r, fill, stroke, lineW = 3) {
    ctx.beginPath();
    ctx.arc(cx, cy, Math.max(1, r), 0, Math.PI * 2);
    if (fill) {
      ctx.fillStyle = fill;
      ctx.fill();
    }
    if (stroke) {
      ctx.strokeStyle = stroke;
      ctx.lineWidth = lineW;
      ctx.stroke();
    }
  }

  function drawCard(ctx, x1, y1, x2, y2, pal, r = 32) {
    drawRoundBox(ctx, x1, y1 + 12, x2, y2 + 12, r, rgbToCss(pal.shadow), null);
    drawRoundBox(ctx, x1, y1, x2, y2, r, rgbToCss(pal.panel), rgbToCss(pal.line), 2);
  }

  function drawArrow(ctx, x1, y1, x2, y2, color, width = 5, head = 13) {
    drawPolyline(ctx, [[x1, y1], [x2, y2]], color, width);
    const angle = Math.atan2(y2 - y1, x2 - x1);
    const p1 = [x2 - head * Math.cos(angle - 0.6), y2 - head * Math.sin(angle - 0.6)];
    const p2 = [x2 - head * Math.cos(angle + 0.6), y2 - head * Math.sin(angle + 0.6)];
    drawPolyline(ctx, [p1, [x2, y2], p2], color, width);
  }

  function cubicBezierPoints(a, b, c, d, count = 24) {
    const pts = [];
    for (let i = 0; i < count; i++) {
      const t = i / (count - 1);
      const u = 1 - t;
      pts.push([
        u * u * u * a[0] + 3 * u * u * t * b[0] + 3 * u * t * t * c[0] + t * t * t * d[0],
        u * u * u * a[1] + 3 * u * u * t * b[1] + 3 * u * t * t * c[1] + t * t * t * d[1],
      ]);
    }
    return pts;
  }

  function drawVisualKindArtwork(ctx, kind, artBox, pal, localT, elapsedSec, audioLevel, transition) {
    // Draw in virtual 880x660 art space centered at (540, 930) matching visual_composer.py
    const scale = Math.min(artBox.w / 880, artBox.h / 660);
    const cx = artBox.x + artBox.w / 2;
    const cy = artBox.y + artBox.h / 2;
    const acc = rgbToCss(pal.accent);
    const ink = rgbToCss(pal.ink);
    const fill = rgbToCss(pal.fill);
    const muted = rgbToCss(pal.muted);
    const bgCss = rgbToCss(pal.bg);

    ctx.save();
    ctx.translate(cx, cy);
    ctx.scale(scale, scale);
    ctx.translate(-540, -930);

    if (kind === 'idea') {
      const arc = [];
      for (let i = 0; i <= 48; i++) {
        const ang = ((135 + (270 * i) / 48) * Math.PI) / 180;
        arc.push([540 + 145 * Math.cos(ang), 825 + 145 * Math.sin(ang)]);
      }
      arc.push([602, 993], [478, 993]);
      drawPolyline(ctx, arc, acc, 7, true, fill);
      drawPolyline(ctx, [
        [510, 990], [510, 900], [485, 865], [540, 892], [595, 865], [570, 900], [570, 990],
      ], ink, 6);
      drawRoundBox(ctx, 478, 996, 602, 1035, 12, acc);
      drawRoundBox(ctx, 488, 1048, 592, 1072, 10, acc);
      drawRoundBox(ctx, 510, 1085, 570, 1101, 8, acc);
      const rayPulse = 0.8 + 0.2 * Math.sin(elapsedSec * 3.0);
      for (const deg of [-150, -105, -60, -15, 180]) {
        const a = (deg * Math.PI) / 180;
        drawPolyline(ctx, [
          [540 + 184 * Math.cos(a), 825 + 184 * Math.sin(a)],
          [540 + (184 + 29 * rayPulse) * Math.cos(a), 825 + (184 + 29 * rayPulse) * Math.sin(a)],
        ], muted, 5);
      }
    } else if (kind === 'workflow') {
      [265, 540, 815].forEach((center, idx) => {
        drawCard(ctx, center - 110, 756, center + 110, 1068, pal, 28);
        drawRoundBox(ctx, center - 42, 801, center + 42, 815, 7, acc);
        if (idx === 0) {
          drawRoundBox(ctx, center - 48, 858, center + 48, 989, 14, fill, acc, 4);
          for (const [y, len] of [[895, 53], [920, 53], [945, 34]]) {
            drawPolyline(ctx, [[center - 26, y], [center - 26 + len, y]], ink, 5);
          }
        } else if (idx === 1) {
          for (const [dx, sy] of [[-36, 890], [0, 943], [36, 908]]) {
            drawPolyline(ctx, [[center + dx, 864], [center + dx, 987]], muted, 5);
            drawRoundBox(ctx, center + dx - 12, sy - 12, center + dx + 12, sy + 12, 6, acc);
          }
        } else {
          drawCircle(ctx, center, 925, 59, fill, acc, 4);
          drawPolyline(ctx, [[center - 28, 925], [center - 7, 946], [center + 32, 902]], ink, 8);
        }
      });
      drawArrow(ctx, 386, 914, 419, 914, acc, 4, 11);
      drawArrow(ctx, 661, 914, 694, 914, acc, 4, 11);
    } else if (kind === 'model') {
      drawCard(ctx, 370, 740, 710, 1090, pal, 36);
      drawRoundBox(ctx, 407, 778, 673, 1052, 24, fill, acc, 5);
      for (let y = 788; y < 1050; y += 52) {
        drawPolyline(ctx, [[344, y], [370, y]], acc, 8);
        drawPolyline(ctx, [[710, y], [736, y]], acc, 8);
      }
      for (let x = 423; x < 676; x += 50) {
        drawPolyline(ctx, [[x, 714], [x, 740]], acc, 8);
        drawPolyline(ctx, [[x, 1090], [x, 1116]], acc, 8);
      }
      const nodes = [
        [460, 858], [460, 970], [540, 825], [540, 914],
        [540, 1003], [620, 858], [620, 970],
      ];
      for (const [a, b] of [[0, 2], [0, 3], [1, 3], [1, 4], [2, 5], [3, 5], [3, 6], [4, 6]]) {
        drawPolyline(ctx, [nodes[a], nodes[b]], muted, 3);
      }
      for (const [nx, ny] of nodes) {
        drawCircle(ctx, nx, ny, 13, acc);
        drawCircle(ctx, nx, ny, 5, ink);
      }
      for (const [x1, y1, x2, y2] of [[146, 844, 292, 986], [788, 844, 934, 986]]) {
        drawCard(ctx, x1, y1, x2, y2, pal, 22);
        for (const [dy, len] of [[37, 72], [70, 52], [103, 64]]) {
          drawRoundBox(ctx, x1 + 26, y1 + dy, x1 + 26 + len, y1 + dy + 7, 3, muted);
        }
      }
      drawArrow(ctx, 303, 915, 335, 915, acc, 4, 11);
      drawArrow(ctx, 745, 915, 777, 915, acc, 4, 11);
    } else if (kind === 'voice') {
      drawRoundBox(ctx, 239, 750, 371, 958, 65, fill, acc, 6);
      for (const y of [808, 839, 870]) {
        drawPolyline(ctx, [[276, y], [334, y]], muted, 5);
      }
      ctx.beginPath();
      ctx.ellipse(305, 920, 102, 92, 0, 0, Math.PI);
      ctx.strokeStyle = ink;
      ctx.lineWidth = 6;
      ctx.stroke();
      drawPolyline(ctx, [[203, 884], [203, 920]], ink, 6);
      drawPolyline(ctx, [[407, 884], [407, 920]], ink, 6);
      drawPolyline(ctx, [[305, 1012], [305, 1080]], ink, 7);
      drawRoundBox(ctx, 249, 1080, 361, 1093, 6, acc);
      drawRoundBox(ctx, 451, 755, 934, 1090, 32, rgbToCss(pal.panel), rgbToCss(pal.line), 2);
      for (let bar = 0; bar < 29; bar++) {
        const env = 0.3 + 0.7 * Math.pow(Math.sin((Math.PI * (bar + 1)) / 30), 1.4);
        const harm = 0.5 + 0.5 * Math.abs(Math.sin(bar * 1.17 + elapsedSec * 4.0));
        const bh = Math.max(3, Math.round(110 * audioLevel * env * harm));
        const bx = 491 + bar * 14;
        drawRoundBox(ctx, bx, 923 - bh, bx + 6, 923 + bh, 3, acc);
      }
    } else if (kind === 'video') {
      const frames = [[158, 772, 1099], [430, 704, 1133], [702, 772, 1099]];
      frames.forEach(([x, y, bottom], idx) => {
        drawCard(ctx, x, y, x + 220, bottom, pal, 26);
        drawRoundBox(ctx, x + 19, y + 37, x + 201, bottom - 56, 16, fill);
        const pCx = x + 110;
        const pCy = (y + 37 + bottom - 56) / 2;
        drawCircle(ctx, pCx, pCy, idx === 1 ? 39 : 31, null, acc, 3);
        drawPolyline(ctx, [
          [pCx - 9, pCy - 16], [pCx - 9, pCy + 16], [pCx + 17, pCy],
        ], null, 1, true, ink);
        drawRoundBox(ctx, x + 28, bottom - 30, x + 163, bottom - 24, 3, muted);
        drawCircle(ctx, x + 184, bottom - 27, 5, acc);
      });
      for (const [x, len] of [[240, 145], [399, 190], [603, 237]]) {
        drawRoundBox(ctx, x, 1170, x + len, 1183, 6, acc);
      }
    } else if (kind === 'publishing') {
      drawCard(ctx, 208, 710, 714, 1171, pal, 32);
      drawRoundBox(ctx, 209, 711, 713, 814, 30, fill);
      drawPolyline(ctx, [[211, 814], [711, 814]], rgbToCss(pal.line), 3);
      for (const x of [336, 586]) {
        drawRoundBox(ctx, x - 11, 681, x + 11, 756, 10, acc);
      }
      for (let r = 0; r < 3; r++) {
        for (let c = 0; c < 4; c++) {
          const x = 253 + c * 107;
          const y = 851 + r * 91;
          const selected = r === 1 && c === 2;
          drawRoundBox(ctx, x, y, x + 68, y + 54, 11, selected ? acc : rgbToCss(pal.line));
          if (selected) {
            drawPolyline(ctx, [[x + 16, y + 27], [x + 29, y + 39], [x + 51, y + 15]], bgCss, 5);
          }
        }
      }
      drawPolyline(ctx, [[717, 989], [805, 989], [805, 912]], muted, 5);
      const plane = [[745, 823], [922, 760], [863, 939], [823, 861]];
      drawPolyline(ctx, plane, acc, 5, true, fill);
      drawPolyline(ctx, [[823, 861], [922, 760]], acc, 4);
    } else if (kind === 'analytics') {
      drawCard(ctx, 174, 708, 906, 1181, pal, 34);
      drawPolyline(ctx, [[246, 792], [246, 1104], [841, 1104]], muted, 4);
      for (const [x, top, op] of [[300, 939, 0.55], [442, 822, 0.75], [584, 890, 0.6], [726, 774, 1.0]]) {
        drawRoundBox(ctx, x, top, x + 82, 1100, 12, rgbToCss(mixRgb(pal.bg, pal.accent, op)));
      }
      drawRoundBox(ctx, 253, 742, 350, 751, 4, muted);
    } else if (kind === 'education') {
      const left = [
        ...cubicBezierPoints([213, 765], [330, 717], [465, 747], [540, 805]),
        ...cubicBezierPoints([540, 805], [540, 930], [540, 1010], [540, 1141]),
        ...cubicBezierPoints([540, 1141], [433, 1085], [335, 1062], [213, 1106]),
      ];
      const right = left.map(([px, py]) => [1080 - px, py]);
      for (const page of [left, right]) {
        const shadowPage = page.map(([px, py]) => [px, py + 15]);
        drawPolyline(ctx, shadowPage, null, 1, true, rgbToCss(pal.shadow));
        drawPolyline(ctx, page, acc, 5, true, fill);
      }
      drawPolyline(ctx, [[540, 810], [540, 1140]], muted, 4);
      for (const shift of [0, 62, 124, 186]) {
        drawPolyline(ctx, cubicBezierPoints([265, 822 + shift], [335, 801 + shift], [412, 818 + shift], [478, 853 + shift]), muted, 5);
      }
      for (const shift of [0, 62, 124]) {
        drawPolyline(ctx, cubicBezierPoints([602, 853 + shift], [668, 818 + shift], [745, 801 + shift], [815, 822 + shift]), muted, 5);
      }
      drawPolyline(ctx, [[731, 755], [789, 749], [789, 1010], [760, 989], [731, 1010]], null, 1, true, acc);
    } else if (kind === 'nature') {
      const leaf = [
        ...cubicBezierPoints([367, 1102], [275, 837], [502, 664], [794, 704]),
        ...cubicBezierPoints([794, 704], [820, 979], [607, 1189], [367, 1102]),
      ];
      drawPolyline(ctx, leaf, acc, 6, true, fill);
      drawPolyline(ctx, cubicBezierPoints([316, 1171], [420, 1053], [598, 894], [744, 754]), acc, 7);
      for (const pts of [
        [[402, 1069], [386, 1003], [386, 910]],
        [[475, 995], [460, 910], [474, 825]],
        [[553, 921], [552, 847], [574, 762]],
        [[437, 1035], [534, 1066], [621, 1053]],
        [[515, 957], [629, 979], [714, 929]],
        [[597, 882], [687, 887], [752, 838]],
      ]) {
        drawPolyline(ctx, pts, muted, 4);
      }
    } else {
      // typography (default / neutral editorial card)
      drawCard(ctx, 179, 723, 901, 1159, pal, 38);
      for (const x of [266, 326]) {
        drawCircle(ctx, x, 819, 22, acc);
        ctx.beginPath();
        ctx.ellipse(x - 13, 811, 35, 49, 0, (5 * Math.PI) / 180, (88 * Math.PI) / 180);
        ctx.strokeStyle = acc;
        ctx.lineWidth = 13;
        ctx.lineCap = 'round';
        ctx.stroke();
      }
      for (const [y, len, useInk] of [[910, 540, true], [967, 474, false], [1024, 350, false]]) {
        drawRoundBox(ctx, 267, y, 267 + len, y + 14, 7, useInk ? ink : muted);
      }
    }

    // Secondary progress accent matching visual_composer.py _frame()
    let barStart = 440;
    let barEnd = 640;
    if (transition === 'slide') {
      barStart = 403 + Math.round(localT * 178);
      barEnd = barStart + 96;
    } else if (transition === 'zoom') {
      const w = Math.round(188 + 24 * Math.sin(Math.PI * localT));
      barStart = 540 - w / 2;
      barEnd = 540 + w / 2;
    }
    const barOp = transition === 'fade' ? 0.55 + 0.25 * Math.sin(Math.PI * localT) : 0.7;
    drawRoundBox(ctx, barStart, 1237, barEnd, 1243, 3, rgbToCss(mixRgb(pal.bg, pal.accent, barOp)));

    ctx.restore();
  }

  function draw3dGeometry(ctx, kind, artBox, pal, elapsedSec) {
    const cx = artBox.x + artBox.w / 2;
    const cy = artBox.y + artBox.h / 2;
    const scale = Math.min(artBox.w, artBox.h) * (0.94 + 0.075 * Math.sin(elapsedSec));
    const a = elapsedSec * 0.9;
    const b = 0.5 + elapsedSec * 0.4;
    const ca = Math.cos(a), sa = Math.sin(a);
    const cb = Math.cos(b), sb = Math.sin(b);

    const rot = ([x, y, z]) => {
      const y1 = y * cb - z * sb;
      const z1 = y * sb + z * cb;
      const x2 = x * ca + z1 * sa;
      const z2 = -x * sa + z1 * ca;
      return [x2, y1, z2];
    };
    const project = ([x, y, z]) => {
      const d = Math.max(0.5, z + 4);
      return [cx + (x * scale) / d, cy + (y * scale) / d];
    };

    // 3D starfield
    ctx.fillStyle = rgbToCss(pal.accent, 0.5);
    for (const st of STARS_3D) {
      const [px, py] = project(rot(st));
      if (px >= artBox.x && px <= artBox.x + artBox.w && py >= artBox.y && py <= artBox.y + artBox.h) {
        ctx.fillRect(px - 1, py - 1, 2, 2);
      }
    }

    const verts = kind === 'cube3d' ? CUBE_VERTS : TORUS_MESH.verts;
    const faces = kind === 'cube3d' ? CUBE_FACES : TORUS_MESH.faces;
    const rotated = verts.map(rot);
    const projected = rotated.map(project);

    const sorted = faces
      .map((f) => {
        const zAvg = (rotated[f[0]][2] + rotated[f[1]][2] + rotated[f[2]][2] + rotated[f[3]][2]) / 4;
        return { f, zAvg };
      })
      .sort((p, q) => q.zAvg - p.zAvg);

    const lx = 0.36, ly = -0.48, lz = 0.8;
    for (const { f } of sorted) {
      const q0 = rotated[f[0]], q1 = rotated[f[1]], q2 = rotated[f[2]];
      const ux = q1[0] - q0[0], uy = q1[1] - q0[1], uz = q1[2] - q0[2];
      const vx = q2[0] - q0[0], vy = q2[1] - q0[1], vz = q2[2] - q0[2];
      const nx = uy * vz - uz * vy;
      const ny = uz * vx - ux * vz;
      const nz = ux * vy - uy * vx;
      const normLen = Math.max(1e-9, Math.hypot(nx, ny, nz));
      const dot = (nx * lx + ny * ly + nz * lz) / normLen;
      const light = 0.25 + 0.75 * Math.abs(dot);
      const faceRgb = pal.accent.map((c) => Math.round(c * light));
      const strokeRgb = pal.accent.map((c) => Math.round(c * 0.25));

      ctx.beginPath();
      ctx.moveTo(projected[f[0]][0], projected[f[0]][1]);
      for (let i = 1; i < f.length; i++) ctx.lineTo(projected[f[i]][0], projected[f[i]][1]);
      ctx.closePath();
      ctx.fillStyle = rgbToCss(faceRgb);
      ctx.fill();
      ctx.strokeStyle = rgbToCss(strokeRgb);
      ctx.lineWidth = 1;
      ctx.stroke();
    }
  }

  // --- Text Wrapping, Phrase Grouping & Captions (voice.py) ---
  function wrapWordsToLines(ctx, words, maxWidth) {
    const lines = [];
    let cur = [];
    let curText = '';
    for (const w of words) {
      const text = typeof w === 'string' ? w : w.text;
      const next = curText ? `${curText} ${text}` : text;
      if (ctx.measureText(next).width <= maxWidth || !cur.length) {
        cur.push(w);
        curText = next;
      } else {
        lines.push(cur);
        cur = [w];
        curText = text;
      }
    }
    if (cur.length) lines.push(cur);
    return lines;
  }

  function groupCaptionWords(ctx, words, maxWidth) {
    if (!words.length) return [];
    const groups = [];
    let group = [];
    const sentenceEndRe = /[.!?।！？…]["'”’)\]]*$/;

    for (const w of words) {
      const prev = group[group.length - 1];
      if (
        group.length &&
        (group.length >= 6 ||
          sentenceEndRe.test(prev.text) ||
          wrapWordsToLines(ctx, [...group, w], maxWidth).length > 2)
      ) {
        groups.push(group);
        group = [];
      }
      group.push(w);
    }
    if (group.length) groups.push(group);

    // Balance trailing single/double words across adjacent chunks in the same sentence
    for (let i = 1; i < groups.length; i++) {
      const prev = groups[i - 1];
      const curr = groups[i];
      if (curr.length >= 3 || prev.length < 4 || sentenceEndRe.test(prev[prev.length - 1].text)) continue;
      const joined = [...prev, ...curr];
      let bestCut = -1;
      let bestDist = Infinity;
      for (let cut = 3; cut < joined.length - 1; cut++) {
        if (
          cut <= 6 &&
          joined.length - cut >= 2 &&
          joined.length - cut <= 6 &&
          wrapWordsToLines(ctx, joined.slice(0, cut), maxWidth).length <= 2 &&
          wrapWordsToLines(ctx, joined.slice(cut), maxWidth).length <= 2
        ) {
          const dist = Math.abs(joined.length - 2 * cut);
          if (dist < bestDist || (dist === bestDist && cut > bestCut)) {
            bestDist = dist;
            bestCut = cut;
          }
        }
      }
      if (bestCut > 0) {
        groups[i - 1] = joined.slice(0, bestCut);
        groups[i] = joined.slice(bestCut);
      }
    }
    return groups;
  }

  function buildEstimatedTimedWords(text, startSec, speechDurationSec) {
    const tokens = String(text || '').trim().split(/\s+/).filter(Boolean);
    if (!tokens.length) return [];
    const weights = tokens.map((t) => Math.max(1, Array.from(t).length));
    const totalW = weights.reduce((a, b) => a + b, 0) || 1;
    let pos = startSec;
    let consumed = 0;
    return tokens.map((token, idx) => {
      consumed += weights[idx];
      const end = startSec + (speechDurationSec * consumed) / totalW;
      const cue = { start: pos, end, text: token };
      pos = end;
      return cue;
    });
  }

  // --- Adaptive Layout Computation ---
  function computeLayout(lw, lh) {
    const portrait = lh > lw;
    const landscape = lw > lh;
    const sidePad = Math.round(lw * (portrait ? 0.09 : 0.075));
    const contentW = lw - sidePad * 2;
    const hudY = portrait ? Math.round(lh * 0.056) : Math.max(20, Math.round(lh * 0.052));
    const headlineTop = portrait ? Math.round(lh * 0.125) : Math.round(lh * 0.095);
    const headlineH = portrait ? Math.round(lh * 0.15) : Math.round(lh * 0.145);
    const dividerY = headlineTop + headlineH + Math.round(lh * 0.012);
    const artTop = dividerY + Math.round(lh * 0.018);
    const captionBottomMargin = portrait ? Math.round(lh * 0.125) : Math.round(lh * 0.095);
    const captionH = portrait ? Math.round(lh * 0.145) : Math.round(lh * 0.145);
    const waveH = landscape ? 16 : 24;
    const artBottom = lh - captionBottomMargin - captionH - waveH - Math.round(lh * 0.025);
    const artH = Math.max(96, artBottom - artTop);
    const waveY = artTop + artH + Math.round(lh * 0.014) + waveH / 2;
    const captionCenterY = lh - captionBottomMargin - captionH / 2;

    return {
      lw,
      lh,
      portrait,
      landscape,
      sidePad,
      contentW,
      hudY,
      headlineTop,
      headlineH,
      dividerY,
      artBox: { x: sidePad, y: artTop, w: contentW, h: artH },
      waveY,
      waveH,
      captionCenterY,
      captionMaxW: Math.round(lw * 0.84),
      captionFontSize: Math.max(13, Math.round(Math.min(lw, lh) * (landscape ? 0.044 : 0.045))),
      headlineFontSize: Math.max(14, Math.round(Math.min(lw, lh) * (landscape ? 0.048 : 0.046))),
    };
  }

  // --- Scene Layer Renderer (Inside Camera Transform + Vignette) ---
  function renderSceneLayer(ctx, plan, sceneIdx, localElapsed, localT, elapsedSec, layout) {
    const { lw, lh } = layout;
    const scene = plan.scenes[sceneIdx];
    const clip = plan.clips[sceneIdx];
    const { bg, fg } = resolveSceneColors(scene, plan.baseBg, plan.baseFg);
    const pal = buildPalette(bg, fg);
    const resolved = resolveVisualKind(sceneIdx, scene);
    const isMedia = resolved.kind === 'imported_media' && resolved.media;
    const transition = scene.transition || plan.settings.transition || 'fade';
    const camMode = sceneIdx % 4;

    // 4-angle camera motion matching engine.py lines 375-397
    let scale = 1.0;
    let tx = 0;
    const ty = 0;
    if (camMode === 0) {
      scale = 1.0 + 0.09 * localT;
    } else if (camMode === 1) {
      scale = 1.06;
      tx = (0.5 - localT) * lw * 0.056;
    } else if (camMode === 2) {
      scale = 1.09 - 0.09 * localT;
    } else {
      scale = 1.06;
      tx = (localT - 0.5) * lw * 0.056;
    }

    // Music mood & audio reactivity (§4.8)
    const moodCfg = MUSIC_MOODS[plan.settings.musicMood] || MUSIC_MOODS.cinematic;
    const musicActive = plan.settings.music && plan.settings.musicVolume > 0;
    const voiceActive = plan.settings.voiceVolume > 0;
    const bothMuted = !musicActive && !voiceActive;

    const musicBeat = musicActive
      ? (0.35 + 0.65 * Math.pow(Math.max(0, Math.sin(Math.PI * moodCfg.pulseHz * elapsedSec)), 2)) *
        moodCfg.energy *
        Math.min(1.3, plan.settings.musicVolume)
      : 0;

    // Speech cadence drops to 0 during post-speech hold (matching engine.py narration_envelope)
    const inSpeech = voiceActive && localElapsed <= clip.speech;
    const speechEnv = inSpeech
      ? (0.38 + 0.62 * Math.abs(Math.sin(elapsedSec * 7.8 + sceneIdx * 1.3) * Math.cos(elapsedSec * 3.1))) *
        Math.min(1.3, plan.settings.voiceVolume)
      : 0;
    const audioLevel = bothMuted ? 0 : clamp(Math.max(speechEnv, musicBeat * 0.72), 0.08, 1.0);

    // Draw camera-transformed visual/media layer
    ctx.save();
    ctx.translate(lw / 2 + tx, lh / 2 + ty);
    ctx.scale(scale, scale);
    ctx.translate(-lw / 2, -lh / 2);

    // Base background gradient
    const grad = ctx.createLinearGradient(0, 0, 0, lh);
    grad.addColorStop(0, rgbToCss(pal.bgTop));
    grad.addColorStop(1, rgbToCss(pal.bg));
    ctx.fillStyle = grad;
    ctx.fillRect(-30, -30, lw + 60, lh + 60);

    let mediaDrawn = false;
    let mediaStatusBadge = '';

    if (isMedia) {
      const mInfo = resolved.media;
      const entry = getMediaEntry(mInfo.url, mInfo.kind);
      if (mInfo.kind === 'video' && entry.el) {
        const vid = entry.el;
        const targetSrcTime = Math.max(0, (Number(mInfo.start) || 0) + localElapsed);
        const hasDur = Number.isFinite(vid.duration) && vid.duration > 0;
        const clampedTime = hasDur ? Math.min(targetSrcTime, Math.max(0, vid.duration - 0.04)) : targetSrcTime;
        const inFrozenTail = hasDur && targetSrcTime >= vid.duration - 0.04;

        if (playing && !inFrozenTail) {
          if (vid.paused && !entry.failed) {
            vid.play().catch(() => {});
          }
          if (vid.readyState >= 1 && !vid.seeking && Math.abs(vid.currentTime - clampedTime) > 0.25) {
            try { vid.currentTime = clampedTime; } catch (_) {}
          }
        } else {
          if (!vid.paused) {
            try { vid.pause(); } catch (_) {}
          }
          if (vid.readyState >= 1 && !vid.seeking && Math.abs(vid.currentTime - clampedTime) > 0.05) {
            try { vid.currentTime = clampedTime; } catch (_) {}
          }
        }

        if (vid.readyState >= 2 && vid.videoWidth > 0 && !entry.failed && !entry.tainted) {
          const sw = vid.videoWidth;
          const sh = vid.videoHeight;
          const fitScale = mInfo.fit === 'contain' ? Math.min(lw / sw, lh / sh) : Math.max(lw / sw, lh / sh);
          const dw = sw * fitScale;
          const dh = sh * fitScale;
          try {
            ctx.drawImage(vid, (lw - dw) / 2, (lh - dh) / 2, dw, dh);
            mediaDrawn = true;
          } catch (err) {
            if (err && err.name === 'SecurityError') entry.tainted = true;
            else entry.failed = true;
          }
        } else {
          mediaStatusBadge = (entry.failed || entry.tainted)
            ? 'Preview unavailable — media attached'
            : 'Loading media…';
        }
      } else if (mInfo.kind === 'image' && entry.el) {
        const img = entry.el;
        if (img.complete && img.naturalWidth > 0 && !entry.failed && !entry.tainted) {
          const sw = img.naturalWidth;
          const sh = img.naturalHeight;
          const fitScale = mInfo.fit === 'contain' ? Math.min(lw / sw, lh / sh) : Math.max(lw / sw, lh / sh);
          const dw = sw * fitScale;
          const dh = sh * fitScale;
          try {
            ctx.drawImage(img, (lw - dw) / 2, (lh - dh) / 2, dw, dh);
            mediaDrawn = true;
          } catch (err) {
            if (err && err.name === 'SecurityError') entry.tainted = true;
            else entry.failed = true;
          }
        } else {
          mediaStatusBadge = (entry.failed || entry.tainted)
            ? 'Preview unavailable — media attached'
            : 'Loading media…';
        }
      }
    }

    if (!mediaDrawn) {
      // Ambient glow orb
      const ox = lw * (0.5 + 0.16 * Math.sin(elapsedSec * 0.7 + sceneIdx));
      const oy = lh * (0.44 + 0.08 * Math.cos(elapsedSec * 0.5 + sceneIdx));
      const orb = ctx.createRadialGradient(ox, oy, 8, ox, oy, Math.max(lw, lh) * 0.52);
      orb.addColorStop(0, rgbToCss(pal.glow, 0.24));
      orb.addColorStop(0.5, rgbToCss(pal.accent, 0.12));
      orb.addColorStop(1, 'transparent');
      ctx.fillStyle = orb;
      ctx.fillRect(-30, -30, lw + 60, lh + 60);

      // Subtle legacy background motif (orbit / grid / pulse)
      const motif = plan.refStyle?.visual || scene.visual || 'orbit';
      ctx.save();
      ctx.globalAlpha = 0.18;
      if (motif === 'grid') {
        ctx.strokeStyle = rgbToCss(pal.line);
        ctx.lineWidth = 1;
        const step = 48;
        for (let gx = (elapsedSec * 12) % step; gx < lw; gx += step) {
          ctx.beginPath(); ctx.moveTo(gx, 0); ctx.lineTo(gx, lh); ctx.stroke();
        }
        for (let gy = (elapsedSec * 12) % step; gy < lh; gy += step) {
          ctx.beginPath(); ctx.moveTo(0, gy); ctx.lineTo(lw, gy); ctx.stroke();
        }
      } else if (motif === 'pulse') {
        const pr = Math.min(lw, lh) * (0.24 + 0.08 * Math.sin(elapsedSec * 2.2));
        drawCircle(ctx, lw / 2, layout.artBox.y + layout.artBox.h / 2, pr, null, rgbToCss(pal.accent), 2);
      } else {
        const ocx = lw / 2;
        const ocy = layout.artBox.y + layout.artBox.h / 2;
        const orad = Math.min(lw, lh) * 0.28;
        drawCircle(ctx, ocx, ocy, orad, null, rgbToCss(pal.accent), 1.5);
        const dotX = ocx + orad * Math.cos(elapsedSec * 1.1);
        const dotY = ocy + orad * Math.sin(elapsedSec * 1.1);
        drawCircle(ctx, dotX, dotY, 4, rgbToCss(pal.glow));
      }
      ctx.restore();

      // Drifting bokeh particles
      for (const p of particles) {
        const px = ((p.x + elapsedSec * p.sp * 0.6) % 1) * lw;
        const py = ((p.y - elapsedSec * p.sp + 10) % 1) * lh;
        ctx.beginPath();
        ctx.arc(px, py, p.r, 0, Math.PI * 2);
        ctx.fillStyle = rgbToCss(pal.glow, p.alpha);
        ctx.fill();
      }

      // Subject artwork or 3D geometry
      if (resolved.kind === 'cube3d' || resolved.kind === 'torus3d') {
        draw3dGeometry(ctx, resolved.kind, layout.artBox, pal, elapsedSec);
      } else {
        const fallbackKind = resolved.kind === 'imported_media'
          ? (scene.visual_kind && scene.visual_kind !== 'auto' ? scene.visual_kind : 'video')
          : resolved.kind;
        drawVisualKindArtwork(ctx, fallbackKind, layout.artBox, pal, localT, elapsedSec, audioLevel, transition);
      }
    }

    // Audio-reactive equalizer strip (shown cleanly below artBox; muted rests at 3px flat)
    if (!mediaDrawn && resolved.kind !== 'voice') {
      const barCount = 18;
      const barSpan = Math.min(lw * 0.48, 220);
      const barGap = barSpan / barCount;
      const baseX = lw / 2 - barSpan / 2;
      for (let i = 0; i < barCount; i++) {
        let bh = 3;
        if (!bothMuted) {
          const wave = 0.25 + 0.75 * Math.abs(Math.sin(elapsedSec * (3.8 + moodCfg.pulseHz) + i * 0.55 + sceneIdx));
          const maxH = playing ? layout.waveH : Math.round(layout.waveH * 0.55);
          bh = Math.max(3, maxH * audioLevel * wave);
        }
        const bx = baseX + i * barGap + barGap * 0.2;
        ctx.fillStyle = rgbToCss(i % 2 === 0 ? pal.accent : pal.glow, bothMuted ? 0.45 : 0.85);
        ctx.fillRect(bx, layout.waveY - bh / 2, Math.max(2, barGap * 0.55), bh);
      }
    }

    // Cut SFX ring/glow accent (§4.8)
    if (plan.settings.sfx && plan.settings.musicVolume > 0 && sceneIdx > 0 && localElapsed < 0.36) {
      const p = localElapsed / 0.36;
      const r = Math.min(lw, lh) * (0.12 + 0.26 * p);
      ctx.beginPath();
      ctx.arc(lw / 2, layout.artBox.y + layout.artBox.h / 2, r, 0, Math.PI * 2);
      ctx.strokeStyle = rgbToCss(pal.accent, (1 - p) * 0.55);
      ctx.lineWidth = 3 * (1 - p) + 1;
      ctx.stroke();
    }

    ctx.restore(); // end camera transform

    // Scrims for imported media legibility (matching engine.py lines 346-348)
    if (mediaDrawn) {
      ctx.fillStyle = 'rgba(0,0,0,0.62)';
      ctx.fillRect(0, 0, lw, layout.dividerY + 8);
      ctx.fillStyle = 'rgba(0,0,0,0.70)';
      ctx.fillRect(0, layout.captionCenterY - lh * 0.10, lw, lh - (layout.captionCenterY - lh * 0.10));
    }

    // Subtle filmic vignette (matching engine.py vignette=angle=PI/5)
    const vig = ctx.createRadialGradient(
      lw / 2, lh / 2, Math.min(lw, lh) * 0.28,
      lw / 2, lh / 2, Math.max(lw, lh) * 0.74
    );
    vig.addColorStop(0, 'transparent');
    vig.addColorStop(1, 'rgba(0,0,0,0.42)');
    ctx.fillStyle = vig;
    ctx.fillRect(0, 0, lw, lh);

    // Upper headline band + accent divider rule
    const headlineText = computeHeadline(scene);
    ctx.save();
    ctx.font = `700 ${layout.headlineFontSize}px Inter, system-ui, sans-serif`;
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    const headlineLines = wrapWordsToLines(
      ctx,
      headlineText.split(/\s+/).filter(Boolean),
      layout.contentW
    ).slice(0, 2);
    const hLineH = layout.headlineFontSize * 1.32;
    const hStartY = layout.headlineTop + layout.headlineH / 2 - ((headlineLines.length - 1) * hLineH) / 2;
    ctx.fillStyle = mediaDrawn ? '#F7F8FC' : pal.headline;
    if (mediaDrawn) {
      ctx.shadowColor = 'rgba(0,0,0,0.75)';
      ctx.shadowBlur = 8;
    }
    headlineLines.forEach((lineWords, li) => {
      ctx.fillText(lineWords.join(' '), lw / 2, hStartY + li * hLineH);
    });
    ctx.restore();

    // Accent divider line below headline
    ctx.fillStyle = rgbToCss(pal.accent);
    ctx.fillRect(layout.sidePad, layout.dividerY, layout.contentW, 2);

    // Optional media loading/unavailable status pill
    if (mediaStatusBadge) {
      ctx.save();
      ctx.font = '600 11px Inter, system-ui, sans-serif';
      const tw = ctx.measureText(mediaStatusBadge).width;
      const pw = tw + 20;
      const ph = 24;
      const px = lw / 2 - pw / 2;
      const py = layout.artBox.y + 10;
      drawRoundBox(ctx, px, py, px + pw, py + ph, 12, 'rgba(10,12,20,0.72)', rgbToCss(pal.accent, 0.6), 1);
      ctx.fillStyle = '#F8FAFC';
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      ctx.fillText(mediaStatusBadge, lw / 2, py + ph / 2);
      ctx.restore();
    }

    return { pal, mediaDrawn };
  }

  // --- Stationary Overlay Renderer (Header HUD, Captions, Progress Bar) ---
  function renderStationaryOverlays(ctx, plan, sceneIdx, localElapsed, elapsedSec, layout, pal, mediaDrawn) {
    const { lw, lh } = layout;
    const scene = plan.scenes[sceneIdx];
    const clip = plan.clips[sceneIdx];
    const labelColor = mediaDrawn ? '#F7F8FC' : rgbToCss(pal.accent);

    // Header HUD
    ctx.save();
    ctx.font = '700 11px Inter, system-ui, sans-serif';
    ctx.textBaseline = 'alphabetic';
    ctx.fillStyle = labelColor;
    if (mediaDrawn) {
      ctx.shadowColor = 'rgba(0,0,0,0.7)';
      ctx.shadowBlur = 4;
    }
    ctx.textAlign = 'left';
    ctx.fillText(plan.settings.title.slice(0, 26), layout.sidePad, layout.hudY);
    ctx.textAlign = 'right';
    ctx.fillText(
      `${String(sceneIdx + 1).padStart(2, '0')} / ${String(plan.scenes.length).padStart(2, '0')}`,
      lw - layout.sidePad,
      layout.hudY
    );
    ctx.restore();

    // Captions (karaoke / plain / off) (§4.7)
    if (plan.settings.captions !== 'off') {
      ctx.save();
      const fontSize = layout.captionFontSize;
      ctx.font = `700 ${fontSize}px Inter, system-ui, sans-serif`;
      ctx.textBaseline = 'middle';

      let activeWords = null;
      const vsScene = plan.basis === 'measured' ? plan.activeProject?.visual_sync?.scenes?.[sceneIdx] : null;
      if (vsScene && Array.isArray(vsScene.caption_segments) && vsScene.caption_segments.length) {
        const seg =
          vsScene.caption_segments.find((s) => elapsedSec >= s.start && elapsedSec <= s.end) ||
          (elapsedSec < vsScene.caption_segments[0].start ? vsScene.caption_segments[0] : null);
        if (seg) {
          activeWords = buildEstimatedTimedWords(seg.text, seg.start, Math.max(0.05, seg.end - seg.start));
        }
      } else {
        const speechDur = Math.min(clip.duration, Math.max(0.5, clip.speech));
        const timed = buildEstimatedTimedWords(scene.narration, clip.start, speechDur);
        const groups = groupCaptionWords(ctx, timed, layout.captionMaxW);
        if (groups.length) {
          const activeGroup =
            groups.find((g) => elapsedSec >= g[0].start && elapsedSec <= g[g.length - 1].end) ||
            (elapsedSec < groups[0][0].start ? groups[0] : null);
          if (activeGroup) activeWords = activeGroup;
        }
      }

      if (activeWords && activeWords.length) {
        const lines = wrapWordsToLines(ctx, activeWords, layout.captionMaxW).slice(0, 2);
        const lineH = fontSize * 1.38;
        const startY = layout.captionCenterY - ((lines.length - 1) * lineH) / 2;

        // Contrast pill on light (`minimal`) or media frames
        if (pal.light || mediaDrawn) {
          let maxLineW = 0;
          for (const line of lines) {
            const w = ctx.measureText(line.map((item) => item.text).join(' ')).width;
            if (w > maxLineW) maxLineW = w;
          }
          const padX = 16;
          const padY = 9;
          const pillW = Math.min(lw - layout.sidePad, maxLineW + padX * 2);
          const pillH = lines.length * lineH + padY * 2;
          drawRoundBox(
            ctx,
            lw / 2 - pillW / 2,
            layout.captionCenterY - pillH / 2,
            lw / 2 + pillW / 2,
            layout.captionCenterY + pillH / 2,
            10,
            'rgba(8, 10, 18, 0.62)'
          );
        }

        const baseColor = (pal.light || mediaDrawn) ? '#FFFFFF' : rgbToCss(pal.ink);
        const strokeColor = 'rgba(0, 0, 0, 0.78)';

        lines.forEach((line, li) => {
          const y = startY + li * lineH;
          if (plan.settings.captions === 'karaoke') {
            const fullLine = line.map((item) => item.text).join(' ');
            const totalW = ctx.measureText(fullLine).width;
            let x = lw / 2 - totalW / 2;
            ctx.textAlign = 'left';
            for (let wi = 0; wi < line.length; wi++) {
              const word = line[wi];
              const isActive = elapsedSec >= word.start && elapsedSec <= word.end;
              ctx.lineWidth = 3;
              ctx.strokeStyle = strokeColor;
              if (pal.light || mediaDrawn) ctx.strokeText(word.text, x, y);
              ctx.fillStyle = isActive ? '#fde047' : baseColor;
              ctx.fillText(word.text, x, y);
              x += ctx.measureText(word.text + ' ').width;
            }
          } else {
            const fullLine = line.map((item) => item.text).join(' ');
            ctx.textAlign = 'center';
            ctx.lineWidth = 3;
            ctx.strokeStyle = strokeColor;
            if (pal.light || mediaDrawn) ctx.strokeText(fullLine, lw / 2, y);
            ctx.fillStyle = baseColor;
            ctx.fillText(fullLine, lw / 2, y);
          }
        });
      }
      ctx.restore();
    }

    // Thin progress bar along bottom edge
    ctx.fillStyle = 'rgba(255,255,255,0.14)';
    ctx.fillRect(0, lh - 4, lw, 4);
    ctx.fillStyle = rgbToCss(pal.accent);
    ctx.fillRect(0, lh - 4, lw * clamp(elapsedSec / plan.totalDuration, 0, 1), 4);
  }

  // --- Offscreen Buffer Helper ---
  function ensureOffscreen(buf, widthPx, heightPx, dpr) {
    if (!buf && typeof document !== 'undefined') buf = document.createElement('canvas');
    if (!buf) return null;
    if (buf.width !== widthPx || buf.height !== heightPx) {
      buf.width = widthPx;
      buf.height = heightPx;
    }
    const bctx = buf.getContext('2d');
    if (bctx) bctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    return buf;
  }

  // --- ResizeObserver & Distortion-Free Framing (§4.2) ---
  function resizeCanvas() {
    const wrap = $('wb-live-stage-wrap');
    const canvas = $('wb-live-canvas');
    if (!wrap || !canvas || wrap.hidden || wrap.clientWidth <= 0 || wrap.clientHeight <= 0) return;

    const settings = readDomSettings();
    const [lw, lh] = RATIOS[settings.ratio] || RATIOS['9:16'];
    const controls = wrap.querySelector('.wb-live-controls');
    const controlsH = controls ? controls.offsetHeight : 44;
    const availW = Math.max(80, wrap.clientWidth - 10);
    const availH = Math.max(80, wrap.clientHeight - controlsH - 16);
    const ratio = lw / lh;

    let cssW = availW;
    let cssH = cssW / ratio;
    if (cssH > availH) {
      cssH = availH;
      cssW = cssH * ratio;
    }
    cssW = Math.max(40, Math.floor(cssW));
    cssH = Math.max(40, Math.floor(cssH));

    canvas.style.width = `${cssW}px`;
    canvas.style.height = `${cssH}px`;
  }

  function scheduleResize() {
    if (resizeScheduled) return;
    resizeScheduled = true;
    requestAnimationFrame(() => {
      resizeScheduled = false;
      resizeCanvas();
      if (!playing) renderNow();
    });
  }

  // --- Web Speech Preview (§4.8) ---
  function speakScene(text, settings) {
    if (!voiceOn || settings.voiceVolume <= 0 || typeof window === 'undefined' || !('speechSynthesis' in window)) return;
    try {
      window.speechSynthesis.cancel();
      const utter = new SpeechSynthesisUtterance(text);
      utter.lang = settings.language === 'bn' ? 'bn-BD' : 'en-US';
      utter.rate = clamp(1 + settings.speed / 100, 0.7, 1.4);
      utter.volume = clamp(settings.voiceVolume, 0, 1);
      window.speechSynthesis.speak(utter);
    } catch (_) {}
  }

  function stopSpeech() {
    try {
      if (typeof window !== 'undefined' && 'speechSynthesis' in window) {
        window.speechSynthesis.cancel();
      }
    } catch (_) {}
  }

  // --- State Snapshot & Subscribers (§5.1) ---
  function findClipIndex(clips, sec) {
    for (let i = 0; i < clips.length; i++) {
      if (sec < clips[i].end) return i;
    }
    return Math.max(0, clips.length - 1);
  }

  function buildPublicState(plan = cachedPlan || buildTimelinePlan()) {
    const clampedElapsed = clamp(elapsed, 0, plan.totalDuration);
    const sceneIndex = findClipIndex(plan.clips, clampedElapsed);
    const videoEl = $('v');
    const mode = (videoEl && !videoEl.hidden) ? 'render' : modeState;
    return {
      playing,
      elapsed: clampedElapsed,
      totalDuration: plan.totalDuration,
      sceneIndex,
      sceneCount: plan.scenes.length,
      ratio: plan.settings.ratio,
      mode,
      clips: plan.clips.map((c) => ({ index: c.index, start: c.start, duration: c.duration, end: c.end })),
    };
  }

  function notifySubscribers(plan) {
    if (!subscribers.size) return;
    const st = buildPublicState(plan);
    const key = `${st.playing}|${st.elapsed.toFixed(2)}|${st.sceneIndex}|${st.sceneCount}|${st.ratio}|${st.mode}|${st.totalDuration.toFixed(2)}`;
    if (key === lastNotifiedKey) return;
    lastNotifiedKey = key;
    for (const fn of subscribers) {
      try { fn({ ...st, clips: st.clips.map((c) => ({ ...c })) }); } catch (_) {}
    }
  }

  // --- Main Render Loop ---
  function drawFrame(now) {
    const wrap = $('wb-live-stage-wrap');
    const canvas = $('wb-live-canvas');
    if (!canvas) return;
    if (typeof document !== 'undefined' && (document.hidden || wrap?.hidden)) {
      if (playing) setPlaying(false);
      return;
    }

    const ctx = canvas.getContext('2d');
    if (!ctx) return;

    const plan = buildTimelinePlan();
    cachedPlan = plan;
    const [lw, lh] = RATIOS[plan.settings.ratio] || RATIOS['9:16'];
    const dpr = Math.min(2, (typeof window !== 'undefined' ? window.devicePixelRatio : 1) || 1);
    const targetW = Math.round(lw * dpr);
    const targetH = Math.round(lh * dpr);

    if (canvas.width !== targetW || canvas.height !== targetH) {
      canvas.width = targetW;
      canvas.height = targetH;
      resizeCanvas();
    }
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

    if (playing) {
      if (!startTs) startTs = now - elapsed * 1000;
      elapsed = ((now - startTs) / 1000) % plan.totalDuration;
    } else {
      elapsed = clamp(elapsed, 0, plan.totalDuration);
    }

    const sceneIdx = findClipIndex(plan.clips, elapsed);
    const clip = plan.clips[sceneIdx];
    const localElapsed = Math.max(0, elapsed - clip.start);
    const localT = clamp(localElapsed / Math.max(0.001, clip.duration), 0, 1);

    if (playing && sceneIdx !== lastSceneIdx) {
      lastSceneIdx = sceneIdx;
      speakScene(plan.scenes[sceneIdx].narration, plan.settings);
    }

    // Pause videos not active in current (or outgoing transition) scene
    const activeUrls = new Set();
    const curMedia = resolveSceneMedia(sceneIdx, plan.scenes[sceneIdx]);
    if (curMedia?.kind === 'video') activeUrls.add(curMedia.url);

    const layout = computeLayout(lw, lh);
    const trans = plan.scenes[sceneIdx].transition || plan.settings.transition || 'fade';
    const prevClip = sceneIdx > 0 ? plan.clips[sceneIdx - 1] : null;
    const transDur = prevClip ? Math.min(0.45, clip.duration * 0.28, prevClip.duration * 0.4) : 0;

    let overlayMeta;
    if (sceneIdx > 0 && transDur > 0 && localElapsed < transDur && (playing || localElapsed > 0)) {
      const prevMedia = resolveSceneMedia(sceneIdx - 1, plan.scenes[sceneIdx - 1]);
      if (prevMedia?.kind === 'video') activeUrls.add(prevMedia.url);
      pauseInactiveVideos(activeUrls);

      outCanvas = ensureOffscreen(outCanvas, targetW, targetH, dpr);
      inCanvas = ensureOffscreen(inCanvas, targetW, targetH, dpr);
      const outCtx = outCanvas?.getContext('2d');
      const inCtx = inCanvas?.getContext('2d');

      if (outCtx && inCtx) {
        renderSceneLayer(outCtx, plan, sceneIdx - 1, prevClip.duration, 1.0, prevClip.end, layout);
        overlayMeta = renderSceneLayer(inCtx, plan, sceneIdx, localElapsed, localT, elapsed, layout);

        const u = clamp(localElapsed / transDur, 0, 1);
        const e = u * u * (3 - 2 * u); // smoothstep

        ctx.clearRect(0, 0, lw, lh);
        if (trans === 'slide') {
          ctx.save();
          ctx.fillStyle = '#090b10';
          ctx.fillRect(0, 0, lw, lh);
          ctx.globalAlpha = 1 - 0.35 * e;
          ctx.drawImage(outCanvas, 0, 0, targetW, targetH, -e * lw * 0.35, 0, lw, lh);
          ctx.globalAlpha = 1;
          ctx.drawImage(inCanvas, 0, 0, targetW, targetH, (1 - e) * lw, 0, lw, lh);
          ctx.restore();
        } else if (trans === 'zoom') {
          ctx.save();
          ctx.fillStyle = '#090b10';
          ctx.fillRect(0, 0, lw, lh);
          const outScale = 1 + 0.10 * e;
          ctx.save();
          ctx.translate(lw / 2, lh / 2);
          ctx.scale(outScale, outScale);
          ctx.globalAlpha = 1;
          ctx.drawImage(outCanvas, 0, 0, targetW, targetH, -lw / 2, -lh / 2, lw, lh);
          ctx.restore();

          const inScale = 0.94 + 0.06 * e;
          ctx.save();
          ctx.translate(lw / 2, lh / 2);
          ctx.scale(inScale, inScale);
          ctx.globalAlpha = e;
          ctx.drawImage(inCanvas, 0, 0, targetW, targetH, -lw / 2, -lh / 2, lw, lh);
          ctx.restore();
          ctx.restore();
        } else {
          // Cross-dissolve (never dips to black)
          ctx.save();
          ctx.globalAlpha = 1;
          ctx.drawImage(outCanvas, 0, 0, targetW, targetH, 0, 0, lw, lh);
          ctx.globalAlpha = e;
          ctx.drawImage(inCanvas, 0, 0, targetW, targetH, 0, 0, lw, lh);
          ctx.restore();
        }
      } else {
        overlayMeta = renderSceneLayer(ctx, plan, sceneIdx, localElapsed, localT, elapsed, layout);
      }
    } else {
      pauseInactiveVideos(activeUrls);
      overlayMeta = renderSceneLayer(ctx, plan, sceneIdx, localElapsed, localT, elapsed, layout);
    }

    renderStationaryOverlays(ctx, plan, sceneIdx, localElapsed, elapsed, layout, overlayMeta.pal, overlayMeta.mediaDrawn);

    // Update stage controls with zero layout thrash (write only when changed)
    const timeText = `${elapsed.toFixed(1)}s / ${plan.totalDuration.toFixed(0)}s · Scene ${sceneIdx + 1}/${plan.scenes.length}`;
    if (timeText !== lastUiTime) {
      lastUiTime = timeText;
      const timeEl = $('wb-live-time');
      if (timeEl) timeEl.textContent = timeText;
    }

    const scrub = $('wb-live-scrub');
    if (scrub) {
      const maxVal = Number(scrub.max) || 1000;
      const scrubVal = String(Math.round((elapsed / plan.totalDuration) * maxVal));
      if (scrubVal !== lastUiScrub) {
        lastUiScrub = scrubVal;
        scrub.value = scrubVal;
      }
    }

    notifySubscribers(plan);

    if (playing) {
      rafId = requestAnimationFrame(drawFrame);
    }
  }

  function renderNow() {
    drawFrame(typeof performance !== 'undefined' ? performance.now() : Date.now());
  }

  function setPlaying(next) {
    const desired = Boolean(next);
    const wrap = $('wb-live-stage-wrap');
    if (desired && ((typeof document !== 'undefined' && document.hidden) || wrap?.hidden)) {
      return;
    }
    playing = desired;
    const label = playing ? '⏸ Pause' : '▶ Live Preview';
    if (label !== lastUiPlayLabel) {
      lastUiPlayLabel = label;
      const btn = $('wb-live-play-btn');
      if (btn) btn.textContent = label;
    }
    if (playing) {
      startTs = 0;
      lastSceneIdx = -1;
      cancelAnimationFrame(rafId);
      rafId = requestAnimationFrame(drawFrame);
    } else {
      stopSpeech();
      pauseAllVideos();
      cancelAnimationFrame(rafId);
      renderNow();
    }
    notifySubscribers(cachedPlan || buildTimelinePlan());
  }

  function togglePlay() {
    setPlaying(!playing);
  }

  function seekToTime(seconds, { syncInspector = false } = {}) {
    const plan = buildTimelinePlan();
    cachedPlan = plan;
    elapsed = clamp(Number(seconds) || 0, 0, plan.totalDuration);
    startTs = (typeof performance !== 'undefined' ? performance.now() : Date.now()) - elapsed * 1000;
    const sceneIdx = findClipIndex(plan.clips, elapsed);
    if (playing && sceneIdx !== lastSceneIdx) {
      lastSceneIdx = sceneIdx;
      speakScene(plan.scenes[sceneIdx].narration, plan.settings);
    }
    if (syncInspector) {
      window.StudioWorkbenchUI?.selectScene?.(sceneIdx, { seek: false, reveal: false, focus: false });
    }
    renderNow();
  }

  function seekToScene(index, { syncInspector = false } = {}) {
    const plan = buildTimelinePlan();
    cachedPlan = plan;
    if (!plan.clips.length) return;
    const idx = clamp(Math.trunc(Number(index) || 0), 0, plan.clips.length - 1);
    elapsed = plan.clips[idx].start;
    startTs = (typeof performance !== 'undefined' ? performance.now() : Date.now()) - elapsed * 1000;
    lastSceneIdx = playing ? idx : -1;
    if (playing) speakScene(plan.scenes[idx].narration, plan.settings);
    if (syncInspector) {
      window.StudioWorkbenchUI?.selectScene?.(idx, { seek: false, reveal: false, focus: false });
    }
    renderNow();
  }

  function stepScene(delta) {
    const plan = buildTimelinePlan();
    cachedPlan = plan;
    if (!plan.clips.length) return;
    const curIdx = findClipIndex(plan.clips, elapsed);
    const nextIdx = clamp(curIdx + (Number(delta) || 0), 0, plan.clips.length - 1);
    seekToScene(nextIdx, { syncInspector: true });
  }

  function setMode(mode) {
    if (mode !== 'live' && mode !== 'render') return;
    const video = $('v');
    if (mode === 'render') {
      if (video && video.hasAttribute('src')) {
        modeState = 'render';
        setPlaying(false);
        video.hidden = false;
        syncVisibility();
      }
      return;
    }
    modeState = 'live';
    if (video) {
      try { video.pause(); } catch (_) {}
      video.hidden = true;
    }
    syncVisibility();
    resizeCanvas();
    renderNow();
  }

  function attachWanClip(sceneIndex, url, label = '') {
    const idx = Math.trunc(Number(sceneIndex));
    if (!Number.isInteger(idx) || idx < 0 || typeof url !== 'string' || !url.trim()) return;
    const cleanUrl = url.trim();
    const existingCache = mediaCache.get(cleanUrl);
    if (existingCache && (existingCache.failed || existingCache.tainted)) {
      mediaCache.delete(cleanUrl);
    }
    const plan = buildTimelinePlan();
    const scene = plan.scenes[idx];
    const prev = transientWanClips.get(idx);
    if (prev && prev.url !== cleanUrl) {
      const cached = mediaCache.get(prev.url);
      if (cached?.el && cached.kind === 'video') {
        try { cached.el.pause(); } catch (_) {}
      }
    }
    transientWanClips.set(idx, {
      url: cleanUrl,
      label: String(label || ''),
      mediaAssetIdAtAttach: scene?.media_asset_id || '',
    });
    if (modeState !== 'live' || ($('v') && !$('v').hidden)) {
      setMode('live');
    }
    seekToScene(idx, { syncInspector: false });
  }

  function clearAllWanClips() {
    for (const entry of transientWanClips.values()) {
      const cached = mediaCache.get(entry.url);
      if (cached?.el && cached.kind === 'video') {
        try { cached.el.pause(); } catch (_) {}
      }
    }
    transientWanClips.clear();
  }

  function handleScenesMutated(detail) {
    if (!detail || typeof detail !== 'object') return;
    if (detail.type === 'reset') {
      clearAllWanClips();
    } else if (detail.type === 'reorder') {
      const from = detail.from;
      const to = detail.to;
      if (!Number.isInteger(from) || !Number.isInteger(to) || from === to) return;
      const remapped = new Map();
      for (const [k, v] of transientWanClips.entries()) {
        let nextK = k;
        if (k === from) nextK = to;
        else if (from < to && k > from && k <= to) nextK = k - 1;
        else if (from > to && k >= to && k < from) nextK = k + 1;
        remapped.set(nextK, v);
      }
      transientWanClips.clear();
      for (const [k, v] of remapped.entries()) transientWanClips.set(k, v);
    } else if (detail.type === 'remove') {
      const index = detail.index;
      if (!Number.isInteger(index)) return;
      const removed = transientWanClips.get(index);
      if (removed) {
        const cached = mediaCache.get(removed.url);
        if (cached?.el && cached.kind === 'video') {
          try { cached.el.pause(); } catch (_) {}
        }
      }
      const remapped = new Map();
      for (const [k, v] of transientWanClips.entries()) {
        if (k === index) continue;
        remapped.set(k > index ? k - 1 : k, v);
      }
      transientWanClips.clear();
      for (const [k, v] of remapped.entries()) transientWanClips.set(k, v);
    }
    if (!playing) renderNow();
  }

  function syncVisibility() {
    const wrap = $('wb-live-stage-wrap');
    const video = $('v');
    const renderBox = $('wb-live-render');
    if (!wrap) return;
    const hideForVideo = Boolean(video && !video.hidden);
    const hideForRender = Boolean(renderBox && !renderBox.hidden);
    if (hideForVideo) modeState = 'render';
    else modeState = 'live';
    wrap.hidden = hideForVideo || hideForRender;
    if (wrap.hidden) {
      if (playing) setPlaying(false);
    } else {
      scheduleResize();
    }
    notifySubscribers(cachedPlan || buildTimelinePlan());
  }

  // --- Initialization & Event Wiring ---
  function init() {
    const canvas = $('wb-live-canvas');
    if (!canvas) return;

    $('wb-live-play-btn')?.addEventListener('click', togglePlay);
    $('wb-live-prev-btn')?.addEventListener('click', () => stepScene(-1));
    $('wb-live-next-btn')?.addEventListener('click', () => stepScene(1));

    $('wb-live-voice-btn')?.addEventListener('click', () => {
      voiceOn = !voiceOn;
      const b = $('wb-live-voice-btn');
      if (b) {
        b.textContent = voiceOn ? '🔊 Voice On' : '🔇 Voice Off';
        b.setAttribute('aria-pressed', voiceOn ? 'true' : 'false');
      }
      if (!voiceOn) stopSpeech();
    });

    const scrubEl = $('wb-live-scrub');
    if (scrubEl) {
      scrubEl.addEventListener('input', (e) => {
        const plan = buildTimelinePlan();
        const maxVal = Number(scrubEl.max) || 1000;
        const target = (Number(e.target.value) / maxVal) * plan.totalDuration;
        seekToTime(target, { syncInspector: false });
      });
      scrubEl.addEventListener('change', (e) => {
        const plan = buildTimelinePlan();
        const maxVal = Number(scrubEl.max) || 1000;
        const target = (Number(e.target.value) / maxVal) * plan.totalDuration;
        seekToTime(target, { syncInspector: true });
      });
    }

    const controlIds = [
      't', 's', 'style', 'transition', 'refstyle', 'aspect_ratio', 'music_mood',
      'voice_provider', 'voice_name', 'voice_gender', 'speed', 'language',
      'alignment', 'caption_mode', 'voice_volume', 'music_volume', 'music',
      'sfx', 'target-seconds', 'pacing-mode',
    ];
    for (const id of controlIds) {
      const el = $(id);
      if (!el) continue;
      const handler = () => {
        if (id === 'aspect_ratio') scheduleResize();
        if (!playing) renderNow();
      };
      el.addEventListener('input', handler);
      el.addEventListener('change', handler);
    }

    const timelineEl = $('timeline');
    if (timelineEl) {
      const tlHandler = () => { if (!playing) renderNow(); };
      timelineEl.addEventListener('input', tlHandler);
      timelineEl.addEventListener('change', tlHandler);
    }

    if (typeof window !== 'undefined') {
      window.addEventListener('studio:assets-changed', () => { if (!playing) renderNow(); });
      window.addEventListener('studio:wan-clip-attached', (e) => {
        const d = e?.detail;
        if (d && Number.isInteger(d.sceneIndex) && typeof d.url === 'string' && d.url) {
          attachWanClip(d.sceneIndex, d.url, d.label || '');
        } else if (!playing) {
          renderNow();
        }
      });
      window.addEventListener('studio:scenes-mutated', (e) => handleScenesMutated(e?.detail));
      window.addEventListener('studio:style-recipe-loaded', (e) => {
        const d = e?.detail;
        const rid = d?.recipe_id ?? d?.id ?? d?.recipe?.id;
        const pal = d?.palette ?? d?.recipe?.palette;
        if (cacheStyleRecipePalette(rid, pal) && !playing) renderNow();
      });
      window.addEventListener('resize', scheduleResize);
    }

    if (typeof document !== 'undefined') {
      document.addEventListener('visibilitychange', () => {
        if (document.hidden && playing) setPlaying(false);
      });
    }

    if (window.StudioCreator?.subscribe) {
      window.StudioCreator.subscribe((snapshot) => {
        latestSnapshot = snapshot;
        if (lastProjectEditEpoch !== null && snapshot.projectEditEpoch !== lastProjectEditEpoch) {
          clearAllWanClips();
        }
        lastProjectEditEpoch = snapshot.projectEditEpoch ?? null;
        if (Array.isArray(snapshot.scenes)) {
          if (snapshot.scenes.length === 0) {
            clearAllWanClips();
          }
          for (const sc of snapshot.scenes) {
            if (!sc) continue;
            const rid = sc.style_recipe_id;
            const inlinePal = sc.style_review?.palette || sc.style_detail?.palette;
            if (inlinePal && Number.isInteger(rid)) {
              cacheStyleRecipePalette(rid, inlinePal);
            }
            if (Number.isInteger(rid) && rid >= 1 && rid <= 630 && !styleRecipeCache.has(rid)) {
              fetchStyleRecipeOnce(rid);
            }
          }
        }
        scheduleResize();
        if (!playing) renderNow();
      });
    }

    const wrap = $('wb-live-stage-wrap');
    if (wrap && typeof window !== 'undefined' && typeof window.ResizeObserver === 'function') {
      resizeObserver = new window.ResizeObserver(scheduleResize);
      resizeObserver.observe(wrap);
    }

    if (typeof window !== 'undefined' && typeof window.MutationObserver === 'function') {
      const obs = new window.MutationObserver(syncVisibility);
      if ($('v')) obs.observe($('v'), { attributes: true, attributeFilter: ['hidden'] });
      if ($('wb-live-render')) obs.observe($('wb-live-render'), { attributes: true, attributeFilter: ['hidden'] });
    }

    syncVisibility();
    resizeCanvas();
    renderNow();
  }

  // Expose frozen public control surface (§5.1)
  if (typeof window !== 'undefined') {
    window.StudioLivePreview = Object.freeze({
      seekToTime,
      seekToScene,
      setPlaying,
      togglePlay,
      stepScene,
      attachWanClip,
      setMode,
      getState: () => buildPublicState(),
      renderNow,
      subscribe(listener) {
        if (typeof listener !== 'function') throw new Error('Invalid StudioLivePreview listener');
        subscribers.add(listener);
        try { listener(buildPublicState()); } catch (_) {}
        return () => subscribers.delete(listener);
      },
    });
  }

  if (typeof document !== 'undefined') {
    if (document.readyState === 'loading') {
      document.addEventListener('DOMContentLoaded', init);
    } else {
      init();
    }
  }
})();
