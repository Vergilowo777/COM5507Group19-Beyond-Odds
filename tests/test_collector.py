import sys
import tempfile
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from collector import make_parser,run,parse_json_list,is_game_event

CONDITION='0x'+'a'*64
TOKEN='123456789123456789'
EVENT={'id':'12345','slug':'nba-bos-lal-2026-11-06','title':'Celtics vs Lakers','gameId':'game-1','markets':[{'id':'990','slug':'nba-bos-lal-2026-11-06','question':'Celtics vs Lakers','sportsMarketType':'moneyline','conditionId':CONDITION,'gameStartTime':'2026-11-07 01:00:00+00','outcomes':'["Celtics", "Lakers"]','clobTokenIds':'["'+TOKEN+'"]','volume':50000}]}

class StubClient:
    def __init__(self): self.logs=[]
    def get(self,base,endpoint,params):
        self.logs.append(dict(requested_at_utc='2026-11-06',source=base,endpoint=endpoint,http_status=200,attempt=1,elapsed_ms=1,row_count=1,cache_hit=0,cursor_hash='',error='',trace_id=''))
        if endpoint=='/events/keyset': return {'events':[EVENT],'next_cursor':None}
        if endpoint=='/v2/trades':
            trade={'condition_id':CONDITION,'token_id':TOKEN,'transaction_hash':'0xtx','price':0.47,'size':5,'timestamp':1794000000,'side':'BUY'}
            return {'data':[trade,trade],'pagination':{'has_more':False,'next_cursor':None}}
        if endpoint=='/v2/prices-history': return {'data':[{'timestamp':1794000000,'price':0.47,'resolution_seconds':60}],'pagination':{'has_more':False}}
        raise AssertionError(endpoint)

class TestCollector(unittest.TestCase):
    def test_json_array(self): self.assertEqual(parse_json_list('["A","B"]'),['A','B'])
    def test_event_flag(self): self.assertTrue(is_game_event(EVENT))
    def test_fixture_pipeline(self):
        with tempfile.TemporaryDirectory() as temp:
            args=make_parser().parse_args(['--outdir',temp,'--max-events','1','--max-markets','1','--max-price-tokens','1'])
            s=run(args,StubClient())
            self.assertEqual((s['event_count'],s['market_count'],s['trade_rows'],s['price_rows']),(1,1,1,1))
            self.assertEqual(s['data_quality'][2]['duplicates_removed'],1)
            self.assertTrue((Path(temp)/'report_for_ppt.md').exists())

if __name__=='__main__': unittest.main()
