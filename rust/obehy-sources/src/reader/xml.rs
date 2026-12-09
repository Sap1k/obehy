//! XML payloads (SOAP) as the values JSON ones are read as: an element with children is an
//! object of them by local name (a repeated name is a list), `nil` is null, `true` and `false`
//! are booleans, any other text is a string (a missing one empty).

use roxmltree::{Document, Node};

use super::json::{Map, Value};
use crate::error::PayloadError;

/// A body's document element as a value; `what` names the payload in the error.
pub fn parse(body: &[u8], what: &str) -> Result<Value, PayloadError> {
    let bad = |e: &dyn std::fmt::Display| PayloadError::new(format!("{what}: {e}"));
    let text = std::str::from_utf8(body).map_err(|e| bad(&e))?;
    let text = text.strip_prefix('\u{feff}').unwrap_or(text);
    let document = Document::parse(text).map_err(|e| bad(&e))?;
    Ok(value(document.root_element()))
}

fn value(node: Node<'_, '_>) -> Value {
    if node
        .attributes()
        .any(|a| a.name() == "nil" && a.value() == "true")
    {
        return Value::Null;
    }
    let mut object = Map::new();
    for child in node.children().filter(Node::is_element) {
        let child_value = value(child);
        match object.get_mut(child.tag_name().name()) {
            None => {
                object.insert(
                    child.tag_name().name().to_owned(),
                    Value::Array(vec![child_value]),
                );
            }
            Some(Value::Array(list)) => list.push(child_value),
            Some(_) => unreachable!("every entry is a list until it is closed"),
        }
    }
    if !object.is_empty() {
        for entry in object.values_mut() {
            if let Value::Array(list) = entry
                && list.len() == 1
            {
                *entry = list.remove(0);
            }
        }
        return Value::Object(object);
    }
    match node.text().unwrap_or_default() {
        "true" => Value::Bool(true),
        "false" => Value::Bool(false),
        text => Value::String(text.to_owned()),
    }
}

/// The child elements of a list element, however many: none, one or several. None for an
/// element that is no list (`nil`, or text).
pub fn items(list: &Value) -> Option<Vec<&Value>> {
    match list {
        Value::Object(children) => Some(
            children
                .values()
                .flat_map(|v| match v {
                    Value::Array(several) => several.iter().collect(),
                    one => vec![one],
                })
                .collect(),
        ),
        Value::String(text) if text.trim().is_empty() => Some(Vec::new()),
        _ => None,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn list(body: &str) -> Option<usize> {
        let document = parse(body.as_bytes(), "not XML").unwrap();
        items(&document["L"]).map(|l| l.len())
    }

    #[test]
    fn a_list_of_none_one_or_several_is_a_list() {
        assert_eq!(list("<r><L/></r>"), Some(0));
        assert_eq!(list("<r><L><m.x><a>1</a></m.x></L></r>"), Some(1));
        assert_eq!(list("<r><L><m.x/><m.x/><m.x/></L></r>"), Some(3));
        let nil = r#"<r xmlns:i="http://www.w3.org/2001/XMLSchema-instance"><L i:nil="true"/></r>"#;
        assert_eq!(list(nil), None);
        assert_eq!(list("<r><L>text</L></r>"), None);
    }

    #[test]
    fn elements_are_read_by_local_name() {
        let body = r#"<s:r xmlns:s="x"><s:a>true</s:a><b>7</b><c>x &amp; y</c></s:r>"#;
        let document = parse(body.as_bytes(), "not XML").unwrap();
        assert_eq!(document["a"], Value::Bool(true));
        assert_eq!(document["b"], Value::String("7".into()));
        assert_eq!(document["c"], Value::String("x & y".into()));
        assert!(
            parse(b"<a>", "not XML")
                .unwrap_err()
                .message
                .starts_with("not XML")
        );
    }
}
