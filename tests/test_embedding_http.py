import io
import json
import unittest
from session_search.local_semantic import RECIPE
from session_search.embedding_http import EmbeddingApplication, MAX_BODY

TOKEN = 'synthetic-test-token-not-for-production'


class EmbeddingHTTPTest(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.app = EmbeddingApplication(self.execute, TOKEN)

    def execute(self, payload, *, traceparent=None):
        self.calls.append((payload, traceparent))
        return {'recipe': RECIPE, 'vectors': [[1.0]+[0.0]*383 for _ in payload['texts']]}

    def request(self, raw=None, **overrides):
        if raw is None:
            raw=json.dumps({'recipe':RECIPE,'kind':'document','texts':['synthetic']}).encode()
        env={'REQUEST_METHOD':'POST','PATH_INFO':'/v1/embeddings','QUERY_STRING':'',
             'CONTENT_TYPE':'application/json','CONTENT_LENGTH':str(len(raw)),
             'HTTP_AUTHORIZATION':'Bearer '+TOKEN,'wsgi.input':io.BytesIO(raw)}
        env.update(overrides); observed=[]
        body=b''.join(self.app(env,lambda status,headers:observed.append((status,dict(headers)))))
        status,headers=observed[0];self.assertEqual(int(headers['Content-Length']),len(body))
        self.assertEqual(headers['Cache-Control'],'no-store')
        return int(status.split()[0]),json.loads(body)

    def test_valid_request_and_parent(self):
        parent='00-'+'a'*32+'-'+'b'*16+'-01'
        status,r=self.request(HTTP_TRACEPARENT=parent)
        self.assertEqual(status,200);self.assertEqual(len(r['vectors'][0]),384)
        self.assertEqual(self.calls[0][1],parent)

    def test_unauthorized_requests_do_not_invoke_model(self):
        for auth in ('','Bearer wrong'):
            self.assertEqual(self.request(HTTP_AUTHORIZATION=auth),(401,{'error':'UNAUTHORIZED'}))
        self.assertEqual(self.calls,[])

    def test_invalid_framing_and_payload(self):
        for overrides,status in [({'CONTENT_LENGTH':str(MAX_BODY+1)},413),({'CONTENT_LENGTH':'-1'},400),({'CONTENT_LENGTH':'100000'},400),({'CONTENT_TYPE':'text/plain'},415),({'REQUEST_METHOD':'GET'},405),({'PATH_INFO':'/other'},404),({'QUERY_STRING':'x=1'},400)]:
            self.assertEqual(self.request(**overrides)[0],status)
        for raw in (b'{',b'{"recipe":"a","recipe":"b"}',b'{"x":NaN}',b'\xff',b'['*2000+b']'*2000):
            self.assertEqual(self.request(raw)[0],400)
        self.assertEqual(self.calls,[])

    def test_validation_and_internal_errors_are_sanitized(self):
        self.assertEqual(self.request(json.dumps({'recipe':'wrong','kind':'document','texts':['private-marker']}).encode()),(400,{'error':'INVALID_REQUEST'}))
        def fail(*args,**kwargs):raise RuntimeError('private exception marker')
        self.app=EmbeddingApplication(fail,TOKEN)
        self.assertEqual(self.request(),(500,{'error':'EMBEDDING_FAILED'}))

    def test_empty_credential_rejected(self):
        with self.assertRaises(ValueError):EmbeddingApplication(self.execute,'')

    def test_invalid_encoder_response_rejected(self):
        self.app=EmbeddingApplication(lambda *a,**kw:{'recipe':RECIPE,'vectors':[[0.]*384]},TOKEN)
        self.assertEqual(self.request(),(500,{'error':'EMBEDDING_FAILED'}))

    def test_http_media_type_and_auth_scheme_are_case_insensitive(self):
        for media in ('application/json; charset=utf-8','Application/JSON','APPLICATION/JSON; charset=UTF-8'):
            self.assertEqual(self.request(CONTENT_TYPE=media,HTTP_AUTHORIZATION='bearer '+TOKEN)[0],200)
        self.assertEqual(self.request(HTTP_AUTHORIZATION='BEARER '+TOKEN.swapcase())[0],401)
        self.assertEqual(self.request(CONTENT_TYPE='application/json; charset=iso-8859-1')[0],415)

    def test_unauthorized_response_advertises_bearer_challenge(self):
        observed=[]
        body=b''.join(self.app({},lambda status,headers:observed.append((status,dict(headers)))))
        self.assertEqual(observed[0][0],'401 Unauthorized')
        self.assertEqual(observed[0][1]['WWW-Authenticate'],'Bearer')
        self.assertNotIn(TOKEN,body.decode())

    def test_method_not_allowed_advertises_post(self):
        for method in ('GET','HEAD','OPTIONS'):
            observed=[]
            env={'HTTP_AUTHORIZATION':'Bearer '+TOKEN,'PATH_INFO':'/v1/embeddings','REQUEST_METHOD':method}
            body=b''.join(self.app(env,lambda status,headers, observed=observed:observed.append((status,dict(headers)))))
            self.assertEqual(observed[0][0],'405 Method Not Allowed')
            self.assertEqual(observed[0][1]['Allow'],'POST')
            self.assertEqual(json.loads(body),{'error':'METHOD_NOT_ALLOWED'})
        self.assertEqual(self.calls,[])
