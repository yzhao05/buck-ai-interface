const assert=require('node:assert/strict');
const http=require('node:http');
const fs=require('node:fs/promises');
const path=require('node:path');
const {chromium}=require('../.tmp/browser/node_modules/playwright-core');
(async()=>{
 const root=path.resolve(__dirname,'../frontend');
 const server=http.createServer(async(req,res)=>{
  try{
   const file=path.resolve(root,'.'+(req.url==='/'?'/index.html':req.url.split('?')[0]));
   if(!file.startsWith(root+path.sep))throw Error('Invalid path');
   res.setHeader('Content-Type',({'.js':'text/javascript','.css':'text/css','.html':'text/html','.svg':'image/svg+xml'})[path.extname(file)]||'application/octet-stream');
   res.end(await fs.readFile(file));
  }catch{res.statusCode=404;res.end();}
 });
 await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
 const browser=await chromium.launch({executablePath:'C:/Program Files/Google/Chrome/Application/chrome.exe',headless:true});
 try{
  const page=await browser.newPage({viewport:{width:1440,height:1000}}),errors=[];
  page.on('pageerror',e=>errors.push(e.message));
  await page.route('**/api/**',route=>route.fulfill({json:route.request().url().endsWith('/api/health')?{chat_mode:'deepseek',chat_models:['deepseek','gpt-6.1-terra'],archive_enabled:false,pann_available:false}:{}}));
  await page.goto(`http://127.0.0.1:${server.address().port}/`);
  await page.waitForFunction(()=>state.connected&&activeConversation&&!historyLocked());
  const form=page.locator('#chat-form'),input=page.locator('#chat-input'),toggle=page.locator('#toggle-chat-compose');
  const model=page.getByRole('combobox',{name:'聊天模型'});
  assert.equal(await model.inputValue(),'deepseek');
  await model.selectOption('gpt-6.1-terra');
  const attachments=page.locator('#chat-attachment-choice');
  assert.deepEqual(await attachments.locator('option').allTextContents(),['添加附件','添加图片','添加电路图','添加 PDF','用 OpenAI 整理手册并存入共享知识库']);
  let uploaded=0,polled=0,importOwner;
  await page.route('**/api/manuals/import',route=>{uploaded++;importOwner=route.request().headers()["x-session-id"];return route.fulfill({json:{job_id:'job-id'}});});
  await page.route('**/api/manuals/import/job-id',route=>{polled++;assert.equal(route.request().headers()["x-session-id"],importOwner);return route.fulfill({json:
    polled<=2?{status:'processing',steps:[{stage:'trace',page:3}]}:{status:'completed',steps:[{stage:'save'}],result:{already_saved:false,entries:3,verified:1,unreadable:[{page:4,title:'Faint graph'}]}}});});
  const importChooser=page.waitForEvent('filechooser');
  await attachments.selectOption('manual');
  await (await importChooser).setFiles({name:'manual.pdf',mimeType:'application/pdf',buffer:Buffer.from('%PDF-fixture')});
  await page.locator('#manual-status').filter({hasText:/标定坐标轴并提取曲线.*PDF p. 3/}).waitFor();
  assert.equal(await page.locator('#new-chat').isEnabled(),true);
  assert.equal(await attachments.locator('option[value="manual"]').isDisabled(),true);
  await page.locator('#new-chat').click();
  await page.waitForFunction(prior=>sessionId!==prior,importOwner);
  const nextConversation=await page.evaluate(()=>sessionId);
  assert.equal(await page.locator('#manual-progress').isVisible(),false);
  await page.evaluate(id=>openConversation(id),importOwner);
  await page.locator('#manual-outcome').filter({hasText:'Faint graph'}).waitFor();
  await page.evaluate(id=>openConversation(id),nextConversation);
  assert.equal(await attachments.locator('option[value="manual"]').isEnabled(),true);
  assert.equal(uploaded,1);assert(polled>=2);
  assert.equal(await page.locator('dialog[open]').count(),0);
  const chooser=page.waitForEvent('filechooser');
  await attachments.selectOption('pdf');
  const examplePdf={name:'manual.pdf',text:'[PDF p. 1] Rated current 9 A'};
  await page.route('**/api/chat/pdf',route=>route.fulfill({json:examplePdf}));
  await (await chooser).setFiles({name:'manual.pdf',mimeType:'application/pdf',buffer:Buffer.from('%PDF-fixture')});
  await page.waitForFunction(()=>chatPdf()?.name==='manual.pdf'&&!historyLocked());
  assert.equal(await attachments.inputValue(),'');
  await page.reload();
  await page.waitForFunction(()=>state.connected&&activeConversation&&!historyLocked());
  assert.match(await page.locator('#chat-image-list').innerText(),/manual.pdf/);
  await page.evaluate(()=>{window.BuckHarness.request=async body=>{window.pdfRequest=body;return {mode:body.chat_model,answer:'9 A'};};});
  await page.locator('#send-chat').click();
  await page.waitForFunction(()=>window.pdfRequest&&!state.chatBusy);
  assert.equal(await model.inputValue(),'gpt-6.1-terra');
  assert.equal(await page.evaluate(()=>pdfRequest.chat_model),'gpt-6.1-terra');
  assert.match(await page.locator('.message.assistant').last().innerText(),/GPT-6.1 Terra/);
  await model.selectOption('deepseek');
  assert.deepEqual(await page.evaluate(()=>pdfRequest.pdf),examplePdf);
  assert.equal(await page.evaluate(()=>chatPdf()),null);
  assert.match(await page.locator('.message.user').last().innerText(),/manual.pdf/);
  await input.fill('第一行草稿\n第二行草稿');
  await form.screenshot({path:path.join(__dirname,'../.tmp/composer-expanded.png')});
  const expanded=(await form.boundingBox()).height;
  await toggle.click();
  assert.equal(await input.inputValue(),'第一行草稿\n第二行草稿');
  assert.equal(await toggle.getAttribute('aria-expanded'),'false');
  assert((await form.boundingBox()).height<60);
  assert((await form.boundingBox()).height<expanded/2);
  await input.fill('收起后仍然可以输入文字');
  await form.screenshot({path:path.join(__dirname,'../.tmp/composer-collapsed.png')});
  await page.reload();
  await page.waitForFunction(()=>state.connected&&activeConversation&&!historyLocked());
  assert.equal(await toggle.getAttribute('aria-expanded'),'false');
  assert.equal(await input.inputValue(),'收起后仍然可以输入文字');
  await input.press('End');await input.press('Shift+Enter');
  assert.equal(await toggle.getAttribute('aria-expanded'),'true');
  assert((await input.inputValue()).includes('\n'));
  await toggle.click();
  await page.evaluate(()=>{window.BuckHarness.request=async body=>{window.reviewSent=body;return {mode:'deepseek',answer:'已收到文字'};};});
  await input.fill('单行输入发送测试');await page.locator('#send-chat').click();
  await page.waitForFunction(()=>!state.chatBusy&&window.reviewSent);
  assert.equal(await page.evaluate(()=>reviewSent.message),'单行输入发送测试');
  assert.equal(await toggle.getAttribute('aria-expanded'),'false');
  await page.evaluate(()=>setChatImages([{name:'pixel.png',data_url:'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aWZkAAAAASUVORK5CYII='}]));
  assert(await page.locator('#compact-chat-images').isVisible());
  assert.equal(await page.locator('#compact-chat-images').innerText(),'▧ 1');
  await page.locator('#compact-chat-images').click();
  assert(await page.locator('#chat-image-list').isVisible());
  await toggle.click();await page.locator('#language-toggle').click();
  assert.equal(await toggle.getAttribute('aria-label'),'Expand input box');
  await page.setViewportSize({width:390,height:844});
  await input.fill('手机输入也保持单行 '+ 'longtext'.repeat(50));
  await form.screenshot({path:path.join(__dirname,'../.tmp/composer-mobile.png')});
  const bounds=await form.boundingBox();
  assert(bounds.height<60&&bounds.x>=0&&bounds.x+bounds.width<=390);
  assert(await page.locator('#send-chat').isVisible());
  await toggle.click();
  await page.evaluate(()=>setIdentificationOpen(true));
  for(const language of ['en','zh']){
   if(await page.locator('html').getAttribute('lang')!==language)await page.locator('#language-toggle').click();
   for(const width of [1440,1191,768,390,320]){
    await page.setViewportSize({width,height:1000});
    await page.locator('#reasoning-mode').selectOption('thinking');
    const row=await page.locator('#chat-attachment-choice,#reasoning-mode,#chat-mode,#send-chat').evaluateAll(elements=>elements.map(el=>{const r=el.getBoundingClientRect();return {x:r.x,right:r.right,cy:r.y+r.height/2};}));
    assert(row[0].right<=row[1].x,'Attachment selector stays left of the mode selector');
    assert(Math.abs(row[0].cy-row[1].cy)<2);
    assert(row[2].right<=row[3].x && Math.abs(row[2].cy-row[3].cy)<2,'Model and send stay together');
    if((await form.boundingBox()).width>402){
     assert(row[1].right<=row[2].x && Math.abs(row[0].cy-row[3].cy)<2,'All four controls align on one row');
    }else{
     assert(row[2].cy>row[0].cy,'Narrow composers place model and send together below attachment and mode');
    }
    assert(await page.locator('#reasoning-mode').evaluate(el=>{
     const style=getComputedStyle(el),canvas=document.createElement('canvas'),ctx=canvas.getContext('2d');ctx.font=style.font;
     return el.clientWidth-parseFloat(style.paddingLeft)-parseFloat(style.paddingRight)>=ctx.measureText(el.selectedOptions[0].text).width+20;
    }),'The selected mode needs room for its full label and dropdown arrow');
    assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1));
   }
  }
  assert.deepEqual(errors,[]);
  console.log('PASS: desktop/mobile compact layout, typing/sending, multiline draft, Shift+Enter, reload, attachments and translations');
 }finally{await browser.close();await new Promise(resolve=>server.close(resolve));}
})().catch(e=>{console.error(e);process.exitCode=1;});
