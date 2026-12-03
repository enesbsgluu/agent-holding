//! Number grounding for the output validator: the same five functions as
//! `security/output_guard.py`, over untrusted model output.
//!
//! The Python module is the reference: every rule here mirrors one there, including
//! how its regular expressions behave (what `\d`, `\w`, `\s` and `re.I` match, and
//! that slices count code points). No regular expression engine is used; the scanner
//! reads the text once.

use std::collections::{BTreeSet, HashMap, HashSet};

use unicode_general_category::{get_general_category, GeneralCategory as Gc};

const LEFT: usize = 4;
const RIGHT: usize = 2;
const MIN_EVIDENCE: usize = 2;

// ---- character classes, as Python's `re` defines them for str patterns ----------

/// `\d`: general category Nd.
pub fn is_digit(c: char) -> bool {
    c.is_ascii_digit() || (!c.is_ascii() && get_general_category(c) == Gc::DecimalNumber)
}

/// `\w`: letters, numbers and the underscore (no combining marks).
pub fn is_word(c: char) -> bool {
    if c.is_ascii() {
        return c.is_ascii_alphanumeric() || c == '_';
    }
    matches!(
        get_general_category(c),
        Gc::UppercaseLetter
            | Gc::LowercaseLetter
            | Gc::TitlecaseLetter
            | Gc::ModifierLetter
            | Gc::OtherLetter
            | Gc::DecimalNumber
            | Gc::LetterNumber
            | Gc::OtherNumber
    )
}

/// `\s`: Unicode white space plus the four information separators Python also counts.
pub fn is_space(c: char) -> bool {
    c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c)
}

/// The value of a decimal digit. Nd characters come in contiguous runs of ten from zero.
fn digit_value(c: char) -> u32 {
    if let Some(v) = c.to_digit(10) {
        return v;
    }
    let mut run = 0u32;
    let mut code = c as u32;
    while let Some(prev) = code.checked_sub(1).and_then(char::from_u32) {
        if !is_digit(prev) {
            break;
        }
        run += 1;
        code -= 1;
    }
    run % 10
}

// ---- scanner --------------------------------------------------------------------

fn starts_with_at(s: &[char], at: usize, word: &str) -> Option<usize> {
    let mut i = at;
    for w in word.chars() {
        if s.get(i) != Some(&w) {
            return None;
        }
        i += 1;
    }
    Some(i)
}

/// `%|percent|pp|percentage points?` (the last alternative can never win after `percent`).
fn suffix_at(s: &[char], at: usize) -> Option<usize> {
    ["%", "percent", "pp"]
        .iter()
        .find_map(|w| starts_with_at(s, at, w))
}

/// `(?<![\w.#])\$?\d[\d,]*(?:\.\d+)?(?:\s?(?:%|percent|pp|percentage points?))?` at `at`.
fn number_at(s: &[char], at: usize) -> Option<usize> {
    if at > 0 {
        let p = s[at - 1];
        if is_word(p) || p == '.' || p == '#' {
            return None;
        }
    }
    let mut i = at;
    if s.get(i) == Some(&'$') {
        i += 1;
    }
    if !s.get(i).copied().is_some_and(is_digit) {
        return None;
    }
    i += 1;
    while s.get(i).copied().is_some_and(|c| is_digit(c) || c == ',') {
        i += 1;
    }
    if s.get(i) == Some(&'.') && s.get(i + 1).copied().is_some_and(is_digit) {
        i += 2;
        while s.get(i).copied().is_some_and(is_digit) {
            i += 1;
        }
    }
    // optional suffix: with one white space first (greedy), then without
    if s.get(i).copied().is_some_and(is_space) {
        if let Some(end) = suffix_at(s, i + 1) {
            return Some(end);
        }
    }
    Some(suffix_at(s, i).unwrap_or(i))
}

/// A token: its text and the code point where it ends.
struct Tok {
    text: String,
    end: usize,
}

fn token(s: &[char], start: usize, end: usize) -> Tok {
    Tok {
        text: s[start..end].iter().collect(),
        end,
    }
}

