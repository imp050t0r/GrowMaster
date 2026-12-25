export const emptyPipe = {id:"",name:"",emitter_spacing_cm:"",emitter_flow_l_h:"",rated_pressure_bar:"",max_pressure_bar:"",pressure_compensating:false,regulator_bar:""};
const number = value => value === "" || value == null ? null : Number(value);

export function newPipeId(pipes) {
  let index = pipes.length + 1;
  while (pipes.some(pipe => pipe.id === `cev-${index}`)) index++;
  return `cev-${index}`;
}

export function settingsPayload(form) {
  return {
    pump_flow_m3_h:number(form.pump_flow_m3_h), pressure_bar:number(form.pressure_bar),
    reserve_pct:number(form.reserve_pct) ?? 10, max_open_valves:number(form.max_open_valves) ?? 4,
    daily_test:Boolean(form.daily_test),
    pipes:form.pipes.map(pipe => ({...pipe,
      ...Object.fromEntries(["emitter_spacing_cm","emitter_flow_l_h","rated_pressure_bar","max_pressure_bar","regulator_bar"].map(key => [key,number(pipe[key])]))})),
    beds:Object.fromEntries(Object.entries(form.beds).filter(([,bed]) => bed.pipe_id)
      .map(([id,bed]) => [id,{pipe_id:bed.pipe_id,lines:number(bed.lines),length_m:number(bed.length_m)}])),
  };
}

export function applyToAllBeds(form, beds, source) {
  return {...form,beds:Object.fromEntries(beds.map(bed => [bed.bed_id,{pipe_id:source.pipe_id,lines:source.lines,length_m:String(bed.length_m)}]))};
}

export function duration(seconds) {
  const minutes = Math.floor(seconds / 60), rest = Math.round(seconds % 60);
  if (minutes >= 60) return `${Math.floor(minutes / 60)} h ${minutes % 60} min`;
  return rest ? `${minutes} min ${rest} s` : `${minutes} min`;
}
