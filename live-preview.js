/* AI Reels Studio — Real-Time 60fps Canvas Preview Player
 * Visualizes script scenes, aspect ratio (9:16 / 16:9 / 21:9 / 1:1 / 4:5),
 * look/style palette, 4-angle camera motion, audio-reactive waveform bars,
 * headline, and word-by-word karaoke captions instantly BEFORE rendering.
 */
(() => {
  'use strict';

  const $ = (id) => document.getElementById(id);

  const PALETTES = {
    cinematic: { bg1: '#0b0e1c', bg2: '#1b1438', accent: '#a78bfa', glow: '#38bdf8', text: '#f8fafc' },
    minimal:   { bg1: '#e2e8f0', bg2: '#f8fafc', accent: '#2563eb', glow: '#0ea5e9', text: '#0f172a' },
    neon:      { bg1: '#050814', bg2: '#0f1d38', accent: '#22d3ee', glow: '#f43f5e', text: '#ecfeff' },
    bold:      { bg1: '#1c0f13', bg2: '#36121b', accent: '#fb7185', glow: '#fbbf24', text: '#fff1f2' },
  };

  const RATIOS = {
    '9:16': [360, 640],
    '16:9': [640, 360],
    '21:9': [672, 288],
    '1:1':  [440, 440],
    '4:5':  [400, 500],
  };

  let playing = false;
  let rafId = 0;
  let startTs = 0;
  let elapsed = 0;
  let lastSceneIdx = -1;
  let voiceOn = false;

  const particles = Array.from({ length: 28 }, (_, i) => ({
    x: (i * 0.37) % 1,
    y: (i * 0.61) % 1,
    r: 1.5 + (i % 5) * 1.1,
    sp: 0.012 + (i % 7) * 0.004,
    alpha: 0.14 + (i % 4) * 0.08,
  }));

  function readProject() {
    const raw = ($('s')?.value || '').trim();
    const scenes = raw
      ? raw.split(/\r?\n/).map((l) => l.trim()).filter(Boolean)
      : [
          'Preview your story in real time before rendering.',
          'Switch platform size, style, voice, and music mood live.',
          'Watch smooth camera motion, waveform bars, and karaoke captions.',
        ];
    const style = $('style')?.value || 'cinematic';
    const ratio = $('aspect_ratio')?.value || '9:16';
    const captions = $('caption_mode')?.value || 'karaoke';
    const title = ($('t')?.value || 'AI REELS STUDIO').trim().toUpperCase();
    const durInput = Number($('target-seconds')?.value) || 0;
    const totalDur = durInput > 0 ? Math.min(240, Math.max(scenes.length * 3, durInput)) : scenes.length * 4.5;
    const perScene = totalDur / scenes.length;
    return { scenes, style, ratio, captions, title, totalDur, perScene };
  }

  function wrapText(ctx, text, maxWidth) {
    const words = text.split(/\s+/);
    const lines = [];
    let cur = '';
    for (const w of words) {
      const next = cur ? cur + ' ' + w : w;
      if (ctx.measureText(next).width <= maxWidth) {
        cur = next;
      } else {
        if (cur) lines.push(cur);
        cur = w;
      }
    }
    if (cur) lines.push(cur);
    return lines;
  }

  function speakScene(text) {
    if (!voiceOn || !('speechSynthesis' in window)) return;
    try {
      window.speechSynthesis.cancel();
      const utter = new SpeechSynthesisUtterance(text);
      utter.lang = ($('language')?.value === 'bn') ? 'bn-BD' : 'en-US';
      const spd = Number($('speed')?.value) || 0;
      utter.rate = Math.max(0.7, Math.min(1.4, 1 + spd / 100));
      window.speechSynthesis.speak(utter);
    } catch (_) {
      // ignore speech errors
    }
  }

  function stopSpeech() {
    try { if ('speechSynthesis' in window) window.speechSynthesis.cancel(); } catch (_) {}
  }

  function drawFrame(now) {
    const canvas = $('wb-live-canvas');
    if (!canvas) return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;

    const proj = readProject();
    const [cw, ch] = RATIOS[proj.ratio] || RATIOS['9:16'];
    if (canvas.width !== cw || canvas.height !== ch) {
      canvas.width = cw;
      canvas.height = ch;
    }

    if (playing) {
      if (!startTs) startTs = now - elapsed * 1000;
      elapsed = ((now - startTs) / 1000) % proj.totalDur;
    }

    const sceneIdx = Math.min(proj.scenes.length - 1, Math.floor(elapsed / proj.perScene));
    const localT = (elapsed - sceneIdx * proj.perScene) / proj.perScene; // 0..1
    const text = proj.scenes[sceneIdx];
    const pal = PALETTES[proj.style] || PALETTES.cinematic;

    if (playing && sceneIdx !== lastSceneIdx) {
      lastSceneIdx = sceneIdx;
      speakScene(text);
    }

    // 1. Background gradient + camera motion transform
    ctx.save();
    const camMode = sceneIdx % 4;
    let scale = 1.0, tx = 0, ty = 0;
    if (camMode === 0) { scale = 1.0 + 0.09 * localT; }
    else if (camMode === 1) { scale = 1.06; tx = (localT - 0.5) * cw * 0.04; }
    else if (camMode === 2) { scale = 1.09 - 0.09 * localT; }
    else { scale = 1.06; tx = (0.5 - localT) * cw * 0.04; }

    ctx.translate(cw / 2 + tx, ch / 2 + ty);
    ctx.scale(scale, scale);
    ctx.translate(-cw / 2, -ch / 2);

    const grad = ctx.createLinearGradient(0, 0, cw, ch);
    grad.addColorStop(0, pal.bg1);
    grad.addColorStop(1, pal.bg2);
    ctx.fillStyle = grad;
    ctx.fillRect(-20, -20, cw + 40, ch + 40);

    // 2. Ambient cinematic glow orb
    const ox = cw * (0.5 + 0.16 * Math.sin(elapsed * 0.7 + sceneIdx));
    const oy = ch * (0.42 + 0.08 * Math.cos(elapsed * 0.5 + sceneIdx));
    const orb = ctx.createRadialGradient(ox, oy, 8, ox, oy, Math.max(cw, ch) * 0.52);
    orb.addColorStop(0, pal.glow + '44');
    orb.addColorStop(0.5, pal.accent + '22');
    orb.addColorStop(1, 'transparent');
    ctx.fillStyle = orb;
    ctx.fillRect(-20, -20, cw + 40, ch + 40);

    // 3. Drifting bokeh particles
    for (const p of particles) {
      const px = ((p.x + elapsed * p.sp * 0.6) % 1) * cw;
      const py = ((p.y - elapsed * p.sp + 10) % 1) * ch;
      ctx.beginPath();
      ctx.arc(px, py, p.r, 0, Math.PI * 2);
      ctx.fillStyle = pal.glow + Math.round(p.alpha * 255).toString(16).padStart(2, '0');
      ctx.fill();
    }

    // 4. Stylized geometric center ring (syncs with scene index)
    const cx = cw / 2, cy = ch * 0.43;
    const rad = Math.min(cw, ch) * (0.14 + 0.015 * Math.sin(elapsed * 3.5));
    ctx.beginPath();
    ctx.arc(cx, cy, rad, 0, Math.PI * 2);
    ctx.strokeStyle = pal.accent + '66';
    ctx.lineWidth = 2;
    ctx.stroke();

    // 5. Audio-reactive equalizer waveform bars
    const barCount = 18;
    const barSpan = Math.min(cw * 0.55, 220);
    const barGap = barSpan / barCount;
    for (let i = 0; i < barCount; i++) {
      const wave = 0.25 + 0.75 * Math.abs(Math.sin(elapsed * 5.2 + i * 0.55 + sceneIdx));
      const bh = (playing ? 34 : 16) * wave;
      const bx = cx - barSpan / 2 + i * barGap + barGap * 0.2;
      ctx.fillStyle = i % 2 === 0 ? pal.accent : pal.glow;
      ctx.globalAlpha = 0.85;
      ctx.fillRect(bx, cy - bh / 2, Math.max(2, barGap * 0.55), bh);
    }
    ctx.globalAlpha = 1;
    ctx.restore();

    // 6. Subtle filmic vignette
    const vig = ctx.createRadialGradient(cw / 2, ch / 2, Math.min(cw, ch) * 0.28, cw / 2, ch / 2, Math.max(cw, ch) * 0.72);
    vig.addColorStop(0, 'transparent');
    vig.addColorStop(1, 'rgba(0,0,0,0.48)');
    ctx.fillStyle = vig;
    ctx.fillRect(0, 0, cw, ch);

    // 7. Stationary crisp header HUD
    ctx.font = '700 10px Inter, system-ui, sans-serif';
    ctx.fillStyle = pal.accent;
    ctx.textAlign = 'left';
    ctx.fillText(proj.title.slice(0, 26), 18, 24);
    ctx.textAlign = 'right';
    ctx.fillText(`${String(sceneIdx + 1).padStart(2, '0')} / ${String(proj.scenes.length).padStart(2, '0')}`, cw - 18, 24);

    // 8. Live caption area (word-by-word karaoke or plain phrase)
    if (proj.captions !== 'off') {
      const fontSize = Math.max(13, Math.round(Math.min(cw, ch) * 0.048));
      ctx.font = `700 ${fontSize}px Inter, system-ui, sans-serif`;
      ctx.textAlign = 'center';
      const lines = wrapText(ctx, text, cw * 0.82).slice(0, 4);
      const lineH = fontSize * 1.35;
      const startY = ch * 0.70 - ((lines.length - 1) * lineH) / 2;
      const allWords = text.split(/\s+/);
      const activeWordIdx = Math.min(allWords.length - 1, Math.floor(localT * allWords.length));

      let wordCursor = 0;
      lines.forEach((line, li) => {
        const y = startY + li * lineH;
        const words = line.split(/\s+/);
        if (proj.captions === 'karaoke') {
          const totalW = ctx.measureText(line).width;
          let x = cw / 2 - totalW / 2;
          ctx.textAlign = 'left';
          for (const w of words) {
            const isActive = wordCursor === activeWordIdx;
            ctx.fillStyle = isActive ? '#fde047' : pal.text;
            ctx.fillText(w, x, y);
            x += ctx.measureText(w + ' ').width;
            wordCursor += 1;
          }
        } else {
          ctx.fillStyle = pal.text;
          ctx.fillText(line, cw / 2, y);
        }
      });
    }

    // 9. Thin progress bar along bottom edge
    ctx.fillStyle = 'rgba(255,255,255,0.14)';
    ctx.fillRect(0, ch - 4, cw, 4);
    ctx.fillStyle = pal.accent;
    ctx.fillRect(0, ch - 4, cw * (elapsed / proj.totalDur), 4);

    // 10. Update scrubber UI
    const timeEl = $('wb-live-time');
    if (timeEl) {
      timeEl.textContent = `${elapsed.toFixed(1)}s / ${proj.totalDur.toFixed(0)}s · Scene ${sceneIdx + 1}/${proj.scenes.length}`;
    }
    const scrub = $('wb-live-scrub');
    if (scrub) scrub.value = String(Math.round((elapsed / proj.totalDur) * 100));

    if (playing) {
      rafId = requestAnimationFrame(drawFrame);
    }
  }

  function syncVisibility() {
    const wrap = $('wb-live-stage-wrap');
    const video = $('v');
    const renderBox = $('wb-live-render');
    if (!wrap) return;
    const hideForVideo = video && !video.hidden;
    const hideForRender = renderBox && !renderBox.hidden;
    wrap.hidden = Boolean(hideForVideo || hideForRender);
    if (wrap.hidden && playing) {
      playing = false;
      stopSpeech();
      cancelAnimationFrame(rafId);
    }
  }

  function setPlaying(next) {
    playing = next;
    const btn = $('wb-live-play-btn');
    if (btn) btn.textContent = playing ? '⏸ Pause' : '▶ Live Preview';
    if (playing) {
      startTs = 0;
      lastSceneIdx = -1;
      rafId = requestAnimationFrame(drawFrame);
    } else {
      stopSpeech();
      cancelAnimationFrame(rafId);
    }
  }

  function init() {
    if (!$('wb-live-canvas')) return;
    $('wb-live-play-btn')?.addEventListener('click', () => setPlaying(!playing));
    $('wb-live-voice-btn')?.addEventListener('click', () => {
      voiceOn = !voiceOn;
      const b = $('wb-live-voice-btn');
      if (b) {
        b.textContent = voiceOn ? '🔊 Voice On' : '🔇 Voice Off';
        b.setAttribute('aria-pressed', voiceOn ? 'true' : 'false');
      }
      if (!voiceOn) stopSpeech();
    });
    $('wb-live-scrub')?.addEventListener('input', (e) => {
      const proj = readProject();
      elapsed = (Number(e.target.value) / 100) * proj.totalDur;
      startTs = performance.now() - elapsed * 1000;
      lastSceneIdx = -1;
      drawFrame(performance.now());
    });

    for (const id of ['s', 't', 'style', 'aspect_ratio', 'caption_mode', 'target-seconds']) {
      $(id)?.addEventListener('input', () => { if (!playing) drawFrame(performance.now()); });
      $(id)?.addEventListener('change', () => { if (!playing) drawFrame(performance.now()); });
    }

    const observer = new MutationObserver(syncVisibility);
    if ($('v')) observer.observe($('v'), { attributes: true, attributeFilter: ['hidden'] });
    if ($('wb-live-render')) observer.observe($('wb-live-render'), { attributes: true, attributeFilter: ['hidden'] });

    syncVisibility();
    drawFrame(performance.now());
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
