import test from "node:test";
import assert from "node:assert/strict";
import {applyToAllBeds,duration,emptyPipe,newPipeId,settingsPayload} from "./waterCapacity.js";

test("empty optional fields become null and beds without a pipe are left out",()=>{
  const result=settingsPayload({pump_flow_m3_h:"4.5",pressure_bar:"2",reserve_pct:"0",max_open_valves:"4",daily_test:false,
    pipes:[{...emptyPipe,id:"cev-1",name:"Trak",emitter_spacing_cm:"20",emitter_flow_l_h:"1",rated_pressure_bar:"1"}],
    beds:{1:{pipe_id:"cev-1",lines:"4",length_m:"30"},2:{pipe_id:"",lines:"",length_m:""}}});
  assert.equal(result.pump_flow_m3_h,4.5);assert.equal(result.reserve_pct,0);
  assert.equal(result.pipes[0].max_pressure_bar,null);
  assert.deepEqual(result.beds,{1:{pipe_id:"cev-1",lines:4,length_m:30}});
});
test("copying to all beds keeps each bed's own length",()=>{
  const form=applyToAllBeds({beds:{}},[{bed_id:1,length_m:30},{bed_id:2,length_m:12}],{pipe_id:"cev-1",lines:"4",length_m:"30"});
  assert.equal(form.beds[2].length_m,"12");assert.equal(form.beds[2].lines,"4");
});
test("pipe ids stay unique and durations are readable",()=>{
  assert.equal(newPipeId([{id:"cev-2"}]),"cev-3");
  assert.equal(duration(90),"1 min 30 s");assert.equal(duration(600),"10 min");assert.equal(duration(3900),"1 h 5 min");
});
