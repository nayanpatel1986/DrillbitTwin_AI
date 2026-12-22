"""Grant-management checks against the explicitly isolated development database."""
import os
import uuid
import subprocess
import sys
import time

import pytest
import requests
from sqlalchemy import create_engine, text

from auth.utils import create_access_token
from services.witsml_dev_access import DEV_DB, install_dev_access


def test_grants_are_atomic_and_admin_only():
    if os.getenv('DATABASE_URL') != DEV_DB:
        pytest.skip('needs the disposable WITSML development database (tests/init_witsml_dev_db.py)')
    engine = create_engine(DEV_DB)
    install_dev_access(engine)
    suffix = uuid.uuid4().hex[:12]
    admin, viewer = 'grant-admin-' + suffix, 'grant-viewer-' + suffix
    rig_a, rig_b, client = 'grant-a-' + suffix, 'grant-b-' + suffix, 'grant-client-' + suffix
    process = subprocess.Popen([sys.executable, '-c',
        'from fastapi import FastAPI; from services.witsml_dev_admin import router; '
        'import uvicorn; app=FastAPI(); app.include_router(router); '
        'uvicorn.run(app,host="127.0.0.1",port=18083,log_level="error")'])
    try:
        for _ in range(50):
            try:
                requests.get('http://127.0.0.1:18083/docs', timeout=1)
                break
            except requests.ConnectionError:
                time.sleep(0.1)
        else:
            raise RuntimeError('Isolated test server failed to start')
        with engine.begin() as conn:
            conn.execute(text("INSERT INTO users(username,email,hashed_password,role,is_active) VALUES "
                              "(:a,:ae,'unused','admin',true),(:v,:ve,'unused','viewer',true)"),
                         {'a': admin, 'ae': admin + '@example.invalid', 'v': viewer, 've': viewer + '@example.invalid'})
        ah = {'Authorization': 'Bearer ' + create_access_token({'sub': admin})}
        vh = {'Authorization': 'Bearer ' + create_access_token({'sub': viewer})}
        with requests.Session() as http:
            http_url = 'http://127.0.0.1:18083'
            for rig in (rig_a, rig_b):
                assert http.put(http_url + '/witsml-dev-admin/rigs/' + rig, headers=ah, json={'name': rig, 'rig_type': 'test'}).status_code == 200
            assert http.post(http_url + '/witsml-dev-admin/clients/' + client, headers=ah,
                             json={'password': 'test-password-123456', 'rig_ids': [rig_a]}).status_code == 201
            url = http_url + '/witsml-dev-admin/clients/' + client + '/grants'
            assert http.put(url, headers=vh, json={'rig_ids': [rig_b]}).status_code == 403
            assert http.put(url, headers=ah, json={'rig_ids': [rig_b, 'missing']}).status_code == 400
            rows = http.get(http_url + '/witsml-dev-admin/clients', headers=ah).json()
            assert next(row for row in rows if row['username'] == client)['rig_ids'] == [rig_a]
            assert http.put(url, headers=ah, json={'rig_ids': [rig_b]}).status_code == 200
            rows = http.get(http_url + '/witsml-dev-admin/clients', headers=ah).json()
            assert next(row for row in rows if row['username'] == client)['rig_ids'] == [rig_b]
            assert http.put(url, headers=ah, json={'rig_ids': []}).status_code == 200
            assert http.post(http_url + '/witsml-dev-admin/clients/' + client + '/revoke', headers=ah).status_code == 200
            assert http.put(url, headers=ah, json={'rig_ids': [rig_a]}).status_code == 404
            assert any(row['action'] == 'update_client_grants' for row in http.get(http_url + '/witsml-dev-admin/audit', headers=ah).json())
    finally:
        process.terminate()
        process.wait(timeout=10)
        with engine.begin() as conn:
            conn.execute(text('DELETE FROM witsml_dev_admin_audit WHERE actor=:a'), {'a': admin})
            conn.execute(text('DELETE FROM witsml_dev_grants WHERE username=:u'), {'u': client})
            conn.execute(text('DELETE FROM witsml_dev_clients WHERE username=:u'), {'u': client})
            conn.execute(text('DELETE FROM witsml_dev_rigs WHERE id IN (:a,:b)'), {'a': rig_a, 'b': rig_b})
            conn.execute(text('DELETE FROM users WHERE username IN (:a,:v)'), {'a': admin, 'v': viewer})
        engine.dispose()


if __name__ == '__main__':
    test_grants_are_atomic_and_admin_only()
    print('Grant authorization, atomic replacement, revocation and audit checks passed')
