/* Upload anonymous records through the real fault form and capture each response. */
'use strict';
const assert = require('node:assert/strict');
const crypto = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');
const {setTimeout: delay} = require('node:timers/promises');
const {parseArgs} = require('node:util');

const {values} = parseArgs({options: {
  url: {type: 'string', default: process.env.TEST_BASE_URL || 'http://127.0.0.1:8000'},
  lab: {type: 'string', default: __dirname},
  input: {type: 'string', default: 'blind'},
  reference: {type: 'string', default: 'reference/healthy_C.csv'},
  out: {type: 'string', default: 'browser'},
}});
const repo = path.resolve(__dirname, '../..');
const {chromium} = require(require.resolve('playwright-core', {paths: [repo, path.join(repo, '.tmp/browser')]}));
const lab = path.resolve(values.lab);
const source = path.resolve(lab, values.input);
const reference = path.resolve(lab, values.reference);
const out = path.resolve(lab, values.out);
const library = path.join(repo, 'backend/assets/buck_fault_signatures.json');
const sha = file => crypto.createHash('sha256').update(fs.readFileSync(file)).digest('hex');

async function upload(page, selector, file, isReference) {
  const pending = page.waitForResponse(response => {
    const url = new URL(response.url());
    return response.request().method() === 'POST' && url.pathname.endsWith('/api/datasets')
      && (url.searchParams.get('reference_purpose') === 'fault') === isReference;
  });
  const [response] = await Promise.all([pending, page.locator(selector).setInputFiles(file)]);
  assert.equal(response.status(), 200, await response.text());
  const dataset = await response.json();
  assert.equal(dataset.sha256, sha(file), 'The uploaded content differs from the input file.');
  return dataset;
}

async function main() {
  const files = fs.readdirSync(source).filter(name => /^Run_[a-f0-9]+\.csv$/.test(name)).sort();
  assert(files.length, 'No anonymous Run_*.csv waveforms found in ' + source);
  const libraryHash = sha(library);
  fs.mkdirSync(out, {recursive: true});
  for (const name of files) {
    assert(!fs.existsSync(path.join(out, path.parse(name).name + '.json')), 'Use a new output directory to preserve prior evidence.');
  }
  const launch = process.env.CHROME_PATH ? {executablePath: process.env.CHROME_PATH} : {channel: 'chrome'};
  const browser = await chromium.launch({...launch, headless: true});
  try {
    const page = await browser.newPage({viewport: {width: 1600, height: 1000}});
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.goto(values.url);
    await page.waitForSelector('#send-chat:not([disabled])');
    let ref, lastUpload = 0;
    for (const name of files) {
      // The workspace allows eight uploads per minute, including the reference.
      await delay(Math.max(0, lastUpload + 10100 - Date.now()));
      lastUpload = Date.now();
      const current = await upload(page, '#csv-file', path.join(source, name), false);
      await page.waitForFunction(expected => document.querySelector('#file-name').textContent === expected, name);
      await page.waitForSelector('#send-chat:not([disabled])');
      if (!ref) {
        await page.locator('#comparison-mode').selectOption('compare');
        await page.locator('#fault-panel > summary').click();
        ref = await upload(page, '#fault-file', reference, true);
      }
      await page.waitForSelector('#fault-run:not([disabled])');
      const pending = page.waitForResponse(r => r.request().method() === 'POST'
        && new URL(r.url()).pathname.endsWith('/api/fault-diagnosis'));
      const [response] = await Promise.all([pending, page.locator('#fault-run').click()]);
      assert.equal(response.status(), 200, await response.text());
      const sent = response.request().postDataJSON();
      assert.equal(sent.dataset_id, current.dataset_id);
      assert.equal(sent.reference_dataset_id, ref.dataset_id);
      const result = await response.json();
      assert(['normal', 'abnormal', 'inconclusive'].includes(result.status));
      const box = page.locator('#fault-result');
      await box.waitFor();
      assert.deepEqual(errors, []);
      assert.equal(sha(library), libraryHash, 'Local calibration changed during the run.');
      const record = {sample: name, source: 'Chrome form upload and diagnosis', sha256: current.sha256,
        reference_sha256: ref.sha256, calibration_sha256: libraryHash,
        response: result, display: await box.innerText()};
      fs.writeFileSync(path.join(out, path.parse(name).name + '.json'),
        JSON.stringify(record, null, 2) + '\n', {flag: 'wx'});
      console.log(name, result.status, result.interpretation, result.candidates.join(', '));
    }
  } finally {
    await browser.close();
  }
}

main().catch(error => { console.error(error); process.exitCode = 1; });
