from datetime import datetime, timezone
import json
import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from app import irrigation_routes as routes
from app.invertech import fingerprint
from test_invertech import config, ha_states


@pytest.fixture
def harness(config, monkeypatch, tmp_path):
    monkeypatch.setenv("GROWMASTER_DATA_ROOT", str(tmp_path))
    routes._write_automatic_state({"enabled": True, "runs": {"2026-01-01": {"existing": {"status": "submitted"}}}, "invertech": config.model_dump()})
    monkeypatch.setattr(routes, "home_assistant_config", lambda: ("http://ha", "test"))
    calls=[]
    mode={"timeout":False,"busy":False,"old_package":False,"eeprom":False}
    def request(req):
        calls.append(req)
        if req.method=="GET":
            if str(req.url).endswith("sensor.growmaster_invertech_configuration"):
                return httpx.Response(200,json={"state":"old" if mode["old_package"] else fingerprint(config)})
            states=ha_states(config,datetime.now(timezone.utc))
            for e in states:
                if mode["busy"] and e["entity_id"]=="script.growmaster_invertech_run": e["state"]="on"
                if mode["old_package"] and e["entity_id"]=="sensor.growmaster_invertech_configuration": e["state"]="old"
                if mode["eeprom"] and e["entity_id"]=="binary_sensor.growmaster_invertech_eeprom": e["state"]="on"
            return httpx.Response(200,json=states)
        if mode["timeout"] and str(req.url).endswith("/script/turn_on"):
            raise httpx.ReadTimeout("uncertain",request=req)
        return httpx.Response(200,json=[])
    original=httpx.Client
    monkeypatch.setattr(routes.httpx,"Client",lambda **kw:original(transport=httpx.MockTransport(request),**kw))
    app=FastAPI();app.include_router(routes.router)
    return TestClient(app),calls,mode


def start(client, **kw):
    return client.post("/api/irrigation/manual-irrigation/start",json={"station":"switch.bed_1","pressure_bar":2.0,"run_seconds":120,**kw})


def test_manual_uses_same_executor_and_persists_exclusion(harness):
    client,calls,_=harness
    result=start(client)
    assert result.status_code==200
    assert result.json()["session"]["status"]=="submitted"
    sent=[json.loads(r.content) for r in calls if r.method=="POST" and str(r.url).endswith("script/turn_on")]
    assert sent[0]["variables"]["pressure_raw"]==20
    assert sent[0]["variables"]["run_seconds"]==120
    state=routes._read_automatic_state()
    assert not state["enabled"] and state["manual"]["active"]
    assert state["runs"]["2026-01-01"]["existing"]["status"]=="submitted"
    assert routes.automatic_irrigation_tick(None)["status"]=="manual_mode"
    assert client.put("/api/irrigation/automatic-irrigation",json={"enabled":True,"run_after_local_time":"07:00"}).status_code==409
    assert start(client).status_code==409


@pytest.mark.parametrize("values",[{"pressure_bar":2.6},{"pressure_bar":2.55},{"pressure_bar":0},{"run_seconds":29},{"run_seconds":3601},{"run_seconds":True},{"station":"switch.unknown"}])
def test_manual_rejects_unsafe_limits_before_network(harness,values):
    client,calls,_=harness
    assert start(client,**values).status_code in (409,422)
    assert not calls
    assert routes._read_automatic_state()["enabled"]


@pytest.mark.parametrize("mode",["busy","old_package","eeprom"])
def test_manual_cannot_bypass_existing_safety(harness,mode):
    client,calls,settings=harness;settings[mode]=True
    assert start(client).json()["session"]["status"]=="blocked"
    assert not [r for r in calls if str(r.url).endswith("script/turn_on")]


def test_timeout_is_not_replayed_and_expired_lease_is_not_renewed(harness):
    client,calls,mode=harness;mode["timeout"]=True
    assert start(client).json()["session"]["status"]=="uncertain"
    assert start(client).status_code==409
    state=routes._read_automatic_state();state["manual"]["expires_at"]=0;routes._write_automatic_state(state)
    calls.clear();routes._invertech_heartbeat_safely()
    assert not calls


def test_stop_revokes_lease_even_offline_and_finish_requires_idle(harness):
    client,calls,mode=harness
    start(client);mode["timeout"]=True
    result=client.post("/api/irrigation/manual-irrigation/stop").json()
    assert result["session"]["expires_at"]==0
    assert result["session"]["status"]=="stop_uncertain"
    assert client.post("/api/irrigation/manual-irrigation/finish").status_code==409
    state=routes._read_automatic_state();state["manual"]["release_after"]=0;routes._write_automatic_state(state)
    mode["busy"]=True
    assert client.post("/api/irrigation/manual-irrigation/finish").status_code==409
    mode["busy"]=False
    result=client.post("/api/irrigation/manual-irrigation/finish")
    assert result.status_code==200
    assert not result.json()["session"]["active"]
    assert not result.json()["automatic"]["enabled"]
    assert len(result.json()["history"])==1


def test_manual_lease_renews_without_enabling_automatic(harness):
    client,calls,_=harness;start(client);calls.clear()
    routes._invertech_heartbeat_safely()
    assert len([r for r in calls if r.method=="POST"])==1
    assert not routes._read_automatic_state()["enabled"]


@pytest.mark.parametrize("pressure,accepted",[(1,True),(20,True),(25,True),(0,False),(26,False),(20.5,False)])
def test_local_package_enforces_manual_pressure(config,pressure,accepted):
    from app.invertech_package import ha_package
    from jinja2.nativetypes import NativeEnvironment
    now=datetime.now(timezone.utc)
    env=NativeEnvironment()
    env.globals.update(now=lambda:now,as_timestamp=lambda x:x.timestamp())
    steps=ha_package(config)["script"]["growmaster_invertech_run"]["sequence"]
    assert env.from_string(steps[1]["value_template"]).render(limits=steps[0]["variables"]["limits"],
        station="switch.bed_1",run_seconds=120,pressure_raw=pressure,expires_at=now.timestamp()+10) is accepted


def test_manual_remote_home_ha_is_rejected_without_network_or_state_change(harness):
    client, calls, _ = harness
    state = routes._read_automatic_state()
    state["invertech"]["executor_topology"] = "unverified"
    routes._write_automatic_state(state)
    response = start(client)
    assert response.status_code == 409
    assert "lokalna" in response.json()["detail"]
    assert not calls
    assert routes._read_automatic_state()["enabled"] is True
    assert not routes._read_automatic_state().get("manual", {}).get("active")
