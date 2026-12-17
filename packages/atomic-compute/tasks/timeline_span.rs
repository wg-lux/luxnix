//! Span of monotonically increasing presentation ticks. No frame-rate interpolation.
use super::Outcome;

pub fn run(ticks: &[u64]) -> Outcome {
    match ticks {
        [first, .., last] if ticks.windows(2).all(|pair| pair[0] < pair[1]) => {
            Outcome::Done(last - first)
        }
        _ => Outcome::Unresolvable,
    }
}

#[test]
fn irregular_timeline() {
    assert_eq!(run(&[100, 120, 171]), Outcome::Done(71));
    for invalid in [&[][..], &[1], &[1, 1], &[2, 1]] {
        assert_eq!(run(invalid), Outcome::Unresolvable);
    }
}
