"""The field table must explain the executed engine, not the reference prototype."""
from copy import deepcopy
from types import SimpleNamespace

from app.rules.catalog import load
from app.rules.v2 import Computation
from app.services.field_guidance import guidance
from tests.test_sheet1_v2 import dataset, PARAMS


def guides(snapshot=None, records=()):
    snapshot = snapshot or load()
    return {rule['column']:guidance(rule,snapshot,records) for rule in snapshot['rules']}


def test_all_72_fields_have_a_formula_a_plain_description_and_provenance():
    data=guides()
    assert len(data)==72
    for column,item in data.items():
        assert item['formula'] and len(item['description'])>=10 and item['source'],column
        assert item['comparison'] and item['method'] and item['rule_version']==load()['version']
    assert data['H']['role']==data['I']['role']==data['AI']['role']=='inherited'
    assert data['E']['role']=='not_checked'
    assert data['G']['role']==data['BP']['role']==data['BQ']['role']=='relation'


def test_guide_keeps_report_inputs_adjustments_and_zero_price_fallback():
    data=guides()
    assert '报表.H − 报表.I' in data['J']['formula']
    assert '全市场' in data['K']['description'] and '0' in data['K']['description']
    for column in ('BR','BS','BT'):
        assert '报表.H' in data[column]['formula'] and '÷ 报表.G' not in data[column]['formula']
    assert '报表.BQ' in data['BP']['formula'] and '报表.BP' in data['BQ']['formula']
    assert 'AH' in data['AP']['formula'] and '0' in data['AP']['description']


def test_af_explanation_matches_the_raw_as_engine_path_not_q():
    from tests.test_sheet1_v2 import source
    subjects,aggregates,diag=dataset(rows=[source(Y='2',AA='3',Z='400',AB='500',AR='800',AS='123')],H='7',I='5')
    comp=Computation(aggregates,subjects,diag,PARAMS)
    assert comp.s0['AF'] != comp.compute('0001','O').amount+comp.compute('0001','Q').amount+comp.compute('0001','W').amount
    af=guides()['AF']
    assert '负荷.AS' in af['formula'] and 'ΣQ' not in af['formula']
    assert '未舍入' in af['description']


def test_descriptions_use_this_runs_policy_snapshot():
    snapshot=deepcopy(load());snapshot['version']='saved-run-policy'
    snapshot['policy']['constants']['limit_coefficient']='7'
    snapshot['policy']['features']['annual_recovery_enabled']=True
    data=guides(snapshot)
    assert '× 7' in data['Q']['formula']
    assert '本轮快照中的年度回收开关开启' in data['AO']['description']
    assert data['Q']['rule_version']=='saved-run-policy'


def test_blank_not_checked_and_unavailable_are_distinct_and_read_only():
    records=[SimpleNamespace(status='一致',reason='',evidence={'blank_report':True}),
             SimpleNamespace(status='一致',reason='',evidence={'not_checked':True}),
             SimpleNamespace(status='存在差异',reason='缺少 I',evidence={'comparison_unavailable':True}),
             SimpleNamespace(status='一致',reason='',evidence={'blank_report':True,'not_checked':True})]
    before=deepcopy([vars(r) for r in records])
    data=guides(records=records)['O']
    assert data['counts']==dict(unavailable=1,blank=2,not_checked=2,unverified=3)
    assert data['reasons']==[dict(reason='缺少 I',count=1)]
    assert [vars(r) for r in records]==before


def test_zero_counted_blanks_are_excluded_from_unverified_but_explicit_not_checked_remains():
    records=[SimpleNamespace(id=1,status='一致',reason='',evidence={'blank_report':True}),
             SimpleNamespace(id=2,status='一致',reason='',evidence={'blank':True,'not_checked':True}),
             SimpleNamespace(id=3,status='存在差异',reason='缺源',evidence={'comparison_unavailable':True}),
             SimpleNamespace(id=4,status='一致',reason='',evidence={'blank_report':True})]
    rule=next(r for r in load()['rules'] if r['column']=='R')
    before=deepcopy([vars(r) for r in records])
    data=guidance(rule,load(),records,blank_as_zero_ids={1,2})
    assert data['counts']==dict(unavailable=1,blank=1,not_checked=1,unverified=2)
    assert [vars(r) for r in records]==before
