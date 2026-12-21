import sys, types, random, time, math
pkg = types.ModuleType("pkg"); pkg.__path__ = [sys.argv[1]]; sys.modules["pkg"] = pkg
from pkg import fsrs7, optimizer, history
W = fsrs7.DEFAULT_PARAMETERS
gold = [(3.9221,3.13768,3.5307243,4.7777247),(5.6951547,32.34878,3.4977171,10.082868),(10.208314,210.20624,3.46504,24.464338),(2.3713698,0.79271215,9.030353,0.022950714),(3.3618634,10.687579,8.942349,0.36722916),(5.230838,42.381992,9.283444,1.1506834),(9.743425,114.222206,8.902794,4.152711),(21.476088,237.6129,8.816067,13.2989)]
st=None
for (t,r),g in zip([(0,3),(0.007,3),(1.3,3),(4.2,1),(0.01,3),(2.5,2),(9,4),(40,3)],gold):
    st=fsrs7.step(W,st,t,r); got=(*st,fsrs7.interval(W,st,0.9))
    assert all(abs(a-b)/b<1e-4 for a,b in zip(got,g)),(got,g)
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

# gradient check
card=data[0]; wd=[fsrs7.Dual.var(x,i) for i,x in enumerate(W)]; g=optimizer._card_loss(wd,card).g
for i in [0,2,4,7,9,15,23,24,26,28,32]:
    e=1e-5; a=list(W); b=list(W); a[i]+=e; b[i]-=e
    fd=(optimizer._card_loss(a,card)-optimizer._card_loss(b,card))/(2*e)
    assert abs(fd-g[i])<1e-4+1e-3*abs(fd),(i,fd,g[i])
print("dual gradients match finite differences")

# fsrs-rs FSRS-7 training pieces
assert optimizer.recency_weight(0,100)==0.0667 and abs(optimizer.recency_weight(50,100)-(0.0667+0.9333*0.5**11.25))<1e-15
lr=optimizer._CosineLR(40,0.0118); rates=[lr.step() for _ in range(40)]
for t_,r_ in enumerate(rates):  # recursive form == closed form 0.5*lr0*(1+cos(pi t/T))
    assert abs(r_-0.0118*(1+math.cos(math.pi*t_/40))/2)<1e-12,(t_,r_)
bs=optimizer._batches(data)
assert sorted(i for b,_ in bs for i in b)==list(range(len(data)))
assert all(n<=512 or len(b)==1 for b,n in bs) and all(n==sum(len(data[i][0])-1 for i in b) for b,n in bs)
lens=[len(data[i][0]) for b,_ in bs for i in b]; assert lens==sorted(lens)
print("recency weights, cosine schedule, batches match fsrs-rs's FSRS-7 training")

t=time.time()
w,lb,la,used=optimizer.optimize(data)
assert used and la<lb,(lb,la)
print(f"optimize: {time.time()-t:.1f}s  logloss default={lb:.4f} fitted={la:.4f} true={optimizer.evaluate(true,data):.4f} used={used}")
print("w4 (true 7.0):",w[4]," w24 (true 0.15):",w[24], " w9 (true 1.7):", w[9])
