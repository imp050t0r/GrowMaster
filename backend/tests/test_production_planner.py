from datetime import date,timedelta
import pytest
from app.models import Crop,Variety
from test_succession import setup
import json
from app.models import (IrrigationBedProfile, IrrigationCropProfile,
                        IrrigationValveZone, IrrigationValveBed, IrrigationStationMapping)

START=date(date.today().year+1,5,1)
END=START+timedelta(days=120)


def shared_profiles(db, beds, crop_ids, *, station=False):
    if station:
        for bed in beds:
            db.add(IrrigationStationMapping(farm_id=1, bed_id=bed.id, station_entity='switch.shared'))
    else:
        zone = IrrigationValveZone(farm_id=1, controller_id='test', station_number=1, name='Shared')
        db.add(zone); db.flush()
        db.add_all([IrrigationValveBed(zone_id=zone.id, bed_id=b.id) for b in beds])
    for bed in beds:
        db.add(IrrigationBedProfile(farm_id=1, bed_id=bed.id, parameters=json.dumps({
            'field_capacity_pct':30, 'wilting_point_pct':15, 'efficiency_pct':90,
            'flow_l_min':7.5, 'max_application_mm':10, 'source':'test'})))
    for crop_id in crop_ids:
        db.add(IrrigationCropProfile(farm_id=1, crop_id=crop_id, parameters=json.dumps({
            'kc_initial':1, 'kc_mid':1, 'kc_late':1, 'root_depth_m':.3,
            'depletion_fraction':.5, 'source':'test'})))
    db.commit()


@pytest.mark.parametrize('station', [False, True])
def test_shared_valve_allows_different_crops_with_compatible_profiles(setup, station):
    db,beds,variety,_,_,client=prepare(setup)
    crop,_=other_crop(db)
    shared_profiles(db,beds[:2],[variety.crop_id,crop.id],station=station)
    report=request(client,[variety.crop_id,crop.id],max_beds=2).json()
    assert {p['crop_id'] for p in report['proposals']}=={variety.crop_id,crop.id}
    assert all(p['shared_irrigation'] for p in report['proposals'])
    assert not db.dirty and not db.new


def test_shared_valve_preserves_rotation_for_each_bed(setup):
    db,beds,variety,_,_,client=prepare(setup)
    crop,_=other_crop(db)
    beds[0].last_crop_family=variety.crop.family
    beds[1].last_crop_family=crop.family
    shared_profiles(db,beds[:2],[variety.crop_id,crop.id])
    rows=request(client,[variety.crop_id,crop.id],max_beds=2).json()['proposals']
    assert [p['crop_id'] for p in rows]==[crop.id,variety.crop_id]


def test_shared_valve_missing_profile_fails_closed_without_blocking_independent_bed(setup):
    db,beds,variety,_,_,client=prepare(setup)
    shared_profiles(db,beds[:2],[])
    report=request(client,[variety.crop_id]).json()
    assert [p['bed_id'] for p in report['proposals']]==[beds[2].id]
    assert all('profile' in p['reason'] for p in report['skipped_beds'])


@pytest.mark.parametrize('field,value', [('kc_mid',1.5),('root_depth_m',.6)])
def test_shared_valve_checks_other_plans_and_later_growth_stages(setup,field,value):
    db,beds,variety,_,plan,client=prepare(setup)
    crop,_=other_crop(db)
    occupied=plan(bed=1);occupied.sowing_date=START;occupied.expected_harvest_date=END
    shared_profiles(db,beds[:2],[variety.crop_id,crop.id])
    profile=db.query(IrrigationCropProfile).filter_by(crop_id=variety.crop_id).one()
    values=json.loads(profile.parameters);values[field]=value;profile.parameters=json.dumps(values)
    db.commit()
    report=request(client,[crop.id]).json()
    assert beds[0].id not in {p['bed_id'] for p in report['proposals']}
    assert 'Skupni ventil' in next(p['reason'] for p in report['skipped_beds'] if p['bed_id']==beds[0].id)


def test_shared_valve_checks_new_proposals_against_each_other(setup):
    db,beds,variety,_,_,client=prepare(setup)
    crop,_=other_crop(db)
    beds[1].last_crop_family=variety.crop.family
    shared_profiles(db,beds[:2],[variety.crop_id,crop.id])
    profile=db.query(IrrigationCropProfile).filter_by(crop_id=crop.id).one()
    values=json.loads(profile.parameters);values['kc_late']=1.5;profile.parameters=json.dumps(values);db.commit()
    report=request(client,[variety.crop_id,crop.id]).json()
    assert beds[1].id not in {p['bed_id'] for p in report['proposals']}


def test_shared_valve_active_unknown_release_blocks_peer(setup):
    db,beds,variety,planting,_,client=prepare(setup)
    occupied=planting();occupied.sowing_date=START-timedelta(days=10)
    occupied.expected_harvest_date=START+timedelta(days=20)
    variety.harvest_methods='cut_and_regrow'
    crop,_=other_crop(db)
    shared_profiles(db,beds[:2],[variety.crop_id,crop.id])
    report=request(client,[crop.id]).json()
    assert beds[1].id not in {p['bed_id'] for p in report['proposals']}
    assert 'sprostitve' in next(p['reason'] for p in report['skipped_beds'] if p['bed_id']==beds[1].id)


