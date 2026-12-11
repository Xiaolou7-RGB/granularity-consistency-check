'use strict';
let subjectApproval, subjectItems = [], subjectGroups = [], subjectDetails = new Map(), subjectSelected = new Set(), subjectBusy = false, subjectPreview;
function selectedIds() {
  return subjectGroups.filter(g => subjectSelected.has(g.id)).flatMap(g => g.result_ids);
}
function subjectApprovalError(error) {
  if (!$('subjectApprovalDialog').open) { onError(error); return; }
  $('subjectApprovalError').hidden = false;
  $('subjectApprovalError').textContent = error.message;
}
function subjectAction(id, handler, event = 'click') {
  $(id).addEventListener(event, e => Promise.resolve(handler(e)).catch(subjectApprovalError));
}
function paintSubjectSelection() {
  const units = subjectGroups;
  const selectedUnits = units.filter(unit => subjectSelected.has(unit.id)).length;
  const selectedChecks = selectedIds().length;
  $('subjectApprovalSelected').textContent = '已选 '+selectedUnits+' / '+units.length+' 组（'+selectedChecks+' 项）';
  $('subjectApprove').textContent = '审批通过（'+selectedUnits+'）';
  $('subjectReject').textContent = '不通过（'+selectedUnits+'）';
  $('subjectApprove').disabled = $('subjectReject').disabled = subjectBusy || !selectedUnits;
  const all = $('subjectSelectAll');
  all.checked = !!units.length && units.every(unit => subjectSelected.has(unit.id));
  all.indeterminate = !all.checked && units.some(unit => subjectSelected.has(unit.id));
  all.disabled = subjectBusy || !units.length;
  for (const input of $('subjectApprovalItems').querySelectorAll('input[data-group-id]')) {
    input.checked = subjectSelected.has(input.dataset.groupId);
  }
  for (const input of $('subjectApprovalItems').querySelectorAll('input[data-group-ref]')) {
    input.checked = subjectSelected.has(input.dataset.groupRef);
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
function detailLoader(content, resultId, context) {
  let loaded = false, loading;
  return async () => {
    if (loaded) return;
    if (loading) return loading;
    content.textContent = '正在读取核算详情…'; content.setAttribute('aria-busy','true');
    loading = (async () => {
      try {
        const data = await api('/tasks/'+context.tid+'/results/'+resultId+'?include_algorithm=true');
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
        retry.onclick = () => detailLoader(content, resultId, context)(); content.replaceChildren(message,retry);
      } finally {
        content.setAttribute('aria-busy','false'); loading = null;
      }
    })();
    return loading;
  };
}
function makeArticle({id, labelText, badgeStatus, checkboxAttrs, onToggle, loadContent, detailId}) {
  const article = node('article'), heading = node('div'), choose = node('input'), label = node('span');
  article.className = 'subject-approval-item'; heading.className = 'subject-item-heading';
  choose.type = 'checkbox'; choose.id = 'subject-item-'+detailId;
  for (const [key,value] of Object.entries(checkboxAttrs)) choose.dataset[key] = value;
  choose.setAttribute('aria-labelledby','subject-item-title-'+detailId);
  label.id = 'subject-item-title-'+detailId; label.className = 'subject-item-title';
  label.textContent = labelText;
  const expand = node('button'), arrow = node('span','▸');
  expand.type = 'button'; expand.className = 'subject-item-toggle'; arrow.className = 'subject-item-arrow'; arrow.setAttribute('aria-hidden','true');
  expand.setAttribute('aria-label','展开 '+labelText+' 的核算详情'); expand.setAttribute('aria-expanded','false');
  const content = node('div'); content.id = 'subject-item-detail-'+detailId; content.hidden = true; content.className = 'subject-item-detail';
  expand.setAttribute('aria-controls',content.id);
  const badge = node('span',badgeStatus); badge.className = 'subject-status '+colors[badgeStatus];
  expand.append(arrow,label,badge); heading.append(choose,expand);
  let loadContentFn = loadContent;
  expand.onclick = async () => {
    content.hidden = !content.hidden;
    const open = !content.hidden;
    article.dataset.expanded = String(open); arrow.textContent = open ? '▾' : '▸';
    expand.setAttribute('aria-expanded',String(open));
    expand.setAttribute('aria-label',(open ? '收起 ' : '展开 ')+labelText+' 的核算详情');
    if (open && loadContentFn) await loadContentFn();
  };
  article.append(heading,content);
  return {article,choose};
}
function renderGroupItems() {
  const units = subjectGroups;
  $('subjectGroupCount').textContent = '（'+units.length+' 组）';
  const context = subjectApproval;
  $('subjectApprovalItems').replaceChildren(...units.map(group => {
    const reasonText = group.reason ? ' · '+String(group.reason).replace(/[；;].*$/,'') : '';
    const labelText = group.field+' · '+group.subchecks+' 项 / '+group.subjects+' 个主体'+reasonText;
    const {article,choose} = makeArticle({
      id:group.id, labelText, badgeStatus:group.status,
      checkboxAttrs:{groupId:group.id}, detailId:'g-'+group.id,
      loadContent:null,
    });
    choose.onchange = () => { choose.checked ? subjectSelected.add(group.id) : subjectSelected.delete(group.id); paintSubjectSelection(); };
    const content = article.querySelector('.subject-item-detail');
    let loaded = false;
    const expand = article.querySelector('.subject-item-toggle');
    expand.onclick = async () => {
      content.hidden = !content.hidden;
      const open = !content.hidden;
      article.dataset.expanded = String(open);
      expand.querySelector('.subject-item-arrow').textContent = open ? '▾' : '▸';
      expand.setAttribute('aria-expanded',String(open));
      if (open && !loaded) {
        loaded = true;
        renderGroupDetails(content, group, context);
      }
    };
    return article;
  }));
  if (!units.length) $('subjectApprovalItems').append(node('p','本类型没有待审批异常项。'));
  paintSubjectSelection();
}
function renderGroupDetails(content, group, context) {
  const members = group.result_ids.map(id => subjectDetails.get(id)).filter(Boolean);
  content.replaceChildren(...members.map(item => {
    const labelText = item.field+' · '+item.column+item.row+(item.difference != null ? ' · 差额 '+item.difference : '');
    const {article,choose} = makeArticle({
      id:item.id, labelText, badgeStatus:item.status,
      checkboxAttrs:{groupRef:group.id}, detailId:'r-'+item.id,
      loadContent:null,
    });
    choose.disabled = true;
    choose.checked = subjectSelected.has(group.id);
    choose.setAttribute('aria-label','本组按整组审批，请在上方勾选整组');
    const expand = article.querySelector('.subject-item-toggle');
    const detailContent = article.querySelector('.subject-item-detail');
    const load = detailLoader(detailContent, item.id, context);
    expand.onclick = async () => {
      detailContent.hidden = !detailContent.hidden;
      const open = !detailContent.hidden;
      article.dataset.expanded = String(open);
      expand.querySelector('.subject-item-arrow').textContent = open ? '▾' : '▸';
      expand.setAttribute('aria-expanded',String(open));
      if (open) await load();
    };
    return article;
  }));
  if (!members.length) content.append(node('p','该组明细暂不可用。'));
}
function renderSubjectItems() {
  renderGroupItems();
}
async function loadSubjectItems() {
  subjectItems = []; subjectGroups = []; subjectDetails = new Map(); subjectSelected = new Set(); showSubjectChoose();
  const {tid,type} = subjectApproval;
  $('subjectApprovalItems').textContent = '正在读取「'+type+'」的待审批项目…';
  setSubjectBusy(true);
  try {
    const data = await api('/tasks/'+tid+'/type-approvals?'+new URLSearchParams({subject_type:type}));
    subjectItems = data.items || [];
    subjectDetails = new Map(subjectItems.map(item => [item.id,item]));
    subjectGroups = data.groups || [];
    renderGroupItems();
  } finally { setSubjectBusy(false); }
}
async function openTypeApproval(subjectType) {
  subjectApproval = {tid:task.id,type:subjectType};
  $('subjectApprovalName').replaceChildren(node('strong',subjectType),node('small','本类型全部主体'));
  $('subjectApprovalHint').textContent = '包含「'+subjectType+'」所有主体、所有字段的待审批异常项。';
  $('subjectApprovalDialog').showModal();
  await loadSubjectItems();
}
subjectAction('subjectSelectAll',e => {
  for (const unit of subjectGroups) {
    e.target.checked ? subjectSelected.add(unit.id) : subjectSelected.delete(unit.id);
  }
  paintSubjectSelection();
},'change');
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
      method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({result_ids:selectedIds()})});
    subjectPreview = {...preview,decision,request_id:crypto.randomUUID()};
    $('subjectApprovalTitle').textContent = '确认'+decision+preview.subchecks+'项？';
    $('subjectConfirmIcon').textContent = decision === '通过' ? '✓' : '×';
    $('subjectConfirmIcon').hidden = false;
    $('subjectPreviewHint').textContent = decision === '通过' ? '沿用原报表值，保留核对结果。' : '所选项目将标记为不通过。';
    const badge = node('span','共 '+preview.subchecks+' 项待审批');
    badge.className = 'subject-confirm-badge diff'; $('subjectPreviewTypes').replaceChildren(badge);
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
