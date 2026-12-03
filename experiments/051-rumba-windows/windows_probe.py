"""RUMBA development subset: exact source-grouped token windows, CPU-only."""
from collections import Counter, defaultdict
import hashlib
import json
import math
from pathlib import Path
import sys
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "031-rumba-context"))
from context_probe import choose, batch_plan, paired_update
from rumba_probe import load, digest, require, score, accumulate, plain, KS, LANGS

SHARDS = 4
CAP = 512
OVERLAP = 64
DP = "search_document: "
QP = "search_query: "


def spans(length, capacity, overlap):
    require(length >= 0 and 0 <= overlap < capacity, "SPAN_BOUNDS")
    result = []
    start = 0
    while True:
        end = min(start + capacity, length)
        result.append((start, end))
        if end == length:
            return result
        start = end - overlap


def window_ids(full, prefix, bos, eos):
    require(full[:len(prefix)+1] == [bos, *prefix] and full[-1] == eos, "PREFIX_CONTRACT")
    body = full[len(prefix)+1:-1]
    return [[bos, *prefix, *body[a:b], eos]
            for a,b in spans(len(body), CAP-len(prefix)-2, OVERLAP)]


def rank_sessions(scores, ends_only=False):
    require(all(v and all(math.isfinite(x) for x in v) for v in scores.values()), "SCORES")
    return sorted(scores, key=lambda i: (-max((scores[i][0], scores[i][-1])
                                              if ends_only else scores[i]), i))


def cohort(root):
    data, _, parent = load(root)
    indices = sorted(choose(len(data),8), key=lambda i:digest(f"rumba-context-031:{i}".encode()))[:2]
    rows = [data[i] for i in indices]
    docs = sorted({DP+t for ds,_ in rows for lang in LANGS for t in ds[lang].values()},
                  key=lambda s:(len(s),s))
    queries = sorted({QP+q[lang] for _,qs in rows for q in qs for lang in LANGS},
                     key=lambda s:(len(s),s))
    sample = digest(json.dumps([(i,[(sorted(q["valid"]),sorted(q["gold"]))
                                    for q in data[i][1]]) for i in indices],
                               separators=(",",":")).encode())
    return rows, docs, queries, indices, parent, sample


def model_and_tokenizer(model):
    import torch
    import transformers
    import tokenizers
    import numpy as np
    require((torch.__version__,transformers.__version__,tokenizers.__version__,np.__version__)
            == ("2.8.0+cpu","4.57.1","0.22.1","2.2.6"), "RUNTIME")
    manifest = HERE.parent/"031-rumba-context/runner-result/model-sha256.txt"
    expected = dict((line.split()[1],line.split()[0]) for line in manifest.read_text().splitlines())
    require(set(expected)=={p.name for p in model.iterdir()}, "MODEL_ROSTER")
    for name, sha in expected.items():
        with (model/name).open("rb") as file:
            require(hashlib.file_digest(file,"sha256").hexdigest()==sha,"MODEL_DIGEST")
    torch.set_num_threads(2)
    torch.set_num_interop_threads(1)
    net = transformers.AutoModel.from_pretrained(str(model),local_files_only=True,
        trust_remote_code=False,attn_implementation="sdpa").eval()
    tok = transformers.AutoTokenizer.from_pretrained(str(model),local_files_only=True,trust_remote_code=False)
    require(tok.pad_token_id==50283 and tok.truncation_side=="right","TOKENIZER")
    return net,tok


def encode_ids(net,tok,rows):
    import numpy as np
    import torch
    start=time.monotonic()
    cpu=time.process_time()
    vectors=np.empty((len(rows),384),dtype=np.float32)
    count=0
    for batch in batch_plan(list(map(len,rows))):
        width=max(len(rows[i]) for i in batch)
        a=np.full((len(batch),width),tok.pad_token_id,dtype=np.int64)
        m=np.zeros_like(a)
        for j,i in enumerate(batch):
            a[j,:len(rows[i])]=rows[i]
            m[j,:len(rows[i])]=1
        with torch.inference_mode():
            hidden=net(input_ids=torch.from_numpy(a),attention_mask=torch.from_numpy(m)).last_hidden_state.numpy()
        v=(hidden*m[...,None]).sum(1)/m.sum(1)[:,None]
        v/=np.linalg.norm(v,axis=1,keepdims=True)
        require(v.shape==(len(batch),384) and np.isfinite(v).all(),"EMBEDDING")
        vectors[batch]=v.astype(np.float32)
        count+=len(batch)
    require(count==len(rows),"VECTOR_COVERAGE")
    return vectors, {"vectors":count,"tokens":sum(map(len,rows)),
        "wall_s":round(time.monotonic()-start,3),"cpu_s":round(time.process_time()-cpu,3)}


def token_roster(tok,docs):
    prefix=tok("search_document:",add_special_tokens=False)["input_ids"]
    full=tok(docs,truncation=False,verbose=False)["input_ids"]
    heads={cap:tok(docs,truncation=True,max_length=cap)["input_ids"] for cap in (512,2048)}
    windows=[window_ids(row,prefix,tok.bos_token_id,tok.eos_token_id) for row in full]
    require(all(w[0]==h for w,h in zip(windows,heads[512],strict=True)),"HEAD_PARITY")
    require(all(h==row if len(row)<=2048 else h==row[:2047]+[row[-1]]
                for row,h in zip(full,heads[2048],strict=True)),"LONG_HEAD_PARITY")
    return full,heads,windows


