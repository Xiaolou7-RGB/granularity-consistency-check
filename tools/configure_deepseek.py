"""Inspect/configure DeepSeek without ever printing API keys."""
import os
import json
import argparse
import sys
import time
from pathlib import Path
from dotenv import dotenv_values,set_key

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))

def credential_candidates():
    result=[]
    for name,value in os.environ.items():
        if ('DEEP' in name.upper() or 'SEEK' in name.upper()) and value:
            result.append(('Process',name,value))
    if os.name=='nt':
        import winreg
        for label,hive,path in [('User',winreg.HKEY_CURRENT_USER,'Environment'),('Machine',winreg.HKEY_LOCAL_MACHINE,r'SYSTEM\CurrentControlSet\Control\Session Manager\Environment')]:
            try:
                with winreg.OpenKey(hive,path) as key:
                    for index in range(winreg.QueryInfoKey(key)[1]):
                        name,value,_=winreg.EnumValue(key,index)
                        if ('DEEP' in name.upper() or 'SEEK' in name.upper()) and value:
                            result.append((label,name,value))
            except OSError:
                pass
    return result

def configure(verify=False):
    candidates=credential_candidates()
    selected=next(((scope,value) for scope,name,value in candidates if name.upper()=='DEEPSEEK_API_KEY'),None)
    if selected is None:
        saved=dotenv_values(ROOT/'.env').get('DEEPSEEK_API_KEY')
        if saved:selected=('project .env',saved)
    if not selected:raise RuntimeError('未找到 DEEPSEEK_API_KEY；请在本机环境中配置，不要在聊天中粘贴密钥')
    scope,key=selected
    model='deepseek-flash';models=[]
    if verify:
        import httpx
        with httpx.Client(timeout=30,trust_env=False,follow_redirects=False) as client:
            response=client.get('https://api.deepseek.com/models',headers={'Authorization':'Bearer '+key})
            if response.status_code!=200:raise RuntimeError('DeepSeek models HTTP '+str(response.status_code))
            models=[m['id'] for m in response.json()['data']]
        model=next((m for m in ('deepseek-flash','deepseek-chat','deepseek-v4-pro','deepseek-reasoner') if m in models),'')
        if not model:raise RuntimeError('账户未列出支持的聊天模型，请核对官方模型列表')
    path=ROOT/'.env'
    for name,value in {'AI_PROVIDER':'deepseek','AI_TIMEOUT_SECONDS':'45','DEEPSEEK_BASE_URL':'https://api.deepseek.com',
                       'DEEPSEEK_MODEL':model,'DEEPSEEK_API_KEY':key}.items():
        set_key(path,name,value,quote_mode='always')
    record={'provider':'deepseek','credential_source':scope,'key_configured':True,'model':model,'available_models':models}
    if verify:
        from app.config import settings
        from app.services.explanations import explain
        from pydantic import SecretStr
        settings.ai_provider='deepseek';settings.deepseek_api_key=SecretStr(key);settings.deepseek_model=model
        # Connectivity smoke test uses synthetic data only.
        started=time.perf_counter()
        result=explain({'check_type':'in_report','status':'一致','reported':'3.00','calculated':'3.00','difference':'0',
                        'unit':'MWh','reason':'合成连通性测试','evidence':{'target':'sheet1!J2','report_inputs':['sheet1!H2','sheet1!I2']}},
                       {'id':'R10','name':'调整电量','formula':'J=H-I；本例 H=5、I=2，为合成测试数据'},True)
        record.update(model_used=result['model_used'],elapsed_seconds=round(time.perf_counter()-started,3))
        if not result['model_used']:raise RuntimeError('DeepSeek 说明测试回退：'+result.get('fallback_reason','unknown'))
        record['reply']=result['text'].split('\n\n固定核验依据：',1)[0]
        record['test_data']='synthetic only; no workbook data transmitted'
        report=ROOT/'reports'/'deepseek-connectivity.json';report.parent.mkdir(exist_ok=True)
        report.write_text(json.dumps(record,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(record,ensure_ascii=False))

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--configure',action='store_true');parser.add_argument('--verify',action='store_true')
    args=parser.parse_args()
    if args.configure or args.verify:
        try:configure(args.verify)
        except Exception as error:
            # Never emit httpx exceptions, response bodies, request headers or keys.
            message=str(error) if isinstance(error,RuntimeError) else type(error).__name__
            print(json.dumps({'configured':False,'error':message},ensure_ascii=False));raise SystemExit(1)
    else:
        print(json.dumps({'environment':[{'scope':scope,'name':name,'configured':bool(value)} for scope,name,value in credential_candidates()],
                         'project_configured':bool(dotenv_values(ROOT/'.env').get('DEEPSEEK_API_KEY'))},ensure_ascii=False))
