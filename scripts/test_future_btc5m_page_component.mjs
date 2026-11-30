import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import vm from 'node:vm';
import ts from '../frontend/node_modules/typescript/lib/typescript.js';

const transpile = (path, jsx = ts.JsxEmit.ReactJSX) => ts.transpileModule(
  readFileSync(new URL(path, import.meta.url), 'utf8'),
  {compilerOptions: {module: ts.ModuleKind.CommonJS, jsx}},
).outputText;
const guards = {exports: {}};
vm.runInNewContext(transpile('../frontend/src/utils/futureBtc5mPreflight.ts'), guards);
const componentSource = transpile('../frontend/src/pages/FutureBtc5mBridge.tsx');
const start = 1791706200;
const receipt = (start + 65) * 1000;

const healthyStatus = (at = receipt) => {
  const second = at / 1000;
  return {bridgeId: 'future-btc5m', online: true, requestedEnabled: false, effectiveEnabled: false,
    amountUsd: 1, series: '5m', mode: 'DISABLED', serverTime: second,
    periodStart: start, feedStatus: 'CURRENT', executorReady: false, blockReasons: [],
    orderCounts: {total: 0, pending: 0, submitted: 0, filled: 0, failed: 0, skipped: 0},
    preparation: {mode: 'PREPARE_ONLY', noSubmission: true, operatorAuthorized: true,
      authorizationSource: 'USER_REQUEST', enabled: false, state: 'DISABLED', intent: null,
      lastAttempt: null, reasons: ['AUTO_PREPARATION_DISABLED']},
    signal: {slug: `btc-updown-5m-${start}`, side: 'Up', period_start: start, period_end: start + 300,
      price_observed_at: second - 1, open_price: 82000, current_price: 82001,
      price_source: 'binance_spot', open_price_source: 'polymarket_crypto_price_fiveminute_twap60_openPrice',
      twap_lookback_seconds: 60},
    preflight: {mode: 'READ_ONLY', noSubmission: true, browserConnected: true,
      checkedAt: second, receivedAt: second, pagePeriodStart: start, navigation: 'CURRENT',
      ticketStatus: 'PASS', amountUsd: 1, selectedSide: 'Up', buyButtonEnabled: true,
      signalFresh: true, signalSide: 'Up', sideMatches: true, upQuoteCents: 54, downQuoteCents: 46,
      preferredSide: 'Up', selectionSource: 'HIGHER_BUTTON_PRICE', result: 'READ_ONLY_READY', reasons: []},
  };
};

// Execute the real component callbacks with state/effect slots; no DOM or network is involved.
const mountPage = (initialTime) => {
  let now = initialTime;
  let cursor = 0;
  let tree;
  const slots = [];
  const effects = [];
  const intervals = new Map();
  const listeners = new Map();
  const events = {
    addEventListener(type, callback) {
      if (!listeners.has(type)) listeners.set(type, new Set());
      listeners.get(type).add(callback);
    },
    removeEventListener(type, callback) {listeners.get(type)?.delete(callback);},
  };
  const document = {visibilityState: 'visible', ...events};
  const requests = {status: [], control: [], assets: [], strategy: [], paperList: []};
  const sameDeps = (left, right) => left && right && left.length === right.length &&
    left.every((value, index) => Object.is(value, right[index]));
  const react = {
    useState(initial) {
      const index = cursor++;
      if (!(index in slots)) slots[index] = {value: typeof initial === 'function' ? initial() : initial};
      return [slots[index].value, (value) => {
        slots[index].value = typeof value === 'function' ? value(slots[index].value) : value;
      }];
    },
    useRef(initial) {
      const index = cursor++;
      if (!(index in slots)) slots[index] = {value: {current: initial}};
      return slots[index].value;
    },
    useCallback(callback, deps) {
      const index = cursor++;
      if (!(index in slots) || !sameDeps(slots[index].deps, deps)) slots[index] = {value: callback, deps};
      return slots[index].value;
    },
    useEffect(callback, deps) {
      const index = cursor++;
      if (!(index in slots) || !sameDeps(slots[index].deps, deps)) {
        slots[index]?.cleanup?.();
        slots[index] = {deps};
        effects.push(() => {slots[index].cleanup = callback();});
      }
    },
  };
  const pending = (kind) => (...args) => new Promise((resolve) => requests[kind].push({resolve, args}));
  const antd = Object.fromEntries(['Alert', 'Button', 'Card', 'Drawer', 'Empty', 'Progress', 'Select', 'Space',
    'Spin', 'Switch', 'Table', 'Tag'].map((name) => [name, name]));
  antd.Descriptions = Object.assign('Descriptions', {Item: 'Descriptions.Item'});
  antd.Typography = {Title: 'Typography.Title', Text: 'Typography.Text', Link: 'Typography.Link'};
  antd.message = {success() {}, error() {}};
  const modules = {
    react,
    'react/jsx-runtime': {jsx: (type, props) => ({type, props}), jsxs: (type, props) => ({type, props})},
    antd,
    '@ant-design/icons': {ReloadOutlined: 'ReloadOutlined'},
    'react-responsive': {useMediaQuery: () => false},
    '../services/api': {apiService: {futureBtc5mBridge: {
      status: pending('status'), control: pending('control'), assets: pending('assets'), strategy: pending('strategy'),
      list: async () => ({data: {code: 0, data: {list: [], total: 0}}}),
      paperList: pending('paperList'),
    }}},
    '../utils/futureBtc5mPreflight': guards.exports,
    '../components/FutureStrategyPerformance': {default: 'FutureStrategyPerformance'},
    '../components/FutureBtc5mPaperRegime': {default: 'FutureBtc5mPaperRegime'},
  };
  const sandbox = {exports: {}, Date: class extends Date {static now() {return now;}},
    document,
    window: {...events, setInterval(callback, delay) {
      const id = intervals.size + 1;
      intervals.set(id, {callback, delay});
      return id;
    }, clearInterval(id) {intervals.delete(id);}},
    require: (name) => {
      assert.ok(name in modules, `unexpected component import: ${name}`);
      return modules[name];
    },
  };
  vm.runInNewContext(componentSource, sandbox);
  const render = () => {
    cursor = 0;
    tree = sandbox.exports.default();
    for (const effect of effects.splice(0)) effect();
    return tree;
  };
  const elements = (predicate) => {
    const matches = [];
    const visit = (value) => {
      if (Array.isArray(value)) return value.forEach(visit);
      if (!value || typeof value !== 'object' || !value.props) return;
      if (predicate(value)) matches.push(value);
      visit(value.props.children);
    };
    visit(tree);
    return matches;
  };
  const text = (value) => Array.isArray(value) ? value.map(text).join('') :
    value && typeof value === 'object' ? text(value.props?.children) : value == null ? '' : String(value);
  render();
  return {render, elements, text: () => text(tree),
    pendingCount: (kind) => requests[kind].length,
    emit(type, visibility = 'visible') {
      document.visibilityState = visibility;
      for (const listener of listeners.get(type) || []) listener();
      render();
    },
    unmount() {for (const slot of slots) slot?.cleanup?.();},
    field: (label) => text(elements((node) => node.type === 'Descriptions.Item' && node.props.label === label)[0]),
    expiredAlert: () => elements((node) => node.type === 'Alert' && node.props.message === '运行状态已过期，请刷新核对'),
    setTime(at) {now = at;},
    tick(at) {
      now = at;
      for (const interval of intervals.values()) if (interval.delay === 1000) interval.callback();
      render();
    },
    poll(at) {
      now = at;
      for (const interval of intervals.values()) if (interval.delay === 5000) interval.callback();
    },
    pollAssets(at) {
      now = at;
      for (const interval of intervals.values()) if (interval.delay === 60000) interval.callback();
    },
    async reply(kind, value) {
      assert.ok(requests[kind].length, `${kind} request must already be pending`);
      const request = requests[kind].shift();
      request.resolve({data: {code: 0, data: value}});
      await new Promise((resolve) => setImmediate(resolve));
      render();
      return request.args;
    },
    async fail(kind, msg) {
      requests[kind].shift().resolve({data: {code: -1, msg}});
      await new Promise((resolve) => setImmediate(resolve));
      render();
    },
  };
};

