"""Synthetic transport check; no user key, network or task claim."""
import hashlib,json,sys,unittest
from unittest.mock import patch
from uuid import uuid4

sys.path.insert(0,sys.argv.pop(1))
import transport

class HeaderTests(unittest.TestCase):
    def test_application_header_preserves_signed_body_and_transport_boundary(self):
        observed=[];signed=[]
        class Reply:
            status=200
            def read(self,limit):return b'{"version":"questlog.dispatcher.v1"}'
            def getheader(self,name):return 'application/json' if name=='Content-Type' else None
        class Connection:
            def __init__(self,host,timeout):self.host=host;self.timeout=timeout
            def request(self,*args):observed.append(args)
            def getresponse(self):return Reply()
            def close(self):pass
        worker=str(uuid4());operation=str(uuid4())
        def signer(value):signed.append(value);return 'synthetic-signature'
        with patch.object(transport.http.client,'HTTPSConnection',Connection):
            transport.Client(worker,signer).call('poll',{},operation)
        method,path,raw,headers=observed[0]
        self.assertEqual(method,'POST');self.assertEqual(path,transport.PATH)
        self.assertEqual(headers['User-Agent'],'QuestLogDispatcher/1.0 (Desktop read-only worker)')
        self.assertEqual(json.loads(raw),{'version':transport.VERSION,'operation':'poll','operation_id':operation,'payload':{}})
        self.assertTrue(signed[0].endswith(hashlib.sha256(raw).hexdigest().encode()))
        self.assertFalse({'cookie','authorization','proxy-authorization','origin'} & {k.lower() for k in headers})

if __name__=='__main__':unittest.main()
