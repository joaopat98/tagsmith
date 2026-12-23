"use strict";
(() => {
  const fm = {path: "", selected: new Set(), uploading: false, running: false, loading:false, request:0, watched: new Set(), changed: false};
  const size = bytes => bytes >= 1024**3 ? (bytes/1024**3).toFixed(2)+" GB" : bytes >= 1024**2 ? (bytes/1024**2).toFixed(1)+" MB" : (bytes/1024).toFixed(1)+" KB";
  const message = text => { $("#files-message").textContent = text; };
  const failure = exception => { $("#files-error").textContent = exception.message; };
  const button = (text, action, disabled=false) => node("button", {class:"quiet", text, disabled, onclick:()=>Promise.resolve().then(action).catch(failure)});
  function controls() {
    $("#files-delete").disabled = fm.loading || fm.uploading || fm.running || !fm.selected.size;
    $("#files-delete-folder").disabled = fm.loading || fm.uploading || fm.running || !fm.path;
    $("#files-new-folder").disabled = fm.loading || fm.uploading || fm.running;
    $("#files-upload").disabled = $("#files-folder-upload").disabled = fm.loading || fm.uploading || fm.running;
  }
  async function browse(path=fm.path) {
    if (fm.uploading) return;
    const sequence=++fm.request;fm.loading=true;controls();
    try {
    $("#files-error").textContent = "";
    let result;
    try { result = await api("/api/files?path="+encodeURIComponent(path)); }
    catch(e) { if(path && e.message.includes("no longer exists")) return browse(""); throw e; }
    if(sequence!==fm.request)return;
    fm.path=result.path;fm.selected.clear();
    $("#files-location").textContent = "Library / " + (fm.path || "root");
    $("#files-up").disabled = !fm.path;
    $("#files-list").replaceChildren(...result.entries.map(entry => {
      const checkbox=node("input", {type:"checkbox", "aria-label":"Select "+entry.name, onchange:event=>{
        if(event.target.checked)fm.selected.add(entry.path);else fm.selected.delete(entry.path);controls();
      }});
      return node("div", {class:"managed-file"}, checkbox,
        entry.folder ? button(entry.name+"/",()=>browse(entry.path)) : node("span",{text:entry.name}),
        node("span",{class:"muted",text:entry.folder?"Folder":size(entry.size)}));
    }));
    if(!result.entries.length)$("#files-list").append(node("p",{class:"muted",text:"This folder is empty."}));
    controls();
    } finally { if(sequence===fm.request){fm.loading=false;controls();} }
  }
  async function poll() {
    const data=await api("/api/files/status");fm.running=data.operations.some(op=>op.status==="running");controls();
    $("#files-operations").replaceChildren(...data.operations.map(op=>node("div",{class:"file-operation"},
      node("strong",{text:op.action+" — "+op.status}),node("span",{text:"Processed "+op.processed+" items"}),
      op.error?node("p",{class:"error-text",text:op.error+" Copies and staged files were retained. Some files may already have been added or removed; review before retrying."}):null)));
    if(!data.operations.length)$("#files-operations").textContent="No file operations yet.";
    $("#files-pending").replaceChildren(...data.uploads.map(upload=>node("div",{class:"file-operation"},
      node("span",{text:upload.files.length+" files · "+size(upload.total)+" · "+upload.status}),
      button("Discard staged upload",async()=>{
        if(!confirm("Discard this staged upload? Files already added to the library will stay."))return;
        await api(`/api/files/uploads/${upload.id}/discard`,{});await poll();
      },fm.running||fm.uploading))));
    if(!data.uploads.length)$("#files-pending").textContent="No unfinished uploads.";
    $("#files-trash-space").textContent="Free space on the trash/data disk: "+size(data.trash_free);
    $("#files-trash").replaceChildren(...data.trash.map(trash=>node("div",{class:"file-operation"},
      node("strong",{text:trash.roots.join(", ")}),node("span",{class:"muted",text:trash.status+" · "+size(trash.total)+" · "+new Date(trash.created*1000).toLocaleString()}),
      ["trashed","partial","backed-up"].includes(trash.status)?button("Restore",async()=>{
        if(!confirm("Restore these items to their original paths? Existing different files will not be overwritten."))return;
        watch(await api(`/api/files/trash/${trash.id}/restore`,{}));
      },fm.running):null,
      button("Permanently delete trash copy",async()=>{
        if(!confirm("Permanently delete this trash copy? This cannot be undone. Library files will not be changed."))return;
        watch(await api(`/api/files/trash/${trash.id}/purge`,{}));
      },fm.running))));
    if(!data.trash.length)$("#files-trash").textContent="Trash is empty.";
    for(const operation of data.operations)if(fm.watched.has(operation.id)&&operation.status!=="running"){
      fm.watched.delete(operation.id);fm.changed=true;
      message(operation.status==="complete"?"File operation complete.":"Operation stopped. See the details below.");
      if(!fm.uploading)await browse();
    }
  }
  function watch(operation){fm.watched.add(operation.id);fm.running=true;controls();message("Working in the background. You can close this dialog; do not stop the service.");poll().catch(failure);}
  async function moveToTrash(paths){
    $("#files-error").textContent="";
    const plan=await api("/api/files/delete-preview",{paths});
    if(!confirm(`Move ${plan.files} files (${size(plan.bytes)}) to Trash?\n\n${plan.paths.join("\n")}\n\nA complete verified copy will be saved before removal.`))return;
    watch(await api("/api/files/delete",{token:plan.token}));
  }
  async function upload(event){
    const files=[...event.target.files];if(!files.length)return;
    if(fm.loading||fm.uploading||fm.running)return;
    fm.uploading=true;controls();$("#files-error").textContent="";$("#files-progress").hidden=false;
    let uploadId;
    try{
      const payload=await api("/api/files/uploads",{path:fm.path,files:files.map(file=>({path:file.webkitRelativePath||file.name,size:file.size}))});uploadId=payload.id;
      const total=files.reduce((sum,file)=>sum+file.size,0);let sent=0;
      for(let index=0;index<files.length;index++)for(let offset=0;offset<files[index].size;offset+=8*1024**2){
        message("Uploading "+files[index].name+". Keep this tab open until uploading finishes.");
        const chunk=files[index].slice(offset,offset+8*1024**2);
        const response=await fetch(`/api/files/uploads/${uploadId}/${index}?offset=${offset}`,{method:"POST",headers:{"X-Tagsmith-Request":"1","Content-Type":"application/octet-stream"},body:chunk});
        const data=await response.json();if(!response.ok)throw Error(data.error||"Upload failed");
        sent+=chunk.size;$("#files-progress").value=total?sent/total*100:100;
      }
      watch(await api(`/api/files/uploads/${uploadId}/finish`,{}));
    }catch(e){failure(e);message(uploadId?"Uploaded chunks were retained. Check unfinished uploads before retrying.":"No upload was started.");}
    finally{fm.uploading=false;event.target.value="";$("#files-progress").hidden=true;controls();poll().catch(failure);}
  }
  $("#manage-files-button").addEventListener("click",async()=>{
    if(state.busy)return;$("#files-dialog").showModal();
    try{await browse(state.path);await poll();}catch(e){failure(e);}
  });
  $("#files-up").onclick=()=>browse(fm.path.split("/").slice(0,-1).join("/")).catch(failure);
  $("#files-root").onclick=()=>browse("").catch(failure);
  $("#files-refresh").onclick=()=>Promise.all([browse(),poll()]).catch(failure);
  $("#files-upload").onchange=upload;$("#files-folder-upload").onchange=upload;
  $("#files-delete").onclick=()=>moveToTrash([...fm.selected]).catch(failure);
  $("#files-delete-folder").onclick=()=>moveToTrash([fm.path]).catch(failure);
  $("#files-new-folder").onclick=async()=>{
    const name=prompt("New folder name:");if(!name)return;
    try{await api("/api/files/folder",{path:(fm.path?fm.path+"/":"")+name});fm.changed=true;await browse();}catch(e){failure(e);}
  };
  $("#files-dialog").addEventListener("close",async()=>{
    if(!fm.changed)return;
    if(state.dirty.size||state.artwork!==undefined){notify("Library files changed. Your tag edits were kept; refresh when ready.");return;}
    state.folders.clear();
    let path=state.path;
    try{await api("/api/files?path="+encodeURIComponent(path));}catch{path="";}
    await loadFolder(path,0,true);fm.changed=false;
  });
  window.addEventListener("beforeunload",event=>{if(fm.uploading){event.preventDefault();event.returnValue="";}});
  setInterval(()=>{if($("#files-dialog").open)poll().catch(failure);},2000);
})();
