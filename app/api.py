from pathlib import Path
from uuid import UUID
from decimal import Decimal
from urllib.parse import quote
from fastapi import APIRouter, UploadFile, File, Form, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import select, func
from sqlalchemy.orm import Session
from app.services.jobs import create_task, enqueue
from app.storage.models import Task, SourceFile, Subject, Interval, Result, Review, SettlementRun, TypeApproval
from app.services.workbench import Scope, STATES, grid_page, overview, task_catalog
from app.services.approvals import approval_state, REVIEWABLE_STATUSES
from app.services.result_status import STATUSES, display_status, final_status, status_sources, verification_method, machine_status, result_evidence, normalized_coverage
from app.config import settings
from fastapi.responses import FileResponse, StreamingResponse

router=APIRouter(prefix='/api')

# The workbook offered for download is the v2 development spec, which is also the
# authority for the calculation now applied at runtime.
RULE_DOWNLOAD = Path(__file__).with_name('rules') / '最小颗粒度报表计算规则说明表.xlsx'
RULE_DOWNLOAD_SHEET = '字段计算规则'

@router.get('/rules/download')
def download_rules():
    path = RULE_DOWNLOAD
    return FileResponse(path, filename=path.name, headers={'Cache-Control': 'no-store'},
                        media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')


@router.get('/tasks/{tid}/overview')
def task_overview(tid: str, request: Request):
    with Session(request.app.state.engine) as session:
        task = task_or_404(session, tid)
        if task.phase != 'completed':
            raise HTTPException(409, '任务尚未完成')
        try:return overview(session, tid, task.month)
        except ValueError as e:raise HTTPException(409,str(e))


@router.get('/tasks/{tid}/grid')
def result_grid(tid: str, request: Request, scope: Scope = 'all', status: str = '',
                fields: str = 'active', search: str = '', offset: int = Query(0, ge=0),
                limit: int = Query(10, ge=1, le=100), pending: bool = False):
    if status and status not in (*STATUSES, *STATES):
        raise HTTPException(422, '未知的核验结论')
    with Session(request.app.state.engine) as session:
        if task_or_404(session, tid).phase != 'completed':
            raise HTTPException(409, '任务尚未完成')
        try:return grid_page(session, tid, scope, status, fields, search.strip(), offset, limit, pending)
        except ValueError as e:raise HTTPException(409,str(e))

@router.get('/ai/status')
def ai_status():
    from app.services.explanations import model_status
    return model_status()

@router.get('/tasks/{tid}/export')
def export_task(tid:str,request:Request):
    from app.services.exporter import export
    with Session(request.app.state.engine) as s: task_or_404(s,tid)
    from app.services.downloads import download
    try: return download(lambda output: export(request.app.state.engine,tid,output=output)[0])
    except ValueError as e: raise HTTPException(409,str(e))


class ApprovedReportResponse(StreamingResponse):
    """Release the export transaction on success, failure, or client disconnect."""
    def __init__(self, engine, tid):
        from app.services.exporter import approved_report
        self.export_context = approved_report(engine, tid)
        name, stream = self.export_context.__enter__()
        try:
            def chunks():
                while chunk := stream.read(1024 * 1024):
                    yield chunk
            super().__init__(chunks(), media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                             headers={'Content-Disposition': "attachment; filename*=UTF-8''" + quote('审批通过_' + name),
                                      'Cache-Control':'no-store, max-age=0', 'Pragma':'no-cache'})
        except BaseException:
            self.export_context.__exit__(None, None, None)
            raise

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            self.export_context.__exit__(None, None, None)


@router.get('/tasks/{tid}/export/final')
def export_final(tid: str, request: Request):
    with Session(request.app.state.engine) as session:
        task_or_404(session, tid)
    try:
        return ApprovedReportResponse(request.app.state.engine, tid)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
def task_or_404(s,tid):
    t=s.get(Task,tid)
    if not t: raise HTTPException(404,'任务不存在')
    return t

def dump(model):
    data = {col.name:str(getattr(model,col.name)) if isinstance(getattr(model,col.name),Decimal) else getattr(model,col.name) for col in model.__table__.columns}
    if isinstance(model, Task):
        data['coverage'] = normalized_coverage(model.coverage)
    return data


def dump_result(result):
    return {**dump(result), 'status': machine_status(result.status),
            'evidence': result_evidence(result.status, result.evidence),
            'display_status': display_status(result.status),
            'verification_method': verification_method(result.check_type, result.evidence),
            'difference':result.evidence.get('difference_text',str(result.difference) if result.difference is not None else None),
            'level':result.evidence.get('level'), 'candidate':result.evidence.get('candidate')}

@router.post('/tasks',status_code=201)
def upload(request: Request, month: str = Form(...), report: UploadFile = File(...),
           load: UploadFile = File(...), conditions: str = Form('{}'),
           adjustment_version: str = Form('', max_length=200)):
    import json
    try: tid=create_task(request.app.state.engine,month,adjustment_version,{k:(f.filename,f.file) for k,f in [('report',report),('load',load)]},json.loads(conditions))
    except (ValueError,KeyError,ArithmeticError,TypeError) as e: raise HTTPException(422,str(e))
    return {'task_id':tid,'phase':'queued'}

@router.get('/tasks')
def tasks(request:Request):
    with Session(request.app.state.engine) as s:
        return [dump(t) for t in s.scalars(select(Task).where(Task.id.not_in(select(SettlementRun.task_id))).order_by(Task.created_at.desc()).limit(50))]

@router.get('/tasks/{tid}')
def get_task(tid:str,request:Request,include_diagnostics:bool=True):
    with Session(request.app.state.engine) as s:
        t=task_or_404(s,tid); out=dump(t)
        out['files']=[{k:v for k,v in dump(f).items() if k!='path'} for f in s.scalars(select(SourceFile).where(SourceFile.task_id==tid))]
        diagnostic=settings.data_dir/tid/'diagnostics.json'
        if include_diagnostics and diagnostic.exists():
            import json
            out['diagnostics']=json.loads(diagnostic.read_text(encoding='utf-8'))
        return out

@router.post('/tasks/{tid}/start',status_code=202)
def start(tid:str,request:Request):
    with Session(request.app.state.engine) as s:
        t=task_or_404(s,tid)
        if t.phase not in ('queued','failed','interrupted'): raise HTTPException(409,'此任务已执行或正在执行')
    enqueue(request.app.state.engine,tid)
    return {'task_id':tid,'phase':'scheduled'}

@router.get('/tasks/{tid}/subjects')
def subjects(tid:str,request:Request,offset:int=Query(0,ge=0),limit:int=Query(20,ge=1,le=100),code:str='',rule:str='',status:str=''):
    with Session(request.app.state.engine) as s:
        t=task_or_404(s,tid)
        query=select(Subject).where(Subject.task_id==tid)
        if code: query=query.where(Subject.code.contains(code,autoescape=True))
        if rule or status:
            matching=select(Result.row).where(Result.task_id==tid)
            if rule: matching=matching.where(Result.rule_id==rule)
            if status: matching=matching.where(Result.status.in_(status_sources(status)))
            query=query.where(Subject.row.in_(matching))
        records=s.scalars(query.order_by(Subject.row).offset(offset).limit(limit)).all()
        return {'items':[dump(x) for x in records], 'total':s.scalar(select(func.count()).select_from(query.subquery())), 'coverage':normalized_coverage(t.coverage)}

@router.get('/tasks/{tid}/results')
def results(tid:str,request:Request,offset:int=Query(0,ge=0),limit:int=Query(100,ge=1,le=500),code:str='',rule:str='',status:str='',row:int|None=None,sheet:str=''):
    if status and status not in (*STATUSES, *STATES):
        raise HTTPException(422, '未知的核验结论')
    with Session(request.app.state.engine) as s:
        t=task_or_404(s,tid)
        if t.phase!='completed': raise HTTPException(409,'结果尚未完整提交')
        q=select(Result).where(Result.task_id==tid)
        if code: q=q.where(Result.code.contains(code,autoescape=True))
        if rule: q=q.where(Result.rule_id==rule)
        if status: q=q.where(Result.status.in_(status_sources(status)))
        if row is not None: q=q.where(Result.row==row)
        if sheet: q=q.where(Result.sheet==sheet)
        return {'total':s.scalar(select(func.count()).select_from(q.subquery())), 'items':[dump_result(r) for r in s.scalars(q.order_by(Result.row,Result.rule_id,Result.check_type).offset(offset).limit(limit))]}

def result_files(session, tid):
    sources = session.scalars(select(SourceFile).where(SourceFile.task_id == tid))
    return {source.role: {'name':source.name, 'path':source.path} for source in sources}

@router.get('/tasks/{tid}/results/{rid}')
def detail(tid:str,rid:int,request:Request,include_review:bool=False,include_algorithm:bool=False):
    with Session(request.app.state.engine) as s:
        task_or_404(s,tid); r=s.get(Result,rid)
        if not r or r.task_id!=tid: raise HTTPException(404,'结果不属于该任务')
        try:rules=task_catalog(tid)
        except ValueError as e:raise HTTPException(409,str(e))
        reviews = s.scalars(select(Review).where(Review.task_id==tid, Review.result_id==rid).order_by(Review.id)).all()
        data = {'result':dump_result(r),'rule':next(x for x in rules['rules'] if x['id']==r.rule_id),
                'reviews':[dump(v) for v in reviews], 'approval':approval_state(r.status, reviews)}
        batch = s.get(TypeApproval,tid)
        if batch:
            subject = s.scalar(select(Subject).where(Subject.task_id==tid,Subject.sheet==r.sheet,Subject.row==r.row))
            data['type_approval'] = dump(batch)
            data['approval'] = batch.decisions.get(subject.cells.get('D',{}).get('value'),data['approval']) if subject else data['approval']
        decision = data['approval'] if data['approval'] in ('通过', '不通过') else None
        data['result']['final_status'] = final_status(r.status, decision)
        files = result_files(s, tid) if include_review else None
    if include_review:
        from app.services.explanation_evidence import build_review
        data['paragraphs'] = build_review(data['result'], data['rule'], files)['paragraphs']
    if include_review or include_algorithm:
        from app.services.algorithm_reference import algorithm_reference
        from app.services.spec_source import citation
        data['algorithm_reference'] = algorithm_reference(data['rule'])
        data['source_ref'] = citation(data['rule'])
    return data

@router.post('/tasks/{tid}/results/{rid}/explain')
def explain_result(tid:str,rid:int,request:Request,use_model:bool=False):
    from app.services.explanations import explain
    data=detail(tid,rid,request)
    with Session(request.app.state.engine) as session:
        files = result_files(session, tid)
    return explain(data['result'],data['rule'],use_model,files=files)

@router.get('/tasks/{tid}/results/{rid}/evidence')
def evidence(tid:str,rid:int,request:Request,offset:int=Query(0,ge=0),limit:int=Query(20,ge=1,le=100)):
    with Session(request.app.state.engine) as s:
        t=task_or_404(s,tid); r=s.get(Result,rid)
        if not r or r.task_id!=tid: raise HTTPException(404,'结果不属于该任务')
        if r.evidence.get('role')!='load': return {'items':[],'total':0,'references':r.evidence}
        from app.services.load_store import page
        shared = page(s,t,r,offset,limit)
        if shared is not None: return shared
        query=select(Interval).where(Interval.task_id==tid,Interval.role=='load',Interval.settlement_day.startswith(t.month))
        if r.evidence.get('selection',{}).get('scope')!='all':query=query.where(Interval.code==r.code)
        return {'total':s.scalar(select(func.count()).select_from(query.subquery())), 'items':[dump(x) for x in s.scalars(query.order_by(Interval.row).offset(offset).limit(limit))]}

class ReviewInput(BaseModel):
    request_id:UUID
    result_id:int
    decision:str=Field(pattern='^(通过|不通过)$')
    comment:str=Field(default='',max_length=10000)
    voucher:dict=Field(default_factory=dict)


class BatchPreviewInput(BaseModel):
    group_ids: list[str] | None = Field(default=None, min_length=1, max_length=100000)
    result_ids: list[int] | None = Field(default=None, min_length=1, max_length=100000)


class BatchReviewInput(BaseModel):
    request_id: UUID
    result_ids: list[int] = Field(min_length=1, max_length=100000)
    snapshot: str = Field(pattern='^[a-f0-9]{64}$')
    decision: str = Field(pattern='^(通过|不通过)$')
    comment: str = Field(default='', max_length=10000)


@router.get('/tasks/{tid}/approval-groups')
def get_approval_groups(tid: str, request: Request):
    from app.services.batch_approvals import approval_groups
    with Session(request.app.state.engine) as session:
        if task_or_404(session, tid).phase != 'completed':
            raise HTTPException(409, '任务尚未完成，不能审批')
        try:return approval_groups(session, tid, task_catalog(tid))
        except ValueError as e:raise HTTPException(409,str(e))


@router.post('/tasks/{tid}/approval-batches/preview')
def preview_approval_batch(tid: str, body: BatchPreviewInput, request: Request):
    from app.services.batch_approvals import preview_batch
    with Session(request.app.state.engine) as session:
        if task_or_404(session, tid).phase != 'completed':
            raise HTTPException(409, '任务尚未完成，不能审批')
        try:
            return preview_batch(session, tid, body.group_ids, body.result_ids)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc


@router.get('/tasks/{tid}/subject-approvals')
def get_subject_approvals(tid: str, request: Request, sheet: str, row: int = Query(ge=1)):
    from app.services.batch_approvals import subject_items
    with Session(request.app.state.engine) as session:
        if task_or_404(session, tid).phase != 'completed':
            raise HTTPException(409, '任务尚未完成，不能审批')
        subject = session.scalar(select(Subject).where(
            Subject.task_id == tid, Subject.sheet == sheet, Subject.row == row))
        if subject is None:
            raise HTTPException(404, '主体行不存在')
        try:
            return subject_items(session, tid, sheet, row, task_catalog(tid))
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc


@router.get('/tasks/{tid}/type-approvals')
def get_type_approvals(tid: str, request: Request, subject_type: str = Query(min_length=1)):
    """按主体类型（售电公司/批发用户…）取本类型全部待审批项，供分类型批量审批。"""
    from app.services.batch_approvals import type_items
    with Session(request.app.state.engine) as session:
        if task_or_404(session, tid).phase != 'completed':
            raise HTTPException(409, '任务尚未完成，不能审批')
        try:
            return type_items(session, tid, subject_type, task_catalog(tid))
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc


@router.post('/tasks/{tid}/reviews/batch')
def save_review_batch(tid: str, body: BatchReviewInput, request: Request):
    from app.services.batch_approvals import save_batch
    with Session(request.app.state.engine) as session, session.begin():
        task = session.scalar(select(Task).where(Task.id == tid).with_for_update())
        if not task:
            raise HTTPException(404, '任务不存在')
        if session.get(SettlementRun, tid): raise HTTPException(409, '五步任务请使用类型整体审批')
        if task.phase != 'completed':
            raise HTTPException(409, '任务尚未完成，不能审批')
        try:
            return save_batch(session, task, body)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

@router.post('/tasks/{tid}/reviews')
def save_review(tid:str,body:ReviewInput,request:Request):
    with Session(request.app.state.engine) as s,s.begin():
        t=s.scalar(select(Task).where(Task.id==tid).with_for_update())
        if not t: raise HTTPException(404,'任务不存在')
        if s.get(SettlementRun, tid): raise HTTPException(409, '五步任务请使用类型整体审批')
        r=s.get(Result,body.result_id)
        if not r or r.task_id!=tid: raise HTTPException(404,'结果不属于该任务')
        existing=s.scalar(select(Review).where(Review.task_id==tid,Review.request_id==str(body.request_id)))
        if existing:
            if existing.result_id!=body.result_id or existing.comment!=body.comment or existing.decision!=body.decision or existing.voucher!=body.voucher:
                raise HTTPException(409,'相同请求号的内容不同')
            return dump(existing)
        if t.phase != 'completed':
            raise HTTPException(409, '任务尚未完成，不能审批')
        if r.status not in REVIEWABLE_STATUSES:
            raise HTTPException(422, '此子检查无需人工审批')
        if body.voucher:
            required=('number','month','rules')
            if any(not body.voucher.get(k) for k in required) or body.voucher['month']!=t.month or r.rule_id not in body.voucher['rules']:
                raise HTTPException(422,'凭证须含编号、本任务月份及适用规则范围')
        v=Review(task_id=tid,result_id=body.result_id,request_id=str(body.request_id),decision=body.decision,comment=body.comment,voucher=body.voucher)
        s.add(v);s.flush();return dump(v)
