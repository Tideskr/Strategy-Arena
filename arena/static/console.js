const $ = id => document.getElementById(id);
const tz = new Intl.DateTimeFormat('zh-CN',{timeZone:'Asia/Shanghai',dateStyle:'short',timeStyle:'short'});
async function api(path, method='GET', data, type='application/json') {
  const headers = {};
  if (path !== 'enroll') headers.Authorization = 'Bearer ' + $('token').value.trim();
  if (method === 'POST') headers['Content-Type'] = type;
  const r = await fetch('/api/'+path,{method,headers,credentials:'omit',redirect:'error',
    body:data === undefined ? undefined : type==='application/json' ? JSON.stringify(data) : data});
  const j = await r.json();
  if (!r.ok) throw new Error(j.error || '请求失败');
  return j;
}
function op(button, fn) {
  button.onclick = async () => {
    button.disabled=true; $('notice').textContent='处理中…';
    try { $('notice').textContent = (await fn()) || '操作成功'; }
    catch(e) { $('notice').textContent=e.message; }
    finally { button.disabled=false; }
  };
}
async function refresh(){
  const m = await api('me');
  $('workspace').hidden=false;
  $('identity').textContent='小组 '+m.group+(m.active?' · 已参赛':' · 未参赛');
  $('current').textContent='当前生效版本：'+(m.current??'暂无')+'；今日冻结版本：'+(m.frozen?.version??'暂无');
  $('membership').textContent=m.active?'下次冻结起退出':'下次冻结起参赛';
  op($('membership'),async()=>{await api('membership','POST',{active:!m.active});await refresh();});
  $('versions').replaceChildren(...m.versions.map(v=>{
    const li=document.createElement('li'), hash=document.createElement('code'), b=document.createElement('button');
    li.append('v'+v.id+' · '+tz.format(v.created/1000)+'（北京时间） · ');
    hash.textContent=v.sha256;li.append(hash,' ');
    b.textContent='恢复'; b.disabled = v.id === m.current;
    op(b,async()=>{await api('restore','POST',{version:v.id}); await refresh();}); li.append(b); return li;
  }));
  $('events').replaceChildren(...m.events.map(v=>{
    const li=document.createElement('li');
    li.textContent=tz.format(v.at/1000)+'（北京时间） · '+(v.status==='validated'?'验证成功':'验证失败，保留上一有效版本');return li;
  }));
  const errors=Object.entries(m.errors).map(([k,v])=>({timeout:'超时',exception:'异常',invalid:'非法返回'}[k]||'其他')+' '+v).join('，');
  $('errors').textContent='本组今日错误：'+(errors||'暂无');
}
$('toggle').onclick=()=>{$('token').type=$('token').type==='password'?'text':'password';};
op($('enroll'),async()=>{
  const m=await api('enroll','POST',{invite:$('invite').value.trim()});
  $('invite').value=''; $('token').value=m.token; await refresh();
  return '已激活。请显示并安全保存访问令牌。';
});
op($('load'),refresh);
op($('submit'),async()=>{
  const file=$('file').files[0]; if (!file || !file.size || file.size>32768) throw new Error('请选择 ≤32 KiB 的非空文件');
  await api('strategy','POST',file,'application/octet-stream'); $('file').value='';await refresh();
});
op($('erase'),async()=>{
  if(!confirm('撤销访问并申请删除策略？正在冻结的场次和已发布总榜不受影响。')) return '已取消';
  await api('delete','POST',{confirm:true}); $('token').value='';$('workspace').hidden=true;
  $('versions').replaceChildren();$('events').replaceChildren();
  return '删除请求已记录，访问令牌已撤销。';
});
