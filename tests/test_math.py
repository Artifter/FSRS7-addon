import sys, types, random, time, math, json, os, struct
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
import dual
pkg = types.ModuleType("pkg"); pkg.__path__ = [sys.argv[1]]; sys.modules["pkg"] = pkg
from pkg import fsrs7, optimizer, history
W = fsrs7.DEFAULT_PARAMETERS
gold = [(3.9221,3.13768,3.5307243,4.7777247),(5.6951547,32.34878,3.4977171,10.082868),(10.208314,210.20624,3.46504,24.464338),(2.3713698,0.79271215,9.030353,0.022950714),(3.3618634,10.687579,8.942349,0.36722916),(5.230838,42.381992,9.283444,1.1506834),(9.743425,114.222206,8.902794,4.152711),(21.476088,237.6129,8.816067,13.2989)]
st=None
for (t,r),g in zip([(0,3),(0.007,3),(1.3,3),(4.2,1),(0.01,3),(2.5,2),(9,4),(40,3)],gold):
    st=fsrs7.step(W,st,t,r); got=(*st,fsrs7.interval(W,st,0.9))
    assert all(abs(a-b)/b<1e-4 for a,b in zip(got,g)),(got,g)
alone=0
for c in json.load(open(os.path.join(HERE,"fsrs_rs_values.json")))["cases"]:  # default, trained and extreme parameters
    st=None
    for i,(t,r) in enumerate(c["answers"]):
        st=fsrs7.step(c["params"],st,t,r); got=(*st,fsrs7.interval(c["params"],st,c["retention"]))
        assert all(abs(a-b)<=0.004*abs(b)+1e-5 for a,b in zip(got,c["expected"][4*i:])),(got,c,i)  # Rust counts with 32 bits
        # the two memories alone: what a model with only that one has as its 90% interval
        for got,off in zip(fsrs7.apart(c["params"],st),(27,28)):
            if 1e-9<got<36000 and c["params"][55-off]>0:
                only=[0 if j==off else x for j,x in enumerate(c["params"])]
                want=fsrs7.interval(only,st,0.9*(1-2e-5)+1e-5); assert abs(got-want)<=1e-6*want,(got,want,c,i); alone+=1
assert alone>100,alone
print("float path matches fsrs-rs")

# synthetic users drawn from perturbed "true" params
rng=random.Random(1); true=list(W); true[7]+=0.4; true[24]=0.15; true[4]=7.0; true[9]=1.7; true=optimizer.clip(true)
rows=[]; base=1_700_000_000_000
for cid in range(1500):
    t0=base+rng.randint(0,200)*86400000; st=None; now=t0
    r=rng.choice([1,3,3,3,4]); rows.append((cid,now,r,0,0,0,0)); st=fsrs7.init_state(true,r)
    for k in range(rng.randint(3,12)):
        ivl=max(fsrs7.interval(true,st,0.9)*rng.uniform(0.6,1.6),0.003)
        now+=int(ivl*86400000); p=fsrs7.retrievability(true,ivl,st)
        rr=1 if rng.random()>p else rng.choice([2,3,3,3,4])
        rows.append((cid,now,rr,1,0,0,2500)); st=fsrs7.step(true,st,ivl,rr)
hist=history.card_histories(rows); data=optimizer.build_dataset(hist)
n=sum(len(c[0])-1 for c in data); print("items",n)

# the optimizer's hand-written gradient vs derivatives of fsrs7.py (tests/dual.py), over random
# parameters, parameters at their bounds, minute-long and years-long gaps, and Again streaks
def odd_card():
    k=rng.randint(2,15); streak=rng.random()<0.3
    return ([1 if streak and rng.random()<0.8 else rng.choice([1,2,3,3,4]) for _ in range(k)],
            [0.0]+[rng.choice([1e-8,0.0007,0.007,0.4,1,9,300,9000])*rng.uniform(1,2) for _ in range(k-1)],
            [0.0]+[rng.uniform(0.07,1) for _ in range(k-1)])
worst=0
for trial in range(60):
    p=list(W) if trial==0 else optimizer.clip([x*rng.uniform(0.3,2.5)+rng.uniform(-0.3,0.3) for x in W])
    cards=rng.sample(data,3)+[odd_card() for _ in range(5)]
    loss,g=optimizer.batch_loss_grad(p,cards)
    refs=[dual.loss_and_grad(fsrs7,p,c) for c in cards]
    assert abs(loss-sum(r[0] for r in refs))<1e-9*max(1,abs(loss))
    for i in range(34):
        ref=sum(r[1][i] for r in refs); err=abs(ref-g[i])/max(1e-3,abs(ref)); worst=max(worst,err)
        assert err<1e-7,(trial,i,ref,g[i])
