from uuid import UUID
import json
from fastapi import APIRouter, Request, UploadFile, File, Form, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.services import settlements as service
from app.storage.models import Settlement

router = APIRouter(prefix='/api/settlements')


@router.post('', status_code=201)
def create(request: Request, month: str = Form(...), load: UploadFile = File(...), conditions: str = Form('{}')):
    try:
        sid = service.create(request.app.state.engine, month, load.filename or '', load.file, json.loads(conditions))
        return {'settlement_id': sid}
    except (ValueError, TypeError, ArithmeticError) as exc: raise HTTPException(422, str(exc))


@router.get('')
def list_settlements(request: Request):
    with Session(request.app.state.engine) as session, session.begin():
        return service.history(session)


@router.get('/{sid}')
def status(sid: str, request: Request):
    with Session(request.app.state.engine) as session, session.begin():
        return service.status(session, service.get(session,sid,True))


@router.get('/{sid}/progress')
def progress(sid: str, request: Request):
    from sqlalchemy.orm import load_only
    s = Settlement
    with Session(request.app.state.engine) as session, session.begin():
        item = session.scalar(select(s).where(s.id==sid).options(
            load_only(s.id,s.phase,s.current_task_id,s.progress,s.error)).with_for_update())
        if item is None: raise service.Conflict('流程任务不存在')
        service.sync(session,item)
        return dict(id=item.id,phase=item.phase,current_task_id=item.current_task_id,
                    progress=item.progress,error=item.error)


@router.post('/{sid}/generate', status_code=202)
def generate(sid: str, request: Request):
    service.start_generation(request.app.state.engine, sid)
    return {'scheduled': True}


@router.get('/{sid}/generated')
def generated(sid: str, request: Request, search: str = '', subject_type: str = '', offset: int = Query(0,ge=0), limit: int = Query(10,ge=1,le=100), compact: bool = False):
    with Session(request.app.state.engine) as session:
        return service.generated(session, service.get(session,sid), search,subject_type,offset,limit,compact)


@router.post('/{sid}/reports', status_code=202)
def report(sid: str, request: Request, report: UploadFile = File(...)):
    try: return {'task_id': service.add_report(request.app.state.engine,sid,report.filename or '',report.file)}
    except service.Conflict: raise
    except (ValueError,TypeError,ArithmeticError) as exc: raise HTTPException(422,str(exc))


@router.get('/{sid}/checks/{view}')
def checks(sid: str, view: str, request: Request, run: str | None = None, subject_type: str = '', search: str = '', differences_only: bool = False,
           offset: int = Query(0,ge=0), limit: int = Query(10,ge=1,le=100), column: str = '', field_search: str = '', compact: bool = False):
    if view not in ('totals','fields','subjects'): raise HTTPException(404,'未知视图')
    with Session(request.app.state.engine) as session:
        return service.views(session,service.get(session,sid),run,subject_type,search,differences_only,field_search,
                             view=view,offset=offset,limit=limit,column=column,compact=compact)


@router.get('/{sid}/type-approvals')
def approvals(sid: str, request: Request, run: str | None = None):
    with Session(request.app.state.engine) as session:
        return service.approval_cards(session,service.get(session,sid),run)


class DecisionInput(BaseModel):
    task_id: str
    snapshot: str = Field(pattern='^[a-f0-9]{64}$')
    decisions: dict[str,str]


class SubmitInput(DecisionInput):
    request_id: UUID


@router.post('/{sid}/type-approvals/preview')
def preview(sid: str, body: DecisionInput, request: Request):
    with Session(request.app.state.engine) as session:
        item = service.get(session,sid)
        if item.current_task_id != body.task_id: raise service.Conflict('核对轮次已改变，请刷新')
        data = service.approval_scope(session,item)
        expected = {c['subject_type'] for c in data['cards'] if c['subjects']}
        if data['issues']: raise service.Conflict('；'.join(data['issues']))
        if body.snapshot != data['snapshot']: raise service.Conflict('审批快照已过期，请刷新')
        if set(body.decisions) != expected or any(d not in ('通过','不通过') for d in body.decisions.values()):
            raise service.Conflict('请为全部实际存在类型选择通过或不通过')
        return {**data,'decisions':body.decisions,'confirmation':'；'.join(f'{k}：{v}' for k,v in body.decisions.items())}


@router.post('/{sid}/type-approvals')
def submit(sid: str, body: SubmitInput, request: Request):
    return service.save_approvals(request.app.state.engine,sid,body.task_id,body.snapshot,str(body.request_id),body.decisions)


@router.get('/{sid}/exports/{kind}')
def export(sid: str, kind: str, request: Request, run: str | None = None):
    if kind == 'approved-original':
        from app.api import ApprovedReportResponse
        with Session(request.app.state.engine) as session:
            item = service.get(session,sid)
            if item.phase != 'approved' or run and run != item.current_task_id: raise service.Conflict('当前轮次尚未全部审批通过')
            tid = item.current_task_id
        try: return ApprovedReportResponse(request.app.state.engine,tid)
        except ValueError as exc: raise service.Conflict(str(exc))
    from app.services.settlement_exports import export as build_export
    with Session(request.app.state.engine) as session:
        from app.services.downloads import download
        try: return download(lambda output: build_export(session,service.get(session,sid),kind,run,output=output))
        except ValueError as exc: raise service.Conflict(str(exc))