const assertHealthy = (page) => {
  assert.equal(page.expiredAlert().length, 0, 'a successful current response must not flash an expired-status alert');
  assert.equal(page.field('观察方向'), 'Up', 'a fresh response must retain its valid direction');
  assert.equal(page.elements((node) => node.type === 'Switch')[0].props.disabled, false);
};

const walletAssets = (at = receipt, wallet = `0x${'a'.repeat(40)}`) => ({
  wallet: {walletAddress: wallet, cashUsd: 0, observedAt: at / 1000, receivedAt: at / 1000,
    marketUrl: `https://future.news/zh/event/btc-updown-5m-${start}`, source: 'FUTURE_PAGE', fresh: true},
  dataStatus: 'READY', positions: [{asset: 'up-token', slug: `btc-updown-5m-${start}`,
    title: 'BTC 5m', side: 'Up', quantity: 1.5, avgPrice: 0.65, currentPrice: 0.8,
    currentValueUsd: 1.2, cashPnlUsd: 0.225, redeemable: false}],
  recentBuys: [{id: 'buy-1', asset: 'up-token', slug: `btc-updown-5m-${start}`,
    title: 'BTC 5m', side: 'Up', quantity: 1.5, price: 0.65, amountUsd: 0.975,
    boughtAt: at / 1000 - 1, transactionHash: '0xtransaction', result: 'PENDING', winningSide: null}],
  buyHistoryComplete: true,
  positionsValueUsd: 1.2, marketDataObservedAt: at / 1000, reasons: [],
});

const buyHistory = (count, at = receipt, wallet) => {
  const assets = walletAssets(at, wallet);
  return {...assets, recentBuys: Array.from({length: count}, (_, index) => ({
    ...assets.recentBuys[0], id: `buy-${index + 1}`, boughtAt: at / 1000 - index,
  }))};
};
const buyTable = (page) => page.elements(node => node.type === 'Table' &&
  node.props.columns.some(column => column.dataIndex === 'price'))[0];
const nodeText = (value) => Array.isArray(value) ? value.map(nodeText).join('') :
  value && typeof value === 'object' ? nodeText(value.props?.children) : value == null ? '' : String(value);

const within = (root, predicate) => {
  const matches = [];
  const visit = (value) => {
    if (Array.isArray(value)) return value.forEach(visit);
    if (!value || typeof value !== 'object' || !value.props) return;
    if (predicate(value)) matches.push(value);
    visit(value.props.children);
  };
  visit(root.props?.children);
  return matches;
};
const assetsCard = (page) => page.elements((node) => node.type === 'Card' && node.props.title === '我的资产 · BTC 5/15 分钟')[0];
const retiredCardTitles = ['自动准备票据控制', '票据准备状态', '下单前只读预检', '真实订单与历史跳过记录'];
const assertRetiredCardsGone = (page) => {
  for (const title of retiredCardTitles) {
    assert.equal(page.elements((node) => node.type === 'Card' && node.props.title === title).length, 0,
      `${title} 模块必须已从页面移除`);
  }
};

const historyWithResults = (results, at = receipt) => {
  const assets = buyHistory(results.length, at);
  return {...assets, recentBuys: assets.recentBuys.map((buy, index) => ({...buy, result: results[index]}))};
};
const ratioProgress = (page) => {
  const charts = page.elements(node => node.type === 'Progress');
  assert.equal(charts.length, 1, 'fresh loaded history must provide one win/loss ratio chart');
  assert.equal(charts[0].props.type, 'circle');
  return charts[0];
};
const ratioDisplay = (progress) => nodeText(progress.props.format(progress.props.percent));
test('strategy performance follows live assets polling and clears on stale or failed data', async () => {
  const page = mountPage(receipt);
  const point = {series: '15m', historyComplete: true, netPnlUsd: 1.692414};
  await page.reply('assets', {...walletAssets(), performance: [point]});
  const card = () => page.elements(n => n.type === 'FutureStrategyPerformance');
  assert.equal(card()[0].props.performance[0].netPnlUsd, 1.692414);
  page.tick(receipt + 59000);
  assert.equal(card()[0].props.performance[0].netPnlUsd, 1.692414, 'a minute-old response stays displayed until the next poll');
  page.pollAssets(receipt + 60000);
  await page.reply('assets', {...walletAssets(receipt + 60000), performance: [{...point, netPnlUsd: 2.03}]});
  assert.equal(card()[0].props.performance[0].netPnlUsd, 2.03);
  page.tick(receipt + 135001);
  assert.equal(card().length, 0, 'expired wallet must not retain prior performance');
  page.pollAssets(receipt + 136000);
  await page.fail('assets', 'unavailable');
  assert.equal(card().length, 0);
});

