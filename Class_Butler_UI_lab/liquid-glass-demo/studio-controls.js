/* Local presentation adapter. Native fields and their original change handlers remain authoritative. */
(()=>{
  'use strict';
  if(window.StudioControls)return;
  const registry=new Map();let opened=null,serial=0,queued=false;
  const chevron='<svg viewBox="0 0 16 16" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true"><path d="m4.5 6 3.5 3.5L11.5 6"/></svg>';
  const check='<svg viewBox="0 0 16 16" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true"><path d="m3.5 8 3 3 6-6"/></svg>';
  function enabled(record){return record.options.filter(option=>!option.disabled);}
  function close(restore=false){
    if(!opened)return;const record=opened;opened=null;
    record.trigger.setAttribute('aria-expanded','false');record.trigger.removeAttribute('aria-activedescendant');
    record.wrapper.dataset.open='false';record.menu.remove();
    if(restore&&record.trigger.isConnected)record.trigger.focus({preventScroll:true});
  }
  function position(record){
    if(!record.trigger.isConnected){close();return;}
    const bounds=record.trigger.getBoundingClientRect();
    const width=Math.min(innerWidth-20,Math.max(bounds.width,record.select.id==='account-select'?240:190));
    const desired=Math.min(320,record.options.length*43+14);
    const below=innerHeight-bounds.bottom-14,above=bounds.top-14;
    const up=below<Math.min(desired,160)&&above>below;
    const height=Math.max(80,Math.min(desired,up?above:below));
    record.menu.style.width=width+'px';record.menu.style.maxHeight=height+'px';
    record.menu.style.left=Math.max(10,Math.min(bounds.left,innerWidth-width-10))+'px';
    record.menu.style.top=(up?Math.max(10,bounds.top-height-7):bounds.bottom+7)+'px';
    record.menu.dataset.side=up?'top':'bottom';
  }
  function highlight(record,index){
    if(!record.options.length)return;record.highlight=Math.max(0,Math.min(index,record.options.length-1));
    const current=record.options[record.highlight];
    record.menu.querySelectorAll('[role=option]').forEach((node,i)=>{node.dataset.highlighted=String(i===record.highlight);});
    record.trigger.setAttribute('aria-activedescendant',current.id);
    document.getElementById(current.id)?.scrollIntoView({block:'nearest'});
  }
  function choose(record,index){
    const option=record.options[index];if(!option||option.disabled)return;
    const previous=record.select.value;
    record.select.value=option.value;close(true);sync(record);
    if(previous!==option.value){record.select.dispatchEvent(new Event('input',{bubbles:true}));record.select.dispatchEvent(new Event('change',{bubbles:true}));queueMicrotask(()=>sync(record));}
  }
  function renderMenu(record){
    record.menu.replaceChildren();
    record.options.forEach((option,index)=>{
      const node=document.createElement('button');node.type='button';node.className='studio-option ui-control';node.role='option';node.id=option.id;node.tabIndex=-1;node.disabled=option.disabled;
      node.setAttribute('aria-selected',String(record.select.value===option.value));
      const label=document.createElement('span');label.className='studio-option-label';label.textContent=option.label;
      const mark=document.createElement('span');mark.className='studio-option-check';mark.innerHTML=check;
      node.append(label,mark);node.addEventListener('pointermove',()=>{if(!option.disabled)highlight(record,index);});
      node.addEventListener('pointerdown',event=>event.preventDefault());node.addEventListener('click',()=>choose(record,index));record.menu.append(node);
    });
  }
  function open(record,last=false){
    if(record.select.disabled||!record.options.length)return;
    if(opened===record){close();return;}close();opened=record;
    renderMenu(record);document.body.append(record.menu);position(record);
    record.wrapper.dataset.open='true';record.trigger.setAttribute('aria-expanded','true');
    const selected=record.options.findIndex(option=>option.value===record.select.value&&!option.disabled);
    highlight(record,selected>=0?selected:last?record.options.length-1:Math.max(0,record.options.findIndex(option=>!option.disabled)));
  }
  function sync(record){
    const select=record.select;if(!select.isConnected)return;
    const label=select.selectedOptions[0]?.textContent.trim()||select.getAttribute('data-placeholder')||'请选择';
    if(record.value.textContent!==label)record.value.textContent=label;
    record.trigger.disabled=select.disabled;
    const name=select.getAttribute('aria-label')||document.querySelector('label[for="'+CSS.escape(select.id)+'"]')?.textContent.trim()||'选择选项';
    record.trigger.setAttribute('aria-label',name+'：'+label);
    record.options=[...select.options].filter(option=>!option.hidden).map((option,index)=>({value:option.value,label:option.textContent.trim(),disabled:option.disabled||option.parentElement.disabled,id:record.menu.id+'-option-'+index}));
    if(opened===record){renderMenu(record);position(record);highlight(record,record.highlight||0);}
  }
  function enhance(select){
    if(select.multiple||select.size>1||select.closest('[hidden]'))return;
    if(registry.has(select)){sync(registry.get(select));return;}
    const wrapper=document.createElement('span');wrapper.className='studio-select';
    const trigger=document.createElement('button');trigger.type='button';trigger.className='studio-select-trigger ui-control';trigger.role='combobox';trigger.setAttribute('aria-haspopup','listbox');trigger.setAttribute('aria-expanded','false');
    const value=document.createElement('span');value.className='studio-select-value';
    const arrow=document.createElement('span');arrow.className='studio-select-chevron';arrow.innerHTML=chevron;trigger.append(value,arrow);
    const menu=document.createElement('div');menu.id='studio-listbox-'+(++serial);menu.className='studio-select-menu';menu.role='listbox';menu.setAttribute('aria-label',select.getAttribute('aria-label')||'可选项目');trigger.setAttribute('aria-controls',menu.id);
    select.before(wrapper);wrapper.append(select,trigger);select.classList.add('studio-native-select');select.tabIndex=-1;select.setAttribute('aria-hidden','true');
    const record={select,wrapper,trigger,value,menu,options:[],highlight:0,search:'',timer:0};registry.set(select,record);sync(record);
    trigger.addEventListener('click',()=>open(record));
    trigger.addEventListener('keydown',event=>{
      const key=event.key;
      if(key==='Escape'&&opened===record){event.preventDefault();event.stopPropagation();close(true);return;}
      if(key==='Tab'){if(opened===record)close();return;}
      if(['ArrowDown','ArrowUp','Home','End'].includes(key)){
        event.preventDefault();if(opened!==record){open(record,key==='ArrowUp');return;}
        const options=enabled(record);let index=options.indexOf(record.options[record.highlight]);
        index=key==='Home'?0:key==='End'?options.length-1:Math.max(0,Math.min(options.length-1,index+(key==='ArrowDown'?1:-1)));
        if(options[index])highlight(record,record.options.indexOf(options[index]));return;
      }
      if(key==='Enter'||key===' '){event.preventDefault();if(opened===record)choose(record,record.highlight);else open(record);return;}
      if(key.length===1&&!event.ctrlKey&&!event.metaKey&&!event.altKey){
        event.preventDefault();record.search+=key.toLocaleLowerCase();clearTimeout(record.timer);record.timer=setTimeout(()=>record.search='',700);
        if(opened!==record)open(record);const found=record.options.findIndex(option=>!option.disabled&&option.label.toLocaleLowerCase().startsWith(record.search));if(found>=0)highlight(record,found);
      }
    });
    select.addEventListener('change',()=>sync(record));select.addEventListener('focus',()=>trigger.focus({preventScroll:true}));
    select.addEventListener('invalid',event=>{event.preventDefault();trigger.setAttribute('aria-invalid','true');trigger.focus();});
    select.addEventListener('change',()=>trigger.removeAttribute('aria-invalid'));
    if(select.form)select.form.addEventListener('reset',()=>requestAnimationFrame(()=>sync(record)));
    const wrappingLabel=wrapper.closest('label');if(wrappingLabel)wrappingLabel.addEventListener('click',event=>{if(event.target===wrappingLabel||event.target.tagName==='SPAN'&&!wrapper.contains(event.target)){event.preventDefault();trigger.focus();open(record);}});
  }
  function scan(){document.querySelectorAll('select').forEach(enhance);for(const [select,record] of registry){if(!select.isConnected){if(opened===record)close();record.menu.remove();registry.delete(select);}}}
  document.addEventListener('pointerdown',event=>{if(opened&&!opened.wrapper.contains(event.target)&&!opened.menu.contains(event.target))close();},{capture:true});
  addEventListener('resize',()=>{if(opened)position(opened);});
  document.addEventListener('scroll',event=>{if(opened&&!opened.menu.contains(event.target))position(opened);},{capture:true,passive:true});
  const observer=new MutationObserver(records=>{
    if(!records.some(record=>record.target.matches?.('select,option,optgroup')||[...record.addedNodes].some(node=>node.nodeType===1&&(node.matches('select')||node.querySelector('select')))))return;
    if(queued)return;queued=true;queueMicrotask(()=>{queued=false;scan();});
  });
  observer.observe(document.body,{subtree:true,childList:true,attributes:true,attributeFilter:['disabled','selected','label']});
  window.StudioControls={scan,sync:select=>{const record=registry.get(select);if(record)sync(record);},close};scan();
})();
