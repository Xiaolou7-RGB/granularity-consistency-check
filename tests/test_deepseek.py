import json
import httpx
import pytest
from openpyxl import Workbook
from pydantic import SecretStr
from app.config import Settings,settings
from app.services.explanations import explain,cloud_context,deepseek_url,model_status

@pytest.fixture
def configured(monkeypatch):
    monkeypatch.setattr(settings,'ai_provider','deepseek')
    monkeypatch.setattr(settings,'deepseek_api_key',SecretStr('synthetic-secret'))
    monkeypatch.setattr(settings,'deepseek_model','deepseek-flash')
    monkeypatch.setattr(settings,'deepseek_base_url','https://api.deepseek.com')

def sample():
    result={'check_type':'source_sum','status':'存在差异','reported':'1','calculated':'2','difference':'1','unit':'元',
            'reason':'private-review-and-name','code':'private-code','task_id':'private-task',
            'evidence':{'target':'sheet1!I9','rule_source':'Sheet1!E10:H10','sheet':'汇总','role':'load',
                        'record_count':1488,'columns':['AA'],'code':'private-code','name':'private-company',
                        'path':'D:/private/file.xlsx','selection':{'code':'private-code'},'comment':'private-review'}}
    rule={'id':'R09','name':'日清电量','formula':'I=ROUND(SUM(实时电量),4)'}
    return result,rule

def test_deepseek_authenticated_request_and_minimum_context(configured):
    original,rule=sample()
    def handler(request):
        assert str(request.url)=='https://api.deepseek.com/chat/completions'
        assert request.headers['Authorization']=='Bearer synthetic-secret'
        payload=json.loads(request.content)
        assert payload['model']=='deepseek-flash' and payload['stream'] is False
        assert payload['thinking']=={'type':'disabled'}
        assert 'private-' not in request.content.decode()
        assert 'D:/' not in request.content.decode()
        assert 'sheet1!I9' in request.content.decode()
        return httpx.Response(200,json={'choices':[{'message':{'content':'{"step":1}'}}]})
    response=explain(original,rule,True,httpx.MockTransport(handler))
    assert response['model_used'] is True and response['provider']=='deepseek'
    assert 'private-code' not in response['text']
    assert response['ai_text']==response['review']['steps'][0]
    assert response['review']['sources'][0]['address']=='I9'
    assert original['status']=='存在差异'

def test_r30_review_names_the_exact_workbooks_and_proves_where_value_differs(configured,tmp_path):
    wb = Workbook()
    month = wb.active
    month.title = '规则月结'
    month['D24'],month['D26'] = 0.1,100.13
    logic = wb.create_sheet('逻辑表')
    logic['D2'],logic['D22'] = 1,0.1
    path = tmp_path/'private-settlement.xlsx'
    wb.save(path)
    wb.close()
    result = {
        'check_type':'market_recalculation','status':'存在差异','reported':'90.000','calculated':'100.13',
        'difference':'10.130000','unit':'元','reason':'',
        'evidence':{'role':'load','sheet':'汇总','target':'sheet1!AD7','rule_source':'Sheet1!E31:H31',
                    'columns':['Y','Z','AA','AB'],'ratio':'0.1','record_count':10,'selection':{'scope':'all'}},
    }
    rule = {'id':'R30','name':'整体现货电量电费','formula':'规则月结!D26=ROUND(SUM(M:M,N:N)*D24,2)'}
    files = {'report':{'name':'private-report.xlsx'},'load':{'name':'private-load.xlsx'},
             'settlement':{'name':path.name,'path':str(path)}}
    def handler(request):
        sent = request.content.decode()
        assert 'private-' not in sent and str(tmp_path) not in sent
        evidence = json.loads(json.loads(request.content)['messages'][1]['content'])['evidence']
        assert 'report_inputs' not in evidence
        assert any(item['sheet']=='规则月结' and item['address']=='D26' and item['value']=='100.13'
                   for item in evidence['inspected_locations'])
        return httpx.Response(200,json={'choices':[{'message':{'content':'{"step":1}'}}]})
    response = explain(result,rule,True,httpx.MockTransport(handler),files=files)
    review = response['review']
    assert review['values']['difference']=='10.13'
    assert '《private-settlement.xlsx》的「规则月结」页签 D26（整体现货电费）的保存值' in review['cause']
    refs = {(i['file'],i['sheet'],i['address']):i for i in review['sources']}
    assert refs[(path.name,'规则月结','D26')]['value']=='100.13'
    assert refs[('private-load.xlsx','汇总','AA:AA')]['field']=='实时电量'
    assert ('private-report.xlsx','sheet1','AD7') in refs
    assert response['model_used'] and 'report_inputs' not in response['text']

