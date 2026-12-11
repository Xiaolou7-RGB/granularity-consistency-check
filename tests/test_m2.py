from decimal import Decimal
from app.ingest.excel import Cell
from app.services.importer import Aggregate,encode_cells
from app.rules.engine import Context,r15,r17,r10,r05,r08,calculate

def row(**values):
    return {col:Cell(col+'2',Decimal(v) if col not in ('A','C') else v,v,'n' if col not in ('A','C') else 's') for col,v in values.items()}

def context():
    a=Aggregate()
    for n in (2,3): a.add(n,row(A='x',C='售电公司',Y='1.0000',Z='1.01',AA='1.0000',AB='1.01',AR='0.51',AS='0'),Decimal('0.5'))
    subject={'row':2,'code':'0001','cells':encode_cells(row(H='3',I='2',J='1',O='1.02',Q='0'))}
    return Context('test',subject,{'0001':a},{'逻辑表!D2':Cell('D2',Decimal('0.5'),'0.5','n')},[],{}, {'month':'2026-10','load':{'quality_failures':{}}})

def test_r15_per_interval_rounding_and_independent_checks():
    c=context();r15(c)
    assert len(c.output)==2
    assert {x['check_type'] for x in c.output}=={'source_sum','quantity_price'}
    assert all(x['calculated']=='1.02' and x['status']=='一致' for x in c.output)

def test_r17_keeps_two_checks_and_zero():
    c=context();r17(c)
    assert len(c.output)==2
    assert all(Decimal(x['calculated'])==0 for x in c.output)

def test_missing_sources_never_pass():
    c=context();r05(c);r08(c)
    assert all(x['status']=='存在差异' and x['calculated'] is None for x in c.output)

def test_table_balance_does_not_require_missing_subject_source():
    c=context();c.a=None;r10(c)
    assert c.output[0]['status']=='一致'

def test_missing_point_blocks_fee_revision():
    c=context();c.diagnostics['load']['quality_failures']['0001']={'missing':[('2026-10-01','00:30')]}
    r15(c)
    assert len(c.output)==2
    assert all(x['status']=='存在差异' for x in c.output)

def test_source_formula_cache_is_only_a_separate_fee_comparison():
    a=Aggregate();data=row(A='x',C='售电公司',Y='1',Z='1',AA='1',AB='1',AR='1',AS='0')
    data['AR']=Cell('AR2',Decimal('1'),'1','n','Y2*Z2')
    a.add(2,data,Decimal(1))
    assert a.cached_rows['AR']==[2] and not a.missing['AR']
    c=context();c.a=a;r15(c)
    assert c.output[0]['evidence']['evidence_level']=='formula_cache_comparison'
    assert c.output[0]['evidence']['independent_check']=='quantity_price'
