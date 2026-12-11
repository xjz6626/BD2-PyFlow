"""Real-time original-client Sichuan model, entirely offline of game IO."""
import json
from pathlib import Path
import queue
import shutil
import subprocess
import threading
import time

from battle_engine.native_pve import ROOT, HOST, validate_host


class NativeSichuan:
    def __init__(self, board, directory):
        self.board=board;self.directory=Path(directory);self.process=None
        self.inbox=queue.Queue();self.error_stream=None

    def receive(self,timeout=35):
        try:result=self.inbox.get(timeout=timeout)
        except queue.Empty as exc:raise ValueError('街机原规则宿主等待超时，原操作不会重发。')from exc
        if result is None or not isinstance(result,dict)or result.get('phase')=='error':
            raise ValueError('街机原规则宿主未能完成本次动作，请查看本地运行记录。')
        return result

    def send(self,value):
        self.process.stdin.write(json.dumps(value,separators=(',',':'))+'\n');self.process.stdin.flush()

    def prepare(self):
        validate_host()
        executable=shutil.which('pwsh')
        if not executable:raise ValueError('需要 PowerShell 7 才能运行客户端原街机规则。')
        self.directory.mkdir(parents=True,exist_ok=True)
        self.error_stream=(self.directory/'sichuan-native-stderr.private.log').open('w',encoding='utf-8')
        self.process=subprocess.Popen([executable,'-NoProfile','-NonInteractive','-File',
            str(ROOT/'tools/native_sichuan.ps1'),'-OraclePath',str(HOST/'pve-rounds.dll')],
            cwd=ROOT,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=self.error_stream,
            text=True,encoding='utf-8',creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        def reader():
            try:
                for line in self.process.stdout:
                    try:self.inbox.put(json.loads(line))
                    except ValueError:self.inbox.put(None);break
            finally:self.inbox.put(None)
        threading.Thread(target=reader,daemon=True).start();self.send(self.board)
        result=self.receive()
        if result.get('phase')!='ready'or result.get('rules')!='original-client-sichuan'or result.get('preserved_methods',0)<500:
            raise ValueError('街机宿主的原规则完整性检查未通过。')
        blocks=result.get('blocks',[]);actions=result.get('actions',[])
        if not blocks or sum(r['count']for r in blocks)!=2*len(actions):raise ValueError('街机棋盘与可完成操作不匹配。')
        return result

    def play(self,service,on_progress):
        self.send(dict(action='play'));started=time.monotonic()
        while True:
            result=self.receive(timeout=max(35,self.board['combo']+5))
            if result.get('phase')=='complete':
                if result.get('cleared')is not True or not result.get('turns')or result.get('score',0)<=0:
                    raise ValueError('原客户端棋盘没有提供完整通关记录。')
                # A result cannot claim more played wall time than has elapsed.
                if result['score']>int((time.monotonic()-started+1)*100):raise ValueError('街机运行耗时核对失败。')
                return result
            if result.get('phase')!='turn':raise ValueError('街机宿主返回了未知阶段。')
            on_progress(result)
            service.progress(result['completed'],result['total'],'温泉连连看真实连线消除','running')
            # Once Start was sent, finish this fixed short game before honoring
            # stop. Killing a live board would leave an unresolved server game.

    def close(self):
        if self.process is not None:
            if self.process.poll()is None:self.process.kill()
            self.process.wait(timeout=10)
            for stream in (self.process.stdin,self.process.stdout):
                if stream:stream.close()
        if self.error_stream:self.error_stream.close()
