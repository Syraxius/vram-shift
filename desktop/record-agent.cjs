// Run from desktop with node record-agent.cjs /path/to/new/recording-directory
// Record only this browser context. No access to the user's existing windows.
const { chromium } = require('playwright');
const fs = require('node:fs'), path = require('node:path');
const dir = path.resolve(process.argv[2]);
const out = path.resolve('../build/captures', path.basename(dir));
const delay = ms => new Promise(r=>setTimeout(r,ms));
const file = name => path.join(dir,name);
function read(name) {
  try { return JSON.parse(fs.readFileSync(file(name+'.json'),'utf8')) } catch { return null }
}
(async()=>{
  for(let n=0;n<1200 && !read('status');n++) await delay(300);
  if(read('status')?.phase !== 'ready') throw Error('Start a new fixture first');
  fs.mkdirSync(out,{recursive:true});
  const b=await chromium.launch();
  try {
    const size={width:1280,height:720};
    const ctx=await b.newContext({viewport:size,recordVideo:{dir:out,size}});
    const page=await ctx.newPage();
    await page.route('**/*',route=>{
      const {host,pathname}=new URL(route.request().url());
      if(host!=='demo.local')return route.abort();
      if(pathname==='/') return route.fulfill({path:'record-agent.html',contentType:'text/html'});
      if(pathname==='/mark.svg')return route.fulfill({path:'public/mark.svg',contentType:'image/svg+xml'});
      if(/^\/(still|[0-9]{1,2})\.png$/.test(pathname))return route.fulfill({path:file(pathname.slice(1)),contentType:'image/png'});
      return route.abort();
    });
    page.on("pageerror",e=>console.error(e.message));
    await page.goto('http://demo.local/');
    const video=page.video();
    let prev,done=false;
    fs.writeFileSync(file('recording'),'started',{flag:'wx'});
    for(let n=0;n<3600;n++){
      const info=read('status');
      if(info) {
        await page.evaluate(args=>window.live(...args),[info,read('step'),read('gpu')]);
        if(info.phase!==prev) {
          console.log(info.phase);
          prev=info.phase;
          await page.screenshot({path:path.join(out,prev+'.png')});
        }
        if(info.phase==='failed') break;
        if(info.phase==='finished') {done=true; await delay(8000);break;}
      }
      await delay(180);
    }
    await ctx.close();
    if(!done) throw Error('Incomplete capture');
    await video.saveAs(path.join(out,'live.webm'));
  } finally { await b.close() }
})().catch(err=>{console.error(err.message);process.exitCode=1});
