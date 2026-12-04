"""Separate interpreter continuation. Private input and output via parent pipes only."""
import json
from pathlib import Path
import sys

from compact import encoded
from source_adapter import read_local

if __name__=='__main__':
    request=json.load(sys.stdin)
    try:
        result,timing=read_local(Path(request['root']),Path(request['path']),request['cursor'])
        sys.stdout.buffer.write(encoded({'page':result,'timing':timing}))
    except (ValueError,OSError) as exc:
        # Do not expose paths or arbitrary filesystem error messages.
        sys.stdout.buffer.write(encoded({'status':'ERROR','code':str(exc) if isinstance(exc,ValueError) and str(exc).isupper() else type(exc).__name__}))
        raise SystemExit(1) from None
