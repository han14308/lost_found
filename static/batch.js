const $ = id => document.getElementById(id);
const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const statuses = {queued:'분석 대기',running:'처리 중',waiting_approval:'승인 대기',published:'게시됨',discarded:'폐기',failed:'실패'};
let batchId = new URLSearchParams(location.search).get('batch') || '', items = [], colors = [], active = null;
let selected = new Set(), dirty = false, detailSignature = '', refreshing = false, busy = false;
async function api(path, options = {}) {
  const response = await fetch(path, options);
  const body = await response.json();
  if (!response.ok) throw new Error(typeof body.detail === 'string' ? body.detail : JSON.stringify(body.detail || body));
  return body;
}
const json = (method, body) => ({method, headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)});
function say(text, error = false) { $('message').textContent = text; $('message').className = error ? 'error' : ''; }
function safeLeave() { return !dirty || window.confirm('아직 저장하지 않은 수정 내용이 있습니다. 저장하지 않고 이동할까요?'); }
async function loadBatches() {
  const batches = await api('/api/batches');
  $('batch').innerHTML = batches.length ? batches.map(b => `<option value="${esc(b.batch_id)}">${esc(b.name)} · ${b.count}장</option>`).join('') : '<option value="">ZIP을 입력해 주세요</option>';
  if (!batchId && batches.length) batchId = batches[0].batch_id;
  if (batchId) $('batch').value = batchId;
}
function filtered() { const f = $('filter').value; return items.filter(j => f === 'all' || (f === 'edited' ? j.review_edit && j.status === 'waiting_approval' : j.status === f)); }
function renderList() {
  $('total').textContent = `· ${items.length}장`;
  const counts = [items.length, items.filter(j => ['queued','running'].includes(j.status)).length,items.filter(j => j.status === 'waiting_approval').length,items.filter(j => ['published','discarded'].includes(j.status)).length,items.filter(j => j.status === 'failed').length];
  $('stats').innerHTML = ['전체 사진','분석·처리 중','승인 대기','처리 완료','실패'].map((name,i) => `<div class="stat ${i === 2 ? 'focus' : ''}"><span>${name}</span><strong>${counts[i]}</strong></div>`).join('');
  const visible = filtered();
  $('items').innerHTML = visible.length ? visible.map(j => `<div class="item ${active === j.thread_id ? 'active' : ''}"><input type="checkbox" data-select="${esc(j.thread_id)}" aria-label="사진 ${esc(j.sample_id)} 선택" ${selected.has(j.thread_id) ? 'checked' : ''} ${j.status !== 'waiting_approval' ? 'disabled' : ''}><button data-open="${esc(j.thread_id)}">${j.photo_path ? `<img class="thumb" loading="lazy" src="/api/drafts/${encodeURIComponent(j.thread_id)}/photo" alt="사진 ${esc(j.sample_id)}">` : `<span class="thumb placeholder">${esc(j.sample_id)}</span>`}<span class="item-text"><span class="item-title">${esc(j.sample_id)}. ${esc(j.review_edit?.item_name || j.draft?.notice?.item_name || j.title)}</span><span class="badge ${esc(j.status)}">${esc(statuses[j.status] || j.status)}</span>${j.review_edit && j.status === 'waiting_approval' ? '<span class="saved">수정 저장</span>' : ''}</span></button></div>`).join('') : '<p class="empty">해당 상태의 항목이 없습니다.</p>';
  updateSelection();
}
function updateSelection() {
  const candidates = filtered().filter(j => j.status === 'waiting_approval');
  $('all').checked = candidates.length > 0 && candidates.every(j => selected.has(j.thread_id));
  $('all').indeterminate = candidates.some(j => selected.has(j.thread_id)) && !$('all').checked;
  $('selected').textContent = `${selected.size}건 선택`;
  const edits = items.filter(j => selected.has(j.thread_id) && j.review_edit).length;
  $('bulk-hint').textContent = edits ? `저장한 수정 ${edits}건이 승인 시 반영됩니다.` : '승인하면 실제 공고로 게시됩니다.';
  ['approve','discard','revise'].forEach(id => $(id).disabled = busy || !selected.size);
}
function featureRow(key = '', value = '', level = '공개') {
  return `<div class="feature-row"><input type="text" data-key aria-label="특징 항목" value="${esc(key)}"><input type="text" data-value aria-label="특징 값" value="${esc(value)}"><select data-level aria-label="공개 범위"><option ${level === '공개' ? 'selected' : ''}>공개</option><option ${level === '본인확인용' ? 'selected' : ''}>본인확인용</option></select><button type="button" data-remove aria-label="특징 삭제">×</button></div>`;
}
function renderDetail(force = false) {
  const j = items.find(j => j.thread_id === active); if (!j) return;
  const signature = JSON.stringify([j.thread_id,j.status,j.draft,j.review_edit,j.error]);
  if (!force && (dirty || signature === detailSignature)) return;
  dirty = false; detailSignature = signature;
  const d = j.draft, n = d?.notice || {}, source = j.source || {}, edit = j.review_edit;
  const problems = [...(j.problems || []),...(j.to_check || [])];
  $('detail').innerHTML = `<div class="detail-head"><div><p>사진 ${esc(j.sample_id)} · ${esc(j.date)} · ${esc(j.place)}</p><h2>${esc(edit?.item_name || n.item_name || j.title)}</h2></div><span class="badge ${esc(j.status)}">${esc(statuses[j.status])}</span></div>
  <div class="comparison"><div>${j.photo_path ? `<img class="photo" src="/api/drafts/${encodeURIComponent(j.thread_id)}/photo" alt="분석에 사용한 사진"><small>분석에 사용한 사진</small>` : '<div class="photo empty">사진 분석 전이거나<br>사진을 사용할 수 없습니다.</div>'}</div><div class="reference"><h3>원본 기록 · 참고용</h3><dl><dt>물품명</dt><dd>${esc(source.item_name)}</dd><dt>분류</dt><dd>${esc(source.category)} / ${esc(source.sub_category)}</dd><dt>색상</dt><dd>${esc(source.color)}</dd><dt>원본 번호</dt><dd>${esc(source.atc_id)}</dd></dl><p class="muted">원본 이름·분류·색상은 AI 입력에 넣지 않았습니다. 검증된 정답은 아니므로 사진과 함께 확인하세요.</p></div></div>
  ${j.error ? `<div class="warnings">처리 실패: ${esc(j.error)}</div>` : ''}
  ${j.photo_desc ? `<h3>사진 판독 결과</h3><p class="notice">${esc(j.photo_desc)}</p>` : ''}
  ${problems.length ? `<div class="warnings"><strong>확인이 필요한 항목 ${problems.length}개</strong><ul>${problems.map(p => `<li>${esc(p)}</li>`).join('')}</ul></div>` : ''}
  ${d ? `<h3>공고 초안</h3><p class="notice">${esc(n.content)}</p><p class="muted">AI 분류: ${esc(n.category)} / ${esc(n.sub_category)}${j.notice_id ? ` · 공고 번호: ${esc(j.notice_id)}` : ''}</p>
  <form id="editor"><fieldset ${j.status !== 'waiting_approval' ? 'disabled' : ''} style="border:0;padding:0;margin:0"><div class="fields"><label>물품명<input id="edit-name" type="text" required value="${esc(edit?.item_name || n.item_name)}"></label><label>색상<select id="edit-color"><option value="">미지정</option>${colors.map(c => `<option ${c === (edit?.color ?? n.color) ? 'selected' : ''}>${esc(c)}</option>`).join('')}</select></label></div><h3>특징 및 공개 범위</h3><div class="feature-head"><span>항목</span><span>값</span><span>공개 범위</span><span></span></div><div id="features">${Object.entries(edit?.public ?? d.public ?? {}).map(([k,v]) => featureRow(k,v)).join('')}${Object.entries(edit?.verify ?? d.verify ?? {}).map(([k,v]) => featureRow(k,v,'본인확인용')).join('')}</div><button type="button" id="add-feature">특징 추가</button><p class="muted">비공개 처리 항목: ${esc((d.private || []).join(', ') || '없음')}<br>수정 내용은 저장 후 선택 승인 시 반영됩니다. 공고 미리보기는 승인 처리 후 갱신됩니다.</p><p id="save-status">${edit ? '수정 내용이 서버에 저장되어 있습니다. 아직 게시되지 않았습니다.' : ''}</p><div class="actions"><button type="button" id="reset-edit">저장한 수정 취소</button><button class="primary">수정 내용 저장 · 승인 보류</button></div></fieldset></form>
  <details><summary>본인확인 질문·확인 방법</summary><p class="muted">직접 수정 시 기존 질문은 유지됩니다. 질문까지 다시 생성하려면 재작업 요청을 사용하세요.</p>${(d.handover?.questions || []).map(q => `<p><strong>${esc(q.question)}</strong><br>${esc(q.answer)}</p>`).join('')}<ul>${(d.handover?.methods || []).map(m => `<li>${esc(m)}</li>`).join('')}</ul></details>` : '<p class="muted">분석이 끝나면 이곳에 공고 초안과 직접 수정 화면이 표시됩니다.</p>'}`;
  if ($('editor')) {
    $('editor').oninput = () => { dirty = true; $('save-status').textContent = '저장하지 않은 수정 내용이 있습니다.'; };
    $('features').onclick = e => { if (e.target.matches('[data-remove]')) { e.target.closest('.feature-row').remove(); dirty = true; $('save-status').textContent = '저장하지 않은 수정 내용이 있습니다.'; } };
    $('add-feature').onclick = () => { $('features').insertAdjacentHTML('beforeend',featureRow()); dirty = true; };
    $('editor').onsubmit = saveEdit;
    $('reset-edit').onclick = async () => { try { await api(`/api/batches/${batchId}/items/${active}/edit`,{method:'DELETE'});dirty=false;detailSignature='';await refresh();say('저장한 수정을 취소했습니다.'); } catch(e) {say(e.message,true);} };
  }
}
async function saveEdit(event) {
  event.preventDefault();
  const decision = {action:'수정후승인',item_name:$('edit-name').value.trim(),color:$('edit-color').value || null,public:{},verify:{}};
  const keys = new Set();
  for (const row of document.querySelectorAll('.feature-row')) {
    const key = row.querySelector('[data-key]').value.trim(), value = row.querySelector('[data-value]').value.trim();
    if (!key || !value || keys.has(key)) { say('특징 항목·값은 비워 둘 수 없고 항목 이름은 중복될 수 없습니다.',true); return; }
    keys.add(key); decision[row.querySelector('[data-level]').value === '공개' ? 'public' : 'verify'][key] = value;
  }
  const id = active;
  try { await api(`/api/batches/${batchId}/items/${id}/edit`,json('PUT',decision));dirty=false;detailSignature='';await refresh();say('수정 내용을 저장했습니다. 선택 승인 전까지 게시되지 않습니다.'); } catch(e) {say(e.message,true);}
}
async function refresh() {
  if (!batchId || refreshing) return;
  refreshing = true;
  try {
    const requested = batchId, data = await api(`/api/batches/${batchId}`); if (requested !== batchId) return;
    items = data.items;
    selected = new Set([...selected].filter(id => items.some(j => j.thread_id === id && j.status === 'waiting_approval')));
    if (!items.some(j => j.thread_id === active)) { active = items[0]?.thread_id; dirty = false; }
    renderList();renderDetail();$('connection').textContent = '자동 갱신 · ' + new Date().toLocaleTimeString('ko-KR');
  } catch(e) {$('connection').textContent='연결 실패 · 자동 재시도 중';say(e.message,true);} finally {refreshing=false;}
}
async function bulk(action) {
  if (dirty) {say('현재 항목의 수정 내용을 먼저 저장해 주세요.',true);return;}
  const ids = [...selected]; if (!ids.length) return;
  $('confirm-title').textContent = `${ids.length}건 ${action === '승인' ? '승인하고 게시' : action}하시겠어요?`;
  $('confirm-description').textContent = action === '승인' ? '저장된 수정 사항을 반영하고 공고를 게시합니다. 수정하지 않은 항목은 AI 초안 그대로 게시합니다.' : action === '폐기' ? '선택한 항목은 게시하지 않고 폐기로 처리합니다.' : '선택한 항목을 같은 코멘트로 다시 분석합니다. 저장해 둔 직접 수정은 초기화됩니다.';
  $('comment-label').hidden = action !== '수정요청'; $('comment').required = action === '수정요청'; $('comment').value = '';
  $('confirm').showModal();
  const answer = await new Promise(resolve => $('confirm').addEventListener('close',()=>resolve($('confirm').returnValue),{once:true}));
  if (answer !== 'ok') return;
  busy=true;updateSelection();
  try {
    const result = await api(`/api/batches/${batchId}/decisions`,json('POST',{thread_ids:ids,action,comment:$('comment').value}));
    const failures = result.results.filter(r => !r.ok), successes = result.results.filter(r => r.ok);
    successes.forEach(r => selected.delete(r.thread_id));
    say(`${successes.length}건 처리 요청 완료. 최종 결과는 목록 상태에서 확인하세요.${failures.length ? '\n' + failures.map(r => `사진 ${items.find(j=>j.thread_id===r.thread_id)?.sample_id || r.thread_id}: ${r.error}`).join('\n') : ''}`,!!failures.length);
    await refresh();
  } catch(e) {say(e.message,true);} finally {busy=false;updateSelection();}
}
$('upload').onsubmit = async e => {
  e.preventDefault();if (!safeLeave()) return;
  $('import').disabled=true;say('ZIP을 확인하고 사진을 분석 대기열에 넣고 있습니다.');
  try {const form=new FormData();form.append('archive',$('archive').files[0]);const result=await api('/api/batches',{method:'POST',body:form});batchId=result.batch_id;active=null;dirty=false;selected.clear();history.replaceState(null,'',`?batch=${batchId}`);await loadBatches();await refresh();say(`${result.count}장 중 ${result.submitted}장 새로 접수, ${result.existing}장 기존 접수 확인. 분석 후 승인 대기 상태로 멈춥니다.`);}catch(e){say(e.message,true);}finally{$('import').disabled=false;}
};
$('batch').onchange = async () => {if(!safeLeave()){$('batch').value=batchId;return;}batchId=$('batch').value;active=null;dirty=false;selected.clear();history.replaceState(null,'',`?batch=${batchId}`);await refresh();};
$('items').onclick = e => {const b=e.target.closest('[data-open]');if(b && safeLeave()){active=b.dataset.open;dirty=false;renderList();renderDetail(true);}};
$('items').onchange = e => {if(e.target.matches('[data-select]')){e.target.checked?selected.add(e.target.dataset.select):selected.delete(e.target.dataset.select);updateSelection();}};
$('all').onchange = () => {filtered().filter(j=>j.status==='waiting_approval').forEach(j=>$('all').checked?selected.add(j.thread_id):selected.delete(j.thread_id));renderList();};
$('filter').onchange=renderList;$('refresh').onclick=refresh;
$('approve').onclick=()=>bulk('승인');$('discard').onclick=()=>bulk('폐기');$('revise').onclick=()=>bulk('수정요청');
window.addEventListener('beforeunload',e=>{if(dirty){e.preventDefault();e.returnValue='';}});
(async()=>{try{colors=(await api('/api/categories')).colors;await loadBatches();await refresh();updateSelection();}catch(e){say(e.message,true);}setInterval(refresh,3000);})();
