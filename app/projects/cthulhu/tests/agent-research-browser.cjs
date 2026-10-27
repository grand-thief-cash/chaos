// Read-only browser acceptance. Fixture content is explicitly synthetic and never published.
const fs = require('node:fs');
const path = require('node:path');
const http = require('node:http');
const assert = require('node:assert/strict');
const crypto = require('node:crypto');
const home = process.env.HOME;
const playwright = require(process.env.CHAOS_PLAYWRIGHT_MODULE || path.join(home, '.local/share/chaos-test-tools/playwright/node_modules/playwright-core'));
const chromium = require(path.join(home, '.local/share/chaos-test-tools/chromium/node_modules/@sparticuz/chromium'));
const args = process.argv.slice(2);
function option(name, fallback) { const index = args.indexOf(name); return index < 0 ? fallback : args[index + 1]; }
const fixture = args.includes('--fixture');
const requireReport = args.includes('--require-report');
const topic = option('--topic', null);
const checkClocks = args.includes('--check-clocks');
const checkSourceReview = args.includes('--check-source-review');
const snapshotFile = option('--snapshot', null);
const snapshot = snapshotFile ? JSON.parse(fs.readFileSync(snapshotFile)) : null;
const output = path.resolve(option('--out', './logs/agent-research-browser'));
const browserDirectory = path.resolve(option('--browser-dir', './dist/cthulhu/browser'));
fs.mkdirSync(output, {recursive: true, mode: 0o700});
const period = {period: '2026-W43', start_date: '2026-10-19', end_date: '2026-10-25', status: 'partial', completed: 1, total: 3};
const items = [
  {run_id: 'acceptance-fixture', topic_id: 'market', title: '验收样例 · A股市场环境', category: 'market', status: 'running'},
  {run_id: 'acceptance-fixture', topic_id: 'copper', title: '验收样例 · 铜产业链', category: 'industry', status: 'failed', error: '验收样例：原始来源暂时无法访问'},
  {run_id: 'acceptance-fixture', topic_id: 'muyuan', title: '验收样例 · 牧原股份周期跟踪', category: 'company', status: 'succeeded', quality_status: 'data_incomplete', summary: '验收样例：价格企稳条件仍需新证据，保留机会观察。'}
];
const detail = {run_id: 'acceptance-fixture', topic_id: 'muyuan', title: items[2].title, category: 'company', period: period.period, generated_at: '2026-10-27T18:00:00+08:00',
  report: {'报告类型': items[2].title, '总体判断': {'周期位置': '验收样例：供给变化与盈利改善需要分别验证', '主要矛盾': '现有证据不足以确认价格底，继续跟踪相同口径数据。'},
    '机会评估': {'机会线索': ['验收样例：成本改善可能提供盈利修复空间', '验收样例：产能调整需要销量、均重与终端需求共同验证'], '缺失证据': '等待最新正式披露'},
    '入场观察': {'触发条件': '验收样例：价格连续企稳、现金流改善与估值匹配', '当前满足证据': '尚未确认', '失效条件': '供给重新增加且需求未改善'},
    '六项条件明细': [{名称: '价格确认', 状态: '数据不足', 触发条件: '验收样例：连续完整周同口径价格改善'}],
    '指标跟踪': [{名称: '商品猪售价', 频率: '月度', 最新读数: null, 单位: '元/公斤', 统计日期: null, 状态: '数据不足', 解释: '验收样例，无真实行情数值', 数据质量: '未核验', 来源: '仅供界面验收'}],
    '情景分析': [{情景: '价格修复', 触发条件: '验证需求与出栏变化', 反证: '补栏过快抵消产能减少'}],
    '待验证清单': ['下一次正式经营公告'], '数据质量审计': {版本: '数据不完整', 缺口: ['验收样例，非真实研究']},
    '来源清单': [{来源名称: '验收用占位来源', URL: 'https://example.org/acceptance-only', 核验状态: '未核验'}],
    '计算结果': [], '口径与免责': ['验收样例，不作为研究结论']},
  artifacts: {report: 'fixture-only/report.json'}, validation: {passed: true, warnings: ['some cited sources have not been read in full by the model'], limitations: ['URL reachability does not prove a source supports the claim; numerical and textual evidence still require review.']}};
