"""Generate a non-secret, manual-only Azure canary template; no Azure API calls."""
import argparse
import ast
import base64
import hashlib
import json
from pathlib import Path
import subprocess
import zlib

SOURCE='7a4fa6f15858eaa63036756fda88cf413eaca6bf'
ROOT=Path(__file__).resolve().parents[2]
HERE=Path(__file__).resolve().parent
OLD=HERE.parent/'033-azure-user2'
REPO='TeaShaman-cyber/theseus-session-search-lab'
IMAGE='docker.io/library/python@sha256:1475c4f5b6bcb7d35e57661d6f5d7429ec4041275633c15f2b49350ac898276d'
MODEL='23f65b34cf7632032061f5cc66c14714e6d4cee4'
API='2025-01-01'
ENV='ss-user2-otel-412-env'
JOB='ss-user2-otel-412-job'
ENDPOINT='https://otlp-gateway-prod-eu-west-2.grafana.net/otlp'


def source_files():
    pending=['__init__','embedding_service','embedding_telemetry','local_user2']
    files={}
    while pending:
        module=pending.pop()
        path='session_search/'+module+'.py'
        if path in files:
            continue
        raw=subprocess.check_output(['git','show',SOURCE+':'+path],cwd=ROOT)
        files[path]=hashlib.sha256(raw).hexdigest()
        for node in ast.walk(ast.parse(raw)):
            if isinstance(node,ast.ImportFrom) and node.level==1 and node.module:
                pending.append(node.module)
    return dict(sorted(files.items()))


def template(trace_ids):
    requirements=OLD.joinpath('requirements-observed.txt').read_text() + subprocess.check_output(
        ['git','show',SOURCE+':requirements-embedding-telemetry.txt'],cwd=ROOT,text=True)
    files={'canary.py':HERE.joinpath('canary.py').read_text(),
           'parity.py':OLD.joinpath('parity.py').read_text(),
           'reference.json':OLD.joinpath('reference.json').read_text(),
           'trace-ids.json':json.dumps(trace_ids),
           'requirements.txt':'\n'.join(x for x in requirements.splitlines() if not x.startswith('torch=='))+'\n'}
    payload=base64.b64encode(zlib.compress(json.dumps([source_files(),files]).encode(),9)).decode()
    bootstrap=f"""import base64,hashlib,json,os,pathlib,subprocess,sys,urllib.request,zlib
if len(os.environ.get('GRAFANA_OTLP_TOKEN','')) < 32 or not os.environ.get('GRAFANA_OTLP_INSTANCE_ID','').isdigit():
    raise SystemExit('MANUAL_OTLP_ENROLLMENT_REQUIRED')
manifest,files=json.loads(zlib.decompress(base64.b64decode({payload!r})))
p=pathlib.Path('/tmp/user2-otel-canary');p.mkdir();os.chdir(p)
for path,data in files.items():
    (p/path).write_text(data)
# Public pinned dependencies, no telemetry configuration passed to installers.
install_env={{k:v for k,v in os.environ.items() if not k.startswith(('OTEL_', 'GRAFANA_OTLP_'))}}
subprocess.run([sys.executable,'-m','pip','install','--disable-pip-version-check','--no-cache-dir','--no-deps','--index-url','https://download.pytorch.org/whl/cpu','torch==2.8.0+cpu'],env=install_env,check=True)
subprocess.run([sys.executable,'-m','pip','install','--disable-pip-version-check','--no-cache-dir','-r','requirements.txt'],env=install_env,check=True)
(p/'session_search').mkdir()
for path,sha in manifest.items():
    with urllib.request.urlopen('https://raw.githubusercontent.com/{REPO}/{SOURCE}/'+path,timeout=30) as r:
        raw=r.read(1000001)
    if len(raw)>1000000 or hashlib.sha256(raw).hexdigest()!=sha:
        raise SystemExit('SOURCE_DIGEST_MISMATCH')
    (p/path).write_bytes(raw)
model=p/'model';model.mkdir()
for name in ('model.safetensors','config.json','tokenizer.json','tokenizer_config.json','special_tokens_map.json'):
    urllib.request.urlretrieve('https://huggingface.co/deepvk/USER2-small/resolve/{MODEL}/'+name,model/name)
os.environ.update(HF_HUB_OFFLINE='1',TRANSFORMERS_OFFLINE='1',TOKENIZERS_PARALLELISM='false',PYTHONPATH=str(p))
subprocess.run([sys.executable,'-B','canary.py','--model',str(model),'--reference','reference.json','--trace-ids','trace-ids.json'],check=True)
"""
    tags={'project':'theseus-session-search','issue':'412','lifecycle':'disposable-synthetic-pilot'}
    env={'type':'Microsoft.App/managedEnvironments','apiVersion':API,'name':ENV,'location':'northeurope','tags':tags,
         'properties':{'appLogsConfiguration':{'destination':None},'workloadProfiles':[{'name':'Consumption','workloadProfileType':'Consumption'}],'zoneRedundant':False}}
    job={'type':'Microsoft.App/jobs','apiVersion':API,'name':JOB,'location':'northeurope','tags':tags,
         'dependsOn':[f"[resourceId('Microsoft.App/managedEnvironments','{ENV}')]"],
         'properties':{'environmentId':f"[resourceId('Microsoft.App/managedEnvironments','{ENV}')]",
                       'workloadProfileName':'Consumption',
                       'configuration':{'triggerType':'Manual','replicaTimeout':900,'replicaRetryLimit':0,
                                        'secrets':[{'name':'grafana-otlp-token','value':'UNCONFIGURED'}],
                                        'manualTriggerConfig':{'parallelism':1,'replicaCompletionCount':1}},
                       'template':{'containers':[{'name':'probe','image':IMAGE,'command':['python'],'args':['-c',bootstrap],
                                                  'resources':{'cpu':2,'memory':'4Gi'},
                                                  'env':[{'name':'SESSION_SEARCH_ENVIRONMENT','value':'azure-embedding-candidate'},
                                                         {'name':'SESSION_SEARCH_SERVICE_VERSION','value':'canary-038'},
                                                         {'name':'OTEL_EXPORTER_OTLP_PROTOCOL','value':'http/protobuf'},
                                                         {'name':'OTEL_EXPORTER_OTLP_ENDPOINT','value':ENDPOINT},
                                                         {'name':'GRAFANA_OTLP_INSTANCE_ID','value':'UNCONFIGURED'},
                                                         {'name':'GRAFANA_OTLP_TOKEN','secretRef':'grafana-otlp-token'}]}]}}}
    return {'$schema':'https://schema.management.azure.com/schemas/2019-04-01/deploymentTemplate.json#','contentVersion':'1.0.0.0','resources':[env,job]}


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--trace-ids',type=Path,required=True)
    args=parser.parse_args()
    print(json.dumps(template(json.loads(args.trace_ids.read_bytes()))))
