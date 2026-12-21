// stdin: {states, customData, ctx, script} -> stdout: {states, customData}
let buf='';process.stdin.on('data',d=>buf+=d).on('end',()=>{
  const x=JSON.parse(buf);
  // like Anki's reviewer: ctx is a protobuf-es message, uint64 seed is a BigInt
  if (x.ctx && x.ctx.seed !== undefined) x.ctx.seed = BigInt(x.ctx.seed);
  new Function('states','customData','ctx',x.script)(x.states,x.customData,x.ctx);
  process.stdout.write(JSON.stringify({states:x.states,customData:x.customData}));});