let server;
let base = option('--base-url', 'http://192.168.31.72:8083');
async function serveFixture() {
  server = http.createServer((request, response) => {
    const url = new URL(request.url, 'http://127.0.0.1');
    if (request.method !== 'GET') {response.writeHead(405); response.end(); return;}
    if (url.pathname.startsWith('/hermes-api/')) {
      const requestedTopic = decodeURIComponent(url.pathname.split('/').pop());
      const value = snapshot
        ? url.pathname.endsWith('/periods') ? {data: {items: snapshot.periods}}
          : url.pathname.includes('/reports/') ? {data: snapshot.reports[requestedTopic]} : {data: snapshot.period}
        : url.pathname.endsWith('/periods') ? {data: {items: [period]}}
          : url.pathname.includes('/reports/') ? {data: detail} : {data: {...period, reports: items}};
      setTimeout(() => {response.writeHead(200, {'Content-Type': 'application/json; charset=utf-8'}); response.end(JSON.stringify(value));}, 180);
      return;
    }
    const requested = path.resolve(browserDirectory, '.' + decodeURIComponent(url.pathname));
    if (!requested.startsWith(browserDirectory + path.sep) && requested !== browserDirectory) {response.writeHead(403); response.end(); return;}
    const file = fs.existsSync(requested) && fs.statSync(requested).isFile() ? requested : path.join(browserDirectory, 'index.html');
    const types = {'.js': 'text/javascript', '.css': 'text/css', '.html': 'text/html; charset=utf-8', '.png': 'image/png', '.ico': 'image/x-icon', '.json': 'application/json'};
    response.writeHead(200, {'Content-Type': types[path.extname(file)] || 'application/octet-stream'}); fs.createReadStream(file).pipe(response);
  });
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  base = 'http://127.0.0.1:' + server.address().port;
}
(async () => {
  if (fixture) await serveFixture();
  if (!process.env.FONTCONFIG_PATH && fs.existsSync('/etc/fonts/fonts.conf')) process.env.FONTCONFIG_PATH = '/etc/fonts';
  const localFont = path.join(home, '.local/share/chaos-test-tools/fonts/msyh.ttc');
  if (fs.existsSync(localFont)) await chromium.font(localFont);
  const browser = await playwright.chromium.launch({executablePath: process.env.CHROME_BIN || await chromium.executablePath(), headless: true, args: ['--no-sandbox', '--disable-dev-shm-usage', '--disable-gpu']});
  const context = await browser.newContext({viewport: {width: 1440, height: 1050}, locale: 'zh-CN', timezoneId: 'Asia/Shanghai'});
  const page = await context.newPage();
  const consoleErrors = [], pageErrors = [], requests = [], failures = [];
  page.on('console', message => {if (message.type() === 'error') consoleErrors.push(message.text());});
  page.on('pageerror', error => pageErrors.push(error.message));
  page.on('response', response => {
    if (response.url().includes('/hermes-api/')) requests.push({url: response.url(), method: response.request().method(), status: response.status()});
  });
  page.on('requestfailed', request => {if (request.url().includes('/hermes-api/')) failures.push({url: request.url(), reason: request.failure()?.errorText});});
  if (fixture) await context.route('**/*', route => {
    if (new URL(route.request().url()).origin === base) return route.continue();
    return route.fulfill({status: 200, contentType: 'application/json', body: JSON.stringify({notices: [], items: [], facts: [], data: {notices: [], items: []}})});
  });
  const started = Date.now();
  const navigation = await page.goto(base + '/agent-research', {waitUntil: 'domcontentloaded', timeout: 30000});
  assert.equal(navigation.status(), 200);
  await page.locator('h1').filter({hasText: '周期研究'}).waitFor();
  if (fixture) await page.getByRole('status').filter({hasText: '正在读取'}).first().waitFor();
  const api = base + '/hermes-api/api/v1/research';
  const catalogResponse = await page.request.get(api + '/periods');
  assert.equal(catalogResponse.status(), 200, 'catalog API status');
  const catalog = (await catalogResponse.json()).data.items;
  await page.waitForTimeout(700);
  let selected = null, headings = [];
  if (catalog.length) {
    await page.locator('.period').first().waitFor();
    const periodResponse = await page.request.get(api + '/periods/' + encodeURIComponent(catalog[0].period));
    assert.equal(periodResponse.status(), 200, 'period API status');
    const entries = (await periodResponse.json()).data.reports;
    selected = entries.find(item => item.status === 'succeeded' && (!topic || item.topic_id === topic));
    if (selected) {
      await page.locator('button.report-card').filter({hasText: selected.title}).first().click();
      await page.locator('.report-header h2').filter({hasText: selected.title}).waitFor();
      const reportResponse = await page.request.get(api + '/reports/' + encodeURIComponent(selected.run_id) + '/' + encodeURIComponent(selected.topic_id));
      assert.equal(reportResponse.status(), 200, 'report API status');
      const envelope = (await reportResponse.json()).data;
      const body = envelope.report;
      assert.ok(body['总体判断'], 'overall conclusion');
      assert.ok(body['机会评估'], 'opportunity assessment');
      assert.ok(body['入场观察'], 'entry observations');
      headings = await page.locator('.report-section > h3').allTextContents();
      assert.deepEqual(headings.slice(0, 3), ['总体判断', '机会评估', '入场观察']);
      if (checkClocks) {
        const display = value => new Intl.DateTimeFormat('sv-SE', {timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hourCycle: 'h23'}).format(new Date(value));
        const metadata = await page.locator('.report-meta').innerText();
        assert.ok(metadata.includes('研究生成：' + display(body['生成时间'])), 'original research clock must remain distinct');
        assert.ok(metadata.includes('归档发布：' + display(envelope.generated_at)), 'archive clock label');
      }
      if (checkSourceReview) {
        const sources = page.locator('.report-section').filter({has: page.getByRole('heading', {name: '来源清单', exact: true})});
        const originalClaim = await sources.innerText();
        assert.ok(originalClaim.includes('S8') && originalClaim.includes('模型原始核验声明') && originalClaim.includes('仅搜索摘要'));
        const audit = page.locator('.report-section').filter({has: page.getByRole('heading', {name: '数据质量审计', exact: true})});
        for (const summary of await audit.locator('summary').all()) {
          if (await summary.isVisible()) await summary.click();
        }
        const auditText = await audit.innerText();
        assert.ok(auditText.includes('来源证据复核') && auditText.includes('执行证据归档路径') && auditText.includes('人工复核意见'));
        const validation = page.locator('.report-section').filter({has: page.getByRole('heading', {name: '程序校验范围', exact: true})});
        assert.ok((await validation.innerText()).includes('候选阈值'), 'manual review remains readable');
        await sources.screenshot({path: path.join(output, 'source-review.png')});
        await audit.screenshot({path: path.join(output, 'audit-review.png')});
      }
      const before = page.url();
      await page.locator('.section-nav button').filter({hasText: '入场观察'}).click();
      assert.equal(page.url(), before, 'section navigation must remain on report');
      await page.evaluate(() => window.scrollTo(0, 0));
      const citations = await page.locator('.report-section a').evaluateAll(links => links.map(link => ({href: link.href, rel: link.rel})));
      assert.ok(citations.every(link => /^https?:/.test(link.href) && link.rel.includes('noopener')));
    } else if (requireReport) assert.fail('No published report yet');
  } else if (requireReport) assert.fail('No research period yet');
  await page.screenshot({path: path.join(output, 'desktop.png'), fullPage: true});
  const mobile = await context.newPage();
  mobile.on('pageerror', error => pageErrors.push(error.message));
  mobile.on('console', message => {if (message.type() === 'error') consoleErrors.push(message.text());});
  await mobile.setViewportSize({width: 390, height: 844});
  await mobile.goto(page.url(), {waitUntil: 'domcontentloaded'});
  if (selected) await mobile.locator('.report-header h2').waitFor();
  else await mobile.waitForTimeout(700);
  await mobile.screenshot({path: path.join(output, 'mobile-catalog.png'), fullPage: false});
  if (selected) {
    await mobile.locator('.reader').evaluate(element => element.scrollIntoView({block: 'start'}));
    await mobile.screenshot({path: path.join(output, 'mobile-reader.png'), fullPage: false});
  }
  const layout = await mobile.evaluate(() => ({viewport: innerWidth, document: document.documentElement.scrollWidth, reader: document.querySelector('.reader')?.getBoundingClientRect().width}));
  assert.ok(layout.document <= layout.viewport + 1, 'mobile layout overflows viewport');
  assert.ok(requests.length && requests.every(request => request.method === 'GET' && request.status === 200));
  assert.equal(failures.length, 0, 'Hermes API failures');
  assert.deepEqual(pageErrors, [], 'browser page errors');
  assert.deepEqual(consoleErrors, [], 'browser console errors');
  const result = {passed: true, mode: snapshot ? 'production report snapshot, isolated UI' : fixture ? 'synthetic acceptance fixture' : 'live read-only', base, started_at: new Date(started).toISOString(), completed_at: new Date().toISOString(), periods: catalog.length, selected, headings, original_and_archive_clocks_checked: checkClocks, corrected_source_review_checked: checkSourceReview, api_responses: requests, console_errors: consoleErrors, page_errors: pageErrors, mobile_layout: layout, screenshots: fs.readdirSync(output).filter(name => name.endsWith('.png'))};
  fs.writeFileSync(path.join(output, 'acceptance.json'), JSON.stringify(result, null, 2));
  console.log(JSON.stringify(result, null, 2));
  await browser.close(); if (server) await new Promise(resolve => server.close(resolve));
})().catch(error => {console.error(error.stack || error); if (server) server.close(); process.exit(1);});
