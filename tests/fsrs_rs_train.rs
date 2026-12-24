// Made tests/fsrs_rs_golden.json: put this in fsrs-rs's examples/ (rev e289a7a) and run
//   cargo run --release --example train_csv FILE.csv [penalties]
// with lines "card_id,review_ms,days_since_previous,rating", each card's reviews in order.
//
// fsrs-rs normally trains with a 32-bit SIMD kernel, whose rounding can shift single parameters
// noticeably on small datasets. The fixture uses its own 64-bit reference gradient instead, so the
// add-on's training can be compared digit by digit: in src/training.rs, skip the
// `train_fsrs7_windowed` shortcut in `train` and make `WindowedFSRSBatch::grad` return
// `crate::analytic_v7::windowed_loss_and_grad(w, &self.t_historys, &self.r_historys, &self.labels,
// &weights, self.seq_len, self.batch_size).1`.
//
// tests/fsrs_rs_trained.json (many batches) comes from the same build, which also printed each
// `order` after `order.shuffle(&mut rng)` in `run_epochs`. The reviews are those of `user(...)` in
// tests/test_optimizer.py.
use fsrs::{ComputeParametersInput, ComputeParametersVersion, FSRSItem, FSRSReview, compute_parameters};
fn main() {
    let path = std::env::args().nth(1).unwrap();
    let mut items: Vec<(i64, i64, FSRSItem)> = vec![];
    let mut cur: (i64, Vec<FSRSReview>) = (i64::MIN, vec![]);
    for line in std::fs::read_to_string(path).unwrap().lines() {
        let f: Vec<&str> = line.split(',').collect();
        let (cid, ms, dt, r): (i64, i64, f32, u32) =
            (f[0].parse().unwrap(), f[1].parse().unwrap(), f[2].parse().unwrap(), f[3].parse().unwrap());
        if cid != cur.0 { cur = (cid, vec![]); }
        cur.1.push(FSRSReview { rating: r, delta_t: dt });
        if cur.1.len() > 1 { items.push((ms, cid, FSRSItem { reviews: cur.1.clone() })); }
    }
    items.sort_by_key(|x| x.0);
    let card_ids = items.iter().map(|x| x.1).collect();
    let train_set: Vec<_> = items.into_iter().map(|x| x.2).collect();
    let n = train_set.len();
    let t = std::time::Instant::now();
    let w = compute_parameters(ComputeParametersInput {
        train_set, card_ids: Some(card_ids), model_version: ComputeParametersVersion::Fsrs7,
        enable_sched_penalties: std::env::args().nth(2).is_some(), ..Default::default()
    }).unwrap();
    eprintln!("{} items, {:.2}s", n, t.elapsed().as_secs_f64());
    println!("{}", w.iter().map(|x| format!("{x}")).collect::<Vec<_>>().join(","));
}
