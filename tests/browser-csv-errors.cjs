const assert = require('node:assert/strict');
const path = require('node:path');
const { chromium } = require('../.tmp/browser/node_modules/playwright-core');

(async () => {
  const browser = await chromium.launch({
    executablePath: process.env.CHROME_PATH || 'C:/Program Files/Google/Chrome/Application/chrome.exe',
    headless: true
  });
  try {
    const page = await browser.newPage();
    const errors = [];
    page.on('pageerror', e => errors.push(e.message));
    let response;
    await page.route('**/*', route => {
      const {pathname} = new URL(route.request().url());
      if (pathname === '/api/health') return route.fulfill({json:{chat_mode:'deepseek',archive_enabled:false}});
      if (pathname === '/api/datasets') return route.fulfill(response);
      if (pathname.startsWith('/api/')) return route.fulfill({json:{}});
      return route.fulfill({path:path.join(__dirname,'../frontend',pathname === '/' ? 'index.html' : pathname)});
    });
    await page.goto('http://127.0.0.1:5501/');
    await page.waitForFunction(() => state.connected && activeConversation && !historyLocked());
    const importFile = (name = 'scope.csv', contents = 't,i,v\n0,1,2') =>
      page.evaluate(([n,c]) => importData(new File([c], n)), [name, contents]);
    assert.match((await importFile('scope.txt')).error, /\.csv 文件/);
    assert.match((await importFile('scope.csv','')).error, /文件为空/);
    for (const [status, hint] of [[401,'身份验证'],[403,'拒绝访问'],[408,'接收请求超时'],
      [413,'大小限制'],[429,'过于频繁'],[500,'内部错误'],[502,'有效的后端响应'],[503,'服务暂不可用'],[504,'网关等待']]) {
      response = {status,body:'<html>proxy</html>',contentType:'text/html'};
      const {error} = await importFile();
      assert.ok(error.includes('HTTP '+status+' · POST /api/datasets') && error.includes(hint), error);
    }
    response = {status:422,json:{detail:'CSV 至少需要 30 行数据。'}};
    assert.match((await importFile()).error, /422[\s\S]+30 行/);
    response = {status:200,body:'<html>login</html>',contentType:'text/html'};
    assert.match((await importFile()).error, /响应内容与接口格式不符/);
    for (const offline of [true, false]) {
      await page.route('**/api/datasets', route => route.abort('failed'), {times:1});
      await page.evaluate(offline => Object.defineProperty(navigator,'onLine',{configurable:true,value:!offline}),offline);
      const {error} = await importFile();
      assert.ok(error.includes(offline ? '离线状态' : '未收到 HTTP 响应'), error);
    }
    await page.evaluate(() => delete navigator.onLine);
    const uploaded = {dataset_id:'test',filename:'scope.csv',sha256:'a'.repeat(64),rows:30,
      columns:['t','i','v'],suggested_mapping:{time:'t',current:'i',voltage:'v'}};
    response = {json:uploaded};
    await page.route('**/api/analyze', route => route.fulfill({status:422,json:{detail:'时间、电流、电压、PWM 必须映射到不同列。'}}));
    assert.match((await importFile()).error, /已接收，波形检查失败[\s\S]+\/api\/analyze[\s\S]+不同列/);
    assert.equal(await page.locator('#file-name').textContent(), 'scope.csv');
    assert.ok(await page.locator('#mapping-details').evaluate(el => el.open));
    await page.locator('#language-toggle').click();
    assert.match(await page.locator('#notice-text').textContent(), /CSV received, but waveform validation failed/);

    // Spend most of the budget uploading, then stall while fetching the waveform.
    await page.clock.install();
    await page.evaluate(data => {
      const realFetch = window.fetch;
      window.fetch = async (url, options) => {
        if (url.endsWith('/api/datasets')) {
          await new Promise(resolve => setTimeout(resolve, 80000));
          options.signal.throwIfAborted();
          return Response.json(data);
        }
        if (url.endsWith('/api/analyze')) {
          window.analysisStarted = true;
          return new Promise((resolve,reject) => options.signal.addEventListener('abort', () => reject(options.signal.reason), {once:true}));
        }
        return realFetch(url, options);
      };
      window.pendingImport = importData(new File(['t,i,v\n0,1,2'], 'scope.csv'));
    },uploaded);
    await page.clock.fastForward(80000);
    await page.waitForFunction(() => window.analysisStarted, null, {polling:50});
    await page.clock.fastForward(39000);
    assert.ok(await page.evaluate(() => state.busy));
    await page.clock.fastForward(1000);
    assert.match(await page.evaluate(async () => (await pendingImport).error), /已接收，波形检查失败\n导入已达到 2 分钟上限/);
    assert.equal(await page.evaluate(() => state.busy), false);
    // The assistant's local-file route must also release a stalled CSV read.
    await page.evaluate(() => {
      const file = {id:'local-csv:'+'b'.repeat(64),name:'local.csv',relative_path:'local.csv'};
      const fetchBefore = window.fetch;
      window.fetch = (url,options) => {
        if (!url.endsWith('/api/local-csv/file')) return fetchBefore(url,options);
        return new Promise((resolve,reject) => options.signal.addEventListener('abort', () => {
          window.csvReadAborted = true;
          reject(options.signal.reason);
        },{once:true}));
      };
      const action = {assets:{csv_id:file.id},local_csv_files:[file]};
      window.localRead = prepareConfigurationExtras(action,{}).then(() => 'unexpected success', e => e.message);
    });
    await page.clock.fastForward(120000);
    assert.match(await page.evaluate(() => localRead), /导入已达到 2 分钟上限/);
    assert.ok(await page.evaluate(() => window.csvReadAborted));
    assert.equal(await page.locator('#file-name').textContent(), 'scope.csv');
    assert.deepEqual(errors, []);
    console.log('CSV import diagnostics and shared deadline passed');
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode=1; });
