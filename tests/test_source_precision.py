"""Final comparison precision follows the uploaded report field."""
from decimal import Decimal as D
import pytest

from app.rules.numeric import decimal_places, report_cell_precision, report_cell_format
from app.rules.v2 import Computation, Reviewer, Value, calculate
from app.rules.catalog import load
from tests.test_sheet1_v2 import dataset, source, run


@pytest.mark.parametrize('value,places',[
    ('889.6',1),('1.2300',4),('-391.035',3),('0',0),('1E+3',0),('1E-4',4),
])
def test_source_decimal_places(value,places):
    assert decimal_places(D(value))==places


@pytest.mark.parametrize('kind,value,places',[
    ('n','397.575000',3),('n','0.00000000',0),('n','550.00',0),
    ('n','-1.2300',2),('n','1E-3',3),('n','1E+3',0),
    ('n',None,None),('e','#DIV/0!',None),('s','1.12345',None),
])
def test_precision_matches_this_cells_displayed_original(kind,value,places):
    assert report_cell_precision({'kind':kind,'value':value})==places


def test_precision_does_not_round_long_originals_to_decimal_context():
    from decimal import localcontext
    with localcontext() as ctx:
        ctx.prec=6
        assert report_cell_precision({'kind':'n','value':'0.1234567890123456789012345000'})==25


@pytest.mark.parametrize('amount,reported,expected,status,difference',[
    ('1184.31861','394.77','394.77','一致','0.00'),
    ('1184.31861','394.78','394.77','存在差异','0.01'),
    ('-1184.325','-394.78','-394.78','一致','0.00'),
])
def test_price_comparison_uses_rounded_output_not_raw_division(amount,reported,expected,status,difference):
    data=dataset([source(AC='3',AE=amount)],S=reported)
    r=run(data)['R19','independent']
    assert r['calculated']==expected
    assert r['status']==status and r['difference']==D(difference)
    assert D(r['evidence']['difference_text'])==D(difference)
    assert r['evidence']['output_precision']['places']==2
    assert r['evidence']['output_precision']['basis']=='report_cell_format'
    assert '最终核算值=ROUND(上述计算结果,2)' in r['evidence']['executed_formula']
    assert data[1]['0001'].pairs['AC']['amount']==D(amount)


def test_price_precision_changes_with_report_field_not_source_or_target_amount():
    a=run(dataset([source(AC='3',AE='1184.31861')],S='394.77'))['R19','independent']
    b=run(dataset([source(AC='3',AE='1184.31861')],S='394.773'))['R19','independent']
    assert a['calculated']=='394.77' and b['calculated']=='394.773'
    assert a['status']==b['status']=='一致'
    # Even a different API precision cannot break the original-cell agreement.
    c=run(dataset([source(AC='3',AE='1184.31861')],{'output_precision':{'S':3}},S='394.77'))['R19','independent']
    assert c['status']=='一致' and c['calculated']=='394.77'


def test_same_field_uses_each_subjects_own_precision():
    from copy import deepcopy
    s,a,d=dataset([source(AC='3',AE='1')],S='0')
    other=deepcopy(s[0]);other['row']=3;other['cells']['S']['value']='0.33';other['code']='0002'
    s.append(other);a['0002']=a['0001']
    rs,_=calculate('synthetic',s,a,{},[],None,d)
    r=next(r for r in rs if r['row']==2 and r['rule_id']=='R19')
    second=next(r for r in rs if r['row']==3 and r['rule_id']=='R19')
    assert r['calculated']=='0' and r['status']=='一致'
    assert second['calculated']=='0.33' and second['status']=='一致'


def test_x3_screenshot_uses_three_places_despite_raw_zero_padding():
    data=dataset([source(G='3',I='1083.249165')],X='397.575000')
    data[0][0]['cells']['X']['number_format']='#0.000'
    r=run(data)['R24','available_value_comparison']
    assert r['calculated']=='361.083' and r['status']=='存在差异'
    assert r['evidence']['difference_text']=='36.492' and r['difference']==D('36.492')
    assert r['evidence']['output_precision']['places']==3


