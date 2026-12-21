// stdin: {states, customData, ctx, script} -> stdout: {states, customData}
let buf='';process.stdin.on('data',d=>buf+=d).on('end',()=>{
  const x=JSON.parse(buf);
  new Function('states','customData','ctx',x.script)(x.states,x.customData,x.ctx);
  process.stdout.write(JSON.stringify({states:x.states,customData:x.customData}));});
