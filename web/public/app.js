const $=id=>document.getElementById(id);
const statuses={running:'待评测 / 评测中',waiting:'等待 08:00 公布',published:'已公布',delayed:'已延迟',empty:'参赛组不足',expired:'本日评测未完成'};
const zh=new Intl.DateTimeFormat('zh-CN',{timeZone:'Asia/Shanghai',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hourCycle:'h23'});
function clock(){
  const now=Date.now(),offset=8*3600_000,d=86400_000;
  const midnight=Math.floor((now+offset)/d)*d-offset, next=midnight+d;
  const min=Math.ceil((next-now)/60000);
  $('freeze').textContent=Math.floor(min/60)+'h '+min%60+'m';
  $('release').textContent=zh.format(now<midnight+offset?midnight+offset:next+offset);
}
let seq=0;
async function refresh(day){
  const tag=++seq;
  try {
    const r=await fetch('/api/league'+(day?'?day='+encodeURIComponent(day):''));
    if(!r.ok) throw Error();
    const j=await r.json(); if(tag!==seq)return;
    $('status').textContent=statuses[j.status]??'状态未知';
    $('config').textContent=j.groups+' 组 · '+j.rounds+' 轮 · '+j.seed_count+' 个种子 · '+(j.aggregation==='sum'?'总分相加':'取最高分');
    $('day').replaceChildren(...[...new Set([j.today,...j.days,j.day])].map(s=>new Option(s,s,false,s===j.day)));
    $('notice').textContent=j.status==='published'?'':statuses[j.status]+'。完整结果就绪后才会显示排名。';
    $('table').hidden=!j.rows?.length;
    $('rows').replaceChildren(...(j.rows||[]).map(r=>{
      const tr=document.createElement('tr');
      for(const v of [r.rank,r.group,r.score,r.delta==null?'—':r.delta===0?'0':(r.delta>0?'↑ ':'↓ ')+Math.abs(r.delta)]){
        const td=document.createElement('td');td.textContent=String(v);tr.append(td);
      }
      return tr;
    }));
    $('seeds').textContent=j.seeds?'已公开的随机种子：'+j.seeds.join('、'):'';
  } catch {if(tag===seq){$('status').textContent='暂不可用';$('notice').textContent='未能刷新联赛信息，请稍后重试。';$('table').hidden=true;$('seeds').textContent='';}}
}
$('day').addEventListener('change',e=>refresh(e.target.value));
clock();setInterval(clock,1000);refresh();setInterval(()=>refresh($('day').selectedIndex>0?$('day').value:undefined),60000);
