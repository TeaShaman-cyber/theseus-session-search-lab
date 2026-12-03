"""Single-occurrence, bilingual, controlled token-position retrieval diagnostic."""
from collections import Counter, defaultdict
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "051-rumba-windows"))
from windows_probe import spans, require, rank_sessions, model_and_tokenizer, encode_ids, scalar_dot

BODY_LENGTH = 1200
POSITIONS = (48, 244, 500, 650, 1012, 1140)
ARMS = ((256, 0), (256, 32), (512, 0), (512, 32), (512, 64), (1024, 64))
LANGS = ("ru", "en")
# Frozen labels: six single-occurrence facts in three intentionally confusable pairs.
FACTS = (
    {
        "en": "The migration from SQLite to PostgreSQL was accepted; rollback is no longer planned.",
        "ru": "Миграция с SQLite на PostgreSQL принята; откат больше не планируется.",
        "q_en": "Find the decision approving PostgreSQL as the authoritative database.",
        "q_ru": "Найди решение об утверждении PostgreSQL в качестве основной базы данных.",
    },
    {
        "en": "The migration from SQLite to PostgreSQL was rejected; SQLite remains authoritative.",
        "ru": "Миграция с SQLite на PostgreSQL отклонена; SQLite остаётся источником истины.",
        "q_en": "Find the decision retaining SQLite after rejecting a migration.",
        "q_ru": "Найди решение сохранить SQLite после отказа от миграции.",
    },
    {
        "en": "The failed import can be retried after rebuilding the manifest; do not delete the archive.",
        "ru": "Неудачный импорт можно повторить после пересборки манифеста; архив удалять нельзя.",
        "q_en": "Which recovery instruction requires regenerating the manifest and preserving the archive?",
        "q_ru": "Какая инструкция восстановления требует заново создать манифест и сохранить архив?",
    },
    {
        "en": "The failed import can be retried after restoring the archive; do not rebuild the manifest.",
        "ru": "Неудачный импорт можно повторить после восстановления архива; пересобирать манифест нельзя.",
        "q_en": "Which recovery instruction requires restoring the archive without regenerating the manifest?",
        "q_ru": "Какая инструкция восстановления требует вернуть архив без пересоздания манифеста?",
    },
    {
        "en": "The latency regression was caused by repeated disk reads rather than model inference.",
        "ru": "Регрессия задержки вызвана повторными чтениями с диска, а не инференсом модели.",
        "q_en": "Find the diagnosis blaming redundant storage access for the slowdown, not inference.",
        "q_ru": "Найди диагноз, связывающий замедление с лишним доступом к диску, а не с инференсом.",
    },
    {
        "en": "The latency regression was caused by model inference rather than repeated disk reads.",
        "ru": "Регрессия задержки вызвана инференсом модели, а не повторными чтениями с диска.",
        "q_en": "Find the diagnosis blaming inference for the slowdown, not storage access.",
        "q_ru": "Найди диагноз, связывающий замедление с инференсом, а не с доступом к диску.",
    },
)
FILLER = {
    "en": "The team reviewed the report during the meeting. Participants compared the notes. "
          "The next discussion was scheduled. The available information was recorded. ",
    "ru": "Команда рассмотрела отчёт на встрече. Участники сравнили записи. "
          "Следующее обсуждение запланировали. Доступную информацию зафиксировали. ",
}


def representation(body, prefix, cls, sep, cap, overlap):
    return [(a, b, [cls, *prefix, *body[a:b], sep])
            for a, b in spans(len(body), cap-len(prefix)-2, overlap)]


def reassemble(rows, length, prefix_length):
    result = []
    for a, b, ids in rows:
        part = ids[prefix_length:-1]
        require(0 <= a <= len(result) and b-a == len(part) and b >= len(result),
                "COVERAGE_GAP_OR_ROSTER")
        overlap = len(result)-a
        require(result[a:] == part[:overlap], "OVERLAP_MISMATCH")
        result.extend(part[overlap:])
    require(len(result) == length, "COVERAGE_LENGTH")
    return result


def complete_fact(rows, start, end):
    return any(a <= start and end <= b for a,b,_ in rows)


def rank_sources(scores):
    return rank_sessions(scores)


def occurrences(body, fact):
    return sum(body[i:i+len(fact)] == fact for i in range(len(body)-len(fact)+1))


def body_ids(tok, text, prefix):
    full = tok("search_document: "+text, truncation=False, verbose=False)["input_ids"]
    require(full[:len(prefix)+1] == [tok.cls_token_id,*prefix] and full[-1] == tok.sep_token_id,
            "TOKENIZER_PREFIX")
    return full[len(prefix)+1:-1]


