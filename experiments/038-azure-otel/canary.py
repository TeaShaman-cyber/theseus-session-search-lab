"""One finite synthetic USER2/OTLP canary. No source corpus or serving endpoint."""
import argparse
import json
import os
from pathlib import Path
from urllib.parse import urlparse

from session_search.embedding_service import EmbeddingService, RECIPE
from session_search.embedding_telemetry import telemetry_from_env
from session_search.local_user2 import User2Encoder
from parity import DOCS, QUERIES, compare


def require(ok, code):
    if not ok:
        raise ValueError(code)


def run(model, reference, trace_ids):
    endpoint = urlparse(os.environ.get('OTEL_EXPORTER_OTLP_ENDPOINT', ''))
    require(endpoint.scheme == 'https' and endpoint.hostname == 'otlp-gateway-prod-eu-west-2.grafana.net'
            and endpoint.path.rstrip('/') == '/otlp' and not endpoint.username and not endpoint.password
            and not endpoint.query and not endpoint.fragment, 'OTLP_ENDPOINT')
    require(bool(os.environ.get('OTEL_EXPORTER_OTLP_HEADERS')), 'OTLP_HEADERS_REQUIRED')
    # The native OTLP exporter consumes its operator-provided configuration.
    # No credential values are copied, printed, or passed as command arguments.
    telemetry = telemetry_from_env(backend='azure')
    try:
        service = EmbeddingService(lambda: User2Encoder(model), telemetry.tracer, telemetry.meter)
        parent = '00-' + trace_ids['success'] + '-' + trace_ids['parent'] + '-01'
        docs = service.execute({'recipe':RECIPE,'kind':'document','texts':list(DOCS)}, traceparent=parent)
        queries = service.execute({'recipe':RECIPE,'kind':'query','texts':list(QUERIES)}, traceparent=parent)
        result = compare(json.loads(reference.read_bytes()), docs['vectors']+queries['vectors'], len(DOCS))
        try:
            service.execute({'recipe':'invalid-synthetic-recipe','kind':'document','texts':['synthetic validation canary']},
                            traceparent='00-'+trace_ids['failure']+'-'+trace_ids['parent']+'-01')
        except ValueError as exc:
            require(str(exc)=='RECIPE_MISMATCH','EXPECTED_FAILURE')
        else:
            raise ValueError('VALIDATION_ACCEPTED')
        require(telemetry.flush(), 'SDK_FLUSH')
        print('CANARY_LOCAL_CHECKS '+json.dumps(result,allow_nan=False), flush=True)
    finally:
        telemetry.shutdown()


if __name__ == '__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--model',type=Path,required=True)
    p.add_argument('--reference',type=Path,required=True)
    p.add_argument('--trace-ids',type=Path,required=True)
    args=p.parse_args()
    run(args.model,args.reference,json.loads(args.trace_ids.read_bytes()))
