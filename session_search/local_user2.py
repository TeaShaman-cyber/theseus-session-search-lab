"""Pinned offline USER2 CPU adapter; dependencies are optional for lexical CLI."""
import hashlib
import os
from pathlib import Path
import struct

from .local_semantic import vector_blob
from .user2_windows import WINDOW_RECIPE, plan_documents, plan_stream_document

FILES = {
    'config.json':'ccf3bfc44ddc6eb2184c35347b975c17d1bffe7a63103e5fdc92c6a48adc062c',
    'tokenizer.json':'8bdc337bdee65a5fdb697df1ac7453b2ae5c34c105125eac5f68c87827395c4e',
    'tokenizer_config.json':'818f4315a225493cfb33e07d6cb49e56432a90364ef080cbe0c594ceb28ec59a',
    'special_tokens_map.json':'2ea3c1eb27baf06d75115d453c067c1832d7101a97243b298a4af8d59c916d62',
}
WEIGHTS = 'f4fb765b2302192d3ac2315fd3ee0951f23efca4ad4ad19636b637e81d790529'


def verify_tokenizer_files(path):
    path = Path(path).resolve(strict=True)
    for name,expected in FILES.items():
        p = path/name
        if p.is_symlink() or not p.is_file():
            raise ValueError('MODEL_FILE_INVALID')
        data = p.read_bytes()
        if hashlib.sha256(data).hexdigest()!=expected:
            raise ValueError('MODEL_CONFIG_MISMATCH')
    return path


def verify_model(path):
    path = Path(path).resolve(strict=True)
    if {p.name for p in path.iterdir()} != set(FILES)|{'model.safetensors'}:
        raise ValueError('MODEL_FILE_ROSTER')
    verify_tokenizer_files(path)
    p = path/'model.safetensors'
    if p.is_symlink() or not p.is_file():
        raise ValueError('MODEL_FILE_INVALID')
    with p.open('rb') as f:
        if hashlib.file_digest(f,'sha256').hexdigest()!=WEIGHTS:
            raise ValueError('MODEL_WEIGHTS_MISMATCH')


def verify_runtime(torch_version, transformers_version, tokenizer_version):
    if (torch_version, transformers_version, tokenizer_version) != ('2.8.0+cpu','4.57.1','0.22.1'):
        raise ValueError('MODEL_RUNTIME_MISMATCH')


class User2Encoder:
    def __init__(self,path):
        verify_model(path)
        os.environ['HF_HUB_OFFLINE']='1'
        os.environ['TRANSFORMERS_OFFLINE']='1'
        os.environ['TOKENIZERS_PARALLELISM']='false'
        import torch
        import transformers
        import tokenizers
        verify_runtime(torch.__version__, transformers.__version__, tokenizers.__version__)
        torch.set_num_threads(2)
        self.torch=torch
        self.tokenizer=transformers.AutoTokenizer.from_pretrained(str(path),local_files_only=True,trust_remote_code=False)
        self.model=transformers.AutoModel.from_pretrained(str(path),local_files_only=True,trust_remote_code=False,attn_implementation='sdpa').eval()

    def encode(self,texts,*,query):
        prefix='search_query: ' if query else 'search_document: '
        inputs=self.tokenizer([prefix+t for t in texts],truncation=True,max_length=512,padding=True,return_tensors='pt')
        return self._pool(inputs)

    def _pool(self, inputs):
        with self.torch.inference_mode():
            h=self.model(input_ids=inputs['input_ids'],attention_mask=inputs['attention_mask']).last_hidden_state
            m=inputs['attention_mask'].unsqueeze(-1)
            v=(h*m).sum(1)/m.sum(1)
            return self.torch.nn.functional.normalize(v,p=2,dim=1).tolist()

    def _encode_token_rows(self, rows):
        width = max(len(row) for row in rows)
        ids = self.torch.full((len(rows), width), self.tokenizer.pad_token_id, dtype=self.torch.long)
        mask = self.torch.zeros_like(ids)
        for i, row in enumerate(rows):
            ids[i, :len(row)] = self.torch.tensor(row, dtype=self.torch.long)
            mask[i, :len(row)] = 1
        return self._pool({'input_ids': ids, 'attention_mask': mask})

    def encode_windows(self, texts):
        """Explicit full-window recipe; existing single-vector encode is unchanged."""
        plans = plan_documents(self.tokenizer, texts)
        flat = [window for document in plans for window in document]
        results = list(self._iter_windows(flat))
        documents = []
        offset = 0
        for plan in plans:
            documents.append(results[offset:offset+len(plan)])
            offset += len(plan)
        return {'recipe': WINDOW_RECIPE, 'documents': documents}

    def encode_window_stream(self, text):
        """Admit one complete source before returning its bounded-batch iterator."""
        plan = plan_stream_document(self.tokenizer, text)
        return WINDOW_RECIPE, self._iter_windows(plan)

    def _iter_windows(self, flat):
        for offset in range(0, len(flat), 8):
            batch = flat[offset:offset+8]
            vectors = self._encode_token_rows([window.input_ids for window in batch])
            if len(vectors) != len(batch):
                raise ValueError('VECTOR_ROSTER')
            for window, vector in zip(batch, vectors, strict=True):
                yield {'start': window.start, 'end': window.end,
                                'vector': list(struct.unpack('<384f', vector_blob(vector)))}
