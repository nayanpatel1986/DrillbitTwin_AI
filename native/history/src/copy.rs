//! PostgreSQL binary COPY: a header, then per row a column count and length-prefixed columns, then a -1 trailer.

use crate::Error;

const SIGNATURE: &[u8] = b"PGCOPY\n\xff\r\n\0";

#[derive(Default)]
pub struct Copy {
    /// Bytes of a row that is still arriving.
    pending: Vec<u8>,
    started: bool,
    ended: bool,
}

fn int<const N: usize>(b: &[u8], at: usize) -> Option<[u8; N]> {
    b.get(at..at + N)?.try_into().ok()
}

enum Step {
    More,
    End(usize),
    Row { next: usize, t: Option<i64>, document: Option<(usize, usize)> },
}

fn row(b: &[u8]) -> Result<Step, Error> {
    let Some(columns) = int(b, 0).map(i16::from_be_bytes) else { return Ok(Step::More) };
    if columns == -1 {
        return Ok(Step::End(2));
    }
    if columns != 2 {
        return Err(Error::Stream("expected two columns"));
    }
    let mut at = 2;
    let mut spans = [None; 2];
    for span in &mut spans {
        let Some(len) = int(b, at).map(i32::from_be_bytes) else { return Ok(Step::More) };
        at += 4;
        if len < 0 {
            continue;
        }
        let end = at + len as usize;
        if end > b.len() {
            return Ok(Step::More);
        }
        *span = Some((at, end));
        at = end;
    }
    let t = match spans[0] {
        Some((a, z)) if z - a == 8 => int(b, a).map(i64::from_be_bytes),
        None => None,
        _ => return Err(Error::Stream("time is not a timestamp")),
    };
    Ok(Step::Row { next: at, t, document: spans[1] })
}

impl Copy {
    pub fn feed(&mut self, chunk: &[u8], mut sample: impl FnMut(i64, &[u8]) -> Result<(), Error>) -> Result<(), Error> {
        // Whole rows are read straight from the chunk; only a row cut in two is copied.
        let joined: Vec<u8>;
        let data = if self.pending.is_empty() {
            chunk
        } else {
            let mut p = std::mem::take(&mut self.pending);
            p.extend_from_slice(chunk);
            joined = p;
            &joined[..]
        };
        let mut at = 0;
        if !self.started {
            let head = SIGNATURE.len() + 8;
            if data.len() < head {
                self.pending = data.to_vec();
                return Ok(());
            }
            if !data.starts_with(SIGNATURE) {
                return Err(Error::Stream("not a binary COPY stream"));
            }
            let extension = int(data, SIGNATURE.len() + 4).map(u32::from_be_bytes).unwrap_or(0);
            if extension != 0 {
                return Err(Error::Stream("unknown header extension"));
            }
            self.started = true;
            at = head;
        }
        while !self.ended {
            match row(&data[at..])? {
                Step::More => break,
                Step::End(n) => {
                    self.ended = true;
                    at += n;
                }
                Step::Row { next, t, document } => {
                    if let (Some(t), Some((a, z))) = (t, document) {
                        let body = &data[at + a..at + z];
                        // jsonb is sent as a version byte followed by its text
                        if body.first() != Some(&1) {
                            return Err(Error::Stream("unknown jsonb version"));
                        }
                        sample(t, &body[1..])?;
                    }
                    at += next;
                }
            }
        }
        if self.ended && at != data.len() {
            return Err(Error::Stream("data after the end marker"));
        }
        self.pending = data[at..].to_vec();
        Ok(())
    }

    pub fn finish(&self) -> Result<(), Error> {
        if self.ended { Ok(()) } else { Err(Error::Stream("the stream stopped early")) }
    }
}
