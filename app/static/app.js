'use strict';
const $ = id => document.getElementById(id);
const cards = [...document.querySelectorAll('.file-card')];
const metrics = [...document.querySelectorAll('.metric')];
const phaseNames = {queued:'等待确认', importing:'正在核对', computing:'正在计算', failed:'核对失败', interrupted:'任务中断', completed:'核对完成'};
// 库内时间为 UTC，界面统一显示北京时间，避免出现 UTC 字样或错位 8 小时。
const stamp = iso => {
  if (!iso) return '';
  const text = String(iso);
  const t = new Date(/[zZ]$|[+-]\d{2}:?\d{2}$/.test(text) ? text : text + 'Z');
  if (Number.isNaN(t.getTime())) return '';
  const two = n => String(n).padStart(2, '0');
  return two(t.getMonth() + 1) + '-' + two(t.getDate()) + ' ' + two(t.getHours()) + ':' + two(t.getMinutes());
};
// 历史任务用「结算月·建立时间·主体数·状态」识别，不显示开发期标注和任务号。
function taskLabel(t) {
  const cov = t.coverage || {};
  return [t.month, stamp(t.created_at) && stamp(t.created_at) + ' 建立',
    cov.subject_count ? cov.subject_count + ' 个主体' : '', phaseNames[t.phase] || '处理中'].filter(Boolean).join(' · ');
}
const colors = {'一致':'pass','不一致':'diff'};
const checkLabels = {
  month_end_comparison:'月结工作簿对照', market_recalculation:'全市场独立复算',
  threshold:'回收费用独立复算', market_allocation:'返还分配独立复算',
  quantity_price:'分时量价独立复算', source_sum:'源字段汇总', in_report:'报表内勾稽',
  source_proof:'来源依据核对', independent_source:'源表独立复算',
  independent_pool:'调节资金独立复算', market_statistics:'全市场统计价对照',
  subject_statistics:'主体统计价对照', required_source:'资料完整性核对'
};
function checkLabel(result, field, total, index) {
  if(result.level) return result.level;
  if (total === 1) return field;
  if (result.check_type === 'source_sum' && ['R15','R17'].includes(result.rule_id)) return '源电费汇总对照';
  return Object.hasOwn(checkLabels,result.check_type) ? checkLabels[result.check_type] : '第 '+(index+1)+' 项核对';
}
const limit = 10;
let task, overview, scope = 'all', currentPage = 1, lastPage = 1;
let timer, searchTimer, generation = 0, gridRequest = 0, detailRequest = 0;
function node(tag, text) {
  const n = document.createElement(tag);
  if (text != null) n.textContent = text;
  return n;
}
function isZeroValue(value) {
  return /^[+-]?0+(?:\.0+)?(?:[eE][+-]?\d+)?$/.test(String(value));
}
function formatValue(value, empty = '—', places = null) {
  if (value == null || value === '') return empty;
  let text = String(value);
  if (isZeroValue(text)) text = '0';
  const scientific = text.match(/^(-?)(\d+)(?:\.(\d+))?[eE]([+-]?\d+)$/);
  if (scientific && Math.abs(Number(scientific[4])) <= 100) {
    const [,sign,integer,fraction = '',exponent] = scientific;
    const digits = integer+fraction, point = integer.length+Number(exponent);
    text = sign+(point <= 0 ? '0.'+'0'.repeat(-point)+digits : point >= digits.length
      ? digits+'0'.repeat(point-digits.length) : digits.slice(0,point)+'.'+digits.slice(point));
  }
  if (!/^-?\d+(\.\d+)?$/.test(text)) return text;
  const [integer, fraction] = text.split('.');
  let decimals = fraction?.replace(/0+$/, '') || '';
  if (Number.isInteger(places) && places >= 0 && places <= 100) decimals = decimals.padEnd(places,'0');
  return integer.replace(/\B(?=(\d{3})+(?!\d))/g, ',') + (decimals ? '.'+decimals : '');
}
function formatResultValue(value, result, empty = '—') {
  const precision = result.output_precision || result.evidence?.output_precision;
  if (precision?.basis !== 'report_cell_format') return formatValue(value,empty);
  if (value == null || value === '') return empty;
  if (precision.percent) {
    const match = String(value).match(/^([+-]?)(\d+)(?:\.(\d+))?(?:[eE]([+-]?\d+))?$/);
    if (!match) return String(value);
    const [,sign,integer,fraction = '',exponent = '0'] = match;
    const digits = integer+fraction, point = integer.length+Number(exponent)+2;
    value = sign+(point <= 0 ? '0.'+'0'.repeat(-point)+digits : point >= digits.length
      ? digits+'0'.repeat(point-digits.length) : digits.slice(0,point)+'.'+digits.slice(point));
    value = value.replace(/^([+-]?)0+(?=\d)/,'$1');
  }
  return formatValue(value,empty,precision.display_places)+(precision.percent ? '%' : '');
}
function cellValueRow(label, value, primary = false) {
  const row = node('span'), caption = node('small',label), amount = node(primary ? 'strong' : 'span',value);
  row.className = 'cell-value-row'+(primary ? ' cell-original' : '');
  caption.className = 'cell-value-label'; amount.className = 'cell-value-number';
  row.append(caption,amount);
  return row;
}
function fold(title, text) {
  const d = node('details');
  d.append(node('summary',title),node('pre',text));
  return d;
}
async function api(path, options) {
  const response = await fetch('/api' + path, options);
  if (!response.ok) {
    const data = await response.json().catch(() => ({}));
    throw new Error(typeof data.detail === 'string' ? data.detail : '请求失败（' + response.status + '）');
  }
  return response.json();
}
function onError(err) {
  const target = $('detail').open ? $('detailError') : $('error');
  target.hidden = false;
  target.textContent = err.message;
}
function action(id, handler, event = 'click') {
  $(id).addEventListener(event, e => Promise.resolve(handler(e)).catch(onError));
}
function prep() {
  ++gridRequest;
  $('resultPage').hidden = true;
  $('preparePage').hidden = false;
  markStep('prepareStep');
}
function markStep(id) {
  for (const item of document.querySelectorAll('.steps button')) item.removeAttribute('aria-current');
  $(id).setAttribute('aria-current','step');
}
function updatePrep() {
  const locked = Boolean(task);
  const done = task?.phase === 'completed';
  $('month').disabled = locked;
  for (const card of cards) {
    const input = card.querySelector('input');
    const label = card.querySelector('.file-meta');
    label.dataset.hint ??= label.textContent;
    const file = task?.files.find(f => f.role === card.dataset.role);
    input.hidden = input.disabled = locked;
    card.querySelector('.file-name').textContent = file?.name || input.files[0]?.name || '待选择工作簿';
    label.textContent = file ? task.month + ' · 任务源文件' : input.files[0] ? '已选择 · 等待识别' : label.dataset.hint;
  }
  $('uploadButton').hidden = locked;
  $('progressBox').hidden = $('newTask').hidden = !locked;
  $('start').hidden = !['queued','failed','interrupted'].includes(task?.phase);
  $('viewResults').hidden = !done;
  $('resultsStep').disabled = !done;
  if (!task) return;
  $('month').value = task.month;
  $('status').textContent = [phaseNames[task.phase],task.progress?.message,task.error].filter(Boolean).join(' · ');
  const recognized = task.progress?.recognized;
  // 文件识别信息只在导入阶段存在；完成后仅剩文件名，准备区已展示，整块不必出现。
  $('sources').hidden = !recognized;
  $('sourceData').replaceChildren(...(!recognized ? [] : task.files.map(f => {
    const source = recognized[f.role];
    const text = [source?.sheets?.join('、'),source?.subjects ? source.subjects+' 个主体，'+source.columns+' 个字段' : '',
      source?.months?.length ? '表内结算月份 '+source.months.join('、') : ''].filter(Boolean).join('\n');
    return text ? fold(f.name,text) : node('p',f.name);
  })));
  if (recognized) $('sources').open = true;
}
async function historyList() {
  const tasks = await api('/tasks');
  $('history').replaceChildren(new Option('选择任务继续查看',''),...tasks.map(t => new Option(taskLabel(t),t.id)));
  $('history').value = task?.id || '';
}
async function selectTask(id) {
  const serial = ++generation;
  ++gridRequest;
  clearTimeout(timer);
  clearTimeout(searchTimer);
  task = overview = null;
  $('error').hidden = true;
  $('upload').reset();
  $('month').value = '';
  $('search').value = $('statusFilter').value = '';
  $('pendingOnly').checked = false;
  $('approvalFeedback').textContent = '';
  $('approvalFeedback').hidden = true;
  currentPage = lastPage = 1;
  prep();
  updatePrep();
  if (!id) { localStorage.removeItem('taskId'); $('history').value=''; return; }
  const loaded = await api('/tasks/' + id + '?include_diagnostics=false');
  if (serial !== generation) return;
  task = loaded;
  localStorage.setItem('taskId',id);
  $('history').value = id;
  updatePrep();
  if (task.phase === 'completed') await showResults('all');
  else if (['importing','computing'].includes(task.phase)) poll(id);
}
function poll(id) {
  clearTimeout(timer);
  timer = setTimeout(async () => {
    try {
      const loaded = await api('/tasks/' + id + '?include_diagnostics=false');
      if (task?.id !== id) return;
      task = loaded;
      updatePrep();
      if (task.phase === 'completed') await showResults('all');
      else if (['queued','importing','computing'].includes(task.phase)) poll(id);
    } catch (e) { onError(e); }
  },1800);
}
async function showResults(nextScope) {
  const id = task.id;
  const serial = ++gridRequest;
  const data = overview || await api('/tasks/' + id + '/overview');
  if (task?.id !== id || serial !== gridRequest) return;
  const same = Boolean(overview);
  $('error').hidden = true;
  overview = data;
  scope = nextScope;
  $('preparePage').hidden = true;
  $('resultPage').hidden = false;
  const reviewMode = ['pending','reviewed','approved','rejected'].includes(scope);
  markStep('resultsStep');
  $('resultTitle').textContent = '颗粒度表核对结果';
  $('resultHint').textContent = reviewMode
    ? '当前只显示待审批的异常项，可在上方「按主体类型审批」批量处理。'
    : '按原表主体行、字段列展示，差异直接标在对应单元格；异常项在「按主体类型审批」批量处理。';
  $('taskName').textContent = task.files.find(f => f.role === 'report')?.name || '颗粒度报表';
  $('taskMeta').textContent = [task.month + ' 结算', stamp(task.created_at) && stamp(task.created_at) + ' 建立'].filter(Boolean).join(' · ');
  const months = data.month_mismatch || [];
  $('monthWarning').hidden = !months.length;
  if (months.length) $('monthWarning').textContent =
    '此历史任务选了 '+task.month+'，报表月份是 '+months.join('、')+'。请按报表月份新建任务重新核对。';
  $('export').href = '/api/tasks/' + id + '/export';
  if (!same) {
    $('fields').replaceChildren(new Option('已核验字段（' + data.active_rules.length + '）','active'),
      new Option('直接取原值字段（' + data.inherited_rules.length + '）','inherited'),
      new Option('全部字段（' + data.rules.length + '）','all'), ...data.rules.map(r => new Option(r.id+' · '+r.name,r.id)));
  }
  paintMetrics();
  await grid(1);
}
function paintMetrics() {
  const c = overview.subject_counts;
  const count = {all:c.total,subject_consistent:c.consistent,subject_diff:c.diff};
  const hints = {all:'全部主体',subject_consistent:'全部检查均一致的主体',
    subject_diff:'至少一项检查不一致的主体'};
  $('metricNote').textContent = '“一致”为全部检查均一致的主体，“不一致”为至少一项检查不一致的主体；直接取原值、无需复算的字段不计入统计。';
  for (const item of metrics) {
    const key = item.dataset.scope;
    item.setAttribute('aria-pressed',String(scope === key));
    item.querySelector('strong').textContent = (count[key] || 0).toLocaleString('zh-CN');
    item.title = hints[key];
  }
  const approval = overview.approval;
  const issues = approval.integrity_issues || [];
  const approvalCounts = [[approval.approved, '已通过'], [approval.rejected, '不通过'], [approval.pending, '待审批']]
    .filter(([total]) => total > 0)
    .map(([total, label]) => label+' '+total.toLocaleString('zh-CN')+' 项');
  const summary = approvalCounts.join('，') || approval.status;
  $('approvalSummary').textContent = [summary, ...issues].join('。')+'。';
  $('approvalSummary').dataset.state = approval.rejected ? '不通过' : approval.pending || issues.length ? '待审批' : '通过';
  renderTypeApprovals();
}
function renderTypeApprovals() {
  const box = $('typeApprovals'), list = $('typeApprovalButtons');
  const types = (overview.type_approvals || []).filter(item => item.pending > 0);
  box.hidden = !types.length;
  list.replaceChildren(...types.map(item => {
    const button = node('button'); button.type = 'button'; button.className = 'type-approval';
    const info = node('span'); info.className = 'type-approval-info';
    info.append(node('strong',item.type), node('small',item.subjects.toLocaleString('zh-CN')+' 个主体'));
    const count = node('span'); count.className = 'type-approval-count';
    count.append(node('b',item.pending.toLocaleString('zh-CN')), node('small','项待审批'));
    button.append(info, count);
    button.title = '审批「'+item.type+'」全部待审批项';
    button.setAttribute('aria-label','按类型审批 '+item.type+'，待审批 '+item.pending+' 项');
    button.onclick = () => openTypeApproval(item.type).catch(subjectApprovalError);
    return button;
  }));
}

