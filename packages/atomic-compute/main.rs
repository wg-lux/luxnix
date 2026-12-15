//! One invocation, one bounded numeric request, one terminal or retry decision.
#![forbid(unsafe_code)]
use std::io::{self, Read};

mod task;

#[derive(Debug, PartialEq)]
pub enum Outcome {
    Done(u64),
    Retry,
    Unresolvable,
}

fn execute(input: impl Read) -> Outcome {
    let mut bytes = Vec::new();
    if input.take(65537).read_to_end(&mut bytes).is_err() {
        return Outcome::Retry;
    }
    if bytes.len() > 65536 || !bytes.is_ascii() {
        return Outcome::Unresolvable;
    }
    let Ok(values) = std::str::from_utf8(&bytes)
        .unwrap()
        .split_ascii_whitespace()
        .take(4097)
        .map(str::parse::<u64>)
        .collect::<Result<Vec<_>, _>>()
    else {
        return Outcome::Unresolvable;
    };
    if values.len() > 4096 {
        return Outcome::Unresolvable;
    }
    task::run(&values)
}

fn main() {
    match execute(io::stdin().lock()) {
        Outcome::Done(result) => println!(r#"{{"status":"done","result":{result}}}"#),
        Outcome::Retry => println!(r#"{{"status":"retry"}}"#),
        Outcome::Unresolvable => println!(r#"{{"status":"unresolvable"}}"#),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn rejects_invalid_and_oversized_input() {
        for data in [
            "-1",
            "18446744073709551616",
            "abc",
            &"1 ".repeat(4097),
            &" ".repeat(65537),
        ] {
            assert_eq!(execute(data.as_bytes()), Outcome::Unresolvable);
        }
    }

    #[test]
    fn failed_read_needs_retry() {
        struct Broken;
        impl Read for Broken {
            fn read(&mut self, _: &mut [u8]) -> io::Result<usize> {
                Err(io::Error::other("read failed"))
            }
        }
        assert_eq!(execute(Broken), Outcome::Retry);
    }
}