def test_shared_valve_nonoverlapping_plan_needs_no_profile(setup):
    db,beds,variety,_,plan,client=prepare(setup)
    crop,_=other_crop(db)
    occupied=plan(bed=1);occupied.sowing_date=END+timedelta(days=1)
    occupied.expected_harvest_date=END+timedelta(days=30)
    shared_profiles(db,beds[:2],[crop.id])
    report=request(client,[crop.id]).json()
    assert beds[0].id in {p['bed_id'] for p in report['proposals']}


def test_foreign_shared_valve_does_not_constrain_current_farm(setup):
    db,beds,variety,_,_,client=prepare(setup)
    shared_profiles(db,beds[:2],[])
    db.query(IrrigationValveZone).update({'farm_id':2});db.commit()
    assert len(request(client,[variety.crop_id]).json()['proposals'])==3


@pytest.mark.parametrize('parameters', ['broken json', 'null', '{"kc_initial":NaN}'])
def test_shared_valve_invalid_profile_explains_instead_of_crashing(setup, parameters):
    db,beds,variety,_,_,client=prepare(setup)
    shared_profiles(db,beds[:2],[variety.crop_id])
    db.query(IrrigationCropProfile).update({'parameters':parameters});db.commit()
    response=request(client,[variety.crop_id])
    assert response.status_code==200
    assert [p['bed_id'] for p in response.json()['proposals']]==[beds[2].id]


def test_shared_valve_compares_flow_per_area_not_just_crop_kc(setup):
    db,beds,variety,_,_,client=prepare(setup)
    shared_profiles(db,beds[:2],[variety.crop_id])
    profile=db.query(IrrigationBedProfile).filter_by(bed_id=beds[1].id).one()
    values=json.loads(profile.parameters);values['flow_l_min']=15
    profile.parameters=json.dumps(values);db.commit()
    report=request(client,[variety.crop_id]).json()
    assert beds[1].id not in {p['bed_id'] for p in report['proposals']}


def test_shared_valve_ignores_cancelled_and_foreign_plans(setup):
    db,beds,variety,_,plan,client=prepare(setup)
    crop,_=other_crop(db)
    for foreign in [False,True]:
        occupied=plan(bed=1);occupied.sowing_date=START;occupied.expected_harvest_date=END
        if foreign:
            occupied.farm_id=2
        else:
            occupied.status='cancelled'
    shared_profiles(db,beds[:2],[crop.id])
    assert len(request(client,[crop.id]).json()['proposals'])==3

def prepare(setup):
    db,beds,variety,planting,plan,client=setup
    variety.planting_method='direct'
    db.commit()
    return db,beds,variety,planting,plan,client

def request(client,selected_ids,**kwargs):
    return client.post('/api/planning/production-proposals',json={'start':str(START),'end':str(END),'crop_ids':selected_ids,'max_beds':5,**kwargs})

def other_crop(db,name='Other crop',family='Otheraceae',method='direct'):
    crop=Crop(name=name,family=family,category='Domača');db.add(crop);db.flush()
    variety=Variety(crop_id=crop.id,name='Other cultivar',days_to_harvest=30,days_spring=30,
                    days_summer=30,days_autumn=30,days_winter=30,harvest_methods='full_size',planting_method=method)
    db.add(variety);db.flush();return crop,variety

def test_proposal_is_future_explained_and_never_writes_or_invents_yield(setup):
    db,beds,variety,_,_,client=prepare(setup)
    response=request(client,[variety.crop_id]);assert response.status_code==200
    report=response.json();assert len(report['proposals'])==3 and report['method']=='local_rules'
    for row in report['proposals']:
        assert row['sowing_date']==str(START) and row['expected_yield_kg'] is None
        assert row['predicted_harvest_start']<=row['expected_harvest_date']<=row['predicted_harvest_end']<=str(END)
        assert row['confidence']=='low' and row['reasons'] and row['warnings']
    assert not db.dirty and not db.new
    assert all(b.status=='empty' for b in beds)

def test_balances_selected_crops_and_honors_max_beds(setup):
    db,_,variety,_,_,client=prepare(setup)
    crop,_=other_crop(db);db.commit()
    report=request(client,[variety.crop_id,crop.id],max_beds=2).json()
    assert len(report['proposals'])==2
    assert {p['crop_id'] for p in report['proposals']}=={variety.crop_id,crop.id}
    assert not report['unassigned_crops']

def test_farm_status_and_active_plantings_are_excluded(setup):
    db,beds,variety,planting,_,client=prepare(setup)
    current=planting();beds[0].status='empty'
    beds[1].farm_id=2
    beds[2].status='resting';db.commit()
    report=request(client,[variety.crop_id]).json()
    assert not report['proposals']
    assert {r['bed_id'] for r in report['skipped_beds']}=={beds[0].id,beds[2].id}
    assert not db.dirty

