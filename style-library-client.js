/* Read-only recipe catalog contracts and accessible catalog controls. */
(() => {
  'use strict';
  const COUNT = 630;
  const SCOPE = 'Material, lighting, movement and construction are creative references. Only palette colors can be applied to the current local illustration; recipe geometry is not generated.';
  const text = (value,name,max=4000) => {
    if (typeof value !== 'string' || value.length > max || /[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]/u.test(value)) throw new Error('The Style Library returned invalid ' + name + '.');
    return value;
  };
  function recipeId(value) {
    if (!Number.isInteger(value) || value < 1 || value > COUNT) throw new Error('Choose a recipe number from 1 to 630.');
    return value;
  }
  function inputId(value) {
    if (typeof value !== 'string' || !/^\d{1,3}$/.test(value.trim())) throw new Error('Choose a recipe number from 1 to 630.');
    return recipeId(Number(value.trim()));
  }
  function sourceUrl(value) {
    // Never make arbitrary URLs from catalog text clickable.
    if (typeof value !== 'string' || value.length > 700) return '';
    try {
      const url = new URL(value);
      if (url.protocol !== 'https:' || url.username || url.password || url.port || url.search) return '';
      if (url.hostname === 'github.com' && /^\/petergpt\/cpp-3d-styles\/blob\/[a-f0-9]{40}\/skills\/code-to-video-cpp\/library\/recipes\/[1-9]\d{0,2}\.json$/.test(url.pathname) && !url.hash) return url.href;
      if (url.hostname === 'cpp-3d-styles.petergostev.chatgpt.site' && url.pathname === '/' && (!url.hash || /^#(?:style-)?[a-z0-9-]{1,24}$/.test(url.hash))) return url.href;
    } catch (_) { /* Untrusted links remain plain text. */ }
    return '';
  }
  function summary(value) {
    if (!value || typeof value !== 'object' || Array.isArray(value)) throw new Error('The Style Library returned an unreadable recipe.');
    const result = {id:recipeId(value.id)};
    for (const field of ['title','family','mood','signature']) result[field] = text(value[field],field,field === 'signature' ? 4000 : 300);
    if (!result.title || !Array.isArray(value.palette) || !value.palette.length || value.palette.length > 12 || value.palette.some(color => typeof color !== 'string' || !/^#[a-f0-9]{6}$/i.test(color))) throw new Error('The Style Library returned an invalid palette.');
    result.palette = value.palette.map(color => color.toUpperCase());
    result.source_url = sourceUrl(value.source_url);
    return result;
  }
  function detail(value) {
    const result = summary(value);
    for (const field of ['original_subject','construction','surface','lighting','movement']) result[field] = text(value[field],field,8000);
    result.source_revision = text(value.source_revision,'source revision',128);
    if (!result.source_revision) throw new Error('The Style Library returned no source revision.');
    return result;
  }
  function review(value,scene) {
    if (!value) return null;
    try {
      const result = detail(value);
      if (result.id !== scene.style_recipe_id || value.mode !== (scene.style_recipe_mode || 'reference') || value.review_required !== true || value.geometry_applied !== false || value.narration !== scene.narration) return null;
      return {...result,mode:value.mode,review_required:true,geometry_applied:false,narration:value.narration};
    } catch (_) { return null; }
  }
  function listing(value,expected) {
    if (!value || value.catalog_total !== COUNT || !Number.isInteger(value.total) || value.total < 0 || value.total > COUNT || value.page !== expected.page || value.limit !== expected.limit || !Array.isArray(value.items) || value.items.length > expected.limit || typeof value.has_more !== 'boolean' || value.has_more !== (value.page * value.limit < value.total) || !Array.isArray(value.families) || value.families.length > COUNT) throw new Error('The Style Library returned an inconsistent result page. Search again.');
    const items = value.items.map(summary);
    if (new Set(items.map(item => item.id)).size !== items.length) throw new Error('The Style Library returned duplicate recipes. Search again.');
    const families = [...new Set(value.families.map(item => text(item,'family',300)))];
    const source_revision = text(value.source_revision,'source revision',128);
    if (!source_revision) throw new Error('The Style Library returned no source revision.');
    return {items,total:value.total,catalog_total:COUNT,page:value.page,limit:value.limit,has_more:value.has_more,families,source_revision};
  }
  function node(document,tag,value,cls) {
    const element = document.createElement(tag);
    if (value !== undefined) element.textContent = value;
    if (cls) element.className = cls;
    return element;
  }
  function palette(document,colors) {
    const list = node(document,'ul',undefined,'recipe-palette'); list.setAttribute('aria-label','Reference palette colors');
    for (const color of colors) {
      if (typeof color !== 'string' || !/^#[a-f0-9]{6}$/i.test(color)) continue;
      const item = node(document,'li'), swatch = node(document,'span',undefined,'recipe-swatch');
      swatch.style.backgroundColor = color; swatch.setAttribute('aria-hidden','true'); item.append(swatch,node(document,'code',color)); list.append(item);
    }
    return list;
  }
  function recipeDetail(document,recipe,{narration,heading='h3'}={}) {
    const article = node(document,'article',undefined,'recipe-detail-content');
    article.append(node(document,'p','RECIPE ' + recipe.id + ' / 630 · ' + recipe.family + (recipe.mood ? ' · ' + recipe.mood : ''),'recipe-kicker'),node(document,heading,recipe.title),node(document,'p',recipe.signature,'recipe-signature'),palette(document,recipe.palette));
    if (narration !== undefined) {
      const current = node(document,'section',undefined,'recipe-current-narration');
      current.append(node(document,'h4','Your current scene narration'),node(document,'p',narration)); article.append(current);
    }
    const directions = node(document,'dl',undefined,'recipe-directions');
    for (const [key,label] of [['original_subject','Original subject in the source film'],['construction','Construction reference'],['surface','Material / surface reference'],['lighting','Lighting reference'],['movement','Movement reference']]) directions.append(node(document,'dt',label),node(document,'dd',recipe[key] || 'No direction recorded.'));
    article.append(directions,node(document,'p',SCOPE,'recipe-scope'));
    const source = node(document,'p',undefined,'recipe-source');
    if (recipe.source_url) { const link = node(document,'a','Read the original recipe'); link.href = recipe.source_url; source.append(link); }
    source.append(node(document,'span','Source revision: ' + recipe.source_revision)); article.append(source);
    return article;
  }
  function catalog({document,host,prefix,api,isActive=()=>true,onSelect=null,canSelect=()=>true,narration=()=>undefined}) {
    let listSequence = 0, detailSequence = 0, disposed = false, page = 1, result = null, selectedDetail = null, selectedNarration, listBusy = false, detailBusy = false;
    const active = () => !disposed && isActive();
    const make = (tag,value,cls) => node(document,tag,value,cls);
    const controls = make('div',undefined,'recipe-filters'); controls.setAttribute('role','search'); controls.setAttribute('aria-label','Search style recipes');
    function field(labelText,suffix,tag='input') {
      const box = make('div'), label = make('label',labelText), control = make(tag); control.id = prefix + '-' + suffix; label.htmlFor = control.id; box.append(label,control); controls.append(box); return control;
    }
    const search = field('Search recipes','search'); search.type = 'search'; search.maxLength = 120; search.placeholder = 'Brass, paper, gentle light…';
    const family = field('Family','family','select'), all = make('option','All families'); all.value = ''; family.append(all);
    const find = make('button','Search','recipe-search-button'); find.id = prefix + '-find'; find.type = 'button'; controls.append(find);
    const byId = make('div',undefined,'recipe-id-lookup'), idLabel = make('label','Recipe number'), id = make('input'), openId = make('button','View recipe');
    id.id = prefix + '-id'; idLabel.htmlFor = id.id; id.type = 'number'; id.min = 1; id.max = COUNT; id.step = 1; id.inputMode = 'numeric'; id.placeholder = '1–630'; openId.type = 'button'; openId.id = prefix + '-open'; byId.append(idLabel,id,openId);
    const status = make('p',undefined,'recipe-status'); status.id = prefix + '-status'; status.setAttribute('role','status'); status.setAttribute('aria-live','polite');
    const list = make('div',undefined,'recipe-grid'); list.id = prefix + '-results';
    const pager = make('div',undefined,'recipe-pagination'), previous = make('button','Previous page'), count = make('span'), next = make('button','Next page');
    previous.type = next.type = 'button'; previous.id = prefix + '-previous'; next.id = prefix + '-next'; count.id = prefix + '-page'; pager.append(previous,count,next);
    const detailHost = make('section',undefined,'recipe-detail'); detailHost.id = prefix + '-detail'; detailHost.hidden = true; detailHost.setAttribute('aria-label','Recipe details'); detailHost.setAttribute('tabindex','-1');
    host.replaceChildren(controls,byId,status,list,pager,detailHost);
    function update() {
      const disabled = !active();
      if (!disabled && selectedDetail && selectedNarration !== narration()) renderDetail();
      search.disabled = family.disabled = find.disabled = id.disabled = openId.disabled = disabled;
      previous.disabled = disabled || listBusy || !result || page <= 1;
      next.disabled = disabled || listBusy || !result?.has_more;
      for (const button of list.querySelectorAll('button')) button.disabled = disabled;
      for (const button of detailHost.querySelectorAll('button')) button.disabled = disabled || !canSelect() || detailBusy;
      host.setAttribute('aria-busy',String(listBusy || detailBusy));
    }
    function notice(message,error=false) { status.textContent = message; status.className = 'recipe-status' + (error ? ' error' : ''); status.setAttribute('role',error ? 'alert' : 'status'); }
    function clearDetail() { detailSequence++; selectedDetail = null; detailBusy = false; detailHost.replaceChildren(); detailHost.hidden = true; }
    function renderDetail() {
      const recipe = selectedDetail; selectedNarration = narration();
      detailHost.replaceChildren(recipeDetail(document,recipe,{narration:selectedNarration}));
      if (onSelect) {
        const use = make('button','Use recipe ' + recipe.id + ' as a reference','primary'); use.type = 'button'; use.id = prefix + '-use';
        use.onclick = () => { if (active() && canSelect() && selectedDetail === recipe) onSelect(recipe); };
        detailHost.append(use,make('p','Reference only is the default. Apply palette colors separately after choosing this recipe.','recipe-help'));
      } else detailHost.append(make('p','In Video Creator, prepare your scenes, open Style recipe for a scene, and choose recipe ' + recipe.id + '.','recipe-help'));
    }
    async function viewRecipe(value) {
      if (!active()) return;
      let chosen;
      try { chosen = recipeId(value); } catch (error) { notice(error.message,true); return; }
      const ticket = ++detailSequence; detailBusy = true; selectedDetail = null; detailHost.hidden = false; detailHost.replaceChildren(make('p','Loading recipe ' + chosen + '…')); update();
      try {
        const recipe = detail(await api('/api/style-library/' + chosen));
        if (!active() || ticket !== detailSequence) return;
        if (recipe.id !== chosen) throw new Error('The server returned a different recipe. Open the recipe again.');
        selectedDetail = recipe; id.value = chosen; renderDetail(); detailHost.focus();
      } catch (error) {
        if (active() && ticket === detailSequence) { detailHost.replaceChildren(make('p',error.message,'error')); notice(error.message,true); }
      } finally { if (ticket === detailSequence) { detailBusy = false; update(); } }
    }
    async function searchPage(requestedPage=1) {
      if (!active()) return;
      const query = search.value.trim(), familyValue = family.value;
      if (query.length > 120 || query.includes('\0')) { notice('Use a search of at most 120 characters without null characters.',true); return; }
      const request = {q:query,family:familyValue,page:requestedPage,limit:12}, ticket = ++listSequence;
      clearDetail(); listBusy = true; result = null; list.replaceChildren(); notice('Loading style recipes…'); count.textContent = ''; update();
      try {
        const params = '?q=' + encodeURIComponent(query) + '&family=' + encodeURIComponent(familyValue) + '&page=' + requestedPage + '&limit=12';
        const value = listing(await api('/api/style-library' + params),request);
        if (!active() || ticket !== listSequence || search.value.trim() !== query || family.value !== familyValue) return;
        result = value; page = value.page;
        family.replaceChildren(); const empty = make('option','All families'); empty.value = ''; family.append(empty);
        for (const name of value.families) { const option = make('option',name); option.value = name; family.append(option); }
        family.value = familyValue;
        for (const recipe of value.items) {
          const card = make('article',undefined,'recipe-card'); card.append(make('p','#' + recipe.id + ' · ' + recipe.family + (recipe.mood ? ' · ' + recipe.mood : ''),'recipe-kicker'),make('h3',recipe.title),palette(document,recipe.palette),make('p',recipe.signature,'recipe-signature'));
          const button = make('button','View recipe ' + recipe.id); button.type = 'button'; button.dataset.recipeId = String(recipe.id); button.onclick = () => viewRecipe(recipe.id); card.append(button); list.append(card);
        }
        if (!value.items.length) list.append(make('p','No recipes match these filters. Try another word or choose All families.','recipe-empty'));
        notice(value.total + ' matching ' + (value.total === 1 ? 'recipe' : 'recipes') + ' · 630 in the library. Swatches are palette references.');
        count.textContent = 'Page ' + page + ' of ' + Math.max(1,Math.ceil(value.total / value.limit));
      } catch (error) { if (active() && ticket === listSequence) notice(error.message,true); }
      finally { if (ticket === listSequence) { listBusy = false; update(); } }
    }
    function changed() { listSequence++; result = null; listBusy = false; list.replaceChildren(); clearDetail(); count.textContent = ''; notice('Filters changed. Select Search to load matching recipes.'); update(); }
    search.oninput = changed; family.onchange = changed;
    search.onkeydown = event => { if (event.key === 'Enter') { event.preventDefault(); return searchPage(1); } };
    find.onclick = () => searchPage(1); previous.onclick = () => { if (result && page > 1) return searchPage(page - 1); }; next.onclick = () => { if (result?.has_more) return searchPage(page + 1); };
    openId.onclick = () => { try { return viewRecipe(inputId(id.value)); } catch (error) { notice(error.message,true); } };
    id.oninput = () => { clearDetail(); update(); };
    id.onkeydown = event => { if (event.key === 'Enter') { event.preventDefault(); return openId.onclick(); } };
    update();
    return {search:searchPage,view:viewRecipe,update,dispose() { disposed = true; listSequence++; detailSequence++; listBusy = detailBusy = false; update(); }};
  }
  const api = {COUNT,SCOPE,recipeId,inputId,sourceUrl,summary,detail,review,listing,palette,recipeDetail,catalog};
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  if (typeof window !== 'undefined') window.StudioStyleLibrary = api;
})();
