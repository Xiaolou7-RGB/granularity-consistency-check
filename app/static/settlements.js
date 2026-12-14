'use strict';
const $ = id => document.getElementById(id);
const el = (tag,text,className) => {const n=document.createElement(tag);if(text!=null)n.textContent=text;if(className)n.className=className;return n;};
let settlement=null, step=1, timer=null, view='totals', run='', column='', generatedPage=0, checkPage=0, approval=null, pendingSubmit=null, serial=0;
let fieldFilter='all';
let fieldTaskId='';
let fieldLimits={};
const checkRequests=new Map();
let fieldLimitsRequest=null, checkSearchTimer=null;
let generatedSize=10, checkSize=10;
const phaseNames={load_uploaded:'负荷已上传',generating:'正在生成报表',generated:'生成完成',checking:'正在完整核对',checked:'核对完成',approved:'审批完成',rejected:'审批完成，存在不通过',failed:'计算失败',interrupted:'计算中断'};
const time = value => value ? new Date(value + (/[zZ]|[+-]\d\d:\d\d$/.test(value)?'':'Z')).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false})+' 北京时间' : '';
async function api(path,options){const response=await fetch('/api'+path,options);const data=await response.json().catch(()=>({}));if(!response.ok)throw new Error(typeof data.detail==='string'?data.detail:'请求失败（'+response.status+'）');return data;}
let generatedTimer, generatedPending, composing=false, detailToken=0;
const generatedCache=new Map();
function cancelGenerated(){
  clearTimeout(generatedTimer);
  generatedPending?.controller.abort();
  generatedPending=null;
}
function generatedData(path){
  if(generatedPending?.path===path)return generatedPending.promise;
  cancelGenerated();
  if(generatedCache.has(path))return Promise.resolve(generatedCache.get(path));
  const controller=new AbortController();
  const promise=api(path,{signal:controller.signal}).then(data=>{
    if(!controller.signal.aborted){
      if(new TextEncoder().encode(JSON.stringify(data)).length<=512*1024)generatedCache.set(path,data);
      if(generatedCache.size>8)generatedCache.delete(generatedCache.keys().next().value);
    }
    return data;
  }).finally(()=>{if(generatedPending?.controller===controller)generatedPending=null;});
  generatedPending={path,controller,promise};
  return promise;
}
function scheduleGenerated(e){
  ++serial;
  cancelGenerated();
  if(composing||e?.isComposing)return;
  generatedTimer=setTimeout(()=>{
    if(step===2&&settlement){generatedPage=0;renderGenerated().catch(error);}
  },180);
}
function clearCheckCache(){cancelGenerated();generatedCache.clear();composing=false;clearTimeout(checkSearchTimer);checkRequests.clear();}
function checkData(path){
  if(checkRequests.has(path)) return checkRequests.get(path);
  const pending=api(path).then(data=>{
    if(checkRequests.get(path)===pending&&new TextEncoder().encode(JSON.stringify(data)).length>512*1024)
      checkRequests.delete(path);
    return data;
  }).catch(e=>{if(checkRequests.get(path)===pending)checkRequests.delete(path);throw e;});
  checkRequests.set(path,pending);
  // Bounded to this page session; task, run, filters and page are in the URL.
  if(checkRequests.size>32) checkRequests.delete(checkRequests.keys().next().value);
  return pending;
}
function loadFieldLimits(){
  if(!fieldLimitsRequest) fieldLimitsRequest=fetch('/static/field-limits.json').then(response=>{
    if(!response.ok) throw new Error('合理差异上限配置读取失败');
    return response.json();
  }).catch(e=>{fieldLimitsRequest=null;throw e;});
  return fieldLimitsRequest;
}
function scheduleCheckSearch(){
  clearTimeout(checkSearchTimer);++serial;
  checkSearchTimer=setTimeout(()=>{checkPage=0;renderCheckView().catch(error);},180);
}
function error(e){if(e.name==='AbortError')return;$('error').hidden=false;$('error').textContent=e.message;}
function bind(id,handler,event='click'){$(id).addEventListener(event,e=>Promise.resolve(handler(e)).catch(error));}
function button(text,handler){const b=el('button',text);b.type='button';b.addEventListener('click',()=>Promise.resolve(handler()).catch(error));return b;}
function value(v){return v==null?'—':String(v);}
// Only move the decimal point and group strings; never convert an amount to a JS number.
function totalNumber(raw, unit='', signed=false) {
  if (raw == null || raw === '') return '—';
  const match=String(raw).match(/^([+-]?)(\d+)(?:\.(\d*))?(?:[eE]([+-]?\d+))?$/);
  if (!match) return String(raw);
  const [,sign,whole,fraction='',exponent='0']=match;
  const digits=whole+fraction;
  const point=whole.length+parseInt(exponent,10)+(unit==='比例'?2:0);
  let integer=point<=0?'0':point>=digits.length?digits+'0'.repeat(point-digits.length):digits.slice(0,point);
  let decimals=point<=0?'0'.repeat(-point)+digits:point>=digits.length?'':digits.slice(point);
  integer=integer.replace(/^0+(?=\d)/,'');
  const zero=!/[1-9]/.test(integer+decimals);
  if (unit==='元') decimals=decimals.padEnd(2,'0');
  const prefix=zero?'':sign==='-'?'−':signed?'+':'';
  return prefix+integer.replace(/\B(?=(\d{3})+(?!\d))/g,',')+(decimals?'.'+decimals:'')+(unit==='比例'?'%':'');
}
const totalOrder=['BO','W','O','Q','AG','AD','AE','AK','AL','AM','AN','AJ','K','I','G','J','AH','AF'];
// A field matches by its full name, its exact column letter or its ordinal number.
function fieldMatch(rule,query){
  const text=(query||'').trim().toLowerCase();
  if(!text) return true;
  return String(rule.name||'').toLowerCase().includes(text)||String(rule.column||'').toLowerCase()===text||String(rule.ordinal||'')===text;
}
function fieldQuery(){return view==='subjects'?'':$('fieldSearch').value.trim();}
function totalsTable(data,total=data.items.length) {
  const items=[...data.items].sort((a,b)=>totalOrder.indexOf(a.column)-totalOrder.indexOf(b.column));
  const rows=items.map(r=>{
    const indicator=el('div',null,'total-indicator'),title=el('div',null,'total-title');
    title.append(el('span',r.name+'合计'),el('small',r.unit==='比例'?'%':r.unit,'total-unit'));
    const scope=r.aggregation.startsWith('全市场')?'全市场值，仅展示一次':r.subjects+' 户主体汇总';
    const notes=[scope];
    if(r.blank_as_zero_subjects) notes.push(r.blank_as_zero_subjects+' 户原表空白按 0 计入');
    if (!r.complete) notes.push(r.reason||'缺少完整可比值');
    if (r.different_subjects) notes.push(r.different_subjects+' 户存在不一致'+(r.max_absolute_difference!=null?'，最大绝对差 '+totalNumber(r.max_absolute_difference,r.unit)+(r.unit==='比例'?'':' '+r.unit):''));
    else if (r.complete) notes.push('合计相等');
    if (r.methods.some(m=>m.includes('直接取原值'))) notes.push('取自报表，未独立复算');
    else if (r.methods.some(m=>m.includes('报表内'))) notes.push('表内勾稽');
    indicator.append(title,el('p',notes.join('；')+'。','total-explanation'));
    const result=el('div',null,'total-verdict');
    const state=r.conclusion==='相等'?'equal':r.conclusion==='不等'?'different':'unavailable';
    const badge=el('span',r.conclusion,'total-badge '+state);
    badge.title='当前合计判定；逐户机器结论保留在明细中';
    const details=button('查看明细',()=>drill(r.column));
    details.className='total-drill';details.setAttribute('aria-label','查看'+r.name+'的逐户明细');
    result.append(badge,details);
    return [indicator,totalNumber(r.calculated,r.unit),totalNumber(r.reported,r.unit),totalNumber(r.difference,r.unit,true),result];
  });
  const month=String(parseInt(data.month.slice(5),10));
  const grid=table(['指标 / 核对说明',month+' 月核算值（我方）','报表值','差额','判定'],rows,'totals-table');
  [...grid.querySelectorAll('tbody > tr')].forEach((row,index)=>{
    const r=items[index];row.dataset.column=r.column;
    row.classList.toggle('total-row-different',r.conclusion==='不等');
    row.classList.toggle('total-row-unavailable',!r.complete);
    row.children[3].className='total-difference'+(r.conclusion==='不等'?' nonzero':'');
  });
  if (!items.length) {
    const empty=grid.querySelector('tbody').insertRow();
    const cell=empty.insertCell();cell.colSpan=5;cell.textContent='没有匹配的字段';cell.className='total-empty';
  }
  document.querySelector('[data-view="totals"]').textContent='合计数（'+total+'）';
  return grid;
}
const fieldFilters=[
  ['all','全部',r=>true],
  ['consistent','一致',r=>r.inconsistent===0&&r.consistent>0],
  ['different','不一致',r=>r.inconsistent>0],
  ['inherited','取自报表',r=>r.guidance.role==='inherited'],
  ['not_checked','含未核验',r=>r.guidance.counts.unverified>0],
  ['unavailable','无法比较',r=>r.guidance.counts.unavailable>0]
];
function sourceDetails(field,data) {
  const guide=typeof fieldSourceGuide==='function' && fieldSourceGuide(field,data,settlement?.conditions);
  if(!guide)return textPart('取数来源',field.guidance.source);
  const details=el('details',null,'field-sources');
  const panel=el('div',null,'source-panel');
  const rows=el('dl');
  for(const {label,text} of guide.sections)rows.append(el('dt',label),el('dd',text));
  panel.append(rows);
  if(guide.scope.length)panel.append(el('p',guide.scope.join('\n'),'source-scope'));
  details.append(el('summary','取数来源'),panel);
  return details;
}
function fieldCalculationDetails(r,data) {
  const g=r.guidance;
  const parts=[el('p',g.method+' · '+r.unit),el('p',g.description),
    textPart('本轮实际计算公式',g.formula),sourceDetails(r,data),
    el('p','合理差异上限：'+(fieldLimits[r.column]?.limit||'未配置')),el('p','实际核对规则：'+g.comparison),el('p','边界与空值：'+g.boundary),
    el('p','本轮涉及 '+r.subjects+' 户；一致 '+r.consistent+' 项，不一致 '+r.inconsistent+' 项。'),
    el('p','其中无法比较 '+g.counts.unavailable+' 项、原表空白未核验 '+g.counts.blank+' 项、按约定未核验 '+g.counts.not_checked+' 项。')];
  if (g.reasons.length) parts.push(textPart('已保存的具体原因（最多三种）',g.reasons.map(x=>x.count+' 项：'+x.reason).join('\n')));
  parts.push(button('查看本字段逐户明细',async()=>{$('detail').close();await drill(r.column);}));
  showDetail(r.column+' · '+r.name,parts);
}
function fieldsTable(data) {
  if (fieldTaskId!==data.task_id) {fieldTaskId=data.task_id;fieldFilter='all';}
  const query=fieldQuery();
  const selected=fieldFilters.find(([key])=>key===fieldFilter)||fieldFilters[0];
  const numericFields=data.items.filter(r=>r.ordinal>6);
  const searched=numericFields.filter(r=>fieldMatch(r,query));
  const items=searched.filter(selected[2]);
  $('fieldTotal').textContent=numericFields.length;
  $('fieldCount').textContent='当前显示 '+items.length+' / '+searched.length+' 个字段'+(query?' · 字段搜索“'+query+'”':'');
  $('fieldFilters').replaceChildren(...fieldFilters.map(([key,label,match])=>{
    const filter=button(label+' '+searched.filter(match).length,()=>{
      fieldFilter=key;
      $('checkGrid').replaceChildren(fieldsTable(data));
    });
    filter.setAttribute('aria-pressed',String(fieldFilter===key));
    return filter;
  }));
  const rows=items.map(r=>{
    const g=r.guidance;
    const label=el('div',null,'field-name');
    label.append(el('strong',r.name),el('small',g.method+(r.unit?' · '+r.unit:'')));
    const rule=el('div',null,'field-comparison');
    rule.append(el('span',fieldLimits[r.column]?.limit||'未配置'));
    const measured=el('div',null,'field-measured');
    measured.append(el('span',r.subjects+' 户 · 一致 '+r.consistent+' / 不一致 '+r.inconsistent));
    if(r.blank_as_zero_subjects) measured.append(el('small',r.blank_as_zero_subjects+' 户原表空白按 0 计入'));
    if (r.aggregation!=='不加总') {
      measured.append(el('small',(r.aggregation.startsWith('全市场')?'全市场报表值 ':'报表合计 ')+totalNumber(r.reported,r.unit)));
      measured.append(el('small',(r.aggregation.startsWith('全市场')?'全市场核算值 ':'核算合计 ')+totalNumber(r.calculated,r.unit)));
    }
    if (r.different_subjects&&r.max_absolute_difference!=null) measured.append(el('small','最大绝对差 '+totalNumber(r.max_absolute_difference,r.unit)));
    if (g.counts.unavailable) measured.append(el('small','其中 '+g.counts.unavailable+' 项无法比较','field-unavailable'));
    if (r.reason&&r.unit) measured.append(el('small',r.reason));
    const verdict=el('div',null,'field-verdict');
    verdict.append(el('span',r.inconsistent?'不一致':r.consistent?'一致':'无结果','total-badge '+(r.inconsistent?'different':r.consistent?'equal':'unavailable')));
    if (g.counts.unverified) verdict.append(el('small','含 '+g.counts.unverified+' 项未核验'));
    const how=el('div',null,'field-how');
    how.append(el('code',g.formula),el('p',g.description));
    const why=button('取数与边界说明',()=>fieldCalculationDetails(r,data));
    why.className='field-why';why.setAttribute('aria-label','查看'+r.name+'的取数与边界说明');how.append(why);
    const position=el('div',null,'field-position');position.append(el('strong',r.column),el('small','第 '+r.ordinal+' 列'));
    return [position,label,rule,measured,verdict,how];
  });
  const month=String(parseInt(data.month.slice(5),10));
  const grid=table(['列','字段 / 单位','合理差异上限',month+' 月核对情况','判定','怎么算（Excel 公式 / 一句话）'],rows,'fields-table');
  [...grid.querySelectorAll('tbody > tr')].forEach((row,index)=>{
    row.dataset.column=items[index].column;
    row.classList.toggle('field-row-different',items[index].inconsistent>0);
  });
  if (!items.length) {
    const empty=grid.querySelector('tbody').insertRow();
    const cell=empty.insertCell();cell.colSpan=6;cell.textContent=query?'没有匹配“'+query+'”的字段':'当前筛选没有符合条件的字段';cell.className='field-empty';
  }
  document.querySelector('[data-view="fields"]').textContent='逐字段（'+numericFields.length+' 列）';
  return grid;
}
function subjectNumber(raw,unit='',signed=false) {
  if (raw==null || raw==='') return '—';
  const text=String(raw);
  if (text.endsWith('%')) return totalNumber(text.slice(0,-1),'',signed)+'%';
  return unit ? totalNumber(text,unit,signed) : text;
}
function subjectsTable(data,fields) {
  // Columns cover the entire filtered scope so they stay fixed across pages.
  const columns=fields.filter(r=>r.inconsistent>0&&(!column||r.column===column));
  const headers=['主体',...columns.map(r=>{
    const label=el('div',null,'subject-field');
    label.append(el('span',r.ordinal+' · '+r.column,'subject-field-code'),el('strong',r.name));
    if (r.unit) label.append(el('small',r.unit==='比例'?'%':r.unit));
    return label;
  })];
  const rows=data.items.map(s=>{
    const identity=el('div',null,'subject-identity');
    identity.append(el('strong',s.name),el('small',s.code+' · '+(s.subject_type||'未分类')));
    return [identity,...columns.map(field=>{
      const results=s.results.filter(r=>r.column===field.column&&r.display_status==='不一致');
      if (!results.length) {
        const empty=el('span',null,'subject-consistent');
        empty.setAttribute('aria-label','本项无不一致，已隐藏');
        return empty;
      }
      const cell=el('div',null,'subject-differences');
      for (const r of results) {
        const b=button(null,()=>checkDetail(r,data.task_id,s));
        b.className='subject-cell';
        b.dataset.resultId=r.id;
        b.setAttribute('aria-label',s.name+' · '+field.name+' · 不一致，查看核对说明');
        b.title='原报表值：'+subjectNumber(r.display.reported,field.unit)+'\n'+(r.reason||'点击查看差异说明');
        b.append(el('span',subjectNumber(r.display.calculated,field.unit),'subject-calculated'));
        const missing=r.display.difference==null;
        b.append(el('small',missing?'无法比较':'差额 '+subjectNumber(r.display.difference,field.unit,true),'subject-delta'+(missing?' unavailable':'')));
        if (results.length>1) b.append(el('small',r.verification_method,'subject-check-method'));
        cell.append(b);
      }
      return cell;
    })];
  });
  const grid=table(headers,rows,'subjects-table');
  grid.style.minWidth=(300+columns.length*190)+'px';
  [...grid.querySelectorAll('thead th')].forEach((th,i)=>{th.scope='col';if(i)th.dataset.column=columns[i-1].column;});
  [...grid.querySelectorAll('tbody > tr')].forEach((tr,i)=>{
    tr.dataset.code=data.items[i].code;
    [...tr.children].slice(1).forEach((td,j)=>{td.dataset.column=columns[j].column;});
  });
  if (!columns.length) {
    const empty=grid.querySelector('tbody').insertRow();
    const cell=empty.insertCell();cell.colSpan=headers.length;
    cell.textContent=column?'当前字段没有不一致项':'当前范围内没有不一致项';
    cell.className='subject-empty';
    grid.querySelector('tbody').replaceChildren(empty);
  } else if (!data.items.length) {
    const empty=grid.querySelector('tbody').insertRow();
    const cell=empty.insertCell();cell.colSpan=headers.length;
    cell.textContent=column?'当前字段没有不一致主体':'当前范围内没有不一致项';cell.className='subject-empty';
  }
  $('subjectCount').textContent='当前范围 '+data.total+' 个不一致主体 · '+columns.length+' 个不一致字段';
  return grid;
}
function showDetail(title,parts){$('detailTitle').textContent=title;$('detailBody').replaceChildren(...parts);$('detail').showModal();}
function textPart(title,text){const d=el('details');d.append(el('summary',title),el('pre',text));return d;}
function table(headers,rows,className=''){const t=el('table',null,className),head=el('thead'),tr=el('tr');headers.forEach(h=>{const th=el('th');typeof h==='string'?th.textContent=h:th.append(h);tr.append(th);});head.append(tr);const body=el('tbody');for(const row of rows){const tr=el('tr');row.forEach(content=>{const td=el('td');content instanceof Node?td.append(content):td.textContent=value(content);tr.append(td);});body.append(tr);}t.append(head,body);return t;}
// One-based page numbers for display. Keep both ends in reach even on long lists.
function pageNumbers(current,last) {
  if(last<=7) return Array.from({length:last},(_,i)=>i+1);
  if(current<=4) return [1,2,3,4,5,null,last];
  if(current>=last-3) return [1,null,last-4,last-3,last-2,last-1,last];
  return [1,null,current-1,current,current+1,null,last];
}
function pager(id,page,size,total,change,unit='项') {
  const root=$(id), current=page+1, last=Math.max(1,Math.ceil(total/size));
  const summary=el('span',total?`共 ${total} ${unit} · 第 ${current} / ${last} 页`:`共 0 ${unit}`);
  summary.setAttribute('role','status');
  const sizes=el('select');
  sizes.setAttribute('aria-label','每页条数');
  for(const n of [10,20,50,100]) sizes.add(new Option(n+' 条/页',n,false,n===size));
  sizes.addEventListener('change',()=>{
    const nextSize=Number(sizes.value);
    // Keep the first record of the previous page on the new page.
    change(Math.floor(page*size/nextSize),nextSize).catch(error);
  });
  const info=el('div',null,'pager-info');
  info.append(summary,sizes);
  const focused=root.contains(document.activeElement);
  root.replaceChildren(info);
  if(last>1) {
    const nav=el('nav',null,'pager-pages');
    nav.setAttribute('aria-label',id==='generatedPager'?'生成报表分页':'逐主体分页');
    const go=n=>n===current?undefined:change(n-1,size);
    const prev=button('上一页',()=>go(current-1)), next=button('下一页',()=>go(current+1));
    prev.disabled=current===1;
    next.disabled=current===last;
    nav.append(prev);
    for(const n of pageNumbers(current,last)) {
      if(n===null) {
        nav.append(el('span','…','pager-gap'));
        continue;
      }
      const item=button(n,()=>go(n));
      item.className=n===1||n===last?'pager-number pager-edge':'pager-number';
      item.setAttribute('aria-label','第 '+n+' 页');
      if(n===current) item.setAttribute('aria-current','page');
      nav.append(item);
    }
    nav.append(next);
    const jump=el('form',null,'pager-jump'), input=el('input'), submit=el('button','跳转');
    Object.assign(input,{type:'number',inputMode:'numeric',min:1,max:last,step:1,required:true});
    input.setAttribute('aria-label','目标页码，1 至 '+last);
    jump.append('前往',input,'页',submit);
    jump.addEventListener('submit',e=>{
      e.preventDefault();
      Promise.resolve(go(input.valueAsNumber)).catch(error);
    });
    root.append(nav,jump);
  }
  if(focused) (root.querySelector('[aria-current]')||sizes).focus({preventScroll:true});
}
function base(){return '/settlements/'+settlement.id;}
async function history(){const data=await api('/settlements');$('history').replaceChildren(new Option('新建结算任务',''),...data.map(s=>new Option(s.month+' · '+time(s.created_at)+' · '+phaseNames[s.phase],s.id)));$('history').value=settlement?.id||'';}
function reset(){stopPolling();clearCheckCache();++serial;settlement=null;run='';column='';pendingSubmit=null;approval=null;sessionStorage.removeItem('settlementId');$('prepare').reset();$('month').disabled=false;$('prepare').querySelectorAll('input,button').forEach(n=>n.disabled=false);$('progress').hidden=true;$('retry').hidden=true;$('error').hidden=true;$('history').value='';$('spot').textContent='待生成';$('taskMenu').open=false;fileState();location.hash='';showStep(1);}
function maxStep(){return settlement?Math.max(settlement.step,settlement.phase==='checked'?4:settlement.phase==='generated'?3:0):1;}
async function select(id){stopPolling();clearCheckCache();const request=++serial;pendingSubmit=null;const selected=await api('/settlements/'+id);if(request!==serial)return;settlement=selected;sessionStorage.setItem('settlementId',id);$('history').value=id;$('taskMenu').open=false;run='';column='';approval=null;generatedPage=checkPage=0;const requested=Number(location.hash.slice(1));await showStep(requested>=1&&requested<=maxStep()?requested:settlement.step);poll();}
async function showStep(next){if(next>1&&!settlement)return;if(next===2&&['load_uploaded','generating'].includes(settlement.phase))return;if(next>=4&&!['checked','approved','rejected'].includes(settlement.phase))return;if(next===5&&!['approved','rejected'].includes(settlement.phase))return;++detailToken;step=next;location.hash=String(next);for(let i=1;i<=5;i++)$('stage'+i).hidden=i!==next;document.querySelectorAll('[data-step]').forEach(b=>{b.removeAttribute('aria-current');if(Number(b.dataset.step)===next)b.setAttribute('aria-current','step');b.dataset.complete=String(Boolean(settlement&&Number(b.dataset.step)<settlement.step));b.disabled=Number(b.dataset.step)>maxStep();});$('month').disabled=Boolean(settlement);if(settlement)$('month').value=settlement.month;$('workflowState').textContent=settlement?phaseNames[settlement.phase]:'生成报表 · 核对';$('error').hidden=true;if(next===1)renderPrep();if(next===2)await renderGenerated();if(next===3)await renderChecks();if(next===4)await renderApproval();if(next===5)renderDone();}
function fileState(){const file=$('load').files[0];const ready=Boolean(settlement&&!['load_uploaded','generating','failed','interrupted'].includes(settlement.phase));$('loadCard').classList.toggle('is-selected',Boolean(file||settlement));$('loadCard').classList.toggle('is-ready',ready);$('loadMeta').textContent=settlement?settlement.load_name:file?file.name:'上传包含「汇总」页签的 .xlsx 工作簿';$('loadState').textContent=settlement?(ready?'已生成':phaseNames[settlement.phase]):file?'已选择':'待上传';}
function renderPrep(){fileState();if(!settlement)return;$('month').value=settlement.month;$('annual').value=settlement.conditions.annual_reference_price;$('monthly').value=settlement.conditions.monthly_reference_price;$('spot').textContent=settlement.spot_reference_price||'待生成';$('prepare').querySelectorAll('input,button').forEach(n=>n.disabled=true);const busy=['load_uploaded','generating','checking','failed','interrupted'].includes(settlement.phase);$('progress').hidden=!busy;const progress=(settlement.progress?.message||'').replace(/^load (\d+)$/,'已读取 $1 条负荷记录');$('progress').textContent=[phaseNames[settlement.phase],progress,settlement.error].filter(Boolean).join(' · ');$('retry').hidden=!['failed','interrupted'].includes(settlement.phase)||Boolean(settlement.current_task_id);}
let polling;
function stopPolling(){
  clearTimeout(timer);
  polling?.abort();
  polling=null;
}
function poll(){
  stopPolling();
  if(!settlement||!['generating','checking','load_uploaded'].includes(settlement.phase))return;
  const id=settlement.id, controller=new AbortController();
  const {signal}=controller;
  polling=controller;
  timer=setTimeout(async()=>{
    try{
      const path='/settlements/'+id;
      const data=await api(path+'/progress',{signal});
      if(signal.aborted||settlement?.id!==id)return;
      if(settlement.phase!==data.phase||settlement.current_task_id!==data.current_task_id){
        const full=await api(path,{signal});
        if(signal.aborted||settlement?.id!==id)return;
        settlement=full;
        await showStep(full.step);
        if(!signal.aborted)await history();
      }else{
        Object.assign(settlement,data);
        if(step===1)renderPrep();
        else if(step===3)$('checking').textContent=phaseNames[data.phase]+' · '+(data.progress?.message||'');
      }
    }catch(e){if(!signal.aborted)error(e);}
    if(!signal.aborted)poll();
  },1400);
}
async function renderGenerated(){const request=++serial;const params=new URLSearchParams({search:$('generatedSearch').value,subject_type:$('generatedType').value,offset:generatedPage*generatedSize,limit:generatedSize,compact:true});clearTimeout(generatedTimer);
let data;
try{data=await generatedData(base()+'/generated?'+params);}
catch(e){if(e.name==='AbortError'||request!==serial||step!==2)return;throw e;}
if(request!==serial||step!==2)return;$('generatedStats').replaceChildren(...[['主体数',data.stats.subjects],['字段数',data.stats.fields],['已生成单元格',data.stats.available],['暂未计算单元格',data.stats.unavailable],['数据异常主体',data.stats.anomalous_subjects]].map(([caption,n])=>{const d=el('div',null,'stat');d.append(el('strong',n),el('span',caption));return d;}));$('spot').textContent=value(data.spot_reference_price);$('generatedScope').textContent='当前筛选 '+data.total+' 个主体';$('generatedExport').href='/api'+base()+'/exports/generated';const headers=data.columns.map(r=>{const d=el('div');d.append(el('strong',r.column+' · '+r.name),el('small',r.unit));return d;});const rows=data.items.map((s,index)=>data.columns.map(r=>{const cell=s.cells[r.column],b=button(cell.display_value,async()=>{
  const token=++detailToken;
  const detailParams=new URLSearchParams(params);
  detailParams.delete('compact');
  detailParams.set('offset',Number(params.get('offset'))+index);
  detailParams.set('limit',1);
  const full=await generatedData(base()+'/generated?'+detailParams);
  if(step!==2||request!==serial||token!==detailToken||$('detail').open)return;
  const c=full.items[0].cells[r.column];
  showDetail(r.column+' · '+r.name,[el('p',s.name+' · '+s.code),el('p','生成值：'+c.display_value+(c.unit?' '+c.unit:'')),el('p',c.reason||'根据本次负荷快照及任务参数生成'),el('p','缺少输入：'+(c.dependencies.join('、')||'无')),textPart('来源位置与证据',JSON.stringify(c.evidence,null,2)),textPart('计算公式',c.formula),el('p','规则版本：'+c.rule_version)]);});b.className='cell'+(cell.value_text==null?' missing':'');return b;}));const grid=table(headers,rows,'generated-table');for(const tr of grid.querySelectorAll('tr')){tr.children[1].classList.add('fixed-code');tr.children[2].classList.add('fixed-name');}
  $('generatedGrid').replaceChildren(grid);
  $('generatedGrid').scrollTop=0;
  pager('generatedPager',generatedPage,generatedSize,data.total,(p,size)=>{
    generatedPage=p;generatedSize=size;return renderGenerated();
  });
}
async function renderChecks() {
  if (!settlement) return;
  const pending = ['checking','failed','interrupted'].includes(settlement.phase);
  $('checkMeta').textContent = settlement.month+' · 负荷表：'+settlement.load_name+' · 年度参考价 '+settlement.conditions.annual_reference_price+' · 月度参考价 '+settlement.conditions.monthly_reference_price+' · 规则 '+settlement.rule_version;
  $('checkSummary').textContent = settlement.current_task_id ? '原负荷数据与颗粒度报表完整核对，按同一轮结果展示。' : '上传颗粒度报表，结合原负荷数据完整核对。';
  $('checking').textContent = pending ? [phaseNames[settlement.phase],settlement.progress?.message,settlement.error].filter(Boolean).join(' · ') : '';
  $('checkButton').disabled = settlement.phase === 'checking';
  $('toApproval').disabled = !['checked','approved','rejected'].includes(settlement.phase);
  $('checkResults').hidden = !settlement.current_task_id || pending;
  if (!settlement.current_task_id || pending) { $('reportUpload').open = true; return; }
  $('reportUpload').open = false;
  $('run').replaceChildren(...settlement.runs.map(r=>new Option('第 '+r.number+' 轮 · '+time(r.created_at),r.task_id)));
  $('run').value = run || settlement.current_task_id;
  await renderCheckView();
}
async function renderCheckView(paging=false) {
  clearTimeout(checkSearchTimer);
  if(!settlement?.current_task_id) return;
  const request=++serial;
  const subjectView=view==='subjects';
  const query=fieldQuery();
  const params=new URLSearchParams({
    run:run||settlement.current_task_id, search:subjectView?$('checkSearch').value:'',
    subject_type:$('checkType').value, differences_only:subjectView,
    offset:subjectView?checkPage*checkSize:0, limit:subjectView?checkSize:10, column:subjectView?column:'', compact:true
  });
  const path=base()+'/checks/'+view+'?'+params;
  document.querySelectorAll('[data-view]').forEach(b=>b.setAttribute('aria-selected',String(b.dataset.view===view)));
  $('subjectFilters').hidden=!subjectView;
  $('fieldSearch').hidden=subjectView;
  $('subjectOnly').hidden=!subjectView;
  $('subjectFooter').hidden=!subjectView;
  $('totalsHint').hidden=view!=='totals';
  $('fieldTools').hidden=view!=='fields';
  $('checkPager').hidden=!subjectView;
  $('error').hidden=true;
  // Keep the wide matrix in place while paging so the current columns stay in view.
  if(!paging&&!checkRequests.has(path)) $('checkGrid').replaceChildren(el('p','正在加载核对结果…','muted'));
  $('checkGrid').setAttribute('aria-busy','true');
  let data,limits;
  try {
    [data,limits]=await Promise.all([checkData(path),view==='fields'?loadFieldLimits():Promise.resolve(null)]);
  } catch(e) {
    if(request===serial&&step===3) {
      $('checkGrid').removeAttribute('aria-busy');
      $('checkGrid').replaceChildren(button('加载失败，点击重试',renderCheckView));
      throw e;
    }
    return;
  }
  if (request!==serial||step!==3) return;
  if(limits) fieldLimits=limits.fields;
  if (view==='subjects') data.scope.subjects=data.total;
  checkContext(data);
  $('checkExport').href='/api'+base()+'/exports/checks?run='+data.task_id;
  $('checkScope').textContent=data.month+' · 第 '+data.run+' 轮 · '+data.scope.subject_type+' · 当前范围 '+data.scope.subjects+' 个主体'+(data.scope.differences_only?' · 仅不一致主体':'')+' · '+data.files.map(f=>f.role+'：'+f.name).join('；');
  $('subjectSets').textContent='仅报表存在 '+data.subject_sets.report_only.length+' 个主体：'+(data.subject_sets.report_only.join('、')||'无')+'\n仅负荷存在 '+data.subject_sets.load_only.length+' 个主体：'+(data.subject_sets.load_only.join('、')||'无')+(Object.keys(data.duplicate_codes).length?'\n报表存在重复编码：'+JSON.stringify(data.duplicate_codes):'');
  const scopeNotes=[];
  if (subjectView&&column) scopeNotes.push('字段：'+column);
  $('columnScope').textContent=scopeNotes.join(' · ');
  $('clearColumn').hidden=!subjectView||!column;
  document.querySelectorAll('[data-view]').forEach(b=>b.setAttribute('aria-selected',String(b.dataset.view===view)));
  let grid;
  if (view==='totals') {
    // Totals always aggregate the whole scope, so the field search only hides rows.
    const items=data.items.filter(r=>fieldMatch(r,query));
    $('fieldScope').textContent=query?'当前显示 '+items.length+' / '+data.items.length+' 项合计':'';
    grid=totalsTable({...data,items},data.items.length);
  } else if (view==='fields') {
    $('fieldScope').textContent='';
    grid=fieldsTable(data);
  } else {
    $('fieldScope').textContent='';
    grid=subjectsTable(data,data.columns);
  }
  $('checkGrid').classList.toggle('is-totals',view==='totals');
  $('checkGrid').classList.toggle('is-fields',view==='fields');
  $('checkGrid').classList.toggle('is-subjects',view==='subjects');
  $('checkGrid').replaceChildren(grid);
  $('checkGrid').removeAttribute('aria-busy');
  $('checkPager').hidden=view!=='subjects';
  if (view==='subjects') {
    $('checkGrid').scrollTop=0;
    pager('checkPager',checkPage,checkSize,data.total,(p,size)=>{
      checkPage=p;checkSize=size;return renderCheckView(true);
    },'个不一致主体');
  }
}
async function drill(c){column=c;view='subjects';checkPage=0;await renderCheckView();}
function checkContext(data) {
  $('checkSummary').textContent=data.month+' · 第 '+data.run+' 轮 · '+data.scope.subject_type+' · '+data.scope.subjects+' 个主体';
  const reportOnly=data.subject_sets.report_only.length,loadOnly=data.subject_sets.load_only.length;
  const different=reportOnly+loadOnly+Object.keys(data.duplicate_codes).length>0;
  $('subjectSetSummary').textContent=different?'主体范围差异（报表独有 '+reportOnly+' / 负荷独有 '+loadOnly+'）':'主体范围一致';
  $('subjectSetDetails').classList.toggle('has-differences',different);
  if ($('subjectSetDetails').dataset.task!==data.task_id) {
    $('subjectSetDetails').open=different;
    $('subjectSetDetails').dataset.task=data.task_id;
  }
}
async function checkDetail(r,tid,subject){const token=serial,detail=++detailToken;const data=await api('/tasks/'+tid+'/results/'+r.id+'?include_algorithm=true&include_review=true');if(token!==serial||detail!==detailToken||step!==3||$('detail').open)return;showDetail(r.column+' · '+data.rule.name,[...(subject?[el('p',subject.name+' · '+subject.code+' · '+(subject.subject_type||'未分类'))]:[]),el('p','原报表值：'+value(r.display.reported)+'\n核算值：'+value(r.display.calculated)+'\n差额（原值−核算值）：'+value(r.display.difference)),el('p','机器结论：'+r.display_status+' · '+r.verification_method),el('p',r.reason),el('p','人工审批：'+data.approval),...((data.paragraphs||[]).map(p=>el('p',typeof p==='string'?p:JSON.stringify(p)))),textPart('来源与计算证据',JSON.stringify(data.result.evidence,null,2)),textPart('计算公式',data.result.evidence.executed_formula||data.rule.formula),el('p',data.source_ref||'')]);}
async function renderApproval() {
  const request=++serial;
  approval=null;
  $('submitApproval').disabled=true;
  const current=await api(base()+'/type-approvals');
  if(request!==serial||step!==4||current.task_id!==settlement?.current_task_id)return;
  approval=current;
  $('approvalMeta').textContent = settlement.month+' · 第 '+approval.run+' 轮 · 审批覆盖各类型全部主体与字段';
  $('approvalIssues').hidden = !approval.issues.length;
  $('approvalIssues').textContent = approval.issues.join('；');
  $('approvalCards').replaceChildren(...approval.cards.map(c => {
    const card = el('article',null,'approval-card');
    const header = el('div',null,'approval-card-header');
    header.append(el('h3',c.subject_type+'汇总'),el('span',c.fields+' 个字段'));
    card.append(header);
    if (!c.subjects) { card.append(el('div','无主体，无需审批','empty-type')); return card; }
    const stats = el('div',null,'approval-metrics');
    for (const [caption,amount] of [['主体数',c.subjects],['不一致主体',c.inconsistent_subjects],['不一致单元格',c.inconsistent_cells]]) {
      const stat = el('div',null,'approval-metric');
      stat.append(el('strong',amount),el('span',caption)); stats.append(stat);
    }
    card.append(stats,table(['汇总指标','原表值','核算值'],c.totals.map(t => {
      const title = el('span',t.column==='BO'?'购电费（元）':'总结算电量（MWh）');
      if (t.reason) title.append(el('small',t.reason));
      return [title,t.reported,t.calculated];
    })));
    if (c.unavailable) card.append(el('p',c.unavailable+' 项尚无法核算，具体原因请查看明细。','approval-note'));
    card.append(button('查看核对明细 →',async()=>{$('checkType').value=c.subject_type;view='subjects';run='';column='';checkPage=0;await showStep(3);}));
    const options = el('div',null,'decision');
    for (const d of ['通过','不通过']) {
      const label=el('label'), input=el('input');
      input.type='radio'; input.name=c.subject_type; input.value=d;
      input.checked=approval.approval?.decisions[c.subject_type]===d;
      input.disabled=Boolean(approval.approval);
      label.append(input,el('span',d)); options.append(label);
    }
    card.append(options); return card;
  }));
  $('submitApproval').disabled=Boolean(approval.approval)||Boolean(approval.issues.length);
}
function renderDone() {
  const a=settlement.approvals.find(a=>a.task_id===settlement.current_task_id);
  if (!a) return;
  const rejected=Object.entries(a.decisions).filter(([k,d])=>d==='不通过').map(([k])=>k);
  $('doneTitle').textContent=rejected.length?'审批已完成，存在不通过分类':'审批完成';
  $('doneHint').textContent=rejected.length?'不通过类型：'+rejected.join('、'):'全部实际存在类型均已通过。';
  $('doneRecords').replaceChildren(...Object.entries(a.decisions).map(([kind,decision]) => {
    const record=el('div',null,'record'),heading=el('div',null,'record-heading');
    heading.append(el('strong',kind),el('span',decision,decision==='不通过'?'rejected':''));
    record.append(heading,el('small',time(a.created_at)),el('small','操作人 '+a.operator));
    return record;
  }));
  $('doneDownload').href='/api/settlements/'+settlement.id+'/exports/checks?run='+encodeURIComponent(a.task_id);
}
bind('prepare',async e=>{e.preventDefault();$('generate').disabled=true;try{const form=new FormData();form.append('month',$('month').value);form.append('load',$('load').files[0]);form.append('conditions',JSON.stringify({annual_reference_price:$('annual').value,monthly_reference_price:$('monthly').value}));const data=await api('/settlements',{method:'POST',body:form});await select(data.settlement_id);await history();}finally{if(!settlement)$('generate').disabled=false;}},'submit');
bind('reportForm',async e=>{e.preventDefault();const owner=settlement.id;$('checkButton').disabled=true;try{const form=new FormData();form.append('report',$('report').files[0]);await api(base()+'/reports',{method:'POST',body:form});if(settlement?.id!==owner)return;run='';await select(owner);}finally{$('checkButton').disabled=settlement?.phase==='checking';}},'submit');
let previewing=false;
bind('submitApproval',async()=>{
if(!approval||previewing)return;
previewing=true;
const token=serial;
try{const decisions={};for(const c of approval.cards){if(c.subjects){const input=document.querySelector('input[name="'+c.subject_type+'"]:checked');if(!input)throw new Error('请选择'+c.subject_type+'的审批决定');decisions[c.subject_type]=input.value;}}const payload={task_id:approval.task_id,snapshot:approval.snapshot,decisions};const preview=await api(base()+'/type-approvals/preview',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});if(token!==serial||step!==4||payload.task_id!==settlement?.current_task_id)return;pendingSubmit={...payload,request_id:crypto.randomUUID()};$('confirmText').textContent=preview.confirmation+'，确认提交？';$('confirm').showModal();}finally{previewing=false;}});
bind('confirmSubmit',async()=>{const owner=settlement.id;if(!pendingSubmit||pendingSubmit.task_id!==settlement.current_task_id)return;$('confirmSubmit').disabled=true;try{await api(base()+'/type-approvals',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(pendingSubmit)});$('confirm').close();pendingSubmit=null;if(settlement?.id!==owner)return;const saved=await api(base());if(settlement?.id!==owner)return;settlement=saved;await showStep(5);await history();}catch(e){$('confirm').close();throw e;}finally{$('confirmSubmit').disabled=false;}});
bind('cancelConfirm',()=>$('confirm').close());bind('closeDetail',()=>$('detail').close());bind('new',reset);bind('restart',reset);bind('refresh',async()=>{await history();if(settlement)await select(settlement.id);});bind('history',()=>{$('history').value?select($('history').value):reset();},'change');bind('retry',async()=>{await api(base()+'/generate',{method:'POST'});await select(settlement.id);});bind('toApproval',()=>showStep(4));bind('run',()=>{run=$('run').value;checkPage=0;return renderCheckView();},'change');bind('clearColumn',()=>{column='';checkPage=0;return renderCheckView();});
bind('load',fileState,'change');
bind('report',()=>{const file=$('report').files[0];$('reportMeta').textContent=file?file.name:'上传真实报表，与已保存的负荷数据重新完整核算';$('reportCard').classList.toggle('is-selected',Boolean(file));},'change');
bind('generatedSearch',scheduleGenerated,'input');
bind('generatedSearch',()=>{composing=true;cancelGenerated();++serial;},'compositionstart');
bind('generatedSearch',()=>{composing=false;scheduleGenerated();},'compositionend');
bind('generatedType',()=>{generatedPage=0;return renderGenerated();},'change');
for(const id of ['checkSearch','checkType'])bind(id,()=>{checkPage=0;return id==='checkSearch'?scheduleCheckSearch():renderCheckView();},id==='checkSearch'?'input':'change');
bind('fieldSearch',()=>{if(view==='subjects')return;checkPage=0;return renderCheckView();},'input');
document.querySelectorAll('[data-step],[data-go]').forEach(b=>b.addEventListener('click',()=>showStep(Number(b.dataset.step||b.dataset.go)).catch(error)));document.querySelectorAll('[data-view]').forEach(b=>b.addEventListener('click',()=>{view=b.dataset.view;column='';checkPage=0;renderCheckView().catch(error);}));
(async()=>{await history();const id=sessionStorage.getItem('settlementId');if(id)await select(id);else await showStep(1);})().catch(error);
