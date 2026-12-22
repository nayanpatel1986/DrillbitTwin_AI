//! Reads one flat JSON object as PostgreSQL prints it, handing over each field with its number, if it is one.

use crate::Error;

struct Reader<'a> {
    b: &'a [u8],
    at: usize,
}

impl<'a> Reader<'a> {
    fn space(&mut self) {
        while matches!(self.b.get(self.at), Some(b' ' | b'\t' | b'\r' | b'\n')) {
            self.at += 1;
        }
    }

    fn next(&mut self) -> Result<u8, Error> {
        self.space();
        let c = *self.b.get(self.at).ok_or(Error::Json("ends early"))?;
        self.at += 1;
        Ok(c)
    }

    /// The text between the quotes (the opening one is already read) and whether it contains an escape.
    fn string(&mut self) -> Result<(&'a [u8], bool), Error> {
        let start = self.at;
        let mut escaped = false;
        loop {
            match self.b.get(self.at) {
                None => return Err(Error::Json("string not closed")),
                Some(b'"') => {
                    self.at += 1;
                    return Ok((&self.b[start..self.at - 1], escaped));
                }
                Some(b'\\') => {
                    escaped = true;
                    self.at += 2;
                }
                Some(_) => self.at += 1,
            }
        }
    }

    /// Steps over a nested list or object (opening bracket already read). It has no single number, so it has no value.
    fn nested(&mut self) -> Result<(), Error> {
        let mut depth = 1;
        while depth > 0 {
            match self.next()? {
                b'"' => {
                    self.string()?;
                }
                b'{' | b'[' => depth += 1,
                b'}' | b']' => depth -= 1,
                _ => {}
            }
        }
        Ok(())
    }
}

/// `-?[0-9]+(.[0-9]+)?([eE][+-]?[0-9]+)?` - the pattern the SQL uses to decide that a value is a number.
fn is_number(s: &[u8]) -> bool {
    fn digits(s: &[u8]) -> Option<&[u8]> {
        let n = s.iter().take_while(|c| c.is_ascii_digit()).count();
        (n > 0).then(|| &s[n..])
    }
    let s = s.strip_prefix(b"-").unwrap_or(s);
    let Some(mut s) = digits(s) else { return false };
    if let Some(rest) = s.strip_prefix(b".") {
        let Some(rest) = digits(rest) else { return false };
        s = rest;
    }
    if let [b'e' | b'E', rest @ ..] = s {
        let rest = rest.strip_prefix(b"+").or_else(|| rest.strip_prefix(b"-")).unwrap_or(rest);
        let Some(rest) = digits(rest) else { return false };
        s = rest;
    }
    s.is_empty()
}

fn number(s: &[u8]) -> Result<Option<f64>, Error> {
    if !is_number(s) {
        return Ok(None);
    }
    let v: f64 = std::str::from_utf8(s).ok().and_then(|s| s.parse().ok()).ok_or(Error::Json("unreadable number"))?;
    if v.is_finite() { Ok(Some(v)) } else { Err(Error::Range) }
}

fn unescape(raw: &[u8]) -> Result<Vec<u8>, Error> {
    let hex = |at: usize| -> Result<u32, Error> {
        raw.get(at..at + 4).and_then(|h| std::str::from_utf8(h).ok()).and_then(|h| u32::from_str_radix(h, 16).ok()).ok_or(Error::Json("bad \\u escape"))
    };
    let mut out = Vec::with_capacity(raw.len());
    let mut i = 0;
    while i < raw.len() {
        if raw[i] != b'\\' {
            out.push(raw[i]);
            i += 1;
            continue;
        }
        let c = *raw.get(i + 1).ok_or(Error::Json("bad escape"))?;
        i += 2;
        out.push(match c {
            b'"' | b'\\' | b'/' => c,
            b'b' => 8,
            b'f' => 12,
            b'n' => b'\n',
            b'r' => b'\r',
            b't' => b'\t',
            b'u' => {
                let mut u = hex(i)?;
                i += 4;
                if (0xD800..0xDC00).contains(&u) && raw.get(i..i + 2) == Some(b"\\u") {
                    u = 0x10000 + ((u - 0xD800) << 10) + (hex(i + 2)?.wrapping_sub(0xDC00) & 0x3FF);
                    i += 6;
                }
                let ch = char::from_u32(u).ok_or(Error::Json("bad \\u escape"))?;
                out.extend_from_slice(ch.encode_utf8(&mut [0; 4]).as_bytes());
                continue;
            }
            _ => return Err(Error::Json("bad escape")),
        });
    }
    Ok(out)
}

pub fn quote(name: &[u8]) -> Result<String, Error> {
    let text = std::str::from_utf8(name).map_err(|_| Error::Json("field name is not UTF-8"))?;
    let mut out = String::with_capacity(text.len() + 2);
    out.push('"');
    for c in text.chars() {
        match c {
            '"' | '\\' => {
                out.push('\\');
                out.push(c);
            }
            c if (c as u32) < 0x20 => out.push_str(&format!("\\u{:04x}", c as u32)),
            c => out.push(c),
        }
    }
    out.push('"');
    Ok(out)
}

/// Calls `found(position, name, number)` for every field.
pub fn each(document: &[u8], mut found: impl FnMut(usize, &[u8], Option<f64>)) -> Result<(), Error> {
    let mut r = Reader { b: document, at: 0 };
    if r.next()? != b'{' {
        return Err(Error::Json("not an object"));
    }
    let mut position = 0;
    let mut c = r.next()?;
    while c != b'}' {
        if c != b'"' {
            return Err(Error::Json("expected a field name"));
        }
        let (name, escaped) = r.string()?;
        if r.next()? != b':' {
            return Err(Error::Json("expected a colon"));
        }
        let value = match r.next()? {
            b'"' => {
                let (text, _) = r.string()?;
                number(text)?
            }
            b'{' | b'[' => {
                r.nested()?;
                None
            }
            _ => {
                let start = r.at - 1;
                while !matches!(r.b.get(r.at), None | Some(b',' | b'}' | b' ' | b'\n' | b'\r' | b'\t')) {
                    r.at += 1;
                }
                number(&r.b[start..r.at])?
            }
        };
        if escaped {
            found(position, &unescape(name)?, value);
        } else {
            found(position, name, value);
        }
        position += 1;
        c = match r.next()? {
            b',' => r.next()?,
            b'}' => b'}',
            _ => return Err(Error::Json("expected a comma")),
        };
    }
    r.space();
    if r.at == document.len() { Ok(()) } else { Err(Error::Json("text after the object")) }
}