@pytest.mark.parametrize('value,number_format,places,display,percent',[
    ('397.575000','#0.000',3,3,False),('1.200000','#0.00',2,2,False),
    ('0','#0.000',3,3,False),('-1.2345','0.000;[Red](0.00)',2,2,False),
    ('0.123456789','#0.00%',4,2,True),('0','0.00%',4,2,True),
    ('1.2','0.###',1,1,False),
])
def test_original_excel_number_format_defines_precision(value,number_format,places,display,percent):
    info=report_cell_format({'kind':'n','value':value,'number_format':number_format})
    assert (info['places'],info['display_places'],info['percent'])==(places,display,percent)


def test_actual_uploaded_x3_retains_its_three_place_excel_format():
    from pathlib import Path
    from app.ingest.excel import Excel
    from app.services.importer import encode_cells
    path=next(Path('..').glob('10月最小*.xlsx'))
    with Excel(path) as book:
        row=next(row for n,row in book.rows('sheet1',limit=3) if n==3)
    encoded=encode_cells(row,include_number_format=True)['X']
    assert encoded['value']=='397.575000' and encoded['number_format']=='#0.000'
    assert report_cell_precision(encoded)==3


def test_percentage_compares_rounded_original_and_expected_in_storage_units():
    subjects,aggregates,diag=dataset(Z='0.123456789')
    subjects[0]['cells']['Z']['number_format']='#0.00%'
    reviewer=Reviewer('synthetic',subjects,Computation(aggregates,diag),diag)
    rule=next(r for r in load()['rules'] if r['column']=='Z')
    reviewer.emit(subjects[0],rule,'synthetic',Value(D('0.12349')))
    r=reviewer.out[0]
    assert r['status']=='一致' and r['calculated']=='0.1235'
    assert r['evidence']['comparison_reported']=='0.1235' and r['evidence']['difference_text']=='0.0000'
    assert r['reported']=='0.123456789'


def test_rounded_value_retains_zeroes_to_match_original_scale():
    r=run(dataset([source(AC='1',AE='1.2295')],S='1.235'))['R19','independent']
    assert r['calculated']=='1.230' and r['evidence']['difference_text']=='0.005'


def test_fixed_three_place_format_overrides_shorter_numeric_value():
    data=dataset([source(AC='3',AE='1184.31861')],S='394.77')
    data[0][0]['cells']['S']['number_format']='#0.000'
    r=run(data)['R19','independent']
    assert r['evidence']['comparison_reported']=='394.770'
    assert r['calculated']=='394.773' and r['status']=='存在差异'
    assert r['evidence']['difference_text']=='-0.003'


def test_rounding_final_ratio_does_not_change_threshold_computation():
    opts={'parameters':{k:dict(value=v,month='2026-10',source='合成正式参数') for k,v in [
        ('monthly_price','100'),('spot_price','200'),('contract_upper','1.1'),('contract_multiple','1.05')]}}
    data=dataset([source(G='110.001',AA='100')],opts,Z='1.1',AK='0.11')
    s,a,d=data
    rs=run(data)
    assert rs['R26','independent']['calculated']=='1.1'
    assert rs['R37','independent']['calculated']=='0.11'
    assert Computation(a,d).compute('0001','Z').amount>D('1.1')


@pytest.mark.parametrize('rule',[r for r in load()['rules'] if r['column'] not in ('A','B','C','D','E','F')],ids=lambda r:r['id'])
@pytest.mark.parametrize('level',['独立复算','表内勾稽'])
def test_every_numeric_field_uses_report_precision_in_both_paths(rule,level):
    col=rule['column']
    subjects,aggregates,diag=dataset(**{col:'1.23'})
    reviewer=Reviewer('synthetic',subjects,Computation(aggregates,diag),diag)
    value=Value(D('1.234'))
    reviewer.emit(subjects[0],rule,'synthetic',value,level=level)
    result=reviewer.out[0]
    assert result['status']=='一致' and result['calculated']=='1.23'
    assert result['difference']==0 and result['evidence']['difference_text']=='0.00'
    assert value.amount==D('1.234')
