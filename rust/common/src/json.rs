//! Kleiner JSON-Leser/-Schreiber für die Rückblick-Datei (~/.local/share/frametide/recap/<Jahr>.json).
//! Schreibt genau wie Pythons `json.dump(data, f, separators=(",", ":"))`: kompakt, Nicht-ASCII
//! als \uXXXX, Schlüssel in der vorgefundenen Reihenfolge – unbekannte Felder bleiben erhalten.

#[derive(Debug, Clone, PartialEq)]
pub enum Value {
    Null,
    Bool(bool),
    /// Zahl im Originaltext – rechnen nur mit ganzen Zahlen (as_i64)
    Number(String),
    String(String),
    Array(Vec<Value>),
    Object(Vec<(String, Value)>),
}

impl Value {
    pub fn int(n: i64) -> Value {
        Value::Number(n.to_string())
    }

    pub fn as_i64(&self) -> Option<i64> {
        match self {
            Value::Number(text) => text.parse().ok(),
            _ => None,
        }
    }

    pub fn as_str(&self) -> Option<&str> {
        match self {
            Value::String(s) => Some(s),
            _ => None,
        }
    }

    pub fn as_array(&self) -> &[Value] {
        match self {
            Value::Array(items) => items,
            _ => &[],
        }
    }

    pub fn get(&self, key: &str) -> Option<&Value> {
        match self {
            Value::Object(items) => items.iter().find(|(k, _)| k == key).map(|(_, v)| v),
            _ => None,
        }
    }

    /// Wie Pythons dict.setdefault: vorhandenen Eintrag liefern oder `default` anhängen.
    pub fn entry(&mut self, key: &str, default: impl FnOnce() -> Value) -> &mut Value {
        let Value::Object(items) = self else { panic!("entry() auf Nicht-Objekt") };
        match items.iter().position(|(k, _)| k == key) {
            Some(i) => &mut items[i].1,
            None => {
                items.push((key.to_string(), default()));
                &mut items.last_mut().unwrap().1
            }
        }
    }

    pub fn set(&mut self, key: &str, value: Value) {
        *self.entry(key, || Value::Null) = value;
    }

    pub fn is_object(&self) -> bool {
        matches!(self, Value::Object(_))
    }
}

// ------------------------------------------------------------------ Lesen

pub fn parse(text: &str) -> Option<Value> {
    let mut p = Parser { s: text.as_bytes(), i: 0 };
    let value = p.value()?;
    p.ws();
    (p.i == p.s.len()).then_some(value)
}

struct Parser<'a> {
    s: &'a [u8],
    i: usize,
}

impl Parser<'_> {
    fn ws(&mut self) {
        while matches!(self.s.get(self.i), Some(b' ' | b'\t' | b'\n' | b'\r')) {
            self.i += 1;
        }
    }

    fn eat(&mut self, word: &str) -> bool {
        if self.s[self.i..].starts_with(word.as_bytes()) {
            self.i += word.len();
            true
        } else {
            false
        }
    }

    fn value(&mut self) -> Option<Value> {
        self.ws();
        match *self.s.get(self.i)? {
            b'{' => {
                self.i += 1;
                let mut items = Vec::new();
                self.ws();
                if self.eat("}") {
                    return Some(Value::Object(items));
                }
                loop {
                    self.ws();
                    let key = self.string()?;
                    self.ws();
                    if !self.eat(":") {
                        return None;
                    }
                    let value = self.value()?;
                    // Doppelte Schlüssel: der letzte gewinnt (wie Python)
                    match items.iter().position(|(k, _): &(String, Value)| *k == key) {
                        Some(i) => items[i].1 = value,
                        None => items.push((key, value)),
                    }
                    self.ws();
                    if self.eat("}") {
                        return Some(Value::Object(items));
                    }
                    if !self.eat(",") {
                        return None;
                    }
                }
            }
            b'[' => {
                self.i += 1;
                let mut items = Vec::new();
                self.ws();
                if self.eat("]") {
                    return Some(Value::Array(items));
                }
                loop {
                    items.push(self.value()?);
                    self.ws();
                    if self.eat("]") {
                        return Some(Value::Array(items));
                    }
                    if !self.eat(",") {
                        return None;
                    }
                }
            }
            b'"' => self.string().map(Value::String),
            b't' if self.eat("true") => Some(Value::Bool(true)),
            b'f' if self.eat("false") => Some(Value::Bool(false)),
            b'n' if self.eat("null") => Some(Value::Null),
            b'-' | b'0'..=b'9' => {
                let start = self.i;
                while matches!(self.s.get(self.i), Some(b'-' | b'+' | b'.' | b'e' | b'E' | b'0'..=b'9')) {
                    self.i += 1;
                }
                let text = std::str::from_utf8(&self.s[start..self.i]).ok()?;
                text.parse::<f64>().ok()?;
                Some(Value::Number(text.to_string()))
            }
            _ => None,
        }
    }

    fn hex4(&mut self) -> Option<u32> {
        let digits = std::str::from_utf8(self.s.get(self.i..self.i + 4)?).ok()?;
        self.i += 4;
        u32::from_str_radix(digits, 16).ok()
    }

    fn string(&mut self) -> Option<String> {
        if !self.eat("\"") {
            return None;
        }
        let mut out = String::new();
        loop {
            let start = self.i;
            while !matches!(self.s.get(self.i), None | Some(b'"' | b'\\')) {
                self.i += 1;
            }
            out.push_str(std::str::from_utf8(&self.s[start..self.i]).ok()?);
            match *self.s.get(self.i)? {
                b'"' => {
                    self.i += 1;
                    return Some(out);
                }
                _ => {
                    self.i += 1;
                    let escape = *self.s.get(self.i)?;
                    self.i += 1;
                    match escape {
                        b'"' => out.push('"'),
                        b'\\' => out.push('\\'),
                        b'/' => out.push('/'),
                        b'b' => out.push('\u{8}'),
                        b'f' => out.push('\u{c}'),
                        b'n' => out.push('\n'),
                        b'r' => out.push('\r'),
                        b't' => out.push('\t'),
                        b'u' => {
                            let mut code = self.hex4()?;
                            if (0xD800..0xDC00).contains(&code) && self.s[self.i..].starts_with(b"\\u") {
                                let save = self.i;
                                self.i += 2;
                                let low = self.hex4()?;
                                if (0xDC00..0xE000).contains(&low) {
                                    code = 0x10000 + ((code - 0xD800) << 10) + (low - 0xDC00);
                                } else {
                                    self.i = save;
                                }
                            }
                            // Einzelne Surrogate gibt es in Rust-Strings nicht → Ersatzzeichen
                            out.push(char::from_u32(code).unwrap_or('\u{FFFD}'));
                        }
                        _ => return None,
                    }
                }
            }
        }
    }
}

