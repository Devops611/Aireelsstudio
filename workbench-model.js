/* Pure workbench presentation contracts. Time is measured, estimated or unset. */
(() => {
  'use strict';
  const V = typeof module !== 'undefined' && module.exports ? require('./video-duration.js') : window.StudioVideo;
  const clone = value => JSON.parse(JSON.stringify(value));
  const id = value => typeof value === 'string' && /^[a-f0-9]{32}$/.test(value);
  function clock(value,decimals=false) {
    if (typeof value !== 'number' || !Number.isFinite(value) || value < 0) return '—';
    const tenths = Math.floor(value * 10 + 1e-6), seconds = Math.floor(tenths / 10);
    return Math.floor(seconds / 60)+':'+String(seconds % 60).padStart(2,'0')+(decimals ? '.'+(tenths % 10) : '');
  }
  function media(value) {
    if (!value || !id(value.id) || !['image','video'].includes(value.kind) || typeof value.name !== 'string' || value.name.length > 240) return null;
    if (!Number.isInteger(value.width) || !Number.isInteger(value.height) || value.width < 1 || value.height < 1 || !Number.isFinite(value.duration) || value.duration < 0 || value.duration > 240) return null;
    return {...value,url:'/media/'+value.id+'/content'};
  }
  function timeline(snapshot) {
    const scenes = Array.isArray(snapshot.scenes) ? snapshot.scenes.slice(0,40) : [], settings = snapshot.document?.settings || {};
    const project = snapshot.projects?.find(value => value.id === snapshot.active);
    const measured = snapshot.matches && V.renderChapters(project);
    const fitted = snapshot.prepared && snapshot.fit?.scenes;
    let basis = 'untimed', lengths = scenes.map(() => 1);
    if (measured?.length === scenes.length && scenes.length) { basis = 'measured'; lengths = measured.map(row => row.seconds); }
    else if (Array.isArray(fitted) && fitted.length === scenes.length && scenes.length && fitted.every(row => Number.isFinite(row.estimated_output_seconds) && row.estimated_output_seconds > 0) && fitted.reduce((sum,row) => sum+row.estimated_output_seconds,0) <= 240.001) { basis = 'estimated'; lengths = fitted.map(row => row.estimated_output_seconds); }
    const sum = lengths.reduce((a,b) => a+b,0);
    let cursor = 0;
    const clips = scenes.map((scene,index) => {
      const length = lengths[index], offset = cursor;
      cursor += length;
      return {index,scene,offset:sum ? offset/sum : 0,width:sum ? length/sum : 0,start:basis === 'untimed' ? null : offset,seconds:basis === 'untimed' ? null : length};
    });
    const label = !scenes.length ? 'Prepare a script to build your timeline' : basis === 'measured' ? 'Measured timing · matches this render' : basis === 'estimated' ? 'Estimated timing · render measures your narration' : 'Untimed storyboard · prepare to estimate';
    return {basis,clips,total:basis === 'untimed' ? null : sum,label,
      voiceMuted:settings.voice_volume === 0,
      music:settings.music === true, musicMuted:settings.music_volume === 0,
      sfx:settings.sfx === true, captions:settings.caption_mode !== 'off',
      seekable:basis === 'measured'};
  }
  function history(limit=60) {
    let stack = [], cursor = -1;
    return {
      record(document) {
        if (cursor >= 0 && V.stable(stack[cursor]) === V.stable(document)) return false;
        stack = stack.slice(0,cursor+1); stack.push(clone(document));
        if (stack.length > limit) stack.shift();
        cursor = stack.length-1; return true;
      },
      undo() { if (cursor <= 0) return null; return clone(stack[--cursor]); },
      redo() { if (cursor < 0 || cursor >= stack.length-1) return null; return clone(stack[++cursor]); },
      reset(document) { stack = [clone(document)]; cursor = 0; },
      get canUndo() { return cursor > 0; }, get canRedo() { return cursor >= 0 && cursor < stack.length-1; }
    };
  }
  function task(project) {
    if (!project || !id(project.id) || !['queued','rendering','running','ready','failed','cancelled'].includes(project.status)) return null;
    const running = ['rendering','running'].includes(project.status), progress = running && Number.isFinite(project.progress) && project.progress >= 0 && project.progress <= 100 ? project.progress : null;
    return {id:project.id,title:String(project.title || 'Untitled project'),status:project.status,
      label:project.status === 'ready' ? 'Ready to review' : project.status === 'queued' ? 'Waiting for a render worker' : project.status === 'cancelled' ? 'Cancelled' : project.status === 'failed' ? 'Needs attention' : progress === null ? 'Rendering' : 'Rendering · '+progress+'%',progress,
      cancel:['queued','rendering','running'].includes(project.status),retry:project.status === 'failed'};
  }
  const api = {clock,media,timeline,history,task,id};
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  if (typeof window !== 'undefined') window.StudioWorkbench = api;
})();
