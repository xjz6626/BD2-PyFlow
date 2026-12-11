'use strict';
document.getElementById('access-form')?.addEventListener('submit',async event=>{
  event.preventDefault();const input=document.getElementById('access-password');
  const button=event.currentTarget.querySelector('button');button.disabled=true;
  try {
    const response=await fetch('/api/access/login',{method:'POST',headers:{'Content-Type':'application/json','X-BD2-CSRF':document.querySelector('meta[name="bd2-csrf"]').content},body:JSON.stringify({password:input.value})});
    input.value='';const value=await response.json();
    if(response.ok&&value.authorized)location.assign('/');
    else document.getElementById('access-message').textContent=value.error||'网页访问认证未通过，请重新输入。';
  } catch (_) {input.value='';document.getElementById('access-message').textContent='无法连接本机服务，请检查服务状态。';}
  finally {button.disabled=false;}
});
