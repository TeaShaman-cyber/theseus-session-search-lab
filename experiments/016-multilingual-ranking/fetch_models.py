"""Fetch only two exact public ONNX files and two tokenizer artifacts."""
from pathlib import Path
import hashlib
import subprocess
import sys
from ranking_probe import MODELS

def main(root):
    root.mkdir(exist_ok=False)
    for kind,(repo,revision,model_sha,token_sha) in MODELS.items():
        dest=root/kind
        dest.mkdir()
        for remote,local,sha in (("onnx/model_quint8_avx2.onnx","model.onnx",model_sha),
                                 ("tokenizer.json","tokenizer.json",token_sha)):
            p=dest/local
            subprocess.run(["curl","-fsSL","--proto","=https","--proto-redir","=https",
                            "--max-time","120","--max-filesize","140000000",
                            f"https://huggingface.co/{repo}/resolve/{revision}/{remote}","-o",str(p)],check=True)
            with p.open("rb") as f:
                if hashlib.file_digest(f,"sha256").hexdigest()!=sha:raise ValueError("model digest")
if __name__=="__main__":
    main(Path(sys.argv[1]))
