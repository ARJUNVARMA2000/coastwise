const $ = id => document.getElementById(id);
const escapeHtml = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const label = value => value.replaceAll('_', ' ').replace(/^./, c => c.toUpperCase());
let settings, uploadId, runId, currentResult, activeTab = 'observations', busy = false, modelCatalog = [], expandedModels = false;
let selectedWorkflow = 'scoring';
let selectedExtractionMode = 'method_a_one_shot';
const workflowDrafts = {};
const fourTableMode = mode => ['method_a_one_shot', 'four_table_v1', 'four_table_v2'].includes(mode);
const METHOD_A_MODEL = 'deepseek/deepseek-v4.1-flash-1017';
let uploadStartedAt = null, processingStartedAt = null;
let privateUpload = false;
const methodDescriptions = {
  a: 'One extraction and provisional grading request per native-text chunk.'
};
async function api(url, options = {}) {
  const response = await fetch(url, {...options, headers: {...options.headers, 'X-Coastwise-Request':'1'}});
  if (!response.ok) {
    let detail; try { detail = (await response.json()).detail; } catch { detail = `Request failed (${response.status})`; }
    throw Object.assign(new Error(typeof detail === 'string' ? detail : JSON.stringify(detail)), {status: response.status});
  }
  return response.json();
}
function error(message) { $('formError').textContent = message; $('formError').hidden = !message; }
function missingRun(id) {
  sessionStorage.removeItem('coastwise-method-a-' + id);
  sessionStorage.removeItem('coastwise-method-a-pending');
  location.replace('/?new=1&missing=1');
}
function temporaryMode() { return $('storageMode').value === 'temporary'; }

function setBusy(value) {
  busy = value;
  $('deletePrivate').textContent = value ? 'Cancel and delete' : 'Delete now';
  for (const id of ['workflow', 'newRun', 'newAssessment', 'removeFile']) $(id).disabled = value;
  for (const id of ['preview', 'extract']) $(id).disabled = value || !uploadId;
  $('fileInput').disabled = value || !settings || (temporaryMode() && !settings.incognito_available);
  $('storageMode').disabled = value || Boolean(uploadId) || Boolean(settings?.private_only);
  $('model').disabled = value || !temporaryMode();
}