fn numbers_in(s: &[char]) -> Vec<Tok> {
    let mut out = Vec::new();
    let mut i = 0;
    while i < s.len() {
        match number_at(s, i) {
            Some(end) => {
                out.push(token(s, i, end));
                i = end;
            }
            None => i += 1,
        }
    }
    out
}

/// Numbers, words (`[A-Za-z][A-Za-z'\-]*`) and the punctuation that ends a clause.
fn tokens(s: &[char]) -> Vec<Tok> {
    let mut out = Vec::new();
    let mut i = 0;
    while i < s.len() {
        let c = s[i];
        let end = if let Some(end) = number_at(s, i) {
            Some(end)
        } else if c.is_ascii_alphabetic() {
            let mut j = i + 1;
            while s
                .get(j)
                .is_some_and(|&c| c.is_ascii_alphabetic() || c == '\'' || c == '-')
            {
                j += 1;
            }
            Some(j)
        } else if ",;:.()".contains(c) {
            Some(i + 1)
        } else {
            None
        };
        match end {
            Some(end) => {
                out.push(token(s, i, end));
                i = end;
            }
            None => i += 1,
        }
    }
    out
}

// ---- figures --------------------------------------------------------------------

/// `re.match(r"\$?(\d[\d,]*(?:\.\d+)?)", tok)`: commas removed, trailing zeros of a decimal dropped.
fn canon(tok: &str) -> String {
    let s: Vec<char> = tok.chars().collect();
    let start = usize::from(s.first() == Some(&'$'));
    let mut i = start;
    while s.get(i).copied().is_some_and(|c| is_digit(c) || c == ',') {
        i += 1;
    }
    if s.get(i) == Some(&'.') && s.get(i + 1).copied().is_some_and(is_digit) {
        i += 2;
        while s.get(i).copied().is_some_and(is_digit) {
            i += 1;
        }
    }
    let mut core: String = s[start..i].iter().filter(|&&c| c != ',').collect();
    if core.contains('.') {
        core = core.trim_end_matches('0').trim_end_matches('.').to_string();
    }
    core
}

fn has_percent(tok: &str) -> bool {
    tok.contains('%') || tok.contains("percent") || tok.contains("pp")
}

pub fn numbers(text: &str) -> BTreeSet<String> {
    let s: Vec<char> = text.chars().collect();
    numbers_in(&s)
        .iter()
        .map(|t| {
            let mut n = canon(&t.text);
            if has_percent(&t.text) {
                n.push('%');
            }
            n
        })
        .collect()
}

/// One letter under Python's `re.I`: the dotted and dotless I and the long s fold too.
fn same_letter(c: char, lower: char) -> bool {
    c.to_ascii_lowercase() == lower
        || (lower == 'i' && (c == '\u{130}' || c == '\u{131}'))
        || (lower == 's' && c == '\u{17f}')
}

/// `\s*(million|billion|thousand|trillion)\b` at the start of `s`.
fn scale_follows(s: &[char]) -> bool {
    let mut i = 0;
    while s.get(i).copied().is_some_and(is_space) {
        i += 1;
    }
    ["million", "billion", "thousand", "trillion"]
        .iter()
        .any(|word| {
            let n = word.len();
            s.len() >= i + n
                && word
                    .chars()
                    .zip(&s[i..i + n])
                    .all(|(w, &c)| same_letter(c, w))
                && !s.get(i + n).copied().is_some_and(is_word)
        })
}

/// "2010" in "fiscal 2010" is a year; "$1948 million", "1948%" and "1,948" are figures.
/// Only the twelve code points after the token are looked at, as in the Python code.
fn is_bare_year(tok: &str, s: &[char], end: usize) -> bool {
    let t: Vec<char> = tok.trim_end_matches(',').chars().collect();
    let year = t.len() == 4
        && ((t[0] == '1' && t[1] == '9') || (t[0] == '2' && t[1] == '0'))
        && is_digit(t[2])
        && is_digit(t[3]);
    year && !scale_follows(&s[end..s.len().min(end + 12)])
}

