/* Shared v2.7 duration, media direction, style reference and report contracts. */
(() => {
  'use strict';
  const DEFAULTS = Object.freeze({max_duration_seconds:240,min_duration_seconds:1,max_script_characters:12000,max_scenes:40,max_scene_characters:300,fps:30,default_duration_seconds:30});
  const TRANSITIONS = Object.freeze(['fade','slide','zoom']);
  const VISUALS = Object.freeze(['orbit','grid','pulse','cube3d','torus3d']);
  const VISUAL_KINDS = Object.freeze(['auto','idea','workflow','model','voice','video','publishing','analytics','education','nature','typography']);
  const VISUAL_LABELS = Object.freeze({auto:'Auto · review suggestion',idea:'Idea / light bulb',workflow:'Workflow / connected steps',model:'Model / processor',voice:'Voice / waveform',video:'Video / storyboard',publishing:'Publishing / calendar',analytics:'Analytics / chart',education:'Education / book',nature:'Nature / leaf',typography:'Typography / neutral',imported_media:'Library media',cube3d:'Abstract 3D cube',torus3d:'Abstract 3D torus'});
  const PACING_MODES = Object.freeze(['exact','natural']);
  const characters = value => Array.from(String(value ?? '')).length;
  const words = value => String(value ?? '').trim().replace(/\s+/gu,' ');
  function capabilities(value) {
    if (!value || typeof value !== 'object') throw new Error('Video capabilities could not be loaded.');
    const result = {};
    for (const key of Object.keys(DEFAULTS)) {
      if (!Number.isInteger(value[key]) || value[key] < 1) throw new Error('The server returned invalid video limits.');
      result[key] = value[key];
    }
    if (result.max_duration_seconds > 240 || result.min_duration_seconds > result.max_duration_seconds || result.max_script_characters > 12000 || result.max_scenes > 40 || result.max_scene_characters > 300 || result.fps !== 30 || result.default_duration_seconds < result.min_duration_seconds || result.default_duration_seconds > result.max_duration_seconds) throw new Error('The server video limits do not match this studio release.');
    if (value.pacing_modes !== undefined && (!Array.isArray(value.pacing_modes) || !value.pacing_modes.length || value.pacing_modes.some(item => !PACING_MODES.includes(item)) || !value.pacing_modes.includes('exact'))) throw new Error('The server returned unsupported pacing modes.');
    result.pacing_modes = value.pacing_modes ? [...new Set(value.pacing_modes)] : ['exact'];
    result.default_pacing_mode = pacingMode(value.default_pacing_mode);
    if (!result.pacing_modes.includes(result.default_pacing_mode)) throw new Error('The default pacing mode is unavailable on this server.');
    return result;
  }
  function pacingMode(value = 'exact') {
    if (!PACING_MODES.includes(value)) throw new Error('Choose Exact length or Natural narration.');
    return value;
  }
  function pacingLabel(value) { return pacingMode(value) === 'natural' ? 'Natural narration' : 'Exact length'; }
  function targetLabel(value) { return pacingMode(value) === 'natural' ? 'Maximum video length · seconds' : 'Exact video length · seconds'; }
  function pacingHelp(value) {
    return pacingMode(value) === 'natural'
      ? 'The video ends after complete narration, scene tails and your minimum durations, up to this maximum. Shorter output is expected; every word and the chosen speaking speed are preserved.'
      : 'The video fills this exact length. Complete narration is preserved, and extra time becomes visual holds between scenes or after speech.';
  }
  function target(value, limits = DEFAULTS) {
    if (typeof value === 'string') {
      if (!/^\d+$/.test(value.trim())) throw new Error('Choose a whole number of seconds between ' + limits.min_duration_seconds + ' and ' + limits.max_duration_seconds + '.');
      value = Number(value.trim());
    }
    if (typeof value !== 'number' || !Number.isInteger(value) || value < limits.min_duration_seconds || value > limits.max_duration_seconds) throw new Error('Choose a video length from ' + limits.min_duration_seconds + ' to ' + limits.max_duration_seconds + ' seconds. The maximum is 4 minutes.');
    return value;
  }
  function script(value, limits = DEFAULTS) {
    if (typeof value !== 'string' || !value.trim()) throw new Error('Write the complete script for your video.');
    if (value.includes('\0')) throw new Error('The script contains an unsupported null character. Remove that character before preparing the video.');
    if (characters(value) > limits.max_script_characters) throw new Error('The script has ' + characters(value).toLocaleString() + ' characters. Edit it to ' + limits.max_script_characters.toLocaleString() + ' or fewer; no text will be removed automatically.');
    return value;
  }
  function styleRecipeFields(scene) {
    const id = scene.style_recipe_id, mode = scene.style_recipe_mode;
    if (id === undefined && mode === undefined) return {};
    if (!Number.isInteger(id) || id < 1 || id > 630) throw new Error('Choose a style recipe number from 1 to 630, or clear the scene’s recipe.');
    if (mode !== undefined && !['reference','palette'].includes(mode)) throw new Error('Choose Reference only or Apply palette colors for the style recipe.');
    return {style_recipe_id:id,style_recipe_mode:mode === undefined ? 'reference' : mode};
  }
  function mediaFields(scene) {
    const id = scene.media_asset_id, fit = scene.media_fit, start = scene.media_start;
    if (id === undefined && fit === undefined && start === undefined) return {};
    if (typeof id !== 'string' || !/^[a-f0-9]{32}$/.test(id)) throw new Error('Choose an imported media asset, or clear the scene media.');
    if (fit !== undefined && !['cover','contain'].includes(fit)) throw new Error('Choose Fill frame or Fit inside for the scene media.');
    if (start !== undefined && (typeof start !== 'number' || !Number.isFinite(start) || start < 0 || start > 240)) throw new Error('Media start must be between 0 and 240 seconds.');
    return {media_asset_id:id,media_fit:fit ?? 'cover',media_start:start ?? 0};
  }
  function scenes(value, seconds, limits = DEFAULTS) {
    const selected = target(seconds,limits);
    if (!Array.isArray(value) || !value.length || value.length > limits.max_scenes) throw new Error('Prepare between 1 and ' + limits.max_scenes + ' scenes.');
    let minimum = 0;
    const result = value.map((scene,index) => {
      if (!scene || typeof scene.narration !== 'string' || !scene.narration.trim() || characters(scene.narration) > limits.max_scene_characters) throw new Error('Scene ' + (index + 1) + ' must contain 1–' + limits.max_scene_characters + ' characters. Edit the scene; narration is never truncated.');
      const duration = scene.duration === undefined ? 0 : scene.duration;
      if (typeof duration !== 'number' || !Number.isFinite(duration) || duration < 0 || duration > limits.max_duration_seconds) throw new Error('Scene ' + (index + 1) + ' minimum duration must be 0–' + limits.max_duration_seconds + ' seconds. Zero means automatic.');
      const transition = scene.transition || 'fade', visual = scene.visual || 'orbit';
      if (!TRANSITIONS.includes(transition) || !VISUALS.includes(visual)) throw new Error('Choose a supported transition and visual for scene ' + (index + 1) + '.');
      minimum += duration;
      const result = {narration:scene.narration,transition,visual,duration,...styleRecipeFields(scene),...mediaFields(scene)};
      if (scene.visual_kind !== undefined) {
        if (!VISUAL_KINDS.includes(scene.visual_kind)) throw new Error('Choose a supported visual subject for scene ' + (index + 1) + '.');
        result.visual_kind = scene.visual_kind;
      }
      if (scene.headline !== undefined) {
        if (typeof scene.headline !== 'string' || characters(scene.headline) > 72 || /[\u0000-\u001f\u007f-\u009f]/u.test(scene.headline)) throw new Error('Scene ' + (index + 1) + ' headline must be at most 72 characters without control characters.');
        result.headline = scene.headline.trim();
      }
      return result;
    });
    if (minimum > selected + 1e-9) throw new Error('Scene minimum durations total ' + Number(minimum.toFixed(3)) + ' seconds, above your selected ' + selected + '-second video. Reduce the scene minima or choose a longer video.');
    return result;
  }
  function aligned(text, storyboard) { return Array.isArray(storyboard) && storyboard.length > 0 && words(text) === words(storyboard.map(scene => scene.narration ?? '').join(' ')); }
  function preparationBody(text, seconds, storyboard = [], transition = 'fade', limits = DEFAULTS, mode = 'exact') {
    const value = {script:script(text,limits),target_seconds:target(seconds,limits),pacing_mode:pacingMode(mode),transition};
    if (aligned(text,storyboard)) value.storyboard = scenes(storyboard,value.target_seconds,limits);
    return value;
  }
  function projectBody(settings, storyboard, limits = DEFAULTS) {
    const seconds = target(settings.target_seconds,limits), text = script(settings.script,limits);
    const board = scenes(storyboard,seconds,limits);
    if (!aligned(text,board)) throw new Error('The script changed. Prepare its scenes again before quoting or rendering.');
    // Canonical scene lines keep narration and timeline metadata aligned. Only
    // whitespace changes; every submitted word has been checked above.
    return {...settings,target_seconds:seconds,pacing_mode:pacingMode(settings.pacing_mode),script:board.map(scene => scene.narration).join('\n'),storyboard:board};
  }
  function durationLabel(value) {
    if (!Number.isFinite(Number(value))) return 'Choose a duration';
    const seconds = Number(Number(value).toFixed(2)), minutes = Math.floor(seconds / 60), remainder = Number((seconds % 60).toFixed(2));
    return minutes ? minutes + ' min' + (remainder ? ' ' + remainder + ' sec' : '') : seconds + ' sec';
  }
  function legacyDuration(project, limits = DEFAULTS) {
    if (project.target_seconds !== null && project.target_seconds !== undefined) {
      try { return {seconds:target(project.target_seconds,limits),source:'saved target'}; }
      catch (_) { return {seconds:null,source:'invalid saved target',message:'This saved target exceeds the current 4-minute policy or is invalid. Choose a valid duration before rendering this copy.'}; }
    }
    let measured = null;
    if (Array.isArray(project.actual_durations) && project.actual_durations.length && project.actual_durations.every(value => typeof value === 'number' && Number.isFinite(value) && value > 0)) measured = project.actual_durations.reduce((a,b) => a + b,0);
    else if (typeof project.duration === 'number' && Number.isFinite(project.duration) && project.duration > 0) measured = project.duration;
    if (measured !== null && Math.ceil(measured) >= limits.min_duration_seconds && Math.ceil(measured) <= limits.max_duration_seconds) return {seconds:Math.ceil(measured),source:'previous measured duration',message:'This older project had no saved target. The previous measured duration was rounded up to ' + Math.ceil(measured) + ' seconds; review this length before rendering a copy.'};
    return {seconds:null,source:'duration not available',message:measured !== null ? 'This older video exceeds the 4-minute cap. Choose a valid length and edit its narration; the studio will not trim it automatically.' : 'This older project has no recorded duration. Choose 1–' + limits.max_duration_seconds + ' seconds explicitly before preparing this copy.'};
  }
  function copyPacing(project) { return pacingMode(project.pacing_mode ?? 'exact'); }
  function fitReport(value, settings, sceneCount) {
    // Older servers/fixtures did not provide a report. Never fabricate measured
    // or estimated numbers when the report is absent.
    if (value === undefined || value === null) return null;
    const mode = pacingMode(settings.pacing_mode), seconds = target(settings.target_seconds);
    const nonnegative = item => typeof item === 'number' && Number.isFinite(item) && item >= 0;
    if (value.basis !== 'heuristic' || value.pacing_mode !== mode || value.target_seconds !== seconds || !['likely_overflow','substantial_holds','within_estimate'].includes(value.status)) throw new Error('The pacing estimate does not match the current duration and mode. Prepare the script again.');
    if (!nonnegative(value.estimated_speech_seconds) || !nonnegative(value.estimated_required_seconds) || !Array.isArray(value.scenes) || value.scenes.length !== sceneCount || !sceneCount || sceneCount > 40) throw new Error('The server returned incomplete pacing estimates. Prepare the script again.');
    const overflow = value.status === 'likely_overflow';
    if (overflow ? value.estimated_output_seconds !== null || value.estimated_added_hold_seconds !== null : !nonnegative(value.estimated_output_seconds) || value.estimated_output_seconds < 1 || value.estimated_output_seconds > seconds + 0.001 || !nonnegative(value.estimated_added_hold_seconds) || value.estimated_added_hold_seconds > value.estimated_output_seconds + 0.001) throw new Error('The server returned inconsistent pacing totals.');
    if (value.suggested_target_seconds !== null && (!Number.isInteger(value.suggested_target_seconds) || value.suggested_target_seconds < 1 || value.suggested_target_seconds > 240)) throw new Error('The suggested video length is outside the supported range.');
    const scenes = value.scenes.map((scene,index) => {
      if (scene.scene !== index + 1 || !nonnegative(scene.estimated_speech_seconds) || !nonnegative(scene.minimum_seconds) || scene.minimum_seconds > 240 || !nonnegative(scene.estimated_required_seconds)) throw new Error('The pacing estimate does not match the prepared scenes.');
      if (overflow ? scene.estimated_output_seconds !== null || scene.estimated_added_hold_seconds !== null : !nonnegative(scene.estimated_output_seconds) || !nonnegative(scene.estimated_added_hold_seconds) || scene.estimated_added_hold_seconds > scene.estimated_output_seconds + 0.001) throw new Error('The server returned inconsistent scene pacing.');
      return {...scene};
    });
    return {...value,scenes};
  }
  function fitDisplay(report) {
    if (!report) return {title:'Narration & pacing',status:'unavailable',lead:'Prepare this script to see its estimated narration, scene timing and added visual holds.',rows:[],scenes:[],note:'Text estimates are approximate. Actual synthesized voice determines whether the video fits.'};
    const estimated = value => '≈ ' + durationLabel(Number(value.toFixed(2)));
    const rows = [
      ['Narration audio',estimated(report.estimated_speech_seconds)],
      ['Required scene timing',estimated(report.estimated_required_seconds)]
    ];
    let lead;
    if (report.status === 'likely_overflow') {
      lead = 'Narration and scene minimums may exceed your ' + report.target_seconds + '-second ' + (report.pacing_mode === 'natural' ? 'maximum.' : 'target.');
      lead += report.suggested_target_seconds === null ? ' The estimate exceeds the 240-second cap. Shorten the script or reduce scene minimums.' : ' Try at least ' + report.suggested_target_seconds + ' seconds, or edit the script or scene minimums. This is an estimate.';
    } else {
      rows.push(['Projected video',estimated(report.estimated_output_seconds)],['Added visual hold',estimated(report.estimated_added_hold_seconds)]);
      lead = report.pacing_mode === 'natural'
        ? 'The video can finish before your maximum. Scene tails and your minimum durations still add visual time.'
        : report.status === 'substantial_holds' ? 'A substantial part of this exact-length video is expected to be added visual hold. Choose Natural narration for shorter output, or keep this timing intentionally.' : 'This estimate includes the visual time needed to fill your selected exact length.';
    }
    return {title:'Estimated narration & pacing',status:report.status,lead,rows,
      scenes:report.scenes.map(scene => 'Scene ' + scene.scene + ' · narration ' + estimated(scene.estimated_speech_seconds) + ' · your minimum ' + durationLabel(scene.minimum_seconds) + ' · required ' + estimated(scene.estimated_required_seconds) + (scene.estimated_output_seconds === null ? ' · output unavailable while over the limit' : ' · video ' + estimated(scene.estimated_output_seconds) + ' · added hold ' + estimated(scene.estimated_added_hold_seconds))),
      note:'Heuristic only — no voice has been synthesized. Required timing combines narration plus a scene tail or your minimum, whichever is longer, for each scene. Added hold excludes pauses already inside narration audio.'};
  }
  function measuredDisplay(project) {
    const valid = value => typeof value === 'number' && Number.isFinite(value) && value >= 0;
    if (project.status !== 'ready' || !valid(project.duration) || project.duration <= 0 || project.duration > 240 || !valid(project.narration_seconds) || project.narration_seconds > project.duration + 0.001) return null;
    const hold = valid(project.added_hold_seconds) ? project.added_hold_seconds : project.duration - project.narration_seconds;
    if (hold < -0.001 || hold > project.duration + 0.001 || Math.abs(project.narration_seconds + hold - project.duration) > 0.01) return null;
    const rows = [['Rendered video',durationLabel(project.duration)],['Narration audio',durationLabel(project.narration_seconds)],['Added visual hold',durationLabel(Math.max(0,hold))]];
    if (project.pacing_mode === 'natural' && valid(project.unused_target_seconds)) rows.push(['Unused maximum',durationLabel(project.unused_target_seconds)]);
    const scenes = Array.isArray(project.scene_timing) && project.scene_timing.length <= 40 ? project.scene_timing.filter(scene => Number.isInteger(scene.scene) && scene.scene > 0 && valid(scene.duration) && valid(scene.narration_seconds) && valid(scene.added_hold_seconds) && Math.abs(scene.duration - scene.narration_seconds - scene.added_hold_seconds) <= 0.01).map(scene => 'Scene ' + scene.scene + ' · video ' + durationLabel(scene.duration) + ' · narration audio ' + durationLabel(scene.narration_seconds) + ' · added hold ' + durationLabel(scene.added_hold_seconds)) : [];
    return {title:'Measured timing · this completed render',rows,scenes,note:'Narration audio includes pauses inside the synthesized clips. Added visual hold is time the renderer adds after those clips.'};
  }
  function measuredText(project) {
    const report = measuredDisplay(project);
    return report ? 'Measured: ' + report.rows.map(row => row[0].toLowerCase() + ' ' + row[1]).join(' · ') : '';
  }
  function visualReview(value) {
    if (!value || typeof value !== 'object' || ![...VISUAL_KINDS,'cube3d','torus3d','imported_media'].includes(value.kind) || value.kind === 'auto' || typeof value.headline !== 'string' || characters(value.headline) > 72 || !['storyboard','keyword','fallback','legacy3d','library'].includes(value.source) || typeof value.needs_review !== 'boolean') return null;
    return {kind:value.kind,headline:value.headline,source:value.source,needs_review:value.needs_review};
  }
  function visualReviewText(value) {
    const review = visualReview(value);
    if (!review) return 'Prepare this scene to review its suggested illustration. Auto uses a limited keyword vocabulary; check that the picture supports the narration.';
    const subject = VISUAL_LABELS[review.kind];
    if (review.source === 'library') return 'Imported library media · Check that the footage matches this narration. Source audio is muted; a short clip holds its last frame.';
    if (review.source === 'legacy3d') return subject + ' · Legacy geometry is selected. Check that an abstract visual suits the narration; choose a visual subject to use a matching illustration.';
    if (review.source === 'fallback') return 'Neutral typography suggested. No supported subject matched this narration; choose an illustration if one fits.';
    return subject + (review.source === 'storyboard' ? ' · Selected in storyboard.' : ' · Keyword suggestion; review the meaning.') + (review.headline ? ' Heading: “' + review.headline + '”.' : '');
  }
  function styleReference(value) {
    if (!value || typeof value !== 'object' || Array.isArray(value)) return null;
    const validText = (item,max) => typeof item === 'string' && item.length > 0 && item.length <= max && !/[\u0000-\u001f\u007f]/u.test(item);
    if (!Number.isInteger(value.id) || value.id < 1 || value.id > 630 || !['reference','palette'].includes(value.mode) || !validText(value.title,300) || !validText(value.source_revision,128) || !validText(value.source_url,700) || value.palette_applied !== (value.mode === 'palette') || typeof value.contrast_adjusted !== 'boolean' || value.mode === 'reference' && value.contrast_adjusted || typeof value.background !== 'string' || !/^[a-f0-9]{6}$/i.test(value.background) || typeof value.foreground !== 'string' || !/^[a-f0-9]{6}$/i.test(value.foreground) || value.geometry_applied !== false || value.direction_status !== 'reference_only') return null;
    return {id:value.id,title:value.title,mode:value.mode,source_revision:value.source_revision,source_url:value.source_url,palette_applied:value.palette_applied,background:value.background.toUpperCase(),foreground:value.foreground.toUpperCase(),contrast_adjusted:value.contrast_adjusted,geometry_applied:false,direction_status:'reference_only'};
  }
  function visualSyncDisplay(project) {
    const value = project?.visual_sync;
    if (project?.status !== 'ready' || !value || value.schema !== 'ai-reels-studio.visual-sync.v1' || !Number.isInteger(value.scene_count) || value.scene_count < 1 || value.scene_count > 40 || !Array.isArray(value.scenes) || value.scenes.length !== value.scene_count || typeof value.hold_ratio !== 'number' || !Number.isFinite(value.hold_ratio) || value.hold_ratio < 0 || value.hold_ratio > 1) return null;
    const validText = item => typeof item === 'string' && item.length <= 600;
    const rows = [['Scenes in report',String(value.scene_count)],['Added visual holds',(value.hold_ratio * 100).toFixed(1) + '%']];
    let estimated = 0, references = 0, palettes = 0;
    const scenes = [];
    for (let index = 0; index < value.scenes.length; index++) {
      const scene = value.scenes[index];
      if (!scene || scene.scene !== index + 1 || !Number.isInteger(scene.start_frame) || !Number.isInteger(scene.end_frame) || scene.start_frame < 0 || scene.end_frame <= scene.start_frame || scene.end_frame > 7200 || !validText(scene.kind) || !validText(scene.headline) || typeof scene.needs_review !== 'boolean' || !['storyboard','keyword','fallback','legacy3d','library'].includes(scene.source) || !['plain','karaoke','off'].includes(scene.caption_mode) || !validText(scene.timing_source) || !validText(scene.timing_precision)) return null;
      const approximate = scene.timing_precision !== 'word';
      if (approximate && scene.caption_mode !== 'off') estimated++;
      const timing = scene.caption_mode === 'off' ? 'Captions off' : (scene.caption_mode === 'karaoke' ? 'Karaoke' : 'Plain captions') + ' · ' + (approximate ? 'estimated phrase timing' : 'word timestamps');
      const subject = VISUAL_LABELS[scene.kind] || (scene.kind === 'cube3d' ? 'Abstract 3D cube' : scene.kind === 'torus3d' ? 'Abstract 3D torus' : scene.kind);
      let description = 'Scene ' + scene.scene + ' · ' + durationLabel(scene.start_frame / 30) + '–' + durationLabel(scene.end_frame / 30) + ' · ' + subject + (scene.needs_review ? ' · visual review needed' : scene.source === 'storyboard' ? ' · storyboard choice' : ' · renderer suggestion') + '\n' + (scene.headline ? '“' + scene.headline + '” · ' : '') + timing + ' (' + scene.timing_source.replace(/_/g,' ') + ').';
      if (scene.media_source !== undefined) {
        const media = scene.media_source;
        if (media && /^[a-f0-9]{32}$/.test(media.id) && /^[a-f0-9]{64}$/.test(media.sha256) && ['image','video'].includes(media.kind) && ['cover','contain'].includes(media.fit) && media.source_audio === 'muted' && media.semantic_match_verified === false && Number.isFinite(media.start_seconds) && Number.isFinite(media.planned_frozen_tail_seconds)) {
          description += '\nImported '+media.kind+' · '+(media.fit === 'cover' ? 'fills the frame' : 'fits inside the frame')+' · source audio muted.';
          if (media.kind === 'video') description += ' Starts at '+media.start_seconds+'s; planned final-frame hold '+media.planned_frozen_tail_seconds+'s.';
          description += ' Confirm the picture matches your narration.';
        } else description += '\nImported media receipt is unavailable or inconsistent.';
      }
      if (scene.style_reference !== undefined) {
        const reference = styleReference(scene.style_reference);
        if (reference) {
          references++; if (reference.palette_applied) palettes++;
          description += '\nStyle recipe ' + reference.id + ' · ' + reference.title + ' · ' + (reference.palette_applied ? 'Palette colors applied.' : 'Reference only; palette colors were not applied.') + (scene.media_source ? ' Overlay/letterbox background #' : ' Rendered background #') + reference.background + ', foreground #' + reference.foreground + (reference.contrast_adjusted ? ' · foreground adjusted for contrast.' : '.') + ' Material, lighting and movement remain references; recipe geometry was not applied. Source revision ' + reference.source_revision + '.';
        } else description += '\nStyle reference receipt is unavailable or inconsistent. Review the actual render before relying on its palette.';
      }
      scenes.push(description);
    }
    rows.push(['Estimated caption scenes',String(estimated)]);
    if (references) rows.push(['Style recipes recorded',String(references)],['Palettes applied',String(palettes)]);
    const warnings = Array.isArray(value.warnings) ? value.warnings.filter(validText).slice(0,12) : [];
    return {title:'Visual & caption review · this render',scene_label:'Visual and caption choices by scene',status:estimated || warnings.length || value.hold_ratio > .25 ? 'substantial_holds' : 'review',lead:warnings.join(' '),rows,scenes,note:'These records describe the renderer’s choices and timing sources. Review the pictures against the narration; they do not certify semantic accuracy. Offline captions use approximate phrase timing.'};
  }
  function renderChapters(project) {
    if (project?.status !== 'ready' || !Array.isArray(project.scenes) || !Array.isArray(project.actual_durations) || !project.scenes.length || project.scenes.length > 40 || project.actual_durations.length !== project.scenes.length) return [];
    let cursor = 0;
    const result = [];
    for (const [index,seconds] of project.actual_durations.entries()) {
      if (typeof seconds !== 'number' || !Number.isFinite(seconds) || seconds <= 0 || Math.abs(seconds * 30 - Math.round(seconds * 30)) > .0001) return [];
      const frames = Math.round(seconds * 30);
      result.push({scene:index + 1,start:cursor / 30,seconds:frames / 30}); cursor += frames;
    }
    if (cursor > 7200 || (project.actual_frames !== undefined && (!Number.isInteger(project.actual_frames) || project.actual_frames !== cursor))) return [];
    return result;
  }
  function renderMatches(project,body) {
    // A matching scene count is not enough to seek an older render from an
    // edited storyboard. Compare every media-affecting input, ignoring only
    // names, progress, billing and informational model-source metadata.
    try {
      if (!renderChapters(project).length || !body || target(project.target_seconds) !== target(body.target_seconds)) return false;
      if (pacingMode(project.pacing_mode) !== pacingMode(body.pacing_mode)) return false;
      const defaults = {style:'cinematic',transition:'fade',language:'en',voice_provider:'offline',voice_gender:'female',speed:0,alignment:'native',caption_mode:'karaoke',voice_volume:1,music_volume:1,music:true,sfx:true};
      for (const [key,value] of Object.entries(defaults)) if ((project[key] ?? value) !== (body[key] ?? value)) return false;
      const referenceId = value => typeof value === 'string' ? value : value?.id || '';
      if (referenceId(project.reference_style) !== referenceId(body.reference_style)) return false;
      const saved = project.scenes.map((text,index) => ({transition:project.transition || 'fade',...(project.storyboard?.[index] || {}),narration:typeof text === 'string' ? text : text.narration}));
      if (!aligned(body.script,body.storyboard)) return false;
      const shape = list => scenes(list,body.target_seconds).map(scene => ({...scene,narration:words(scene.narration),visual_kind:scene.visual_kind || 'auto',headline:scene.headline || ''}));
      return stable(shape(saved)) === stable(shape(body.storyboard));
    } catch (_) { return false; }
  }
  function productionReview(input) {
    const settings = input.settings || {}, board = Array.isArray(input.scenes) ? input.scenes : [], checks = [];
    const add = (key,label,level,detail,anchor) => checks.push({key,label,level,detail,anchor});
    add('script','Script & scenes',input.current ? 'pass' : 'action',input.current ? board.length + ' scenes preserve the prepared script. Edit a scene to keep its settings attached.' : 'Prepare the current script before using its timing estimate or quote.','#script-heading');
    const fit = input.current ? input.fit : null;
    add('timing','Narration fit',fit?.status === 'likely_overflow' || fit?.status === 'substantial_holds' ? 'review' : 'info',fit?.status === 'likely_overflow' ? 'The estimate exceeds the selected length. Shorten the script or revise the target; actual speech decides fit.' : fit?.status === 'substantial_holds' ? 'The estimate includes substantial silent holds. Review scene minima or choose Natural narration.' : fit ? 'Estimated only. Rendering measures the complete voice before allocating frames.' : 'A fresh estimate appears after preparation. The maximum full-video duration is four minutes.','#timeline-heading');
    const automatic = board.filter(scene => !scene.media_asset_id && (!scene.visual_kind || scene.visual_kind === 'auto' || scene.visual_review?.needs_review)).length;
    const imported = board.filter(scene => scene.media_asset_id).length;
    add('visual','Visual direction',automatic ? 'review' : 'info',board.length ? automatic ? automatic + ' scenes have automatic or abstract choices. Check each picture idea against its narration.' : imported ? imported + ' scenes use your imported media. Review the footage against the spoken story; its source audio stays muted.' : 'Authored subjects are set. Review the final pictures against the spoken story.' : 'Choose an illustration subject and a short headline after preparation.','#timeline-heading');
    const muted = settings.voice_volume === 0;
    const noOtherSound = !(settings.music || settings.sfx) || settings.music_volume === 0;
    add('voice','Audio mix',muted ? 'review' : 'info',muted ? noOtherSound ? 'All output sound is muted. Raise Narration volume or enable audible music/effects if this is unintended.' : 'Narration is muted; only enabled music/effects can be heard. Raise Narration volume to hear the script.' : (settings.voice_provider === 'offline' ? 'Offline narration' : 'Optional neural narration') + ' is enabled. '+ (noOtherSound ? 'Music/effects are silent. ' : 'Music/effects use their selected mix volume. ') + 'Listen to the final MP4 before publishing.','#voice-heading');
    const estimated = settings.voice_provider === 'offline' && settings.alignment === 'native';
    add('captions','Caption timing',estimated && settings.caption_mode !== 'off' ? 'review' : 'info',settings.caption_mode === 'off' ? 'Burned captions are off. A complete SRT remains available after rendering.' : estimated ? 'Offline phrase timing is estimated. A karaoke request renders as plain captions; exact word alignment is not claimed.' : settings.alignment === 'whisper' ? 'Whisper provides transcription timestamps. Inspect the effective timing in the completed report; it is not forced alignment.' : 'Inspect provider timestamp provenance and the effective caption mode in the completed report.','#voice-heading');
    const paletteCount = board.filter(scene => scene.style_recipe_id !== undefined && scene.style_recipe_mode === 'palette').length;
    const referenceCount = board.filter(scene => scene.style_recipe_id !== undefined && scene.style_recipe_mode !== 'palette').length;
    add('styles','Style recipes','info',paletteCount || referenceCount ? paletteCount + ' scene palettes selected · ' + referenceCount + ' reference-only choices. Recipe materials, geometry, light and motion remain directions.' : 'No recipe selected. Built-in or saved reference colors apply to the illustrations.','#visual-heading');
    const reviews = checks.filter(check => check.level === 'review').length;
    return {status:input.ready ? 'ready' : 'action',title:input.ready ? 'Ready to queue · '+reviews+' review '+(reviews === 1 ? 'note' : 'notes') : 'Finish preparation & quote',lead:String(input.message || ''),checks,review_count:reviews,note:'These checks describe settings and estimates. They do not certify visual accuracy, pronunciation or publish readiness.'};
  }
  function stable(value) {
    if (Array.isArray(value)) return '[' + value.map(stable).join(',') + ']';
    if (value && typeof value === 'object') return '{' + Object.keys(value).sort().map(key => JSON.stringify(key) + ':' + stable(value[key])).join(',') + '}';
    return JSON.stringify(value);
  }
  function requestState() {
    let sequence = 0, saved = null;
    return {
      invalidate() { sequence++; saved = null; },
      begin(payload) { saved = null; return {sequence:++sequence,fingerprint:stable(payload)}; },
      accept(ticket, current, value) {
        if (!ticket || ticket.sequence !== sequence || ticket.fingerprint !== stable(current)) return false;
        saved = {fingerprint:ticket.fingerprint,value}; return true;
      },
      read(current) { return saved?.fingerprint === stable(current) ? saved.value : null; }
    };
  }
  const api = {DEFAULTS,TRANSITIONS,VISUALS,VISUAL_KINDS,VISUAL_LABELS,PACING_MODES,characters,words,capabilities,pacingMode,pacingLabel,targetLabel,pacingHelp,target,script,styleRecipeFields,mediaFields,scenes,aligned,preparationBody,projectBody,durationLabel,legacyDuration,copyPacing,fitReport,fitDisplay,measuredDisplay,measuredText,visualReview,visualReviewText,styleReference,visualSyncDisplay,renderChapters,renderMatches,productionReview,stable,requestState};
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  if (typeof window !== 'undefined') window.StudioVideo = api;
})();