function configureStorage() {
  const temporary = temporaryMode();
  const fixed = settings.temporary_run_settings;
  $('storageHint').textContent = temporary
    ? (settings.incognito_available ? 'Only this browser can open a temporary run. Results expire one hour after processing finishes.'
      : 'Temporary storage is unavailable on this host. Choose Save to team library to upload.')
    : 'Anyone signed in to the team library can open this PDF and its saved results.';
  $('workflowHint').textContent = temporary
    ? 'Method B reads tables and scanned pages. Both models use high reasoning, up to $5 per report.'
    : 'Method B reads tables and scanned pages. Saved runs use high reasoning, up to $5 per report.';
  $('browserKey').hidden = temporary ? !settings.own_key_required : settings.hosted;
  $('keyHint').textContent = temporary
    ? (settings.own_key_required ? 'Enter your OpenRouter key for this temporary run.' :
      settings.temporary_key_configured ? 'Temporary extractions use the pilot budget.' : 'A pilot key is required for extraction. Source preview is free.')
    : (settings.has_server_key ? 'Saved extractions use the workspace key.' : 'An OpenRouter key is required for extraction.');
  for (const id of ['provider', 'chunkChars']) $(id).disabled = temporary;
  // The server fixes these for every upload.
  for (const id of ['maxUsd', 'maxTokens', 'maxRequests']) $(id).disabled = true;
  $('provider').value = temporary ? ($('model').value === METHOD_A_MODEL ? '' : 'anthropic') : settings.default_provider;
  $('maxUsd').value = fixed.max_usd;
  $('maxTokens').value = fixed.max_output_tokens;
  $('chunkChars').value = temporary ? fixed.chunk_chars : settings.scoring_defaults.chunk_chars;
  if (!temporary) $('model').value = METHOD_A_MODEL;
  setBusy(busy);
}
function clearResults() { currentResult = null; $('results').hidden = true; $('reportNavigation').hidden=true; $('assessmentSummary').hidden=true; $('usageSummary').hidden=true; $('failurePanel').hidden = true; $('emptyState').hidden = false; $('progressPanel').hidden = true; }
async function upload(file) {
  if (!file || $('fileInput').disabled || busy) return;
  if (!file.name.toLowerCase().endsWith('.pdf')) return error('Choose a PDF file.');
  clearBulkSelection(); uploadStartedAt = Date.now(); processingStartedAt = null;
  error(''); setBusy(true); $('fileMeta').textContent = 'Uploading…';
  try {
    const form = new FormData(); form.append('file', file);
    form.append('incognito_upload', String(temporaryMode()));
    const data = await api('/api/uploads', {method:'POST',body:form});
    privateUpload = Boolean(data.incognito); $('privateNotice').hidden = !privateUpload;
    uploadId = data.id; runId=null; history.replaceState(null,'',location.pathname); clearResults();
    $('filename').textContent = data.filename; $('fileMeta').textContent = `${data.pages} PDF pages · ${(data.size/1024/1024).toFixed(1)} MB`;
    $('fileCard').hidden = false; $('dropzone').hidden = true;
    $('workspaceTitle').textContent = 'Upload report';
  } catch (e) { error(e.message); } finally { setBusy(false); }
}
function config() {
  return {workflow:'scoring', extraction_mode:'method_a_one_shot', reader:'layout',
    full_schema:false, model:$('model').value,
    provider:$('provider').value.trim(),system_prompt:$('systemPrompt').value,pages:$('pages').value,
    chunk_chars:Number($('chunkChars').value),max_usd:Number($('maxUsd').value),
    max_output_tokens:Number($('maxTokens').value),max_requests:Number($('maxRequests').value),max_runtime_seconds:600};
}
async function start(preview) {
  if(bulkUploads.length>1)return startBatch(preview);
  if (!uploadId || busy) return;
  error('');
  const sponsored = privateUpload && settings.temporary_key_configured;
  if (!preview && privateUpload && !sponsored && !settings.own_key_required)
    return error('The temporary-run pilot key is missing. Ask the workspace owner to configure it.');
  if (!preview && !sponsored && !settings.has_server_key && !$('apiKey').value.trim()) {
    if (settings.own_key_required) {
      document.querySelector('.settings-details').open = true; $('apiKey').focus();
      return error('Enter your own OpenRouter API key under “Connection and run settings”, then click “Extract and grade defects”. “Preview source” does not extract anything.');
    }
    if (settings.hosted) return error('The workspace API key has not been configured yet. Ask the workspace owner to add the OpenRouter key in the hosting settings.');
    document.querySelector('.settings-details').open = true; $('apiKey').focus();
    return error('Add your OpenRouter API key in Connection and run settings, or preview the source for free.');
  }
  if (!preview && !$('model').value.trim()) return error('Select or enter an OpenRouter model ID.');
  const form = new FormData(); form.append('config',JSON.stringify(config())); form.append('preview',preview);
  if (!sponsored) form.append('api_key',$('apiKey').value);
  processingStartedAt = Date.now();
  sessionStorage.setItem('coastwise-method-a-pending', JSON.stringify({uploadStartedAt, processingStartedAt, preview}));
  setBusy(true); clearResults(); $('emptyState').hidden = true; $('progressPanel').hidden = false;
  $('progressText').textContent = preview ? 'Preparing source preview…' : 'Extracting findings and provisional grades…';
  $('progressCount').textContent = '';
  try {
    // The server replaces a temporary upload ID with a new run ID.
    $('deletePrivate').disabled = true;
    const source = uploadId;
    const job = await api(`/api/runs/${source}`,{method:'POST',body:form});
    $('deletePrivate').disabled = false;
    if (source !== uploadId) return;
    runId = job.id;
    if (job.incognito && !preview) uploadId = runId;
    const timing=JSON.parse(sessionStorage.getItem('coastwise-method-a-pending')||'{}');
    sessionStorage.setItem('coastwise-method-a-'+runId,JSON.stringify({...timing,runId}));
    sessionStorage.removeItem('coastwise-method-a-pending');
    history.replaceState(null,'',`?run=${encodeURIComponent(runId)}`);
    await poll();
  } catch (e) {
    $('deletePrivate').disabled = false;
    if (e.status === 404 && uploadId) return missingRun(uploadId);
    error(e.message); $('progressPanel').hidden = true; $('emptyState').hidden = false; setBusy(false); }
}
async function poll(expectedId=runId) {
  if (!expectedId || expectedId !== runId) return;
  try {
    const job = await api(`/api/runs/${expectedId}`);
    if(expectedId!==runId)return;
    $('progressText').textContent = job.stage;
    $('progressCount').textContent = job.total ? `${job.done ?? 0}/${job.total}` : '';
    if (['queued','running'].includes(job.status)) return setTimeout(()=>poll(expectedId),1800);
    $('progressPanel').hidden = true; setBusy(false);
    if (['failed','skipped','unavailable'].includes(job.status)) {
      $('workspaceTitle').textContent = job.filename || 'Report';
      $('failureTitle').textContent = job.failure_reason ? job.stage : 'Run failed';
      $('failureMessage').textContent = job.failure_reason || job.stage;
      $('failureModel').textContent = job.model_returned?.length ? 'Model returned · ' + job.model_returned.join(', ') : '';
      $('failurePanel').hidden = false;
      return;
    }
    const loaded = await api(`/api/runs/${expectedId}/result`);
    if(expectedId!==runId)return;
    currentResult=loaded;
    if(loaded.extraction_mode==='method_a_one_shot'&&!loaded.preview_only){
      if(loaded.four_table){ location.assign('/extraction?'+new URLSearchParams({inspection:'report:'+expectedId,run:expectedId,...(job.incognito?{private:expectedId}:{})})); return; }
    }
    if(loaded.extraction_mode==='method_a_one_shot'){
      currentReportRow=null;renderResult(job);
    }else{
      if(settings.bulk_available&&!allLibraryRows.some(r=>r.id===expectedId))await ensureReportIndex(true);
      currentReportRow=allLibraryRows.find(r=>r.id===expectedId)||null;
      if(libraryVisible)await refreshLibrary();else renderResult(job);
    }
  } catch(e) {
    if (expectedId !== runId) return;
    if (e.status === 404) return missingRun(expectedId);
    error(e.message); setBusy(false); $('progressPanel').hidden = true;
  }
}
function renderResult(job) {
  setWorkspaceView('assessment');
  document.querySelector('.results-body').hidden=false;
  if(currentResult.workflow==='scoring') return renderScoringResult(job);
  renderReportNavigation();
  $('results').hidden = false;
  $('workspaceTitle').textContent = job.filename;
  const r = currentResult;
  $('resultBanner').hidden=false;
  const notes = r.issues.length + r.failures.length;
  const preview = r.preview_only;
  $('resultBanner').className = `result-banner${notes ? ' warning' : ''}`;
  $('resultBanner').textContent = preview ? 'Source preview only. No model was called and no extracted records were generated.' :
    notes ? `Extraction finished with ${notes} item${notes === 1 ? '' : 's'} to review. Check source evidence before using the records.` :
    'Extraction finished. Source checks passed; review the records for completeness and meaning.';
  const costs = r.requests.filter(x => x.usage?.cost != null).map(x => Number(x.usage.cost));
  const cost = r.requests.length && costs.length === r.requests.length ? `$${costs.reduce((a,b)=>a+b,0).toFixed(4)}` : preview ? '$0.00' : 'Cost unavailable';
  const methodName = r.method==='B' ? 'Method B · Layout-aware' : 'Method A · Native text';
  $('metrics').innerHTML = `<span>${escapeHtml(methodName)}</span><span>${r.inventory.length} pages</span><span>${r.runtime_seconds}s</span><span>${cost}</span>`;
  $('assessmentSummary').hidden=true; $('usageSummary').hidden=true;
  $('contractBadge').textContent='Provisional extraction schema';
  $('downloadTable').textContent='CSV ↓';
  setResultTabs([['observations','Observations',r.tables.observations.length],['structures','Structures',r.tables.structures.length],['reports','Reports',r.tables.reports.length],['evidence','Source evidence'],['diagnostics','Review notes',notes]]);
  const path = `/api/runs/${runId}/download/`;
  $('downloadZip').href = path+'outputs.zip'; $('downloadJson').href = path+'result.json';
  $('downloadJson').textContent='Full evidence & run settings · JSON ↗';
  $('runId').textContent = `RUN ${runId.slice(0,8)} · ${r.schema_version}`;
  $('search').value = ''; $('evidencePanel').classList.remove('open');
  activeTab = preview ? 'evidence' : 'observations'; renderTab();
}
function factValue(fact) { return fact?.status === 'reported' ? fact.value : ''; }
function renderTab() {
  if (!currentResult) return;
  if(currentResult.workflow==='scoring') return renderScoringTab();
  syncResultTabs();
  document.querySelector('.table-actions').hidden=false;
  const query = $('search').value.toLowerCase();
  const content = $('tableContent');
  $('downloadTable').hidden = ['evidence','diagnostics'].includes(activeTab);
  $('downloadTable').href = `/api/runs/${runId}/download/${activeTab}.csv`;
  if (activeTab === 'diagnostics') {
    const r = currentResult;
    const notes = [...r.failures.map(x=>({title:`Chunk ${x.chunk+1} failed`,message:x.message})),
      ...r.issues.map(x=>({title:label(x.code),message:`${x.path ? x.path+': ' : ''}${x.message}`})),
      ...r.warnings.map(message=>({title:'Review guidance',message})),
      ...r.inventory.filter(x=>x.needs_ocr).map(x=>({title:`PDF page ${x.page}`,message:'Limited native text or a substantial scanned image. Check OCR coverage.'}))];
    content.innerHTML = notes.filter(x=>JSON.stringify(x).toLowerCase().includes(query)).map(x=>`<div class="note-card"><strong>${escapeHtml(x.title)}</strong>${escapeHtml(x.message)}</div>`).join('') || '<div class="empty-table">No matching review notes.</div>';
    return;
  }
  if (activeTab === 'evidence') {
    const items = Object.values(currentResult.evidence).filter(x=>JSON.stringify(x).toLowerCase().includes(query));
    content.innerHTML = `<div class="record-list">${items.map((x,i)=>`<article class="record-card" tabindex="0" data-evidence="${escapeHtml(x.ref)}"><div class="record-number">PDF PAGE ${x.page} · ${escapeHtml(label(x.kind))}</div><h3>${escapeHtml(x.text.slice(0,100) || 'No text found on this page')}</h3><p>${escapeHtml(x.text.slice(100,260))}</p><div class="record-tags"><span>${escapeHtml(x.ref)}</span></div></article>`).join('')}</div>`;
    content.querySelectorAll('[data-evidence]').forEach(el=>bindSelect(el,()=>showEvidence(el.dataset.evidence)));
    return;
  }
  const rows = currentResult.tables[activeTab];
  const visible = rows.map((row,index)=>({row,index})).filter(x=>JSON.stringify(x.row).toLowerCase().includes(query));
  if (!visible.length) {
    content.innerHTML = `<div class="empty-table">${currentResult.preview_only ? 'This is a source preview. Run an extraction to create records.' : 'No matching records. Check the source evidence and review notes for missing coverage.'}</div>`; return;
  }
  content.innerHTML = `<div class="record-list">${visible.map(({row,index})=>{
    const f = row.fields;
    const title = factValue(f.finding) || factValue(f.structure_name) || factValue(f.report_title) || `${label(activeTab)} record`;
    const description = factValue(f.component) || factValue(f.inspection_type) || factValue(f.location) || '';
    const pages = [...new Set(Object.values(f).flatMap(fact=>fact.evidence.map(s=>currentResult.evidence[s.ref]?.page)).filter(Boolean))];
    const tags = [factValue(f.rating_raw)||factValue(f.overall_rating_raw), factValue(f.material), pages.length ? `PDF ${pages.join(', ')}`:'Evidence missing'].filter(Boolean);
    return `<article class="record-card" tabindex="0" data-index="${index}"><div class="record-number">${escapeHtml(row.record_id)}</div><h3>${escapeHtml(title)}</h3><p>${escapeHtml(description)}</p><div class="record-tags">${tags.map(x=>`<span>${escapeHtml(x)}</span>`).join('')}</div></article>`;
  }).join('')}</div>`;
  content.querySelectorAll('[data-index]').forEach(el=>bindSelect(el,()=>showRecord(rows[Number(el.dataset.index)])));
}
function bindSelect(element, callback) { element.addEventListener('click',callback); element.addEventListener('keydown',e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();callback();}}); }
function showEvidence(ref, quote) {
  const source = currentResult.evidence[ref]; if (!source) return;
  $('evidencePanel').classList.add('open');
  $('evidenceContent').innerHTML = `<div class="record-number">PDF PAGE ${source.page} · ${escapeHtml(label(source.kind))}</div><h4>${escapeHtml(ref)}</h4><blockquote>${escapeHtml(quote || source.text.slice(0,3500) || 'This page has no native text.')}</blockquote><img src="/api/runs/${runId}/page/${source.page}" alt="Source PDF page ${source.page}"><p class="hint">${source.bbox ? 'Source bounds: '+source.bbox.map(x=>Number(x).toFixed(1)).join(', ')+' PDF points.' : ''}</p>`;
  revealSourceEvidence();
}
function showRecord(row) {
  $('evidencePanel').classList.add('open');
  $('evidenceContent').innerHTML = `<h4>${escapeHtml(row.record_id)}</h4>` + Object.entries(row.fields).map(([name,fact])=>
    `<div class="evidence-fact"><b>${escapeHtml(label(name))}</b>${escapeHtml(fact.status === 'reported' ? fact.value : fact.status)}${fact.evidence.map((s,index)=>`<br><button data-field="${escapeHtml(name)}" data-source="${index}">${escapeHtml(s.ref)} ↗</button>`).join('')}</div>`).join('');
  $('evidenceContent').querySelectorAll('[data-source]').forEach(el=>el.onclick=()=>{const citation=row.fields[el.dataset.field].evidence[Number(el.dataset.source)];showEvidence(citation.ref,citation.quote);});
  revealSourceEvidence();
}
async function refreshModels() {
  $('model').value=METHOD_A_MODEL;
}
$('fileInput').onchange = e=>upload(e.target.files?.[0]);
['dragenter','dragover'].forEach(event=>$('dropzone').addEventListener(event,e=>{e.preventDefault();$('dropzone').classList.add('dragging');}));
['dragleave','drop'].forEach(event=>$('dropzone').addEventListener(event,e=>{e.preventDefault();$('dropzone').classList.remove('dragging');if(event==='drop'){if(e.dataTransfer.files.length!==1)return error('Choose one PDF report.');upload(e.dataTransfer.files[0]);}}));
async function discardPrivate(){
  if(!privateUpload)return;
  for(const id of new Set([uploadId,runId].filter(Boolean))){
    const response=await fetch(`/api/runs/${id}`,{method:'DELETE',headers:{'X-Coastwise-Request':'1'}});
    if(!response.ok&&response.status!==404)throw new Error('Could not delete the temporary report. Try again.');
    sessionStorage.removeItem('coastwise-method-a-'+id);
  }
}
async function clear(){if(busy)return;try{await discardPrivate();}catch(e){error(e.message);return;}savedOpenSequence++;clearBulkSelection();hideLibrary();uploadId=null;runId=null;privateUpload=false;$('privateNotice').hidden=true;currentReportRow=null;history.replaceState(null,'','?new=1');$('fileInput').value='';$('fileCard').hidden=true;$('dropzone').hidden=false;clearResults();setWorkspaceView('new');$('storageMode').value='temporary';$('model').value=METHOD_A_MODEL;configureStorage();setBusy(false);updateBulkButton();error('');$('workspaceTitle').textContent='Upload report';}
$('deletePrivate').onclick=async()=>{
  if (!privateUpload) return;
  $('deletePrivate').disabled = true;
  try {
    await discardPrivate();
    privateUpload = false;
    busy = false;
    await clear();
  } catch (e) { error(e.message); }
  finally { $('deletePrivate').disabled = false; }
};
$('newRun').onclick=clear; $('removeFile').onclick=clear;
$('newAssessment').onclick=e=>{e.preventDefault();clear();};
$('preview').onclick=()=>start(true); $('extract').onclick=()=>start(false);
$('refreshModels').onclick=refreshModels;
$('moreModels').onclick=()=>{expandedModels=!expandedModels;refreshModels();};
$('resetPrompt').onclick=()=>{$('systemPrompt').value=selectedWorkflow==='scoring'?(selectedExtractionMode==='defect_v1'?settings.defect_prompt:settings.scoring_prompt):settings.default_prompt;$('promptBadge').textContent='Default';};
$('systemPrompt').oninput=()=>{$('promptBadge').textContent=$('systemPrompt').value===(selectedWorkflow==='scoring'?(selectedExtractionMode==='defect_v1'?settings.defect_prompt:settings.scoring_prompt):settings.default_prompt)?'Default':'Edited';};
$('fullSchema').onchange=()=>{delete workflowDrafts['scoring:report_v1'];updateWorkflow(false);};
$('extractionMode').onchange=()=>{updateWorkflow();updateBulkButton();};
$('workflow').onchange=()=>{updateWorkflow();updateBulkButton();};
document.querySelectorAll('input[name=method]').forEach(el=>el.onchange=()=>{$('methodDescription').textContent=methodDescriptions[el.value];});
document.querySelectorAll('[data-tab]').forEach(el=>el.onclick=()=>{activeTab=el.dataset.tab;renderTab();});
$('search').oninput=renderTab; $('closeEvidence').onclick=closeSourceEvidence;
$('storageMode').onchange = configureStorage;
$('model').onchange = configureStorage;

