"""The explanation must describe the recorded facts, without repeating policy text."""
import pytest
from openpyxl import Workbook

from app.rules.catalog import load
from app.services.explanation_evidence import build_review
from tests.test_sheet1_v2 import dataset, run, source


def report_file(tmp_path, data):
    path=tmp_path/'待核报表.xlsx'
    book=Workbook();sheet=book.active;sheet.title='sheet1'
    sheet.append([r['name'] for r in load()['rules']])
    sheet.append([data[0][0]['cells'][r['column']]['value'] for r in load()['rules']])
    book.save(path);book.close()
    return {'report':{'name':path.name,'path':path},'load':{'name':'负荷明细.xlsx'}}


def review_for(data,rule_id,check,files=None):
    result=run(data)[rule_id,check]
    rule=next(r for r in load()['rules'] if r['id']==rule_id)
    return build_review(result,rule,files or {})


def test_empty_attribute_explains_sources_failed_check_and_outcome(tmp_path):
    data=dataset(E=None)
    review=review_for(data,'R05','auxiliary_relation',report_file(tmp_path,data))
    text='\n'.join(review['paragraphs'])
    assert '待核报表.xlsx' in text and 'E2' in text and 'B2' in text
    assert '属性（E2）没有填写' in text
    assert '主体属性及其生效时间' in text
    assert '逐一对照名称、类型、属性和结算月份' in text
    assert '不做电量或电费计算' in text and '“依据不足”' in review['cause']
    assert all(word not in text for word in ('独立路径','补充路径','覆盖说明','禁止','COUNTIF','差额方向：'))


@pytest.mark.parametrize('reported,status,comparison',[
    ('1001946.695','一致','两者相同'),
    ('1001947.695','不一致','原表比计算结果多1 MWh'),
    ('1001945.695','不一致','原表比计算结果少1 MWh'),
])
def test_contract_explanation_describes_filter_partial_records_math_and_result(reported,status,comparison):
    data=dataset([source(G='1001946.695',AC=None,AE=None)],Y=reported)
    review=review_for(data,'R25','available_value_comparison')
    text='\n'.join(review['paragraphs'])
    assert '主体编码和结算月份（2026-10）' in text and '共找到1条记录' in text
    assert '日滚买入电量及对应电费有1对同时为空' in text
    assert '分别保留四位小数后相加' in text
    assert '1001946.695 MWh' in text and comparison in text and f'“{status}”' in review['cause']
    assert 'ROUND(' not in text and '候选' not in text and '不得' not in text


def test_report_arithmetic_shows_actual_inputs_and_signed_difference(tmp_path):
    data=dataset(H='100',I='90',J='11')
    review=review_for(data,'R10','auxiliary_relation',report_file(tmp_path,data))
    text='\n'.join(review['paragraphs'])
    assert 'H2）=100' in text and 'I2）=90' in text
    assert '用月度计量电量减去日清电量' in text
    assert '比对值是10 MWh' in text and '原表比计算结果多1 MWh' in text


def test_substitution_walks_the_formula_with_concrete_numbers(tmp_path):
    data=dataset(AG='308208653.99',AH='0.00004476233088963545',AJ='13796.73')
    review=review_for(data,'R36','auxiliary_relation',report_file(tmp_path,data))
    text='\n'.join(review['paragraphs'])
    assert '代入核对：调节资金（AG2）=308208653.99、返还比例（AH2）=0.00004476233088963545' in text
    assert '308208653.99 × 0.00004476233088963545 = 13796.14 元' in text
    assert '两者相乘并保留两位小数' in text


def test_substitution_skips_zero_denominator_and_market_totals(tmp_path):
    # AH 除数为 0 时按规则取 0，不应写出“÷ 0”的误导算术。
    data=dataset(I='0',L='0')
    zero=run(data)['R34','auxiliary_relation']
    rule=next(r for r in load()['rules'] if r['id']=='R34')
    text='\n'.join(build_review(zero,rule,report_file(tmp_path,data))['paragraphs'])
    assert '代入核对' not in text
    # 跨主体汇总列不得进入代入表，避免把单一主体格误当作全市场合计。
    from app.services import review_narrative as rn
    assert not {'L','M','AD','AF','AE','AL','AN','AP'} & set(rn._ARITHMETIC)


def test_interval_sample_shows_one_real_record_computation():
    from tests.test_sheet1_v2 import source
    data=dataset([source(Y='479.2',Z='376.03',AA='480',AB='380')],O='25764234.08')
    review=review_for(data,'R15','available_value_comparison')
    text='\n'.join(review['paragraphs'])
    assert '以「汇总」页签第 2 行为例' in text
    assert '日前电量 479.2（保留四位小数）、日前电价 376.03（保留两位小数）' in text
    assert '该时段电费 = 479.2 × 376.03 = 180193.58 元' in text
    assert '得到比对值 180193.58 元' in text


def test_identity_explanation_preserves_leading_zeroes_and_does_not_invent_difference():
    review=review_for(dataset(),'R02','independent')
    assert '原表填写的是0001' in review['paragraphs'][0]
    assert '比对值是0001' in review['cause']
    assert '差额为0' not in review['cause']


def test_formula_error_is_not_described_as_an_empty_attribute(tmp_path):
    data=dataset(E=None);files=report_file(tmp_path,data)
    from openpyxl import load_workbook
    book=load_workbook(files['report']['path']);book['sheet1']['E2']='#N/A';book.save(files['report']['path']);book.close()
    review=review_for(data,'R05','auxiliary_relation',files)
    text='\n'.join(review['paragraphs'])
    assert '属性（E2）公式报错' in text and '属性（E2）没有填写' not in text
