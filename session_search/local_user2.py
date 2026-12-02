"""Pinned offline USER2 CPU adapter; dependencies are optional for lexical CLI."""
import hashlib
import os
from pathlib import Path

FILES = {
    'config.json':'5de191546241613c6cbce3491be1c9fa8d4fbc09',
    'tokenizer.json':'65a719150e614cd1705bb3f2958eb9d6feb6b207',
    'tokenizer_config.json':'76f78d8d2cbb9a65d1c318c3d7de0c86a52992fc',
    'special_tokens_map.json':'747046c366f1b5572ebd114b85812145c47da1e6',
}
WEIGHTS = 'f4fb765b2302192d3ac2315fd3ee0951f23efca4ad4ad19636b637e81d790529'


def verify_model(path):
    path = Path(path)
    if {p.name for p in path.iterdir()} != set(FILES)|{'model.safetensors'}:
        raise ValueError('MODEL_FILE_ROSTER')
    for name,expected in FILES.items():
        p = path/name
        if p.is_symlink() or not p.is_file():
            raise ValueError('MODEL_FILE_INVALID')
        data = p.read_bytes()
        if hashlib.sha1(f'blob {len(data)}\0'.encode()+data).hexdigest()!=expected:
            raise ValueError('MODEL_CONFIG_MISMATCH')
    p = path/'model.safetensors'
    if p.is_symlink() or not p.is_file():
        raise ValueError('MODEL_FILE_INVALID')
    with p.open('rb') as f:
        if hashlib.file_digest(f,'sha256').hexdigest()!=WEIGHTS:
            raise ValueError('MODEL_WEIGHTS_MISMATCH')


class User2Encoder:
    def __init__(self,path):
        verify_model(path)
        os.environ['HF_HUB_OFFLINE']='1'
        os.environ['TRANSFORMERS_OFFLINE']='1'
        os.environ['TOKENIZERS_PARALLELISM']='false'
        import torch
        import transformers
        if torch.__version__!='2.8.0+cpu' or transformers.__version__!='4.57.1':
            raise ValueError('MODEL_RUNTIME_MISMATCH')
        torch.set_num_threads(2)
        self.torch=torch
        self.tokenizer=transformers.AutoTokenizer.from_pretrained(str(path),local_files_only=True,trust_remote_code=False)
        self.model=transformers.AutoModel.from_pretrained(str(path),local_files_only=True,trust_remote_code=False,attn_implementation='sdpa').eval()

    def encode(self,texts,*,query):
        prefix='search_query: ' if query else 'search_document: '
        inputs=self.tokenizer([prefix+t for t in texts],truncation=True,max_length=512,padding=True,return_tensors='pt')
        with self.torch.inference_mode():
            h=self.model(input_ids=inputs['input_ids'],attention_mask=inputs['attention_mask']).last_hidden_state
            m=inputs['attention_mask'].unsqueeze(-1)
            v=(h*m).sum(1)/m.sum(1)
            return self.torch.nn.functional.normalize(v,p=2,dim=1).tolist()
