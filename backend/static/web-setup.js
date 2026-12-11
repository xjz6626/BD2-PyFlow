'use strict';
const csrf=document.querySelector('meta[name="bd2-csrf"]').content;
const status=document.getElementById('environment-status');
const notice=document.getElementById('environment-notice');
let loading=false;
async function loadEnvironment(){
  if(loading)return;loading=true;
  try{const response=await fetch('/api/auth/environment');if(!response.ok)throw Error();const value=await response.json();render(value);}
  catch(_){notice.textContent='无法读取本机环境。请检查服务状态与网页访问认证后重试。';}
  finally{loading=false;}
}
function render(value){
  status.textContent=value.data_ready?'已有本地游戏设计数据；是否兼容仍须核对官方版本。':'缺少本地游戏设计数据；可以先完成网页登录，游戏功能暂不可用。';
  document.getElementById('environment-tools').textContent='Python '+value.python+' · PowerShell 7 '+(value.tools.pwsh?'可用':'缺少（数据提取／自动重启需要）')+' · .NET '+(value.tools.dotnet?'可用':'缺少（部分战斗需要）')+' · UnityPy '+(value.tools.unitypy?'可用':'缺少（运行 install-webui.ps1 安装数据提取依赖）');
  const names={assembly:'游戏程序集',local_data:'游戏资源',dnlib:'dnlib'};
  const states=[];
  for(const key of Object.keys(names)){document.getElementById('environment-'+key).value=value.paths[key].path;states.push(names[key]+'：'+(value.paths[key].exists?'已发现':'未找到'));}
  document.getElementById('environment-paths').textContent=states.join('；');
}
document.getElementById('environment-recheck').addEventListener('click',loadEnvironment);
document.getElementById('environment-form').addEventListener('submit',async event=>{
  event.preventDefault();if(loading)return;loading=true;notice.textContent='';
  try{const body={};for(const k of ['assembly','local_data','dnlib'])body[k]=document.getElementById('environment-'+k).value.trim();
    const response=await fetch('/api/auth/environment',{method:'POST',headers:{'Content-Type':'application/json','X-BD2-CSRF':csrf},body:JSON.stringify(body)});
    const value=await response.json();if(!response.ok){notice.textContent=value.error||'路径校验未通过，请确认文件存在。';return;}
    render(value);notice.textContent='路径已保存。请在任务空闲时重启服务，让版本检查和战斗宿主读取新路径，再扫描并核对数据。本次没有切换运行数据或执行游戏任务。';
  }catch(_){notice.textContent='本机响应未确认，请先重新检查已保存的路径后再试。';}finally{loading=false;}
});
loadEnvironment();