(async () => {
  try {
    settings = await api('/api/settings');
    $('provider').value = settings.default_provider;
    $('rubricText').textContent = settings.scoring_rubric;
    updateWorkflow(false);
    $('openLibrary').onclick = () => location.assign('/extraction');
    configureStorage();
    if (settings.hosted) {
      $('workspaceLocation').textContent = 'Hosted workspace';
      $('dropzone').querySelector('span:last-of-type').textContent = `Drop a PDF here · up to ${settings.max_upload_mb} MB`;
    }
    await refreshModels();
    const params = new URLSearchParams(location.search);
    if (params.get('run')) await openSavedRun(params.get('run'), params.get('tab'));
    else {
      setBusy(false);
      setWorkspaceView('new');
      if (params.get('missing')) {
        history.replaceState(null, '', '?new=1');
        error('This run is no longer available. Check My Runs or upload the report again.');
      }
    }
  } catch (e) {
    setWorkspaceView('new');
    error(e.message);
  }
})();

let savedOpenSequence=0;
async function openSavedRun(saved,tab=null){
  const sequence=++savedOpenSequence;
  const incoming=new URLSearchParams(location.search);
  pendingDefectState=incoming.get('run')===saved?{run:saved,params:incoming}:null;
  hideLibrary();clearBulkSelection();clearResults();error('');
  runId=saved;currentReportRow=null;
  setWorkspaceView('assessment');
  $('emptyState').hidden=true;$('progressPanel').hidden=false;$('progressText').textContent='Opening saved report…';
  $('workspaceTitle').textContent='Opening saved report…';
  try{
  const job=await api(`/api/runs/${encodeURIComponent(saved)}`);
  if(sequence!==savedOpenSequence)return;
  if(job.id&&job.id!==saved)return openSavedRun(job.id,tab);
  if(job.extraction_mode!=='method_a_one_shot')await ensureReportIndex();
  if(libraryBatch&&!libraryRows.length){const data=await api('/api/library?batch_id='+encodeURIComponent(libraryBatch));libraryRows=data.rows;}
  if(sequence!==savedOpenSequence)return;
  currentReportRow=allLibraryRows.find(r=>r.id===saved)||libraryRows.find(r=>r.id===saved)||null;
  privateUpload=Boolean(job.incognito);$('privateNotice').hidden=!privateUpload;
  $('storageMode').value=privateUpload?'temporary':'saved';
  $('model').value=job.model||METHOD_A_MODEL;
  runId=saved;uploadId=saved;history.replaceState(null,'',reportUrl(saved));
  $('filename').textContent=job.filename;$('fileMeta').textContent=`${job.pages} PDF pages · saved run`;
  $('fileCard').hidden=false;$('dropzone').hidden=true;$('workflow').value=job.workflow||'extraction';updateWorkflow();configureStorage();
  clearResults();$('emptyState').hidden=true;$('progressPanel').hidden=!['running','queued'].includes(job.status);
  setBusy(['running','queued'].includes(job.status));await poll();
  if(sequence!==savedOpenSequence)return;
  if(tab&&currentResult&&[...$('resultTabs').querySelectorAll('[data-tab]')].some(el=>el.dataset.tab===tab)){activeTab=tab;renderTab();}
  window.scrollTo(0,0);
  }catch(e){if(sequence!==savedOpenSequence)return;if(e.status===404)return missingRun(saved);clearResults();$('emptyState').hidden=true;$('failurePanel').hidden=false;$('failureMessage').textContent=e.message;setBusy(false);}
}
