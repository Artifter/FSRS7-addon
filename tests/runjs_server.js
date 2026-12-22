// Persistent runner for the scheduling script: one JSON request per line on
// stdin ({states, customData, ctx, script}), one JSON reply per line on stdout
// ({states, customData, logged} or {error}). Scripts are compiled once and cached.
// "logged" is what the script wrote with console.error.
// An optional "now" (ms) fixes Date.now() for that run.
const readline = require("readline");
const compiled = new Map();
let logged = [];
console.error = (...args) => logged.push(args.map(String).join(" "));
const rl = readline.createInterface({ input: process.stdin });
rl.on("line", (line) => {
  let reply;
  logged = [];
  try {
    const x = JSON.parse(line);
    // like Anki's reviewer: ctx is a protobuf-es message, uint64 seed is a BigInt
    if (x.ctx && x.ctx.seed !== undefined) x.ctx.seed = BigInt(x.ctx.seed);
    let fn = compiled.get(x.script);
    if (!fn) {
      fn = new Function("states", "customData", "ctx", x.script);
      compiled.set(x.script, fn);
    }
    const realNow = Date.now;
    if (x.now) Date.now = () => x.now; // virtual clock for replays
    try {
      fn(x.states, x.customData, x.ctx);
    } finally {
      Date.now = realNow;
    }
    reply = { states: x.states, customData: x.customData, logged };
  } catch (e) {
    reply = { error: String(e && e.stack || e) };
  }
  process.stdout.write(JSON.stringify(reply) + "\n");
});