test('5-minute strategy performance is filtered out while 15m performance stays', async () => {
  const page = mountPage(receipt);
  await page.reply('assets', {...walletAssets(), performance: [
    {series: '5m', historyComplete: true, netPnlUsd: 1.39242},
    {series: '15m', historyComplete: true, netPnlUsd: 1.692414},
  ]});
  const card = page.elements((n) => n.type === 'FutureStrategyPerformance')[0];
  assert.deepEqual(card.props.performance.map((point) => point.series), ['15m'], '5 分钟收益序列必须被过滤');
  assert.deepEqual(Array.from(card.props.series ?? []), ['15m'], '收益组件必须只渲染 15 分钟序列');
});

test('the performance chart follows the strategy confirmed by the bridge', async () => {
  const point = (series) => ({series, historyComplete: true, netPnlUsd: 1});
  const performance = [point('5m'), point('15m'), point('4h')];
  const card = (page) => page.elements((n) => n.type === 'FutureStrategyPerformance')[0];

  const counter = mountPage(receipt);
  await counter.reply('status', {...healthyStatus(), series: '15m', strategy: 'btc15m_counter_1h'});
  await counter.reply('assets', {...walletAssets(), performance});
  assert.deepEqual(Array.from(card(counter).props.series), ['15m'], '15 分钟默认策略只展示 15m 买点图');
  assert.deepEqual(card(counter).props.performance.map((p) => p.series), ['15m']);

  const combined = mountPage(receipt);
  await combined.reply('status', {...healthyStatus(), series: '15m', strategy: 'btc15m_plus_4h', strategySeries: ['15m', '4h']});
  await combined.reply('assets', {...walletAssets(), performance});
  assert.deepEqual(Array.from(card(combined).props.series), ['15m', '4h'], '组合策略展示 15m 与 4h 买点图');
  assert.deepEqual(card(combined).props.performance.map((p) => p.series), ['15m', '4h']);

  const fourHour = mountPage(receipt);
  await fourHour.reply('status', {...healthyStatus(), series: '4h', strategy: 'btc4h_high_confidence', strategySeries: ['4h']});
  await fourHour.reply('assets', {...walletAssets(), performance});
  assert.deepEqual(Array.from(card(fourHour).props.series), ['4h'], '4 小时策略只展示 4h 买点图');
  assert.deepEqual(card(fourHour).props.performance.map((p) => p.series), ['4h']);
});
const assertRatioLegend = (page, {win, loss, pending, unknown}) => {
  assert.match(page.text(), new RegExp(`赢\\s*${win}\\s*笔`));
  assert.match(page.text(), new RegExp(`亏\\s*${loss}\\s*笔`));
  assert.match(page.text(), new RegExp(`待结算\\s*${pending}\\s*笔`));
  assert.match(page.text(), new RegExp(`待确认\\s*${unknown}\\s*笔`));
};