pub fn bare_years(text: &str) -> BTreeSet<String> {
    let s: Vec<char> = text.chars().collect();
    numbers_in(&s)
        .iter()
        .filter(|t| is_bare_year(&t.text, &s, t.end))
        .map(|t| t.text.trim_end_matches(',').to_string())
        .collect()
}

const MONTHS: &str =
    "january february march april may june july august september october november \
december jan feb mar apr jun jul aug sep sept oct nov dec";

/// The day of a date ("December 31", "Sept. 30"): the index of the month token and the day.
fn date_month(toks: &[Tok], i: usize) -> Option<(usize, u32)> {
    let t: Vec<char> = toks[i].text.trim_end_matches(',').chars().collect();
    if t.is_empty() || t.len() > 2 || !t.iter().all(|&c| is_digit(c)) {
        return None;
    }
    let day = t.iter().fold(0, |acc, &c| acc * 10 + digit_value(c));
    if !(1..=31).contains(&day) {
        return None;
    }
    let mut j = i.checked_sub(1)?;
    if j >= 1 && toks[j].text == "." {
        j -= 1;
    }
    let word = toks[j].text.to_lowercase();
    MONTHS
        .split_whitespace()
        .any(|m| m == word)
        .then_some((j, day))
}

pub fn dates(text: &str) -> BTreeSet<String> {
    let s: Vec<char> = text.chars().collect();
    let toks = tokens(&s);
    (0..toks.len())
        .filter_map(|i| date_month(&toks, i))
        .map(|(j, day)| {
            let month: String = toks[j].text.to_lowercase().chars().take(3).collect();
            format!("{month} {day}")
        })
        .collect()
}

// ---- slots ----------------------------------------------------------------------

/// `STOP` of `retrieval/text.py`.
const STOP: &str = "a an and are as at be been but by did do does for from had has have how in into is it its \
of on or our over than that the their them they this to up was were what when where which while who why will \
with we you your company s";

/// Units, scale words and hedges sit next to almost every figure.
const UNIT_WORDS: &str =
    "million billion thousand trillion percent percentage point points pp cent cents \
dollar dollars per basis bps approximately about nearly roughly some";

/// The small suffix stripper of `retrieval/text.py`.
fn stem(tok: &str) -> &str {
    let len = tok.chars().count();
    if tok.chars().next().is_some_and(is_digit) || len <= 4 {
        return tok;
    }
    for suf in [
        "ations", "ation", "ings", "ing", "ies", "ied", "es", "ed", "ly", "s",
    ] {
        if tok.ends_with(suf) && len - suf.len() >= 4 {
            return &tok[..tok.len() - suf.len()];
        }
    }
    tok
}

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Direction {
    Up,
    Down,
}

/// Pure direction words only.
const UP: &str =
    "increase increased increases increasing rise rises risen rising rose grow grows grew \
grown growing growth higher up";
const DOWN: &str = "decrease decreased decreases decreasing decline declined declines declining fall \
falls fell fallen falling lower lowered down drop drops dropped dropping reduce reduced reduces reducing \
reduction";

fn direction_of(lower: &str) -> Option<Direction> {
    if UP.split_whitespace().any(|w| w == lower) {
        Some(Direction::Up)
    } else if DOWN.split_whitespace().any(|w| w == lower) {
        Some(Direction::Down)
    } else {
        None
    }
}

/// One figure: its canonical value, the content words around it and its direction.
pub struct Slot {
    pub value: String,
    pub context: HashSet<String>,
    pub direction: Option<Direction>,
}

fn is_number_token(t: &str) -> bool {
    let mut c = t.chars();
    match c.next() {
        Some('$') => c.next().is_some_and(is_digit),
        Some(first) => is_digit(first),
        None => false,
    }
}

struct Text {
    lower: Vec<String>,
    stop: Vec<bool>,
    is_year: Vec<bool>,
}

