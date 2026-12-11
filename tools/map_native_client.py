"""Offline structural matching; unresolved/ambiguous entities are never guessed."""
from pathlib import Path
import base64
from collections import defaultdict, Counter
import hashlib
import json
import re
import argparse


def read(path):
    result = {}
    with Path(path).open('r', encoding='utf-8') as stream:
        for line in stream:
            kind, token, owner, name, full, sig, body, refs = line.rstrip('\n').split('\t')
            result[token] = dict(kind=kind, token=token, owner=owner,
                name=base64.b64decode(name).decode(), full=base64.b64decode(full).decode(),
                sig=base64.b64decode(sig).decode(),
                body=hashlib.sha256(base64.b64decode(body)).hexdigest(),
                refs=[tuple(e.split(':')) for e in refs.split(',')] if refs else [])
    return result


def match(old, new):
    pairs, inverse, proof = {}, {}, {}
    def add(a,b,reason):
        if a in pairs:return pairs[a]==b
        if b in inverse:return False
        pairs[a]=b;inverse[b]=a;proof[a]=reason
        return True
    def unique(indices, key, label):
        index=[defaultdict(list),defaultdict(list)]
        for side, data in enumerate(indices):
            for token, row in data.items():
                if token in (pairs if side==0 else inverse):continue
                value=key(row,side)
                if value is not None:index[side][value].append(token)
        count=0
        for value, aa in index[0].items():
            bb=index[1].get(value,[])
            if len(aa)==len(bb)==1:count+=add(aa[0],bb[0],label)
        return count
    def stable(row,side):
        if row['full'].isascii() and not row['name'].startswith('Offline'):
            return row['kind'],row['full']
    unique((old,new), stable,'stable-full-name')
    unique((old,new),lambda r,s:(r['kind'],r['sig'],r['body']) if r['kind']!='F' else None,
           'unique-normalized-signature-and-body')
    for iteration in range(12):
        before=len(pairs)
        # Multiple already proven members identify their enclosing class even
        # when its field inventory changed in a game update.
        votes=defaultdict(Counter)
        for a,b in list(pairs.items()):
            ao,bo=old[a]['owner'],new[b]['owner']
            if ao and bo and old[a]['kind']==new[b]['kind'] and ao not in pairs and bo not in inverse:
                votes[ao][bo]+=1
        back=defaultdict(Counter)
        for a,cc in votes.items():
            for b,c in cc.items():back[b][a]=c
        for a,cc in votes.items():
            best=cc.most_common()
            if len(best)!=1 or best[0][1]<2:continue
            b,count=best[0]
            if len(back[b])==1:add(a,b,f'owner-of-{count}-mapped-members')
        def scoped(row,side):
            o=row['owner']
            if side==0:
                if o not in pairs:return
                o=pairs[o]
            elif o not in inverse:return
            return row['kind'],o,row['sig'],row['body']
        unique((old,new),scoped,f'unique-body-in-proven-owner-{iteration}')
        def scoped_signature(row,side):
            o=row['owner']
            if side==0:
                if o not in pairs:return
                o=pairs[o]
            elif o not in inverse:return
            return row['kind'],o,row['sig']
        unique((old,new),scoped_signature,f'unique-signature-in-proven-owner-{iteration}')
        # If a matched method has identical normalized IL, every operand at
        # every instruction is an independently verified graph constraint.
        edgevotes=defaultdict(Counter)
        for a,b in list(pairs.items()):
            ar,br=old[a],new[b]
            if ar['kind']!='M' or ar['body']!=br['body']:continue
            ea,eb=dict(ar['refs']),dict(br['refs'])
            for loc,x in ea.items():
                y=eb.get(loc)
                if y and x in old and y in new and x not in pairs and y not in inverse:
                    if old[x]['kind']==new[y]['kind'] and old[x]['sig']==new[y]['sig']:
                        edgevotes[x][y]+=1
        reverse=defaultdict(set)
        for x,cc in edgevotes.items():
            for y in cc:reverse[y].add(x)
        for x,cc in edgevotes.items():
            if len(cc)==1:
                y=next(iter(cc))
                if len(reverse[y])==1:add(x,y,f'unique-operand-position-{sum(cc.values())}-{iteration}')
        # Leaf methods can otherwise be identical in many classes. Matching
        # outgoing proven edges disambiguates them without token-order rules.
        def linked(row,side):
            if row['kind']!='M':return
            links=[]
            for pos,target in row['refs']:
                if side==0 and target in pairs:links.append((pos,pairs[target]))
                elif side==1 and target in inverse:links.append((pos,target))
            if not links:return
            return row['kind'],row['sig'],row['body'],tuple(links)
        unique((old,new),linked,f'unique-proven-operand-graph-{iteration}')
        print('iteration',iteration,'mapped',len(pairs),'added',len(pairs)-before,flush=True)
        if len(pairs)==before:break
    return pairs,proof


def main():
    p=argparse.ArgumentParser();p.add_argument('--old',required=True);p.add_argument('--new',required=True);p.add_argument('--output',required=True)
    a=p.parse_args();old,new=read(a.old),read(a.new)
    print('loaded',len(old),len(new),flush=True)
    pairs,proof=match(old,new)
    names=defaultdict(set)
    def put_name(a,b):
        if a!=b:names[a].add(b)
    for x,y in pairs.items():
        ar,br=old[x],new[y]
        put_name(ar['name'],br['name'])
        if ar['kind']=='T':put_name(ar['full'],br['full'])
        for prefix,suffix in [('get_',''),('set_',''),('<','>k__BackingField')]:
            an,bn=ar['name'],br['name']
            if an.startswith(prefix) and bn.startswith(prefix) and (not suffix or an.endswith(suffix) and bn.endswith(suffix)):
                put_name(an[len(prefix):len(an)-len(suffix) if suffix else None],bn[len(prefix):len(bn)-len(suffix) if suffix else None])
    result=dict(schema=1,kind='Offline unique structural client map; not runtime approval',
        old_entities=len(old),new_entities=len(new),mapped=len(pairs),
        tokens={'0x'+x:'0x'+y for x,y in pairs.items()},
        names={k:next(iter(v)) for k,v in names.items() if len(v)==1},
        proof={'0x'+x:v for x,v in proof.items()})
    targets=set()
    for f in Path('tools').glob('native*'):
        if f.suffix not in('.ps1','.cs'):continue
        targets.update(m.upper().replace('X','x') for m in re.findall(r'0x(?:02|04|06)[0-9A-Fa-f]{6}\b',f.read_text('utf-8-sig')))
    result['required_tokens']=len(targets)
    result['unmapped_required']=[dict(token=t,full=old.get(t[2:],{}).get('full')) for t in sorted(targets) if t not in result['tokens']]
    Path(a.output).write_text(json.dumps(result,ensure_ascii=False,indent=2),'utf-8')
    print('mapped',len(pairs),'required',len(targets),'unmapped',len(result['unmapped_required']),flush=True)
    for token in ['06001278','060005E2','060011EF','06000AB9','06019129','06019FDD']:
        print(token,pairs.get(token),proof.get(token),new.get(pairs.get(token),{}).get('full'),flush=True)


if __name__=='__main__':main()