// ---------------------------------------------------------------- Schreiben

pub fn to_string(value: &Value) -> String {
    let mut out = String::new();
    write(value, &mut out);
    out
}

fn write(value: &Value, out: &mut String) {
    match value {
        Value::Null => out.push_str("null"),
        Value::Bool(b) => out.push_str(if *b { "true" } else { "false" }),
        Value::Number(text) => out.push_str(text),
        Value::String(s) => write_str(s, out),
        Value::Array(items) => {
            out.push('[');
            for (i, item) in items.iter().enumerate() {
                if i > 0 {
                    out.push(',');
                }
                write(item, out);
            }
            out.push(']');
        }
        Value::Object(items) => {
            out.push('{');
            for (i, (key, item)) in items.iter().enumerate() {
                if i > 0 {
                    out.push(',');
                }
                write_str(key, out);
                out.push(':');
                write(item, out);
            }
            out.push('}');
        }
    }
}

fn write_str(s: &str, out: &mut String) {
    out.push('"');
    for c in s.chars() {
        match c {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            '\u{8}' => out.push_str("\\b"),
            '\u{c}' => out.push_str("\\f"),
            ' '..='~' => out.push(c),
            _ => {
                let mut units = [0u16; 2];
                for unit in c.encode_utf16(&mut units) {
                    out.push_str(&format!("\\u{unit:04x}"));
                }
            }
        }
    }
    out.push('"');
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn roundtrip_like_python() {
        let text = r#"{"v":1,"days":{"2026-12-12":{"a":[0,5],"g":{"exe:pokémon":[5]},"late":61}},"names":{"exe:pok\u00e9mon":"Pok\u00e9mon \"X\" \ud83c\udfae"},"extra":[true,false,null,-1.5e3]}"#;
        let value = parse(text).unwrap();
        assert_eq!(
            to_string(&value),
            r#"{"v":1,"days":{"2026-12-12":{"a":[0,5],"g":{"exe:pok\u00e9mon":[5]},"late":61}},"names":{"exe:pok\u00e9mon":"Pok\u00e9mon \"X\" \ud83c\udfae"},"extra":[true,false,null,-1.5e3]}"#
        );
        assert_eq!(value.get("names").unwrap().get("exe:pokémon"), Some(&Value::String("Pokémon \"X\" 🎮".into())));
    }

    #[test]
    fn rejects_garbage() {
        for bad in ["", "{", "{\"a\":}", "[1,]", "{\"a\":1} x", "nul", "\"\\x\""] {
            assert_eq!(parse(bad), None, "{bad}");
        }
    }

    #[test]
    fn control_chars_and_del_escaped() {
        assert_eq!(to_string(&Value::String("a\u{1}\u{7f}\t".into())), r#""a\u0001\u007f\t""#);
    }

    #[test]
    fn entry_appends_once() {
        let mut obj = Value::Object(vec![]);
        *obj.entry("x", || Value::int(1)) = Value::int(2);
        obj.entry("x", || Value::int(9));
        assert_eq!(to_string(&obj), r#"{"x":2}"#);
    }
}
