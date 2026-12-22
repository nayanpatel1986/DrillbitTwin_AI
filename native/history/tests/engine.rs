use drillbit_history::{Aggregator, Error, Mode};

const PG_EPOCH_S: f64 = 946_684_800.0;
const T0: f64 = 1_700_000_000.0; // 20 s into a 120 s bucket that starts at 1_699_999_920

fn stream(rows: &[(f64, &str)]) -> Vec<u8> {
    let mut b = b"PGCOPY\n\xff\r\n\0\0\0\0\0\0\0\0\0".to_vec();
    for (t, doc) in rows {
        b.extend(2i16.to_be_bytes());
        b.extend(8i32.to_be_bytes());
        b.extend((((t - PG_EPOCH_S) * 1e6).round() as i64).to_be_bytes());
        b.extend((doc.len() as i32 + 1).to_be_bytes());
        b.push(1);
        b.extend(doc.as_bytes());
    }
    b.extend((-1i16).to_be_bytes());
    b
}

fn run(mode: Mode, only: Option<&[&str]>, rows: &[(f64, &str)]) -> Result<String, Error> {
    let only = only.map(|l| l.iter().map(|s| s.as_bytes().to_vec()).collect());
    let mut a = Aggregator::new(mode, 120, only, vec![b"SLIPS".to_vec()]);
    a.feed(&stream(rows))?;
    a.finish()
}

fn avg(rows: &[(f64, &str)]) -> String {
    run(Mode::Average, None, rows).unwrap()
}

#[test]
fn averages_per_bucket_and_never_fills_a_gap() {
    let out = avg(&[(T0, r#"{"WOB": 10}"#), (T0 + 1.0, r#"{"WOB": 20.5}"#), (T0 + 500.0, r#"{"WOB": 1}"#)]);
    assert_eq!(out, "1699999920\t\"WOB\"\t15.25\n1700000400\t\"WOB\"\t1.0\n");
}

#[test]
fn missing_and_non_numeric_values_are_absent_not_zero() {
    let out = avg(&[(T0, r#"{"A": null, "B": "bad", "C": true, "D": {"x": [1, "}"]}, "E": "12.5", "F": 0, "G": "1.", "H": ".5", "I": "+1", "J": "NaN"}"#)]);
    assert_eq!(out, "1699999920\t\"E\"\t12.5\n1699999920\t\"F\"\t0.0\n");
}

#[test]
fn a_code_field_keeps_its_newest_value_and_is_never_averaged() {
    assert!(avg(&[(T0 + 2.0, r#"{"SLIPS": 1}"#), (T0, r#"{"SLIPS": 0}"#)]).ends_with("\t1.0\n"));
    assert_eq!(avg(&[(T0, r#"{"SLIPS": 1}"#), (T0 + 1.0, r#"{"SLIPS": null}"#)]), "");
}

#[test]
fn the_envelope_keeps_a_one_sample_spike_with_its_time() {
    let out = run(Mode::Envelope, None, &[(T0, r#"{"SPP": 100}"#), (T0 + 0.5, r#"{"SPP": 4000}"#), (T0 + 1.0, r#"{"SPP": 90}"#), (T0 + 1.5, r#"{"SPP": null}"#)]).unwrap();
    assert_eq!(out, "1699999920\t\"SPP\"\t90.0\t1700000001.0\t4000.0\t1700000000.5\t90.0\t3\n");
}

#[test]
fn only_requested_fields_are_returned() {
    assert_eq!(run(Mode::Average, Some(&["B"]), &[(T0, r#"{"A": 1, "B": 2}"#)]).unwrap(), "1699999920\t\"B\"\t2.0\n");
    assert_eq!(run(Mode::Average, Some(&[]), &[(T0, r#"{"A": 1}"#)]).unwrap(), "");
}

#[test]
fn field_names_with_escapes_survive() {
    let out = avg(&[(T0, r#"{" AIR \"P\"": 1, "caf\u00e9": 2, "\ud83d\ude00": 3, "m³": 4}"#)]);
    assert!(out.contains("\" AIR \\\"P\\\"\"\t1.0") && out.contains("\"café\"\t2.0") && out.contains("\"😀\"\t3.0") && out.contains("\"m³\"\t4.0"));
}

#[test]
fn devices_reporting_different_fields_in_turn_do_not_mix() {
    let out = avg(&[(T0, r#"{"A": 1, "B": 2}"#), (T0, r#"{"B": 4, "C": 6}"#), (T0 + 1.0, r#"{"A": 3, "B": 6}"#)]);
    assert_eq!(out, "1699999920\t\"A\"\t2.0\n1699999920\t\"B\"\t4.0\n1699999920\t\"C\"\t6.0\n");
}

#[test]
fn the_result_does_not_depend_on_how_the_stream_is_cut() {
    let rows = [(T0, r#"{"A": 1.25, "B": "7"}"#), (T0 + 1.0, r#"{"A": -3e2}"#), (T0 + 130.0, r#"{}"#)];
    let whole = stream(&rows);
    let expected = avg(&rows);
    for size in 1..whole.len() {
        let mut a = Aggregator::new(Mode::Average, 120, None, vec![b"SLIPS".to_vec()]);
        for part in whole.chunks(size) {
            a.feed(part).unwrap();
        }
        assert_eq!(a.finish().unwrap(), expected, "cut every {size} bytes");
    }
}

#[test]
fn anything_not_understood_is_an_error_never_a_guess() {
    for doc in ["", "[1]", "{", r#"{"A" 1}"#, r#"{"A": 1"#, r#"{"A": 1} x"#, r#"{"A": "x}"#, r#"{"A": 1 "B": 2}"#, r#"{A: 1}"#] {
        assert!(matches!(run(Mode::Average, None, &[(T0, doc)]), Err(Error::Json(_))), "{doc}");
    }
    assert_eq!(run(Mode::Average, None, &[(T0, r#"{"A": "1e999"}"#)]), Err(Error::Range));

    let good = stream(&[(T0, r#"{"A": 1}"#)]);
    let mut cut = Aggregator::new(Mode::Average, 120, None, vec![]);
    cut.feed(&good[..good.len() - 2]).unwrap();
    assert_eq!(cut.finish(), Err(Error::Stream("the stream stopped early")));
    let mut text = Aggregator::new(Mode::Average, 120, None, vec![]);
    assert!(text.feed(b"2026-12-22\t{\"A\": 1}\n and more").is_err());
}

#[test]
fn damaged_streams_never_panic() {
    let good = stream(&[(T0, r#"{"A": 1, "B": "x\"", "C": [1]}"#), (T0 + 1.0, r#"{"A": 2}"#)]);
    for i in 0..good.len() {
        for flip in [0x01, 0x80, 0xff] {
            let mut bad = good.clone();
            bad[i] ^= flip;
            let mut a = Aggregator::new(Mode::Envelope, 10, None, vec![]);
            if a.feed(&bad).is_ok() {
                let _ = a.finish();
            }
        }
    }
}
