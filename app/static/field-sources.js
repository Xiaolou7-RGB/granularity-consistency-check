'use strict';

// Display only. The same v2 policy has two fingerprints because effective_version
// includes the original bytes of policy.json (LF and CRLF). For other snapshots
// let the caller show the saved source verbatim.
const sourceGuideVersions = new Set([
  'rules-cb2d27dfa7b00901a7c3922f6fa91e3fec62e1a18012dd959b1a880ea508a809',
  'rules-ea42fda26c64e21fd15d66f793ca36241983f9faff37845bec18f2470efa2f16'
]);

function fieldSourceGuide(field, data, conditions = {}) {
  const version = field.guidance.rule_version;
  if (!sourceGuideVersions.has(version)) return null;
  const fields = new Map(data.items.map(item => [item.column, item]));
  const name = col => fields.get(col)?.name;
  const files = new Map(data.files.map(file => [file.role, file.name]));
  const sections = [];
  const used = new Set();
  const add = (label, text) => sections.push({label, text});
  const report = col => {
    used.add('report');
    return '颗粒度报表「sheet1」' + col + ' 列（' + name(col) + '）';
  };
  const load = text => {
    used.add('load');
    return '负荷侧「汇总」' + text;
  };
  const parameter = (label, key) => {
    const value = conditions[key];
    return value == null ? label : label + '（' + value + ' 元/MWh）';
  };
  const monthly = parameter('月度参考价', 'monthly_reference_price');
  const annual = parameter('年度参考价', 'annual_reference_price');
  const quantities = 'G（年度合约）、J（月度合约）、AC（日滚买入）、AF（日滚卖出）、AI（省内绿电）、AL（年度省间绿电）、AO（月度省间绿电）';
  const contract = '七类合约的电量列依次为 ' + quantities + '，对应电费列依次为 I、L、AE、AH、AK、AN、AQ。';
  const spot = '用全市场 AR 列日前电费与 AS 列实时电费的合计，除以 AA 列实时电量合计';
  const totalI = () => '汇总' + report('I') + '的全部主体行。任一主体缺少有效日清电量时，不取部分合计。';
  const annualVolume = () => '按本户分别汇总' + load('G 列（年度合约电量）和 AL 列（年度省间绿电电量）') + '，两项相加得到本轮核算值。';
  const netVolume = () => '按本户汇总' + load('七类合约电量 ' + quantities) + '，相加后再扣除 AI 列省内绿电电量合计。';
  const reportInputs = {
    G: ['H','AY','BB'], J: ['H','I'], BP: ['BQ','AL','AN','AP'],
    BQ: ['BP','AL','AN','AP'], BS: ['BP','H'], BT: ['BQ','H']
  };
  // Each dependency is explained once, even when several charges use the same pool.
  // Distinguish a pool of all subjects' results from this subject's own amount.
  const pending = new Set();
  const recipes = {
    K() {
      add('调整电量', '取本户' + report('H') + '原值减去同一行 I 列（' + name('I') + '）原值。');
      add('实时加权均价', '用' + load('AA 列（实时电量）和 AB 列（实时电价）') + '，按时点累加电量 × 电价 × 限价系数，再除以电量合计。本户电量合计为 0 时改用完整的全市场数据。');
    },
    L() { add('全市场日清电量', totalI()); },
    M() { add('全市场现货参考价', '在' + load('中，') + spot + '，保留 3 位小数。'); },
    N() { add('本户日前电量', '汇总' + load('Y 列（日前电量）') + '。'); },
    O() { add('本户日前电费', '汇总' + load('AR 列（日前市场）的逐点电费') + '，合计保留 2 位小数。'); },
    P() {
      add('本户日清电量', '取' + report('I') + '原值。');
      add('减去本轮核算的 N · ' + name('N'), '按本户汇总' + load('Y 列（日前电量）') + '。');
    },
    Q() { add('本户分时数据', load('AA 列实时电量减 Y 列日前电量，得到逐点偏差电量。逐点使用 AB 列实时电价和本轮限价系数计算电费，再按月汇总。')); },
    R() { add('本户日滚买入量', '汇总' + load('AC 列（日滚买入电量）') + '。'); },
    S() { add('本户买入加权价', load('AE 列（日滚买入电费）合计 ÷ AC 列（日滚买入电量）合计。')); },
    T() { add('本户日滚卖出量', '汇总' + load('AF 列（日滚卖出电量）') + '，保留原符号。'); },
    U() { add('本户卖出加权价', load('AH 列（日滚卖出电费）合计 ÷ AF 列（日滚卖出电量）合计。')); },
    V() { add('本户合约电量', '分别汇总' + load('中的 ' + quantities) + '，将七项电量相加。'); },
    W() {
      add('本户合约明细', '取自' + load('。') + contract);
      add('逐点差价', '每个时点用合约电费合计减去合约电量合计 × 负荷侧 Z 列（日前电价）× 限价系数。逐点差价不取整，按月累加后保留 2 位小数。');
    },
    X() { add('本轮结算参数', '直接取准备数据时保存的' + monthly + '。'); },
    Y() { add('本户净合约电量', netVolume()); },
    Z() { ratio('Y', netVolume()); },
    AA() { add('本户年度净合约电量', annualVolume()); },
    AB() { ratio('AA', annualVolume()); },
    AC() { recipes.X(); },
    AD() { add('全市场现货电费', '在' + load('中，') + spot + '，得到全精度现货价。用实时电量合计乘该价格及本轮现货权重，不代入 M 列展示价。'); },
    AE() { add('全市场合约电费', '汇总' + load('AA 列（实时电量）') + '。按本轮权重将' + annual + '和' + monthly + '加权，再乘以实时电量合计。'); },
    AF() {
      add('全市场源电费', '汇总' + load('AR 列（日前市场）和 AS 列（实时市场）的电费') + '，实时部分直接取 AS 列。');
      add('全市场合约差价', contract + '每个时点用合约电费合计减去合约电量合计 × 负荷侧 Z 列（日前电价）× 限价系数。累加未舍入差价，加上两项源电费后保留 2 位小数。');
    },
    AG() {
      add('全市场调节资金', '使用本轮核算的 AD + AE − AF，各项先保留 2 位小数。');
      for (const col of ['AD','AE','AF']) pending.add(col);
    },
    AH() {
      add('分子 · 本户日清电量', '取' + report('I') + '本户原值。');
      add('分母 · L ' + name('L'), totalI());
    },
    AJ() { allocation('AG'); },
    AK() {
      add('本户超额电量', '按本轮签约上限系数乘以' + report('I') + '本户原值，得到上限。仅取核算值 Y 超出上限的部分。');
      add('Y · ' + name('Y'), netVolume());
      add('超额价差', '本轮核算的 M 保留 3 位小数后减去' + monthly + '，价差保留 2 位小数。');
      pending.add('M');
    },
    AL() { allocation('AK'); },
    AM() { add('本户分时量价', load('Y 列（日前电量）、AA 列（实时电量）、Z 列（日前电价）、AB 列（实时电价）。按本轮上下限、限价系数和回收倍数逐点判断，逐点计算回收费用，再按月汇总。')); },
    AN() { allocation('AM'); },
    AO() {
      add('本轮年度回收开关', '关闭，本轮按规则取 0，无需用 AA 和 I 计算回收费用。');
      add('仅在启用时使用的输入', 'AA（' + name('AA') + '）取本户' + load('G 列年度合约电量与 AL 列年度省间绿电电量的合计') + '。日清电量取' + report('I') + '本户原值，年度价差取年度与月度参考价之差的绝对值。');
    },
    AP() { allocation('AO'); },
    AQ() { add('本户省间绿电', '分别汇总' + load('AL 列（年度省间绿电电量）与 AO 列（月度省间绿电电量）') + '，两项相加。'); },
    AT() { add('本户省内绿电', '汇总' + load('AI 列（省内绿电电量）') + '。'); },
    BO() {
      const charges = ['K','O','Q','W','AJ','AK','AM','AL','AN','AO','AP'];
      add('本户购电费', '按原符号合计以下 11 项本轮核算费用，合计保留 2 位小数。');
      for (const col of charges) pending.add(col);
    },
    BR() {
      add('分子 · BO ' + name('BO'), '用本轮核算的本户购电费，组成项见下方。');
      add('分母 · H ' + name('H'), '取' + report('H') + '本户原值。');
      recipes.BO();
    }
  };
  function ratio(col, source) {
    add('分子 · ' + col + ' ' + name(col) + '（系统核算）', source);
    add('分母 · I ' + name('I') + '（报表原值）', '按主体编码定位到' + report('I') + '，直接读取本户原值。');
    add('计算方式', name(field.column) + ' = ' + name(col) + ' ÷ ' + name('I') + '。日清电量缺失、无效或为 0 时不生成比例。');
  }
  function allocation(col) {
    const pool = col==='AG' ? '取本轮全市场调节资金一次。' : '将本轮全市场各户的 ' + col + ' 核算值相加，取相反数作为返还总额。';
    add('分摊基数 · ' + col + ' ' + name(col), pool);
    add('分摊比例 · AH ' + name('AH'), '本户按核算的 AH 分摊，逐户保留 2 位小数，尾差回填给份额最大的主体。');
    pending.add(col);
    pending.add('AH');
  }
  const col = field.column;
  if (field.guidance.role==='inherited') {
    add('本户报表原值', '按主体编码和原始行号定位，直接读取' + report(col) + '。');
  } else if (reportInputs[col]) {
    const inputs = reportInputs[col].map(c => c + ' 列（' + name(c) + '）');
    add('本户同一行的报表原值', report(col) + '为核对目标。计算用到同一行的' + inputs.join('、') + '，均取上传原值。');
    add('计算方式', field.guidance.formula);
  } else if (recipes[col]) {
    recipes[col]();
  } else return null;

  // Iterating the set also visits newly discovered upstream fields.
  for (const key of pending) {
    const start = sections.length;
    recipes[key]();
    const inputs = sections.splice(start);
    add(key + ' · ' + name(key), inputs.map(item => item.label + '　' + item.text).join('\n'));
  }
  const scope = [];
  if (used.has('load')) scope.push('负荷侧「汇总」 · ' + (files.get('load') || '本轮负荷文件'));
  if (used.has('report')) scope.push('颗粒度报表「sheet1」 · ' + (files.get('report') || '本轮报表文件'));
  if (used.has('load')) {
    const marketOnly = ['M','AD','AE','AF','AG'].includes(col);
    const range = marketOnly ? '全市场取当月全部主体。' : '本户按 B 列主体编码匹配。';
    scope.push('负荷侧按 D 列日期筛选 ' + data.month + ' 的分时记录。' + range);
  }
  return {sections, scope};
}
