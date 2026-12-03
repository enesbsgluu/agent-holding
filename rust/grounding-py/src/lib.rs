//! Python binding of the `grounding` crate. A panic never crosses the boundary:
//! it becomes a `RuntimeError`, and the caller treats the answer as not checked.

use std::collections::{BTreeSet, HashSet};
use std::panic::{catch_unwind, AssertUnwindSafe};

use pyo3::exceptions::PyRuntimeError;
use pyo3::prelude::*;

fn guarded<T>(work: impl FnOnce() -> T) -> PyResult<T> {
    catch_unwind(AssertUnwindSafe(work))
        .map_err(|_| PyRuntimeError::new_err("native grounding check failed"))
}

fn as_set(items: BTreeSet<String>) -> HashSet<String> {
    items.into_iter().collect()
}

#[pyfunction]
fn numbers(text: &str) -> PyResult<HashSet<String>> {
    guarded(|| as_set(grounding::numbers(text)))
}

#[pyfunction]
fn bare_years(text: &str) -> PyResult<HashSet<String>> {
    guarded(|| as_set(grounding::bare_years(text)))
}

#[pyfunction]
fn dates(text: &str) -> PyResult<HashSet<String>> {
    guarded(|| as_set(grounding::dates(text)))
}

#[pyfunction]
fn misbound_numbers(answer_text: &str, cited_text: &str) -> PyResult<Vec<String>> {
    guarded(|| {
        grounding::misbound_numbers(answer_text, cited_text)
            .into_iter()
            .collect()
    })
}

#[pyfunction]
fn direction_mismatches(
    answer_text: &str,
    cited_text: &str,
    skip: HashSet<String>,
) -> PyResult<Vec<String>> {
    guarded(|| {
        grounding::direction_mismatches(answer_text, cited_text, &skip)
            .into_iter()
            .collect()
    })
}

#[pymodule]
fn agent_holding_native(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(numbers, m)?)?;
    m.add_function(wrap_pyfunction!(bare_years, m)?)?;
    m.add_function(wrap_pyfunction!(dates, m)?)?;
    m.add_function(wrap_pyfunction!(misbound_numbers, m)?)?;
    m.add_function(wrap_pyfunction!(direction_mismatches, m)?)?;
    Ok(())
}
