from decimal import Decimal
import httpx
import pytest
from app.services.explanations import explain,loopback_url
from app.config import settings
from app.ingest.excel import Cell
from tests.test_m2 import context

def test_parameter_reference_resolved_and_cache_not_trusted():
    c=context();c.parameters.update({'规则月结!D24':Cell('D24',Decimal('.1'),'.1','n','逻辑表!D22'),'逻辑表!D22':Cell('D22',Decimal('.1'),'.1','n')})
    assert c.param('规则月结',24)==Decimal('.1')
    c.parameters['规则月结!D24']=Cell('D24',Decimal('.2'),'.2','n','逻辑表!D22')
    with pytest.raises(ValueError,match='冲突'):c.param('规则月结',24)
    c.parameters['规则月结!D24']=Cell('D24',Decimal('.1'),'.1','n','SUM(A:A)')
    with pytest.raises(ValueError,match='缓存'):c.param('规则月结',24)

@pytest.mark.parametrize('url',['https://example.com','http://192.168.1.2:11434','http://127.0.0.1.evil.example:11434'])
def test_remote_model_addresses_rejected(url):
    with pytest.raises(ValueError):loopback_url(url)

def test_model_timeout_uses_same_evidence_template(monkeypatch):
    monkeypatch.setattr(settings,'ai_provider','ollama')
    monkeypatch.setattr(settings,'ollama_model','test-local')
    def timeout(request):raise httpx.ReadTimeout('test timeout')
    r={'check_type':'source_sum','status':'存在差异','reported':'1','calculated':'2','difference':'1','unit':'元','reason':'test','evidence':{'target':'sheet1!I9','source':'汇总!AA'}}
    rule={'id':'R09','formula':'ROUND(SUM(...),4)'}
    result=explain(r,rule,True,httpx.MockTransport(timeout))
    assert result['model_used'] is False and result['fallback_reason']=='ReadTimeout'
    assert 'sheet1!I9' in result['text'] and '汇总!AA' in result['text']
