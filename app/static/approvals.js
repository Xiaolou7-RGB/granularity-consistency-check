'use strict';
let subjectApproval, subjectItems = [], subjectSelected = new Set(), subjectBusy = false, subjectPreview;
function subjectApprovalError(error) {
  if (!$('subjectApprovalDialog').open) { onError(error); return; }
  $('subjectApprovalError').hidden = false;
  $('subjectApprovalError').textContent = error.message;
}
function subjectAction(id, handler, event = 'click') {
  $(id).addEventListener(event, e => Promise.resolve(handler(e)).catch(subjectApprovalError));
}
function paintSubjectSelection() {
  const selected = subjectSelected.size;
  $('subjectApprovalSelected').textContent = '已选 '+selected+' / '+subjectItems.length+' 项';
  $('subjectApprove').textContent = '审批通过（'+selected+'）';
  $('subjectReject').textContent = '不通过（'+selected+'）';
  $('subjectApprove').disabled = $('subjectReject').disabled = subjectBusy || !selected;
  for (const [id,status] of [['subjectSelectAll',''],['subjectSelectDiff','不一致'],['subjectSelectMissing','依据不足']]) {
    const checkbox = $(id), members = subjectItems.filter(item => !status || item.status === status);
    checkbox.checked = !!members.length && members.every(item => subjectSelected.has(item.id));
    checkbox.indeterminate = !checkbox.checked && members.some(item => subjectSelected.has(item.id));
    checkbox.disabled = subjectBusy || !members.length;
  }
  for (const input of $('subjectApprovalItems').querySelectorAll('input[type=checkbox]')) {
    input.checked = subjectSelected.has(Number(input.dataset.resultId));
  }
}
function setSubjectBusy(busy) {
  subjectBusy = busy;
  for (const element of $('subjectApprovalDialog').querySelectorAll('button,input')) element.disabled = busy;
  paintSubjectSelection();
}
function showSubjectChoose() {
  subjectPreview = null;
  const dialog = $('subjectApprovalDialog');
  dialog.classList.remove('is-confirming'); delete dialog.dataset.decision;
  dialog.removeAttribute('aria-describedby');
  $('subjectApprovalTitle').textContent = '异常项审批';
  $('subjectConfirmIcon').hidden = $('subjectBackToChoose').hidden = true;
  $('subjectApprovalSelected').hidden = false;
  $('closeSubjectApproval').setAttribute('aria-label','关闭异常项审批');
  $('subjectApprovalChoose').hidden = false;
  $('subjectApprovalPreview').hidden = $('subjectConfirm').hidden = true;
  $('subjectApprove').hidden = $('subjectReject').hidden = false;
  $('subjectApprovalError').hidden = true;
}
function renderSubjectItems() {
  $('subjectDiffCount').textContent = '（'+subjectItems.filter(item => item.status === '不一致').length+'）';
  $('subjectMissingCount').textContent = '（'+subjectItems.filter(item => item.status === '依据不足').length+'）';
  const fields = new Map();
  for (const item of subjectItems) fields.set(item.rule_id,(fields.get(item.rule_id) || 0)+1);
  $('subjectApprovalItems').replaceChildren(...subjectItems.map((item,index) => {
    const article = node('article'), heading = node('div'), choose = node('input'), label = node('span');
    article.className = 'subject-approval-item'; heading.className = 'subject-item-heading';
    choose.type = 'checkbox'; choose.id = 'subject-item-'+item.id; choose.dataset.resultId = String(item.id);
    label.id = 'subject-item-title-'+item.id; label.className = 'subject-item-title';
    label.textContent = item.field+(fields.get(item.rule_id) > 1 ? ' · '+checkLabel({...item,level:item.evidence?.level},item.field,2,index) : '');
    choose.setAttribute('aria-labelledby',label.id);
    choose.onchange = () => { choose.checked ? subjectSelected.add(item.id) : subjectSelected.delete(item.id); paintSubjectSelection(); };
    const expand = node('button'), arrow = node('span','▸');
    expand.type = 'button'; expand.className = 'subject-item-toggle'; arrow.className = 'subject-item-arrow'; arrow.setAttribute('aria-hidden','true');
    expand.setAttribute('aria-label','展开 '+label.textContent+' 的核算详情'); expand.setAttribute('aria-expanded','false');
    const content = node('div'); content.id = 'subject-item-detail-'+item.id; content.hidden = true; content.className = 'subject-item-detail';
    expand.setAttribute('aria-controls',content.id);
    const badge = node('span',item.status); badge.className = 'subject-status '+colors[item.status];
    expand.append(arrow,label,badge); heading.append(choose,expand);
    const context = subjectApproval;
    let loaded = false, loading;
    async function loadContent() {
      if (loaded) return;
      if (loading) return loading;
      content.textContent = '正在读取核算详情…'; content.setAttribute('aria-busy','true');
      loading = (async () => {
        try {
          const data = await api('/tasks/'+context.tid+'/results/'+item.id+'?include_algorithm=true');
          if (context !== subjectApproval || !content.isConnected) return;
          const basic = basicExplanation(data), formula = formulaExplanation(data);
          basic.open = formula.open = true;
          content.replaceChildren(detailValues(data.result),basic,formula);
          if (data.approval !== '待审批') {
            const changed = node('p','该项审批状态已变化，请刷新项目后重新选择。'); changed.className = 'subject-item-error'; content.append(changed);
          }
          loaded = true;
        } catch (error) {
          if (context !== subjectApproval || !content.isConnected) return;
          const message = node('p',error.message), retry = node('button','重新加载');
          message.className = 'subject-item-error'; retry.type = 'button'; retry.disabled = subjectBusy;
          retry.onclick = () => loadContent(); content.replaceChildren(message,retry);
        } finally {
          content.setAttribute('aria-busy','false'); loading = null;
        }
      })();
      return loading;
    }
    expand.onclick = async () => {
      content.hidden = !content.hidden;
      const open = !content.hidden;
      article.dataset.expanded = String(open); arrow.textContent = open ? '▾' : '▸';
      expand.setAttribute('aria-expanded',String(open));
      expand.setAttribute('aria-label',(open ? '收起 ' : '展开 ')+label.textContent+' 的核算详情');
      if (open) await loadContent();
    };
    article.append(heading,content); return article;
  }));
  if (!subjectItems.length) $('subjectApprovalItems').append(node('p','该主体没有待审批异常项。'));
  paintSubjectSelection();
}
async function loadSubjectItems() {
  subjectItems = []; subjectSelected = new Set(); showSubjectChoose();
  $('subjectApprovalItems').textContent = '正在读取该主体的待审批项目…'; setSubjectBusy(true);
  try {
    const {tid,subject} = subjectApproval;
    const params = new URLSearchParams({sheet:subject.sheet,row:subject.row});
    const data = await api('/tasks/'+tid+'/subject-approvals?'+params);
    subjectItems = data.items; renderSubjectItems();
  } finally { setSubjectBusy(false); }
}
async function openSubjectApproval(subject) {
  subjectApproval = {tid:task.id,subject};
  $('subjectApprovalName').replaceChildren(node('strong',subject.name),node('small',subject.code));
  $('subjectApprovalDialog').showModal();
  await loadSubjectItems();
}
for (const [id,status] of [['subjectSelectAll',''],['subjectSelectDiff','不一致'],['subjectSelectMissing','依据不足']]) {
  subjectAction(id,e => {
    for (const item of subjectItems.filter(item => !status || item.status === status)) {
      e.target.checked ? subjectSelected.add(item.id) : subjectSelected.delete(item.id);
    }
    paintSubjectSelection();
  },'change');
}
function returnToSubjectSelection() {
  showSubjectChoose(); $('subjectApprove').focus();
}
subjectAction('closeSubjectApproval',() => subjectPreview ? returnToSubjectSelection() : $('subjectApprovalDialog').close());
subjectAction('subjectReload',loadSubjectItems);
$('subjectApprovalDialog').addEventListener('cancel',event => {
  if (subjectBusy) event.preventDefault();
  else if (subjectPreview) { event.preventDefault(); returnToSubjectSelection(); }
});
async function previewSubjectApproval(decision) {
  if (subjectBusy || !subjectSelected.size) return;
  $('subjectApprovalError').hidden = true; setSubjectBusy(true);
  try {
    const preview = await api('/tasks/'+subjectApproval.tid+'/approval-batches/preview',{
      method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({result_ids:[...subjectSelected]})});
    subjectPreview = {...preview,decision,request_id:crypto.randomUUID()};
    $('subjectApprovalTitle').textContent = '确认'+decision+preview.subchecks+'项？';
    $('subjectConfirmIcon').textContent = decision === '通过' ? '✓' : '×';
    $('subjectConfirmIcon').hidden = false;
    $('subjectPreviewHint').textContent = decision === '通过' ? '沿用原报表值，保留核对结果。' : '所选项目将标记为不通过。';
    const ids = new Set(preview.result_ids), selected = subjectItems.filter(item => ids.has(item.id));
    $('subjectPreviewTypes').replaceChildren();
    for (const status of ['不一致','依据不足']) {
      const count = selected.filter(item => item.status === status).length;
      if (!count) continue;
      const badge = node('span',status+' '+count+' 项');
      badge.className = 'subject-confirm-badge '+colors[status]; $('subjectPreviewTypes').append(badge);
    }
    $('subjectApprovalChoose').hidden = $('subjectApprove').hidden = $('subjectReject').hidden = true;
    $('subjectApprovalPreview').hidden = $('subjectConfirm').hidden = false;
    $('subjectBackToChoose').hidden = false; $('subjectApprovalSelected').hidden = true;
    $('subjectConfirm').textContent = '确认'+decision;
    const dialog = $('subjectApprovalDialog');
    dialog.classList.add('is-confirming'); dialog.dataset.decision = decision;
    dialog.setAttribute('aria-describedby','subjectPreviewHint');
    $('closeSubjectApproval').setAttribute('aria-label','取消审批确认');
  } finally { setSubjectBusy(false); }
  $('subjectBackToChoose').focus();
}
subjectAction('subjectApprove',() => previewSubjectApproval('通过'));
subjectAction('subjectReject',() => previewSubjectApproval('不通过'));
subjectAction('subjectBackToChoose',returnToSubjectSelection);
subjectAction('subjectConfirm',async () => {
  if (subjectBusy || !subjectPreview) return;
  const preview = subjectPreview, tid = subjectApproval.tid;
  $('subjectApprovalError').hidden = true; setSubjectBusy(true);
  try {
    await api('/tasks/'+tid+'/reviews/batch',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({
      request_id:preview.request_id,result_ids:preview.result_ids,snapshot:preview.snapshot,decision:preview.decision})});
    $('subjectApprovalDialog').close();
    if (task?.id === tid) {
      $('approvalFeedback').hidden = false;
      $('approvalFeedback').textContent = '已审批'+preview.decision+' '+preview.cells+' 格报表、'+preview.subchecks+' 项子检查。';
      const data = await api('/tasks/'+tid+'/overview');
      if (task?.id === tid) { overview = data; paintMetrics(); await grid(currentPage,{resetScroll:false}); }
    }
  } finally { setSubjectBusy(false); }
});