print(f"optimizer gradient matches forward-mode derivatives (worst relative error {worst:.0e})")

# schedule penalties: the reference values fsrs-rs tests against, from srs-benchmark's own code
W32=[struct.unpack("f",struct.pack("f",x))[0] for x in W]; pv,pg=optimizer.schedule_penalty(W32)
for got,ref in [(pv,14.998915973553904),(pg[8],-32.576350763017714),(pg[24],-81.17372421461559),(pg[27],178.33031086562158),
                (pg[28],-35.76589590996643),(pg[29],31.49547758315932),(pg[31],37.04863830593838)]:
    assert abs(got/ref-1)<1e-9,(got,ref)
q=list(W); q[0]=q[1]=q[2]=0.02; pv,pg=optimizer.schedule_penalty(q)  # sub-10-minute intervals: second penalty
assert min(l[0] for l in optimizer._good_intervals(q,0.99))<optimizer.TEN_MINUTES
for i in range(34):
    e=1e-6*max(abs(q[i]),0.01); a=list(q); b=list(q); a[i]+=e; b[i]-=e
    fd=(optimizer.schedule_penalty(a)[0]-optimizer.schedule_penalty(b)[0])/(2*e)
    assert abs(fd-pg[i])<1e-3*max(map(abs,pg)),(i,fd,pg[i])
print("schedule penalties match srs-benchmark's reference values")

# whole training runs against the real fsrs-rs, digit by digit (one batch each, so its random
# batch order can't matter)
for ds in json.load(open(os.path.join(HERE,"fsrs_rs_golden.json")))["datasets"]:
    gd=optimizer.build_dataset({i:{"revs":[tuple(x) for x in revs],"complete":True} for i,revs in enumerate(ds["cards"])})
    assert len(optimizer._batches(gd))==1
    gw=optimizer.optimize(gd,penalties=ds["penalties"])[0]
    off,i=max((abs(a-b),i) for i,(a,b) in enumerate(zip(gw,ds["params"])))
    assert off<1e-4,(i,gw[i],ds["params"][i])
    print(f"training matches fsrs-rs (penalties {'on' if ds['penalties'] else 'off'}): all 34 parameters within {off:.0e}, "
          f"training moved them by up to {max(abs(a-b) for a,b in zip(gw,W)):.2f}")

# fsrs-rs FSRS-7 training pieces
assert optimizer.recency_weight(0,100)==0.0667 and abs(optimizer.recency_weight(50,100)-(0.0667+0.9333*0.5**11.25))<1e-15
lr=optimizer._CosineLR(40,0.0118); rates=[lr.step() for _ in range(40)]
for t_,r_ in enumerate(rates):  # recursive form == closed form 0.5*lr0*(1+cos(pi t/T))
    assert abs(r_-0.0118*(1+math.cos(math.pi*t_/40))/2)<1e-12,(t_,r_)
bs=optimizer._batches(data)
assert sorted(i for b,_ in bs for i in b)==list(range(len(data)))
assert all(n<=192 or len(b)==1 for b,n in bs) and all(n==sum(len(data[i][0])-1 for i in b) for b,n in bs)
lens=[len(data[i][0]) for b,_ in bs for i in b]; assert lens==sorted(lens)
print("recency weights, cosine schedule, batches match fsrs-rs's FSRS-7 training")

t=time.time()
seen=[]; w,lb,la,used=optimizer.optimize(data,progress=lambda k,total: seen.append((k,total)))
assert len(bs)*9>400 and seen[-1]==(400,400),seen[-1]  # stops after 400 steps
assert used and la<lb,(lb,la)
dt=time.time()-t; print(f"optimize: {dt:.1f}s  logloss default={lb:.4f} fitted={la:.4f} true={optimizer.evaluate(true,data):.4f} used={used}")

# very long histories: items beyond 1024 reviews are left out, as in fsrs-rs
long={1:{"complete":True,"revs":[(base+i*86400000,3) for i in range(1500)]}}
ld=optimizer.build_dataset(long); assert len(ld[0][0])==1024 and optimizer.batch_loss_grad(W,ld)[0]>0
assert abs(ld[0][2][-1]-optimizer.recency_weight(1022,1499))<1e-12  # weights count every item