/// Up to `size` content words from `i` in one direction, and every token visited on the way.
fn window(text: &Text, i: usize, forward: bool, size: usize) -> (HashSet<String>, Vec<usize>) {
    let mut got: Vec<&str> = Vec::new();
    let mut visited = Vec::new();
    let mut j = i;
    while got.len() < size {
        let next = if forward {
            Some(j + 1).filter(|&k| k < text.lower.len())
        } else {
            j.checked_sub(1)
        };
        let Some(k) = next else { break };
        j = k;
        if text.stop[j] {
            break;
        }
        visited.push(j);
        if text.is_year[j] {
            continue;
        }
        let w = stem(&text.lower[j]);
        let content = !STOP.split_whitespace().any(|s| s == w)
            && !UNIT_WORDS.split_whitespace().any(|u| stem(u) == w)
            && w.chars().count() > 1;
        if content {
            got.push(w);
        }
    }
    (got.into_iter().map(str::to_string).collect(), visited)
}

/// Every number in the text with the content words around it and its direction
/// (`_slot_info` in the Python module, rule for rule).
pub fn slots(input: &str, days_are_figures: bool) -> Vec<Slot> {
    let s: Vec<char> = input.chars().collect();
    let toks = tokens(&s);
    let n = toks.len();

    let lower: Vec<String> = toks.iter().map(|t| t.text.to_lowercase()).collect();
    let is_day: Vec<bool> = (0..n).map(|i| date_month(&toks, i).is_some()).collect();
    let is_year: Vec<bool> = (0..n)
        .map(|i| is_bare_year(&toks[i].text, &s, toks[i].end) || is_day[i])
        .collect();
    let is_num: Vec<bool> = (0..n)
        .map(|i| is_number_token(&toks[i].text) && !is_year[i])
        .collect();
    // a clause boundary or another (non-year) number ends a slot's context window
    let stop: Vec<bool> = (0..n)
        .map(|i| is_num[i] || matches!(toks[i].text.as_str(), "," | ";" | ":" | "." | "(" | ")"))
        .collect();
    let text = Text {
        lower,
        stop,
        is_year,
    };

    let idx: Vec<usize> = (0..n)
        .filter(|&i| is_num[i] || (days_are_figures && is_day[i]))
        .collect();
    let left: Vec<_> = idx.iter().map(|&i| window(&text, i, false, LEFT)).collect();
    let right: Vec<_> = idx.iter().map(|&i| window(&text, i, true, RIGHT)).collect();
    let mut ctx: Vec<HashSet<String>> = left.iter().zip(&right).map(|(l, r)| &l.0 | &r.0).collect();
    let mut span: Vec<Vec<usize>> = left
        .iter()
        .zip(&right)
        .map(|(l, r)| [l.1.as_slice(), r.1.as_slice()].concat())
        .collect();

    // numbers listed together share the context of the list
    let mut share = |run: std::ops::Range<usize>| {
        if run.len() > 1 {
            let (first, last) = (run.start, run.end - 1);
            let shared = &left[first].0 | &right[last].0;
            let shared_span = [left[first].1.as_slice(), right[last].1.as_slice()].concat();
            for k in run {
                ctx[k].extend(shared.iter().cloned());
                span[k].extend_from_slice(&shared_span);
            }
        }
    };
    let joins = |j: usize| {
        let t = text.lower[j].as_str();
        matches!(t, "and" | "or" | ",") || UNIT_WORDS.split_whitespace().any(|u| stem(u) == stem(t))
    };
    let mut start = 0;
    for k in 1..idx.len() {
        let between = idx[k - 1] + 1..idx[k];
        if between.is_empty() || !between.into_iter().all(joins) {
            share(start..k);
            start = k;
        }
    }
    share(start..idx.len());

    let direction = |k: usize| -> Option<Direction> {
        let i = idx[k];
        let js: HashSet<usize> = span[k].iter().copied().collect();
        let negated = js.iter().any(|&j| {
            let t = text.lower[j].as_str();
            matches!(t, "not" | "no" | "never" | "without") || t.ends_with("n't")
        });
        if negated {
            return None;
        }
        let found: Vec<(usize, Direction)> = js
            .iter()
            .filter_map(|&j| direction_of(&text.lower[j]).map(|d| (j.abs_diff(i), d)))
            .collect();
        let near = found.iter().map(|f| f.0).min()?;
        let mut nearest = found.iter().filter(|f| f.0 == near).map(|f| f.1);
        let first = nearest.next()?;
        nearest.all(|d| d == first).then_some(first)
    };
    let directions: Vec<Option<Direction>> = (0..idx.len()).map(direction).collect();

    idx.iter()
        .zip(ctx)
        .zip(directions)
        .map(|((&i, context), direction)| Slot {
            value: canon(&toks[i].text),
            context,
            direction,
        })
        .collect()
}

