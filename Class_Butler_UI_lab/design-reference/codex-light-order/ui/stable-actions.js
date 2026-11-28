/* Progressive enhancement only: original endpoints, payloads and server validation remain authoritative. */
(()=>{
  'use strict';
  const nativeFetch=window.fetch.bind(window);
  let busy=false,generation=0;
  const uiOnly='.ui-task-meta,.ui-role-label,.ui-status-legend,.ui-inline-status,.ui-ripple,.ui-stable-status,.studio-select-trigger';
  const logical=node=>node.nodeType===1&&node.matches('.studio-select')?node.querySelector('select'):node;
  const ignored=node=>node.nodeType===1&&node.matches('script,'+uiOnly);
  const realChildren=node=>[...node.childNodes].filter(child=>!ignored(child));
  function key(node){
    node=logical(node);if(!node)return '';
    if(node.nodeType!==1)return '';
    if(node.id)return 'id:'+node.id;
    if(node.matches('article.line'))return 'message:'+node.classList.contains('mine')+':'+node.querySelector('.sender')?.textContent+':'+node.querySelector('.bubble')?.textContent;
    if(node.matches('article'))return 'article:'+(node.querySelector(':scope>.muted')?.textContent||'')+':'+(node.querySelector('h2,h3,.dm-text')?.textContent||'');
    if(node.matches('form'))return 'form:'+(node.getAttribute('action')||'')+':'+[...node.querySelectorAll('input[type=hidden]:not([name=csrfmiddlewaretoken]):not([name=request_id])')].map(el=>el.name+'='+el.value).join('&');
    if(node.matches('input,textarea,select'))return node.tagName+':'+node.getAttribute('name');
    if(node.matches('button'))return 'button:'+node.name+':'+node.value+':'+node.textContent.trim();
    if(node.matches('a[href]'))return 'link:'+node.getAttribute('href');
    if(node.matches('time'))return 'time:'+node.textContent;
    return '';
  }
  function compatible(a,b){a=logical(a);return a&&a.nodeType===b.nodeType&&(a.nodeType!==1||a.tagName===b.tagName);}
  function attrs(current,next){
    const extra=[...current.classList].filter(name=>name.startsWith('ui-')||name.startsWith('studio-'));
    const classes=[...new Set([...next.classList,...extra])].join(' ');
    if(current.getAttribute('class')!==classes&&(classes||current.hasAttribute('class')))current.setAttribute('class',classes);
    for(const attr of [...current.attributes]){
      if(attr.name==='class'||attr.name==='style'||attr.name.startsWith('data-ui-')||attr.name==='aria-busy')continue;
      if(!next.hasAttribute(attr.name))current.removeAttribute(attr.name);
    }
    for(const attr of next.attributes){
      if(attr.name!=='class'&&attr.name!=='style'&&current.getAttribute(attr.name)!==attr.value)current.setAttribute(attr.name,attr.value);
    }
  }
  function morph(current,next){
    current=logical(current);
    if(current.nodeType!==1){if(current.nodeValue!==next.nodeValue)current.nodeValue=next.nodeValue;return;}
    // Preserve the live editor, focus, selection and any text typed while a request is running.
    const editor=current.matches('textarea,input:not([type=hidden]):not([type=checkbox]):not([type=radio])');
    const value=editor?current.value:null;
    attrs(current,next);
    if(current.matches('.rail'))return;
    if(current.matches('input')){if(current.type==='hidden')current.value=next.value;return;}
    if(current.matches('textarea'))return;
    children(current,next);
    if(editor)current.value=value;
    if(current.matches('select')){current.value=next.value;if(current.classList.contains('studio-native-select')){current.tabIndex=-1;current.setAttribute('aria-hidden','true');}window.StudioControls?.sync(current);}
  }
  function children(current,next){
    const old=realChildren(current),fresh=realChildren(next),used=new Set();
    let cursor=old[0]||null;
    for(const node of fresh){
      const identity=key(node);
      let same=old.find(candidate=>!used.has(candidate)&&compatible(candidate,node)&&(identity?key(candidate)===identity:!key(candidate)));
      if(same){used.add(same);morph(same,node);}else{same=node.cloneNode(true);same.querySelectorAll?.('script').forEach(script=>script.remove());}
      if(same!==cursor)current.insertBefore(same,cursor);
      cursor=same.nextSibling;while(cursor&&ignored(cursor))cursor=cursor.nextSibling;
    }
    old.forEach(node=>{if(!used.has(node)&&node.parentNode===current)node.remove();});
  }
  function status(text,error=false){
    let node=document.querySelector('.ui-stable-status');
    if(!node){node=document.createElement('div');node.className='ui-stable-status';node.setAttribute('role','status');node.setAttribute('aria-live','polite');document.body.append(node);}
    clearTimeout(node.quietTimer);node.textContent=text;node.dataset.error=String(error);node.hidden=false;
    if(!error)node.quietTimer=setTimeout(()=>node.hidden=true,2400);
    if(parent!==window)parent.postMessage({type:'studio-inline-status',text,error},location.origin);
  }
  function hasDraft(doc){return [...doc.scripts].some(script=>script.textContent.includes("if(!confirm('切换班级将放弃当前未完成的草稿"));}
  let classHasDraft=hasDraft(document);
  function decorateClassColors(){
    const palette=[['#548b9c','#e2eff3','#304f60'],['#8b80ac','#eee9f5','#514769'],['#b18a69','#f4ece2','#705139'],['#688f83','#e6f0eb','#3f6157'],['#8292b5','#e8edf7','#475a7c'],['#aa8398','#f5e9ef','#754e65']];
    document.querySelectorAll('.room-row:not(.assistant-row),.class-row,.class-card,.ui-class-card').forEach(row=>{
      const name=(row.dataset.name||row.querySelector('h2,.row-title')?.textContent||'').trim();if(!name)return;
      let hash=0;for(const char of name)hash=(hash*31+char.charCodeAt(0))>>>0;
      const index=/物流/.test(name)?0:/计算机/.test(name)?1:2+hash%(palette.length-2);
      if(row.dataset.uiClassTone===String(index))return;
      row.dataset.uiClassTone=String(index);
      ['--class-accent','--class-tint','--class-ink'].forEach((property,i)=>row.style.setProperty(property,palette[index][i]));
      const avatar=row.querySelector('.group-avatar:not(.assistant-avatar)');if(avatar)avatar.dataset.uiClassTone=String(index);
    });
  }
  function patch(doc,{send=false}={}){
    const main=document.querySelector('main.messenger'),fresh=doc.querySelector('main.messenger');
    if(!main||!fresh)throw Error('会话状态已变化，请检查登录状态后再操作');
    const scrollNodes=[...document.querySelectorAll('#history,#task-scroll,.workspace-scroll,.room-list')];
    const positions=scrollNodes.map(node=>({node,top:node.scrollTop,left:node.scrollLeft}));
    const active=document.activeElement;
    const history=document.getElementById('history');
    const nearEnd=history&&history.scrollHeight-history.scrollTop-history.clientHeight<80;
    const anchor=history&&[...history.querySelectorAll('article')].find(node=>node.getBoundingClientRect().bottom>history.getBoundingClientRect().top);
    const anchorTop=anchor?.getBoundingClientRect().top;
    // Never replace main/history/feed/composer: original listeners and polling closures keep their nodes.
    morph(main,fresh);document.title=doc.title;classHasDraft=hasDraft(doc);
    window.StudioControls?.scan();decorateClassColors();
    positions.forEach(({node,top,left})=>{if(node.isConnected){node.scrollTop=top;node.scrollLeft=left;}});
    if(history){if(send||nearEnd)history.scrollTop=history.scrollHeight;else if(anchor?.isConnected)history.scrollTop+=anchor.getBoundingClientRect().top-anchorTop;}
    if(active?.isConnected&&document.activeElement!==active)active.focus({preventScroll:true});
    document.dispatchEvent(new CustomEvent('studio:updated'));
  }
  function eligible(form){
    return form instanceof HTMLFormElement&&form.closest('main.messenger')&&form.method.toLowerCase()==='post'&&!form.matches('.rail-logout,#thinking-form')&&form.enctype!=='multipart/form-data';
  }
  async function submit(form,button){
    if(busy||document.querySelector('#thinking-form[data-ui-busy=true]')){if(button?.getAttribute('aria-busy')!=='true')button?.classList.remove('ui-sending');return;}
    const endpoint=new URL(button?.getAttribute('formaction')||form.getAttribute('action')||location.href,location.href);
    if(endpoint.origin!==location.origin)return;
    const data=new FormData(form);if(button?.name)data.append(button.name,button.value);
    const editor=form.querySelector('textarea[name=text]'),sent=editor?.value;
    const sends=!!editor;busy=true;generation++;document.documentElement.dataset.uiUpdating='true';
    button?.setAttribute('aria-busy','true');button?.setAttribute('aria-disabled','true');button?.classList.add('ui-sending');
    const initialUrl=location.href;
    try{
      const response=await nativeFetch(endpoint.href,{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/x-www-form-urlencoded;charset=UTF-8','X-Requested-With':'XMLHttpRequest'},body:new URLSearchParams(data)});
      if(!response.ok)throw Error('操作未完成，请检查当前状态后重试（'+response.status+'）');
      const resultUrl=new URL(response.url||initialUrl,location.href);
      const doc=new DOMParser().parseFromString(await response.text(),'text/html');
      if(resultUrl.origin!==location.origin||!doc.querySelector('main.messenger'))throw Error('登录状态已变化，请重新登录；当前输入已保留');
      if(resultUrl.pathname!==location.pathname){
        // Genuine route changes keep the original destination and normal page initialization.
        location.assign(resultUrl.href);return;
      }
      patch(doc,{send:sends});
      if(resultUrl.href!==location.href)history.replaceState(history.state,'',resultUrl.href);
      if(editor?.isConnected&&editor.value===sent)editor.value='';
      const validation=doc.querySelector('.error-box,.errorlist,[role=alert]');
      status(validation?'请检查页面中的提示':sends?'消息已发送':'已更新',!!validation);
      if(!document.activeElement?.isConnected)document.querySelector('.thread-head h2')?.focus({preventScroll:true});
    }catch(error){status(error.name==='TypeError'?'连接中断，输入已保留。请核实是否成功后再操作':error.message||'暂时无法更新，请核实当前状态后再操作',true);}
    finally{busy=false;generation++;delete document.documentElement.dataset.uiUpdating;button?.removeAttribute('aria-busy');button?.removeAttribute('aria-disabled');button?.classList.remove('ui-sending');}
  }
  document.addEventListener('submit',event=>{
    if(event.defaultPrevented||!eligible(event.target))return;
    event.preventDefault();void submit(event.target,event.submitter);
  });
  // Replace the original one-time class/restart listeners with delegation so their server state stays current.
  document.addEventListener('change',event=>{
    const select=event.target;if(!select.matches('#class-id-select'))return;
    event.stopImmediatePropagation();
    if(busy){select.form.reset();window.StudioControls?.sync(select);return;}
    if(classHasDraft&&!confirm('切换班级将放弃当前未完成的草稿，确定切换？')){select.form.reset();window.StudioControls?.sync(select);select.blur();return;}
    void submit(select.form,null);
  },true);
  document.addEventListener('click',event=>{
    const button=event.target.closest('#restart-btn');if(!button)return;
    event.stopImmediatePropagation();event.preventDefault();
    if(!busy&&confirm('放弃当前草稿，重新开始？'))void submit(button.form,button);
  },true);
  async function taskView(url,push){
    if(busy)return;busy=true;generation++;
    try{const response=await nativeFetch(url,{credentials:'same-origin',headers:{'X-Requested-With':'XMLHttpRequest'}});if(!response.ok||response.redirected)throw Error('暂时无法切换任务列表');
      patch(new DOMParser().parseFromString(await response.text(),'text/html'));
      if(push)history.pushState(history.state,'',url);
      document.getElementById('task-list').dataset.view=new URL(url,location.href).searchParams.get('view')==='done'?'done':'pending';
      status(document.getElementById('task-list').dataset.view==='done'?'已切换到已完成':'已切换到待处理');
    }catch(error){status(error.message,true);}finally{busy=false;generation++;}
  }
  document.addEventListener('click',event=>{
    const link=event.target.closest('.task-pane .tabs a[href]');if(!link||event.button!==0||event.ctrlKey||event.metaKey||event.shiftKey||event.altKey||event.defaultPrevented)return;
    const url=new URL(link.href,location.href);if(url.origin!==location.origin||url.pathname!==location.pathname)return;
    event.preventDefault();void taskView(url.href,true);
  });
  addEventListener('popstate',()=>{if(location.pathname==='/tasks/'&&document.getElementById('task-list'))void taskView(location.href,false);});
  // The original background refreshes keep running, but merge keyed nodes instead of clearing a feed.
  ['feed','task-list'].forEach(id=>{
    const node=document.getElementById(id);if(!node)return;
    node.replaceChildren=function(...nodes){const fresh=document.createElement('div');fresh.append(...nodes);children(this,fresh);decorateClassColors();};
  });
  // Drop polls started before/during a mutation, so an older response cannot undo the new UI state.
  window.fetch=async function(input,options){
    let poll=false;try{const url=new URL(typeof input==='string'?input:input.url,location.href);poll=url.origin===location.origin&&url.pathname===location.pathname&&url.searchParams.get('fragment')==='1'&&(!options?.method||options.method==='GET');
      if(poll&&url.pathname==='/tasks/'){url.searchParams.set('view',document.getElementById('task-list').dataset.view);input=url.href;}
    }catch{}
    if(!poll)return nativeFetch(input,options);
    const version=generation;const during=busy;const response=await nativeFetch(input,options);
    if(!response.ok||response.redirected)return new Response('',{status:response.ok?401:response.status});
    // Wait for the whole body before checking the generation; slow body delivery can also race a POST.
    const html=await response.text();
    if(during||busy||version!==generation){const node=document.getElementById(location.pathname==='/tasks/'?'task-list':'feed');return new Response(node?.innerHTML||'',{status:200,headers:{'Content-Type':'text/html'}});}
    return new Response(html,{status:response.status,headers:{'Content-Type':'text/html'}});
  };
  let queued=false;
  new MutationObserver(()=>{if(queued)return;queued=true;queueMicrotask(()=>{queued=false;decorateClassColors();});}).observe(document.body,{subtree:true,childList:true});
  decorateClassColors();
  window.UIStable={patch,submit,decorateClassColors,get busy(){return busy;}};
})();