def test_fee_source_comparison_uses_file_names_and_one_monthly_total(configured):
    result,rule=sample()
    result.update(status='一致',reported='57289921.860000',calculated='57289921.86',difference='0E-25')
    result['evidence'].update(target='sheet1!O2',columns=['AR'],row_range=[169634,172561],
                              evidence_level='formula_cache_comparison')
    rule.update(id='R15',name='日前全电量电费')
    files={'load':{'name':'private-load.xlsx'},'report':{'name':'private-report.xlsx'}}
    def answer(request):
        assert 'private-' not in request.content.decode()
        return httpx.Response(200,json={'choices':[{'message':{'content':'{"step":2}'}}]})
    response=explain(result,rule,True,httpx.MockTransport(answer),files=files)
    assert response['ai_step']==2
    for text in (response['ai_text'],response['review']['cause']):
        assert '《private-load.xlsx》的「汇总」页签 AR169634:AR172561' in text
        assert '《private-report.xlsx》的「sheet1」页签 O2' in text
        assert '逐笔' not in text
    assert '1,488 条' in response['review']['cause']
    assert '合计' in response['ai_text']
    assert response['review']['paragraphs']==[response['review']['cause']]

def test_market_energy_reads_like_steps_for_the_reviewer():
    result,rule=sample()
    result.update(check_type='market_sum',reason='',unit='MWh')
    result['evidence'].update(target='sheet1!L2',columns=['AA','C'],
                              selection={'month':'2026-10','scope':'all'})
    rule.update(id='R12',name='全市场实时电量')
    files={'load':{'name':'负荷明细.xlsx'},'settlement':{'name':'当月结算.xlsx'}}
    review=explain(result,rule,files=files)['review']
    how, reference=review['paragraphs']
    assert '打开《负荷明细.xlsx》的「汇总」页签' in how
    assert 'D 列「日期」选出 2026-10' in how and '批发用户和售电公司' in how
    assert 'AA 列「实时电量」加起来' in how
    assert '《当月结算.xlsx》的「规则月结」页签 D36（全用电侧日清电量）' in reference

@pytest.mark.parametrize('content',['与 sheet1!O2 的缓存逐笔比对。','{"step":99}','{"step":true}','{"step":1,"说明":"任意文字"}'])
def test_ai_cannot_publish_filenames_or_arbitrary_actions(configured,content):
    result,rule=sample()
    transport=httpx.MockTransport(lambda request:httpx.Response(200,json={'choices':[{'message':{'content':content}}]}))
    response=explain(result,rule,True,transport)
    assert not response['model_used'] and 'ai_text' not in response
    assert response['review']['steps']

def test_numeric_subject_identifiers_are_redacted():
    result,rule=sample();result['reported']='00012345';result['calculated']='00012345';rule['id']='R02'
    assert '00012345' not in json.dumps(cloud_context(result,rule))

@pytest.mark.parametrize('status',[401,402,429,500,302])
def test_api_errors_fall_back_without_echoing_body(configured,status):
    result,rule=sample()
    response=explain(result,rule,True,httpx.MockTransport(lambda req:httpx.Response(status,text='sensitive-body synthetic-secret')))
    assert response['model_used'] is False
    assert response['fallback_reason']==f'DeepSeek HTTP {status}'
    assert 'sensitive-body' not in json.dumps(response)
    assert 'synthetic-secret' not in json.dumps(response)

def test_missing_key_and_malformed_response_fall_back(configured,monkeypatch):
    result,rule=sample()
    response=explain(result,rule,True,httpx.MockTransport(lambda req:httpx.Response(200,json={'choices':[]})))
    assert response['model_used'] is False
    monkeypatch.setattr(settings,'deepseek_api_key',SecretStr(''))
    def forbidden(request):raise AssertionError('No request without credentials')
    response=explain(result,rule,True,httpx.MockTransport(forbidden))
    assert response['model_used'] is False and model_status()['configured'] is False

def test_deepseek_timeout_uses_template(configured):
    result,rule=sample()
    def timeout(request):raise httpx.ReadTimeout('private-error')
    response=explain(result,rule,True,httpx.MockTransport(timeout))
    assert response['fallback_reason']=='ReadTimeout' and 'sheet1!I9' in response['text']

@pytest.mark.parametrize('url',['http://api.deepseek.com','https://api.deepseek.com.evil.example','https://example.com',
                              'https://api.deepseek.com/redirect','https://api.deepseek.com?key=secret'])
def test_only_official_destination_can_receive_key(url):
    with pytest.raises(ValueError):deepseek_url(url)

def test_status_and_settings_never_return_key(configured):
    assert 'synthetic-secret' not in json.dumps(model_status())
    s=Settings(_env_file=None,deepseek_api_key='synthetic-secret')
    assert 'deepseek_api_key' not in s.model_dump() and 'synthetic-secret' not in repr(s)