def encode_shard(root,model,shard):
    import numpy as np
    require(0<=shard<SHARDS,"SHARD")
    _,docs,queries,_,_,sample=cohort(root)
    net,tok=model_and_tokenizer(model)
    full,heads,windows=token_roster(tok,docs)
    # Distribute long documents round-robin to bound each invocation.
    order=sorted(range(len(docs)),key=lambda i:(-len(full[i]),i))
    indices=sorted(order[shard::SHARDS])
    first,r512=encode_ids(net,tok,[heads[512][i] for i in indices])
    long,r2048=encode_ids(net,tok,[heads[2048][i] for i in indices])
    extras=[w for i in indices for w in windows[i][1:]]
    other,rextra=encode_ids(net,tok,extras)
    counts=[len(windows[i]) for i in indices]
    if shard==0:
        qrows=tok(queries,truncation=True,max_length=512)["input_ids"]
        query,rq=encode_ids(net,tok,qrows)
        np.save(root/"query.npy",query,allow_pickle=False)
    else:
        rq=None
    np.savez(root/f"shard-{shard}.npz",indices=indices,first=first,long=long,extra=other,counts=counts)
    result={"shard":shard,"sample":sample,"documents":len(indices),
        "truncated_512":sum(len(full[i])>512 for i in indices),
        "truncated_2048":sum(len(full[i])>2048 for i in indices),
        "body_tokens":sum(len(full[i])-len(tok("search_document:",add_special_tokens=False)["input_ids"])-2 for i in indices),
        "window_count":sum(counts),"head512":r512,"head2048":r2048,"extra_windows":rextra,
        "queries":rq,"peak_kib":int(next(x.split()[1] for x in Path("/proc/self/status").read_text().splitlines() if x.startswith("VmHWM")))}
    (root/f"shard-{shard}.json").write_text(json.dumps(result,sort_keys=True))
    return result


def scalar_dot(a,b):
    return math.fsum(float(x)*float(y) for x,y in zip(a,b,strict=True))


def evaluate(root):
    import numpy as np
    rows,docs,queries,indices,parent,sample=cohort(root)
    di={t:i for i,t in enumerate(docs)}
    qi={t:i for i,t in enumerate(queries)}
    head,long,windows={}, {}, {}
    observations=[]
    for shard in range(SHARDS):
        receipt=json.loads((root/f"shard-{shard}.json").read_text())
        require(receipt["sample"]==sample and receipt["shard"]==shard,"SHARD_IDENTITY")
        observations.append(receipt)
        with np.load(root/f"shard-{shard}.npz",allow_pickle=False) as data:
            pos=0
            for i,f,l,n in zip(data["indices"],data["first"],data["long"],data["counts"],strict=True):
                i=int(i)
                require(i not in head and n>=1,"SHARD_ROSTER")
                head[i],long[i]=f,l
                windows[i]=np.vstack([f,*data["extra"][pos:pos+n-1]])
                pos+=n-1
            require(pos==len(data["extra"]),"WINDOW_ROSTER")
    require(set(head)==set(range(len(docs))),"DOCUMENT_ROSTER")
    qv=np.load(root/"query.npy",allow_pickle=False)
    require(qv.shape==(len(queries),384),"QUERY_ROSTER")
    for matrix in (qv,np.array(list(head.values())),np.array(list(long.values())),np.vstack(list(windows.values()))):
        require(np.isfinite(matrix).all() and np.max(np.abs(np.linalg.norm(matrix,axis=1)-1))<.001,"VECTOR_NORM")
    totals=defaultdict(lambda:defaultdict(lambda:defaultdict(Counter)))
    paired=defaultdict(Counter)
    audits=0
    for ds,qs in rows:
        for q in qs:
            for ql in LANGS:
                query=qv[qi[QP+q[ql]]].astype(np.float64)
                for dl in LANGS:
                    arm=ql+"_"+dl
                    ids=sorted(q["valid"])
                    ix={i:di[DP+ds[dl][i]] for i in ids}
                    scores={i:(windows[j].astype(np.float64)@query).tolist() for i,j in ix.items()}
                    ranks={"512":rank_sessions({i:[float(head[j].astype(np.float64)@query)] for i,j in ix.items()}),
                           "2048":rank_sessions({i:[float(long[j].astype(np.float64)@query)] for i,j in ix.items()}),
                           "windows":rank_sessions(scores),"head_tail":rank_sessions(scores,ends_only=True)}
                    if audits<8:
                        alt={i:[scalar_dot(v,query) for v in windows[j]] for i,j in ix.items()}
                        require(rank_sessions(alt)==ranks["windows"] and rank_sessions(alt,True)==ranks["head_tail"],"RANK_AUDIT")
                        audits+=1
                    for name,rank in ranks.items():
                        accumulate(totals,rank,q,ds["ru"],arm+"_"+name)
                    for name in ("2048","windows","head_tail"):
                        for k in KS:
                            paired_update(paired[f"{arm}:{name}@{k}"],score(ranks["512"],q["gold"],ds["ru"],k),
                                          score(ranks[name],q["gold"],ds["ru"],k))
    return {"status":"MEASURED","dialogue_indices":indices,"parent_sample":parent,"subset_sha":sample,
            "questions":sum(len(qs) for _,qs in rows),"gold":sum(len(q["gold"]) for _,qs in rows for q in qs),
            "documents":len(docs),"queries":len(queries),"observations":observations,
            "head_token_parity":True,"window_full_coverage":True,"scalar_rank_audits":audits,
            "metrics":plain(totals),"paired":{k:dict(v) for k,v in paired.items()}}


if __name__=="__main__":
    root=Path(sys.argv[1])
    require(root.is_dir() and not root.is_symlink() and root.stat().st_mode&0o077==0,"SCRATCH")
    result=evaluate(root) if sys.argv[2]=="evaluate" else encode_shard(root,Path(sys.argv[2]),int(sys.argv[3]))
    print(json.dumps(result,sort_keys=True))
