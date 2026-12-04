"""One independent historical page process. Private payload remains on local pipes."""
import json
from pathlib import Path
import sys

from historical import read_historical, encoded

if __name__=='__main__':
    request=json.load(sys.stdin)
    try:
        result,timing=read_historical(Path(request['root']),Path(request['path']),request['cursor'])
        sys.stdout.buffer.write(encoded({'page':result,'timing':timing}))
    except (ValueError,OSError,RuntimeError) as exc:
        code=str(exc)
        sys.stdout.buffer.write(encoded({'status':'ERROR','code':code if code.isascii() and code.isupper() and len(code)<80 and code.replace('_','').isalnum() else type(exc).__name__}))
        raise SystemExit(1) from None
