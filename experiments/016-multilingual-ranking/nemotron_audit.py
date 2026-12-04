"""Independent offline audit of the frozen Nemotron comparison."""
import gzip
import json
from pathlib import Path
from cloud_embedding_audit import digest, independent_ranking

HERE = Path(__file__).resolve().parent
ROOT = HERE / "nemotron-result"
MODEL = "nvidia/nemotron-3.5-embed-8b"

def require(condition, label):
    if not condition:
        raise ValueError(label)

def audit(root=ROOT):
    raw = (HERE / "result/receipt.json").read_bytes()
    require(digest(raw) == "4cb0022b929d35ec13ae0dd6c86d66c7e7fe850270332b2205ee78d257739f77", "source")
    source = json.loads(raw)
    docs, queries = source["docs"], source["queries"]
    require(len(docs) == 36 and len(queries) == 18, "fixture")
    usage = json.loads((root / "usage.json").read_bytes())
    require(len(usage["receipts"]) == 3 and usage["price"] == {"prompt":"0","completion":"0"}, "price/roster")
    vectors = []
    tokens = 0
    for i, batch in enumerate((docs[:18], docs[18:], queries)):
        request = (root / f"{i}.request.json").read_bytes()
        reply = gzip.decompress((root / f"{i}.response.json.gz").read_bytes())
        rec = usage["receipts"][i]
        require(digest(request) == rec["request_sha"] and digest(reply) == rec["response_sha"], "receipt digest")
        body, response = json.loads(request), json.loads(reply)
        require(body["model"] == MODEL + ":free" and body["input"] == [x["text"] for x in batch], "request roster")
        require(body["input_type"] == ("passage" if i < 2 else "query"), "mode")
        require(body["provider"] == {"allow_fallbacks":False,"max_price":{"prompt":0,"completion":0,"request":0}}, "routing")
        require(response["model"] == MODEL and response["provider"] == "Nvidia", "provider")
        require(response["usage"] == rec["usage"] and response["usage"]["cost"] == 0, "cost")
        tokens += response["usage"]["prompt_tokens"]
        items = sorted(response["data"], key=lambda x:x["index"])
        require([x["index"] for x in items] == list(range(18)), "response roster")
        require(all(len(x["embedding"]) == 4096 for x in items), "dimension")
        vectors.extend(x["embedding"] for x in items)
    order = independent_ranking(vectors, docs, queries)
    summary = json.loads((root / "summary.json").read_bytes())
    require(order == {r["query"]:r["dense"] for r in summary["rows"]}, "order")
    positive = [q for q in queries if q["lang"] in ("ru","en")]
    for lang in ("all","ru","en"):
        subset = [q for q in positive if lang == "all" or q["lang"] == lang]
        for k in (3,5,8):
            packets = [(set(order[q["id"]][:k]),set(q["gold"])) for q in subset]
            m = summary["metrics"][lang][str(k)]
            require(m["hits"] == sum(len(p&g) for p,g in packets), "hits")
            require(m["complete"] == sum(g<=p for p,g in packets), "packets")
            require(m["noise"] == sum(len(p-g) for p,g in packets), "noise")
    paired = {}
    for model in ("bge-m3","qwen3-0.6b"):
        data = json.loads(gzip.decompress((HERE/"cloud-embedding-result"/f"{model}.json.gz").read_bytes()))
        old = independent_ranking(data["vectors"],docs,queries)
        ds = [len(set(order[q["id"]][:5])&set(q["gold"]))-len(set(old[q["id"]][:5])&set(q["gold"])) for q in positive]
        paired[model] = dict(gain=sum(x>0 for x in ds),loss=sum(x<0 for x in ds),equal=sum(x==0 for x in ds),delta=sum(ds))
    return dict(status="VERIFIED",vectors=len(vectors),dimensions=4096,requests=3,input_tokens=tokens,
                reported_cost=0,paired_at5=paired,absent_top8=order["absent"],exact_first=order["exact"][0],
                missing_at5={q["id"]:sorted(set(q["gold"])-set(order[q["id"]][:5])) for q in positive if not set(q["gold"])<=set(order[q["id"]][:5])})

if __name__ == "__main__":
    print(json.dumps(audit(),sort_keys=True,indent=2))
