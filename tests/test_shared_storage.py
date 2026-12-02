import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from settlements.shared import shared_router

@pytest.mark.parametrize('backend', ['sqlite', 'postgres'])
def test_shared_storage(tmp_path, backend):
    url = os.getenv('TEST_DATABASE_URL') if backend == 'postgres' else None
    if backend == 'postgres' and not url:
        pytest.skip('Set TEST_DATABASE_URL to a dedicated PostgreSQL test database')
    def client():
        app = FastAPI()
        app.include_router(shared_router(tmp_path / 'shared.db', Path('frontend/shared-settlement.html'), database_url=url))
        return TestClient(app)
    def headers(token):
        return {'Authorization': 'Bearer '+token}
    c = client()
    r = c.post('/api/shared/create', json={'title':'test','participants':['A','B','C'],'owner':'A','rows':[{'key':'1','from_participant':'C','to_participant':'A','amount':100},{'key':'2','from_participant':'C','to_participant':'B','amount':200}]})
    assert r.status_code == 200, r.text
    owner = r.json()['token']
    b = c.post('/api/shared/invite', params={'participant':'B'}, headers=headers(owner)).json()['token']
    assert c.post('/api/shared/status',headers=headers(b),json={'key':'1','status':'CONFIRMED'}).status_code == 403
    def confirm(pair):
        token,key=pair
        return c.post('/api/shared/status',headers=headers(token),json={'key':key,'status':'CONFIRMED'}).status_code
    with ThreadPoolExecutor(2) as pool:
        assert list(pool.map(confirm, [(owner,'1'),(b,'2')])) == [200,200]
    state = client().get('/api/shared/state',headers=headers(owner)).json()
    assert state['confirmed'] == 2
    assert sum(r['amount'] for r in state['rows']) == 300
    assert len(state['activities']) == 2
    new = c.post('/api/shared/invite',params={'participant':'B'},headers=headers(owner)).json()['token']
    assert c.get('/api/shared/state',headers=headers(b)).status_code == 401
    assert c.get('/api/shared/state',headers=headers(new)).json()['confirmed'] == 2


def test_group_link(tmp_path):
    app = FastAPI()
    app.include_router(shared_router(tmp_path/'group.db', Path('frontend/shared-settlement.html')))
    c = TestClient(app)
    def h(t): return {'Authorization':'Bearer '+t}
    owner = c.post('/api/shared/create',json={'title':'group','participants':['A','B'],'rows':[{'key':'1','from_participant':'A','to_participant':'B','amount':100}]}).json()['token']
    group = c.post('/api/shared/group-link',headers=h(owner)).json()['token']
    assert group != owner
    state = c.get('/api/shared/state',headers=h(group)).json()
    assert state['actor']=='' and not state['owner'] and len(state['rows'])==1
    assert c.post('/api/shared/group-link',headers=h(group)).status_code==403
    assert c.post('/api/shared/invite?participant=A',headers=h(group)).status_code==403
    assert c.post('/api/shared/status',headers=h(group),json={'key':'1','status':'SENT'}).json()['confirmed']==0
    assert c.post('/api/shared/status',headers=h(group),json={'key':'1','status':'CONFIRMED'}).json()['confirmed']==1
    assert c.get('/api/shared/state',headers=h(owner)).json()['confirmed']==1
    assert c.post('/api/shared/status',headers=h(group),json={'key':'1','status':'SENT'}).status_code==409
