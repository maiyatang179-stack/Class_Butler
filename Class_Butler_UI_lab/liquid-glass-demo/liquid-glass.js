(()=>{
  'use strict';
  const root=document.documentElement;
  const reduced=matchMedia('(prefers-reduced-motion: reduce)');
  const bodyNode=document.body;
  const classRoles=(bodyNode.dataset.uiClassRoles||'').trim().split(/\s+/).filter(Boolean);
  const initialRole=bodyNode.dataset.uiAdmin==='true'?'admin':classRoles.includes('teacher')?'teacher':classRoles.includes('monitor')?'monitor':bodyNode.hasAttribute('data-ui-class-roles')?'student':'teacher';
  let motion=true,role=initialRole,contrast='clear',refreshQueued=false;
  const thinkingRequests=new WeakSet();
  const controls='button,a[href],input[type="submit"],input[type="button"],summary';
  const cards='.workspace-scroll .card,.task-pane .card,.dm-card,.notice-card,.confirm-card';
  const paths={
    tasks:'<circle cx="12" cy="12" r="8.5"/><path d="m8 12 2.6 2.6L16 9"/>',
    chats:'<path d="M20 11.5a8 8 0 0 1-8 8c-1.5 0-2.8-.3-4-.9L4 20l1.3-4.1A8 8 0 1 1 20 11.5Z"/><path d="M8 11h.1M12 11h.1M16 11h.1"/>',
    assistant:'<path d="m12 3 2.5 6.5L21 12l-6.5 2.5L12 21l-2.5-6.5L3 12l6.5-2.5L12 3Z"/>',
    classes:'<rect x="4" y="4" width="6" height="6" rx="1.5"/><rect x="14" y="4" width="6" height="6" rx="1.5"/><rect x="4" y="14" width="6" height="6" rx="1.5"/><rect x="14" y="14" width="6" height="6" rx="1.5"/>',
    homework:'<path d="M8 4h9a2 2 0 0 1 2 2v15H7a2 2 0 0 1-2-2V7a3 3 0 0 1 3-3Z"/><path d="M5 17h14M9 8h6M9 11h5"/>',
    event:'<rect x="4" y="5" width="16" height="16" rx="3"/><path d="M8 3v4m8-4v4M4 10h16M8 14h3"/>',
    team:'<circle cx="9" cy="8" r="3"/><path d="M3 20v-2a6 6 0 0 1 12 0v2m2-15a3 3 0 0 1 0 6m2 9v-2a5 5 0 0 0-3-4"/>',
    material:'<path d="m12 3 8 4.5v9L12 21l-8-4.5v-9L12 3Z"/><path d="m4 7.5 8 4.5 8-4.5M12 12v9M8 5.3l8 4.5"/>',
    pending:'<circle cx="12" cy="12" r="8.5"/><path d="M12 7v5l3 2"/>',
    ack:'<path d="m7 12 3 3 7-7"/><circle cx="12" cy="12" r="9"/>',
    overdue:'<path d="m12 3 10 18H2L12 3Z"/><path d="M12 9v5m0 3h.01"/>',
    done:'<circle cx="12" cy="12" r="9"/><path d="m7 12 3 3 7-7"/>',
    closed:'<rect x="4" y="4" width="16" height="5" rx="1.5"/><path d="M6 9v11h12V9M10 13h4"/>',
    layers:'<path d="m12 3 10 5-10 5L2 8l10-5Zm-9 9 9 5 9-5M3 16l9 5 9-5"/>'
  };
  function icon(name){return '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'+(paths[name]||paths.classes)+'</svg>';}
  function allowed(){return motion&&!reduced.matches;}
  function settings(){root.classList.toggle('ui-no-motion',!allowed());document.body.dataset.uiRole=role;document.body.dataset.uiContrast=contrast;document.querySelectorAll('.ui-role-label').forEach(label=>{const text={teacher:'老师工作空间',monitor:'学委工作空间',student:'学生工作空间',admin:'管理员工作空间'}[role];if(label.textContent!==text)label.textContent=text;});}
  function decorateControls(scope=document){
    scope.querySelectorAll(controls).forEach(control=>{
      if(control.dataset.uiControl)return;control.dataset.uiControl='1';control.dataset.uiMotion=control.matches('button,.btn,.rail a,.room-row,.tabs a')?'press-ripple-focus':'press-focus';control.classList.add('ui-control');
      if(control.tagName==='A'&&!control.matches('.btn,.rail a,.room-row,.tabs a,.back'))control.classList.add('ui-text-link');
    });
    scope.querySelectorAll('input:not([type="hidden"]),select,textarea').forEach(control=>control.classList.add('ui-input'));
  }
  function decorateNav(){
    document.querySelectorAll('.rail a').forEach(link=>{if(link.dataset.uiIcon)return;const key=link.href.includes('/tasks')?'tasks':link.href.includes('/assistant')?'assistant':link.href.includes('/chats')?'chats':'classes';const old=link.querySelector('i');if(old){old.innerHTML=icon(key);link.dataset.uiIcon='1';}});
    document.querySelectorAll('.thread-head').forEach(head=>{if(head.querySelector('.ui-role-label'))return;const label=document.createElement('span');label.className='ui-role-label';label.textContent='工作空间';head.insertBefore(label,head.querySelector('h2')?.nextSibling||null);});
  }
  function stateFor(card){
    const info=[...card.querySelectorAll(':scope > p,:scope > small,:scope > .dm-foot > span,:scope > .actions > span,:scope > .actions > form > span')].map(el=>el.textContent.trim()).join(' ');
    if(/已取消|已归档|不需要处理/.test(info))return 'closed';
    if(card.querySelector('.tag-ok')&&!/已发布/.test(card.querySelector('.tag-ok').textContent))return 'done';
    if(/自报完成|已完成|已到场|已提交/.test(info)&&!/未完成/.test(info))return 'done';
    if(/已逾期|已过截止/.test(info))return 'overdue';
    if(/已收到|已确认/.test(info)||card.querySelector('.tag-warn'))return 'ack';
    return 'pending';
  }
  function typeFor(text){if(/组队|结对|小组|课堂展示/.test(text))return ['team','分组协作'];if(/集合|活动|操场|考试|到场/.test(text))return ['event','活动安排'];if(/材料|缴费|报名|问卷/.test(text))return ['material','材料收集'];return ['homework','任务通知'];}
  function decorateTask(card){
    const state=stateFor(card);
    const title=card.querySelector('h2,h3,.dm-text')?.textContent||'';
    const [type,label]=typeFor(title);
    if(card.dataset.uiState===state&&card.dataset.uiType===type&&card.querySelector('.ui-task-meta'))return;
    card.dataset.uiState=state;card.dataset.uiType=type;card.classList.add('ui-task-card');
    let meta=card.querySelector(':scope > .ui-task-meta');
    if(!meta){meta=document.createElement('div');meta.className='ui-task-meta';card.prepend(meta);}
    const names={pending:'待确认',ack:'已收到 · 待完成',overdue:'已逾期',done:'已完成',closed:'已结束'};
    meta.innerHTML='<span class="ui-task-type" data-type="'+type+'">'+icon(type)+label+'</span><span class="ui-state-pill">'+icon(state)+names[state]+'</span>';
  }
  function decorateTasks(){
    document.querySelectorAll('#task-list article.card,.dm-card,.notice-card,.task-pane .on-behalf-card').forEach(decorateTask);
    const list=document.getElementById('task-list');
    if(list&&!document.querySelector('.ui-status-legend')){const legend=document.createElement('div');legend.className='ui-status-legend';legend.setAttribute('aria-label','任务状态颜色说明');legend.innerHTML='<span style="--legend-color:var(--ui-blue)"><i></i>待确认</span><span style="--legend-color:var(--ui-amber)"><i></i>已收到</span><span style="--legend-color:var(--ui-red)"><i></i>逾期</span><span style="--legend-color:var(--ui-green)"><i></i>完成</span>';list.before(legend);}
  }
  function decorateOverview(){
    if(location.pathname!=='/classes/'||document.body.classList.contains('ui-overview'))return;
    const grid=document.querySelector('.workspace-scroll > .grid');if(!grid)return;
    const items=[...grid.querySelectorAll(':scope > .card')];if(!items.length)return;
    const counts=items.map(card=>Number(card.querySelector('p')?.textContent.match(/\d+/)?.[0]||0));
    document.body.classList.add('ui-overview');
    items.forEach((card,index)=>{
      card.classList.add('ui-class-card');
      const id=document.createElement('div');id.className='ui-class-index';id.textContent=card.querySelector('h2')?.textContent.includes('计算机')?'COMPUTER SCIENCE / 班级工作空间':'LOGISTICS / 班级工作空间';card.prepend(id);
      const count=document.createElement('strong');count.className='ui-class-count';count.textContent=String(counts[index]);
      const caption=document.createElement('span');caption.className='ui-class-caption';caption.textContent='项学生待办尚未完成';
      const paragraph=card.querySelector('p');paragraph?.after(count,caption);
    });
    const hero=document.createElement('section');hero.className='ui-overview-hero';hero.setAttribute('aria-label','班级工作概览');
    hero.innerHTML='<div><div class="ui-hero-eyebrow">CLASSROOM WORKSPACE</div><h2>班级之间，<br><em>从容有序。</em></h2><p>每一条通知，每一个进度。<br>把日常班务，安排得更从容。</p></div><div class="ui-hero-art"><div class="ui-glass-ring" aria-hidden="true"></div><div class="ui-glass-note"><span>学生待办 '+icon('layers')+'</span><strong>'+counts.reduce((a,b)=>a+b,0)+'</strong><small>项学生待办尚未完成</small></div><div class="ui-hero-chip">'+icon('classes')+items.length+' 个班级 · 同一处掌握</div></div>';
    grid.before(hero);
  }
  function enhance(){decorateControls();decorateNav();decorateTasks();decorateOverview();settings();}
  function queueEnhance(){if(refreshQueued)return;refreshQueued=true;requestAnimationFrame(()=>{refreshQueued=false;enhance();});}
  const sheenTimes=new WeakMap();
  function sheen(control){if(!allowed()||control.disabled||control.getAttribute('aria-disabled')==='true'||control.matches('summary'))return;const now=performance.now();if(now-(sheenTimes.get(control)||0)<900)return;sheenTimes.set(control,now);control.classList.remove('ui-sheen');void control.offsetWidth;control.classList.add('ui-sheen');setTimeout(()=>control.classList.remove('ui-sheen'),800);}
  function ripple(control,x,y){
    if(!allowed()||control.disabled||control.getAttribute('aria-disabled')==='true')return;
    if(!control.matches('button,.btn,.rail a,.room-row,.tabs a'))return;
    const bounds=control.getBoundingClientRect();if(!bounds.width||!bounds.height)return;
    const size=Math.max(bounds.width,bounds.height)*2.1;
    const node=document.createElement('span');node.className='ui-ripple';node.setAttribute('aria-hidden','true');node.style.width=node.style.height=size+'px';node.style.left=(x-bounds.left-size/2)+'px';node.style.top=(y-bounds.top-size/2)+'px';control.append(node);setTimeout(()=>node.remove(),650);
  }
  document.addEventListener('pointerdown',event=>{if(event.button&&event.pointerType==='mouse')return;const control=event.target.closest(controls);if(!control||control.disabled||control.getAttribute('aria-disabled')==='true'||!allowed())return;control.classList.add('ui-pressed');ripple(control,event.clientX,event.clientY);},{passive:true});
  function release(){document.querySelectorAll('.ui-pressed').forEach(control=>control.classList.remove('ui-pressed'));}
  document.addEventListener('pointerup',release,{passive:true});document.addEventListener('pointercancel',release,{passive:true});addEventListener('blur',release);
  document.addEventListener('keydown',event=>{if(!allowed()||event.repeat||![' ','Enter'].includes(event.key))return;const control=event.target.closest(controls);if(control&&!control.disabled&&control.getAttribute('aria-disabled')!=='true')control.classList.add('ui-pressed');});
  document.addEventListener('keyup',event=>{if([' ','Enter'].includes(event.key))release();});
  document.addEventListener('pointerover',event=>{const control=event.target.closest(controls);if(control&&!control.contains(event.relatedTarget))sheen(control);},{passive:true});
  document.addEventListener('focusin',event=>{const control=event.target.closest(controls);if(control)sheen(control);});
  document.addEventListener('click',event=>{if(event.detail!==0)return;const control=event.target.closest(controls);if(!control)return;const bounds=control.getBoundingClientRect();ripple(control,bounds.left+bounds.width/2,bounds.top+bounds.height/2);});
  document.addEventListener('submit',event=>{const button=event.submitter;if(button)button.classList.add('ui-sending');});
  function inlineStatus(form,text,error=false){
    let status=form.querySelector('.ui-inline-status');
    if(!status){status=document.createElement('span');status.className='ui-inline-status';status.setAttribute('role','status');status.setAttribute('aria-live','polite');form.append(status);}
    clearTimeout(status.uiQuietTimer);delete status.dataset.quiet;status.textContent=text;status.dataset.error=String(error);
    if(!error&&text!=='正在保存')status.uiQuietTimer=setTimeout(()=>status.dataset.quiet='true',2300);
    if(parent!==window)parent.postMessage({type:'studio-inline-status',text,error},location.origin);
  }
  document.addEventListener('submit',async event=>{
    const form=event.target;if(!form.matches('#thinking-form'))return;
    event.preventDefault();if(thinkingRequests.has(form))return;
    if(window.UIStable?.busy){event.stopImmediatePropagation();return;}
    const button=form.querySelector('#thinking-btn');if(!button)return;
    const payload=new URLSearchParams(new FormData(form));
    thinkingRequests.add(form);button.setAttribute('aria-busy','true');button.setAttribute('aria-disabled','true');form.dataset.uiBusy='true';
    inlineStatus(form,'正在保存');
    try{
      const endpoint=new URL(form.getAttribute('action')||location.href,location.href);
      if(endpoint.origin!==location.origin)throw new Error('提交地址异常，请刷新页面');
      const response=await fetch(endpoint.href,{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/x-www-form-urlencoded;charset=UTF-8','X-Requested-With':'XMLHttpRequest'},body:payload});
      if(!response.ok)throw new Error('保存未完成，请重试');
      const documentNext=new DOMParser().parseFromString(await response.text(),'text/html');
      const fresh=documentNext.getElementById('thinking-form');const freshButton=fresh?.querySelector('#thinking-btn');
      if(!fresh||!freshButton)throw new Error('会话已更新，请刷新页面后重试');
      const enabled=freshButton.getAttribute('aria-pressed')==='true';
      button.setAttribute('aria-pressed',String(enabled));
      for(const name of ['long','short']){const current=button.querySelector('.'+name),next=freshButton.querySelector('.'+name);if(current&&next)current.textContent=next.textContent;}
      form.querySelector('input[name=value]').value=fresh.querySelector('input[name=value]').value;
      const requestId=fresh.querySelector('input[name=request_id]')?.value;
      if(requestId)document.querySelectorAll('.assistant-window input[name=request_id]').forEach(input=>input.value=requestId);
      const token=fresh.querySelector('input[name=csrfmiddlewaretoken]')?.value;
      if(token)document.querySelectorAll('.assistant-window input[name=csrfmiddlewaretoken]').forEach(input=>input.value=token);
      let hint=form.querySelector('.ai-hint');const newHint=fresh.querySelector('.ai-hint');
      if(newHint){if(!hint){hint=document.createElement('span');hint.className='ai-hint';button.after(hint);}if(hint.innerHTML!==newHint.innerHTML)hint.innerHTML=newHint.innerHTML;}else if(hint){hint.remove();}
      inlineStatus(form,enabled?'深度思考已开启':'深度思考已关闭');
      button.classList.add('ui-saved');setTimeout(()=>button.classList.remove('ui-saved'),380);
    }catch(error){inlineStatus(form,error.message||'暂时无法保存，请重试',true);}
    finally{thinkingRequests.delete(form);button.removeAttribute('aria-busy');button.removeAttribute('aria-disabled');button.classList.remove('ui-sending');delete form.dataset.uiBusy;}
  },{capture:true});
  let reflectionFrame=0,pending=null;
  document.addEventListener('pointermove',event=>{if(event.pointerType==='touch'||!allowed())return;const card=event.target.closest(cards+',.ui-hero-art');if(!card)return;pending={card,x:event.clientX,y:event.clientY};if(reflectionFrame)return;reflectionFrame=requestAnimationFrame(()=>{reflectionFrame=0;if(!pending)return;const {card,x,y}=pending;const bounds=card.getBoundingClientRect();card.style.setProperty('--ui-glass-x',((x-bounds.left)/bounds.width*100)+'%');card.style.setProperty('--ui-glass-y',((y-bounds.top)/bounds.height*100)+'%');card.style.setProperty('--ui-reflection','.8');pending=null;});},{passive:true});
  document.addEventListener('pointerout',event=>{const card=event.target.closest(cards+',.ui-hero-art');if(card&&!card.contains(event.relatedTarget))card.style.setProperty('--ui-reflection','0');},{passive:true});
  function entrance(){if(!allowed())return;document.querySelectorAll('.ui-overview-hero,.workspace-scroll .grid>.card,#task-list .card,.room-list .room-row,#history .dm-card').forEach((node,index)=>{if(index>5)return;node.classList.remove('ui-enter');node.style.animationDelay=(index*40)+'ms';void node.offsetWidth;node.classList.add('ui-enter');});}
  addEventListener('message',event=>{
    if(event.origin!==location.origin||event.source!==parent)return;
    if(event.data?.type==='studio-ui-settings'){motion=Boolean(event.data.motion);role=['teacher','monitor','student','admin'].includes(event.data.role)?event.data.role:role;contrast=event.data.contrast==='soft'?'soft':'clear';settings();}
    if(event.data?.type==='liquid-glass-motion'){motion=Boolean(event.data.enabled);settings();}
    if(event.data?.type==='liquid-glass-replay')entrance();
  });
  reduced.addEventListener('change',settings);
  enhance();requestAnimationFrame(entrance);
  const observer=new MutationObserver(records=>{if(records.some(record=>[...record.addedNodes].some(node=>node.nodeType===1&&!node.matches('.ui-ripple,.ui-task-meta,.ui-role-label'))))queueEnhance();});
  observer.observe(document.body,{childList:true,subtree:true});
})();
