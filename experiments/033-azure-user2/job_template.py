"""Build a synthetic-only, bounded ARM pilot. No cloud API invocation."""
import argparse
import base64
import json
from pathlib import Path
import zlib
import struct

IMAGE='docker.io/library/python@sha256:1475c4f5b6bcb7d35e57661d6f5d7429ec4041275633c15f2b49350ac898276d'
API='2025-01-01'
ENV='ss-user2-412-env'
JOB='ss-user2-412-job'
REV='23f65b34cf7632032061f5cc66c14714e6d4cee4'


def template(adapter, parity, requirements, reference):
    rows=json.loads(reference)
    binary=base64.b64encode(struct.pack('<'+str(len(rows)*384)+'f',*(v for row in rows for v in row))).decode()
    payload=base64.b64encode(zlib.compress(json.dumps([adapter,parity,requirements,binary]).encode(),9)).decode()
    bootstrap=f'''import base64,json,os,pathlib,subprocess,sys,urllib.request,zlib,struct
adapter,probe,requirements,binary=json.loads(zlib.decompress(base64.b64decode({payload!r})))
p=pathlib.Path('/tmp/user2-pilot');p.mkdir();os.chdir(p)
(p/'session_search').mkdir();(p/'session_search/local_user2.py').write_text(adapter);(p/'parity.py').write_text(probe);raw=base64.b64decode(binary);v=struct.unpack('<'+str(len(raw)//4)+'f',raw);(p/'reference.json').write_text(json.dumps([v[i:i+384] for i in range(0,len(v),384)]))
(p/'requirements.txt').write_text('\\n'.join(x for x in requirements.splitlines() if not x.startswith('torch=='))+'\\n')
subprocess.run([sys.executable,'-m','pip','install','--disable-pip-version-check','--no-cache-dir','--no-deps','--index-url','https://download.pytorch.org/whl/cpu','torch==2.8.0+cpu'],check=True)
subprocess.run([sys.executable,'-m','pip','install','--disable-pip-version-check','--no-cache-dir','-r','requirements.txt'],check=True)
model=p/'model';model.mkdir()
for name in ('model.safetensors','config.json','tokenizer.json','tokenizer_config.json','special_tokens_map.json'):
    urllib.request.urlretrieve('https://huggingface.co/deepvk/USER2-small/resolve/{REV}/'+name,model/name)
os.environ.update(HF_HUB_OFFLINE='1',TRANSFORMERS_OFFLINE='1',TOKENIZERS_PARALLELISM='false',PYTHONPATH=str(p))
subprocess.run([sys.executable,'-B','parity.py','--model',str(model),'--reference','reference.json'],check=True)
'''
    tags={'project':'theseus-session-search','issue':'412','lifecycle':'disposable-synthetic-pilot'}
    env={'type':'Microsoft.App/managedEnvironments','apiVersion':API,'name':ENV,'location':'northeurope','tags':tags,'properties':{'appLogsConfiguration':{'destination':None},'workloadProfiles':[{'name':'Consumption','workloadProfileType':'Consumption'}],'zoneRedundant':False}}
    job={'type':'Microsoft.App/jobs','apiVersion':API,'name':JOB,'location':'northeurope','tags':tags,'dependsOn':[f"[resourceId('Microsoft.App/managedEnvironments','{ENV}')]"],'properties':{'environmentId':f"[resourceId('Microsoft.App/managedEnvironments','{ENV}')]",'workloadProfileName':'Consumption','configuration':{'triggerType':'Manual','replicaTimeout':900,'replicaRetryLimit':0,'manualTriggerConfig':{'parallelism':1,'replicaCompletionCount':1}},'template':{'containers':[{'name':'probe','image':IMAGE,'command':['python'],'args':['-c',bootstrap],'resources':{'cpu':2,'memory':'4Gi'}}]}}}
    return {'$schema':'https://schema.management.azure.com/schemas/2019-04-01/deploymentTemplate.json#','contentVersion':'1.0.0.0','resources':[env,job]}


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--reference',type=Path,required=True);args=p.parse_args()
    root=Path(__file__).resolve().parents[2];here=Path(__file__).resolve().parent
    print(json.dumps(template((root/'session_search/local_user2.py').read_text(),(here/'parity.py').read_text(),(here/'requirements-observed.txt').read_text(),args.reference.read_text())))


if __name__=='__main__':
    main()