function pageNumbers(current, last) {
  if (last <= 5) return Array.from({length:last}, (_,index) => index+1);
  const start = Math.max(2,Math.min(current-1,last-2));
  const end = Math.min(last-1,Math.max(3,current+1));
  const adjacent = Array.from({length:end-start+1}, (_,index) => start+index);
  return [1, ...(start > 2 ? [start === 3 ? 2 : null] : []), ...adjacent,
    ...(end < last-1 ? [end === last-2 ? last-1 : null] : []), last];
}
function renderPager(total) {
  $('page').textContent = total
    ? ((currentPage-1)*limit+1)+'–'+Math.min(currentPage*limit,total)+' / '+total.toLocaleString('zh-CN')+' 个主体'
    : '0 个主体';
  $('pageNav').hidden = lastPage <= 1;
  $('prev').disabled = currentPage === 1;
  $('next').disabled = currentPage === lastPage;
  $('pageNumbers').replaceChildren(...pageNumbers(currentPage,lastPage).map(number => {
    if (number === null) {
      const mark = node('span','…');
      mark.setAttribute('aria-hidden','true');
      return mark;
    }
    const button = node('button',number);
    button.type = 'button';
    button.setAttribute('aria-label','第 '+number+' 页');
    if (number === currentPage) button.setAttribute('aria-current','page');
    button.onclick = () => goToPage(number).catch(onError);
    return button;
  }));
}
async function goToPage(number) {
  if (number === currentPage || number < 1 || number > lastPage || $('grid').getAttribute('aria-busy') === 'true') return;
  const hadFocus = $('pageNav').contains(document.activeElement);
  await grid(number);
  if (hadFocus && document.activeElement === document.body) {
    $('pageNumbers').querySelector('[aria-current=page]')?.focus({preventScroll:true});
  }
}
async function grid(requestedPage = currentPage, {resetScroll = true} = {}) {
  const serial = ++gridRequest;
  const tableRegion = $('grid');
  tableRegion.setAttribute('aria-busy','true');
  $('pageNav').setAttribute('aria-busy','true');
  const offset = (requestedPage-1)*limit;
  const params = new URLSearchParams({scope,status:$('statusFilter').value,fields:$('fields').value,
    pending:$('pendingOnly').checked ? 'true' : 'false',search:$('search').value.trim(),offset,limit});
  try {
    const page = await api('/tasks/'+task.id+'/grid?'+params);
    if (serial !== gridRequest) return;
    const finalPage = Math.max(1,Math.ceil(page.total/limit));
    if (requestedPage > finalPage) return await grid(finalPage);
    const cols = overview.rules.filter(r => page.columns.includes(r.id));
    const table = node('table'), head = table.createTHead().insertRow(), body = table.createTBody();
    const first = node('th','市场主体 / 主体编码');
    first.append(node('small','固定主体列'));
    head.append(first);
    for (const c of cols) {
      const th = node('th');
      th.scope = 'col';
      th.title = c.name + (c.unit ? '（'+c.unit+'）' : '');
      th.append(node('small',c.column),node('span',c.name));
      if (c.unit) {
        const unit = node('small',c.unit); unit.className = 'cell-unit'; th.append(unit);
      }
      head.append(th);
    }
    for (const subject of page.items) {
      const tr = body.insertRow(), th = node('th',subject.name);
      th.scope = 'row';
      const month = /^\d{4}-\d{2}/.test(String(subject.month)) ? String(subject.month).slice(0,7) : subject.month;
      th.append(node('small',subject.code),node('small',[subject.type,month].filter(Boolean).join(' · ')),
        node('small','原表第 '+subject.row+' 行'));
      const counts = subject.exception_counts || {};
      const exceptions = node('small'), diffCount = node('span','不一致 '+(counts.diff || 0));
      diffCount.className = 'exception-diff';
      exceptions.append(diffCount);
      exceptions.className = 'subject-exceptions'; th.append(exceptions); tr.append(th);
      for (const rule of cols) {
        const cell = subject.cells[rule.id], td = tr.insertCell();
        if (!cell) { td.textContent='—'; td.className='unmatched'; continue; }
        td.className = colors[cell.state];
        const btn = node('button');
        btn.className = 'cell-button'; btn.type = 'button';
        const header = node('span'), state = node('span',cell.verification_methods?.length ? cell.state : cell.conclusion_label || cell.state);
        header.className = 'cell-header'; state.className = 'cell-state'; header.append(state);
        const method = cell.verification_methods?.length ? cell.verification_methods.join(' · ') : cell.level;
        if (method) {
          const methodLabel = node('small',method); methodLabel.className = 'cell-method'; header.append(methodLabel);
        }
        const values = node('span'); values.className = 'cell-values';
        const originalComparison = cell.comparisons?.[0] || {};
        values.append(cellValueRow('原值',formatResultValue(originalComparison.comparison_reported ?? cell.value,originalComparison,'空白'),true));
        btn.append(header,values);
        const comparisons = cell.comparisons || [];
        for (const [index,comparison] of comparisons.entries()) {
          const comparisonBlock = node('span'); comparisonBlock.className = 'cell-comparison';
          if (comparisons.length > 1) {
            const label = node('small',checkLabel(comparison,rule.name,comparisons.length,index));
            label.className = 'cell-check-label'; comparisonBlock.append(label);
          }
          const calculated = cellValueRow('本次核算值',formatResultValue(comparison.calculated,comparison));
          calculated.classList.add('cell-calculated'); comparisonBlock.append(calculated);
          // 差额为 0 也要显示（用户要求明确标出「差额 0」），不再隐藏，也不按精度补零成 0.00。
          if (comparison.difference != null) {
            const zero = isZeroValue(comparison.difference);
            const text = zero ? '0' : formatResultValue(comparison.difference,comparison);
            const difference = cellValueRow('差额',text+(comparison.unit ? ' '+comparison.unit : ''));
            difference.classList.add('cell-difference');
            if (zero) difference.classList.add('cell-difference-zero');
            difference.title = comparison.difference_direction === 'expected - reported' ? '历史任务：核算值减原值' : '原值减本次核算值';
            comparisonBlock.append(difference);
          }
          values.append(comparisonBlock);
        }
        if (!comparisons.length) values.append(cellValueRow('本次核算值','—'));
        if (cell.state === '不一致' && comparisons.some(c => c.comparison_unavailable)) {
          const hint = node('small','无法核算，请查看具体原因'); hint.className = 'cell-evidence'; values.append(hint);
        }
        const footer = node('span'), address = node('small',rule.column+subject.row);
        footer.className = 'cell-footer'; address.className = 'cell-address'; footer.append(address);
        if (cell.approval !== '无需人工审批') {
          const approval = node('small',cell.approval === '待审批' ? '待审批' : '已审批'+cell.approval);
          approval.className = 'cell-approval'; approval.dataset.approval = cell.approval; footer.append(approval);
        }
        btn.append(footer);
        btn.onclick = () => details(subject,rule,cell.state).catch(onError);
        td.append(btn);
      }
    }
    const empty = node('p','没有符合当前条件的单元格'); empty.className='empty';
    const {scrollLeft,scrollTop} = tableRegion;
    tableRegion.replaceChildren(page.items.length ? table : empty);
    tableRegion.scrollTop = resetScroll ? 0 : scrollTop;
    tableRegion.scrollLeft = scrollLeft;
    currentPage = requestedPage;
    lastPage = finalPage;
    renderPager(page.total);
  } finally {
    if (serial === gridRequest) {
      tableRegion.setAttribute('aria-busy','false');
      $('pageNav').setAttribute('aria-busy','false');
    }
  }
}
for (const card of cards) card.querySelector('input').onchange = updatePrep;
for (const item of metrics) item.onclick = () => { $('statusFilter').value=''; showResults(item.dataset.scope).catch(onError); };
action('prepareStep',prep); action('back',prep);
for (const id of ['viewResults','resultsStep']) action(id,() => { $('statusFilter').value=''; return showResults('all'); });
action('newTask',() => selectTask(''));
action('history',e => selectTask(e.target.value),'change');
action('refresh',async () => { await historyList(); if (task) await selectTask(task.id); });
action('upload',async e => {
  e.preventDefault();
  if (task || $('uploadButton').disabled) return;
  const serial = generation;
  $('uploadButton').disabled=true; $('uploadButton').textContent='正在识别两表…';
  try {
    const body=new FormData($('upload'));
    body.set('conditions',JSON.stringify({annual_reference_price:$('annualPrice').value,monthly_reference_price:$('monthlyPrice').value}));
    const result = await api('/tasks',{method:'POST',body});
    await historyList();
    if (serial === generation) await selectTask(result.task_id);
  } finally { $('uploadButton').disabled=false; $('uploadButton').textContent='上传并识别两表'; }
},'submit');
action('start',async () => {
  const id=task.id;
  $('start').disabled=true;
  try {
    await api('/tasks/'+id+'/start',{method:'POST'});
    if (task?.id === id) { $('start').hidden=true; $('status').textContent='已提交，等待后台核对…'; poll(id); }
  } finally { $('start').disabled=false; }
});
for (const id of ['fields','statusFilter']) action(id,() => grid(1),'change');
// 一致的单元格本身不需要审批，勾选「只看待审批」时先清掉会得到空表的结论筛选。
action('pendingOnly',() => {
  if ($('pendingOnly').checked && $('statusFilter').value === '一致') $('statusFilter').value = '';
  return grid(1);
},'change');
action('search',() => {
  clearTimeout(searchTimer);
  searchTimer=setTimeout(() => {if (!$('resultPage').hidden) grid(1).catch(onError);},220);
},'input');
action('prev',() => goToPage(currentPage-1));
action('next',() => goToPage(currentPage+1));
async function init() {
  const catalog=await api('/rules');
  $('ruleCount').textContent=catalog.rules.length+' 条规则';
  $('ruleMeta').textContent='覆盖 '+catalog.rules.length+' 个字段的取数表、计算说明和公式。';
  $('catalog').append(...catalog.rules.map(r => fold(r.id+' · '+r.column+' · '+r.name,[r.source,r.calculation,r.formula].join('\n'))));
  await historyList();
  const last=localStorage.getItem('taskId');
  if (last && [...$('history').options].some(o => o.value===last)) await selectTask(last);
}
init().catch(onError);
const detailConclusion = $('detailConclusion');