test('win/loss ratio covers every loaded page and excludes unsettled buys from its denominator', async () => {
  const page = mountPage(receipt);
  // Page one contains no settled buys; settled evidence exists only on later pages.
  const results = [...Array(13).fill('PENDING'), ...Array(7).fill('UNKNOWN'), undefined,
    ...Array(18).fill('WIN'), ...Array(6).fill('LOSS')];
  await page.reply('assets', historyWithResults(results));
  assert.equal(page.elements(node => node.type === 'Typography.Title' && nodeText(node) === '赢亏比例').length, 1);
  const chart = ratioProgress(page);
  assert.equal(chart.props.percent, 75, '18 wins and 6 losses produce 75%, irrespective of pending and unknown records');
  assert.match(ratioDisplay(chart), /已结算胜率/);
  assert.match(ratioDisplay(chart), /75(?:\.0)?%/);
  assertRatioLegend(page, {win: 18, loss: 6, pending: 13, unknown: 8});
  assert.match(page.text(), /赢\s*18\s*笔[\s·/（(]*75(?:\.0)?%/);
  assert.match(page.text(), /亏\s*6\s*笔[\s·/（(]*25(?:\.0)?%/);
  buyTable(page).props.pagination.onChange(3, 20);
  page.render();
  assert.equal(ratioProgress(page).props.percent, 75, 'changing the history page must not change the chart denominator');
  assertRatioLegend(page, {win: 18, loss: 6, pending: 13, unknown: 8});
  assert.equal(page.pendingCount('control'), 0);
});

test('all-win and all-loss histories display their real 100% and 0% settled win rates', async () => {
  for (const [result, percent, win, loss] of [['WIN', 100, 4, 0], ['LOSS', 0, 0, 4]]) {
    const page = mountPage(receipt);
    await page.reply('assets', historyWithResults(Array(4).fill(result)));
    const chart = ratioProgress(page);
    assert.equal(chart.props.percent, percent);
    assert.match(ratioDisplay(chart), new RegExp(`(?:^|[^\\d])${percent}(?:\\.0)?%`));
    assertRatioLegend(page, {win, loss, pending: 0, unknown: 0});
    assert.match(page.text(), new RegExp(`赢\\s*${win}\\s*笔[\\s·/（(]*${percent}(?:\\.0)?%`));
    assert.match(page.text(), new RegExp(`亏\\s*${loss}\\s*笔[\\s·/（(]*${100 - percent}(?:\\.0)?%`));
  }
});

test('empty or entirely unsettled history has no asserted settled win rate', async () => {
  for (const results of [[], ['PENDING', 'UNKNOWN', undefined]]) {
    const page = mountPage(receipt);
    await page.reply('assets', historyWithResults(results));
    const chart = ratioProgress(page);
    const display = ratioDisplay(chart);
    assert.equal(chart.props.percent, 0, 'the empty chart must avoid an undefined or non-finite percentage');
    assert.equal(chart.props.trailColor, '#f0f0f0', 'an empty chart must not paint a loss segment');
    assert.match(display, /暂无已结算记录/);
    assert.match(display, /—/);
    assert.doesNotMatch(display, /\d+(?:\.\d+)?%/, 'no settled evidence must remain unknown rather than asserting 0%');
    assertRatioLegend(page, {win: 0, loss: 0, pending: results.length ? 1 : 0, unknown: results.length ? 2 : 0});
  }
});

test('a partial or legacy history labels the chart as based on loaded records only', async () => {
  for (const complete of [false, undefined]) {
    const page = mountPage(receipt);
    await page.reply('assets', {...historyWithResults(['WIN', 'WIN', 'LOSS', 'UNKNOWN']), buyHistoryComplete: complete});
    assert.ok(Math.abs(ratioProgress(page).props.percent - 200 / 3) < 1e-10, 'the circle receives the unrounded settled ratio');
    assertRatioLegend(page, {win: 2, loss: 1, pending: 0, unknown: 1});
    assert.match(page.text(), /仅统计已加载记录/, 'the chart must not suggest that partial history represents the whole account');
    assert.equal(page.elements(node => node.type === 'Alert' && node.props.message === '买入历史尚未完整核实').length, 1);
  }
});

test('expired, missing, or failed history clears the previously displayed ratio and counts', async () => {
  for (const scenario of ['expired', 'market-stale', 'missing', 'wallet-missing', 'failed']) {
    const page = mountPage(receipt);
    await page.reply('assets', historyWithResults(['WIN', 'WIN', 'WIN', 'LOSS']));
    assert.equal(ratioProgress(page).props.percent, 75);
    if (scenario === 'expired') {
      page.tick(receipt + 75001);
    } else {
      page.pollAssets(receipt + 60000);
      if (scenario === 'failed') await page.fail('assets', '模拟历史接口不可用');
      else if (scenario === 'market-stale') await page.reply('assets', {
        ...historyWithResults(['WIN', 'WIN', 'WIN', 'LOSS'], receipt + 60000), marketDataObservedAt: receipt / 1000 + 44,
      });
      else await page.reply('assets', {...walletAssets(receipt + 60000),
        wallet: scenario === 'wallet-missing' ? null : walletAssets(receipt + 60000).wallet,
        recentBuys: null, buyHistoryComplete: false, dataStatus: 'PARTIAL'});
    }
    assert.equal(page.elements(node => node.type === 'Progress').length, 0, `${scenario} must not retain the previous chart`);
    assert.doesNotMatch(page.text(), /赢\s*3\s*笔|亏\s*1\s*笔/, `${scenario} must not retain the previous legend`);
    assert.equal(page.pendingCount('control'), 0);
  }
});

test('all loaded buys remain available through client pagination and page size changes', async () => {
  const page = mountPage(receipt);
  await page.reply('assets', buyHistory(45));
  assert.equal(page.elements(node => node.type === 'Typography.Title' && nodeText(node) === '全部买入记录').length, 1);
  let table = buyTable(page);
  assert.equal(table.props.dataSource.length, 45, 'the table must receive every loaded buy, including records beyond ten');
  assert.equal(table.props.pagination.current, 1);
  assert.equal(table.props.pagination.pageSize, 20);
  assert.equal(table.props.pagination.total, 45);
  assert.equal(table.props.pagination.showSizeChanger, true);
  assert.deepEqual(Array.from(table.props.pagination.pageSizeOptions), ['10', '20', '50', '100']);
  assert.match(table.props.pagination.showTotal(45), /已加载 45 笔/);
  table.props.pagination.onChange(3, 20);
  page.render();
  table = buyTable(page);
  assert.equal(table.props.pagination.current, 3);
  const offset = (table.props.pagination.current - 1) * table.props.pagination.pageSize;
  assert.deepEqual(Array.from(table.props.dataSource.slice(offset).map(buy => buy.id)),
    ['buy-41', 'buy-42', 'buy-43', 'buy-44', 'buy-45']);
  table.props.pagination.onChange(1, 50);
  page.render();
  assert.equal(buyTable(page).props.pagination.pageSize, 50);
  assert.equal(page.pendingCount('control'), 0);
});

test('each buy shows its final direction result while pending and unavailable results stay distinct', async () => {
  const page = mountPage(receipt);
  const assets = buyHistory(5);
  assets.recentBuys = assets.recentBuys.map((buy, index) => ({...buy,
    result: ['WIN', 'LOSS', 'PENDING', 'UNKNOWN', undefined][index],
    winningSide: index === 0 ? 'Up' : index === 1 ? 'Down' : null,
  }));
  await page.reply('assets', assets);
  const table = buyTable(page);
  const resultColumn = table.props.columns.find(column => column.dataIndex === 'result');
  assert.ok(resultColumn, 'each buy needs a settlement result column');
  const expected = [['赢', 'green'], ['亏', 'red'], ['待结算', 'processing'], ['待确认', 'default'], ['待确认', 'default']];
  for (const [index, buy] of table.props.dataSource.entries()) {
    const rendered = resultColumn.render(buy.result, buy);
    const tag = rendered.props.children[0];
    assert.equal(nodeText(tag), expected[index][0]);
    assert.equal(tag.props.color, expected[index][1]);
    if (index < 2) assert.match(nodeText(rendered), index === 0 ? /结算方向：涨/ : /结算方向：跌/);
  }
  assert.equal(page.elements(node => node.type === 'Typography.Text' && /不代表已领取/.test(nodeText(node)) &&
    /提前卖出/.test(nodeText(node)) && /手续费/.test(nodeText(node))).length, 1);
});

test('buy pagination survives same-wallet polling and resets on wallet changes or shorter history', async () => {
  const page = mountPage(receipt);
  await page.reply('assets', buyHistory(45));
  buyTable(page).props.pagination.onChange(3, 20);
  page.render();
  page.pollAssets(receipt + 60000);
  await page.reply('assets', buyHistory(46, receipt + 60000));
  assert.equal(buyTable(page).props.pagination.current, 3, 'normal refresh must preserve the selected history page');
  page.pollAssets(receipt + 120000);
  await page.reply('assets', buyHistory(5, receipt + 120000));
  assert.equal(buyTable(page).props.pagination.current, 1, 'a shorter history must not leave an empty page');
  page.pollAssets(receipt + 180000);
  await page.reply('assets', buyHistory(45, receipt + 180000));
  buyTable(page).props.pagination.onChange(2, 20);
  page.render();
  page.pollAssets(receipt + 240000);
  await page.reply('assets', buyHistory(45, receipt + 240000, `0x${'b'.repeat(40)}`));
  assert.equal(buyTable(page).props.pagination.current, 1, 'a new wallet must start from its own first page');
});

test('history completeness is explicit and false or missing completeness always shows a warning', async () => {
  for (const complete of [true, false, undefined]) {
    const page = mountPage(receipt);
    await page.reply('assets', {...buyHistory(25), buyHistoryComplete: complete});
    const label = page.elements(node => node.type === 'Typography.Text' &&
      /已加载 25 笔/.test(nodeText(node)))[0];
    assert.ok(label, 'the loaded count must be visible independently of pagination');
    assert.match(nodeText(label), complete === true ? /历史记录已完整加载/ : /历史记录未完整加载/);
    const warnings = page.elements(node => node.type === 'Alert' && node.props.type === 'warning' &&
      node.props.message === '买入历史尚未完整核实');
    assert.equal(warnings.length, complete === true ? 0 : 1);
    if (complete !== true) assert.match(warnings[0].props.description, /不能视为全部买入/);
  }
});

test('wallet assets refresh independently from preparation and preserve genuine zero cash', async () => {
  const page = mountPage(receipt);
  await page.fail('status', 'Bridge 状态暂不可用');
  await page.reply('assets', walletAssets());
  assert.equal(page.field('钱包现金'), '$0.00');
  assert.equal(page.field('BTC 5/15 分钟持仓市值'), '$1.20');
  assert.equal(page.field('当前钱包'), `0x${'a'.repeat(40)}`);
  assert.equal(page.pendingCount('control'), 0);
  const tables = page.elements(node => node.type === 'Table');
  assert.equal(tables.find(node => node.props.dataSource?.[0]?.asset === 'up-token').props.dataSource[0].quantity, 1.5);
  const buyPrice = tables.find(node => node.props.columns.some(column => column.dataIndex === 'price'))
    .props.columns.find(column => column.dataIndex === 'price').render;
  assert.equal(buyPrice(0.859999914), '86¢');
  assert.equal(buyPrice(null), '—');
});

test('stale cash and valuation disappear between polls and source failures never become zero', async () => {
  const page = mountPage(receipt);
  await page.reply('assets', walletAssets());
  page.tick(receipt + 59000);
  assert.equal(page.field('钱包现金'), '$0.00', 'values fresh on arrival stay visible until the next minute poll');
  page.tick(receipt + 75001);
  assert.equal(page.field('钱包现金'), '—');
  assert.equal(page.field('BTC 5/15 分钟持仓市值'), '—');
  page.pollAssets(receipt + 76000);
  await page.fail('assets', '钱包连接中断');
  assert.equal(page.field('钱包现金'), '—');
  assert.equal(page.field('当前钱包'), '等待同步');
  assert.equal(page.elements(node => node.type === 'Alert' && node.props.message === '钱包资产暂不可用').length, 1);
});

test('wallet change clears previous buys and polling resume does not duplicate reads or mutate trading controls', async () => {
  const page = mountPage(receipt);
  await page.reply('assets', walletAssets());
  page.emit('focus');
  assert.equal(page.pendingCount('assets'), 0, 'focus within a minute of the last read must not refetch assets');
  page.setTime(receipt + 60000);
  page.emit('focus');
  page.emit('online');
  assert.equal(page.pendingCount('assets'), 1);
  await page.reply('assets', {...walletAssets(receipt + 60000, `0x${'b'.repeat(40)}`),
    dataStatus: 'PARTIAL', positions: null, recentBuys: null, positionsValueUsd: null,
    reasons: ['当前 BTC 5 分钟持仓暂时无法完整核实']});
  assert.equal(page.field('当前钱包'), `0x${'b'.repeat(40)}`);
  assert.equal(page.field('BTC 5/15 分钟持仓市值'), '—');
  assert.equal(page.elements(node => node.type === 'Table').some(node => node.props.dataSource?.[0]?.asset === 'up-token'), false);
  assert.equal(page.pendingCount('control'), 0);
  page.unmount();
  page.emit('online');
  assert.equal(page.pendingCount('assets'), 0);
});

test('visibility restoration immediately retries a connection error without a page timer or control mutation', async () => {
  const page = mountPage(receipt);
  await page.fail('status', 'SSH 隧道尚未建立');
  page.setTime(receipt + 20000);
  page.emit('visibilitychange', 'hidden');
  assert.equal(page.pendingCount('status'), 0);
  page.emit('visibilitychange');
  assert.equal(page.pendingCount('status'), 1);
  page.emit('focus');
  page.emit('online');
  assert.equal(page.pendingCount('status'), 1, 'simultaneous resume events share the pending read');
  assert.equal(page.pendingCount('control'), 0);
  await page.reply('status', healthyStatus(receipt + 20000));
  assert.equal(page.field('Bridge 连接'), '在线');
  assert.equal(page.elements(node => node.type === 'Alert' && node.props.message === 'Bridge 状态未知').length, 0);
  page.unmount();
  page.emit('online');
  assert.equal(page.pendingCount('status'), 0);
});

test('resume invalidates old status immediately and respects an in-flight control', async () => {
  const page = mountPage(receipt);
  await page.reply('status', healthyStatus());
  page.setTime(receipt + 20000);
  page.emit('focus');
  assert.equal(page.expiredAlert().length, 1);
  await page.reply('status', healthyStatus(receipt + 20000));
  page.elements(node => node.type === 'Button' && node.props.danger)[0].props.onClick();
  page.emit('online');
  assert.equal(page.pendingCount('status'), 0);
  assert.equal(page.pendingCount('control'), 1);
  await page.reply('control', healthyStatus(receipt + 20000));
});

test('first healthy response between clock ticks never renders an expired status', async () => {
  const page = mountPage(receipt - 700);
  page.setTime(receipt);
  await page.reply('status', healthyStatus());
  assertHealthy(page);
});

test('healthy five-second polling responses do not flash expired status before the next tick', async () => {
  const page = mountPage(receipt);
  await page.reply('status', healthyStatus());
  assertHealthy(page);
  page.tick(receipt + 4000);
  page.poll(receipt + 4500);
  page.setTime(receipt + 4800);
  await page.reply('status', healthyStatus(receipt + 4800));
  assertHealthy(page);
});

test('successful close-control response between ticks retains current status and evidence', async () => {
  const page = mountPage(receipt);
  await page.reply('status', healthyStatus());
  page.setTime(receipt + 900);
  page.elements((node) => node.type === 'Button' && node.props.danger)[0].props.onClick();
  await page.reply('control', healthyStatus(receipt + 900));
  assertHealthy(page);
});

test('a real fifteen-second status lapse still displays the expired alert', async () => {
  const page = mountPage(receipt);
  await page.reply('status', healthyStatus());
  page.tick(receipt + 15001);
  assert.equal(page.expiredAlert().length, 1);
  assert.equal(page.elements((node) => node.type === 'Switch')[0].props.disabled, true);
});

test('a received server timestamp outside the three-second tolerance remains invalid', async () => {
  const page = mountPage(receipt);
  await page.reply('status', healthyStatus(receipt - 4000));
  assert.equal(page.expiredAlert().length, 1);
  assert.equal(page.field('观察方向'), '采样已过期');
});

test('a wall-clock rollback after receipt remains invalid', async () => {
  const page = mountPage(receipt);
  await page.reply('status', healthyStatus());
  page.tick(receipt - 1);
  assert.equal(page.expiredAlert().length, 1);
  assert.equal(page.field('观察方向'), '采样已过期', '时钟回退后采样必须视为过期');
});

const preparationIntent = () => ({schemaVersion: 2, id: `future-btc5m-prepare:${start}`,
  slug: `btc-updown-5m-${start}`, periodStart: start, periodEnd: start + 300, side: 'Up', amountUsd: 1,
  createdAt: start + 65, expiresAt: start + 80, priceObservedAt: start + 65,
  openPrice: 82000, currentPrice: 82001, priceSource: 'binance_spot',
  openPriceSource: 'polymarket_crypto_price_fiveminute_twap60_openPrice', twapLookbackSeconds: 60,
  mode: 'PREPARE_ONLY', noSubmission: true, operatorAuthorized: true,
  authorizationSource: 'USER_REQUEST', claimToken: null, upQuoteCents: 54, downQuoteCents: 46,
  quoteObservedAt: start + 65, selectionSource: 'HIGHER_BUTTON_PRICE'});

test('strategy and preparation controls live inside the assets card and retired cards are gone', async () => {
  const page = mountPage(receipt);
  await page.reply('status', healthyStatus());
  await page.reply('assets', walletAssets());
  assertRetiredCardsGone(page);
  const card = assetsCard(page);
  assert.ok(card, '我的资产模块必须保留');
  assert.equal(within(card, (node) => node.type === 'Select' && node.props.placeholder === '策略未知').length, 1,
    '策略选择必须位于我的资产内');
  assert.equal(within(card, (node) => node.type === 'Switch').length, 1, '自动准备开关必须位于我的资产内');
  assert.equal(within(card, (node) => node.type === 'Button' && node.props.danger).length, 1, '关闭按钮必须位于我的资产内');
  assert.equal(page.field('最终买入'), '浏览器扩展在票据准备好后自动点击（每轮最多一次）');
  assert.equal(page.field('执行器'), '浏览器扩展（自动点击）');
  assert.equal(page.field('实际下单'), '已关闭');
  assert.equal(page.field('下单阻断原因'), '开关已关闭');
  page.elements((node) => node.type === 'Switch')[0].props.onChange(true);
  const enabled = healthyStatus();
  enabled.requestedEnabled = true;
  enabled.mode = 'BLOCKED';
  enabled.blockReasons = ['EXECUTOR_NOT_CONNECTED'];
  enabled.preparation = {...enabled.preparation, enabled: true, state: 'WAITING_SIGNAL', reasons: ['WAITING_CURRENT_SIGNAL']};
  await page.reply('control', enabled);
  assert.equal(page.elements((node) => node.type === 'Switch')[0].props.checked, true);
  assert.equal(page.field('实际下单'), '扩展待机中（票据就绪即自动点击）');
  assert.equal(page.field('下单阻断原因'), '无', 'EXECUTOR_NOT_CONNECTED 是协议常驻标记，不得显示为阻断原因');
});

test('block reason display hides the executor marker and translates only real blockers', async () => {
  const armed = (blockReasons, browserConnected = true) => {
    const status = healthyStatus();
    status.requestedEnabled = true;
    status.mode = 'BLOCKED';
    status.blockReasons = blockReasons;
    status.preflight = {...status.preflight, browserConnected};
    status.preparation = {...status.preparation, enabled: true, state: 'WAITING_SIGNAL', reasons: ['WAITING_CURRENT_SIGNAL']};
    return status;
  };
  const cases = [
    [armed(['EXECUTOR_NOT_CONNECTED', 'STOP_FILE_PRESENT']), '已手动停止（STOP 文件存在）'],
    [armed(['EXECUTOR_NOT_CONNECTED'], false), '浏览器扩展未连接'],
    [armed(['EXECUTOR_NOT_CONNECTED', 'SIGNAL_SOURCE_UNAVAILABLE']), '信号源不可用'],
    [armed(['EXECUTOR_NOT_CONNECTED', 'CONTROL_STATE_WRITE_FAILED', 'SIGNAL_SOURCE_INVALID']),
      '开关状态写入失败；信号源数据无效'],
  ];
  for (const [status, expected] of cases) {
    const page = mountPage(receipt);
    await page.reply('status', status);
    assert.equal(page.field('执行器'), '浏览器扩展（自动点击）');
    assert.equal(page.field('下单阻断原因'), expected);
    assert.equal(page.field('实际下单'),
      status.preflight.browserConnected ? '扩展待机中（票据就绪即自动点击）' : '等待浏览器扩展连接');
    page.unmount();
  }
});

const higherButtonStatus = (flat = false) => {
  const value = healthyStatus();
  const intent = {...preparationIntent(), schemaVersion: 2, side: 'Down', upQuoteCents: 12,
    downQuoteCents: 88, quoteObservedAt: start + 65, selectionSource: 'HIGHER_BUTTON_PRICE',
    currentPrice: flat ? 82000 : 82001};
  if (flat) value.signal = {...value.signal, side: null, current_price: 82000};
  value.preflight = {...value.preflight, selectedSide: 'Down', signalSide: flat ? null : 'Up',
    upQuoteCents: 12, downQuoteCents: 88, preferredSide: 'Down', selectionSource: 'HIGHER_BUTTON_PRICE'};
  value.requestedEnabled = true;
  value.mode = 'BLOCKED';
  value.preparation = {...value.preparation, enabled: true, state: 'READY', reasons: [],
    lastAttempt: {...intent, state: 'READY', claimToken: 'a'.repeat(32),
      updatedAt: start + 65, claimedAt: start + 65, reason: null,
      receipt: {checkedAt: start + 65, marketUrl: `https://future.news/zh/event/btc-updown-5m-${start}`,
        amountUsd: 1, selectedSide: 'Down'}}};
  return value;
};

test('preparation and preflight payloads still render through the status API without the retired cards', async () => {
  const statuses = [];
  const pending = healthyStatus();
  pending.requestedEnabled = true;
  pending.mode = 'BLOCKED';
  pending.preparation = {...pending.preparation, enabled: true, state: 'PENDING', intent: preparationIntent(), reasons: []};
  statuses.push(pending);
  const ready = healthyStatus();
  ready.requestedEnabled = true;
  ready.mode = 'BLOCKED';
  ready.preparation = {...ready.preparation, enabled: true, state: 'READY', reasons: [],
    lastAttempt: {...preparationIntent(), state: 'READY', claimToken: 'a'.repeat(32),
      updatedAt: start + 65, claimedAt: start + 65, reason: null,
      receipt: {checkedAt: start + 65, marketUrl: `https://future.news/zh/event/btc-updown-5m-${start}`,
        amountUsd: 1, selectedSide: 'Up'}}};
  statuses.push(ready);
  const revoked = healthyStatus();
  revoked.preparation.lastAttempt = {...preparationIntent(), schemaVersion: 1, upQuoteCents: null, downQuoteCents: null,
    quoteObservedAt: null, selectionSource: null, state: 'REVOKED',
    updatedAt: start + 65, claimedAt: null, reason: 'PREPARATION_REVOKED', receipt: null};
  statuses.push(revoked);
  statuses.push(higherButtonStatus());
  statuses.push(higherButtonStatus(true));
  const tied = higherButtonStatus();
  tied.preflight = {...tied.preflight, upQuoteCents: 88, preferredSide: null, result: 'BLOCKED',
    sideMatches: false, reasons: ['BUTTON_QUOTES_TIED']};
  statuses.push(tied);
  const blocked = higherButtonStatus();
  blocked.preflight = {...blocked.preflight, result: 'BLOCKED', reasons: ['BROWSER_CHECK_OUTSIDE_ENTRY']};
  statuses.push(blocked);
  for (const status of statuses) {
    const page = mountPage(receipt);
    await page.reply('status', status);
    assertRetiredCardsGone(page);
    const orderText = page.field('实际下单');
    assert.ok(!/已下单|已成交/.test(orderText), '任何准备状态下页面都不得声称已下单');
    assert.ok(['已关闭', '等待浏览器扩展连接', '扩展待机中（票据就绪即自动点击）'].includes(orderText),
      `实际下单显示意外文案: ${orderText}`);
    assert.equal(page.elements((node) => node.type === 'Switch')[0].props.disabled, false);
    page.tick(receipt + 5001);
    page.tick((start + 80) * 1000);
    assertRetiredCardsGone(page);
    page.unmount();
  }
});

test('the page shows the confirmed strategy and switches it only through the bridge confirmation', async () => {
  const page = mountPage(receipt);
  await page.reply('status', {...healthyStatus(), series: '15m', strategy: 'btc15m_counter_1h'});
  const select = () => page.elements((node) => node.type === 'Select' && node.props.placeholder === '策略未知')[0];
  assert.equal(select().props.value, 'btc15m_counter_1h');
  assert.equal(page.field('当前策略'), '15 分钟盘 · 反 1 小时方向（默认）');
  const rule = page.elements((node) => node.type === 'Alert' && /开启后会前往当前策略的市场/.test(node.props.description ?? ''))[0];
  assert.match(rule.props.description, /波动不高于 8 基点\/分钟（R1 高波动过滤）/, 'the 15m rule must state the R1 skip');
  assert.equal(JSON.stringify(select().props.options.map((option) => option.value)),
    '["btc15m_counter_1h","btc15m_plus_4h","btc4h_high_confidence"]', '5 分钟策略不再出现在下拉框');
  select().props.onChange('btc15m_plus_4h');
  assert.equal(page.pendingCount('strategy'), 1);
  await page.reply('strategy', {...healthyStatus(), series: '15m', strategy: 'btc15m_plus_4h', strategySeries: ['15m', '4h']});
  assert.equal(select().props.value, 'btc15m_plus_4h');
  assert.equal(page.field('当前策略'), '15 分钟盘反 1 小时 + 周末 4 小时高把握');
  select().props.onChange('btc15m_counter_1h');
  await page.reply('strategy', healthyStatus());
  assert.equal(select().props.value, undefined, 'an unconfirmed switch leaves the strategy unknown');
  assert.match(page.elements((node) => node.type === 'Alert' && node.props.message === 'Bridge 状态未知')[0].props.description, /策略状态未知/);
});

test('the combined strategy shows the weekend 4h decision or its latest checkpoint evaluation', async () => {
  const page = mountPage(receipt);
  const start = Math.floor(receipt / 1000 / 14400) * 14400;
  const evaluation = {checkpointAt: start + 300, minute: 5, side: 'Down', pUp: 0.03, upAskCents: 8, downAskCents: 93,
    decision: 'SKIP', reason: 'EDGE_TOO_SMALL'};
  await page.reply('status', {...healthyStatus(), series: '15m', strategy: 'btc15m_plus_4h', strategySeries: ['15m', '4h'],
    fourHour: {periodStart: start, weekend: true, decision: null, lastEvaluation: evaluation}});
  assert.equal(page.field('当前策略'), '15 分钟盘反 1 小时 + 周末 4 小时高把握');
  assert.equal(page.field('周末 4 小时判断'), '最近第 5 分钟：模型看跌 97.0% · 卖价 涨 8¢ / 跌 93¢ · 比卖价高不足 3¢');
  page.poll(receipt + 5000);
  await page.reply('status', {...healthyStatus(receipt + 5000), series: '15m', strategy: 'btc15m_plus_4h',
    fourHour: {periodStart: start, weekend: true, decision: {checkpointAt: start + 600, side: 'Up'}, lastEvaluation: null}});
  assert.match(page.field('周末 4 小时判断'), /^本轮已决定买涨（.+ 起 2 分钟内准备，每轮一次）$/);
  page.poll(receipt + 10000);
  await page.reply('status', {...healthyStatus(receipt + 10000), series: '15m', strategy: 'btc15m_counter_1h', fourHour: null});
  assert.equal(page.elements((node) => node.type === 'Descriptions.Item' && node.props.label === '周末 4 小时判断').length, 0);
});

test('the standalone 4h strategy shows its label and checkpoint decision', async () => {
  const page = mountPage(receipt);
  const start = Math.floor(receipt / 1000 / 14400) * 14400;
  await page.reply('status', {...healthyStatus(), series: '4h', strategy: 'btc4h_high_confidence', strategySeries: ['4h'],
    fourHour: {periodStart: start, weekend: true, decision: {checkpointAt: start + 600, side: 'Down'}, lastEvaluation: null}});
  assert.equal(page.field('当前策略'), '4 小时盘 · 周末高把握');
  assert.match(page.field('周末 4 小时判断'), /^本轮已决定买跌（.+ 起 2 分钟内准备，每轮一次）$/);
});

test('paper history loads for the regime card and repaginates through the api', async () => {
  const page = mountPage(receipt);
  const paperRegime = {rule: 'G1 |trend60|>=15bp', minTrend60Bp: 15, resolutionSource: 'binance_15m_estimate',
    baseline: {trades: 3, settled: 2, wins: 1, winRate: 0.5, roiPerDollar: -0.2, totalUsd: -0.4},
    filtered: {trades: 1, settled: 1, wins: 1, winRate: 1, roiPerDollar: 0.5625, totalUsd: 0.5625},
    recent: [], updatedAt: receipt / 1000};
  await page.reply('status', {...healthyStatus(), series: '15m', paperRegime});
  assert.equal(page.pendingCount('paperList'), 1, '纸面影子单记录必须随状态出现而拉取');
  const waiting = page.elements((node) => node.type === 'FutureBtc5mPaperRegime')[0];
  assert.equal(waiting.props.history, null, '响应到达前保持加载占位而不是编造空表');
  const shadow = {schemaVersion: 1, rule: 'G1 |trend60|>=15bp', periodStart: start, side: 'Up',
    priceCents: 64, trend60Bp: 21.3, volatilityBp: 2.1, g1Eligible: true, state: 'RESOLVED', createdAt: start + 160,
    outcome: 'Up', win: true, roi: 0.5625, binanceOpen: 83000.5, binanceClose: 83100.25, resolvedAt: start + 960};
  const firstArgs = await page.reply('paperList', {list: [shadow], total: 3, page: 1, size: 20});
  assert.deepEqual(JSON.parse(JSON.stringify(firstArgs)), [{page: 1, size: 20}]);
  const card = page.elements((node) => node.type === 'FutureBtc5mPaperRegime')[0];
  assert.equal(card.props.history.total, 3);
  assert.equal(card.props.history.loading, false);
  card.props.onHistoryPageChange(2, 50);
  assert.equal(page.pendingCount('paperList'), 1);
  const pageArgs = await page.reply('paperList', {list: [], total: 3, page: 2, size: 50});
  assert.deepEqual(JSON.parse(JSON.stringify(pageArgs)), [{page: 2, size: 50}]);
  page.poll(receipt + 5000);
  const grown = {...paperRegime, baseline: {...paperRegime.baseline, trades: 4, settled: 3}};
  await page.reply('status', {...healthyStatus(receipt + 5000), series: '15m', paperRegime: grown});
  assert.equal(page.pendingCount('paperList'), 1, '新增或结算影子单后必须重新拉取当前页');
  const reloaded = await page.reply('paperList', {list: [], total: 4, page: 2, size: 50});
  assert.deepEqual(JSON.parse(JSON.stringify(reloaded)), [{page: 2, size: 50}], '重新拉取必须保持用户当前翻页位置');
  const failed = page.elements((node) => node.type === 'FutureBtc5mPaperRegime')[0];
  assert.equal(failed.props.history.error, null);
});

test('paper history fetch failures surface as an error without clearing loaded rows', async () => {
  const page = mountPage(receipt);
  const paperRegime = {rule: 'G1 |trend60|>=15bp', minTrend60Bp: 15, resolutionSource: 'binance_15m_estimate',
    baseline: {trades: 1, settled: 1, wins: 1, winRate: 1, roiPerDollar: 0.5625, totalUsd: 0.5625},
    filtered: {trades: 1, settled: 1, wins: 1, winRate: 1, roiPerDollar: 0.5625, totalUsd: 0.5625},
    recent: [], updatedAt: receipt / 1000};
  await page.reply('status', {...healthyStatus(), series: '15m', paperRegime});
  await page.reply('paperList', {list: [], total: 1, page: 1, size: 20});
  const loaded = page.elements((node) => node.type === 'FutureBtc5mPaperRegime')[0];
  assert.equal(loaded.props.history.total, 1);
  page.poll(receipt + 5000);
  const grown = {...paperRegime, baseline: {...paperRegime.baseline, trades: 2}};
  await page.reply('status', {...healthyStatus(receipt + 5000), series: '15m', paperRegime: grown});
  await page.fail('paperList', 'Future Bridge 未连接');
  const errored = page.elements((node) => node.type === 'FutureBtc5mPaperRegime')[0];
  assert.equal(errored.props.history.error, 'Future Bridge 未连接');
  assert.equal(errored.props.history.total, 1, '失败必须保留已加载的记录');
  assert.equal(errored.props.history.loading, false);
});
