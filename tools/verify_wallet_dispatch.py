"""Replay frozen dispatch reads and inspect descriptors entirely offline."""
import argparse
import hashlib
import json
from pathlib import Path
import sys

from google.protobuf import descriptor_pb2

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'backend'))
import protos_pb2 as pb
from dispatch_rules import dispatch_options
from game_catalog import NameCatalog


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('evidence', type=Path, help='Existing folder containing CharInfo and DispatchInfo replies')
    parser.add_argument('--output', type=Path,
                        default=ROOT/'local-validation/2026-11-16/webui-logic-replan/wallet-dispatch/offline-replay.private.json')
    args=parser.parse_args()
    inputs={}
    def read(name):
        paths=sorted(args.evidence.glob('*-'+name+'.response.private.pb'))
        if len(paths)!=1:
            raise ValueError(f'Expected one frozen {name} response, found {len(paths)}')
        data=paths[0].read_bytes()
        inputs[name]=dict(path=str(paths[0]),sha256=hashlib.sha256(data).hexdigest())
        return getattr(pb,name+'Response').FromString(data)
    chars,dispatches=read('CharInfo'),read('DispatchInfo')
    now_files=sorted(args.evidence.glob('*-ServerNowTime.response.private.pb'))
    now=read('ServerNowTime').server_time if len(now_files)==1 else None
    catalog=NameCatalog()
    panel=dispatch_options(catalog.tables,chars,dispatches,now=now)
    descriptor_path=ROOT/'local-validation/2026-11-15/all-interfaces/current-client-protocol.pb'
    schema=descriptor_pb2.FileDescriptorSet.FromString(descriptor_path.read_bytes())
    refs=[];wallet_fields=[];messages={}
    wanted={'Notify','PersonalInfoResponse','DispatchDBInfo','DispatchInfoResponse','TalentSkillUseResponse'}
    for file in schema.file:
        for msg in file.message_type:
            for field in msg.field:
                if field.type_name.endswith('.UserDBInfo'):
                    refs.append(dict(message=msg.name,field=field.name))
                if field.name in ('catalyst','bonus_hunting_ap','pvp_ticket_stack','torch_light_ap'):
                    wallet_fields.append(dict(message=msg.name,field=field.name))
            if msg.name in wanted:
                messages[msg.name]=[f.name for f in msg.field]
    report=dict(validation_kind='offline frozen read replay; not current account qualification',
                game_requests_sent=0,inputs=inputs,server_clock_available=now is not None,
                protocol_sha256=hashlib.sha256(descriptor_path.read_bytes()).hexdigest(),
                user_db_references=refs,wallet_fields=wallet_fields,protocol_fields=messages,
                character_count=len(chars.char_info),dispatch_character_count=len(panel['characters']),
                prior_dispatch_count=len(dispatches.dispatch_info),panel=panel,
                candidate_count=sum(len(c['options']) for c in panel['characters']),
                claim_scope='Candidate IDs and cost rules only; no authoritative full wallet reader or live mutation proof')
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    print(json.dumps({k:report[k] for k in ('validation_kind','game_requests_sent','character_count',
                                         'dispatch_character_count','prior_dispatch_count','candidate_count',
                                         'server_clock_available')},ensure_ascii=False))


if __name__=='__main__':
    main()