function detailValues(result) {
  const values = node('div');
  values.className = 'compare detail-values'+(result.candidate != null ? ' has-candidate' : '');
  const identity = ['A','B','C','D','E','F'].includes(result.column);
  const format = (value, empty) => identity && value != null ? String(value) : formatResultValue(value,result,empty);
  for (const [index,[label,value]] of [
    ['颗粒度表原值',result.evidence?.comparison_reported ?? result.reported],
    ['本次核算 / 对照值',result.calculated],
    [rDirection(result),result.difference],
    ...(result.candidate != null ? [['排查参考值',result.candidate]] : [])
  ].entries()) {
    const item = node('div');
    if (index === 2) item.className = 'detail-value-difference '+colors[result.display_status];
    const amount = node('strong',format(value,index === 0 ? '空白' : '—'));
    if (value == null) amount.className = 'is-empty';
    item.append(node('small',label),amount);
    if (result.unit && value != null) {
      const unit = node('small',result.unit); unit.className = 'detail-value-unit'; item.append(unit);
    }
    values.append(item);
  }
  return values;
}
function basicExplanation(data) {
  const details = node('details'), body = node('div'), reference = data.algorithm_reference;
  details.className = 'detail-fold'; details.dataset.section = 'basic'; body.className = 'detail-fold-body';
  details.append(node('summary','基础取数与计算'),body);
  if (reference) {
    const steps = node('ol'); steps.className = 'algorithm-steps';
    for (const step of reference.steps) {
      const item = node('li'); item.append(node('h4',step.title),node('p',step.body)); steps.append(item);
    }
    body.append(steps);
  } else {
    body.append(node('p','暂未提供此字段的分步算法参考。'));
  }
  return details;
}
function formulaExplanation(data) {
  const source = data.source_ref || '规则快照「Sheet1」第 '+data.rule.source_row+' 行。';
  const definition = [data.result.evidence.executed_formula || data.rule.formula, source].filter(Boolean).join('\n\n');
  const formula = fold('查看计算公式',definition);
  formula.className = 'detail-fold'; formula.dataset.section = 'formula';
  return formula;
}
function checkCard(data, label, showHeading) {
  const {result:r, reviews, approval} = data;
  const article = node('article');
  article.className = 'check';
  // 最终结论在单条记录时也要用（审批提示），必须声明在分支外。
  const finalState = r.final_status || r.display_status;
  const heading = node('div'); heading.className = 'check-heading';
  if (showHeading) {
    heading.append(node('h4',label));
    const state = node('span',finalState); state.className = 'detail-status '+colors[finalState]; heading.append(state);
  }
  const meta = node('div'); meta.className = 'check-meta';
  const method = r.verification_method || r.level;
  if (method) meta.append(node('small',method));
  if (approval !== '无需人工审批') {
    meta.append(node('small','人工审批：'+approval));
    if (finalState !== r.display_status) meta.append(node('small','机器结论：'+r.display_status+'（人工决定后按最终结论展示）'));
  }
  article.append(heading,meta);
  article.append(detailValues(r));
  article.append(basicExplanation(data));
  article.append(formulaExplanation(data));
  if (reviews.length) {
    const records = reviews.map(v => [stamp(v.created_at)+' 北京时间',v.decision,v.comment,
      v.voucher?.number ? '凭证 '+v.voucher.number+' · '+v.voucher.month+' · '+v.voucher.rules.join('、') : ''].filter(Boolean).join('\n'));
    article.append(fold('审批记录（含历史意见 '+reviews.length+' 条）',records.join('\n\n')));
  }
  return article;
}
function rDirection(r) {
  const direction = r.evidence?.difference_direction || (r.evidence?.schema === 'sheet1-v2' ? 'reported - expected' : 'expected - reported');
  return direction === 'reported - expected' ? '差额（原值 − 核算值）' : '差额（核算值 − 原值）';
}
async function loadChecks(cell) {
  const {id,subject,rule} = cell;
  const serial = ++detailRequest;
  const base = '/tasks/'+id+'/results';
  const params = new URLSearchParams({sheet:subject.sheet,row:subject.row,rule:rule.id});
  const list = await api(base+'?'+params);
  const checks = await Promise.all(list.items.map(r => api(base+'/'+r.id+'?include_algorithm=true')));
  checks.sort((a,b) => Number(b.result.check_type === 'independent') - Number(a.result.check_type === 'independent'));
  if (serial !== detailRequest || !$('detail').open) return;
  const labels = checks.map(({result},index) => checkLabel(result,rule.name,checks.length,index));
  $('detailChecks').replaceChildren(...checks.map((check,index) => checkCard(check,labels[index],checks.length > 1)));
  if (!checks.length) $('detailChecks').textContent = '没有可查看的检查记录。';
}
async function details(subject, rule, state) {
  const cell = {id:task.id,subject,rule};
  $('detailTitle').textContent = rule.name;
  $('detailSubject').textContent = subject.name+' · '+subject.sheet+'!'+rule.column+subject.row;
  detailConclusion.className = 'detail-status '+colors[state];
  detailConclusion.textContent = state;
  $('detailError').hidden = true;
  $('detailChecks').textContent = '正在读取检查记录…';
  $('detail').showModal();
  await loadChecks(cell);
}
action('close',() => $('detail').close());
