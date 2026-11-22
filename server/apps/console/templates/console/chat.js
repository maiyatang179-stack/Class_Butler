const historyPane=document.getElementById('history');
const feed=document.getElementById('feed');
const composer=document.getElementById('chat-text');
const jump=document.getElementById('new-msg');
function latest(){historyPane.scrollTop=historyPane.scrollHeight;jump.hidden=true;}
if(location.hash) requestAnimationFrame(()=>document.getElementById(location.hash.slice(1))?.scrollIntoView({block:'center'}));
else latest();
jump.addEventListener('click',latest);
historyPane.addEventListener('scroll',()=>{if(historyPane.scrollHeight-historyPane.scrollTop-historyPane.clientHeight<30) jump.hidden=true});
document.getElementById('mention')?.addEventListener('click',()=>{if(!composer.value.startsWith('@班务助手'))composer.value='@班务助手 '+composer.value;composer.focus()});
composer.addEventListener('keydown',e=>{if(e.key==='Enter' && !e.shiftKey && !e.isComposing && e.keyCode!==229 && matchMedia('(pointer:fine)').matches){e.preventDefault();if(composer.value.trim())composer.form.requestSubmit()}});
{% if page.number == 1 and not request.GET.at %}
async function refresh(){
 try{
  if(document.hidden)return;
  const r=await fetch('?fragment=1',{cache:'no-store'});
  if(!r.ok || r.redirected)return;
  const temp=document.createElement('div');
  temp.innerHTML=await r.text();
  const signature=el=>[...el.querySelectorAll('article,.page-link')].map(n=>n.id+n.textContent).join('|');
  if(signature(temp)===signature(feed) || feed.contains(document.activeElement))return;
  const nearEnd=historyPane.scrollHeight-historyPane.scrollTop-historyPane.clientHeight<64;
  const oldLast=feed.querySelector('article:last-of-type')?.id;
  const anchor=[...feed.querySelectorAll('article')].find(n=>n.getBoundingClientRect().bottom>historyPane.getBoundingClientRect().top);
  const top=anchor?.getBoundingClientRect().top;
  feed.replaceChildren(...temp.childNodes);
  if(nearEnd) latest();
  else{
   const same=anchor && document.getElementById(anchor.id);
   if(same)historyPane.scrollTop+=same.getBoundingClientRect().top-top;
   if(oldLast!==feed.querySelector('article:last-of-type')?.id)jump.hidden=false;
  }
 }catch{/* 页面保留已有聊天记录，下一轮重新连接。 */}
 finally{setTimeout(refresh,4000)}
}
setTimeout(refresh,4000);
{% endif %}