def panel(tok, prefix):
    sources = {}
    for lang in LANGS:
        filler = body_ids(tok,FILLER[lang],prefix)
        base = (filler*(BODY_LENGTH//len(filler)+1))[:BODY_LENGTH]
        facts = [body_ids(tok,f[lang],prefix) for f in FACTS]
        for offset in POSITIONS:
            for label,fact in enumerate(facts):
                require(len(fact)>5 and offset+len(fact)<=BODY_LENGTH,"FACT_INTERVAL")
                body = base[:offset]+fact+base[offset+len(fact):]
                require(len(body)==BODY_LENGTH and occurrences(body,fact)==1,"SINGLE_FACT")
                require(all(occurrences(body,other)==0 for j,other in enumerate(facts) if j!=label),
                        "FOREIGN_FACT")
                sources[lang,offset,label] = (body,offset+len(fact))
    return sources


def make_roster(sources, prefix, tok, cap, overlap):
    roster = {}
    for key,(body,_) in sources.items():
        rows = representation(body,prefix,tok.cls_token_id,tok.sep_token_id,cap,overlap)
        require(reassemble(rows,len(body),len(prefix)+1)==body,"REASSEMBLY")
        require(all(len(ids)<=cap for _,_,ids in rows),"CAP")
        roster[key] = rows
    return roster


def input_stats(roster):
    all_ids = [tuple(ids) for rows in roster.values() for _,_,ids in rows]
    unique = sorted(set(all_ids), key=lambda ids:(len(ids),ids))
    return unique, {"logical_vectors":len(all_ids),"logical_input_tokens":sum(map(len,all_ids)),
                    "unique_vectors":len(unique),"unique_input_tokens":sum(map(len,unique))}


def record_metrics(scores, label, full):
    rank = rank_sources(scores)
    maxima = {i:max(v) for i,v in scores.items()}
    value = maxima[label]
    best = 1+sum(s>value for s in maxima.values())
    worst = sum(s>=value for s in maxima.values())
    return {"hit1":int(rank[0]==label),"hit3":int(label in rank[:3]),
            "unambiguous_hit1":int(worst==1),"guaranteed_hit3":int(worst<=3),
            "tie_at_target":int(worst!=best),"whole_fact":int(full)}


def evaluate(roster, sources, lookup, qv):
    import numpy as np
    by_position = defaultdict(Counter)
    by_direction = defaultdict(Counter)
    cases = {}
    audits = 0
    for qlang in LANGS:
        for dlang in LANGS:
            for offset in POSITIONS:
                for label in range(len(FACTS)):
                    query = qv[qlang,label].astype(np.float64)
                    scores = {}
                    for i in range(len(FACTS)):
                        rows = roster[dlang,offset,i]
                        vectors = np.array([lookup[tuple(ids)] for _,_,ids in rows],dtype=np.float64)
                        scores[i] = (vectors@query).tolist()
                    if label==0:
                        independent = {i:[scalar_dot(lookup[tuple(ids)],query)
                                          for _,_,ids in roster[dlang,offset,i]]
                                       for i in range(len(FACTS))}
                        require(rank_sources(independent)==rank_sources(scores),"SCALAR_RANK")
                        audits+=1
                    full = complete_fact(roster[dlang,offset,label],offset,sources[dlang,offset,label][1])
                    outcome = record_metrics(scores,label,full)
                    cases[qlang,dlang,offset,label] = outcome
                    by_position[str(offset)].update(outcome)
                    by_direction[qlang+"_"+dlang].update(outcome)
    total = Counter()
    for v in cases.values():
        total.update(v)
    return cases, {"total":dict(total),"by_position":dict(by_position),
                   "by_direction":dict(by_direction),"cases":len(cases),"scalar_rank_audits":audits}


def run(model):
    import numpy as np
    net,tok = model_and_tokenizer(model)
    prefix = tok("search_document:",add_special_tokens=False)["input_ids"]
    require(len(prefix)==5,"PREFIX_LENGTH")
    sources = panel(tok,prefix)
    qkeys = [(lang,i) for lang in LANGS for i in range(len(FACTS))]
    qrows = tok(["search_query: "+FACTS[i]["q_"+lang] for lang,i in qkeys],
                truncation=True,max_length=512)["input_ids"]
    qvec,qr = encode_ids(net,tok,qrows)
    qv = dict(zip(qkeys,qvec,strict=True))
    results = {}
    all_cases = {}
    def evaluate_arm(name, roster, lookup, stats, timing):
        cases,metrics = evaluate(roster,sources,lookup,qv)
        results[name] = {**stats,"encoding":timing,**metrics}
        all_cases[name] = cases
    for cap, overlap in ARMS:
        name = f"{cap}_{overlap}"
        roster = make_roster(sources,prefix,tok,cap,overlap)
        unique,stats = input_stats(roster)
        vectors,timing = encode_ids(net,tok,unique)
        require(np.max(np.abs(np.linalg.norm(vectors,axis=1)-1))<.001,"VECTOR_NORM")
        lookup = dict(zip(unique,vectors,strict=True))
        evaluate_arm(name,roster,lookup,stats,timing)
        if (cap,overlap)==(512,64):
            for diagnostic in ("head","head_tail"):
                partial = {key:([rows[0]] if diagnostic=="head" else [rows[0],rows[-1]])
                           for key,rows in roster.items()}
                _,partial_stats = input_stats(partial)
                evaluate_arm(diagnostic,partial,lookup,partial_stats,"replay_only")
        print(name+" complete",file=sys.stderr,flush=True)
    paired = {}
    baseline = all_cases["512_0"]
    for arm,cases in all_cases.items():
        paired[arm] = {}
        for metric in ("hit1","hit3","unambiguous_hit1"):
            c = Counter("gain" if v[metric]>baseline[k][metric] else
                        "loss" if v[metric]<baseline[k][metric] else "tie" for k,v in cases.items())
            paired[arm][metric] = dict(c)
    return {"status":"MEASURED","scope":"synthetic token-stream positions, not natural conversations",
            "source_count":len(sources),"source_body_tokens":BODY_LENGTH,"positions":POSITIONS,
            "queries":qr,"facts":len(FACTS),"complete_arms_reassembled":True,
            "arms":results,"paired_vs_512_0":paired}


if __name__ == "__main__":
    print(json.dumps(run(Path(sys.argv[1])),sort_keys=True,indent=2))
