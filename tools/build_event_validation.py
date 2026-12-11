"""Build read-only UI fixtures from audited capture responses; no game network."""
from pathlib import Path
import argparse
import json
import sys
import tempfile

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'backend'))
from google.protobuf.json_format import ParseDict
from google.protobuf import message_factory
import protos_pb2 as pb
from capture_audit import load_pool
from assistant_service import AssistantService
from game_catalog import NameCatalog
from webui import WebController,create_app


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--audit',type=Path,default=ROOT/'local-validation/2026-11-16/event-adaptation/saz/decoded/capture-audit.json')
    parser.add_argument('--output',type=Path,default=ROOT/'local-validation/2026-11-16/event-adaptation/current-fixtures')
    args=parser.parse_args();args.output.mkdir(parents=True,exist_ok=True)
    pool=load_pool(ROOT/'local-validation/2026-11-15/all-interfaces/current-client-protocol.pb')
    audit=json.loads(args.audit.read_text(encoding='utf-8'));responses={}
    for session in audit['sessions']:
        for entry in session.get('children',[session]):
            name=entry['path'].lstrip('/');artifact=entry['response'].get('artifact')
            if not artifact or name in responses:continue
            descriptor=pool.FindMessageTypeByName('proto.net.'+name+'Response')
            obj=ParseDict(json.loads(Path(artifact).read_text(encoding='utf-8')),message_factory.GetMessageClass(descriptor)())
            responses[name]=obj.SerializeToString()
    login=pb.LoginUserResponse.FromString(responses['LoginUser'])
    counts=pb.CashShopPurchaseCountInfoResponse(purchase_count_info=login.user_info.purchase_count_info)
    class OfflineAPI:
        client=type('Client',(),{'login_context':dict(newbie_pass_step=login.user_info.newbie_pass_step),'state_context':{}})()
        def call(self,name,**params):
            if name=='CashShopPurchaseCountInfo':return counts
            return getattr(pb,name+'Response').FromString(responses[name])
    catalog=NameCatalog();service=AssistantService(OfflineAPI(),catalog)
    base=ROOT/'local-validation/2026-11-16/webui-usability/current-dom-fixtures/current-ui-state.private.json'
    state=json.loads(base.read_text(encoding='utf-8'))
    for feature in ('activities','gacha'):
        state['panels'][feature]=service.panel(feature)
    with tempfile.TemporaryDirectory() as temp:
        controller=WebController(catalog=catalog,evidence=Path(temp))
        try:meta=create_app(controller).test_client().get('/api/meta').json
        finally:controller.close()
    for name,data in [('meta.private.json',meta),('current-ui-state.private.json',state)]:
        (args.output/name).write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8')
    (args.output/'fixture-provenance.private.json').write_text(json.dumps(dict(source='offline decoded 2026-11-16 SAZ',
        purchase_counts_source='captured LoginUser snapshot; not a fresh live observation',network_requests_sent=0),indent=2),encoding='utf-8')
    print(json.dumps(dict(features=len(meta['features']),routes=len(meta['routes']),network_requests_sent=0)))


if __name__=='__main__':main()