/// Figures whose direction in the answer is the opposite of every directed use of that value in the source.
pub fn direction_mismatches(answer: &str, cited: &str, skip: &HashSet<String>) -> BTreeSet<String> {
    let mut source: HashMap<String, Vec<Direction>> = HashMap::new();
    for slot in slots(cited, false) {
        if let Some(d) = slot.direction {
            source.entry(slot.value).or_default().push(d);
        }
    }
    slots(answer, false)
        .into_iter()
        .filter(|slot| {
            slot.direction.is_some_and(|d| {
                !skip.contains(&slot.value)
                    && source
                        .get(&slot.value)
                        .is_some_and(|uses| !uses.contains(&d))
            })
        })
        .map(|slot| slot.value)
        .collect()
}

/// Numbers that exist in the source but sit in another number's slot.
pub fn misbound_numbers(answer: &str, cited: &str) -> BTreeSet<String> {
    let source = slots(cited, true);
    let mut bad = BTreeSet::new();
    for slot in slots(answer, false) {
        if slot.context.is_empty() {
            continue;
        }
        let (mut same, mut other) = (0, 0);
        for s in &source {
            let shared = slot.context.intersection(&s.context).count();
            if s.value == slot.value {
                same = same.max(shared);
            } else {
                other = other.max(shared);
            }
        }
        if other >= MIN_EVIDENCE && other > same {
            bad.insert(slot.value);
        }
    }
    bad
}

#[cfg(test)]
mod tests {
    use super::*;

    fn set(items: &[&str]) -> BTreeSet<String> {
        items.iter().map(|s| s.to_string()).collect()
    }

    #[test]
    fn numbers_are_canonical() {
        assert_eq!(
            numbers("Sales of $1,093.0 rose 13.8 percent (7.0%)."),
            set(&["1093", "13.8%", "7%"])
        );
        assert_eq!(numbers("v2 and a.5 and #7"), set(&[]));
    }

    #[test]
    fn a_year_is_exempt_only_without_a_scale_word() {
        assert_eq!(
            bare_years("In 2010, sales were $1948 million."),
            set(&["2010"])
        );
    }

    #[test]
    fn dates_are_month_and_day() {
        assert_eq!(
            dates("December 31 and Sept. 30"),
            set(&["dec 31", "sep 30"])
        );
    }

    #[test]
    fn a_figure_moved_to_another_claim_is_found() {
        let source = "Net sales increased 7%. Sales volume increased 3%.";
        assert_eq!(
            misbound_numbers("Sales volume increased 7%.", source),
            set(&["7"])
        );
    }

    #[test]
    fn a_flipped_direction_is_found() {
        assert_eq!(
            direction_mismatches("Sales fell 7%.", "Sales rose 7%.", &HashSet::new()),
            set(&["7"])
        );
    }

    #[test]
    fn hostile_input_does_not_panic() {
        for text in [
            "",
            "$",
            "$$$1,,,.%",
            "İ2010 mıllıon",
            "١٢٣٪ ۵pp",
            "December ٣١",
            "\u{1c}%\u{10ffff}9",
        ] {
            numbers(text);
            bare_years(text);
            dates(text);
            misbound_numbers(text, text);
            direction_mismatches(text, text, &HashSet::new());
        }
    }
}