def test_unknown_existing_release_does_not_allow_overlap(setup):
    db,beds,variety,_,plan,client=prepare(setup)
    crop,repeated=other_crop(db)
    repeated.harvest_methods='cut_and_regrow'
    occupied=plan();occupied.crop_id=crop.id;occupied.variety_id=repeated.id
    occupied.sowing_date=START-timedelta(days=10);occupied.expected_harvest_date=START+timedelta(days=10)
    db.commit();report=request(client,[variety.crop_id]).json()
    assert beds[0].id not in {p['bed_id'] for p in report['proposals']}

def test_shifts_after_confirmed_release_and_preserves_existing_plan(setup):
    db,beds,variety,_,plan,client=prepare(setup)
    crop,_=other_crop(db);occupied=plan()
    occupied.sowing_date=START;occupied.expected_harvest_date=START+timedelta(days=30)
    occupied.expected_bed_release_date=START+timedelta(days=35);db.commit()
    report=request(client,[crop.id]).json()
    row=next(p for p in report['proposals'] if p['bed_id']==beds[0].id)
    assert row['sowing_date']==str(START+timedelta(days=36))
    assert occupied.sowing_date==START and occupied.expected_bed_release_date==START+timedelta(days=35)

@pytest.mark.parametrize('days,proposed', [(80, True), (300, False)])  # Same season; next year.
def test_next_planned_family_is_not_invalidated_by_inserting_same_family(setup, days, proposed):
    db,beds,variety,_,plan,client=prepare(setup)
    upcoming=plan();upcoming.sowing_date=START+timedelta(days=days);upcoming.expected_harvest_date=START+timedelta(days=days+60)
    db.commit();report=request(client,[variety.crop_id]).json()
    assert (beds[0].id in {p['bed_id'] for p in report['proposals']}) is proposed

def test_completed_history_rotation_and_foreign_history_scoping(setup):
    db,beds,variety,planting,_,client=prepare(setup)
    previous=planting();previous.status='completed';beds[0].status='empty'
    foreign=planting();foreign.bed_id=beds[1].id;foreign.farm_id=2;foreign.status='completed'
    db.commit();report=request(client,[variety.crop_id]).json()
    ids={p['bed_id'] for p in report['proposals']}
    assert beds[0].id not in ids and beds[1].id in ids

def test_last_crop_family_is_used_without_history(setup):
    db,beds,variety,_,_,client=prepare(setup)
    beds[0].last_crop_family=variety.crop.family;db.commit()
    assert beds[0].id not in {p['bed_id'] for p in request(client,[variety.crop_id]).json()['proposals']}

def test_transplants_require_known_nursery_and_keep_reference_date(setup):
    db,_,variety,_,_,client=prepare(setup)
    variety.planting_method='transplant';variety.nursery_days=None;db.commit()
    assert not request(client,[variety.crop_id]).json()['proposals']
    variety.nursery_days=21;db.commit()
    row=request(client,[variety.crop_id]).json()['proposals'][0]
    assert row['sowing_date']==str(START) and row['transplant_date']==str(START+timedelta(days=21))
    assert row['expected_harvest_date']==str(START+timedelta(days=51))

@pytest.mark.parametrize('change',['repeated','missing_method','too_short','wrong_season'])
def test_unsupported_or_unfitting_candidates_are_explicitly_unassigned(setup,change):
    db,_,variety,_,_,client=prepare(setup)
    overrides={}
    if change=='repeated':variety.harvest_methods='full_size,cut_and_regrow'
    elif change=='missing_method':variety.planting_method=None
    elif change=='too_short':overrides['end']=str(START+timedelta(days=10))
    else:
        variety.crop.name='Paradižnik'
        overrides.update(start=str(date(START.year,11,1)),end=str(date(START.year+1,2,1)))
    db.commit();report=request(client,[variety.crop_id],**overrides).json()
    assert not report['proposals'] and report['unassigned_crops'] and report['skipped_beds']

@pytest.mark.parametrize('overrides',[{'crop_ids':[]},{'crop_ids':[999999]},{'crop_ids':[-1]},
    {'crop_ids':[1]*11},{'max_beds':0},{'max_beds':101},{'start':str(date.today())},
    {'end':str(START-timedelta(days=1))},{'end':str(START+timedelta(days=367))},{'unexpected':1}])
def test_invalid_inputs_are_rejected(setup,overrides):
    *_,variety,planting,plan,client=prepare(setup)
    assert request(client,[variety.crop_id],**overrides).status_code==422

def test_cancelled_plan_does_not_block_bed(setup):
    db,beds,variety,_,plan,client=prepare(setup)
    cancelled=plan();cancelled.status='cancelled';cancelled.sowing_date=START;cancelled.expected_harvest_date=END
    db.commit();report=request(client,[variety.crop_id]).json()
    assert beds[0].id in {p['bed_id'] for p in report['proposals']}

