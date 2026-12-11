"""Display-only step references; never used to calculate a task's results."""
from functools import lru_cache
import json
from pathlib import Path
import re


REFERENCE = Path(__file__).resolve().parents[1] / 'rules' / 'algorithm_reference.json'

# 新任务的分步算法随规则目录一起写入 rules.json，来自说明书「3_字段计算规格」的
# 逐字段公式；不再读取旧《分步算法版》工作簿。文件名只用于导出时的口径来源一栏。
SPEC_FILE = '颗粒度表计算规则_开发说明书_v2.xlsx'
SPEC_SHEET = '3_字段计算规格'

# The supplied workbook numbers its pre-check parameters T02, T09, T11…; those codes
# mean nothing outside that checklist, so they are spelled out for readers. The raw
# D-column text stays untouched in the packaged reference for traceability.
TERMS = {
    'AD另用T09权重。': 'AD另用现货权重。',
    '专项费用还需专项通知，见T18。': '专项费用还需专项通知。',
    '乘“保留2位的实时价×T02系数”': '乘“保留2位的实时价×价格处理系数”',
    '从“核对前填写清单”T04取本结算月已确认的月度市场参考价，并记录来源。': '取本结算月已确认的月度市场参考价，并记录来源。',
    '按T02核实价格处理': '核实电价是否已完成价格处理',
    '并按T11确认参与范围': '并确认参与汇总的主体范围',
    '价格乘数取清单T02，阈值及位数按清单已定项，不临时猜数。': '价格乘数与阈值、位数均按已定项取值，不临时猜数。',
    '范围按T11；': '范围按全侧主体；',
    '先取T15本列费用清单': '先确认本列包含的费用项目',
    '先取得该字段说明或完整算例，见清单T20。': '先取得该字段的说明或完整算例。',
    '先按T15明确本列包含哪些费用': '先明确本列包含哪些费用项目',
    '是否超过T06上限110%': '是否超过110%的签约上限',
    '参数见T03/T04/T08。': '参数取年度参考价、月度参考价及阈值、倍数。',
    '取T03年度价、T04月度价、T08阈值和倍数。': '取年度参考价、月度参考价、阈值和倍数。',
    '取T03年度参考价、T04月度参考价、T09年度/月度权重': '取年度参考价、月度参考价、年度与月度权重',
    '取T04月度价、T05现货价、T06上限和倍数。': '取月度参考价、现货参考价、签约上限和倍数。',
    '另取T16均价精度及零值办法': '并按本格格式确定均价精度及零值处理',
    '另见T12精度。': '均价精度按本格格式确定。',
    '分配尾差见T14。': '分配尾差按约定的尾差规则处理。',
    '按T14的规定处理。': '按约定的尾差规则处理。',
    '平均价精度见T12。': '平均价精度按本格格式确定。',
    '再乘T09现货比例10%': '再乘10%的现货比例',
    '日前价处理为保留2位×T02；': '日前价保留2位后乘价格处理系数；',
    '比例取T09，': '比例取现货权重，',
    '版本和尾差见T17。': '版本和尾差按约定规则处理。',
    '再按T16约定精度显示。': '再按本格格式的精度显示。',
    '直接取T04已确认的当月月度市场参考价。': '直接取本月已确认的月度市场参考价。',
    '范围及尾差见T11/T14。': '范围按全侧主体，尾差按约定规则处理。',
    '见T17。': '按约定的版本与尾差规则处理。',
    '再乘T02限价系数。': '再乘价格处理系数。',
    '阈值见T07，量价精度见T10，价格乘T02（本批原值1）。': '阈值、量价精度与价格乘数按已定项取值（本批价格乘数取1）。',
}
CODE = re.compile(r'(?:清单|见|取|按)?\s*T\d{2}(?:\s*[/、]\s*T\d{2})*')


def plain_terms(text):
    """Describe the pre-check parameters in words instead of checklist codes."""
    # Historical snapshots retain their text on disk; the current UI uses two conclusions.
    text = text.replace('一致/不一致/依据不足', '一致/不一致').replace('依据不足', '不一致')
    for source, words in TERMS.items():
        text = text.replace(source, words)
    text = CODE.sub('', text)
    return re.sub(r'[ \t]{2,}', ' ', text)


def parse_steps(text):
    text = text.replace('\r\n', '\n').strip()
    headings = list(re.finditer(r'^第[一二三]步[：:][^\n]+', text, re.MULTILINE))
    if len(headings) != 3 or [heading.group()[1] for heading in headings] != list('一二三'):
        raise ValueError('算法说明必须按顺序包含第一步、第二步、第三步')
    steps = []
    for index, heading in enumerate(headings):
        end = headings[index + 1].start() if index + 1 < len(headings) else len(text)
        body = text[heading.end():end].strip()
        if not body:
            raise ValueError('算法步骤内容不能为空')
        steps.append({'title': heading.group(), 'body': body})
    return steps


@lru_cache(maxsize=1)
def load_reference():
    return json.loads(REFERENCE.read_text(encoding='utf-8'))


def algorithm_reference(rule):
    steps = rule.get('steps') or []
    if steps:
        return {'file': SPEC_FILE, 'sheet': SPEC_SHEET, 'source_row': rule.get('source_row'),
                'steps': [{'title': step['title'], 'body': step['body']} for step in steps],
                'stage': rule.get('stage'), 'field_status': rule.get('field_status'),
                'display_only': True}
    # 历史任务保留各自的旧快照与旧分步算法，不用新口径解释旧结果。
    try:
        reference = load_reference()
    except (OSError, ValueError):
        return None
    item = reference['rules'].get(rule['id'])
    if not item or (item['column'], item['name']) != (rule['column'], rule['name']):
        return None
    steps = [{'title': step['title'], 'body': plain_terms(step['body'])} for step in item['steps']]
    return {**item, 'steps': steps, 'file': reference['file'], 'sheet': reference['sheet'],
            'source_sha256': reference['source_sha256'], 'display_only': True}
