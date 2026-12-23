/* Isolated file-management UI checks. Never connects to a real library. */
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const {chromium,firefox,webkit}=require('@playwright/test');
const root=process.env.SOURCE_DIR||path.resolve(__dirname,'..');
(async()=>{
 for(const [name,engine] of Object.entries({chromium,firefox,webkit})){
  const browser=await engine.launch();
  try{
   const page=await browser.newPage({viewport:{width:1280,height:1000}}),errors=[];
   let madeFolder=false,hasFile=false,trash=[],operations=[],uploads=[],uploadBody;
   page.on('pageerror',error=>errors.push(error.message));
   page.on('dialog',dialog=>dialog.accept(dialog.type()==='prompt'?'Added folder':undefined));
   await page.route('http://tagsmith.test/**',async route=>{
    const request=route.request(),url=new URL(request.url()),p=url.pathname;
    const json=data=>route.fulfill({json:data});
    if(request.method()==='POST'){
     assert.equal(request.headers()['x-tagsmith-request'],'1');
     if(/^\/api\/files\/uploads\/[a-f0-9]+\/0$/.test(p)){
      assert.equal(request.headers()['content-type'],'application/octet-stream');return json({ok:true});
     }
     const body=request.postDataJSON();
     if(p==='/api/files/folder'){assert.equal(body.path,'Added folder');madeFolder=true;return json({ok:true});}
     if(p==='/api/files/uploads'){
      assert.equal(body.path,'Added folder');assert.equal(body.files[0].path,'song.flac');uploadBody=body;
      uploads=[{id:'a'.repeat(32),created:1,file_count:body.files.length,total:12,status:'uploading'}];return json({id:'a'.repeat(32)});
     }
     if(p.endsWith('/finish')){hasFile=true;uploads=[];operations=[{id:'1'.repeat(32),action:'upload',status:'complete',processed:1}];return json(operations[0]);}
     if(p==='/api/files/delete-preview'){
      assert.deepEqual(body.paths,['Added folder/song.flac']);return json({token:'b'.repeat(32),files:1,bytes:12,paths:body.paths});
     }
     if(p==='/api/files/delete'){
      hasFile=false;trash=[{id:'2'.repeat(32),created:1,roots:['Added folder/song.flac'],total:12,status:'trashed'}];
      operations=[{id:'2'.repeat(32),action:'trash',status:'complete',processed:1}];return json(operations[0]);
     }
     if(p.endsWith('/restore')){
      hasFile=true;trash[0].status='restored';operations=[{id:'3'.repeat(32),action:'restore',status:'complete',processed:1}];return json(operations[0]);
     }
     if(p.endsWith('/purge')){trash=[];operations=[{id:'4'.repeat(32),action:'purge',status:'complete',processed:1}];return json(operations[0]);}
    }
    if(p==='/api/files/status')return json({operations,uploads,trash,trash_free:100*1024**3});
    if(p==='/api/files'){
     const relative=url.searchParams.get('path')||'';
     return json({path:relative,entries:relative?(hasFile?[{name:'song.flac',path:relative+'/song.flac',folder:false,size:12}]:[]):
      [{name:'old.txt',path:'old.txt',folder:false,size:3},...(madeFolder?[{name:'Added folder',path:'Added folder',folder:true}]:[])]});
    }
    if(p==='/api/browse')return json({path:'',folders:[],tracks:[],total:0,offset:0,limit:200});
    if(p==='/api/folders')return json({path:'',folders:[]});
    if(p==='/api/health')return json({status:'ok',version:'test'});
    if(p==='/')return route.fulfill({contentType:'text/html',body:fs.readFileSync(path.join(root,'src/tagsmith/templates/index.html'))});
    const asset=p.replace('/static/','');
    if(['app.js','files.js','app.css','favicon.svg'].includes(asset))return route.fulfill({body:fs.readFileSync(path.join(root,'src/tagsmith/static',asset)),contentType:asset.endsWith('.js')?'application/javascript':asset.endsWith('.css')?'text/css':'image/svg+xml'});
    return route.fulfill({status:404});
   });
   await page.goto('http://tagsmith.test/');
   await page.getByRole('button',{name:'Manage files',exact:true}).click();
   await page.getByRole('button',{name:'New folder',exact:true}).click();
   await page.getByRole('button',{name:'Added folder/',exact:true}).click();
   await page.getByText('Library / Added folder',{exact:true}).waitFor();
   await page.locator('#files-upload').setInputFiles({name:'song.flac',mimeType:'audio/flac',buffer:Buffer.from('sample audio')});
   await page.getByRole('checkbox',{name:'Select song.flac',exact:true}).check();
   assert.equal(uploadBody.files[0].size,12);
   await page.getByRole('button',{name:'Move selection to Trash',exact:true}).click();
   await page.getByRole('button',{name:'Restore',exact:true}).click();
   await page.getByRole('checkbox',{name:'Select song.flac',exact:true}).waitFor();
   await page.getByRole('button',{name:'Permanently delete trash copy',exact:true}).click();
   await page.getByText('Trash is empty.',{exact:true}).waitFor();
   assert.equal(hasFile,true);assert.deepEqual(errors,[]);
   console.log(name+': folder creation, upload, trash, restore and permanent trash cleanup passed');
  }finally{await browser.close();}
 }
})().catch(error=>{console.error(error);process.exitCode=1;});
